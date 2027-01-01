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
    field_candidates,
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
    is_finite_number,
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

PRESET_NAMES = (
    "freq", "power", "temp", "power-temp", "idle-lpi", "busy-bounds",
    "sysstat",
)
PRESET_TEMP_FIELDS = tuple(f"temp{i}" for i in range(4))
PRESET_LPI_FIELDS = tuple(f"lpi{i}" for i in range(8))
PRESET_FIELDS = {
    "freq": ["freq", "uncore_freq"],
    "power": ["power"],
    "temp": list(PRESET_TEMP_FIELDS),
    "power-temp": ["power", *PRESET_TEMP_FIELDS],
    "idle-lpi": ["busy_percent", "idle_percent", *PRESET_LPI_FIELDS],
    "busy-bounds": [
        "total_busy_percent",
        "any_busy_min_percent",
        "any_busy_max_percent",
    ],
    "sysstat": ["ctx_switches", "interrupts", "soft_interrupts", "mem_bw"],
}
PRESET_CAPTURE_HINTS = {
    "freq": "Capture with 'armstat -S -f json -o summary.json'.",
    "power": "Capture with 'armstat -S -f json -o summary.json'.",
    "temp": (
        "Capture with 'armstat -S -f json -o summary.json' on a host with "
        "temperature sensors."
    ),
    "power-temp": (
        "Capture with 'armstat -S -f json -o summary.json' on a host with "
        "temperature sensors."
    ),
    "idle-lpi": (
        "Capture idle statistics with "
        "'armstat -S -s idle -f json -o summary.json' (or -a/--all)."
    ),
    "busy-bounds": (
        "Capture idle statistics with "
        "'armstat -S -s idle -f json -o summary.json' (or -a/--all)."
    ),
    "sysstat": (
        "Capture sysstat summary rows with "
        "'armstat -S -s sysstat -f json -o summary.json' (or -a/--all)."
    ),
}


def extract_series(rows: List[Dict[str, object]], field: str) -> List[float]:
    return [to_float(row.get(field)) for row in rows]


def summary_field_has_data(series: SeriesData, field: str) -> bool:
    return any(is_finite_number(row.get(field)) for row in series.rows)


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
    available = set(field_candidates(series))
    missing = [field for field in fields if field not in available]
    if missing:
        location = f"{source}" if source is not None else "this export"
        hint = PRESET_CAPTURE_HINTS.get(preset, "")
        hint = f" {hint}" if hint else ""
        raise SystemExit(
            f"The '{preset}' preset requires fields missing from {location}: "
            f"{', '.join(missing)}.{hint} "
            "Use --list-fields to inspect available data."
        )


def resolve_preset(series: SeriesData, preset: str,
                   *, source: Optional[Path] = None) -> Tuple[List[str], List[str], str]:
    numeric = set(series.numeric_fields)
    available = set(field_candidates(series))
    temp_fields = available_preset_fields(series, PRESET_TEMP_FIELDS)
    available_temp_fields = [
        field for field in PRESET_TEMP_FIELDS if field in available
    ]
    lpi_fields = available_preset_fields(series, PRESET_LPI_FIELDS)
    available_lpi_fields = [
        field for field in PRESET_LPI_FIELDS if field in available
    ]
    location = f"{source}" if source is not None else "The selected export"

    if preset == "freq":
        require_preset_fields(series, preset, ["freq"], source=source)
        fields = ["freq"]
        if "uncore_freq" in numeric:
            fields.append("uncore_freq")
        return fields, [], "armstat summary: frequency"
    if preset == "power":
        require_preset_fields(series, preset, ["power"], source=source)
        return ["power"], [], "armstat summary: power"
    if preset == "temp":
        if not available_temp_fields:
            raise SystemExit(
                f"{location} does not contain any summary temperature field "
                f"(temp0..temp3). {PRESET_CAPTURE_HINTS['temp']}"
            )
        return temp_fields or available_temp_fields, [], (
            "armstat summary: temperature"
        )
    if preset == "power-temp":
        require_preset_fields(series, preset, ["power"], source=source)
        if not available_temp_fields:
            raise SystemExit(
                f"{location} does not contain any summary temperature field "
                f"(temp0..temp3). {PRESET_CAPTURE_HINTS['temp']}"
            )
        return ["power"], temp_fields or available_temp_fields, (
            "armstat summary: power vs temperature"
        )
    if preset == "idle-lpi":
        require_preset_fields(series, preset, ["busy_percent", "idle_percent"],
                              source=source)
        if not available_lpi_fields:
            raise SystemExit(
                f"{location} does not contain any summary idle-state field "
                f"(lpi0..lpi7). {PRESET_CAPTURE_HINTS['idle-lpi']}"
            )
        result_fields = [
            "busy_percent",
            "idle_percent",
            *(lpi_fields or available_lpi_fields),
        ]
        return result_fields, [], "armstat summary: busy/idle/lpi"
    if preset == "busy-bounds":
        fields = PRESET_FIELDS["busy-bounds"]
        require_preset_fields(series, preset, fields, source=source)
        return list(fields), [], "armstat summary: busy bounds"
    if preset == "sysstat":
        system_fields = PRESET_FIELDS["sysstat"][:3]
        require_preset_fields(series, preset, system_fields, source=source)
        memory_field = PRESET_FIELDS["sysstat"][3]
        right_fields = [memory_field] if memory_field in numeric else []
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
    first = resolved[0]
    if all(
        (left, right) == (first[0], first[1])
        for left, right, _title in resolved[1:]
    ):
        return first
    aligned = _align_summary_preset_gaps(series_list, resolved, preset)
    if aligned is not None:
        return aligned
    return resolve_common_preset_shared(
        series_list, sources, preset, resolve_preset
    )


