#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Plot summary-series data exported by armstat.

Recommended input:
    armstat -S -f json -o summary.json

The script can also read summary CSV exported with:
    armstat -S -f csv -o summary.csv

JSON carries real timestamps. CSV exports now include `timestamp` and
`timestamp_iso`, so plots can use real time directly.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

_SCRIPT_PATH = Path(__file__).resolve()
_MODULE_DIRS = (
    _SCRIPT_PATH.parent,
    _SCRIPT_PATH.parent.parent / "share" / "armstat",
)
for _module_dir in reversed(_MODULE_DIRS):
    if _module_dir.is_dir() and str(_module_dir) not in sys.path:
        sys.path.insert(0, str(_module_dir))

from armstat_loader import (  # noqa: E402
    SeriesData,
    load_summary_series,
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
    finalize_figure_layout,
    load_plotting_modules,
    require_comparable_x_axes,
    resolve_input_labels,
    save_figure,
    smooth_series,
    to_float,
)

PRESET_NAMES = ("freq", "power", "temp", "power-temp", "idle-lpi", "sysstat")
PRESET_FIELDS = {
    "freq": ["freq", "uncore_freq"],
    "power": ["power"],
    "temp": [f"temp{i}" for i in range(4)],
    "power-temp": ["power", *[f"temp{i}" for i in range(4)]],
    "idle-lpi": ["busy_percent", "idle_percent", *[f"lpi{i}" for i in range(8)]],
    "sysstat": ["ctx_switches", "interrupts", "soft_interrupts", "mem_bw"],
}


def extract_series(rows: List[Dict[str, object]], field: str) -> List[float]:
    return [to_float(row.get(field)) for row in rows]


def summary_series_label(input_label: Optional[str], field: str) -> str:
    if input_label:
        return f"{input_label}:{field}"
    return field


def list_fields(series: SeriesData) -> None:
    print("Available numeric summary fields:")
    for field in series.numeric_fields:
        print(f"  {field_list_label(field)}")


def get_available_temp_fields(series: SeriesData) -> List[str]:
    temp_candidates = ("temp0", "temp1", "temp2", "temp3")
    return [field for field in temp_candidates if field in set(series.numeric_fields)]


def get_available_lpi_fields(series: SeriesData) -> List[str]:
    lpi_candidates = tuple(f"lpi{i}" for i in range(8))
    return [field for field in lpi_candidates if field in set(series.numeric_fields)]


def require_preset_fields(series: SeriesData,
                          preset: str,
                          fields: Sequence[str],
                          *, source: Optional[Path] = None) -> None:
    available = set(series.numeric_fields)
    missing = [field for field in fields if field not in available]
    if missing:
        location = f"{source}" if source is not None else "this export"
        raise SystemExit(
            f"The '{preset}' preset requires fields missing from {location}: "
            f"{', '.join(missing)}. Use --list-fields to inspect available data."
        )


def resolve_preset(series: SeriesData, preset: str,
                   *, source: Optional[Path] = None) -> Tuple[List[str], List[str], str]:
    temp_fields = get_available_temp_fields(series)
    lpi_fields = get_available_lpi_fields(series)
    location = f"{source}" if source is not None else "The selected export"

    if preset == "freq":
        require_preset_fields(series, preset, ["freq"], source=source)
        fields = ["freq"]
        if "uncore_freq" in set(series.numeric_fields):
            fields.append("uncore_freq")
        return fields, [], "armstat summary: frequency"
    if preset == "power":
        require_preset_fields(series, preset, ["power"], source=source)
        return ["power"], [], "armstat summary: power"
    if preset == "temp":
        if not temp_fields:
            raise SystemExit(
                f"{location} does not contain any summary temperature field "
                "(temp0..temp3)."
            )
        return temp_fields, [], "armstat summary: temperature"
    if preset == "power-temp":
        require_preset_fields(series, preset, ["power"], source=source)
        if not temp_fields:
            raise SystemExit(
                f"{location} does not contain any summary temperature field "
                "(temp0..temp3)."
            )
        return ["power"], temp_fields, "armstat summary: power vs temperature"
    if preset == "idle-lpi":
        require_preset_fields(series, preset, ["busy_percent", "idle_percent"],
                              source=source)
        if not lpi_fields:
            raise SystemExit(
                f"{location} does not contain any summary idle-state field "
                "(lpi0..lpi7)."
            )
        return ["busy_percent", "idle_percent", *lpi_fields], [], (
            "armstat summary: busy/idle/lpi"
        )
    if preset == "sysstat":
        system_fields = ["ctx_switches", "interrupts", "soft_interrupts"]
        require_preset_fields(series, preset, system_fields, source=source)
        right_fields = ["mem_bw"] if "mem_bw" in set(series.numeric_fields) else []
        return system_fields, right_fields, (
            "armstat summary: sysstat"
        )

    raise SystemExit(f"Unknown preset '{preset}'.")


