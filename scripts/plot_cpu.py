#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Plot per-CPU time-series data exported by armstat.

Recommended input:
    armstat --with-cpu -f json -o cpus.json

The script can also read per-CPU CSV exported with:
    armstat --with-cpu -f csv -o cpus.csv

JSON carries real timestamps. CSV exports now include `timestamp` and
`timestamp_iso`, so plots can use real time directly.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

_SCRIPT_PATH = Path(__file__).resolve()
_MODULE_DIRS = (
    _SCRIPT_PATH.parent,
    _SCRIPT_PATH.parent.parent / "share" / "armstat",
)
for _module_dir in reversed(_MODULE_DIRS):
    if _module_dir.is_dir() and str(_module_dir) not in sys.path:
        sys.path.insert(0, str(_module_dir))

from armstat_loader import (  # noqa: E402
    CpuSeriesData,
    field_candidates,
    load_cpu_series,
    resolve_common_field,
    resolve_field_name,
)
from plot_cli import (  # noqa: E402
    add_chart_argument,
    add_help_alias,
    add_label_and_recovery_arguments,
    add_metric_output_arguments,
    add_preset_argument,
    casefold_choice,
    comparison_label_component,
    parse_plot_args,
    positive_int,
    require_plot_field,
    requested_y_fields,
    resolve_input_labels,
    resolve_output_path,
    validate_common_plot_options,
)
from plot_core import (  # noqa: E402
    field_axis_label,
    field_display_label,
    field_list_label,
    format_stat_number,
    format_stat_x,
    is_finite_number,
    is_number,
    series_statistics,
    smooth_series,  # compatibility re-export
    to_float,
)
from plot_render import (  # noqa: E402
    comparison_line_style,
    configure_time_axis,
    finish_standalone_plot,
    finish_panel_plot,
    load_plotting_modules,
    new_distribution_axes,
    new_panel_axes,
    plot_series_line,
    save_figure,
)
from plot_validation import (  # noqa: E402
    align_comparison_x_axes,
    require_comparable_x_axes,
    resolve_common_preset as resolve_common_preset_shared,
)

PRESETS = {
    "freq": ("freq", None, "CPU Freq"),
    "busy": ("busy_percent", None, "CPU Busy%"),
    "ipc": ("ipc", None, "CPU IPC"),
    "hotspot": ("busy_percent", "freq", "CPU Hotspot"),
}
PRESET_NAMES = tuple(PRESETS)
CPU_TEMP_PRESET_ERROR = (
    "CPU temperature is summary-only. Use 'armstat-plot summary --preset temp' "
    "with a summary export (for example 'armstat -S -f json -o summary.json')."
)
PRESET_CAPTURE_HINTS = {
    "freq": "Capture with 'armstat --with-cpu -f json -o cpus.json'.",
    "busy": "Capture with 'armstat --with-cpu -f json -o cpus.json'.",
    "ipc": (
        "Capture PMU events with "
        "'armstat -p cycles,instructions --with-cpu -f json -o cpus.json' "
        "(PMU access required)."
    ),
    "hotspot": "Capture with 'armstat --with-cpu -f json -o cpus.json'.",
}
DEFAULT_CPU_PLOT_LIMIT = 8
LINE_COUNT_WARNING_LIMIT = 24
CPU_OVERVIEW_FIELDS = (
    ("freq", "Freq"),
    ("busy_percent", "Busy%"),
    ("ipc", "IPC"),
)
GROUP_BY_CHOICES = ("node", "core")
AGGREGATE_CHOICES = ("avg", "max", "min")
CPU_FILTER_KEYWORDS = ("core", "package")
# Mirrors MAX_CPUS = 1024 in src/core/collector.h.
MAX_CPU_FILTER_ID = 1023
_CPU_FILTER_RANGE_RE = re.compile(
    r"^\s*(\d+)(?:\s*(?:\.\.|-)\s*(\d+))?\s*$"
)


def parse_cpu_preset(value: str) -> str:
    """Validate a CPU preset name with guidance for the removed temp preset."""
    text = value.strip().lower()
    if text == "temp":
        raise argparse.ArgumentTypeError(CPU_TEMP_PRESET_ERROR)
    if text not in PRESETS:
        choices = ", ".join(PRESET_NAMES)
        raise argparse.ArgumentTypeError(
            f"invalid choice: {value!r} (choose from {choices})"
        )
    return text


def cpu_filter_keyword(expr: Optional[str]) -> Optional[str]:
    if expr is None:
        return None
    text = expr.strip().lower()
    return text if text in CPU_FILTER_KEYWORDS else None


def resolve_preset(series: CpuSeriesData, preset: str,
                   *, source: Optional[Path] = None) -> Tuple[str, Optional[str], str]:
    if preset == "temp":
        raise SystemExit(CPU_TEMP_PRESET_ERROR)
    if preset not in PRESETS:
        raise SystemExit(f"Unknown CPU preset '{preset}'.")
    field1, field2, title = PRESETS[preset]
    if field1 not in field_candidates(series):
        location = f" in {source}" if source is not None else ""
        hint = PRESET_CAPTURE_HINTS.get(preset, "")
        raise SystemExit(
            f"Unknown field '{field1}'{location}. The '{preset}' preset "
            f"requires a CPU '{field1}' field. {hint} "
            "Use --list-fields to inspect available fields."
        )
    left = resolve_field_name(
        field1, field_candidates(series), source=source, kind="cpu"
    )
    right = (resolve_field_name(
        field2, field_candidates(series), source=source, kind="cpu"
    )
             if field2 else None)
    return left, right, title


def resolve_common_preset(
    series_list: Sequence[CpuSeriesData],
    sources: Sequence[Path],
    preset: str,
) -> Tuple[str, Optional[str], str]:
    """Require a CPU preset to resolve to identical fields on every input."""
    return resolve_common_preset_shared(
        series_list, sources, preset, resolve_preset
    )


def parse_cpu_list(expr: Optional[str]) -> Optional[List[int]]:
    if expr is None:
        return None
    if not expr.strip():
        raise SystemExit("-c/--cpu must contain at least one CPU ID.")
    keyword = cpu_filter_keyword(expr)
    if keyword is not None:
        raise SystemExit(
            f"-c/--cpu keyword '{keyword}' must be used alone; it is "
            "resolved from the export topology, not parsed as a numeric list."
        )
    if re.search(r"(?:^|,)\s*(?:core|package)\s*(?:,|$)", expr, re.IGNORECASE):
        raise SystemExit(
            "-c/--cpu keywords 'core'/'package' must be used alone, "
            "without CPU IDs or other keywords."
        )

    selected: Set[int] = set()
    for token in expr.split(","):
        part = token.strip()
        if not part:
            raise SystemExit(
                f"Invalid -c/--cpu '{expr}': empty list item. "
                "Use values such as 0,1,4-7."
            )
        match = _CPU_FILTER_RANGE_RE.fullmatch(part)
        if match is None:
            raise SystemExit(
                f"Invalid -c/--cpu token '{part}'. Use values such as "
                "0,1,4-7 (or 0..3), or standalone core/package."
            )
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) is not None else start
        if start > MAX_CPU_FILTER_ID or end > MAX_CPU_FILTER_ID:
            raise SystemExit(
                f"Invalid -c/--cpu token '{part}': CPU IDs must be "
                f"between 0 and {MAX_CPU_FILTER_ID}."
            )
        if end < start:
            raise SystemExit(
                f"Invalid -c/--cpu range '{part}': start {start} is "
                f"greater than end {end}. Ranges must be ascending."
            )
        selected.update(range(start, end + 1))

    if not selected:
        raise SystemExit("-c/--cpu must contain at least one CPU ID.")

    return sorted(selected)


def select_cpu_ids(series: CpuSeriesData, cpu_filter: Optional[str]) -> List[int]:
    keyword = cpu_filter_keyword(cpu_filter)
    if keyword is not None:
        requested = select_representative_cpu_ids(series, keyword)
    else:
        requested = parse_cpu_list(cpu_filter)
    if requested is None:
        return series.cpu_ids

    available = set(series.cpu_ids)
    selected = [cpu for cpu in requested if cpu in available]
    if not selected:
        raise SystemExit(
            "The requested CPU filter does not match any CPU in the export. "
            "Use --list-cpus to inspect available CPU IDs."
        )
    missing = [cpu for cpu in requested if cpu not in available]
    if missing:
        print(
            "Warning: -c/--cpu requested CPU IDs not present in this "
            f"export: {format_bounded_list(missing)}. "
            "Use --list-cpus to inspect available CPU IDs.",
            file=sys.stderr,
        )
    return selected