def _preset_optional_spec(preset: str):
    if preset == "freq":
        return ["uncore_freq"], lambda chosen: (["freq", *chosen], [])
    if preset == "sysstat":
        return list(PRESET_FIELDS["sysstat"][3:]), lambda chosen: (
            list(PRESET_FIELDS["sysstat"][:3]), chosen
        )
    if preset == "temp":
        return list(PRESET_TEMP_FIELDS), lambda chosen: (chosen, [])
    if preset == "power-temp":
        return list(PRESET_TEMP_FIELDS), lambda chosen: (["power"], chosen)
    if preset == "idle-lpi":
        return list(PRESET_LPI_FIELDS), lambda chosen: (
            ["busy_percent", "idle_percent", *chosen], []
        )
    return None


def _align_summary_preset_gaps(
    series_list: Sequence[SeriesData],
    resolved: Sequence[Tuple[List[str], List[str], str]],
    preset: str,
) -> Optional[Tuple[List[str], List[str], str]]:
    """Align inputs with no selected optional data to peers that have it."""
    spec = _preset_optional_spec(preset)
    if spec is None:
        return None
    optional_fields, build = spec
    numeric_lists = [
        [field for field in optional_fields if field in series.numeric_fields]
        for series in series_list
    ]
    distinct = {tuple(fields) for fields in numeric_lists if fields}
    if len(distinct) > 1:
        return None
    if not distinct:
        raise SystemExit(
            f"The '{preset}' preset has no numeric values in the selected "
            "samples and time range of any input."
        )
    chosen = list(next(iter(distinct)))
    for series, numeric in zip(series_list, numeric_lists):
        if numeric:
            continue
        available = set(field_candidates(series))
        if not all(field in available for field in chosen):
            return None
    fields = [build(chosen) for _series in series_list]
    first = fields[0]
    if any(item != first for item in fields[1:]):
        return None
    return first[0], first[1], resolved[0][2]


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
    comparison_x = [value for values in aligned_x for value in values]
    fig, ax1 = create_plot_axes(plt, x_label)
    color_map = plt.get_cmap("tab10")
    handles, legend_labels = [], []

    for field_index, field in enumerate(left_fields):
        for input_index, (series, input_label) in enumerate(
            zip(series_list, labels)
        ):
            if not summary_field_has_data(series, field):
                continue
            plot_series_line(
                ax1, handles, legend_labels, aligned_x[input_index],
                extract_series(series.rows, field), smooth_window,
                label=summary_series_label(input_label, field),
                color=color_map(field_index % color_map.N),
                linewidth=2,
                linestyle=comparison_line_style(input_index),
            )

    left_axis_color = color_map(0)
    ax1.set_ylabel(field_axis_label(left_fields), color=left_axis_color)
    ax1.tick_params(axis="y", labelcolor=left_axis_color)

    if right_fields:
        ax2 = ax1.twinx()
        for field_index, field in enumerate(right_fields):
            for input_index, (series, input_label) in enumerate(
                zip(series_list, labels)
            ):
                if not summary_field_has_data(series, field):
                    continue
                plot_series_line(
                    ax2, handles, legend_labels, aligned_x[input_index],
                    extract_series(series.rows, field), smooth_window,
                    label=summary_series_label(input_label, field),
                    color=color_map(
                        (len(left_fields) + field_index) % color_map.N
                    ),
                    linewidth=1.6,
                    linestyle=comparison_line_style(input_index),
                    alpha=0.65,
                )

        right_axis_color = color_map(len(left_fields) % color_map.N)
        ax2.set_ylabel(field_axis_label(right_fields), color=right_axis_color)
        ax2.tick_params(axis="y", labelcolor=right_axis_color)

    finish_plot(fig, plt, mdates, ax1, comparison_x, handles,
                legend_labels, title, output_path, save_figure)


