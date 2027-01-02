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
import math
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
    add_chart_argument,
    add_help_alias,
    add_label_and_recovery_arguments,
    add_metric_output_arguments,
    add_preset_argument,
    casefold_choice,
    comparison_label_component,
    parse_plot_args,
    require_plot_field,
    requested_y_fields,
    resolve_input_labels,
    resolve_output_path,
    validate_common_plot_options,
)
from plot_core import (  # noqa: E402
    POWER_FIELDS,
    TEMP_FIELDS,
    UNCORE_FIELDS,
    field_axis_label,
    field_display_label,
    field_list_label,
    format_stat_number,
    format_stat_x,
    is_finite_number,
    series_statistics,
    smooth_series,  # compatibility re-export
    to_float,
)
from plot_render import (  # noqa: E402
    comparison_line_style,
    finish_standalone_plot,
    finish_panel_plot,
    new_distribution_axes,
    new_panel_axes,
    plot_series_line,
    save_figure,
)
from plot_validation import (  # noqa: E402
    align_comparison_x_axes,
    require_comparable_x_axes,
    resolve_common_preset,
)

PRESET_NAMES = (
    "freq", "power", "temp", "busy", "ipc", "throttle",
)
PRESET_TEMP_FIELDS = TEMP_FIELDS
SUMMARY_OVERVIEW_FIELDS = (
    "freq", *UNCORE_FIELDS, *POWER_FIELDS, *TEMP_FIELDS, "ipc", "busy_percent",
)
SUMMARY_LINE_WARNING_LIMIT = 24
PRESET_FIELDS = {
    "freq": ["freq", *UNCORE_FIELDS],
    "power": list(POWER_FIELDS),
    "temp": list(PRESET_TEMP_FIELDS),
    "busy": ["busy_percent"],
    "ipc": ["ipc"],
    "throttle": [
        "freq", *UNCORE_FIELDS, *POWER_FIELDS, *PRESET_TEMP_FIELDS,
        "ipc", "busy_percent",
    ],
}
PRESET_CAPTURE_HINTS = {
    "freq": "Capture with 'armstat -S -f json -o summary.json'.",
    "power": "Capture with 'armstat -S -f json -o summary.json'.",
    "temp": (
        "Capture with 'armstat -S -f json -o summary.json' on a host with "
        "temperature sensors."
    ),
    "busy": "Capture with 'armstat -S -f json -o summary.json'.",
    "ipc": (
        "Capture PMU events with 'armstat -S -s ipc -f json -o summary.json' "
        "(or -p cycles,instructions; PMU access required)."
    ),
    "throttle": (
        "Capture summary frequency (including uncore UIDs), power, "
        "temperature, IPC, and busy fields with "
        "'armstat -S -f json -o summary.json' (add -s ipc/-s idle or use "
        "-a/--all when those fields are not in the default view)."
    ),
}

# Summary panels can show up to 16 temperature slots. tab20's even entries
# are the ten tab10 colors, so keep those first for up to ten series and
# append the lighter tab20 variants for slots 11-20.
SUMMARY_COLOR_ORDER = (
    0, 2, 4, 6, 8, 10, 12, 14, 16, 18,
    1, 3, 5, 7, 9, 11, 13, 15, 17, 19,
)


def summary_color_cycle(plt) -> List[object]:
    """Return a dark-first tab20 palette (tab10 colors first)."""
    color_map = plt.get_cmap("tab20")
    return [color_map(index) for index in SUMMARY_COLOR_ORDER]


def extract_series(rows: List[Dict[str, object]], field: str) -> List[float]:
    return [to_float(row.get(field)) for row in rows]


def summary_field_has_data(series: SeriesData, field: str) -> bool:
    return any(is_finite_number(row.get(field)) for row in series.rows)


def summary_series_label(input_label: Optional[str], field: str) -> str:
    return summary_series_display_label(input_label, field, raw_labels=True)