def select_comparison_cpu_ids(
    series_list: Sequence[CpuSeriesData],
    sources: Sequence[Path],
    cpu_filter: Optional[str],
) -> List[int]:
    """Return CPU IDs selected in every input after applying -c/--cpu."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
    if cpu_filter_keyword(cpu_filter) is not None:
        raise SystemExit(
            "-c/--cpu core/package only supports a single input; each "
            "capture can resolve a different CPU inventory. Pass explicit CPU "
            "IDs to compare captures."
        )
    requested = parse_cpu_list(cpu_filter)
    selected_sets: List[Set[int]] = []
    available_sets: List[Set[int]] = []
    for series, source in zip(series_list, sources):
        available = set(series.cpu_ids)
        available_sets.append(available)
        if requested is None:
            selected = set(available)
        else:
            selected = {cpu for cpu in requested if cpu in available}
            if not selected:
                raise SystemExit(
                    f"The requested -c/--cpu does not match any CPU in "
                    f"{source}. Use --list-cpus on each input to inspect "
                    "available CPU IDs."
                )
        if not selected:
            raise SystemExit(
                f"{source} has no CPU IDs available for comparison."
            )
        if requested is not None:
            missing = [cpu for cpu in requested if cpu not in available]
            if missing:
                print(
                    "Warning: -c/--cpu requested CPU IDs not present in "
                    f"{source}: {format_bounded_list(missing)}.",
                    file=sys.stderr,
                )
        selected_sets.append(selected)

    common = set.intersection(*selected_sets)
    if not common:
        details = ", ".join(
            f"{source}: {format_bounded_list(sorted(selected))}"
            for source, selected in zip(sources, selected_sets)
        )
        raise SystemExit(
            "The selected inputs have no CPU IDs in common "
            f"({details}). Use -c/--cpu to choose a common CPU set, or "
            "compare captures from the same CPU inventory."
        )
    if requested is None:
        details = []
        for source, available in zip(sources, available_sets):
            extra = sorted(available - common)
            if extra:
                details.append(
                    f"{source} has {format_bounded_list(extra)}"
                )
        if details:
            print(
                "Warning: comparison uses only CPUs present in every input "
                f"({format_bounded_list(sorted(common))}); not in every input: "
                + "; ".join(details)
                + ". Use -c/--cpu to choose an explicit CPU set.",
                file=sys.stderr,
            )
    return sorted(common)


def entity_sort_key(value: object) -> Tuple[Tuple[int, object], ...]:
    def scalar_sort_key(value: object) -> Tuple[int, object]:
        if isinstance(value, (int, float)):
            return (0, value)
        if isinstance(value, str) and value and is_number(value):
            return (0, to_float(value))
        return (1, str(value))

    if isinstance(value, tuple):
        return tuple(scalar_sort_key(part) for part in value)
    return (scalar_sort_key(value),)


def sort_entity_keys(keys: Iterable[object]) -> List[object]:
    return sorted(keys, key=entity_sort_key)


def get_cpu_group_value(series: CpuSeriesData,
                        cpu_id: int,
                        group_field: str) -> Optional[object]:
    for sample in series.samples:
        row = sample.get(cpu_id)
        if not row:
            continue
        value = row.get(group_field)
        if value is None or value == "":
            continue
        if isinstance(value, (int, float)) or (
            isinstance(value, str) and is_number(value)
        ):
            if not is_finite_number(value):
                continue
            numeric = to_float(value)
            if float(numeric).is_integer():
                return int(numeric)
            return numeric
        return value
    return None


def select_representative_cpu_ids(series: CpuSeriesData,
                                  keyword: str) -> List[int]:
    """Select the first CPU per package/core using exported topology."""
    group_fields = ("package", "core") if keyword == "core" else ("package",)
    groups: Dict[object, List[int]] = {}
    missing: List[int] = []
    for cpu_id in series.cpu_ids:
        values = tuple(
            get_cpu_group_value(series, cpu_id, field)
            for field in group_fields
        )
        if any(value is None for value in values):
            missing.append(cpu_id)
            continue
        key: object = values[0] if len(values) == 1 else values
        groups.setdefault(key, []).append(cpu_id)

    if missing:
        raise SystemExit(
            f"Cannot apply -c/--cpu {keyword}: topology field(s) "
            f"{'/'.join(group_fields)} are missing for CPU(s) "
            f"{format_bounded_list(missing)}. Capture with "
            "'armstat --with-cpu' or '-a', or pass explicit CPU IDs."
        )
    if not groups:
        raise SystemExit(
            f"Cannot apply -c/--cpu {keyword}: the export contains no CPUs."
        )
    return sorted(min(cpu_ids) for cpu_ids in groups.values())


def build_cpu_groups(series: CpuSeriesData,
                     cpu_ids: Sequence[int],
                     group_by: Optional[str]) -> Tuple[
                         Dict[object, List[int]], Optional[str]
                     ]:
    if group_by is None:
        return {}, None

    if group_by == "node":
        group_fields = ("node",)
        group_label = "node"
    elif group_by == "core":
        group_fields = ("package", "core")
        group_label = "core"
    else:
        raise SystemExit(f"Unsupported --group-by value '{group_by}'.")

    groups: Dict[object, List[int]] = {}
    missing: List[int] = []
    for cpu_id in cpu_ids:
        group_values = tuple(
            get_cpu_group_value(series, cpu_id, field) for field in group_fields
        )
        if any(value is None for value in group_values):
            missing.append(cpu_id)
            continue
        group_value: object = (
            group_values[0] if len(group_values) == 1 else group_values
        )
        groups.setdefault(group_value, []).append(cpu_id)

    if not groups:
        required = (
            "node" if group_by == "node" else "package and core"
        )
        raise SystemExit(
            f"Could not derive any CPU groups for --group-by {group_by}. "
            f"The export needs numeric topology field(s) {required}. "
            "Capture with 'armstat --with-cpu' or '-a' so CPU rows include "
            "topology."
        )
    if missing:
        raise SystemExit(
            f"Cannot apply --group-by {group_by}: topology field(s) "
            f"{'/'.join(group_fields)} are missing for CPU(s) "
            f"{format_bounded_list(missing)}. Capture with "
            "'armstat --with-cpu' or '-a' so CPU rows include topology, "
            "or pass explicit CPU IDs with -c/--cpu."
        )

    return groups, group_label


def extract_series(samples: Sequence[Dict[int, Dict[str, object]]],
                   cpu_id: int,
                   field: str) -> List[float]:
    values: List[float] = []
    for sample in samples:
        row = sample.get(cpu_id, {})
        values.append(to_float(row.get(field)))
    return values


def entity_has_field_data(series: CpuSeriesData,
                          cpu_ids: Sequence[int],
                          field: str) -> bool:
    for sample in series.samples:
        for cpu_id in cpu_ids:
            if is_finite_number(sample.get(cpu_id, {}).get(field)):
                return True
    return False


def filter_cpu_ids_with_data(series: CpuSeriesData,
                             cpu_ids: Sequence[int],
                             field: str) -> Tuple[List[int], List[int]]:
    selected = []
    skipped = []
    for cpu_id in cpu_ids:
        target = selected if entity_has_field_data(series, [cpu_id], field) else skipped
        target.append(cpu_id)
    return selected, skipped


def filter_groups_with_data(series: CpuSeriesData,
                            groups: Dict[object, List[int]],
                            field: str) -> Tuple[
                                Dict[object, List[int]], List[object]
                            ]:
    selected: Dict[object, List[int]] = {}
    skipped: List[object] = []
    for group_value in sort_entity_keys(groups):
        cpu_ids = groups[group_value]
        if entity_has_field_data(series, cpu_ids, field):
            selected[group_value] = cpu_ids
        else:
            skipped.append(group_value)
    return selected, skipped


def format_bounded_list(values: Sequence[object], limit: int = 16) -> str:
    visible = ",".join(str(value) for value in values[:limit])
    remaining = len(values) - min(len(values), limit)
    return f"{visible},... (+{remaining} more)" if remaining else visible


def _finite_values(values: Sequence[float]) -> List[float]:
    return [value for value in values if not math.isnan(value)]


def _rank_values(values: Sequence[float], rank_by: str) -> float:
    if not values:
        return float("-inf")
    if rank_by == "avg":
        return sum(values) / len(values)
    if rank_by == "max":
        return max(values)
    if rank_by == "last":
        return values[-1]
    raise SystemExit(f"Unsupported ranking mode '{rank_by}'.")


def apply_top_selection(series: CpuSeriesData,
                        cpu_ids: Sequence[int],
                        field: str,
                        top_n: Optional[int],
                        rank_by: str) -> List[int]:
    if top_n is None:
        return list(cpu_ids)
    if top_n <= 0:
        raise SystemExit("--top must be a positive integer.")
    if top_n >= len(cpu_ids):
        return list(cpu_ids)

    ranked = sorted(
        cpu_ids,
        key=lambda cpu_id: (
            _rank_values(
                _finite_values(extract_series(series.samples, cpu_id, field)),
                rank_by,
            ),
            -cpu_id,
        ),
        reverse=True,
    )
    selected = ranked[:top_n]
    return sorted(selected)


def aggregate_group_series(samples: Sequence[Dict[int, Dict[str, object]]],
                           cpu_ids: Sequence[int],
                           field: str,
                           aggregate_mode: str) -> List[float]:
    values: List[float] = []
    for sample in samples:
        bucket: List[float] = []
        for cpu_id in cpu_ids:
            row = sample.get(cpu_id, {})
            value = to_float(row.get(field))
            if not math.isnan(value):
                bucket.append(value)
        if not bucket:
            values.append(math.nan)
        else:
            if aggregate_mode == "avg":
                values.append(sum(bucket) / len(bucket))
            elif aggregate_mode == "max":
                values.append(max(bucket))
            elif aggregate_mode == "min":
                values.append(min(bucket))
            else:
                raise SystemExit(f"Unsupported --aggregate value '{aggregate_mode}'.")
    return values


def aggregate_group_value(series: CpuSeriesData,
                          cpu_ids: Sequence[int],
                          field: str,
                          rank_by: str,
                          aggregate_mode: str) -> float:
    values = _finite_values(aggregate_group_series(
        series.samples, cpu_ids, field, aggregate_mode))
    return _rank_values(values, rank_by)


def apply_top_group_selection(series: CpuSeriesData,
                              groups: Dict[object, List[int]],
                              field: str,
                              top_n: Optional[int],
                              rank_by: str,
                              aggregate_mode: str) -> Dict[object, List[int]]:
    if top_n is None:
        return groups
    if top_n <= 0:
        raise SystemExit("--top must be a positive integer.")
    if top_n >= len(groups):
        return groups

    ranked = sorted(
        groups.items(),
        key=lambda item: entity_sort_key(item[0]),
    )
    ranked.sort(
        key=lambda item: aggregate_group_value(
            series, item[1], field, rank_by, aggregate_mode
        ),
        reverse=True,
    )
    selected = ranked[:top_n]
    selected_groups = dict(selected)
    return {
        group_value: selected_groups[group_value]
        for group_value in sort_entity_keys(selected_groups)
    }


def require_cpu_field_data(series: CpuSeriesData,
                           cpu_ids: Sequence[int],
                           fields: Sequence[str]) -> None:
    for field in fields:
        if not entity_has_field_data(series, cpu_ids, field):
            raise SystemExit(
                f"Field '{field}' has no numeric values for the selected CPUs "
                "and sample range."
            )


def cpu_series_label(input_label: Optional[str],
                     cpu_id: int,
                     field: str) -> str:
    if input_label:
        return f"{input_label}:cpu{cpu_id}:{field}"
    return f"cpu{cpu_id}:{field}"


def cpu_series_display_label(input_label: Optional[str],
                             cpu_id: int,
                             field: str, *,
                             raw_labels: bool) -> str:
    if raw_labels:
        return cpu_series_label(input_label, cpu_id, field)
    label = f"CPU {cpu_id} · {field_display_label(field)}"
    return f"{input_label} · {label}" if input_label else label


def cpu_panels_title(fields: Sequence[str], *,
                     group_by: Optional[str] = None,
                     comparison: bool = False,
                     raw_labels: bool = False) -> str:
    labels = [
        field if raw_labels else field_display_label(field)
        for field in fields
    ]
    if len(labels) == 1:
        title = f"CPU {labels[0]}"
    elif len(labels) == 2:
        title = f"CPU {labels[0]} vs {labels[1]}"
    else:
        title = "CPU: " + ", ".join(labels)
    if group_by:
        title += f" by {group_by}"
    if comparison:
        title += " — comparison"
    return title


def cpu_plot_title(left_field: str, right_field: Optional[str], *,
                   group_by: Optional[str] = None,
                   comparison: bool = False,
                   raw_labels: bool = False) -> str:
    fields = [left_field]
    if right_field:
        fields.append(right_field)
    return cpu_panels_title(
        fields, group_by=group_by, comparison=comparison,
        raw_labels=raw_labels,
    )


def cpu_panels_metric_label(fields: Sequence[str],
                            preset: Optional[str] = None) -> str:
    if preset:
        if preset == "overview":
            return "overview"
        metric_label = f"preset_{preset}"
        if len(fields) > 1:
            metric_label += "__vs__" + "__vs__".join(
                field.replace(".", "_") for field in fields[1:]
            )
        return metric_label
    return "__vs__".join(field.replace(".", "_") for field in fields)


def cpu_metric_label(left_field: str,
                     right_field: Optional[str],
                     preset: Optional[str]) -> str:
    fields = [left_field]
    if right_field:
        fields.append(right_field)
    return cpu_panels_metric_label(fields, preset)


def cpu_selection_label(cpu_ids: Sequence[int]) -> str:
    return (
        f"cpu{cpu_ids[0]}"
        if len(cpu_ids) == 1
        else f"cpu{cpu_ids[0]}-{cpu_ids[-1]}_{len(cpu_ids)}cpus"
    )


def build_output_path(input_path: Path,
                      cpu_ids: Sequence[int],
                      left_field: str,
                      right_field: Optional[str],
                      preset: Optional[str],
                      top_n: Optional[int],
                      group_by: Optional[str],
                      output_dir: Optional[Path],
                      extension: str,
                      *,
                      fields: Optional[Sequence[str]] = None,
                      chart: str = "line") -> Path:
    if group_by is not None:
        cpu_label = f"{group_by}_{len(cpu_ids)}groups"
    else:
        cpu_label = cpu_selection_label(cpu_ids)
    if top_n is not None:
        cpu_label = f"top{len(cpu_ids)}_{cpu_label}"
    metric_label = (
        cpu_panels_metric_label(fields, preset)
        if fields is not None
        else cpu_metric_label(left_field, right_field, preset)
    )
    chart_suffix = f"__{chart}" if chart and chart != "line" else ""
    filename = (
        f"{input_path.stem}__{cpu_label}__{metric_label}{chart_suffix}."
        f"{extension}"
    )
    if output_dir is not None:
        return output_dir / filename
    return input_path.with_name(filename)


def build_comparison_output_path(
    input_paths: Sequence[Path],
    labels: Sequence[str],
    cpu_ids: Sequence[int],
    left_field: str,
    right_field: Optional[str],
    preset: Optional[str],
    output_dir: Optional[Path],
    extension: str,
    *,
    fields: Optional[Sequence[str]] = None,
) -> Path:
    if not input_paths:
        raise ValueError("At least one input path is required.")
    if not cpu_ids:
        raise ValueError("At least one CPU ID is required.")
    cpu_label = cpu_selection_label(cpu_ids)
    metric_label = (
        cpu_panels_metric_label(fields, preset)
        if fields is not None
        else cpu_metric_label(left_field, right_field, preset)
    )
    filename = (
        f"compare__{comparison_label_component(labels)}__"
        f"{cpu_label}__{metric_label}.{extension}"
    )
    if output_dir is not None:
        return output_dir / filename
    return input_paths[0].with_name(filename)


def list_fields(series: CpuSeriesData) -> None:
    print("Available numeric CPU fields:")
    for field in series.numeric_fields:
        print(f"  {field_list_label(field)}")


def list_cpus(series: CpuSeriesData) -> None:
    print("Available CPU IDs:")
    print("  " + ",".join(str(cpu) for cpu in series.cpu_ids))


def build_cpu_overview(series: CpuSeriesData,
                       cpu_ids: Optional[Sequence[int]] = None
                       ) -> Tuple[List[str], List[str]]:
    """Return default CPU overview fields and labels of skipped fields.

    When *cpu_ids* is supplied, field availability is evaluated only for
    those CPUs so a selection such as ``-c core`` or report ``-c`` does not
    inherit overview fields that only other CPUs provide.
    """
    available = set(field_candidates(series))
    target_cpu_ids = list(series.cpu_ids if cpu_ids is None else cpu_ids)
    fields: List[str] = []
    skipped: List[str] = []
    for field, label in CPU_OVERVIEW_FIELDS:
        if field in available and entity_has_field_data(
            series, target_cpu_ids, field
        ):
            fields.append(field)
        else:
            skipped.append(label)
    if not fields:
        raise SystemExit(
            "The export does not contain any numeric data for the CPU "
            "overview (Freq, Busy%, IPC). Use --preset or --y/--y1..--y10, "
            "or --list-fields."
        )
    return fields, skipped


def choose_cpu_overview_primary(series: CpuSeriesData,
                                cpu_ids: Sequence[int],
                                fields: Sequence[str]) -> str:
    """Choose the overview primary field with the widest CPU coverage."""
    if not fields:
        raise SystemExit("No CPU overview fields are available.")
    target_ids = list(cpu_ids)
    coverage = {
        field: sum(
            1 for cpu_id in target_ids
            if entity_has_field_data(series, [cpu_id], field)
        )
        for field in fields
    }
    best = max(coverage.values())
    if "busy_percent" in fields and coverage["busy_percent"] == best:
        return "busy_percent"
    for field in fields:
        if coverage[field] == best:
            return field
    return fields[0]


def format_group_name(group_label: str, group_value: object, *,
                      raw_labels: bool = True) -> str:
    if group_label == "core" and isinstance(group_value, tuple):
        package, core = group_value
        if not raw_labels:
            return f"Pkg {package} / Core {core}"
        return f"pkg{package}/core{core}"
    if group_label == "node" and not raw_labels:
        return f"Node {group_value}"
    if not raw_labels:
        return f"{group_label} {group_value}"
    return f"{group_label}{group_value}"


def group_series_label(input_label: Optional[str],
                       group_label: str,
                       group_value: object,
                       field: str) -> str:
    label = f"{format_group_name(group_label, group_value)}:{field}"
    return f"{input_label}:{label}" if input_label else label


def group_series_display_label(input_label: Optional[str],
                               group_label: str,
                               group_value: object,
                               field: str, *,
                               raw_labels: bool) -> str:
    if raw_labels:
        return group_series_label(
            input_label, group_label, group_value, field
        )
    label = (
        f"{format_group_name(group_label, group_value, raw_labels=False)}"
        f" · {field_display_label(field)}"
    )
    return f"{input_label} · {label}" if input_label else label


def plot_cpu_series(series: CpuSeriesData,
                    cpu_ids: Sequence[int],
                    left_field: str,
                    right_field: Optional[str],
                    output_path: Path,
                    title: Optional[str],
                    smooth_window: int,
                    *,
                    input_label: Optional[str] = None,
                    raw_labels: bool = False,
                    extra_fields: Sequence[str] = ()) -> None:
    fields_by_panel = [left_field]
    if right_field:
        fields_by_panel.append(right_field)
    fields_by_panel.extend(extra_fields)
    plt, mdates, fig, axes = new_panel_axes(
        series.x_label, len(fields_by_panel)
    )
    color_map = plt.get_cmap("tab20")
    panel_handles, panel_labels = [], []

    for axis, field in zip(axes, fields_by_panel):
        handles, labels = [], []
        for index, cpu_id in enumerate(cpu_ids):
            if not entity_has_field_data(series, [cpu_id], field):
                continue
            plot_series_line(
                axis, handles, labels, series.x_values,
                extract_series(series.samples, cpu_id, field), smooth_window,
                label=cpu_series_display_label(
                    input_label, cpu_id, field, raw_labels=raw_labels
                ),
                color=color_map(index % 20),
                linewidth=1.8,
                linestyle=comparison_line_style(index // 20),
            )
        axis.set_ylabel(field_axis_label([field], raw_labels=raw_labels))
        panel_handles.append(handles)
        panel_labels.append(labels)

    finish_panel_plot(
        fig, plt, mdates, axes, series.x_values,
        panel_handles, panel_labels, title or "CPU",
        output_path, save_figure,
        strip_field_suffix=len(fields_by_panel) > 1,
    )


def plot_cpu_comparison(
    series_list: Sequence[CpuSeriesData],
    labels: Sequence[str],
    cpu_ids: Sequence[int],
    left_field: str,
    right_field: Optional[str],
    output_path: Path,
    title: Optional[str],
    smooth_window: int,
    sources: Optional[Sequence[Path]] = None,
    raw_labels: bool = False,
    align: str = "elapsed",
    extra_fields: Sequence[str] = (),
) -> None:
    """Overlay the same CPU set from multiple captures."""
    if len(series_list) != len(labels):
        raise ValueError("labels must match series_list.")
    aligned_x, x_label = align_comparison_x_axes(
        series_list, sources, align=align
    )
    comparison_x = [value for values in aligned_x for value in values]
    fields_by_panel = [left_field]
    if right_field:
        fields_by_panel.append(right_field)
    fields_by_panel.extend(extra_fields)
    plt, mdates, fig, axes = new_panel_axes(
        x_label, len(fields_by_panel)
    )
    color_map = plt.get_cmap("tab20")
    panel_handles, panel_labels = [], []

    for axis, field in zip(axes, fields_by_panel):
        handles, legend_labels = [], []
        for cpu_index, cpu_id in enumerate(cpu_ids):
            for input_index, (series, input_label) in enumerate(
                zip(series_list, labels)
            ):
                if not entity_has_field_data(series, [cpu_id], field):
                    continue
                plot_series_line(
                    axis, handles, legend_labels, aligned_x[input_index],
                    extract_series(series.samples, cpu_id, field),
                    smooth_window,
                    label=cpu_series_display_label(
                        input_label, cpu_id, field, raw_labels=raw_labels
                    ),
                    color=color_map(cpu_index % 20),
                    linewidth=1.8,
                    linestyle=comparison_line_style(input_index),
                )
        axis.set_ylabel(field_axis_label([field], raw_labels=raw_labels))
        panel_handles.append(handles)
        panel_labels.append(legend_labels)

    finish_panel_plot(
        fig, plt, mdates, axes, comparison_x,
        panel_handles, panel_labels, title or "CPU — comparison",
        output_path, save_figure,
        strip_field_suffix=len(fields_by_panel) > 1,
    )


def plot_group_series(series: CpuSeriesData,
                      groups: Dict[object, List[int]],
                      group_label: str,
                      left_field: str,
                      right_field: Optional[str],
                      output_path: Path,
                      title: Optional[str],
                      smooth_window: int,
                      aggregate_mode: str,
                      *,
                      input_label: Optional[str] = None,
                      raw_labels: bool = False,
                      extra_fields: Sequence[str] = ()) -> None:
    fields_by_panel = [left_field]
    if right_field:
        fields_by_panel.append(right_field)
    fields_by_panel.extend(extra_fields)
    plt, mdates, fig, axes = new_panel_axes(
        series.x_label, len(fields_by_panel)
    )
    color_map = plt.get_cmap("tab20")
    ordered_group_values = sort_entity_keys(groups.keys())
    panel_handles, panel_labels = [], []

    for axis, field in zip(axes, fields_by_panel):
        handles, labels = [], []
        for index, group_value in enumerate(ordered_group_values):
            if not entity_has_field_data(
                series, groups[group_value], field
            ):
                continue
            plot_series_line(
                axis, handles, labels, series.x_values,
                aggregate_group_series(
                    series.samples, groups[group_value], field,
                    aggregate_mode,
                ),
                smooth_window,
                label=group_series_display_label(
                    input_label, group_label, group_value, field,
                    raw_labels=raw_labels,
                ),
                color=color_map(index % 20),
                linewidth=1.8,
                linestyle=comparison_line_style(index // 20),
            )
        axis.set_ylabel(field_axis_label([field], raw_labels=raw_labels))
        panel_handles.append(handles)
        panel_labels.append(labels)

    finish_panel_plot(
        fig, plt, mdates, axes, series.x_values,
        panel_handles, panel_labels, title or "CPU",
        output_path, save_figure,
        strip_field_suffix=len(fields_by_panel) > 1,
    )


HEATMAP_MAX_COLUMNS = 720


def _chart_entity_order(series: CpuSeriesData,
                        cpu_ids: Sequence[int],
                        groups: Dict[object, List[int]],
                        group_label: Optional[str]) -> List[object]:
    if group_label is not None:
        return list(sort_entity_keys(groups.keys()))
    return sorted(cpu_ids)


def _chart_entity_values(series: CpuSeriesData,
                         entity: object,
                         field: str,
                         groups: Dict[object, List[int]],
                         group_label: Optional[str],
                         aggregate_mode: str) -> List[float]:
    if group_label is None:
        return extract_series(series.samples, int(entity), field)
    return aggregate_group_series(
        series.samples, groups[entity], field, aggregate_mode
    )


def _chart_entity_label(entity: object,
                        group_label: Optional[str],
                        raw_labels: bool) -> str:
    if group_label is None:
        return f"cpu{entity}" if raw_labels else f"CPU {entity}"
    return format_group_name(group_label, entity, raw_labels=raw_labels)


def _average_chart_entities(series: CpuSeriesData,
                            entities: Sequence[object],
                            groups: Dict[object, List[int]],
                            group_label: Optional[str],
                            field: str,
                            aggregate_mode: str) -> List[object]:
    """Order entities by descending average of *field* for stable visuals."""
    decorated = []
    for index, entity in enumerate(entities):
        values = _finite_values(_chart_entity_values(
            series, entity, field, groups, group_label,
            aggregate_mode,
        ))
        average = (
            sum(values) / len(values) if values else float("-inf")
        )
        decorated.append((entity, index, average))
    decorated.sort(key=lambda item: (-item[2], item[1]))
    return [entity for entity, _index, _average in decorated]


def _chart_colors(plt, count: int) -> List[object]:
    name = "tab10" if count <= 10 else "tab20"
    color_map = plt.get_cmap(name)
    size = 10 if count <= 10 else 20
    return [color_map(index % size) for index in range(count)]


def _heatmap_numeric_x(x_values: Sequence[object], mdates) -> List[float]:
    if x_values and all(
        isinstance(value, datetime) for value in x_values
    ):
        return [float(value) for value in mdates.date2num(list(x_values))]
    numeric: List[float] = []
    for value in x_values:
        try:
            numeric.append(float(value))
        except (TypeError, ValueError) as exc:
            raise SystemExit(
                f"Cannot place heatmap time values of type "
                f"{type(value).__name__} on an axis."
            ) from exc
    return numeric


def _heatmap_matrix(x_values: Sequence[object],
                    rows: Sequence[Sequence[float]],
                    mdates,
                    max_columns: int = HEATMAP_MAX_COLUMNS):
    """Downsample wide captures by averaging each time bucket per row."""
    import numpy as np

    numeric_x = _heatmap_numeric_x(x_values, mdates)
    total = len(numeric_x)
    if total == 0:
        raise SystemExit("No samples are available for the heatmap.")
    if total <= max_columns:
        width = 1
        columns = total
    else:
        width = (total + max_columns - 1) // max_columns
        columns = (total + width - 1) // width
    matrix = np.full((len(rows), columns), np.nan, dtype=float)
    for column in range(columns):
        start = column * width
        end = min(start + width, total)
        for row_index, values in enumerate(rows):
            bucket = [
                value for value in values[start:end]
                if math.isfinite(value)
            ]
            if bucket:
                matrix[row_index, column] = sum(bucket) / len(bucket)
    if total == 1:
        left, right = numeric_x[0] - 0.5, numeric_x[0] + 0.5
    else:
        step = (numeric_x[-1] - numeric_x[0]) / (total - 1)
        if step == 0:
            step = 1.0
        left = numeric_x[0] - step / 2
        right = numeric_x[-1] + step / 2
    return matrix, left, right


def plot_cpu_heatmap(series: CpuSeriesData,
                     cpu_ids: Sequence[int],
                     groups: Dict[object, List[int]],
                     group_label: Optional[str],
                     field: str,
                     output_path: Path,
                     title: Optional[str],
                     *,
                     aggregate_mode: str = "avg",
                     raw_labels: bool = False) -> None:
    """Draw CPU (or group) x time heatmap for one numeric field."""
    plt, mdates = load_plotting_modules()
    import numpy as np

    entities = _chart_entity_order(series, cpu_ids, groups, group_label)
    if not entities:
        raise SystemExit("No CPUs or groups are available for the heatmap.")
    rows = [
        _chart_entity_values(
            series, entity, field, groups, group_label, aggregate_mode
        )
        for entity in entities
    ]
    matrix, left, right = _heatmap_matrix(series.x_values, rows, mdates)
    masked = np.ma.masked_invalid(matrix)
    row_count = len(entities)
    height = max(4.5, min(18.0, 0.34 * row_count + 2.6))
    fig, axis = plt.subplots(figsize=(14, height))
    color_map = plt.get_cmap("viridis").with_extremes(bad="#e5e7eb")
    image = axis.imshow(
        masked,
        aspect="auto",
        interpolation="nearest",
        cmap=color_map,
        origin="upper",
        extent=(left, right, row_count - 0.5, -0.5),
    )
    colorbar = fig.colorbar(image, ax=axis, pad=0.015)
    colorbar.set_label(field_axis_label([field], raw_labels=raw_labels))
    labels = [
        _chart_entity_label(entity, group_label, raw_labels)
        for entity in entities
    ]
    if row_count > 32:
        step = max(1, row_count // 20)
        ticks = list(range(0, row_count, step))
        if ticks[-1] != row_count - 1:
            ticks.append(row_count - 1)
        axis.set_yticks(ticks)
        axis.set_yticklabels(
            [labels[index] for index in ticks], fontsize="small"
        )
    else:
        axis.set_yticks(range(row_count))
        axis.set_yticklabels(labels)
    axis.set_ylabel(
        "CPU" if group_label is None else group_label.capitalize()
    )
    configure_time_axis(axis, series.x_values, mdates)
    axis.set_xlabel(series.x_label)
    finish_standalone_plot(
        fig, plt,
        title or f"CPU {field_display_label(field)} heatmap",
        output_path, save_figure,
    )


def plot_cpu_bar(series: CpuSeriesData,
                 cpu_ids: Sequence[int],
                 groups: Dict[object, List[int]],
                 group_label: Optional[str],
                 field: str,
                 output_path: Path,
                 title: Optional[str],
                 *,
                 aggregate_mode: str = "avg",
                 raw_labels: bool = False) -> None:
    """Draw a horizontal ranking bar chart (average with min-max whisker)."""
    plt, _mdates = load_plotting_modules()
    entities = _chart_entity_order(series, cpu_ids, groups, group_label)
    entities = _average_chart_entities(
        series, entities, groups, group_label, field, aggregate_mode
    )
    labels: List[str] = []
    averages: List[float] = []
    minimums: List[float] = []
    maximums: List[float] = []
    for entity in entities:
        values = _finite_values(_chart_entity_values(
            series, entity, field, groups, group_label, aggregate_mode
        ))
        if not values:
            continue
        labels.append(_chart_entity_label(entity, group_label, raw_labels))
        averages.append(sum(values) / len(values))
        minimums.append(min(values))
        maximums.append(max(values))
    if not averages:
        raise SystemExit(
            f"Field '{field}' has no numeric values for the bar chart."
        )
    count = len(averages)
    fig, axis = plt.subplots(
        figsize=(12, max(4.0, min(22.0, 0.42 * count + 2.0)))
    )
    positions = list(range(count))
    lower = [avg - low for avg, low in zip(averages, minimums)]
    upper = [high - avg for avg, high in zip(averages, maximums)]
    axis.barh(
        positions,
        averages,
        height=0.62,
        color=_chart_colors(plt, count),
        alpha=0.82,
        edgecolor="#374151",
        xerr=[lower, upper],
        error_kw={"ecolor": "#4b5563", "capsize": 3, "elinewidth": 1},
    )
    axis.set_yticks(positions)
    axis.set_yticklabels(
        labels, fontsize="small" if count > 24 else "medium"
    )
    axis.invert_yaxis()
    axis.set_xlabel(field_axis_label([field], raw_labels=raw_labels))
    axis.grid(True, axis="x", linestyle="--", alpha=0.35)
    axis.set_axisbelow(True)
    low, high = min(minimums), max(maximums)
    span = high - low
    left = 0.0 if low >= 0 else low - (span * 0.05 if span > 0 else 1.0)
    right = high + (span * 0.18 if span > 0 else 1.0)
    axis.set_xlim(left, right)
    offset = span * 0.015 if span > 0 else 0.02
    for position, average in zip(positions, averages):
        axis.text(
            average - offset, position, format_stat_number(average),
            va="center", ha="right",
            fontsize="x-small" if count > 16 else "small",
            color="#111827",
        )
    finish_standalone_plot(
        fig, plt,
        title or f"CPU {field_display_label(field)} ranking",
        output_path, save_figure,
    )


def plot_cpu_box(series: CpuSeriesData,
                 cpu_ids: Sequence[int],
                 groups: Dict[object, List[int]],
                 group_label: Optional[str],
                 fields: Sequence[str],
                 output_path: Path,
                 title: Optional[str],
                 *,
                 primary_field: Optional[str] = None,
                 aggregate_mode: str = "avg",
                 raw_labels: bool = False) -> None:
    """Draw box-and-whisker distributions per CPU/group for each field."""
    fields = [field for field in fields if field]
    if not fields:
        raise ValueError("At least one field is required.")
    plt, fig, axes = new_distribution_axes(len(fields))
    entities = _chart_entity_order(series, cpu_ids, groups, group_label)
    entities = _average_chart_entities(
        series, entities, groups, group_label,
        primary_field or fields[0], aggregate_mode,
    )
    colors = _chart_colors(plt, len(entities))
    color_by_entity = {
        entity: colors[index % len(colors)]
        for index, entity in enumerate(entities)
    }
    for axis, field in zip(axes, fields):
        kept_entities: List[object] = []
        labels: List[str] = []
        datasets: List[List[float]] = []
        for entity in entities:
            values = _finite_values(_chart_entity_values(
                series, entity, field, groups, group_label, aggregate_mode
            ))
            if not values:
                continue
            kept_entities.append(entity)
            labels.append(_chart_entity_label(
                entity, group_label, raw_labels
            ))
            datasets.append(values)
        if not datasets:
            axis.text(
                0.5, 0.5, "No numeric data",
                ha="center", va="center", transform=axis.transAxes,
                color="#6b7280",
            )
            axis.set_ylabel(field_axis_label([field], raw_labels=raw_labels))
            continue
        positions = list(range(1, len(datasets) + 1))
        box = axis.boxplot(
            datasets,
            positions=positions,
            widths=0.55,
            patch_artist=True,
            showfliers=True,
            flierprops={
                "marker": ".",
                "markersize": 2.5,
                "alpha": 0.45,
                "linestyle": "none",
            },
            medianprops={"color": "#111827", "linewidth": 1.4},
            whiskerprops={"color": "#4b5563"},
            capprops={"color": "#4b5563"},
            boxprops={"edgecolor": "#374151"},
        )
        for entity, patch in zip(kept_entities, box["boxes"]):
            patch.set_facecolor(color_by_entity[entity])
            patch.set_alpha(0.65)
        axis.set_xticks(positions)
        axis.set_xticklabels(
            labels,
            rotation=30 if len(labels) > 1 else 0,
            ha="right" if len(labels) > 1 else "center",
            fontsize="small" if len(labels) > 12 else "medium",
        )
        axis.set_ylabel(field_axis_label([field], raw_labels=raw_labels))
        axis.grid(True, axis="y", linestyle="--", alpha=0.35)
        axis.set_axisbelow(True)
    finish_standalone_plot(
        fig, plt,
        title or "CPU distributions", output_path, save_figure,
    )


CPU_HELP_EPILOG = """\
Common tasks:
  armstat --with-cpu -f json -o cpus.json -i 1 -n 60
  armstat-plot cpu cpus.json
  armstat-plot cpu cpus.json --preset busy -c 0-3
  armstat-plot cpu cpus.json --preset freq -c 0-3
  armstat-plot cpu cpus.json --preset ipc -c 0-3
  armstat-plot cpu cpus.json --preset hotspot
  armstat-plot cpu cpus.json --preset busy --chart heatmap
  armstat-plot cpu cpus.json --preset busy --chart bar --top 8
  armstat-plot cpu cpus.json --preset freq --chart box -c 0-3
  armstat-plot cpu cpus.json --y1 freq --y2 busy_percent --y3 ipc
  armstat-plot cpu cpus.json --last 5
  armstat-plot cpu cpus.json --list-fields
  armstat-plot cpu cpus.json --list-cpus

