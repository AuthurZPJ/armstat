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
                    {"cpu": 0, "package": 0, "core": 0,
                     "freq": 2_000 + interval * 10,
                     "temp": 45.0 + interval},
                    {"cpu": 64, "package": 1, "core": 0,
                     "freq": 2_100 + interval * 10},
                    {"cpu": 2, "package": 0, "core": 2,
                     "freq": None},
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
            "--y", "freq", "--y2", "temp", "--group-by", "core",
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
        assert "pkg0/core0:temp" in svg
        assert "pkg1/core0:temp" not in svg
        assert "freq (MHz)" in svg
        assert "pkg0/core2:freq" not in svg
        assert "skipping groups" in cpu_result.stderr
        assert "skipping secondary 'temp' lines" in cpu_result.stderr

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
        sys.path.insert(0, str(ROOT / "scripts"))
        import plot_sum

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
        import plot_cpu
        from plot_utils import DEFAULT_PLOT_POINTS

        count = 12000
        x_values = list(range(count))
        frequency = [2200.0] * count
        temperature = [40.0] * count
        frequency[1734], frequency[8657] = 9000.0, -9000.0
        temperature[2717], temperature[6553] = 120.0, 0.0
        for index in range(3000, 3050):
            frequency[index] = temperature[index] = math.nan
        large_summary = plot_sum.SeriesData(
            x_values=x_values, x_label="sample",
            rows=[{"freq": frequency[i], "temp": temperature[i]} for i in range(count)],
            numeric_fields=["freq", "temp"],
        )
        large_cpus = plot_cpu.CpuSeriesData(
            x_values=x_values, x_label="sample",
            samples=[{0: {"freq": frequency[i], "temp": temperature[i]}} for i in range(count)],
            cpu_ids=[0], numeric_fields=["freq", "temp"],
        )
        expected = {"freq": (frequency, (1734, 8657)),
                    "temp": (temperature, (2717, 6553))}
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
                    checked_lines.append(line.get_label())
            original_save(fig, path)

        original_cpu_save = plot_cpu.save_figure
        plot_sum.save_figure = plot_cpu.save_figure = inspect_decimated_lines
        try:
            plot_sum.plot_summary(
                large_summary, ["freq"], ["temp"], output_dir / "plots" / "large-summary.svg",
                "large summary", 1,
            )
            plot_cpu.plot_cpu_series(
                large_cpus, [0], "freq", "temp", output_dir / "plots" / "large-cpu.png",
                "large CPU", 1,
            )
            plot_cpu.plot_group_series(
                large_cpus, {(0, 0): [0]}, "core", "freq", "temp",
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
                    {"cpu": 64, "package": 1, "core": 0,
                     "freq": 2_150 + interval * 10},
                    {"cpu": 2, "package": 0, "core": 2,
                     "freq": 2_050 + interval * 10},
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

    print("plot render tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
