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
    add_label_and_recovery_arguments,
    add_metric_output_arguments,
    add_preset_argument,
    comparison_label_component,
    positive_int,
    require_plot_field,
    resolve_input_labels,
    resolve_output_path,
    validate_common_plot_options,
)
from plot_core import (  # noqa: E402
    field_axis_label,
    field_list_label,
    is_finite_number,
    is_number,
    smooth_series,  # compatibility re-export
    to_float,
)
from plot_render import (  # noqa: E402
    comparison_line_style,
    create_plot_axes,
    finish_plot,
    load_plotting_modules,
    new_plot_axes,
    plot_series_line,
    save_figure,
)
from plot_validation import (  # noqa: E402
    align_comparison_x_axes,
    require_comparable_x_axes,
    resolve_common_preset as resolve_common_preset_shared,
)

PRESETS = {
    "freq": ("freq", None, "armstat CPUs: frequency"),
    "idle": ("idle_percent", None, "armstat CPUs: idle"),
    "busy": ("busy_percent", None, "armstat CPUs: busy"),
    "iowait": ("iowait_percent", None, "armstat CPUs: iowait"),
    "ipc": ("ipc", None, "armstat CPUs: IPC"),
    "irq": ("irq", None, "armstat CPUs: IRQ"),
}
PRESET_NAMES = tuple(PRESETS)
CPU_TEMP_PRESET_ERROR = (
    "CPU temperature is summary-only. Use 'armstat-plot-summary --preset temp' "
    "with a summary export (for example 'armstat -S -f json -o summary.json')."
)
PRESET_CAPTURE_HINTS = {
    "freq": "Capture with 'armstat --with-cpu -f json -o cpus.json'.",
    "idle": (
        "Capture CPU idle rows with "
        "'armstat -s cpu,idle -f json -o cpus.json' (or -a/--all)."
    ),
    "busy": "Capture with 'armstat --with-cpu -f json -o cpus.json'.",
    "iowait": (
        "Capture CPU iowait rows with "
        "'armstat -s cpu,idle -f json -o cpus.json' (or -a/--all)."
    ),
    "ipc": (
        "Capture PMU events with "
        "'armstat -p cycles,instructions --with-cpu -f json -o cpus.json' "
        "(PMU access required)."
    ),
    "irq": (
        "Capture CPU IRQ rows with "
        "'armstat -s sysstat -f json -o cpus.json' (or -a/--all)."
    ),
}
DEFAULT_CPU_PLOT_LIMIT = 8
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
        raise SystemExit("--cpu-filter must contain at least one CPU ID.")
    keyword = cpu_filter_keyword(expr)
    if keyword is not None:
        raise SystemExit(
            f"--cpu-filter keyword '{keyword}' must be used alone; it is "
            "resolved from the export topology, not parsed as a numeric list."
        )
    if re.search(r"(?:^|,)\s*(?:core|package)\s*(?:,|$)", expr, re.IGNORECASE):
        raise SystemExit(
            "--cpu-filter keywords 'core'/'package' must be used alone, "
            "without CPU IDs or other keywords."
        )

    selected: Set[int] = set()
    for token in expr.split(","):
        part = token.strip()
        if not part:
            raise SystemExit(
                f"Invalid --cpu-filter '{expr}': empty list item. "
                "Use values such as 0,1,4-7."
            )
        match = _CPU_FILTER_RANGE_RE.fullmatch(part)
        if match is None:
            raise SystemExit(
                f"Invalid --cpu-filter token '{part}'. Use values such as "
                "0,1,4-7 (or 0..3), or standalone core/package."
            )
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) is not None else start
        if start > MAX_CPU_FILTER_ID or end > MAX_CPU_FILTER_ID:
            raise SystemExit(
                f"Invalid --cpu-filter token '{part}': CPU IDs must be "
                f"between 0 and {MAX_CPU_FILTER_ID}."
            )
        if end < start:
            raise SystemExit(
                f"Invalid --cpu-filter range '{part}': start {start} is "
                f"greater than end {end}. Ranges must be ascending."
            )
        selected.update(range(start, end + 1))

    if not selected:
        raise SystemExit("--cpu-filter must contain at least one CPU ID.")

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
            "Warning: --cpu-filter requested CPU IDs not present in this "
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
    """Return CPU IDs selected in every input after applying --cpu-filter."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
    if cpu_filter_keyword(cpu_filter) is not None:
        raise SystemExit(
            "--cpu-filter core/package only supports a single input; each "
            "capture can resolve a different CPU inventory. Pass explicit CPU "
            "IDs to compare captures."
        )
    requested = parse_cpu_list(cpu_filter)
    selected_sets: List[Set[int]] = []
    for series, source in zip(series_list, sources):
        available = set(series.cpu_ids)
        if requested is None:
            selected = set(available)
        else:
            selected = {cpu for cpu in requested if cpu in available}
            if not selected:
                raise SystemExit(
                    f"The requested --cpu-filter does not match any CPU in "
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
                    "Warning: --cpu-filter requested CPU IDs not present in "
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
            f"({details}). Use --cpu-filter to choose a common CPU set, or "
            "compare captures from the same CPU inventory."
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
            f"Cannot apply --cpu-filter {keyword}: topology field(s) "
            f"{'/'.join(group_fields)} are missing for CPU(s) "
            f"{format_bounded_list(missing)}. Capture with "
            "'armstat --with-cpu' or '-a', or pass explicit CPU IDs."
        )
    if not groups:
        raise SystemExit(
            f"Cannot apply --cpu-filter {keyword}: the export contains no CPUs."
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
    for cpu_id in cpu_ids:
        group_values = tuple(
            get_cpu_group_value(series, cpu_id, field) for field in group_fields
        )
        if any(value is None for value in group_values):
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


def cpu_metric_label(left_field: str,
                     right_field: Optional[str],
                     preset: Optional[str]) -> str:
    metric_label = (
        f"preset_{preset}" if preset else left_field.replace(".", "_")
    )
    if right_field:
        metric_label = (
            f"{metric_label}__vs__{right_field.replace('.', '_')}"
        )
    return metric_label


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
                      extension: str) -> Path:
    if group_by is not None:
        cpu_label = f"{group_by}_{len(cpu_ids)}groups"
    else:
        cpu_label = cpu_selection_label(cpu_ids)
    if top_n is not None:
        cpu_label = f"top{len(cpu_ids)}_{cpu_label}"
    metric_label = cpu_metric_label(left_field, right_field, preset)
    filename = f"{input_path.stem}__{cpu_label}__{metric_label}.{extension}"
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
) -> Path:
    if not input_paths:
        raise ValueError("At least one input path is required.")
    if not cpu_ids:
        raise ValueError("At least one CPU ID is required.")
    cpu_label = cpu_selection_label(cpu_ids)
    metric_label = cpu_metric_label(left_field, right_field, preset)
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


def format_group_name(group_label: str, group_value: object) -> str:
    if group_label == "core" and isinstance(group_value, tuple):
        package, core = group_value
        return f"pkg{package}/core{core}"
    return f"{group_label}{group_value}"


def group_series_label(input_label: Optional[str],
                       group_label: str,
                       group_value: object,
                       field: str) -> str:
    label = f"{format_group_name(group_label, group_value)}:{field}"
    return f"{input_label}:{label}" if input_label else label


def plot_cpu_series(series: CpuSeriesData,
                    cpu_ids: Sequence[int],
                    left_field: str,
                    right_field: Optional[str],
                    output_path: Path,
                    title: Optional[str],
                    smooth_window: int,
                    *,
                    input_label: Optional[str] = None) -> None:
    plt, mdates, fig, ax1 = new_plot_axes(series.x_label)
    color_map = plt.get_cmap("tab20")
    handles, labels = [], []

    for index, cpu_id in enumerate(cpu_ids):
        plot_series_line(
            ax1, handles, labels, series.x_values,
            extract_series(series.samples, cpu_id, left_field), smooth_window,
            label=cpu_series_label(input_label, cpu_id, left_field),
            color=color_map(index % 20),
            linewidth=1.8,
        )

    ax1.set_ylabel(field_axis_label([left_field]))

    if right_field:
        ax2 = ax1.twinx()
        for index, cpu_id in enumerate(cpu_ids):
            if not entity_has_field_data(series, [cpu_id], right_field):
                continue
            plot_series_line(
                ax2, handles, labels, series.x_values,
                extract_series(series.samples, cpu_id, right_field),
                smooth_window,
                label=cpu_series_label(input_label, cpu_id, right_field),
                color=color_map(index % 20),
                linewidth=1.6, linestyle="--",
            )
        ax2.set_ylabel(field_axis_label([right_field]))

    finish_plot(fig, plt, mdates, ax1, series.x_values, handles, labels,
                title or "armstat CPUs", output_path, save_figure)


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
) -> None:
    """Overlay the same CPU set from multiple captures."""
    if len(series_list) != len(labels):
        raise ValueError("labels must match series_list.")
    plt, mdates = load_plotting_modules()
    aligned_x, x_label = align_comparison_x_axes(series_list, sources)
    comparison_x = [value for values in aligned_x for value in values]
    fig, ax1 = create_plot_axes(plt, x_label)
    color_map = plt.get_cmap("tab20")
    handles, legend_labels = [], []

    for cpu_index, cpu_id in enumerate(cpu_ids):
        for input_index, (series, input_label) in enumerate(
            zip(series_list, labels)
        ):
            if not entity_has_field_data(series, [cpu_id], left_field):
                continue
            plot_series_line(
                ax1, handles, legend_labels, aligned_x[input_index],
                extract_series(series.samples, cpu_id, left_field),
                smooth_window,
                label=cpu_series_label(input_label, cpu_id, left_field),
                color=color_map(cpu_index % 20),
                linewidth=1.8,
                linestyle=comparison_line_style(input_index),
            )

    ax1.set_ylabel(field_axis_label([left_field]))

    if right_field:
        ax2 = ax1.twinx()
        for cpu_index, cpu_id in enumerate(cpu_ids):
            for input_index, (series, input_label) in enumerate(
                zip(series_list, labels)
            ):
                if not entity_has_field_data(series, [cpu_id], right_field):
                    continue
                plot_series_line(
                    ax2, handles, legend_labels, aligned_x[input_index],
                    extract_series(series.samples, cpu_id, right_field),
                    smooth_window,
                    label=cpu_series_label(input_label, cpu_id, right_field),
                    color=color_map(cpu_index % 20),
                    linewidth=1.6,
                    linestyle=comparison_line_style(input_index),
                    alpha=0.65,
                )
        ax2.set_ylabel(field_axis_label([right_field]))

    finish_plot(fig, plt, mdates, ax1, comparison_x, handles,
                legend_labels, title or "armstat CPUs (comparison)",
                output_path, save_figure)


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
                      input_label: Optional[str] = None) -> None:
    plt, mdates, fig, ax1 = new_plot_axes(series.x_label)
    color_map = plt.get_cmap("tab20")
    handles, labels = [], []

    ordered_group_values = sort_entity_keys(groups.keys())
    for index, group_value in enumerate(ordered_group_values):
        plot_series_line(
            ax1, handles, labels, series.x_values,
            aggregate_group_series(
                series.samples, groups[group_value], left_field, aggregate_mode),
            smooth_window,
            label=group_series_label(
                input_label, group_label, group_value, left_field
            ),
            color=color_map(index % 20),
            linewidth=1.8,
        )

    ax1.set_ylabel(field_axis_label([left_field]))

    if right_field:
        ax2 = ax1.twinx()
        for index, group_value in enumerate(ordered_group_values):
            if not entity_has_field_data(
                series, groups[group_value], right_field
            ):
                continue
            plot_series_line(
                ax2, handles, labels, series.x_values,
                aggregate_group_series(
                    series.samples, groups[group_value], right_field, aggregate_mode),
                smooth_window,
                label=group_series_label(
                    input_label, group_label, group_value, right_field
                ),
                color=color_map(index % 20),
                linewidth=1.6, linestyle="--",
            )
        ax2.set_ylabel(field_axis_label([right_field]))

    finish_plot(fig, plt, mdates, ax1, series.x_values, handles, labels,
                title or f"armstat CPUs grouped by {group_label}",
                output_path, save_figure)


CPU_HELP_EPILOG = """\
Common tasks:
  armstat --with-cpu -f json -o cpus.json -i 1 -n 60
  armstat-plot-cpu cpus.json --preset busy --top 8
  armstat-plot-cpu cpus.json --preset freq --cpu-filter 0-3
  armstat-plot-cpu cpus.json --group-by core --y busy --aggregate max --top 8
  armstat-plot-cpu cpus.json --y lpi0 --cpu-filter 0
  armstat -s sysstat -f json -o sysstat.json -i 1 -n 60
  armstat-plot-cpu sysstat.json --preset irq --top 8
  armstat-plot-cpu before.json after.json --y busy --cpu-filter 0-3 \\
      --label before --label after