With no --preset/--y, the available Freq, Busy%, and IPC overview is plotted;
without -c/--cpu, --top, or --group-by, plots with more than 8 CPUs select the
top 8: the default overview and hotspot rank by max of the primary field,
other plots by avg (or --rank-by). The title records the rule.
--y/--y1 selects the first panel and --y2..--y10 add up to nine more panels
(ten total; 6-10 panels use two columns of up to five). Legends use
human-readable names. Advanced: --raw-labels restores raw field IDs for
machine-oriented workflows.

Preset captures:
  freq, busy       armstat --with-cpu -f json -o cpus.json ...
  ipc              armstat -p cycles,instructions --with-cpu ... (PMU access)
  hotspot          CPU Busy%+Freq panels, top 8 by max (single input)
CPU rows never carry temperature (summary temp0..temp15). Plot summary
temperature with armstat-plot summary --preset temp; CPU LPI states are
available as lpi0..lpi7.

Selection and limits:
  -c/--cpu selects CPUs like armstat -c: IDs/ranges (0,1,4-7 or 0..3), or
  standalone 'core'/'package' for a single input (first CPU per group; this
  selects representatives, it does not aggregate). Requested IDs absent from
  the export are skipped with a warning.
  Without -c/--cpu, --top, or --group-by, plots with more than 8 CPUs
  automatically select the top 8; the default overview and hotspot rank by max
  of the primary field, other plots by avg (or --rank-by). The title records
  the rule. Use -c/--cpu, --top N, or --group-by to override; explicit
  selections and groups may exceed 8. A warning is printed when the
  estimated line count exceeds 24 (entities x fields, or x inputs for
  comparisons).
  --y2..--y10 use separate stacked panels, not second y-axes.
  --group-by and --top are single-input only.