def summary_series_display_label(input_label: Optional[str], field: str,
                                 *, raw_labels: bool) -> str:
    if raw_labels:
        return f"{input_label}:{field}" if input_label else field
    label = field_display_label(field)
    return f"{input_label} · {label}" if input_label else label


def summary_panels_title(panels: Sequence[Sequence[str]], *,
                         comparison: bool = False,
                         raw_labels: bool = False) -> str:
    def names(fields: Sequence[str]) -> str:
        return ", ".join(
            field if raw_labels else field_display_label(field)
            for field in fields
        )

    if len(panels) == 1:
        title = names(panels[0])
    elif len(panels) == 2:
        title = f"{names(panels[0])} vs {names(panels[1])}"
    else:
        title = "Summary: " + ", ".join(names(panel) for panel in panels)
    if comparison:
        title += " — comparison"
    return title


def summary_plot_title(left_fields: Sequence[str],
                       right_fields: Sequence[str], *,
                       comparison: bool = False,
                       raw_labels: bool = False) -> str:
    panels = [left_fields]
    if right_fields:
        panels.append(right_fields)
    return summary_panels_title(
        panels, comparison=comparison, raw_labels=raw_labels
    )


def build_summary_overview(series: SeriesData
                           ) -> Tuple[List[List[str]], List[str]]:
    """Return the default summary panels and labels of skipped fields."""
    available = set(field_candidates(series))

    def numeric(field: str) -> bool:
        return field in available and summary_field_has_data(series, field)

    panels: List[List[str]] = []
    skipped: List[str] = []
    freq_fields: List[str] = []
    if numeric("freq"):
        freq_fields.append("freq")
    else:
        skipped.append("Freq")
    freq_fields.extend(
        field for field in UNCORE_FIELDS if numeric(field)
    )
    if freq_fields:
        panels.append(freq_fields)
    power_fields = [
        field for field in POWER_FIELDS if numeric(field)
    ]
    if power_fields:
        panels.append(power_fields)
    else:
        skipped.append("Power")
    temp_fields = [
        field for field in PRESET_TEMP_FIELDS if numeric(field)
    ]
    if temp_fields:
        panels.append(temp_fields)
    else:
        skipped.append("Temp")
    if numeric("ipc"):
        panels.append(["ipc"])
    else:
        skipped.append("IPC")
    if numeric("busy_percent"):
        panels.append(["busy_percent"])
    else:
        skipped.append("Busy%")
    if not panels:
        raise SystemExit(
            "The export does not contain any numeric data for the summary "
            "overview (Freq/Uncore, Power, Temp, IPC, Busy%). Use --preset or "
            "--y/--y1..--y10, or --list-fields."
        )
    return panels, skipped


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
    if preset == "throttle":
        raise SystemExit(
            "The 'throttle' preset is single-input only. Use --preset "
            "throttle on one summary export."
        )
    temp_fields = available_preset_fields(series, PRESET_TEMP_FIELDS)
    location = f"{source}" if source is not None else "the selected export"

    if preset == "freq":
        require_preset_fields(series, preset, ["freq"], source=source)
        fields = ["freq", *available_preset_fields(series, UNCORE_FIELDS)]
        return fields, [], "Freq"
    if preset == "power":
        power_fields = available_preset_fields(series, POWER_FIELDS)
        if not power_fields:
            raise SystemExit(
                f"{location[:1].upper()}{location[1:]} does not contain any "
                f"numeric summary power field (power00..power05); the 'power' "
                f"preset requires at least one. "
                f"{PRESET_CAPTURE_HINTS['power']} "
                "Use --list-fields to inspect available data."
            )
        return power_fields, [], "Power"
    if preset == "temp":
        if not temp_fields:
            raise SystemExit(
                f"{location[:1].upper()}{location[1:]} does not contain any "
                f"summary temperature field "
                f"(temp0..temp15). {PRESET_CAPTURE_HINTS['temp']}"
            )
        return temp_fields, [], "Temp"
    if preset == "busy":
        require_preset_fields(series, preset, ["busy_percent"], source=source)
        return ["busy_percent"], [], "Busy%"
    if preset == "ipc":
        require_preset_fields(series, preset, ["ipc"], source=source)
        return ["ipc"], [], "IPC"

    raise SystemExit(f"Unknown preset '{preset}'.")


