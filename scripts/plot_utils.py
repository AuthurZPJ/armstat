# SPDX-License-Identifier: GPL-2.0
"""Shared utilities for armstat plotting scripts.

This module is imported by plot_sum.py and plot_cpu.py. It contains helper
functions that are common to both summary and per-CPU plotting workflows.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import stat
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Protocol, Sequence, Set, Tuple


SUPPORTED_SCHEMA_VERSION = 9
SUPPORTED_SCHEMA_VERSIONS = {SUPPORTED_SCHEMA_VERSION}
SUPPORTED_PLOT_SUFFIXES = {".pdf", ".png", ".svg"}
DEFAULT_PLOT_POINTS = 4000

FIELD_UNITS = {
    "freq": "MHz",
    "uncore_freq": "MHz",
    "min": "MHz",
    "max": "MHz",
    "idle_percent": "%",
    "iowait_percent": "%",
    "busy_percent": "%",
    "power": "mW",
    "energy": "J",
    "mem_bw": "MiB/s",
    "ctx_switches": "count/interval",
    "interrupts": "count/interval",
    "soft_interrupts": "count/interval",
    "ipc": "instructions/cycle",
    "temp": "degC",
    "temp0": "degC",
    "temp1": "degC",
    "temp2": "degC",
    "temp3": "degC",
}


def load_plotting_modules():
    try:
        import matplotlib

        # These helpers always render to a file.  A non-interactive backend
        # keeps them usable on headless servers regardless of DISPLAY state.
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise SystemExit(
            "matplotlib is required for plotting. Install it with:\n"
            "  python3 -m pip install matplotlib"
        ) from exc

    return plt, mdates


def flatten_dict(prefix: str, value: object, out: Dict[str, object],
                 include: Optional[Callable[[str], bool]] = None) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            name = f"{prefix}.{key}" if prefix else key
            flatten_dict(name, nested, out, include)
        return

    if include is None or include(prefix):
        out[prefix] = value


def normalize_field_name(name: str) -> str:
    return name.strip().lower()


def is_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if not isinstance(value, str):
        return False
    try:
        float(value)
        return True
    except ValueError:
        return False


def is_finite_number(value: object) -> bool:
    return is_number(value) and math.isfinite(to_float(value))


def to_float(value: object) -> float:
    if value is None or value == "":
        return math.nan
    try:
        if isinstance(value, (int, float)):
            numeric = float(value)
        else:
            numeric = float(str(value))
    except (TypeError, ValueError, OverflowError):
        return math.nan
    return numeric if math.isfinite(numeric) else math.nan


def field_unit(field: str) -> Optional[str]:
    if field in FIELD_UNITS:
        return FIELD_UNITS[field]
    if re.fullmatch(r"lpi\d+", field):
        return "%"
    if re.fullmatch(r"lpi\d+_usage", field):
        return "/s"
    if field.startswith("pmu."):
        return "count/interval"
    return None


def field_axis_label(fields: Sequence[str]) -> str:
    resolved_units = [field_unit(field) for field in fields]
    names = ", ".join(fields)
    if resolved_units and resolved_units[0] is not None and all(
        unit == resolved_units[0] for unit in resolved_units
    ):
        # Each field is already named in the legend. A long list on the
        # rotated axis can extend outside the figure, especially for idle-lpi.
        if len(names) > 48:
            return f"Value ({resolved_units[0]})"
        return f"{names} ({resolved_units[0]})"
    if not any(resolved_units):
        return names

    labels: List[str] = []
    for field, unit in zip(fields, resolved_units):
        labels.append(f"{field} ({unit})" if unit else field)
    return ", ".join(labels)


def field_list_label(field: str) -> str:
    unit = field_unit(field)
    return f"{field} [{unit}]" if unit else field


def validate_schema_version(value: object, source: Path) -> None:
    if value in (None, ""):
        raise SystemExit(f"{source} is missing the required schema_version field.")

    if not is_number(value):
        raise SystemExit(f"{source} has a non-numeric schema_version field.")

    numeric_version = to_float(value)
    if not math.isfinite(numeric_version) or not numeric_version.is_integer():
        raise SystemExit(
            f"{source} has an invalid schema_version={value!r}; "
            "expected an integer."
        )

    version = int(numeric_version)
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise SystemExit(
            f"{source} uses schema_version={version}, "
            f"but this script supports {sorted(SUPPORTED_SCHEMA_VERSIONS)}."
        )


def parse_sample_range(expr: Optional[str], total: Optional[int] = None
                       ) -> Optional[Tuple[int, Optional[int]]]:
    """Parse a one-based range, validating against *total* when supplied."""
    if not expr:
        return None if total is not None else (1, None)

    sep = ":" if ":" in expr else "-"
    if sep not in expr:
        raise SystemExit("Use --sample-range START:END, for example 10:100.")

    start_str, end_str = expr.split(sep, 1)
    try:
        start = int(start_str) if start_str else 1
        if end_str:
            end = int(end_str)
        elif total is not None:
            end = total
        else:
            end = None
    except ValueError as exc:
        raise SystemExit(
            "Invalid --sample-range. Expected one-based START:END."
        ) from exc

    if start < 1 or (end is not None and end < start):
        raise SystemExit("Invalid --sample-range. Expected one-based START:END.")
    if total is None:
        return start, end
    if total <= 0:
        raise SystemExit("No samples available in the selected input.")
    if start > total:
        raise SystemExit(
            f"--sample-range starts at {start}, but the input contains only "
            f"{total} samples."
        )

    return start, min(end if end is not None else total, total)


class XSeries(Protocol):
    """Series shape shared by summary and per-CPU loader containers."""

    x_values: List[object]
    x_label: str


def sanitize_filename_component(value: str, fallback: str = "input") -> str:
    """Keep generated plot names readable and safe on all supported hosts."""
    cleaned = re.sub(r"[^A-Za-z0-9._+\-]+", "_", value.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("._")
    return cleaned or fallback


def comparison_label_component(labels: Sequence[str]) -> str:
    """Join input labels for a comparison filename without collisions."""
    components: List[str] = []
    used: Set[str] = set()
    for index, label in enumerate(labels, start=1):
        base = sanitize_filename_component(label, f"input{index}")
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate)
        components.append(candidate)
    return "__vs__".join(components)


def disambiguate_labels(labels: Sequence[str]) -> List[str]:
    """Number duplicate labels while leaving already-unique labels alone."""
    counts = Counter(labels)
    used: Set[str] = {
        label for label, count in counts.items() if count == 1
    }
    result: List[str] = []
    for label in labels:
        if counts[label] == 1:
            result.append(label)
            continue
        suffix = 1
        candidate = f"{label} ({suffix})"
        while candidate in used:
            suffix += 1
            candidate = f"{label} ({suffix})"
        used.add(candidate)
        result.append(candidate)
    return result


def resolve_input_labels(input_paths: Sequence[Path],
                         requested: Optional[Sequence[str]]) -> List[str]:
    """Resolve one display label per input, defaulting to the file stem."""
    if not input_paths:
        raise ValueError("At least one input path is required.")
    if requested is not None:
        if len(requested) != len(input_paths):
            raise SystemExit(
                f"Got {len(requested)} --label value(s) for "
                f"{len(input_paths)} input(s). Provide exactly one --label per "
                "input, or omit --label to use input file names."
            )
        raw_labels: List[str] = []
        for value in requested:
            if not isinstance(value, str) or not value.strip():
                raise SystemExit("--label must not be empty.")
            raw_labels.append(value.strip())
    else:
        raw_labels = [
            path.stem or path.name or "input" for path in input_paths
        ]
    return disambiguate_labels(raw_labels)


def x_axis_kind(series: XSeries) -> str:
    if series.x_values and all(
        isinstance(value, datetime) for value in series.x_values
    ):
        return "time"
    return "sample"


def _comparison_source_names(sources: Optional[Sequence[Path]],
                             count: int) -> List[str]:
    if sources is None:
        return [f"input {index}" for index in range(1, count + 1)]
    if len(sources) != count:
        raise ValueError("sources must match series_list.")
    return [str(source) for source in sources]


def require_comparable_x_axes(series_list: Sequence[XSeries],
                              sources: Optional[Sequence[Path]] = None) -> str:
    """Reject overlays that mix real timestamps with sample indices."""
    if not series_list:
        raise ValueError("At least one series is required.")
    names = _comparison_source_names(sources, len(series_list))
    kinds = [x_axis_kind(series) for series in series_list]
    if len(set(kinds)) > 1:
        details = ", ".join(
            f"{name} ({kind})" for name, kind in zip(names, kinds)
        )
        raise SystemExit(
            "Cannot overlay inputs with different x-axis types: "
            f"{details}. Use inputs that all carry timestamps, or inputs that "
            "all fall back to sample indices."
        )
    return kinds[0]


def align_comparison_x_axes(
    series_list: Sequence[XSeries],
    sources: Optional[Sequence[Path]] = None,
) -> Tuple[List[List[object]], str]:
    """Return plot-ready x values sharing the first input's timezone."""
    kind = require_comparable_x_axes(series_list, sources)
    if kind == "time":
        target_timezone = series_list[0].x_values[0].tzinfo
        aligned = [
            [
                value.astimezone(target_timezone)
                for value in series.x_values
            ]
            for series in series_list
        ]
        return aligned, series_list[0].x_label
    return [list(series.x_values) for series in series_list], series_list[0].x_label