Preset captures:
  freq, busy       armstat --with-cpu -f json -o cpus.json ...
  idle, iowait     armstat -s cpu,idle -f json -o cpus.json ... (or -a/--all)
  ipc              armstat -p cycles,instructions --with-cpu ... (PMU access)
  irq              armstat -s sysstat -f json -o cpus.json ... (or -a/--all)
CPU rows never carry temperature. Plot summary temperature with
armstat-plot-summary --preset temp; CPU LPI states are available as lpi0..lpi7.

Selection and limits:
  --cpu-filter accepts CPU IDs/ranges (0,1,4-7 or 0..3). For a single input,
  standalone 'core' or 'package' selects the first CPU in each group.
  At most 8 CPUs or groups are plotted by default (each can draw up to two
  lines with --y2). Narrow with --cpu-filter or --top, or raise the limit
  explicitly with --max-cpus N.
  Multiple inputs overlay matching CPUs; --group-by and --top are single-input.

Time window:
  A whole-second --end-time includes that entire second; add fractional seconds
  for an exact instant. An ISO date-only --end-time covers that whole local
  calendar day.
  --sample-range is applied before the time window.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot armstat per-CPU exports. JSON, NDJSON, and current CSV exports "
            "carry timestamps. "
            "On large exports, use --cpu-filter to keep plots readable."
        ),
        epilog=CPU_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "inputs", nargs="+", metavar="INPUT",
        help=(
            "CPU JSON, NDJSON, or CSV exported by armstat. Pass multiple "
            "inputs to overlay and compare the same CPUs."
        ),
    )
    add_label_and_recovery_arguments(parser)
    add_preset_argument(
        parser, PRESET_NAMES,
        "freq, idle, busy, iowait, ipc, or irq",
        value_type=parse_cpu_preset,
    )
    parser.add_argument(
        "--cpu-filter",
        help=(
            "CPU IDs/ranges such as 0,1,4-7 or 0..3. For a single input, "
            "standalone 'core' or 'package' selects the first CPU in each group. "
            "Requested IDs absent from the export are skipped with a warning. "
            "Strongly recommended on large systems."
        ),
    )
    parser.add_argument(
        "--max-cpus",
        type=positive_int,
        default=DEFAULT_CPU_PLOT_LIMIT,
        metavar="N",
        help=(
            "Maximum number of CPUs or groups to plot (each can draw up to two "
            f"lines with --y2). Default: {DEFAULT_CPU_PLOT_LIMIT}. Applies to "
            "single-input, grouped, and comparison plots."
        ),
    )
    parser.add_argument(
        "--group-by",
        choices=GROUP_BY_CHOICES,
        help=(
            "Aggregate CPUs into lines grouped by node or core. Grouped plots "
            "use the selected --aggregate mode within each group. Single input "
            "only; rejected with multiple inputs."
        ),
    )
    parser.add_argument(
        "--aggregate",
        choices=AGGREGATE_CHOICES,
        default="avg",
        help=(
            "When --group-by is used, aggregate CPUs within each group using "
            "avg, max, or min. Default: avg."
        ),
    )
    parser.add_argument(
        "--top",
        type=int,
        help=(
            "Select the top N CPUs or groups according to --rank-by on the primary "
            "field over the plotted time range. Applied after --cpu-filter, and "
            "after grouping when --group-by is used. Single input only; rejected "
            "with multiple inputs. The resulting CPU or group count must fit "
            "--max-cpus."
        ),
    )
    parser.add_argument(
        "--rank-by",
        choices=("avg", "max", "last"),
        default="avg",
        help=(
            "Ranking rule for --top. "
            "'avg' uses the mean of visible samples, 'max' uses the peak value, and "
            "'last' uses the last visible sample. Default: avg."
        ),
    )
    add_metric_output_arguments(parser, "CPU")
    parser.add_argument(
        "--list-cpus",
        action="store_true",
        help="List CPU IDs available in the single input and exit",
    )
    return parser.parse_args()