def resolve_preset_panels(series: SeriesData, preset: str,
                          *, source: Optional[Path] = None
                          ) -> Tuple[List[List[str]], str]:
    if preset == "throttle":
        panels, skipped = build_summary_overview(series)
        if skipped:
            print(
                "Warning: throttle preset skipped unavailable fields: "
                + ", ".join(skipped) + ".",
                file=sys.stderr,
            )
        return panels, "Throttle"
    left, right, title = resolve_preset(series, preset, source=source)
    panels = [left]
    if right:
        panels.append(right)
    return panels, title


def summary_panels_metric_label(panels: Sequence[Sequence[str]],
                                preset: Optional[str] = None) -> str:
    if preset:
        return "overview" if preset == "overview" else f"preset_{preset}"
    safe_parts: List[str] = []
    for index, panel in enumerate(panels):
        if index:
            safe_parts.append("vs")
        safe_parts.extend(field.replace(".", "_") for field in panel)
    return "__".join(safe_parts)


def _warn_if_many_summary_lines(panels: Sequence[Sequence[str]],
                                input_count: int) -> None:
    lines = sum(len(panel) for panel in panels) * input_count
    if lines <= SUMMARY_LINE_WARNING_LIMIT:
        return
    print(
        f"Warning: this comparison can draw up to {lines} lines "
        f"({input_count} input(s) × {sum(len(panel) for panel in panels)} "
        "field(s)); narrow with --y/--y1..--y10 or split the comparison.",
        file=sys.stderr,
    )


def summary_metric_label(left_fields: Sequence[str],
                         right_fields: Sequence[str],
                         preset: Optional[str] = None) -> str:
    panels = [left_fields]
    if right_fields:
        panels.append(right_fields)
    return summary_panels_metric_label(panels, preset)


def build_output_path(input_path: Path,
                      left_fields: Sequence[str],
                      right_fields: Sequence[str],
                      preset: Optional[str] = None,
                      output_dir: Optional[Path] = None,
                      extension: str = "png",
                      *,
                      panels: Optional[Sequence[Sequence[str]]] = None,
                      chart: str = "line") -> Path:
    safe = (
        summary_panels_metric_label(panels, preset)
        if panels is not None
        else summary_metric_label(left_fields, right_fields, preset)
    )
    chart_suffix = f"__{chart}" if chart and chart != "line" else ""
    filename = f"{input_path.stem}__{safe}{chart_suffix}.{extension}"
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
    *,
    panels: Optional[Sequence[Sequence[str]]] = None,
) -> Path:
    if not input_paths:
        raise ValueError("At least one input path is required.")
    safe = (
        summary_panels_metric_label(panels, preset)
        if panels is not None
        else summary_metric_label(left_fields, right_fields, preset)
    )
    filename = (
        f"compare__{comparison_label_component(labels)}__{safe}.{extension}"
    )
    if output_dir is not None:
        return output_dir / filename
    return input_paths[0].with_name(filename)


def plot_summary_panels(
    series: SeriesData,
    panels: Sequence[Sequence[str]],
    output_path: Path,
    title: Optional[str],
    smooth_window: int,
    *,
    input_label: Optional[str] = None,
    raw_labels: bool = False,
) -> None:
    fields_by_panel = [list(fields) for fields in panels if fields]
    if not fields_by_panel:
        raise ValueError("At least one panel with fields is required.")
    plt, mdates, fig, axes = new_panel_axes(
        series.x_label, len(fields_by_panel)
    )
    color_cycle = summary_color_cycle(plt)
    panel_handles, panel_labels = [], []
    for axis, fields in zip(axes, fields_by_panel):
        handles, labels = [], []
        for index, field in enumerate(fields):
            plot_series_line(
                axis, handles, labels, series.x_values,
                extract_series(series.rows, field), smooth_window,
                label=summary_series_display_label(
                    input_label, field, raw_labels=raw_labels
                ),
                color=color_cycle[index % len(color_cycle)],
                linewidth=2,
            )
        axis.set_ylabel(field_axis_label(fields, raw_labels=raw_labels))
        panel_handles.append(handles)
        panel_labels.append(labels)

    finish_panel_plot(
        fig, plt, mdates, axes, series.x_values,
        panel_handles, panel_labels, title, output_path, save_figure,
        per_panel_legends=True,
    )


