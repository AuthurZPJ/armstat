#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Plot per-CPU time-series data exported by armstat.

Recommended input:
    armstat -a -f json -o cpus.json

The script can also read per-CPU CSV exported with:
    armstat -a -f csv -o cpus.csv

JSON carries real timestamps. CSV exports now include `timestamp` and
`timestamp_iso`, so plots can use real time directly.
"""

from __future__ import annotations

import argparse
import math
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
    load_cpu_series,
    resolve_common_field,
    resolve_field_name,
)
from plot_utils import (  # noqa: E402
    align_comparison_x_axes,
    comparison_label_component,
    configure_time_axis,
    downsample_series,
    field_axis_label,
    field_list_label,
    is_finite_number,
    is_number,
    finalize_figure_layout,
    load_plotting_modules,
    require_comparable_x_axes,
    resolve_input_labels,
    save_figure,
    smooth_series,
    to_float,
)

PRESET_NAMES = ("freq", "temp", "idle", "busy", "iowait", "ipc")
DEFAULT_CPU_PLOT_LIMIT = 8
GROUP_BY_CHOICES = ("node", "core")
AGGREGATE_CHOICES = ("avg", "max", "min")


def resolve_preset(series: CpuSeriesData, preset: str,
                   *, source: Optional[Path] = None) -> Tuple[str, Optional[str], str]:
    mapping = {
        "freq": ("freq", None, "armstat CPUs: frequency"),
        "temp": ("temp", None, "armstat CPUs: temperature"),
        "idle": ("idle_percent", None, "armstat CPUs: idle"),
        "busy": ("busy_percent", None, "armstat CPUs: busy"),
        "iowait": ("iowait_percent", None, "armstat CPUs: iowait"),
        "ipc": ("ipc", None, "armstat CPUs: IPC"),
    }
    field1, field2, title = mapping[preset]
    left = resolve_field_name(field1, series.numeric_fields, source=source)
    right = (resolve_field_name(field2, series.numeric_fields, source=source)
             if field2 else None)
    return left, right, title


def resolve_common_preset(
    series_list: Sequence[CpuSeriesData],
    sources: Sequence[Path],
    preset: str,
) -> Tuple[str, Optional[str], str]:
    """Require a CPU preset to resolve to identical fields on every input."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
    resolved = [
        resolve_preset(series, preset, source=source)
        for series, source in zip(series_list, sources)
    ]
    first_left, first_right, title = resolved[0]
    for source, (left, right, _title) in zip(sources[1:], resolved[1:]):
        if (left, right) != (first_left, first_right):
            raise SystemExit(
                f"The '{preset}' preset resolves to different fields across "
                f"inputs: {sources[0]} -> left {first_left}, right {first_right}; "
                f"{source} -> left {left}, right {right}. Use matching exports or "
                "explicit --y/--y2 fields."
            )
    return first_left, first_right, title


def parse_cpu_list(expr: Optional[str]) -> Optional[List[int]]:
    if not expr:
        return None

    selected: Set[int] = set()
    for token in expr.split(","):
        part = token.strip()
        if not part:
            continue
        try:
            if "-" in part:
                start_str, end_str = part.split("-", 1)
                start = int(start_str)
                end = int(end_str)
                if start < 0 or end < 0:
                    raise ValueError
                if end < start:
                    start, end = end, start
                for cpu in range(start, end + 1):
                    selected.add(cpu)
            else:
                cpu = int(part)
                if cpu < 0:
                    raise ValueError
                selected.add(cpu)
        except ValueError as exc:
            raise SystemExit(
                f"Invalid --cpu-filter token '{part}'. Use values such as 0,1,4-7."
            ) from exc

    if not selected:
        raise SystemExit("--cpu-filter must contain at least one CPU ID.")

    return sorted(selected)


def select_cpu_ids(series: CpuSeriesData, cpu_filter: Optional[str]) -> List[int]:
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
    return selected