def _validate_mode_options(args, multiple_inputs):
    if multiple_inputs and (args.list_fields or args.list_cpus):
        raise SystemExit(
            "--list-fields and --list-cpus only support a single input. "
            "Inspect each capture separately."
        )
    if multiple_inputs and cpu_filter_keyword(args.cpu_filter) is not None:
        raise SystemExit(
            "--cpu-filter core/package only supports a single input; each "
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
            "per capture. Use --cpu-filter to choose the CPUs to compare, or "
            "plot captures separately."
        )
    if multiple_inputs and args.rank_by != "avg":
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
        fields = [PRESETS[args.preset][0]]
    elif args.y:
        fields = [args.y, *([args.y2] if args.y2 else [])]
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
        )
        for path in input_paths
    ]


def _resolve_comparison_fields(args, input_paths, series_list):
    if args.preset:
        left, right, title = resolve_common_preset(
            series_list, input_paths, args.preset
        )
        return left, right, f"{title} (comparison)"
    require_plot_field(args, PRESET_NAMES)
    left = resolve_common_field(
        args.y, series_list, input_paths, kind="cpu"
    )
    right = (
        resolve_common_field(
            args.y2, series_list, input_paths, kind="cpu"
        )
        if args.y2 else None
    )
    return left, right, None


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