Extensions (optional):
  --chart line|heatmap|bar|box
                           line (default) draws time-series panels; heatmap
                           draws CPU/group x time rows for the selected field
                           (no automatic top-8, so all CPUs are visible); bar
                           ranks CPUs/groups by average with min-max whiskers;
                           box draws per-CPU/group distributions for the
                           selected field panels. Non-line charts are
                           single-input and do not use --smooth. heatmap/bar
                           use one field (default Busy%); box supports
                           multiple fields.
  --rank-by avg|max|last   Ranking value for --top (default avg; max for
                           hotspot and default overview). --rank-by normally
                           requires --top, or tunes an automatic top-8
                           selection.
  --group-by node|core [--aggregate avg|max|min]
                           Aggregate CPUs into groups (single input; default
                           aggregate avg).
  --stats                  Print min/avg/max/p95 + peak and a top-N ranking.
  --raw-labels             Restore raw machine field IDs (advanced).
  --preset hotspot         CPU Busy%+Freq panels, top 8 by max (single input;
                           --top/-c/--cpu/--group-by override the default selection).
  Multiple INPUTs          Compare captures: strict fields, default elapsed
                           alignment (--align wall for absolute time), one
                           --label per input, at most 4 inputs x 8 CPUs.

Option conventions:
  Long options ignore case and treat '-' and '_' as equivalent, as in armstat
  (--raw-labels/--raw_labels, --output-dir/--output_dir). Short options are
  case-sensitive. -o/--out/--output writes the image; -f/--format chooses
  png/svg/pdf; -l/--list lists numeric fields (alias of --list-fields) while
  --list-cpus lists CPUs; -? prints help. Preset names and choice values are
  case-insensitive.