SUMMARY_HELP_EPILOG = """\
Common tasks:
  armstat -S -f json -o summary.json -i 1 -n 60
  armstat-plot-summary summary.json --preset freq
  armstat-plot-summary summary.json --y power --y2 temp0
  armstat -S -s idle -f json -o idle.json -i 1 -n 60
  armstat-plot-summary idle.json --preset idle-lpi
  armstat-plot-summary idle.json --preset busy-bounds
  armstat -S -s sysstat -f json -o sysstat.json -i 1 -n 60
  armstat-plot-summary sysstat.json --preset sysstat
  armstat-plot-summary before.json after.json --preset freq \\
      --label before --label after

Preset captures:
  freq, power, temp, power-temp   default common summary (-S) when sources exist
  idle-lpi, busy-bounds           armstat -S -s idle ... (or -a/--all)
  sysstat                         armstat -S -s sysstat ... (or -a/--all)
  Temperature is a summary-only field; CPU rows never carry temperature.

Time window:
  A whole-second --end-time includes that entire second; add fractional seconds
  for an exact instant. An ISO date-only --end-time covers that whole local
  calendar day.
  --sample-range is applied before the time window.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot armstat summary exports. JSON, NDJSON, and current CSV exports "
            "carry timestamps."
        ),
        epilog=SUMMARY_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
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
        "freq, power, temp, power-temp, idle-lpi, busy-bounds, or sysstat",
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
    require_plot_field(args, PRESET_NAMES)
    left = [resolve_common_field(
        args.y, series_list, input_paths, kind="summary"
    )]
    right = (
        [resolve_common_field(
            args.y2, series_list, input_paths, kind="summary"
        )]
        if args.y2 else []
    )
    return left, right, None


def _resolve_single_fields(args, series):
    if args.preset:
        return resolve_preset(series, args.preset)
    require_plot_field(args, PRESET_NAMES)
    left = [resolve_field_name(
        args.y, field_candidates(series), kind="summary"
    )]
    right = (
        [resolve_field_name(
            args.y2, field_candidates(series), kind="summary"
        )]
        if args.y2 else []
    )
    return left, right, None


def require_summary_field_data(series_list: Sequence[SeriesData],
                               fields: Sequence[str],
                               labels: Optional[Sequence[str]] = None) -> None:
    checked = set()
    for field in fields:
        if field in checked:
            continue
        checked.add(field)
        present = [
            summary_field_has_data(series, field) for series in series_list
        ]
        if not any(present):
            if len(series_list) > 1:
                raise SystemExit(
                    f"Field '{field}' has no numeric values in the selected "
                    "samples and time range of any input."
                )
            raise SystemExit(
                f"Field '{field}' has no numeric values for the selected "
                "samples and time range."
            )
        if len(series_list) > 1:
            missing = [
                labels[index] if labels is not None and index < len(labels)
                else f"input {index + 1}"
                for index, present_flag in enumerate(present)
                if not present_flag
            ]
            if missing:
                print(
                    f"Warning: skipping summary '{field}' lines with no "
                    f"numeric data: {', '.join(missing)}",
                    file=sys.stderr,
                )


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
    require_summary_field_data(
        series_list,
        [*left_fields, *right_fields],
        labels if multiple_inputs else None,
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