def _check_comparison_fields(series_list, labels, cpu_ids, left_field,
                             right_field):
    missing_primary = []
    missing_secondary = []
    for series_item, input_label in zip(series_list, labels):
        for cpu_id in cpu_ids:
            if not entity_has_field_data(series_item, [cpu_id], left_field):
                missing_primary.append(f"{input_label}:cpu{cpu_id}")
            if right_field and not entity_has_field_data(
                series_item, [cpu_id], right_field
            ):
                missing_secondary.append(f"{input_label}:cpu{cpu_id}")
    if missing_primary:
        print(
            f"Warning: skipping primary '{left_field}' lines with no "
            f"numeric data: {format_bounded_list(missing_primary)}",
            file=sys.stderr,
        )
    if right_field:
        if missing_secondary:
            print(
                f"Warning: skipping secondary '{right_field}' lines with "
                f"no numeric data: {format_bounded_list(missing_secondary)}",
                file=sys.stderr,
            )
        if not any(
            entity_has_field_data(item, cpu_ids, right_field)
            for item in series_list
        ):
            raise SystemExit(
                f"Field '{right_field}' has no numeric values for the "
                "selected CPUs and sample range."
            )


def _prepare_comparison(args, input_paths, labels, series_list):
    require_comparable_x_axes(series_list, input_paths)
    cpu_ids = select_comparison_cpu_ids(
        series_list, input_paths, args.cpu_filter
    )
    left_field, right_field, default_title = _resolve_comparison_fields(
        args, input_paths, series_list
    )
    cpu_ids = _filter_comparison_cpus(series_list, cpu_ids, left_field)
    if len(cpu_ids) > args.max_cpus:
        raise SystemExit(
            f"The comparison contains {len(cpu_ids)} common CPUs, exceeding "
            f"--max-cpus {args.max_cpus}. Narrow it with --cpu-filter, or "
            "raise the limit explicitly with --max-cpus N."
        )
    _check_comparison_fields(
        series_list, labels, cpu_ids, left_field, right_field
    )
    return cpu_ids, left_field, right_field, default_title