def resolve_common_preset(
    series_list: Sequence[object],
    sources: Sequence[Path],
    preset: str,
    resolver: Callable[..., Tuple[object, object, str]],
) -> Tuple[object, object, str]:
    """Require a preset to resolve to identical fields for every input."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
    resolved = [
        resolver(series, preset, source=source)
        for series, source in zip(series_list, sources)
    ]
    first_left, first_right, title = resolved[0]
    for source, (left, right, _title) in zip(sources[1:], resolved[1:]):
        if (left, right) != (first_left, first_right):
            raise SystemExit(
                f"The '{preset}' preset resolves to different fields across "
                f"inputs: {sources[0]} -> left {first_left}, right {first_right}; "
                f"{source} -> left {left}, right {right}. Use matching exports "
                "or explicit --y/--y2 fields."
            )
    return first_left, first_right, title


def smooth_series(values: Sequence[float], window: int) -> List[float]:
    finite_values = [
        value if math.isfinite(value) else math.nan
        for value in values
    ]
    if window <= 1:
        return finite_values

    smoothed: List[float] = []
    total = 0.0
    correction = 0.0
    count = 0
    exact_total = None
    # A finite input can overflow a float sum. Switch once to an exact binary
    # accumulator in that exceptional case so later windows can recover;
    # rebuilding every overflowing window would reintroduce O(samples*window).
    scale = 1 << 1074

    def binary_units(value: float) -> int:
        numerator, denominator = value.as_integer_ratio()
        return numerator << (1074 - (denominator.bit_length() - 1))

    def add(delta: float) -> None:
        nonlocal total, correction
        updated = total + delta
        if abs(total) >= abs(delta):
            correction += (total - updated) + delta
        else:
            correction += (delta - updated) + total
        total = updated

    for index, value in enumerate(finite_values):
        expired = finite_values[index - window] if index >= window else math.nan
        if math.isfinite(expired):
            count -= 1
            if exact_total is None:
                add(-expired)
            else:
                exact_total -= binary_units(expired)
        if math.isfinite(value):
            count += 1
            if exact_total is None:
                add(value)
            else:
                exact_total += binary_units(value)

        if exact_total is None:
            # Rebase once per window to bound cancellation drift. The total
            # work of these disjoint window scans is linear in sample count.
            if (index + 1) % window == 0:
                total = correction = 0.0
                for entry in finite_values[index - window + 1:index + 1]:
                    if math.isfinite(entry):
                        add(entry)
            if not math.isfinite(total + correction):
                exact_total = sum(binary_units(v)
                                  for v in finite_values[max(0, index - window + 1):index + 1]
                                  if math.isfinite(v))
            elif count == 0:
                total = correction = 0.0
        if not math.isfinite(value) or not count:
            smoothed.append(math.nan)
        elif exact_total is not None:
            # Divide before converting back to float: a window sum can
            # overflow even though its average is within the finite inputs.
            smoothed.append(exact_total / (scale * count))
        else:
            smoothed.append((total + correction) / count)
    return smoothed


def downsample_series(x_values: Sequence[object], values: Sequence[float],
                      max_points: int = DEFAULT_PLOT_POINTS
                      ) -> Tuple[Sequence[object], Sequence[float]]:
    """Bound render work while keeping each bucket's extrema and gap edges.

    Ranking and smoothing use the complete selected samples. Decimation only
    changes the points sent to the renderer. Missing-data boundaries may add
    points beyond the target so an unavailable interval never becomes a line.
    """
    if len(x_values) != len(values):
        raise ValueError("Plot x/y series have different lengths.")
    if max_points < 4:
        raise ValueError("max_points must be at least 4.")
    if len(values) <= max_points:
        return x_values, values

    buckets = max_points // 4
    width = (len(values) + buckets - 1) // buckets
    selected: Set[int] = set()
    previous_finite = None
    for start in range(0, len(values), width):
        end = min(start + width, len(values))
        selected.update((start, end - 1))
        minimum = maximum = None
        for index in range(start, end):
            finite = math.isfinite(values[index])
            if previous_finite is not None and finite != previous_finite:
                selected.update((index - 1, index))
            previous_finite = finite
            if not finite:
                continue
            if minimum is None or values[index] < values[minimum]:
                minimum = index
            if maximum is None or values[index] > values[maximum]:
                maximum = index
        if minimum is not None:
            selected.update((minimum, maximum))
    indices = sorted(selected)
    return ([x_values[index] for index in indices],
            [values[index] for index in indices])


def configure_time_axis(axis, x_values: Sequence[object], mdates) -> None:
    if not x_values or not isinstance(x_values[0], datetime):
        return

    timezone = x_values[0].tzinfo
    locator = mdates.AutoDateLocator(tz=timezone)
    formatter = mdates.ConciseDateFormatter(locator, tz=timezone)
    axis.xaxis.set_major_locator(locator)
    axis.xaxis.set_major_formatter(formatter)


def save_figure(fig, output_path: Path) -> None:
    suffix = output_path.suffix.lower()
    if suffix not in SUPPORTED_PLOT_SUFFIXES:
        supported = ", ".join(sorted(item[1:] for item in SUPPORTED_PLOT_SUFFIXES))
        raise SystemExit(
            f"Unsupported plot output format '{output_path.suffix or '(none)'}'. "
            f"Use one of: {supported}."
        )

    temporary_path: Optional[Path] = None
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            output_mode = stat.S_IMODE(output_path.stat().st_mode)
        except FileNotFoundError:
            current_umask = os.umask(0)
            os.umask(current_umask)
            output_mode = 0o666 & ~current_umask

        fd, name = tempfile.mkstemp(
            prefix=f".{output_path.stem}.",
            suffix=suffix,
            dir=output_path.parent,
        )
        os.close(fd)
        temporary_path = Path(name)
        fig.savefig(
            temporary_path,
            dpi=160,
            bbox_inches="tight",
            format=suffix[1:],
        )
        os.chmod(temporary_path, output_mode)
        os.replace(temporary_path, output_path)
        temporary_path = None
    except Exception as exc:
        raise SystemExit(f"Could not write plot {output_path}: {exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass


def compute_legend_columns(label_count: int) -> int:
    if label_count <= 4:
        return label_count
    if label_count <= 8:
        return 2
    if label_count <= 12:
        return 3
    return 4


def legend_font_size(label_count: int) -> str:
    if label_count <= 6:
        return "medium"
    if label_count <= 12:
        return "small"
    return "x-small"


def finalize_figure_layout(fig,
                           handles,
                           labels: Sequence[str],
                           title: Optional[str] = None) -> None:
    if title:
        fig.suptitle(title, y=0.99)

    if handles and labels:
        if len(labels) > 12:
            fig.legend(
                handles,
                labels,
                loc="center left",
                bbox_to_anchor=(1.01, 0.5),
                ncol=1,
                frameon=False,
                fontsize=legend_font_size(len(labels)),
                handlelength=2.2,
                labelspacing=0.6,
                borderaxespad=0.0,
            )
            fig.tight_layout(rect=(0, 0, 0.76, 0.94))
            return

        legend_cols = compute_legend_columns(len(labels))
        legend = fig.legend(
            handles,
            labels,
            loc="upper center",
            bbox_to_anchor=(0.5, 0.948),
            ncol=legend_cols,
            frameon=False,
            fontsize=legend_font_size(len(labels)),
            handlelength=2.2,
            columnspacing=1.4,
            labelspacing=0.6,
            borderaxespad=0.0,
        )
        fig.canvas.draw()
        legend_box = legend.get_window_extent().transformed(
            fig.transFigure.inverted()
        )
        fig.tight_layout(rect=(0, 0, 1, max(0.50, legend_box.y0 - 0.025)))
        return

    fig.tight_layout(rect=(0, 0, 1, 0.94))


def create_plot_axes(plt, x_label: str):
    fig, ax1 = plt.subplots(figsize=(12, 6))
    ax1.set_xlabel(x_label)
    ax1.grid(True, linestyle="--", alpha=0.35)
    return fig, ax1


def new_plot_axes(x_label: str):
    plt, mdates = load_plotting_modules()
    fig, ax1 = create_plot_axes(plt, x_label)
    return plt, mdates, fig, ax1


def plot_series_line(ax, handles, labels, x_values, values, smooth_window,
                     *, label, color, linewidth, linestyle="-") -> None:
    smoothed = smooth_series(values, smooth_window)
    plot_x, plot_y = downsample_series(x_values, smoothed)
    line = ax.plot(
        plot_x,
        plot_y,
        linewidth=linewidth,
        linestyle=linestyle,
        color=color,
        label=label,
    )[0]
    handles.append(line)
    labels.append(label)


def finish_plot(fig, plt, mdates, ax1, x_values, handles, labels, title,
                output_path: Path, save) -> None:
    configure_time_axis(ax1, x_values, mdates)
    finalize_figure_layout(fig, handles, labels, title)
    try:
        save(fig, output_path)
    finally:
        plt.close(fig)


def add_label_and_recovery_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--label", action="append", metavar="LABEL",
        help=("Legend label for an input; repeat once per input. Defaults to the "
              "input file stem; duplicate labels are numbered automatically."),
    )
    parser.add_argument(
        "--recover-tail", action="store_true",
        help="Discard one truncated final NDJSON record without a newline; report it on stderr",
    )


def add_preset_argument(parser: argparse.ArgumentParser,
                        names: Sequence[str],
                        choices_text: str) -> None:
    parser.add_argument(
        "--preset", choices=names,
        help=f"Convenience preset: {choices_text}. Do not combine with --y/--y2.",
    )


def add_metric_output_arguments(parser: argparse.ArgumentParser,
                                field_kind: str) -> None:
    parser.add_argument("--y", help=f"Primary {field_kind} field to plot")
    parser.add_argument("--y2",
                        help=f"Optional secondary {field_kind} field for a right-side axis")
    parser.add_argument("-o", "--output", help="Output image path")
    parser.add_argument("--output-dir", help="Directory for auto-generated output files")
    parser.add_argument("--format", choices=("png", "svg", "pdf"), default="png",
                        help="Output image format used for auto-generated files or suffix-less -o paths")
    parser.add_argument("--title", help="Custom plot title")
    parser.add_argument("--sample-range",
                        help="One-based sample range START:END to plot, for example 10:100")
    parser.add_argument("--start-time", metavar="TIME",
                        help=("Closed window start as ISO 8601 (with offset or naive local time) "
                              "or Unix seconds, for example 2026-03-28T10:40:00+08:00"))
    parser.add_argument("--end-time", metavar="TIME",
                        help=("Closed window end as ISO 8601 (with offset or naive local time) "
                              "or Unix seconds"))
    parser.add_argument("--smooth", type=int, default=1,
                        help="Rolling-average window in samples. Default: 1 (disabled).")
    parser.add_argument("--list-fields", action="store_true",
                        help=f"List numeric {field_kind} fields available in the single input and exit")


def validate_common_plot_options(args) -> None:
    if args.preset and (args.y or args.y2):
        raise SystemExit("Do not combine --preset with --y/--y2.")
    if args.output and args.output_dir:
        raise SystemExit("Do not combine -o/--output with --output-dir.")
    if args.smooth <= 0:
        raise SystemExit("--smooth must be a positive integer.")


def require_plot_field(args) -> None:
    if not args.y:
        raise SystemExit(
            "Specify at least one field with --y, use --preset, "
            "or use --list-fields first."
        )


def resolve_output_path(args, fallback: Callable[[Optional[Path]], Path]) -> Path:
    if args.output:
        output_path = Path(args.output)
        if output_path.suffix == "":
            output_path = output_path.with_suffix(f".{args.format}")
        return output_path
    output_dir = Path(args.output_dir) if args.output_dir else None
    return fallback(output_dir)
