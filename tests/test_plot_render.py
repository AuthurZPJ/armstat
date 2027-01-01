#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Render smoke tests for the optional armstat plotting dependency."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_plot(arguments: list[str]):
    environment = os.environ.copy()
    environment["MPLBACKEND"] = "Agg"
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=ROOT,
        env=environment,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def main() -> int:
    if importlib.util.find_spec("matplotlib") is None:
        if os.environ.get("ARMSTAT_REQUIRE_PLOT_RENDER") == "1":
            print(
                "plot render tests: FAIL "
                "(ARMSTAT_REQUIRE_PLOT_RENDER=1 but matplotlib is not installed)",
                file=sys.stderr,
            )
            return 1
        print("plot render tests: SKIP (matplotlib is not installed)")
        return 0

    with tempfile.TemporaryDirectory() as tmpdir:
        output_dir = Path(tmpdir)
        sys.path.insert(0, str(ROOT / "scripts"))
        import plot_sum
        import plot_cpu
        from plot_render import comparison_line_style, configure_time_axis

        summary_path = output_dir / "summary.json"
        cpu_path = output_dir / "cpus.json"
        summary_output = output_dir / "plots" / "summary.png"
        idle_output = output_dir / "plots" / "idle.svg"
        cpu_output = output_dir / "plots" / "cpus.svg"

        summary_path.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": 1_774_665_600 + interval,
                "timestamp_ns": (1_774_665_600 + interval) * 1_000_000_000,
                "summary": {
                    "power": 120_000 + interval * 100,
                    "temp0": 45.0 + interval,
                    "busy_percent": 40.0 + interval,
                    "idle_percent": 60.0 - interval,
                    **{f"lpi{state}": (125.0 if state == 7 else
                                     (60.0 - interval) * (state + 1) / 36.0)
                       for state in range(8)},
                },
            }
            for interval in range(1, 4)
        ]), encoding="utf-8")

        cpu_path.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": 1_774_665_600 + interval,
                "timestamp_ns": (1_774_665_600 + interval) * 1_000_000_000,
                "cpus": [
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2_000 + interval * 10,
                     "busy_percent": 20.0 + interval,
                     "idle_percent": 75.0 - interval},
                    {"cpu": 64, "package": 1, "core": 0, "node": 0,
                     "freq": 2_100 + interval * 10,
                     "idle_percent": 70.0 - interval},
                    {"cpu": 2, "package": 0, "core": 2, "node": 0,
                     "freq": None,
                     "busy_percent": 10.0 + interval},
                ],
            }
            for interval in range(1, 4)
        ]), encoding="utf-8")

        run_plot([
            "scripts/plot_sum.py", str(summary_path),
            "--preset", "power-temp", "-o", str(summary_output),
        ])
        run_plot([
            "scripts/plot_sum.py", str(summary_path),
            "--preset", "idle-lpi", "-o", str(idle_output),
        ])
        cpu_result = run_plot([
            "scripts/plot_cpu.py", str(cpu_path),
            "--y", "freq", "--y2", "busy_percent", "--group-by", "core",
            "-o", str(cpu_output),
        ])

        assert summary_output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert summary_output.stat().st_size > 1_000
        idle_svg = idle_output.read_text(encoding="utf-8")
        assert "Value (%)" in idle_svg
        for color in (
            "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
            "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
        ):
            assert color in idle_svg
        svg = cpu_output.read_text(encoding="utf-8")
        assert "<svg" in svg[:1_000]
        assert "pkg0/core0:freq" in svg
        assert "pkg1/core0:freq" in svg
        assert "pkg0/core0:busy_percent" in svg
        assert "pkg1/core0:busy_percent" not in svg
        assert "freq (MHz)" in svg
        assert "busy_percent (%)" in svg
        assert "pkg0/core2:freq" not in svg
        assert "skipping groups" in cpu_result.stderr
        assert "skipping secondary 'busy_percent' lines" in cpu_result.stderr

        # Content detection and explicit recovery also reach the actual renderers.
        for script, source, output, arguments in (
            ("plot_sum.py", summary_path, output_dir / "plots" / "ndjson-summary.png",
             ["--preset", "power-temp"]),
            ("plot_cpu.py", cpu_path, output_dir / "plots" / "ndjson-cpus.svg",
             ["--y", "freq", "--cpu-filter", "0,64"]),
        ):
            ndjson = output_dir / f"{script}.capture"
            records = json.loads(source.read_text(encoding="utf-8"))
            ndjson.write_text("".join(json.dumps(record) + "\n" for record in records) +
                              '{"schema_version":9,"interval":4,"summary":', encoding="utf-8")
            recovered = run_plot([
                f"scripts/{script}", str(ndjson), "--recover-tail", *arguments,
                "-o", str(output),
            ])
            assert "discarded 1 incomplete NDJSON tail record" in recovered.stderr
            assert output.stat().st_size > 1_000
            if output.suffix == ".png":
                assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            else:
                assert "<svg" in output.read_text(encoding="utf-8")[:1_000]

        # Inspect the same ten-line chart before savefig expands/crops its
        # canvas. A clipped label or a legend over the axes is a layout failure
        # even when the PNG/SVG can be written successfully.
        series = plot_sum.load_summary_series(summary_path)
        left_fields, right_fields, title = plot_sum.resolve_preset(series, "idle-lpi")
        original_save = plot_sum.save_figure

        def inspect_layout(fig, path):
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            axis = fig.axes[0]
            figure_box = fig.bbox
            label_box = axis.yaxis.label.get_window_extent(renderer)
            legend_box = fig.legends[0].get_window_extent(renderer)
            axes_box = axis.get_window_extent(renderer)
            assert figure_box.contains(label_box.x0, label_box.y0)
            assert figure_box.contains(label_box.x1, label_box.y1)
            assert legend_box.y0 > axes_box.y1
            assert axes_box.height > figure_box.height * 0.55
            assert [text.get_text() for text in fig.legends[0].get_texts()] == left_fields
            original_save(fig, path)

        plot_sum.save_figure = inspect_layout
        try:
            plot_sum.plot_summary(
                series, left_fields, right_fields,
                output_dir / "plots" / "idle-layout.png", title, 1,
            )
        finally:
            plot_sum.save_figure = original_save

        # Inspect the actual rendered series, not just the decimator helper.
        # A single-sample peak must survive summary, CPU and grouped plotting;
        # unavailable intervals must still break the line after decimation.
        from plot_utils import DEFAULT_PLOT_POINTS

        count = 12000
        x_values = list(range(count))
        frequency = [2200.0] * count
        busy_percent = [50.0] * count
        frequency[1734], frequency[8657] = 9000.0, -9000.0
        busy_percent[2717], busy_percent[6553] = 120.0, 0.0
        for index in range(3000, 3050):
            frequency[index] = busy_percent[index] = math.nan
        large_summary = plot_sum.SeriesData(
            x_values=x_values, x_label="sample",
            rows=[
                {"freq": frequency[i], "busy_percent": busy_percent[i]}
                for i in range(count)
            ],
            numeric_fields=["freq", "busy_percent"],
        )
        large_cpus = plot_cpu.CpuSeriesData(
            x_values=x_values, x_label="sample",
            samples=[{
                0: {
                    "freq": frequency[i],
                    "busy_percent": busy_percent[i],
                }
            } for i in range(count)],
            cpu_ids=[0], numeric_fields=["freq", "busy_percent"],
        )
        expected = {"freq": (frequency, (1734, 8657)),
                    "busy_percent": (busy_percent, (2717, 6553))}
        checked_lines = []

        def inspect_decimated_lines(fig, path):
            for axis in fig.axes:
                for line in axis.lines:
                    field = line.get_label().rsplit(":", 1)[-1]
                    source, extrema = expected[field]
                    xs = [int(value) for value in line.get_xdata()]
                    ys = list(line.get_ydata())
                    assert len(xs) <= DEFAULT_PLOT_POINTS + 4
                    assert len(xs) < count // 2
                    assert xs[0] == 0 and xs[-1] == count - 1
                    for index in (*extrema, 2999, 3000, 3049, 3050):
                        assert index in xs
                    for index in extrema:
                        assert ys[xs.index(index)] == source[index]
                    assert math.isnan(ys[xs.index(3000)])
                    assert line.get_marker() in (None, "None")
                    checked_lines.append(line.get_label())
            original_save(fig, path)

        original_cpu_save = plot_cpu.save_figure
        plot_sum.save_figure = plot_cpu.save_figure = inspect_decimated_lines
        try:
            plot_sum.plot_summary(
                large_summary, ["freq"], ["busy_percent"],
                output_dir / "plots" / "large-summary.svg",
                "large summary", 1,
            )
            plot_cpu.plot_cpu_series(
                large_cpus, [0], "freq", "busy_percent",
                output_dir / "plots" / "large-cpu.png",
                "large CPU", 1,
            )
            plot_cpu.plot_group_series(
                large_cpus, {(0, 0): [0]}, "core", "freq", "busy_percent",
                output_dir / "plots" / "large-group.svg", "large group", 1, "avg",
            )
        finally:
            plot_sum.save_figure = original_save
            plot_cpu.save_figure = original_cpu_save
        assert len(checked_lines) == 6
        for name in ("large-summary.svg", "large-cpu.png", "large-group.svg"):
            assert (output_dir / "plots" / name).stat().st_size > 1000

        filtered_output = output_dir / "plots" / "cpu64-window.svg"
        run_plot([
            "scripts/plot_cpu.py", str(cpu_path), "--preset", "freq",
            "--cpu-filter", "64", "--sample-range", "2:3", "-o", str(filtered_output),
        ])
        filtered_svg = filtered_output.read_text(encoding="utf-8")
        assert "cpu64:freq" in filtered_svg and "cpu0:freq" not in filtered_svg

        # A single-sample export has no line segment to draw. Sparse series get
        # circle markers and a nonzero x-axis range so the plot is not blank.
        one_summary = output_dir / "one-summary.json"
        one_summary.write_text(json.dumps([{
            "schema_version": 9,
            "interval": 1,
            "duration_us": 1_000_000,
            "timestamp": 1_774_665_600,
            "timestamp_ns": 1_774_665_600_123_456_789,
            "timestamp_iso": "2026-03-28T02:40:00.123456789+00:00",
            "summary": {
                "freq": 2200.0,
                "power": 120_000.0,
                "temp0": 45.0,
            },
        }]), encoding="utf-8")
        one_summary_svg = output_dir / "plots" / "one-summary.svg"
        run_plot([
            "scripts/plot_sum.py", str(one_summary),
            "--preset", "power-temp", "-o", str(one_summary_svg),
        ])
        one_summary_svg_text = one_summary_svg.read_text(encoding="utf-8")
        assert "<svg" in one_summary_svg_text[:1_000]
        assert "power" in one_summary_svg_text
        assert "temp0" in one_summary_svg_text
        assert one_summary_svg.stat().st_size > 1_000

        one_cpu = output_dir / "one-cpu.json"
        one_cpu.write_text(json.dumps([{
            "schema_version": 9,
            "interval": 1,
            "duration_us": 1_000_000,
            "timestamp": 1_774_665_600,
            "timestamp_ns": 1_774_665_600_123_456_789,
            "timestamp_iso": "2026-03-28T02:40:00.123456789+00:00",
            "cpus": [{
                "cpu": 0, "package": 0, "core": 0, "node": 0,
                "freq": 2200.0, "busy_percent": 2.0,
            }],
        }]), encoding="utf-8")
        one_cpu_svg = output_dir / "plots" / "one-cpu.svg"
        run_plot([
            "scripts/plot_cpu.py", str(one_cpu), "--preset", "busy",
            "-o", str(one_cpu_svg),
        ])
        one_cpu_svg_text = one_cpu_svg.read_text(encoding="utf-8")
        assert "<svg" in one_cpu_svg_text[:1_000]
        assert "cpu0:busy_percent" in one_cpu_svg_text
        assert one_cpu_svg.stat().st_size > 1_000

        one_summary_series = plot_sum.load_summary_series(one_summary)
        one_cpu_series = plot_cpu.load_cpu_series(one_cpu)
        plt, mdates = plot_sum.load_plotting_modules()
        expected_time_xlim = mdates.date2num([
            one_summary_series.x_values[0] - timedelta(seconds=1),
            one_summary_series.x_values[0] + timedelta(seconds=1),
        ])

        # Marker/single-sample visibility is asserted on Line2D properties at
        # save time; SVG marker markup differs across matplotlib versions.
        def inspect_one_sample(axis, expected_labels):
            assert [line.get_label() for line in axis.lines] == expected_labels
            for line in axis.lines:
                assert line.get_marker() == "o"
                assert line.get_markersize() == 4
                assert len(line.get_xdata()) == 1
            xlim = axis.get_xlim()
            assert math.isclose(
                xlim[0], expected_time_xlim[0], abs_tol=1e-6
            ), xlim
            assert math.isclose(
                xlim[1], expected_time_xlim[1], abs_tol=1e-6
            ), xlim

        def inspect_one_summary(fig, path):
            inspect_one_sample(fig.axes[0], ["power"])
            inspect_one_sample(fig.axes[1], ["temp0"])
            original_save(fig, path)

        plot_sum.save_figure = inspect_one_summary
        try:
            plot_sum.plot_summary(
                one_summary_series, ["power"], ["temp0"],
                output_dir / "plots" / "one-summary-layout.svg",
                "one sample", 1,
            )
        finally:
            plot_sum.save_figure = original_save

        def inspect_one_cpu(fig, path):
            inspect_one_sample(fig.axes[0], ["cpu0:busy_percent"])
            original_cpu_save(fig, path)

        plot_cpu.save_figure = inspect_one_cpu
        try:
            plot_cpu.plot_cpu_series(
                one_cpu_series, [0], "busy_percent", None,
                output_dir / "plots" / "one-cpu-layout.svg",
                "one cpu", 1,
            )
        finally:
            plot_cpu.save_figure = original_cpu_save

        # Sample-index single-point axes get a +/-0.5 range as well.
        sample_fig, sample_axis = plot_sum.create_plot_axes(plt, "sample")
        try:
            configure_time_axis(sample_axis, [7], mdates)
            assert sample_axis.get_xlim() == (6.5, 7.5)
        finally:
            plt.close(sample_fig)

        # Multi-capture comparison overlays, labels and wall-clock windows.
        base_timestamp = 1_774_665_600
        later_summary = output_dir / "summary-other.json"
        later_summary.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base_timestamp + 10 + interval,
                "timestamp_ns": (base_timestamp + 10 + interval) * 1_000_000_000,
                "summary": {
                    "power": 121_000 + interval * 100,
                    "temp0": 46.0 + interval,
                },
            }
            for interval in range(1, 4)
        ]), encoding="utf-8")
        later_cpu = output_dir / "cpus-other.json"
        later_cpu.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base_timestamp + 10 + interval,
                "timestamp_ns": (base_timestamp + 10 + interval) * 1_000_000_000,
                "cpus": [
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2_120 + interval * 10,
                     "idle_percent": 76.0 - interval},
                    {"cpu": 64, "package": 1, "core": 0, "node": 0,
                     "freq": 2_150 + interval * 10,
                     "idle_percent": 71.0 - interval},
                    {"cpu": 2, "package": 0, "core": 2, "node": 0,
                     "freq": 2_050 + interval * 10,
                     "idle_percent": 78.0 - interval},
                ],
            }
            for interval in range(1, 4)
        ]), encoding="utf-8")

        comparison_summary = output_dir / "plots" / "compare-summary.svg"
        run_plot([
            "scripts/plot_sum.py",
            str(summary_path), str(later_summary),
            "--preset", "power-temp",
            "--label", "before", "--label", "after",
            "--start-time", str(base_timestamp + 2),
            "--end-time", str(base_timestamp + 13),
            "-o", str(comparison_summary),
        ])
        comparison_svg = comparison_summary.read_text(encoding="utf-8")
        for label in ("before:power", "after:power",
                      "before:temp0", "after:temp0"):
            assert label in comparison_svg, label

        comparison_cpu = output_dir / "plots" / "compare-cpu.svg"
        cpu_result = run_plot([
            "scripts/plot_cpu.py",
            str(cpu_path), str(later_cpu),
            "--y", "freq", "--cpu-filter", "64",
            "--label", "before", "--label", "after",
            "--start-time", str(base_timestamp + 2),
            "--end-time", str(base_timestamp + 13),
            "-o", str(comparison_cpu),
        ])
        comparison_cpu_svg = comparison_cpu.read_text(encoding="utf-8")
        for label in ("before:cpu64:freq", "after:cpu64:freq"):
            assert label in comparison_cpu_svg, label
        assert "cpu0:" not in comparison_cpu_svg
        assert "cpu2:" not in comparison_cpu_svg
        assert "skipping" not in cpu_result.stderr

        auto_summary = run_plot([
            "scripts/plot_sum.py",
            str(summary_path), str(later_summary),
            "--preset", "power",
            "--label", "baseline", "--label", "candidate",
        ])
        auto_summary_path = output_dir / (
            "compare__baseline__vs__candidate__preset_power.png"
        )
        assert auto_summary_path.exists()
        assert str(auto_summary_path) in auto_summary.stdout

        auto_cpu = run_plot([
            "scripts/plot_cpu.py",
            str(cpu_path), str(later_cpu),
            "--preset", "freq", "--cpu-filter", "64",
            "--label", "baseline", "--label", "candidate",
        ])
        auto_cpu_path = output_dir / (
            "compare__baseline__vs__candidate__cpu64__preset_freq.png"
        )
        assert auto_cpu_path.exists()
        assert str(auto_cpu_path) in auto_cpu.stdout

        # Comparison overlays keep one color per metric/CPU across inputs while
        # each input gets its own line style. Secondary right-axis lines keep
        # the input style but are thinner and lighter.
        assert comparison_line_style(0) == "-"
        assert comparison_line_style(1) == "--"
        assert comparison_line_style(2) == ":"
        assert comparison_line_style(3) == "-."
        assert comparison_line_style(4) == "-"

        summary_before = plot_sum.load_summary_series(summary_path)
        summary_after = plot_sum.load_summary_series(later_summary)
        comparison_lines = {}

        def capture_summary_lines(fig, path):
            for axis in fig.axes:
                for line in axis.lines:
                    comparison_lines[line.get_label()] = line
            original_save(fig, path)

        plot_sum.save_figure = capture_summary_lines
        try:
            plot_sum.plot_summary_comparison(
                [summary_before, summary_after], ["before", "after"],
                ["power"], ["temp0"],
                output_dir / "plots" / "compare-summary-inspect.svg",
                "comparison inspection", 1,
                sources=[summary_path, later_summary],
            )
        finally:
            plot_sum.save_figure = original_save
        assert set(comparison_lines) == {
            "before:power", "after:power", "before:temp0", "after:temp0"
        }
        before_power = comparison_lines["before:power"]
        after_power = comparison_lines["after:power"]
        before_temp = comparison_lines["before:temp0"]
        after_temp = comparison_lines["after:temp0"]
        assert before_power.get_color() == after_power.get_color()
        assert before_temp.get_color() == after_temp.get_color()
        assert before_power.get_color() != before_temp.get_color()
        assert before_power.get_linestyle() == "-"
        assert after_power.get_linestyle() == "--"
        assert before_temp.get_linestyle() == "-"
        assert after_temp.get_linestyle() == "--"
        assert before_power.get_alpha() is None
        assert after_power.get_alpha() is None
        assert before_temp.get_alpha() == 0.65
        assert after_temp.get_alpha() == 0.65
        assert before_power.get_linewidth() == 2.0
        assert after_power.get_linewidth() == 2.0
        assert before_temp.get_linewidth() == 1.6
        assert after_temp.get_linewidth() == 1.6
        for line in (before_power, after_power, before_temp, after_temp):
            assert line.get_marker() == "o"
            assert line.get_markersize() == 4

        cpu_before = plot_cpu.load_cpu_series(cpu_path)
        cpu_after = plot_cpu.load_cpu_series(later_cpu)
        comparison_lines = {}

        def capture_cpu_lines(fig, path):
            for axis in fig.axes:
                for line in axis.lines:
                    comparison_lines[line.get_label()] = line
            original_cpu_save(fig, path)

        plot_cpu.save_figure = capture_cpu_lines
        try:
            plot_cpu.plot_cpu_comparison(
                [cpu_before, cpu_after], ["before", "after"], [0, 64],
                "freq", "idle_percent",
                output_dir / "plots" / "compare-cpu-inspect.svg",
                "comparison inspection", 1,
                sources=[cpu_path, later_cpu],
            )
        finally:
            plot_cpu.save_figure = original_cpu_save
        expected_cpu_labels = {
            f"{label}:cpu{cpu}:{field}"
            for cpu in (0, 64)
            for label in ("before", "after")
            for field in ("freq", "idle_percent")
        }
        assert set(comparison_lines) == expected_cpu_labels
        for cpu in (0, 64):
            before_freq = comparison_lines[f"before:cpu{cpu}:freq"]
            after_freq = comparison_lines[f"after:cpu{cpu}:freq"]
            before_idle = comparison_lines[
                f"before:cpu{cpu}:idle_percent"
            ]
            after_idle = comparison_lines[f"after:cpu{cpu}:idle_percent"]
            assert before_freq.get_color() == after_freq.get_color()
            assert before_idle.get_color() == after_idle.get_color()
            assert before_freq.get_color() == before_idle.get_color()
            assert before_freq.get_linestyle() == "-"
            assert after_freq.get_linestyle() == "--"
            assert before_idle.get_linestyle() == "-"
            assert after_idle.get_linestyle() == "--"
            assert before_freq.get_alpha() is None
            assert after_freq.get_alpha() is None
            assert before_idle.get_alpha() == 0.65
            assert after_idle.get_alpha() == 0.65
            assert before_freq.get_linewidth() == 1.8
            assert after_freq.get_linewidth() == 1.8
            assert before_idle.get_linewidth() == 1.6
            assert after_idle.get_linewidth() == 1.6
            for line in (
                before_freq, after_freq, before_idle, after_idle
            ):
                assert line.get_marker() == "o"
                assert line.get_markersize() == 4
        assert (
            comparison_lines["before:cpu0:freq"].get_color()
            != comparison_lines["before:cpu64:freq"].get_color()
        )

        # A zero-span first input must not pin the comparison axis to that
        # input alone; all overlay inputs contribute to the plotted range.
        one_summary_later = output_dir / "one-summary-later.json"
        one_summary_later.write_text(json.dumps([{
            "schema_version": 9,
            "interval": 1,
            "duration_us": 1_000_000,
            "timestamp": 1_774_665_660,
            "timestamp_ns": 1_774_665_660_123_456_789,
            "timestamp_iso": "2026-03-28T02:41:00.123456789+00:00",
            "summary": {"freq": 2210.0, "power": 120_100.0, "temp0": 46.0},
        }]), encoding="utf-8")
        one_summary_later_series = plot_sum.load_summary_series(
            one_summary_later
        )
        captured_xlim = {}

        def capture_summary_xlim(fig, path):
            captured_xlim["xlim"] = fig.axes[0].get_xlim()
            original_save(fig, path)

        plot_sum.save_figure = capture_summary_xlim
        try:
            plot_sum.plot_summary_comparison(
                [one_summary_series, one_summary_later_series],
                ["first", "later"], ["freq"], [],
                output_dir / "plots" / "compare-one-summary.svg",
                "one-sample comparison", 1,
                sources=[one_summary, one_summary_later],
            )
        finally:
            plot_sum.save_figure = original_save
        first_x = mdates.date2num(one_summary_series.x_values[0])
        later_x = mdates.date2num(one_summary_later_series.x_values[0])
        assert captured_xlim["xlim"][0] <= min(first_x, later_x)
        assert captured_xlim["xlim"][1] >= max(first_x, later_x)

        one_cpu_later = output_dir / "one-cpu-later.json"
        one_cpu_later.write_text(json.dumps([{
            "schema_version": 9,
            "interval": 1,
            "duration_us": 1_000_000,
            "timestamp": 1_774_665_660,
            "timestamp_ns": 1_774_665_660_123_456_789,
            "timestamp_iso": "2026-03-28T02:41:00.123456789+00:00",
            "cpus": [{
                "cpu": 0, "package": 0, "core": 0, "node": 0,
                "freq": 2210.0, "busy_percent": 3.0,
            }],
        }]), encoding="utf-8")
        one_cpu_later_series = plot_cpu.load_cpu_series(one_cpu_later)
        captured_xlim = {}

        def capture_cpu_xlim(fig, path):
            captured_xlim["xlim"] = fig.axes[0].get_xlim()
            original_cpu_save(fig, path)

        plot_cpu.save_figure = capture_cpu_xlim
        try:
            plot_cpu.plot_cpu_comparison(
                [one_cpu_series, one_cpu_later_series],
                ["first", "later"], [0], "busy_percent", None,
                output_dir / "plots" / "compare-one-cpu.svg",
                "one-sample CPU comparison", 1,
                sources=[one_cpu, one_cpu_later],
            )
        finally:
            plot_cpu.save_figure = original_cpu_save
        first_x = mdates.date2num(one_cpu_series.x_values[0])
        later_x = mdates.date2num(one_cpu_later_series.x_values[0])
        assert captured_xlim["xlim"][0] <= min(first_x, later_x)
        assert captured_xlim["xlim"][1] >= max(first_x, later_x)

        first_sample = plot_sum.SeriesData(
            x_values=[1], x_label="sample",
            rows=[{"freq": 2000.0}], numeric_fields=["freq"],
        )
        later_sample = plot_sum.SeriesData(
            x_values=[5], x_label="sample",
            rows=[{"freq": 2005.0}], numeric_fields=["freq"],
        )
        captured_xlim = {}
        plot_sum.save_figure = capture_summary_xlim
        try:
            plot_sum.plot_summary_comparison(
                [first_sample, later_sample], ["first", "later"],
                ["freq"], [],
                output_dir / "plots" / "compare-one-sample-index.svg",
                "one-sample index comparison", 1,
            )
        finally:
            plot_sum.save_figure = original_save
        assert captured_xlim["xlim"][0] <= 1
        assert captured_xlim["xlim"][1] >= 5

        # A comparison input with no numeric data for a field is skipped
        # instead of drawing an empty legend entry.
        gap_summary = plot_sum.SeriesData(
            x_values=one_summary_series.x_values,
            x_label=one_summary_series.x_label,
            rows=[{"freq": None}],
            numeric_fields=[],
        )
        gap_lines = {}

        def capture_gap_lines(fig, path):
            for axis in fig.axes:
                for line in axis.lines:
                    gap_lines[line.get_label()] = line
            original_save(fig, path)

        plot_sum.save_figure = capture_gap_lines
        try:
            plot_sum.plot_summary_comparison(
                [one_summary_series, gap_summary], ["first", "gap"],
                ["freq"], [],
                output_dir / "plots" / "compare-gap.svg",
                "gap comparison", 1,
            )
        finally:
            plot_sum.save_figure = original_save
        assert "first:freq" in gap_lines
        assert "gap:freq" not in gap_lines

    print("plot render tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