Time window:
  A whole-second --end-time includes that entire second; add fractional seconds
  for an exact instant. An ISO date-only --end-time covers that whole local
  calendar day.
  --sample-range is applied before the time window.
  --last N keeps only the last N samples after --sample-range and the time
  window.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot one armstat per-CPU export as time-series charts, a "
            "heatmap, a ranking bar chart, or box plots. JSON, NDJSON, and "
            "current CSV exports carry timestamps. With no --preset/--y, the "
            "available Freq, Busy%, and IPC overview is plotted. Without "
            "-c/--cpu, --top, or --group-by, more than 8 CPUs select the top "
            "8 for line/bar/box charts (max of the primary field for the "
            "default overview/hotspot, avg for other plots); heatmaps show "
            "all selected CPUs unless --top is given."
        ),
        epilog=CPU_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "inputs", nargs="+", metavar="INPUT",
        help=(
            "CPU JSON, NDJSON, or CSV exported by armstat. Multiple inputs "
            "enable comparison (extension)."
        ),
    )
    add_label_and_recovery_arguments(parser)
    add_preset_argument(
        parser, PRESET_NAMES,
        "freq, busy, ipc, or hotspot",
        value_type=parse_cpu_preset,
    )
    add_chart_argument(
        parser, ("line", "heatmap", "bar", "box"),
        "line (time-series panels, default), heatmap (CPU/group x time), "
        "bar (ranking bar chart), or box (per-CPU/group distributions)",
    )
    parser.add_argument(
        "-c", "--cpu", dest="cpu_filter", metavar="CPU",
        help=(
            "Select CPUs like armstat -c: IDs/ranges such as 0,1,4-7 or 0..3. "
            "For a single input, standalone 'core' or 'package' selects the "
            "first CPU in each group (representatives, not aggregation). "
            "Requested IDs absent from the export are skipped with a warning. "
            "Strongly recommended on large systems."
        ),
    )
    parser.add_argument(
        "--top", type=positive_int, metavar="N",
        help=(
            "Select the top N CPUs or groups after -c/--cpu and --group-by; "
            "single input only. Ranked by --rank-by (default avg; max for "
            "hotspot and default overview)."
        ),
    )
    parser.add_argument(
        "--group-by",
        choices=GROUP_BY_CHOICES,
        type=casefold_choice,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--aggregate",
        choices=AGGREGATE_CHOICES,
        type=casefold_choice,
        default="avg",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--rank-by",
        choices=("avg", "max", "last"),
        type=casefold_choice,
        default=None,
        help=argparse.SUPPRESS,
    )
    add_metric_output_arguments(parser, "CPU")
    parser.add_argument(
        "--list-cpus",
        action="store_true",
        help="List CPU IDs available in the single input and exit",
    )
    add_help_alias(parser)
    return parse_plot_args(parser)