def _comparison_output_path(args, input_paths, labels, cpu_ids, left_field,
                            right_field):
    return resolve_output_path(
        args,
        lambda output_dir: build_comparison_output_path(
            input_paths, labels, cpu_ids, left_field, right_field,
            args.preset, output_dir, args.format,
        ),
    )


def _run_comparison_mode(args, input_paths, labels, series_list):
    cpu_ids, left_field, right_field, default_title = _prepare_comparison(
        args, input_paths, labels, series_list
    )
    output_path = _comparison_output_path(
        args, input_paths, labels, cpu_ids, left_field, right_field
    )
    plot_cpu_comparison(
        series_list, labels, cpu_ids, left_field, right_field,
        output_path, args.title or default_title, args.smooth,
        sources=input_paths,
    )
    return output_path


def _resolve_single_fields(args, series):
    if args.preset:
        return resolve_preset(series, args.preset)
    require_plot_field(args, PRESET_NAMES)
    left = resolve_field_name(
        args.y, field_candidates(series), kind="cpu"
    )
    right = (
        resolve_field_name(
            args.y2, field_candidates(series), kind="cpu"
        )
        if args.y2 else None
    )
    return left, right, None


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
    if len(cpu_ids) > args.max_cpus:
        if args.top is None:
            raise SystemExit(
                f"The selected plot contains {len(cpu_ids)} CPUs, exceeding "
                f"--max-cpus {args.max_cpus}. Narrow it with --cpu-filter or "
                "--top, or raise --max-cpus N."
            )
        raise SystemExit(
            f"The selected top {len(cpu_ids)} CPUs exceed --max-cpus "
            f"{args.max_cpus}. Reduce --top or --cpu-filter, or raise "
            "--max-cpus N."
        )
    return cpu_ids