def plot_summary(
    series: SeriesData,
    left_fields: Sequence[str],
    right_fields: Sequence[str],
    output_path: Path,
    title: Optional[str],
    smooth_window: int,
    *,
    input_label: Optional[str] = None,
    raw_labels: bool = False,
) -> None:
    panels = [left_fields]
    if right_fields:
        panels.append(right_fields)
    plot_summary_panels(
        series, panels, output_path, title, smooth_window,
        input_label=input_label, raw_labels=raw_labels,
    )


def _summary_finite_values(series: SeriesData,
                           field: str) -> List[float]:
    return [
        value for value in extract_series(series.rows, field)
        if math.isfinite(value)
    ]


def plot_summary_box_panels(
    series: SeriesData,
    panels: Sequence[Sequence[str]],
    output_path: Path,
    title: Optional[str],
    *,
    input_label: Optional[str] = None,
    raw_labels: bool = False,
) -> None:
    """Draw one box-and-whisker distribution per field in each panel."""
    fields_by_panel = [list(fields) for fields in panels if fields]
    if not fields_by_panel:
        raise ValueError("At least one panel with fields is required.")
    plt, fig, axes = new_distribution_axes(len(fields_by_panel))
    color_cycle = summary_color_cycle(plt)
    for axis, fields in zip(axes, fields_by_panel):
        positions: List[int] = []
        labels: List[str] = []
        datasets: List[List[float]] = []
        for field in fields:
            values = _summary_finite_values(series, field)
            if not values:
                continue
            positions.append(len(datasets) + 1)
            labels.append(summary_series_display_label(
                input_label, field, raw_labels=raw_labels
            ))
            datasets.append(values)
        if not datasets:
            axis.text(
                0.5, 0.5, "No numeric data",
                ha="center", va="center", transform=axis.transAxes,
                color="#6b7280",
            )
            axis.set_ylabel(field_axis_label(fields, raw_labels=raw_labels))
            continue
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
        for index, patch in enumerate(box["boxes"]):
            patch.set_facecolor(color_cycle[index % len(color_cycle)])
            patch.set_alpha(0.65)
        axis.set_xticks(positions)
        axis.set_xticklabels(
            labels,
            rotation=30 if len(labels) > 1 else 0,
            ha="right" if len(labels) > 1 else "center",
            fontsize="small" if len(labels) > 8 else "medium",
        )
        axis.set_ylabel(field_axis_label(fields, raw_labels=raw_labels))
        axis.grid(True, axis="y", linestyle="--", alpha=0.35)
        axis.set_axisbelow(True)
    finish_standalone_plot(
        fig, plt, title or "Summary distributions", output_path, save_figure
    )