def _validate_mode_options(args, multiple_inputs):
    chart = getattr(args, "chart", "line")
    if multiple_inputs and chart != "line":
        raise SystemExit(
            f"--chart {chart} only supports a single input; comparison "
            "plots are line-only. Plot each capture separately."
        )
    if multiple_inputs and (args.list_fields or args.list_cpus):
        raise SystemExit(
            "--list-fields and --list-cpus only support a single input. "
            "Inspect each capture separately."
        )
    if multiple_inputs and cpu_filter_keyword(args.cpu_filter) is not None:
        raise SystemExit(
            "-c/--cpu core/package only supports a single input; each "
            "capture can resolve a different CPU inventory. Pass explicit CPU "
            "IDs to compare captures."
        )
    if multiple_inputs and args.group_by is not None:
        raise SystemExit(
            "--group-by is not supported with multiple inputs; comparisons "
            "overlay the same CPU set. Compare captures separately for "
            "grouped plots, or omit --group-by to overlay CPU series."
        )
    if multiple_inputs and args.top is not None:
        raise SystemExit(
            "--top is not supported with multiple inputs because ranking is "
            "per capture. Use -c/--cpu to choose the CPUs to compare, or "
            "plot captures separately."
        )
    if multiple_inputs and args.preset == "hotspot":
        raise SystemExit(
            "The 'hotspot' preset is single-input only because it ranks and "
            "selects CPUs per capture. Use --y/--y1..--y10 with -c/--cpu for "
            "a comparison."
        )
    if multiple_inputs and args.rank_by not in (None, "avg"):
        raise SystemExit(
            "--rank-by is only meaningful together with --top, which is not "
            "supported with multiple inputs."
        )


def _load_projection_options(args):
    if args.list_fields or args.list_cpus:
        return None, None, None
    keyword = cpu_filter_keyword(args.cpu_filter)
    cpu_filter = None if keyword is not None else parse_cpu_list(
        args.cpu_filter
    )
    fields = None
    if args.preset:
        fields = [
            field for field in PRESETS[args.preset][:2] if field
        ]
    else:
        requested = requested_y_fields(args)
        if requested:
            fields = requested
    if fields is not None:
        topology_fields: List[str] = []
        if args.group_by == "core" or keyword == "core":
            topology_fields.extend(("package", "core"))
        if args.group_by == "node":
            topology_fields.append("node")
        if keyword == "package":
            topology_fields.append("package")
        for field in topology_fields:
            if field not in fields:
                fields.append(field)
    return cpu_filter, fields, keyword


def _load_series(args, input_paths, cpu_filter, fields):
    return [
        load_cpu_series(
            path, args.sample_range, cpu_filter=cpu_filter, fields=fields,
            start_time=args.start_time, end_time=args.end_time,
            recover_tail=args.recover_tail,
            last=getattr(args, "last", None),
        )
        for path in input_paths
    ]


def _resolve_comparison_fields(args, input_paths, series_list):
    raw_labels = getattr(args, "raw_labels", False)
    if args.preset:
        left, right, title = resolve_common_preset(
            series_list, input_paths, args.preset
        )
        fields = [left]
        if right:
            fields.append(right)
        return fields, f"{title} — comparison"
    requested = requested_y_fields(args)
    if not requested:
        require_plot_field(args, PRESET_NAMES)
    fields = [
        resolve_common_field(
            requested_field, series_list, input_paths, kind="cpu"
        )
        for requested_field in requested
    ]
    return fields, cpu_panels_title(
        fields, comparison=True, raw_labels=raw_labels
    )


def _filter_comparison_cpus(series_list, cpu_ids, left_field):
    skipped_cpu_ids = [
        cpu_id for cpu_id in cpu_ids
        if not any(
            entity_has_field_data(item, [cpu_id], left_field)
            for item in series_list
        )
    ]
    if skipped_cpu_ids:
        print(
            f"Warning: skipping CPUs with no numeric '{left_field}' data "
            f"in any input: {format_bounded_list(skipped_cpu_ids)}",
            file=sys.stderr,
        )
    skipped_ids = set(skipped_cpu_ids)
    cpu_ids = [cpu_id for cpu_id in cpu_ids if cpu_id not in skipped_ids]
    if not cpu_ids:
        raise SystemExit(
            f"Field '{left_field}' has no numeric values for the common "
            "CPUs and selected sample/time window."
        )
    return cpu_ids


def _check_comparison_fields(series_list, labels, cpu_ids, fields):
    for field in fields:
        missing = []
        for series_item, input_label in zip(series_list, labels):
            for cpu_id in cpu_ids:
                if not entity_has_field_data(
                    series_item, [cpu_id], field
                ):
                    missing.append(f"{input_label} · CPU {cpu_id}")
        if missing:
            print(
                f"Warning: skipping '{field}' lines with no numeric data: "
                f"{format_bounded_list(missing)}",
                file=sys.stderr,
            )
        if not any(
            entity_has_field_data(item, cpu_ids, field)
            for item in series_list
        ):
            raise SystemExit(
                f"Field '{field}' has no numeric values for the selected "
                "CPUs and sample range."
            )


def _prepare_comparison(args, input_paths, labels, series_list):
    require_comparable_x_axes(series_list, input_paths)
    cpu_ids = select_comparison_cpu_ids(
        series_list, input_paths, args.cpu_filter
    )
    fields, default_title = _resolve_comparison_fields(
        args, input_paths, series_list
    )
    cpu_ids = _filter_comparison_cpus(series_list, cpu_ids, fields[0])
    if len(cpu_ids) > 8:
        raise SystemExit(
            f"The comparison contains {len(cpu_ids)} common CPUs, exceeding "
            "the comparison limit of 8. Narrow it with -c/--cpu, or "
            "compare captures separately."
        )
    _check_comparison_fields(
        series_list, labels, cpu_ids, fields
    )
    return cpu_ids, fields, default_title


def _comparison_output_path(args, input_paths, labels, cpu_ids, fields):
    left_field = fields[0]
    right_field = fields[1] if len(fields) > 1 else None
    return resolve_output_path(
        args,
        lambda output_dir: build_comparison_output_path(
            input_paths, labels, cpu_ids, left_field, right_field,
            args.preset, output_dir, args.format, fields=fields,
        ),
    )


def _run_comparison_mode(args, input_paths, labels, series_list):
    if args.rank_by is None:
        args.rank_by = "avg"
    cpu_ids, fields, default_title = _prepare_comparison(
        args, input_paths, labels, series_list
    )
    left_field = fields[0]
    right_field = fields[1] if len(fields) > 1 else None
    extra_fields = fields[2:]
    _warn_if_many_lines(
        args, len(cpu_ids), "CPUs",
        input_count=len(series_list),
        fields=len(fields),
    )
    output_path = _comparison_output_path(
        args, input_paths, labels, cpu_ids, fields
    )
    plot_cpu_comparison(
        series_list, labels, cpu_ids, left_field, right_field,
        output_path, args.title or default_title, args.smooth,
        sources=input_paths,
        raw_labels=getattr(args, "raw_labels", False),
        align=getattr(args, "align", "elapsed"),
        extra_fields=extra_fields,
    )
    if args.stats:
        print_cpu_comparison_stats(
            series_list, labels, cpu_ids, fields,
            raw_labels=getattr(args, "raw_labels", False),
        )
    return output_path