def resolve_common_preset(
    series_list: Sequence[SeriesData],
    sources: Sequence[Path],
    preset: str,
) -> Tuple[List[str], List[str], str]:
    """Require a preset to resolve to identical fields for every input."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
    resolved = [
        resolve_preset(series, preset, source=source)
        for series, source in zip(series_list, sources)
    ]
    first_left, first_right, title = resolved[0]
    for source, (left, right, _title) in zip(sources[1:], resolved[1:]):
        if left != first_left or right != first_right:
            raise SystemExit(
                f"The '{preset}' preset resolves to different fields across "
                f"inputs: {sources[0]} -> left {first_left}, right {first_right}; "
                f"{source} -> left {left}, right {right}. Use matching exports "
                "or explicit --y/--y2 fields."
            )
    return first_left, first_right, title


def summary_metric_label(left_fields: Sequence[str],
                         right_fields: Sequence[str],
                         preset: Optional[str] = None) -> str:
    if preset:
        return f"preset_{preset}"
    safe_parts = [field.replace(".", "_") for field in left_fields]
    if right_fields:
        safe_parts.append("vs")
        safe_parts.extend(field.replace(".", "_") for field in right_fields)
    return "__".join(safe_parts)


def build_output_path(input_path: Path,
                      left_fields: Sequence[str],
                      right_fields: Sequence[str],
                      preset: Optional[str] = None,
                      output_dir: Optional[Path] = None,
                      extension: str = "png") -> Path:
    safe = summary_metric_label(left_fields, right_fields, preset)
    filename = f"{input_path.stem}__{safe}.{extension}"
    if output_dir is not None:
        return output_dir / filename
    return input_path.with_name(filename)


def build_comparison_output_path(
    input_paths: Sequence[Path],
    labels: Sequence[str],
    left_fields: Sequence[str],
    right_fields: Sequence[str],
    preset: Optional[str] = None,
    output_dir: Optional[Path] = None,
    extension: str = "png",
) -> Path:
    if not input_paths:
        raise ValueError("At least one input path is required.")
    safe = summary_metric_label(left_fields, right_fields, preset)
    filename = (
        f"compare__{comparison_label_component(labels)}__{safe}.{extension}"
    )
    if output_dir is not None:
        return output_dir / filename
    return input_paths[0].with_name(filename)


def plot_summary(
    series: SeriesData,
    left_fields: Sequence[str],
    right_fields: Sequence[str],
    output_path: Path,
    title: Optional[str],
    smooth_window: int,
    *,
    input_label: Optional[str] = None,
) -> None:
    plt, mdates = load_plotting_modules()

    fig, ax1 = plt.subplots(figsize=(12, 6))
    color_map = plt.get_cmap("tab10")

    ax1.set_xlabel(series.x_label)
    ax1.grid(True, linestyle="--", alpha=0.35)

    handles = []
    labels = []

    for index, field in enumerate(left_fields):
        values = smooth_series(extract_series(series.rows, field), smooth_window)
        plot_x, plot_y = downsample_series(series.x_values, values)
        label = summary_series_label(input_label, field)
        line = ax1.plot(
            plot_x,
            plot_y,
            linewidth=2,
            label=label,
            color=color_map(index % color_map.N),
        )[0]
        handles.append(line)
        labels.append(label)

    left_axis_color = color_map(0)
    ax1.set_ylabel(field_axis_label(left_fields), color=left_axis_color)
    ax1.tick_params(axis="y", labelcolor=left_axis_color)

    if right_fields:
        ax2 = ax1.twinx()
        for index, field in enumerate(right_fields):
            values = smooth_series(extract_series(series.rows, field), smooth_window)
            plot_x, plot_y = downsample_series(series.x_values, values)
            label = summary_series_label(input_label, field)
            line = ax2.plot(
                plot_x,
                plot_y,
                linewidth=2,
                label=label,
                color=color_map((len(left_fields) + index) % color_map.N),
            )[0]
            handles.append(line)
            labels.append(label)

        right_axis_color = color_map(len(left_fields) % color_map.N)
        ax2.set_ylabel(field_axis_label(right_fields), color=right_axis_color)
        ax2.tick_params(axis="y", labelcolor=right_axis_color)

    configure_time_axis(ax1, series.x_values, mdates)

    finalize_figure_layout(fig, handles, labels, title)
    try:
        save_figure(fig, output_path)
    finally:
        plt.close(fig)


def plot_summary_comparison(
    series_list: Sequence[SeriesData],
    labels: Sequence[str],
    left_fields: Sequence[str],
    right_fields: Sequence[str],
    output_path: Path,
    title: Optional[str],
    smooth_window: int,
    sources: Optional[Sequence[Path]] = None,
) -> None:
    """Overlay the same summary fields from multiple captures."""
    if len(series_list) != len(labels):
        raise ValueError("labels must match series_list.")
    plt, mdates = load_plotting_modules()
    aligned_x, x_label = align_comparison_x_axes(series_list, sources)

    fig, ax1 = plt.subplots(figsize=(12, 6))
    color_map = plt.get_cmap("tab10")

    ax1.set_xlabel(x_label)
    ax1.grid(True, linestyle="--", alpha=0.35)

    handles = []
    legend_labels = []
    input_count = len(series_list)

    for field_index, field in enumerate(left_fields):
        for input_index, (series, input_label) in enumerate(
            zip(series_list, labels)
        ):
            values = smooth_series(
                extract_series(series.rows, field), smooth_window
            )
            plot_x, plot_y = downsample_series(
                aligned_x[input_index], values
            )
            label = summary_series_label(input_label, field)
            color_index = field_index * input_count + input_index
            line = ax1.plot(
                plot_x,
                plot_y,
                linewidth=2,
                label=label,
                color=color_map(color_index % color_map.N),
            )[0]
            handles.append(line)
            legend_labels.append(label)

    left_axis_color = color_map(0)
    ax1.set_ylabel(field_axis_label(left_fields), color=left_axis_color)
    ax1.tick_params(axis="y", labelcolor=left_axis_color)

    left_color_count = len(left_fields) * input_count
    if right_fields:
        ax2 = ax1.twinx()
        for field_index, field in enumerate(right_fields):
            for input_index, (series, input_label) in enumerate(
                zip(series_list, labels)
            ):
                values = smooth_series(
                    extract_series(series.rows, field), smooth_window
                )
                plot_x, plot_y = downsample_series(
                    aligned_x[input_index], values
                )
                label = summary_series_label(input_label, field)
                color_index = (
                    left_color_count + field_index * input_count + input_index
                )
                line = ax2.plot(
                    plot_x,
                    plot_y,
                    linewidth=2,
                    label=label,
                    color=color_map(color_index % color_map.N),
                )[0]
                handles.append(line)
                legend_labels.append(label)

        right_axis_color = color_map(left_color_count % color_map.N)
        ax2.set_ylabel(field_axis_label(right_fields), color=right_axis_color)
        ax2.tick_params(axis="y", labelcolor=right_axis_color)

    configure_time_axis(ax1, aligned_x[0], mdates)

    finalize_figure_layout(fig, handles, legend_labels, title)
    try:
        save_figure(fig, output_path)
    finally:
        plt.close(fig)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot armstat summary exports. JSON, NDJSON, and current CSV exports "
            "carry timestamps."
        )
    )
    parser.add_argument(
        "inputs", nargs="+", metavar="INPUT",
        help=(
            "Summary JSON, NDJSON, or CSV exported by armstat. Pass multiple "
            "inputs to overlay and compare them."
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
            "Convenience preset: freq, power, temp, power-temp, idle-lpi, "
            "or sysstat. "
            "Do not combine with --y/--y2."
        ),
    )
    parser.add_argument("--y", help="Primary summary field to plot")
    parser.add_argument("--y2", help="Optional secondary summary field for a right-side axis")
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
        help="List numeric summary fields available in the single input and exit",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_paths = [Path(value) for value in args.inputs]
    multiple_inputs = len(input_paths) > 1

    if args.list_fields and multiple_inputs:
        raise SystemExit(
            "--list-fields only supports a single input. "
            "Inspect each capture separately."
        )

    labels = resolve_input_labels(input_paths, args.label)

    fields = None
    if not args.list_fields:
        if args.preset:
            fields = PRESET_FIELDS[args.preset]
        elif args.y:
            fields = [args.y, *([args.y2] if args.y2 else [])]
    series_list = [
        load_summary_series(
            path,
            args.sample_range,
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

    if args.preset and (args.y or args.y2):
        raise SystemExit("Do not combine --preset with --y/--y2.")
    if args.output and args.output_dir:
        raise SystemExit("Do not combine -o/--output with --output-dir.")
    if args.smooth <= 0:
        raise SystemExit("--smooth must be a positive integer.")

    if multiple_inputs:
        require_comparable_x_axes(series_list, input_paths)
        if args.preset:
            left_fields, right_fields, default_title = resolve_common_preset(
                series_list, input_paths, args.preset
            )
            default_title = f"{default_title} (comparison)"
        else:
            if not args.y:
                raise SystemExit(
                    "Specify at least one field with --y, use --preset, "
                    "or use --list-fields first."
                )
            left_fields = [
                resolve_common_field(args.y, series_list, input_paths)
            ]
            right_fields = (
                [resolve_common_field(args.y2, series_list, input_paths)]
                if args.y2 else []
            )
            default_title = None
    else:
        if args.preset:
            left_fields, right_fields, default_title = resolve_preset(
                series, args.preset
            )
        else:
            if not args.y:
                raise SystemExit(
                    "Specify at least one field with --y, use --preset, "
                    "or use --list-fields first."
                )
            left_fields = [resolve_field_name(args.y, series.numeric_fields)]
            right_fields = (
                [resolve_field_name(args.y2, series.numeric_fields)]
                if args.y2 else []
            )
            default_title = None

    if args.output:
        output_path = Path(args.output)
        if output_path.suffix == "":
            output_path = output_path.with_suffix(f".{args.format}")
    else:
        output_dir = Path(args.output_dir) if args.output_dir else None
        if multiple_inputs:
            output_path = build_comparison_output_path(
                input_paths,
                labels,
                left_fields,
                right_fields,
                args.preset,
                output_dir,
                args.format,
            )
        else:
            output_path = build_output_path(
                input_paths[0],
                left_fields,
                right_fields,
                args.preset,
                output_dir,
                args.format,
            )

    if multiple_inputs:
        plot_summary_comparison(
            series_list,
            labels,
            left_fields,
            right_fields,
            output_path,
            args.title or default_title,
            args.smooth,
            sources=input_paths,
        )
    else:
        plot_summary(
            series,
            left_fields,
            right_fields,
            output_path,
            args.title or default_title,
            args.smooth,
            input_label=labels[0] if args.label is not None else None,
        )
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