def plot_summary_hist_panels(
    series: SeriesData,
    panels: Sequence[Sequence[str]],
    output_path: Path,
    title: Optional[str],
    *,
    input_label: Optional[str] = None,
    raw_labels: bool = False,
) -> None:
    """Draw overlapped histograms for the fields sharing each panel."""
    fields_by_panel = [list(fields) for fields in panels if fields]
    if not fields_by_panel:
        raise ValueError("At least one panel with fields is required.")
    plt, fig, axes = new_distribution_axes(len(fields_by_panel))
    color_cycle = summary_color_cycle(plt)
    for axis, fields in zip(axes, fields_by_panel):
        labels: List[str] = []
        datasets: List[List[float]] = []
        for field in fields:
            values = _summary_finite_values(series, field)
            if not values:
                continue
            labels.append(summary_series_display_label(
                input_label, field, raw_labels=raw_labels
            ))
            datasets.append(values)
        if not datasets:
            axis.text(
                0.5, 0.5, "No numeric data",
                ha="center", va="center", transform=axis.transAxes,
                color="#6b7280",
            )
            continue
        combined = [value for values in datasets for value in values]
        low, high = min(combined), max(combined)
        if low == high:
            low, high = low - 0.5, high + 0.5
        largest = max(len(values) for values in datasets)
        bins = min(60, max(8, int(math.sqrt(largest))))
        colors = [
            color_cycle[index % len(color_cycle)]
            for index in range(len(datasets))
        ]
        axis.hist(
            datasets,
            bins=bins,
            range=(low, high),
            color=colors,
            alpha=0.45,
            label=labels if len(labels) > 1 else None,
            edgecolor="white",
            linewidth=0.4,
        )
        axis.set_xlabel(field_axis_label(fields, raw_labels=raw_labels))
        axis.set_ylabel("Samples")
        axis.grid(True, axis="y", linestyle="--", alpha=0.35)
        axis.set_axisbelow(True)
        if len(labels) > 1:
            axis.legend(
                loc="best",
                frameon=False,
                fontsize="x-small" if len(labels) > 8 else "small",
                ncol=min(4, len(labels)),
            )
    finish_standalone_plot(
        fig, plt, title or "Summary distributions", output_path, save_figure
    )


def plot_summary_comparison_panels(
    series_list: Sequence[SeriesData],
    labels: Sequence[str],
    panels: Sequence[Sequence[str]],
    output_path: Path,
    title: Optional[str],
    smooth_window: int,
    sources: Optional[Sequence[Path]] = None,
    raw_labels: bool = False,
    align: str = "elapsed",
) -> None:
    """Overlay the same summary fields from multiple captures."""
    if len(series_list) != len(labels):
        raise ValueError("labels must match series_list.")
    aligned_x, x_label = align_comparison_x_axes(
        series_list, sources, align=align
    )
    comparison_x = [value for values in aligned_x for value in values]
    fields_by_panel = [list(fields) for fields in panels if fields]
    if not fields_by_panel:
        raise ValueError("At least one panel with fields is required.")
    plt, mdates, fig, axes = new_panel_axes(
        x_label, len(fields_by_panel)
    )
    color_cycle = summary_color_cycle(plt)
    panel_handles, panel_labels = [], []
    for axis, fields in zip(axes, fields_by_panel):
        handles, legend_labels = [], []
        for field_index, field in enumerate(fields):
            for input_index, (series, input_label) in enumerate(
                zip(series_list, labels)
            ):
                if not summary_field_has_data(series, field):
                    continue
                plot_series_line(
                    axis, handles, legend_labels, aligned_x[input_index],
                    extract_series(series.rows, field), smooth_window,
                    label=summary_series_display_label(
                        input_label, field, raw_labels=raw_labels
                    ),
                    color=color_cycle[field_index % len(color_cycle)],
                    linewidth=2,
                    linestyle=comparison_line_style(input_index),
                )
        axis.set_ylabel(field_axis_label(fields, raw_labels=raw_labels))
        panel_handles.append(handles)
        panel_labels.append(legend_labels)

    finish_panel_plot(
        fig, plt, mdates, axes, comparison_x,
        panel_handles, panel_labels, title, output_path, save_figure,
        per_panel_legends=True,
    )


def plot_summary_comparison(
    series_list: Sequence[SeriesData],
    labels: Sequence[str],
    left_fields: Sequence[str],
    right_fields: Sequence[str],
    output_path: Path,
    title: Optional[str],
    smooth_window: int,
    sources: Optional[Sequence[Path]] = None,
    raw_labels: bool = False,
    align: str = "elapsed",
) -> None:
    panels = [left_fields]
    if right_fields:
        panels.append(right_fields)
    plot_summary_comparison_panels(
        series_list, labels, panels, output_path, title, smooth_window,
        sources=sources, raw_labels=raw_labels, align=align,
    )