def _resolve_single_fields(args, series):
    if args.preset:
        left, right, title = resolve_preset(series, args.preset)
        fields = [left]
        if right:
            fields.append(right)
        return fields, title
    requested = requested_y_fields(args)
    if not requested:
        require_plot_field(args, PRESET_NAMES)
    fields = [
        resolve_field_name(
            requested_field, field_candidates(series), kind="cpu"
        )
        for requested_field in requested
    ]
    return fields, cpu_panels_title(
        fields, group_by=args.group_by,
        raw_labels=getattr(args, "raw_labels", False),
    )


def _warn_if_many_lines(args, entity_count: int, kind: str, *,
                        input_count: int = 1,
                        fields: int = 1) -> None:
    lines = entity_count * input_count * fields
    if lines <= LINE_COUNT_WARNING_LIMIT:
        return
    print(
        f"Warning: this plot can draw up to {lines} lines "
        f"({entity_count} {kind} × {input_count} input(s) × {fields} "
        "field(s)); narrow with -c/--cpu/--top, use fewer y panels, or split "
        "the capture into smaller plots.",
        file=sys.stderr,
    )


def _filter_and_rank_cpus(args, series, cpu_ids, left_field):
    cpu_ids, skipped_cpu_ids = filter_cpu_ids_with_data(
        series, cpu_ids, left_field
    )
    if skipped_cpu_ids:
        print(
            f"Warning: skipping CPUs with no numeric '{left_field}' data: "
            f"{format_bounded_list(skipped_cpu_ids)}",
            file=sys.stderr,
        )
    if not cpu_ids:
        raise SystemExit(
            f"Field '{left_field}' has no numeric values for the selected CPUs "
            "and sample range."
        )
    cpu_ids = apply_top_selection(
        series, cpu_ids, left_field, args.top, args.rank_by
    )
    if (
        args.top is None
        and not args.cpu_filter
        and len(cpu_ids) > DEFAULT_CPU_PLOT_LIMIT
        and getattr(args, "chart", "line") != "heatmap"
    ):
        raise SystemExit(
            f"The export contains {len(cpu_ids)} CPUs. Narrow the plot with "
            "-c/--cpu or --top, or group with --group-by."
        )
    return cpu_ids


def _filter_and_rank_groups(args, series, groups, group_label, left_field):
    groups, skipped_groups = filter_groups_with_data(
        series, groups, left_field
    )
    if skipped_groups:
        skipped_names = [
            format_group_name(
                group_label, value,
                raw_labels=getattr(args, "raw_labels", False),
            )
            for value in skipped_groups
        ]
        print(
            f"Warning: skipping groups with no numeric '{left_field}' data: "
            f"{format_bounded_list(skipped_names)}",
            file=sys.stderr,
        )
    if not groups:
        raise SystemExit(
            f"Field '{left_field}' has no numeric values for the selected "
            "CPU groups and sample range."
        )
    groups = apply_top_group_selection(
        series, groups, left_field, args.top, args.rank_by, args.aggregate
    )
    return groups


def _select_single_entities(args, series, cpu_ids, left_field):
    groups, group_label = build_cpu_groups(series, cpu_ids, args.group_by)
    if group_label is None:
        cpu_ids = _filter_and_rank_cpus(args, series, cpu_ids, left_field)
    else:
        groups = _filter_and_rank_groups(
            args, series, groups, group_label, left_field
        )
    return list(cpu_ids), groups, group_label


def _warn_single_fields(series, fields, primary_field, cpu_ids, groups,
                        group_label, *, raw_labels: bool = False):
    for field in fields:
        if field == primary_field:
            continue
        if group_label is None:
            missing = [
                cpu_id for cpu_id in cpu_ids
                if not entity_has_field_data(series, [cpu_id], field)
            ]
            if missing:
                print(
                    f"Warning: skipping '{field}' lines with no numeric "
                    f"data for CPUs: {format_bounded_list(missing)}",
                    file=sys.stderr,
                )
            continue
        missing_groups = [
            group_value for group_value in sort_entity_keys(groups)
            if not entity_has_field_data(
                series, groups[group_value], field
            )
        ]
        if missing_groups:
            missing_names = [
                format_group_name(
                    group_label, value, raw_labels=raw_labels
                )
                for value in missing_groups
            ]
            print(
                f"Warning: skipping '{field}' lines with no numeric data "
                f"for groups: {format_bounded_list(missing_names)}",
                file=sys.stderr,
            )


def _stats_header(series, prefix="stats"):
    window = ""
    if series.x_values:
        window = (
            f", {format_stat_x(series.x_values[0])}.."
            f"{format_stat_x(series.x_values[-1])}"
        )
    return f"{prefix}: {len(series.x_values)} samples{window}"


def _format_entity_stats(values, x_values):
    stats = series_statistics(x_values, values)
    if not stats["count"]:
        return "n=0 (no numeric data)"
    return (
        f"min={format_stat_number(stats['min'])}, "
        f"avg={format_stat_number(stats['avg'])}, "
        f"max={format_stat_number(stats['max'])}, "
        f"p95={format_stat_number(stats['p95'])}, "
        f"peak={format_stat_x(stats['peak_x'])} "
        f"({format_stat_number(stats['peak_value'])})"
    )


def print_cpu_stats(series, args, fields, primary_field,
                    selected_cpu_ids, selected_groups, group_label,
                    base_cpu_ids, raw_labels=False):
    print(_stats_header(series))
    label_left = (
        primary_field if raw_labels
        else field_display_label(primary_field)
    )
    kind = "groups" if group_label is not None else "CPUs"
    if group_label is None:
        ranked = sorted(
            selected_cpu_ids,
            key=lambda cpu_id: (
                _rank_values(
                    _finite_values(
                        extract_series(series.samples, cpu_id, primary_field)
                    ),
                    args.rank_by,
                ),
                -cpu_id,
            ),
            reverse=True,
        )
        entities = [
            (cpu_id, f"cpu{cpu_id}" if raw_labels else f"CPU {cpu_id}")
            for cpu_id in ranked
        ]
        omitted = sorted(set(base_cpu_ids) - set(selected_cpu_ids))
        omitted_labels = [
            f"cpu{cpu_id}" if raw_labels else f"CPU {cpu_id}"
            for cpu_id in omitted
        ]

        def values_for(cpu_id, field):
            return extract_series(series.samples, cpu_id, field)
    else:
        ranked_groups = sorted(
            selected_groups.items(),
            key=lambda item: entity_sort_key(item[0]),
        )
        ranked_groups.sort(
            key=lambda item: aggregate_group_value(
                series, item[1], primary_field, args.rank_by, args.aggregate
            ),
            reverse=True,
        )
        entities = [
            (
                group_value,
                format_group_name(
                    group_label, group_value, raw_labels=raw_labels
                ),
            )
            for group_value, _members in ranked_groups
        ]
        all_groups, _ = build_cpu_groups(
            series, base_cpu_ids, group_label
        )
        omitted = [
            group_value for group_value in sort_entity_keys(all_groups)
            if group_value not in selected_groups
        ]
        omitted_labels = [
            format_group_name(
                group_label, group_value, raw_labels=raw_labels
            )
            for group_value in omitted
        ]

        def values_for(group_value, field):
            return aggregate_group_series(
                series.samples, selected_groups[group_value], field,
                args.aggregate,
            )

    rank_label = args.rank_by
    if group_label is not None and not (
        args.rank_by == "avg" and args.aggregate == "avg"
    ):
        rank_label = f"{args.rank_by} of {args.aggregate} aggregates"
    print(f"Top {kind} by {label_left} ({rank_label}):")
    for rank, (entity, entity_label) in enumerate(entities, 1):
        print(
            f"  {rank}. {entity_label}: "
            f"{_format_entity_stats(values_for(entity, primary_field), series.x_values)}"
        )
    if omitted_labels:
        print(f"Not shown: {format_bounded_list(omitted_labels)}")
    for field in fields:
        if field == primary_field:
            continue
        label = field if raw_labels else field_display_label(field)
        print(f"Secondary {label} for the same {kind}:")
        for entity, entity_label in entities:
            print(
                f"  {entity_label}: "
                f"{_format_entity_stats(values_for(entity, field), series.x_values)}"
            )


def print_cpu_comparison_stats(series_list, labels, selected_cpu_ids,
                               fields, raw_labels=False):
    for label, series in zip(labels, series_list):
        print(_stats_header(series, f"stats [{label}]"))
        for field in fields:
            field_label = (
                field if raw_labels else field_display_label(field)
            )
            print(f"  {field_label} by CPU:")
            for cpu_id in selected_cpu_ids:
                cpu_label = (
                    f"cpu{cpu_id}" if raw_labels else f"CPU {cpu_id}"
                )
                print(
                    f"    {cpu_label}: "
                    f"{_format_entity_stats(extract_series(series.samples, cpu_id, field), series.x_values)}"
                )


