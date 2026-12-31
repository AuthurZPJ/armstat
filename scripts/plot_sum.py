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
from plot_cli import (  # noqa: E402
    add_label_and_recovery_arguments,
    add_metric_output_arguments,
    add_preset_argument,
    comparison_label_component,
    require_plot_field,
    resolve_input_labels,
    resolve_output_path,
    validate_common_plot_options,
)
from plot_core import (  # noqa: E402
    field_axis_label,
    field_list_label,
    smooth_series,  # compatibility re-export
    to_float,
)
from plot_render import (  # noqa: E402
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

PRESET_NAMES = ("freq", "power", "temp", "power-temp", "idle-lpi", "sysstat")
PRESET_TEMP_FIELDS = tuple(f"temp{i}" for i in range(4))
PRESET_LPI_FIELDS = tuple(f"lpi{i}" for i in range(8))
PRESET_FIELDS = {
    "freq": ["freq", "uncore_freq"],
    "power": ["power"],
    "temp": list(PRESET_TEMP_FIELDS),
    "power-temp": ["power", *PRESET_TEMP_FIELDS],
    "idle-lpi": ["busy_percent", "idle_percent", *PRESET_LPI_FIELDS],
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


def available_preset_fields(series: SeriesData,
                            candidates: Sequence[str]) -> List[str]:
    available = set(series.numeric_fields)
    return [field for field in candidates if field in available]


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
    available = set(series.numeric_fields)
    temp_fields = available_preset_fields(series, PRESET_TEMP_FIELDS)
    lpi_fields = available_preset_fields(series, PRESET_LPI_FIELDS)
    location = f"{source}" if source is not None else "The selected export"

    if preset == "freq":
        require_preset_fields(series, preset, ["freq"], source=source)
        fields = ["freq"]
        if "uncore_freq" in available:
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
        system_fields = PRESET_FIELDS["sysstat"][:3]
        require_preset_fields(series, preset, system_fields, source=source)
        memory_field = PRESET_FIELDS["sysstat"][3]
        right_fields = [memory_field] if memory_field in available else []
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
    return resolve_common_preset_shared(
        series_list, sources, preset, resolve_preset
    )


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
    plt, mdates, fig, ax1 = new_plot_axes(series.x_label)
    color_map = plt.get_cmap("tab10")
    handles, labels = [], []

    for index, field in enumerate(left_fields):
        plot_series_line(
            ax1, handles, labels, series.x_values,
            extract_series(series.rows, field), smooth_window,
            label=summary_series_label(input_label, field),
            color=color_map(index % color_map.N),
            linewidth=2,
        )

    left_axis_color = color_map(0)
    ax1.set_ylabel(field_axis_label(left_fields), color=left_axis_color)
    ax1.tick_params(axis="y", labelcolor=left_axis_color)

    if right_fields:
        ax2 = ax1.twinx()
        for index, field in enumerate(right_fields):
            plot_series_line(
                ax2, handles, labels, series.x_values,
                extract_series(series.rows, field), smooth_window,
                label=summary_series_label(input_label, field),
                color=color_map((len(left_fields) + index) % color_map.N),
                linewidth=2,
            )

        right_axis_color = color_map(len(left_fields) % color_map.N)
        ax2.set_ylabel(field_axis_label(right_fields), color=right_axis_color)
        ax2.tick_params(axis="y", labelcolor=right_axis_color)

    finish_plot(fig, plt, mdates, ax1, series.x_values, handles, labels,
                title, output_path, save_figure)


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
    fig, ax1 = create_plot_axes(plt, x_label)
    color_map = plt.get_cmap("tab10")
    handles, legend_labels = [], []
    input_count = len(series_list)

    for field_index, field in enumerate(left_fields):
        for input_index, (series, input_label) in enumerate(
            zip(series_list, labels)
        ):
            plot_series_line(
                ax1, handles, legend_labels, aligned_x[input_index],
                extract_series(series.rows, field), smooth_window,
                label=summary_series_label(input_label, field),
                color=color_map(
                    (field_index * input_count + input_index) % color_map.N
                ),
                linewidth=2,
            )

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
                plot_series_line(
                    ax2, handles, legend_labels, aligned_x[input_index],
                    extract_series(series.rows, field), smooth_window,
                    label=summary_series_label(input_label, field),
                    color=color_map(
                        (left_color_count + field_index * input_count +
                         input_index) % color_map.N
                    ),
                    linewidth=2,
                )

        right_axis_color = color_map(left_color_count % color_map.N)
        ax2.set_ylabel(field_axis_label(right_fields), color=right_axis_color)
        ax2.tick_params(axis="y", labelcolor=right_axis_color)

    finish_plot(fig, plt, mdates, ax1, aligned_x[0], handles,
                legend_labels, title, output_path, save_figure)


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
    add_label_and_recovery_arguments(parser)
    add_preset_argument(
        parser, PRESET_NAMES,
        "freq, power, temp, power-temp, idle-lpi, or sysstat",
    )
    add_metric_output_arguments(parser, "summary")
    return parser.parse_args()


def _validate_mode_options(args, multiple_inputs):
    if args.list_fields and multiple_inputs:
        raise SystemExit(
            "--list-fields only supports a single input. "
            "Inspect each capture separately."
        )


def _load_fields(args):
    if args.list_fields:
        return None
    if args.preset:
        return PRESET_FIELDS[args.preset]
    if args.y:
        return [args.y, *([args.y2] if args.y2 else [])]
    return None


def _load_series(args, input_paths, fields):
    return [
        load_summary_series(
            path, args.sample_range, fields=fields,
            start_time=args.start_time, end_time=args.end_time,
            recover_tail=args.recover_tail,
        )
        for path in input_paths
    ]


def _resolve_comparison_fields(args, input_paths, series_list):
    require_comparable_x_axes(series_list, input_paths)
    if args.preset:
        left, right, title = resolve_common_preset(
            series_list, input_paths, args.preset
        )
        return left, right, f"{title} (comparison)"
    require_plot_field(args)
    left = [resolve_common_field(args.y, series_list, input_paths)]
    right = ([resolve_common_field(args.y2, series_list, input_paths)]
             if args.y2 else [])
    return left, right, None


def _resolve_single_fields(args, series):
    if args.preset:
        return resolve_preset(series, args.preset)
    require_plot_field(args)
    left = [resolve_field_name(args.y, series.numeric_fields)]
    right = ([resolve_field_name(args.y2, series.numeric_fields)]
             if args.y2 else [])
    return left, right, None


def _resolve_output_path(args, multiple_inputs, input_paths, labels,
                         left_fields, right_fields):
    if multiple_inputs:
        return resolve_output_path(
            args,
            lambda output_dir: build_comparison_output_path(
                input_paths, labels, left_fields, right_fields,
                args.preset, output_dir, args.format,
            ),
        )
    return resolve_output_path(
        args,
        lambda output_dir: build_output_path(
            input_paths[0], left_fields, right_fields,
            args.preset, output_dir, args.format,
        ),
    )


def _render_summary(args, multiple_inputs, series_list, labels, input_paths,
                    left_fields, right_fields, default_title, output_path):
    if multiple_inputs:
        plot_summary_comparison(
            series_list, labels, left_fields, right_fields, output_path,
            args.title or default_title, args.smooth, sources=input_paths,
        )
    else:
        plot_summary(
            series_list[0], left_fields, right_fields, output_path,
            args.title or default_title, args.smooth,
            input_label=labels[0] if args.label is not None else None,
        )


def main() -> int:
    args = parse_args()
    input_paths = [Path(value) for value in args.inputs]
    multiple_inputs = len(input_paths) > 1

    _validate_mode_options(args, multiple_inputs)
    labels = resolve_input_labels(input_paths, args.label)
    fields = _load_fields(args)
    series_list = _load_series(args, input_paths, fields)
    if args.list_fields:
        list_fields(series_list[0])
        return 0
    validate_common_plot_options(args)

    if multiple_inputs:
        left_fields, right_fields, default_title = _resolve_comparison_fields(
            args, input_paths, series_list
        )
    else:
        left_fields, right_fields, default_title = _resolve_single_fields(
            args, series_list[0]
        )
    output_path = _resolve_output_path(
        args, multiple_inputs, input_paths, labels, left_fields, right_fields
    )
    _render_summary(
        args, multiple_inputs, series_list, labels, input_paths,
        left_fields, right_fields, default_title, output_path,
    )
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