SUMMARY_HELP_EPILOG = """\
Common tasks:
  armstat -S -f json -o summary.json -i 1 -n 60
  armstat-plot summary summary.json
  armstat-plot summary summary.json --preset freq
  armstat-plot summary summary.json --preset ipc
  armstat-plot summary summary.json --y power00 --y2 temp0
  armstat-plot summary summary.json --y1 freq --y2 power00 --y3 temp0 \\
      --y4 ipc --y5 busy_percent
  armstat-plot summary summary.json --preset busy --chart box
  armstat-plot summary summary.json --preset temp --chart hist
  armstat-plot summary summary.json --last 5
  armstat-plot summary summary.json --list-fields

With no --preset/--y, the available default overview fields Freq/Uncore, Power,
Temp, IPC, and Busy% are drawn as separate stacked panels; available numeric
uncore00..uncore03 are grouped into the Freq panel in UID order and available
numeric power00..power05 are grouped into the Power panel in sensor order.
--y/--y1 selects the first panel and --y2..--y10 add up to nine more panels
(ten total; 6-10 panels use two columns of up to five). Legends use
human-readable names; 1-5 panel charts put a legend beside each multi-series
panel, while 6-10 panel grids share one legend. Advanced:
--raw-labels restores raw field IDs for machine-oriented workflows.

Preset captures:
  freq, power, temp, busy, ipc    default common summary (-S) when sources exist
  (freq preset and the Freq overview panel add numeric uncore00..uncore03 /
  Uncore00..Uncore03 when available; the power preset and the Power overview
  panel add numeric power00..power05 / Power1..Power6 when available; the temp
  preset and the Temp overview panel add numeric temp0..temp15 / Temp1..Temp16
  when available)
  throttle                        same summary overview fields; single input
  Temperature is a summary-only field; CPU rows never carry temperature.

Extensions (optional):
  --chart line|box|hist    line (default) draws time-series panels; box draws
                           box-and-whisker distributions per field; hist draws
                           overlapped histograms for the fields in each panel.
                           Non-line charts support one input only and do not
                           use --smooth.
  --stats                  Print min/avg/max/p95 and peak time.
  --raw-labels             Restore raw machine field IDs (advanced).
  Multiple INPUTs          Compare captures: strict field matching, default
                           elapsed alignment (--align wall for absolute time),
                           one --label per input, at most 4 inputs.

Option conventions:
  Long options ignore case and treat '-' and '_' as equivalent, as in armstat
  (--raw-labels/--raw_labels, --output-dir/--output_dir). Short options are
  case-sensitive. -o/--out/--output writes the image; -f/--format chooses
  png/svg/pdf; -l/--list is an alias of --list-fields; -? prints help.
  Preset names and choice values are case-insensitive.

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
            "Plot one armstat summary export as time-series panels, box "
            "plots, or histograms. JSON, NDJSON, and current CSV exports "
            "carry timestamps. With no --preset/--y, the available "
            "Freq/Uncore/Power/Temp/IPC/Busy% overview is plotted."
        ),
        epilog=SUMMARY_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "inputs", nargs="+", metavar="INPUT",
        help=(
            "Summary JSON, NDJSON, or CSV exported by armstat. Multiple "
            "inputs enable comparison (extension)."
        ),
    )
    add_label_and_recovery_arguments(parser)
    add_preset_argument(
        parser, PRESET_NAMES,
        "freq, power, temp, busy, ipc, or throttle",
        value_type=casefold_choice,
    )
    add_chart_argument(
        parser, ("line", "box", "hist"),
        "line (time-series panels, default), box (box-and-whisker distribution "
        "per field), or hist (histogram per field)",
    )
    add_metric_output_arguments(parser, "summary")
    add_help_alias(parser)
    return parse_plot_args(parser)


def _validate_mode_options(args, multiple_inputs):
    if args.list_fields and multiple_inputs:
        raise SystemExit(
            "--list-fields only supports a single input. "
            "Inspect each capture separately."
        )
    if multiple_inputs and args.preset == "throttle":
        raise SystemExit(
            "The 'throttle' preset is single-input only. Plot each capture "
            "separately or use --y/--y2 for a comparison."
        )
    chart = getattr(args, "chart", "line")
    if multiple_inputs and chart != "line":
        raise SystemExit(
            f"--chart {chart} only supports a single input; comparison "
            "plots are line-only. Plot each capture separately."
        )


def _load_fields(args):
    if args.list_fields:
        return None
    if args.preset:
        return PRESET_FIELDS[args.preset]
    requested = requested_y_fields(args)
    if requested:
        return requested
    return None


def _load_series(args, input_paths, fields):
    return [
        load_summary_series(
            path, args.sample_range, fields=fields,
            start_time=args.start_time, end_time=args.end_time,
            recover_tail=args.recover_tail,
            last=getattr(args, "last", None),
        )
        for path in input_paths
    ]


def _resolve_comparison_fields(args, input_paths, series_list):
    require_comparable_x_axes(series_list, input_paths)
    raw_labels = getattr(args, "raw_labels", False)
    if args.preset:
        left, right, title = resolve_common_preset(
            series_list, input_paths, args.preset, resolve_preset
        )
        panels = [left]
        if right:
            panels.append(right)
        return panels, f"{title} — comparison"
    requested = requested_y_fields(args)
    if not requested:
        require_plot_field(args, PRESET_NAMES)
    panels = []
    for requested_field in requested:
        field = resolve_common_field(
            requested_field, series_list, input_paths, kind="summary"
        )
        panels.append([field])
    return panels, summary_panels_title(
        panels, comparison=True, raw_labels=raw_labels
    )


def _resolve_single_fields(args, series):
    if args.preset:
        return resolve_preset_panels(series, args.preset)
    requested = requested_y_fields(args)
    if not requested:
        require_plot_field(args, PRESET_NAMES)
    panels = []
    for requested_field in requested:
        field = resolve_field_name(
            requested_field, field_candidates(series), kind="summary"
        )
        panels.append([field])
    return panels, summary_panels_title(
        panels, raw_labels=getattr(args, "raw_labels", False)
    )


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


def _resolve_output_path(args, multiple_inputs, input_paths, labels, panels):
    left_fields = panels[0]
    right_fields = panels[1] if len(panels) > 1 else []
    preset_label = args.preset or (
        "overview" if getattr(args, "overview", False) else None
    )
    if multiple_inputs:
        return resolve_output_path(
            args,
            lambda output_dir: build_comparison_output_path(
                input_paths, labels, left_fields, right_fields,
                preset_label, output_dir, args.format, panels=panels,
            ),
        )
    return resolve_output_path(
        args,
        lambda output_dir: build_output_path(
            input_paths[0], left_fields, right_fields,
            preset_label, output_dir, args.format, panels=panels,
            chart=getattr(args, "chart", "line"),
        ),
    )


def _render_summary(args, multiple_inputs, series_list, labels, input_paths,
                    panels, default_title, output_path):
    raw_labels = getattr(args, "raw_labels", False)
    chart = getattr(args, "chart", "line")
    if chart != "line":
        input_label = labels[0] if args.label is not None else None
        title = args.title
        if title is None:
            total_fields = sum(len(panel) for panel in panels)
            if chart == "box":
                noun = (
                    "distribution" if total_fields == 1
                    else "distributions"
                )
            else:
                noun = "histogram" if total_fields == 1 else "histograms"
            title = f"{default_title} — {noun}"
        renderer = (
            plot_summary_box_panels if chart == "box"
            else plot_summary_hist_panels
        )
        renderer(
            series_list[0], panels, output_path,
            title,
            input_label=input_label, raw_labels=raw_labels,
        )
        return
    if multiple_inputs:
        left_fields = panels[0]
        right_fields = panels[1] if len(panels) > 1 else []
        if len(panels) <= 2:
            plot_summary_comparison(
                series_list, labels, left_fields, right_fields, output_path,
                args.title or default_title, args.smooth, sources=input_paths,
                raw_labels=raw_labels, align=getattr(args, "align", "elapsed"),
            )
        else:
            plot_summary_comparison_panels(
                series_list, labels, panels, output_path,
                args.title or default_title, args.smooth, sources=input_paths,
                raw_labels=raw_labels, align=getattr(args, "align", "elapsed"),
            )
    else:
        input_label = labels[0] if args.label is not None else None
        if len(panels) <= 2:
            plot_summary(
                series_list[0], panels[0],
                panels[1] if len(panels) > 1 else [],
                output_path, args.title or default_title, args.smooth,
                input_label=input_label, raw_labels=raw_labels,
            )
        else:
            plot_summary_panels(
                series_list[0], panels, output_path,
                args.title or default_title, args.smooth,
                input_label=input_label, raw_labels=raw_labels,
            )


def print_summary_stats(series_list, labels, panels, *,
                        multiple_inputs, raw_labels=False):
    fields = []
    for panel in panels:
        for field in panel:
            if field not in fields:
                fields.append(field)
    for index, series in enumerate(series_list):
        prefix = f"stats [{labels[index]}]" if multiple_inputs else "stats"
        window = ""
        if series.x_values:
            window = (
                f", {format_stat_x(series.x_values[0])}.."
                f"{format_stat_x(series.x_values[-1])}"
            )
        print(f"{prefix}: {len(series.x_values)} samples{window}")
        for field in fields:
            label = field if raw_labels else field_display_label(field)
            stats = series_statistics(
                series.x_values, extract_series(series.rows, field)
            )
            if not stats["count"]:
                print(f"  {label}: n=0 (no numeric data)")
                continue
            print(
                f"  {label}: n={stats['count']}, "
                f"min={format_stat_number(stats['min'])}, "
                f"avg={format_stat_number(stats['avg'])}, "
                f"max={format_stat_number(stats['max'])}, "
                f"p95={format_stat_number(stats['p95'])}, "
                f"peak={format_stat_x(stats['peak_x'])} "
                f"({format_stat_number(stats['peak_value'])})"
            )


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
    fields = _load_fields(args)
    series_list = _load_series(args, input_paths, fields)
    if args.list_fields:
        list_fields(series_list[0])
        return 0
    validate_common_plot_options(args)

    requested = requested_y_fields(args)
    if not args.preset and not requested:
        if multiple_inputs:
            raise SystemExit(
                "Give --preset or --y/--y1..--y10 for comparisons; the "
                "default summary overview is single-input only."
            )
        panels, skipped = build_summary_overview(series_list[0])
        if skipped:
            print(
                "Warning: default summary overview skipped unavailable "
                "fields: " + ", ".join(skipped) + ".",
                file=sys.stderr,
            )
        args.overview = True
        default_title = "Summary Overview"
    elif multiple_inputs:
        panels, default_title = _resolve_comparison_fields(
            args, input_paths, series_list
        )
    else:
        panels, default_title = _resolve_single_fields(
            args, series_list[0]
        )
    all_fields = [field for panel in panels for field in panel]
    require_summary_field_data(
        series_list,
        all_fields,
        labels if multiple_inputs else None,
    )
    output_path = _resolve_output_path(
        args, multiple_inputs, input_paths, labels, panels
    )
    if multiple_inputs:
        _warn_if_many_summary_lines(panels, len(series_list))
    _render_summary(
        args, multiple_inputs, series_list, labels, input_paths,
        panels, default_title, output_path,
    )
    if args.stats:
        print_summary_stats(
            series_list, labels, panels,
            multiple_inputs=multiple_inputs,
            raw_labels=getattr(args, "raw_labels", False),
        )
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
