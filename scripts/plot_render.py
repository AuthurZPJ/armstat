# SPDX-License-Identifier: GPL-2.0
"""Matplotlib rendering helpers for armstat plotting scripts."""

from __future__ import annotations

import math
import os
import stat
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Sequence

from plot_core import downsample_series, smooth_series


SUPPORTED_PLOT_SUFFIXES = {".pdf", ".png", ".svg"}
SPARSE_MARKER_LIMIT = 20
COMPARISON_LINE_STYLES = ("-", "--", ":", "-.")
PANEL_LEGEND_GUTTER_INCHES = 3.6
PANEL_LEGEND_MAX_LABELS = 16


def comparison_line_style(input_index: int) -> str:
    """Return the input-specific line style for comparison overlays."""
    return COMPARISON_LINE_STYLES[input_index % len(COMPARISON_LINE_STYLES)]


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


def configure_time_axis(axis, x_values: Sequence[object], mdates) -> None:
    if not x_values:
        return

    if all(isinstance(value, datetime) for value in x_values):
        timezone = x_values[0].tzinfo
        span = max(x_values) - min(x_values)
        if (
            span <= timedelta(seconds=5)
            and hasattr(mdates, "SecondLocator")
            and hasattr(mdates, "DateFormatter")
        ):
            locator = mdates.SecondLocator(interval=1, tz=timezone)
            formatter = mdates.DateFormatter(
                "%Y-%m-%d %H:%M:%S", tz=timezone
            )
        elif (
            span <= timedelta(minutes=10)
            and hasattr(mdates, "DateFormatter")
        ):
            locator = mdates.AutoDateLocator(tz=timezone)
            formatter = mdates.DateFormatter("%H:%M:%S", tz=timezone)
        else:
            locator = mdates.AutoDateLocator(tz=timezone)
            formatter = mdates.ConciseDateFormatter(locator, tz=timezone)
        axis.xaxis.set_major_locator(locator)
        axis.xaxis.set_major_formatter(formatter)
        if all(value == x_values[0] for value in x_values):
            axis.set_xlim(
                x_values[0] - timedelta(seconds=1),
                x_values[0] + timedelta(seconds=1),
            )
        return

    if all(
        isinstance(value, (int, float)) and not isinstance(value, bool)
        and math.isfinite(value)
        for value in x_values
    ):
        low = min(x_values)
        high = max(x_values)
        if low == high:
            axis.set_xlim(low - 0.5, high + 0.5)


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

    if handles and labels and len(labels) > 1:
        if len(labels) > 16:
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


def create_panel_axes(plt, x_label: str, panel_count: int):
    """Create 1-5 stacked panels or a 5-row x 2-column grid for 6-10 panels."""
    if panel_count <= 1:
        fig, ax = plt.subplots(figsize=(12, 6))
        ax.set_xlabel(x_label)
        ax.grid(True, linestyle="--", alpha=0.35)
        return fig, [ax]

    if panel_count <= 5:
        fig, grid = plt.subplots(
            panel_count, 1, sharex=True,
            figsize=(12, max(6.0, 3.2 * panel_count + 0.8)),
        )
        axes = list(grid)
        for axis in axes:
            axis.grid(True, linestyle="--", alpha=0.35)
        axes[-1].set_xlabel(x_label)
        return fig, axes

    rows = 5
    fig, grid = plt.subplots(
        rows, 2, sharex=True,
        figsize=(18, max(6.0, 3.2 * rows + 0.8)),
    )
    right_count = panel_count - 5
    axes = []
    for index in range(panel_count):
        if index < 5:
            row, column = index, 0
        else:
            row, column = index - 5, 1
        axis = grid[row][column]
        axis.grid(True, linestyle="--", alpha=0.35)
        axes.append(axis)
    for row in range(right_count, rows):
        grid[row][1].set_visible(False)
    grid[rows - 1][0].set_xlabel(x_label)
    grid[rows - 1][0].tick_params(axis="x", labelbottom=True)
    if right_count:
        right_last = grid[right_count - 1][1]
        right_last.set_xlabel(x_label)
        right_last.tick_params(axis="x", labelbottom=True)
    return fig, axes


def new_plot_axes(x_label: str):
    plt, mdates = load_plotting_modules()
    fig, ax1 = create_plot_axes(plt, x_label)
    return plt, mdates, fig, ax1


def new_panel_axes(x_label: str, panel_count: int):
    plt, mdates = load_plotting_modules()
    fig, axes = create_panel_axes(plt, x_label, panel_count)
    return plt, mdates, fig, axes