def _render_single(args, series, cpu_ids, groups, group_label, fields,
                   output_path, default_title, input_label,
                   primary_field=None):
    raw_labels = getattr(args, "raw_labels", False)
    chart = getattr(args, "chart", "line")
    title = args.title or default_title
    if args.title is None and group_label is not None:
        suffix = f" by {group_label}"
        if title and suffix not in title:
            title = f"{title}{suffix}"
        elif not title:
            title = f"CPU by {group_label}"
    if args.title is None and chart != "line":
        primary = primary_field or fields[0]
        primary_label = (
            primary if raw_labels else field_display_label(primary)
        )
        field_note = (
            "" if primary_label in title else f" {primary_label}"
        )
        if chart == "heatmap":
            title = f"{title} —{field_note} heatmap"
        elif chart == "bar":
            if (getattr(args, "rank_by", None) or "avg") == "avg":
                title = f"{title} —{field_note} ranking"
            else:
                rank_label = (
                    f"{primary_label} average ranking" if field_note
                    else "average ranking"
                )
                title = f"{title} — {rank_label}"
        elif len(fields) == 1:
            title = f"{title} —{field_note} distribution"
        else:
            title = f"{title} — distributions"
    if chart == "heatmap":
        plot_cpu_heatmap(
            series, cpu_ids, groups, group_label, fields[0], output_path,
            title, aggregate_mode=args.aggregate, raw_labels=raw_labels,
        )
        return
    if chart == "bar":
        plot_cpu_bar(
            series, cpu_ids, groups, group_label, fields[0], output_path,
            title, aggregate_mode=args.aggregate, raw_labels=raw_labels,
        )
        return
    if chart == "box":
        plot_cpu_box(
            series, cpu_ids, groups, group_label, fields, output_path,
            title, primary_field=primary_field,
            aggregate_mode=args.aggregate, raw_labels=raw_labels,
        )
        return
    left_field = fields[0]
    right_field = fields[1] if len(fields) > 1 else None
    extra_fields = fields[2:]
    if group_label is None:
        plot_cpu_series(
            series, cpu_ids, left_field, right_field, output_path,
            title, args.smooth, input_label=input_label,
            raw_labels=raw_labels, extra_fields=extra_fields,
        )
    else:
        plot_group_series(
            series, groups, group_label, left_field, right_field, output_path,
            title, args.smooth, args.aggregate,
            input_label=input_label, raw_labels=raw_labels,
            extra_fields=extra_fields,
        )


def _single_output_path(args, input_path, cpu_ids, groups, group_label,
                        fields):
    left_field = fields[0]
    right_field = fields[1] if len(fields) > 1 else None
    preset_label = args.preset or (
        "overview" if getattr(args, "overview", False) else None
    )
    return resolve_output_path(
        args,
        lambda output_dir: build_output_path(
            input_path,
            sort_entity_keys(groups.keys()) if group_label is not None else cpu_ids,
            left_field, right_field, preset_label, args.top, args.group_by,
            output_dir, args.format, fields=fields,
            chart=getattr(args, "chart", "line"),
        ),
    )


def _run_single_mode(args, input_paths, labels, series):
    input_path = input_paths[0]
    input_label = labels[0] if args.label is not None else None
    cpu_ids = select_cpu_ids(series, args.cpu_filter)
    base_cpu_ids = list(cpu_ids)
    requested = requested_y_fields(args)
    overview = not args.preset and not requested
    chart = getattr(args, "chart", "line")

    if chart in ("heatmap", "bar"):
        if requested and len(requested) > 1:
            raise SystemExit(
                f"--chart {chart} plots one field; provide only --y/--y1."
            )
        if overview:
            overview_fields, _skipped = build_cpu_overview(series, cpu_ids)
            primary_field = choose_cpu_overview_primary(
                series, cpu_ids, overview_fields
            )
            fields = [primary_field]
            args.overview = True
            if args.rank_by is None:
                args.rank_by = "max"
            default_title = "CPU Overview"
        else:
            fields, default_title = _resolve_single_fields(args, series)
            if len(fields) != 1:
                if args.preset == "hotspot":
                    fields = [fields[0]]
                else:
                    raise SystemExit(
                        f"--chart {chart} plots one field; pass a single "
                        "--y/--y1 or a one-field preset (freq, busy, or ipc)."
                    )
            primary_field = fields[0]
            if args.rank_by is None:
                args.rank_by = (
                    "max" if args.preset == "hotspot" else "avg"
                )
    elif overview:
        fields, skipped = build_cpu_overview(series, cpu_ids)
        if skipped:
            print(
                "Warning: default CPU overview skipped unavailable fields: "
                + ", ".join(skipped) + ".",
                file=sys.stderr,
            )
        primary_field = choose_cpu_overview_primary(
            series, cpu_ids, fields
        )
        args.overview = True
        args.overview_primary = primary_field
        if args.rank_by is None:
            args.rank_by = "max"
        default_title = "CPU Overview"
    else:
        fields, default_title = _resolve_single_fields(args, series)
        primary_field = fields[0]
        if args.rank_by is None:
            args.rank_by = "max" if args.preset == "hotspot" else "avg"

    if (
        args.top is None
        and not args.cpu_filter
        and args.group_by is None
        and len(base_cpu_ids) > DEFAULT_CPU_PLOT_LIMIT
        and chart != "heatmap"
    ):
        args.top = DEFAULT_CPU_PLOT_LIMIT

    cpu_ids, groups, group_label = _select_single_entities(
        args, series, cpu_ids, primary_field
    )

    if args.preset == "hotspot" and args.title is None:
        if group_label is None:
            base_count = len(base_cpu_ids)
            selected_count = len(cpu_ids)
            kind = "CPUs"
        else:
            all_groups, _ = build_cpu_groups(
                series, base_cpu_ids, group_label
            )
            base_count = len(all_groups)
            selected_count = len(groups)
            kind = "groups"
        if group_label is None:
            default_title = (
                f"CPU Hotspot (top {selected_count} of {base_count} {kind} "
                f"by {args.rank_by})"
            )
        else:
            default_title = (
                f"CPU Hotspot by {group_label} (top {selected_count} of "
                f"{base_count} {kind} by {args.rank_by})"
            )

    if (
        not overview
        and args.preset != "hotspot"
        and args.title is None
        and args.top is not None
    ):
        if group_label is None:
            base_count = len(base_cpu_ids)
            selected_count = len(cpu_ids)
            kind = "CPUs"
        else:
            all_groups, _ = build_cpu_groups(
                series, base_cpu_ids, group_label
            )
            base_count = len(all_groups)
            selected_count = len(groups)
            kind = "groups"
        primary_label = (
            primary_field if getattr(args, "raw_labels", False)
            else field_display_label(primary_field)
        )
        default_title = (
            f"{default_title} (top {selected_count} of {base_count} "
            f"{kind} by {args.rank_by} {primary_label})"
        )

    selected_cpu_ids = (
        sorted({cpu for members in groups.values() for cpu in members})
        if group_label is not None else cpu_ids
    )
    if overview:
        kept_fields = []
        for field in fields:
            if entity_has_field_data(series, selected_cpu_ids, field):
                kept_fields.append(field)
            else:
                print(
                    f"Warning: skipping default CPU overview field "
                    f"'{field}': no numeric data for the selected CPUs.",
                    file=sys.stderr,
                )
        fields = kept_fields
        if not fields:
            raise SystemExit(
                "No default CPU overview field has numeric data for the "
                "selected CPUs and sample range."
            )
        if args.title is None:
            if group_label is None:
                base_count = len(base_cpu_ids)
                selected_count = len(cpu_ids)
                kind = "CPUs"
            else:
                all_groups, _ = build_cpu_groups(
                    series, base_cpu_ids, group_label
                )
                base_count = len(all_groups)
                selected_count = len(groups)
                kind = "groups"
            primary_label = (
                primary_field if getattr(args, "raw_labels", False)
                else field_display_label(primary_field)
            )
            note = ""
            if args.top is not None:
                note = (
                    f" (top {selected_count} of {base_count} {kind} by "
                    f"{args.rank_by} {primary_label})"
                )
            group_suffix = (
                f" by {group_label}" if group_label is not None else ""
            )
            default_title = f"CPU Overview{group_suffix}{note}"

    if (
        not overview
        and args.preset != "hotspot"
        and args.rank_by != "avg"
        and args.top is None
    ):
        raise SystemExit(
            "--rank-by is only meaningful together with --top."
        )
    if chart == "line":
        _warn_if_many_lines(
            args,
            len(groups) if group_label is not None else len(cpu_ids),
            "groups" if group_label is not None else "CPUs",
            input_count=1,
            fields=len(fields),
        )
    require_cpu_field_data(series, selected_cpu_ids, fields)
    _warn_single_fields(
        series, fields, primary_field, cpu_ids, groups, group_label,
        raw_labels=getattr(args, "raw_labels", False),
    )
    output_path = _single_output_path(
        args, input_path, cpu_ids, groups, group_label, fields
    )
    _render_single(
        args, series, cpu_ids, groups, group_label, fields,
        output_path, default_title, input_label,
        primary_field=primary_field,
    )
    if args.stats:
        print_cpu_stats(
            series, args, fields, primary_field,
            cpu_ids, groups, group_label, base_cpu_ids,
            raw_labels=getattr(args, "raw_labels", False),
        )
    return output_path


def main() -> int:
    args = parse_args()
    input_paths = [Path(value) for value in args.inputs]
    multiple_inputs = len(input_paths) > 1
    if len(input_paths) > 4:
        raise SystemExit(
            "Comparison supports at most 4 inputs. Compare a smaller set of "
            "captures or split the comparison into separate plots."
        )

    _validate_mode_options(args, multiple_inputs)
    labels = resolve_input_labels(input_paths, args.label)
    cpu_filter, fields, filter_keyword = _load_projection_options(args)
    series_list = _load_series(args, input_paths, cpu_filter, fields)
    series = series_list[0]

    if args.list_fields:
        list_fields(series)
        return 0
    if args.list_cpus:
        list_cpus(series)
        return 0

    if filter_keyword is not None:
        args.cpu_filter = ",".join(
            str(cpu) for cpu in
            select_representative_cpu_ids(series, filter_keyword)
        )
    if (
        args.preset == "hotspot"
        and args.top is None
        and args.cpu_filter is None
        and args.group_by is None
    ):
        args.top = DEFAULT_CPU_PLOT_LIMIT
    validate_common_plot_options(args)
    if args.group_by is None and args.aggregate != "avg":
        raise SystemExit("--aggregate is only meaningful together with --group-by.")
    requested = requested_y_fields(args)
    if multiple_inputs and not args.preset and not requested:
        raise SystemExit(
            "Give --preset or --y/--y1..--y10 for comparisons; the default "
            "overview is single-input only."
        )

    if multiple_inputs:
        output_path = _run_comparison_mode(
            args, input_paths, labels, series_list
        )
    else:
        output_path = _run_single_mode(args, input_paths, labels, series)
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