def select_comparison_cpu_ids(
    series_list: Sequence[CpuSeriesData],
    sources: Sequence[Path],
    cpu_filter: Optional[str],
) -> List[int]:
    """Return CPU IDs selected in every input after applying --cpu-filter."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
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
        raise SystemExit(
            f"Could not derive any CPU groups for --group-by {group_by}. "
            "Check that the export contains the required topology fields."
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


def average_field_value(series: CpuSeriesData, cpu_id: int, field: str) -> float:
    values = [value for value in extract_series(series.samples, cpu_id, field)
              if not math.isnan(value)]
    if not values:
        return float("-inf")
    return sum(values) / len(values)


def max_field_value(series: CpuSeriesData, cpu_id: int, field: str) -> float:
    values = [value for value in extract_series(series.samples, cpu_id, field)
              if not math.isnan(value)]
    if not values:
        return float("-inf")
    return max(values)


def last_field_value(series: CpuSeriesData, cpu_id: int, field: str) -> float:
    for value in reversed(extract_series(series.samples, cpu_id, field)):
        if not math.isnan(value):
            return value
    return float("-inf")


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

    rankers = {
        "avg": average_field_value,
        "max": max_field_value,
        "last": last_field_value,
    }
    rank_fn = rankers[rank_by]

    ranked = sorted(
        cpu_ids,
        key=lambda cpu_id: (rank_fn(series, cpu_id, field), -cpu_id),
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
    values = [value for value in aggregate_group_series(
        series.samples, cpu_ids, field, aggregate_mode)
              if not math.isnan(value)]
    if not values:
        return float("-inf")
    if rank_by == "avg":
        return sum(values) / len(values)
    if rank_by == "max":
        return max(values)
    if rank_by == "last":
        return values[-1]
    raise SystemExit(f"Unsupported ranking mode '{rank_by}'.")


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
    plt, mdates = load_plotting_modules()

    fig, ax1 = plt.subplots(figsize=(12, 6))
    ax1.set_xlabel(series.x_label)
    ax1.grid(True, linestyle="--", alpha=0.35)

    color_map = plt.get_cmap("tab20")
    handles = []
    labels = []

    for index, cpu_id in enumerate(cpu_ids):
        color = color_map(index % 20)
        values = smooth_series(extract_series(series.samples, cpu_id, left_field),
                               smooth_window)
        plot_x, plot_y = downsample_series(series.x_values, values)
        label = cpu_series_label(input_label, cpu_id, left_field)
        line = ax1.plot(
            plot_x,
            plot_y,
            linewidth=1.8,
            color=color,
            label=label,
        )[0]
        handles.append(line)
        labels.append(label)

    ax1.set_ylabel(field_axis_label([left_field]))

    if right_field:
        ax2 = ax1.twinx()
        for index, cpu_id in enumerate(cpu_ids):
            if not entity_has_field_data(series, [cpu_id], right_field):
                continue
            color = color_map(index % 20)
            values = smooth_series(extract_series(series.samples, cpu_id, right_field),
                                   smooth_window)
            plot_x, plot_y = downsample_series(series.x_values, values)
            label = cpu_series_label(input_label, cpu_id, right_field)
            line = ax2.plot(
                plot_x,
                plot_y,
                linewidth=1.6,
                linestyle="--",
                color=color,
                label=label,
            )[0]
            handles.append(line)
            labels.append(label)
        ax2.set_ylabel(field_axis_label([right_field]))

    configure_time_axis(ax1, series.x_values, mdates)

    finalize_figure_layout(fig, handles, labels, title or "armstat CPUs")
    try:
        save_figure(fig, output_path)
    finally:
        plt.close(fig)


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

    fig, ax1 = plt.subplots(figsize=(12, 6))
    ax1.set_xlabel(x_label)
    ax1.grid(True, linestyle="--", alpha=0.35)
    color_map = plt.get_cmap("tab20")
    handles = []
    legend_labels = []
    input_count = len(series_list)

    for cpu_index, cpu_id in enumerate(cpu_ids):
        for input_index, (series, input_label) in enumerate(
            zip(series_list, labels)
        ):
            if not entity_has_field_data(series, [cpu_id], left_field):
                continue
            color = color_map(
                (cpu_index * input_count + input_index) % 20
            )
            values = smooth_series(
                extract_series(series.samples, cpu_id, left_field),
                smooth_window,
            )
            plot_x, plot_y = downsample_series(
                aligned_x[input_index], values
            )
            label = cpu_series_label(input_label, cpu_id, left_field)
            line = ax1.plot(
                plot_x,
                plot_y,
                linewidth=1.8,
                color=color,
                label=label,
            )[0]
            handles.append(line)
            legend_labels.append(label)

    ax1.set_ylabel(field_axis_label([left_field]))

    if right_field:
        ax2 = ax1.twinx()
        for cpu_index, cpu_id in enumerate(cpu_ids):
            for input_index, (series, input_label) in enumerate(
                zip(series_list, labels)
            ):
                if not entity_has_field_data(series, [cpu_id], right_field):
                    continue
                color = color_map(
                    (cpu_index * input_count + input_index) % 20
                )
                values = smooth_series(
                    extract_series(series.samples, cpu_id, right_field),
                    smooth_window,
                )
                plot_x, plot_y = downsample_series(
                    aligned_x[input_index], values
                )
                label = cpu_series_label(input_label, cpu_id, right_field)
                line = ax2.plot(
                    plot_x,
                    plot_y,
                    linewidth=1.6,
                    linestyle="--",
                    color=color,
                    label=label,
                )[0]
                handles.append(line)
                legend_labels.append(label)
        ax2.set_ylabel(field_axis_label([right_field]))

    configure_time_axis(ax1, aligned_x[0], mdates)
    finalize_figure_layout(
        fig,
        handles,
        legend_labels,
        title or "armstat CPUs (comparison)",
    )
    try:
        save_figure(fig, output_path)
    finally:
        plt.close(fig)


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
    plt, mdates = load_plotting_modules()

    fig, ax1 = plt.subplots(figsize=(12, 6))
    ax1.set_xlabel(series.x_label)
    ax1.grid(True, linestyle="--", alpha=0.35)

    color_map = plt.get_cmap("tab20")
    handles = []
    labels = []

    ordered_group_values = sort_entity_keys(groups.keys())
    for index, group_value in enumerate(ordered_group_values):
        color = color_map(index % 20)
        values = smooth_series(
            aggregate_group_series(
                series.samples, groups[group_value], left_field, aggregate_mode),
            smooth_window,
        )
        label = group_series_label(
            input_label, group_label, group_value, left_field
        )
        plot_x, plot_y = downsample_series(series.x_values, values)
        line = ax1.plot(
            plot_x,
            plot_y,
            linewidth=1.8,
            color=color,
            label=label,
        )[0]
        handles.append(line)
        labels.append(label)

    ax1.set_ylabel(field_axis_label([left_field]))

    if right_field:
        ax2 = ax1.twinx()
        for index, group_value in enumerate(ordered_group_values):
            if not entity_has_field_data(
                series, groups[group_value], right_field
            ):
                continue
            color = color_map(index % 20)
            values = smooth_series(
                aggregate_group_series(
                    series.samples, groups[group_value], right_field, aggregate_mode),
                smooth_window,
            )
            label = group_series_label(
                input_label, group_label, group_value, right_field
            )
            plot_x, plot_y = downsample_series(series.x_values, values)
            line = ax2.plot(
                plot_x,
                plot_y,
                linewidth=1.6,
                linestyle="--",
                color=color,
                label=label,
            )[0]
            handles.append(line)
            labels.append(label)
        ax2.set_ylabel(field_axis_label([right_field]))

    configure_time_axis(ax1, series.x_values, mdates)

    finalize_figure_layout(
        fig,
        handles,
        labels,
        title or f"armstat CPUs grouped by {group_label}",
    )
    try:
        save_figure(fig, output_path)
    finally:
        plt.close(fig)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot armstat per-CPU exports. JSON, NDJSON, and current CSV exports "
            "carry timestamps. "
            "On large exports, use --cpu-filter to keep plots readable."
        )
    )
    parser.add_argument(
        "inputs", nargs="+", metavar="INPUT",
        help=(
            "CPU JSON, NDJSON, or CSV exported by armstat. Pass multiple "
            "inputs to overlay and compare the same CPUs."
        ),
    )
    parser.add_argument(
        "--label",
        action="append",
        metavar="LABEL",
        help=(
            "Legend label for an input; repeat once per input. Defaults to the "
            "input file stem; duplicate labels are numbered automatically."
        ),
    )
    parser.add_argument(
        "--recover-tail", action="store_true",
        help="Discard one truncated final NDJSON record without a newline; report it on stderr",
    )
    parser.add_argument(
        "--preset",
        choices=PRESET_NAMES,
        help=(
            "Convenience preset: freq, temp, idle, busy, iowait, or ipc. "
            "Do not combine with --y/--y2."
        ),
    )
    parser.add_argument(
        "--cpu-filter",
        help=(
            "CPU list such as 0,1,4-7. Strongly recommended on large systems; "
            "the script will not plot every CPU by default when many CPUs are present."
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
            "with multiple inputs."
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
    parser.add_argument("--y", help="Primary CPU field to plot")
    parser.add_argument("--y2", help="Optional secondary CPU field for a right-side axis")
    parser.add_argument("-o", "--output", help="Output image path")
    parser.add_argument("--output-dir", help="Directory for auto-generated output files")
    parser.add_argument(
        "--format",
        choices=("png", "svg", "pdf"),
        default="png",
        help="Output image format used for auto-generated files or suffix-less -o paths",
    )
    parser.add_argument("--title", help="Custom plot title")
    parser.add_argument(
        "--sample-range",
        help="One-based sample range START:END to plot, for example 10:100",
    )
    parser.add_argument(
        "--start-time",
        metavar="TIME",
        help=(
            "Closed window start as ISO 8601 (with offset or naive local time) "
            "or Unix seconds, for example 2026-03-28T10:40:00+08:00"
        ),
    )
    parser.add_argument(
        "--end-time",
        metavar="TIME",
        help=(
            "Closed window end as ISO 8601 (with offset or naive local time) "
            "or Unix seconds"
        ),
    )
    parser.add_argument(
        "--smooth",
        type=int,
        default=1,
        help="Rolling-average window in samples. Default: 1 (disabled).",
    )
    parser.add_argument(
        "--list-fields",
        action="store_true",
        help="List numeric CPU fields available in the single input and exit",
    )
    parser.add_argument(
        "--list-cpus",
        action="store_true",
        help="List CPU IDs available in the single input and exit",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_paths = [Path(value) for value in args.inputs]
    multiple_inputs = len(input_paths) > 1

    if multiple_inputs and (args.list_fields or args.list_cpus):
        raise SystemExit(
            "--list-fields and --list-cpus only support a single input. "
            "Inspect each capture separately."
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

    labels = resolve_input_labels(input_paths, args.label)

    fields = None
    cpu_filter = None
    if not args.list_fields and not args.list_cpus:
        cpu_filter = parse_cpu_list(args.cpu_filter)
        if args.preset:
            fields = ["temp" if args.preset == "temp" else
                      "freq" if args.preset == "freq" else
                      "ipc" if args.preset == "ipc" else f"{args.preset}_percent"]
        elif args.y:
            fields = [args.y, *([args.y2] if args.y2 else [])]
        if fields is not None and args.group_by:
            fields.extend(["package", "core"] if args.group_by == "core" else ["node"])
    series_list = [
        load_cpu_series(
            path,
            args.sample_range,
            cpu_filter=cpu_filter,
            fields=fields,
            start_time=args.start_time,
            end_time=args.end_time,
            recover_tail=args.recover_tail,
        )
        for path in input_paths
    ]
    series = series_list[0]

    if args.list_fields:
        list_fields(series)
        return 0

    if args.list_cpus:
        list_cpus(series)
        return 0

    if args.preset and (args.y or args.y2):
        raise SystemExit("Do not combine --preset with --y/--y2.")
    if args.output and args.output_dir:
        raise SystemExit("Do not combine -o/--output with --output-dir.")
    if args.smooth <= 0:
        raise SystemExit("--smooth must be a positive integer.")
    if args.group_by is None and args.aggregate != "avg":
        raise SystemExit("--aggregate is only meaningful together with --group-by.")

    if multiple_inputs:
        require_comparable_x_axes(series_list, input_paths)
        cpu_ids = select_comparison_cpu_ids(
            series_list, input_paths, args.cpu_filter
        )
        if args.preset:
            left_field, right_field, default_title = resolve_common_preset(
                series_list, input_paths, args.preset
            )
            default_title = f"{default_title} (comparison)"
        else:
            if not args.y:
                raise SystemExit(
                    "Specify at least one field with --y, use --preset, "
                    "or use --list-fields first."
                )
            left_field = resolve_common_field(
                args.y, series_list, input_paths
            )
            right_field = (
                resolve_common_field(args.y2, series_list, input_paths)
                if args.y2 else None
            )
            default_title = None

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
        cpu_ids = [
            cpu_id for cpu_id in cpu_ids
            if cpu_id not in set(skipped_cpu_ids)
        ]
        if not cpu_ids:
            raise SystemExit(
                f"Field '{left_field}' has no numeric values for the common "
                "CPUs and selected sample/time window."
            )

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

        if len(cpu_ids) > DEFAULT_CPU_PLOT_LIMIT:
            print(
                f"Warning: the comparison contains {len(cpu_ids)} common CPUs; "
                "consider narrowing it with --cpu-filter for a readable plot.",
                file=sys.stderr,
            )

        if args.output:
            output_path = Path(args.output)
            if output_path.suffix == "":
                output_path = output_path.with_suffix(f".{args.format}")
        else:
            output_dir = Path(args.output_dir) if args.output_dir else None
            output_path = build_comparison_output_path(
                input_paths,
                labels,
                cpu_ids,
                left_field,
                right_field,
                args.preset,
                output_dir,
                args.format,
            )

        plot_cpu_comparison(
            series_list,
            labels,
            cpu_ids,
            left_field,
            right_field,
            output_path,
            args.title or default_title,
            args.smooth,
            sources=input_paths,
        )
        print(f"wrote {output_path}")
        return 0

    input_path = input_paths[0]
    input_label = labels[0] if args.label is not None else None
    cpu_ids = select_cpu_ids(series, args.cpu_filter)
    if args.preset:
        left_field, right_field, default_title = resolve_preset(series, args.preset)
    else:
        if not args.y:
            raise SystemExit(
                "Specify at least one field with --y, use --preset, "
                "or use --list-fields first."
            )
        left_field = resolve_field_name(args.y, series.numeric_fields)
        right_field = resolve_field_name(args.y2, series.numeric_fields) if args.y2 else None
        default_title = None

    groups, group_label = build_cpu_groups(series, cpu_ids, args.group_by)

    if group_label is None:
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
        cpu_ids = apply_top_selection(series, cpu_ids, left_field, args.top, args.rank_by)
        if args.top is None and len(cpu_ids) > DEFAULT_CPU_PLOT_LIMIT:
            raise SystemExit(
                f"The export contains {len(cpu_ids)} CPUs. Please narrow the plot "
                "with --cpu-filter or --top."
            )
    else:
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
            series, groups, left_field, args.top, args.rank_by, args.aggregate)
        if args.top is None and len(groups) > DEFAULT_CPU_PLOT_LIMIT:
            raise SystemExit(
                f"The grouped plot contains {len(groups)} groups. Please narrow the "
                "plot with --cpu-filter or --top."
            )

    selected_cpu_ids = (
        sorted({cpu for members in groups.values() for cpu in members})
        if group_label is not None else cpu_ids
    )
    require_cpu_field_data(
        series,
        selected_cpu_ids,
        [left_field, *([right_field] if right_field else [])],
    )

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

    if args.output:
        output_path = Path(args.output)
        if output_path.suffix == "":
            output_path = output_path.with_suffix(f".{args.format}")
    else:
        output_dir = Path(args.output_dir) if args.output_dir else None
        output_path = build_output_path(
            input_path,
            sort_entity_keys(groups.keys()) if group_label is not None else cpu_ids,
            left_field,
            right_field,
            args.preset,
            args.top,
            args.group_by,
            output_dir,
            args.format,
        )


    if group_label is None:
        plot_cpu_series(
            series,
            cpu_ids,
            left_field,
            right_field,
            output_path,
            args.title or default_title,
            args.smooth,
            input_label=input_label,
        )
    else:
        plot_group_series(
            series,
            groups,
            group_label,
            left_field,
            right_field,
            output_path,
            args.title or default_title,
            args.smooth,
            args.aggregate,
            input_label=input_label,
        )
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