def create_distribution_axes(plt, panel_count: int):
    """Create non-shared panel axes for distributions and other value charts.

    Unlike the time-series panel grid, value panels may have different x
    meanings (field categories for box plots, values for histograms), so they
    must not share x axes.  Layout still matches the 1-5 one-column and 6-10
    five-row/two-column conventions used by line plots.
    """
    if panel_count <= 1:
        fig, ax = plt.subplots(figsize=(12, 5.5))
        return fig, [ax]

    if panel_count <= 5:
        fig, grid = plt.subplots(
            panel_count, 1,
            figsize=(12, max(5.0, 2.8 * panel_count + 1.0)),
        )
        return fig, list(grid)

    rows = 5
    fig, grid = plt.subplots(
        rows, 2,
        figsize=(18, max(6.0, 3.2 * rows + 0.8)),
    )
    right_count = panel_count - 5
    axes = []
    for index in range(panel_count):
        if index < 5:
            row, column = index, 0
        else:
            row, column = index - 5, 1
        axes.append(grid[row][column])
    for row in range(right_count, rows):
        grid[row][1].set_visible(False)
    return fig, axes


def new_distribution_axes(panel_count: int):
    plt, _mdates = load_plotting_modules()
    fig, axes = create_distribution_axes(plt, panel_count)
    return plt, fig, axes


def finish_standalone_plot(fig, plt, title: Optional[str],
                             output_path: Path, save) -> None:
    """Title, lay out, and write a non-time panel figure."""
    finalize_figure_layout(fig, [], [], title)
    try:
        save(fig, output_path)
    finally:
        plt.close(fig)


def plot_series_line(ax, handles, labels, x_values, values, smooth_window,
                     *, label, color, linewidth, linestyle="-",
                     alpha: Optional[float] = None) -> None:
    smoothed = smooth_series(values, smooth_window)
    plot_x, plot_y = downsample_series(x_values, smoothed)
    style = {}
    # A single sample (or a very short capture) has no line segment to draw.
    # Mark sparse series so short captures remain visible.
    if sum(math.isfinite(value) for value in smoothed) <= SPARSE_MARKER_LIMIT:
        style = {"marker": "o", "markersize": 4}
    if alpha is not None:
        style["alpha"] = alpha
    line = ax.plot(
        plot_x,
        plot_y,
        linewidth=linewidth,
        linestyle=linestyle,
        color=color,
        label=label,
        **style,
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


def finish_panel_plot(fig, plt, mdates, axes, x_values,
                      panel_handles, panel_labels, title,
                      output_path: Path, save,
                      strip_field_suffix: bool = False,
                      per_panel_legends: bool = False) -> None:
    """Finish a stacked-panel figure with per-panel or shared legends.

    When panels repeat the same entities with different fields (for example
    CPU Busy% and CPU Freq), ``strip_field_suffix`` lists each entity once;
    panel y-axis labels identify the field.  Summary single-column charts use
    ``per_panel_legends`` so each multi-series panel carries its own legend;
    CPU charts and very large grids keep one shared legend.
    """
    for axis in axes:
        configure_time_axis(axis, x_values, mdates)
    multi_series = [
        (handles, labels)
        for handles, labels in zip(panel_handles, panel_labels)
        if len(handles) > 1
    ]
    max_labels = max(
        (len(labels) for _handles, labels in multi_series), default=0
    )
    if (
        per_panel_legends
        and multi_series
        and len(axes) <= 5
        and max_labels <= PANEL_LEGEND_MAX_LABELS
    ):
        width, height = fig.get_size_inches()
        fig.set_size_inches(
            width + PANEL_LEGEND_GUTTER_INCHES, height, forward=True
        )
        plot_right = width / (width + PANEL_LEGEND_GUTTER_INCHES)
        for axis, handles, labels in zip(
            axes, panel_handles, panel_labels
        ):
            if len(handles) <= 1:
                continue
            axis.legend(
                handles,
                labels,
                loc="upper left",
                bbox_to_anchor=(1.015, 1.0),
                borderaxespad=0.0,
                frameon=False,
                fontsize="x-small" if len(labels) > 8 else "small",
                ncol=2 if len(labels) > 6 else 1,
                handlelength=2.2,
                labelspacing=0.45,
            )
        fig.tight_layout(rect=(0, 0, plot_right, 0.94))
        if title:
            left = min(axis.get_position().x0 for axis in axes)
            right = max(axis.get_position().x1 for axis in axes)
            fig.suptitle(title, x=(left + right) / 2.0, y=0.99)
        try:
            save(fig, output_path)
        finally:
            plt.close(fig)
        return
    legend_handles = []
    legend_labels = []
    seen_labels = set()
    multiple_per_panel = False
    for handles, labels in zip(panel_handles, panel_labels):
        if len(handles) > 1:
            multiple_per_panel = True
            for handle, label in zip(handles, labels):
                key = label
                if strip_field_suffix:
                    if " · " in label:
                        key = label.rsplit(" · ", 1)[0]
                    elif ":" in label:
                        key = label.rsplit(":", 1)[0]
                if key in seen_labels:
                    continue
                seen_labels.add(key)
                legend_handles.append(handle)
                legend_labels.append(key)
    if multiple_per_panel:
        finalize_figure_layout(fig, legend_handles, legend_labels, title)
    else:
        finalize_figure_layout(fig, [], [], title)
    try:
        save(fig, output_path)
    finally:
        plt.close(fig)