def _filter_and_rank_groups(args, series, groups, group_label, left_field):
    groups, skipped_groups = filter_groups_with_data(
        series, groups, left_field
    )
    if skipped_groups:
        skipped_names = [
            format_group_name(group_label, value)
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
    if len(groups) > args.max_cpus:
        if args.top is None:
            raise SystemExit(
                f"The grouped plot contains {len(groups)} groups, exceeding "
                f"--max-cpus {args.max_cpus}. Narrow it with --cpu-filter or "
                "--top, or raise --max-cpus N."
            )
        raise SystemExit(
            f"The selected top {len(groups)} groups exceed --max-cpus "
            f"{args.max_cpus}. Reduce --top or --cpu-filter, or raise "
            "--max-cpus N."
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


def _warn_single_secondary(series, right_field, cpu_ids, groups, group_label):
    if right_field and group_label is None:
        missing_secondary = [
            cpu_id for cpu_id in cpu_ids
            if not entity_has_field_data(series, [cpu_id], right_field)
        ]
        if missing_secondary:
            print(
                f"Warning: skipping secondary '{right_field}' lines with no "
                f"numeric data for CPUs: {format_bounded_list(missing_secondary)}",
                file=sys.stderr,
            )
    elif right_field:
        missing_secondary_groups = [
            group_value for group_value in sort_entity_keys(groups)
            if not entity_has_field_data(
                series, groups[group_value], right_field
            )
        ]
        if missing_secondary_groups:
            missing_names = [
                format_group_name(group_label, value)
                for value in missing_secondary_groups
            ]
            print(
                f"Warning: skipping secondary '{right_field}' lines with no "
                f"numeric data for groups: {format_bounded_list(missing_names)}",
                file=sys.stderr,
            )


def _render_single(args, series, cpu_ids, groups, group_label, left_field,
                   right_field, output_path, default_title, input_label):
    if group_label is None:
        plot_cpu_series(
            series, cpu_ids, left_field, right_field, output_path,
            args.title or default_title, args.smooth, input_label=input_label,
        )
    else:
        plot_group_series(
            series, groups, group_label, left_field, right_field, output_path,
            args.title or default_title, args.smooth, args.aggregate,
            input_label=input_label,
        )


def _single_output_path(args, input_path, cpu_ids, groups, group_label,
                        left_field, right_field):
    return resolve_output_path(
        args,
        lambda output_dir: build_output_path(
            input_path,
            sort_entity_keys(groups.keys()) if group_label is not None else cpu_ids,
            left_field, right_field, args.preset, args.top, args.group_by,
            output_dir, args.format,
        ),
    )


def _run_single_mode(args, input_paths, labels, series):
    input_path = input_paths[0]
    input_label = labels[0] if args.label is not None else None
    cpu_ids = select_cpu_ids(series, args.cpu_filter)
    left_field, right_field, default_title = _resolve_single_fields(
        args, series
    )
    cpu_ids, groups, group_label = _select_single_entities(
        args, series, cpu_ids, left_field
    )
    selected_cpu_ids = (
        sorted({cpu for members in groups.values() for cpu in members})
        if group_label is not None else cpu_ids
    )
    require_cpu_field_data(
        series, selected_cpu_ids,
        [left_field, *([right_field] if right_field else [])],
    )
    _warn_single_secondary(series, right_field, cpu_ids, groups, group_label)
    output_path = _single_output_path(
        args, input_path, cpu_ids, groups, group_label, left_field, right_field
    )
    _render_single(
        args, series, cpu_ids, groups, group_label,
        left_field, right_field, output_path, default_title, input_label,
    )
    return output_path


def main() -> int:
    args = parse_args()
    input_paths = [Path(value) for value in args.inputs]
    multiple_inputs = len(input_paths) > 1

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

    validate_common_plot_options(args)
    if args.group_by is None and args.aggregate != "avg":
        raise SystemExit("--aggregate is only meaningful together with --group-by.")
    if args.rank_by != "avg" and args.top is None:
        raise SystemExit("--rank-by is only meaningful together with --top.")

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
