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
        from plot_core import field_display_label
        from plot_render import (
            comparison_line_style,
            configure_time_axis,
            create_plot_axes,
            load_plotting_modules,
        )
        from plot_utils import DEFAULT_PLOT_POINTS

        base = 1_774_665_600
        all_temps = [f"temp{index}" for index in range(16)]
        summary_path = output_dir / "summary.json"
        cpu_path = output_dir / "cpus.json"
        summary_path.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base + interval,
                "timestamp_ns": (base + interval) * 1_000_000_000,
                "summary": {
                    "freq": 2_200 + interval * 10,
                    "power00": 120_000 + interval * 100,
                    "power02": 122_000 + interval * 100,
                    "temp0": 45.0 + interval,
                    "temp1": 46.0 + interval,
                    "temp4": 49.0 + interval,
                    "temp15": 60.0 + interval,
                    "busy_percent": 40.0 + interval,
                    "ipc": 1.2 + interval * 0.1,
                },
            }
            for interval in range(1, 5)
        ]), encoding="utf-8")

        many_temps_path = output_dir / "summary-temps.json"
        many_temps_path.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base + interval,
                "timestamp_ns": (base + interval) * 1_000_000_000,
                "summary": {
                    "freq": 2_200 + interval * 10,
                    **{
                        f"temp{index}": 40.0 + index + interval
                        for index in range(16)
                    },
                },
            }
            for interval in range(1, 5)
        ]), encoding="utf-8")

        cpu_path.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base + interval,
                "timestamp_ns": (base + interval) * 1_000_000_000,
                "cpus": [
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2_000 + interval * 10,
                     "busy_percent": 20.0 + interval,
                     "ipc": 1.1 + interval * 0.1},
                    {"cpu": 64, "package": 1, "core": 0, "node": 0,
                     "freq": 2_100 + interval * 10,
                     "busy_percent": 30.0 + interval,
                     "ipc": 1.3 + interval * 0.1},
                ],
            }
            for interval in range(1, 5)
        ]), encoding="utf-8")

        # Base CLI paths: explicit selection, human labels, panels, and output.
        summary_svg = output_dir / "plots" / "summary-freq.svg"
        run_plot([
            "scripts/plot_sum.py", str(summary_path),
            "--preset", "freq", "-o", str(summary_svg),
        ])
        summary_text = summary_svg.read_text(encoding="utf-8")
        assert "<svg" in summary_text[:1_000]
        assert "Freq (MHz)" in summary_text
        assert "Freq" in summary_text

        legacy_mem_bw_path = output_dir / "summary-legacy-mem-bw.json"
        legacy_mem_bw_path.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base + interval,
                "timestamp_ns": (base + interval) * 1_000_000_000,
                "summary": {
                    "freq": 2_200 + interval * 10,
                    "mem_bw": 1_234.5 + interval,
                },
            }
            for interval in range(1, 5)
        ]), encoding="utf-8")
        legacy_mem_bw_svg = output_dir / "plots" / "summary-legacy-mem-bw.svg"
        run_plot([
            "scripts/plot_sum.py", str(legacy_mem_bw_path),
            "-o", str(legacy_mem_bw_svg),
        ])
        legacy_mem_bw_text = legacy_mem_bw_svg.read_text(encoding="utf-8")
        assert "Summary Overview" in legacy_mem_bw_text
        assert "Freq (MHz)" in legacy_mem_bw_text
        for token in ("MemBW", "mem_bw", "MiB/s"):
            assert token not in legacy_mem_bw_text, token

        temp_svg = output_dir / "plots" / "summary-temp.svg"
        run_plot([
            "scripts/plot_sum.py", str(summary_path),
            "--preset", "temp", "-o", str(temp_svg),
        ])
        temp_text = temp_svg.read_text(encoding="utf-8")
        for label in (
            "Temp1", "Temp2", "Temp5", "Temp16",
            "Temp1, Temp2, Temp5, Temp16 (degC)",
        ):
            assert label in temp_text, label
        assert "Temp0" not in temp_text

        temp15_svg = output_dir / "plots" / "summary-temp15.svg"
        run_plot([
            "scripts/plot_sum.py", str(summary_path),
            "--y", "temp15", "-o", str(temp15_svg),
        ])
        temp15_text = temp15_svg.read_text(encoding="utf-8")
        assert "Temp16" in temp15_text
        assert "Temp16 (degC)" in temp15_text
        assert "Temp0" not in temp15_text

        y2_svg = output_dir / "plots" / "summary-y2.svg"
        run_plot([
            "scripts/plot_sum.py", str(summary_path),
            "--y", "freq", "--y2", "temp0", "-o", str(y2_svg),
        ])
        y2_text = y2_svg.read_text(encoding="utf-8")
        assert "Freq vs Temp1" in y2_text
        assert "Freq (MHz)" in y2_text and "Temp1 (degC)" in y2_text
        assert "Temp0" not in y2_text
        assert "left axis" not in y2_text and "right axis" not in y2_text

        throttle_svg = output_dir / "plots" / "throttle.svg"
        run_plot([
            "scripts/plot_sum.py", str(summary_path),
            "--preset", "throttle", "-o", str(throttle_svg),
        ])
        throttle_text = throttle_svg.read_text(encoding="utf-8")
        for label in (
            "Freq (MHz)", "Temp1, Temp2, Temp5, Temp16 (degC)",
            "Power1, Power3 (mW)",
        ):
            assert label in throttle_text, label
        assert "Temp0" not in throttle_text

        many_temp_svg = output_dir / "plots" / "summary-all-temps.svg"
        run_plot([
            "scripts/plot_sum.py", str(many_temps_path),
            "--preset", "temp", "-o", str(many_temp_svg),
        ])
        many_temp_text = many_temp_svg.read_text(encoding="utf-8")
        assert "Value (degC)" in many_temp_text
        for label in [f"Temp{index + 1}" for index in range(16)]:
            assert label in many_temp_text, label
        assert "Temp0" not in many_temp_text
        assert "Temp17" not in many_temp_text

        many_throttle_svg = output_dir / "plots" / "throttle-all-temps.svg"
        run_plot([
            "scripts/plot_sum.py", str(many_temps_path),
            "--preset", "throttle", "-o", str(many_throttle_svg),
        ])
        many_throttle_text = many_throttle_svg.read_text(encoding="utf-8")
        for label in (
            "Freq (MHz)", "Value (degC)", "Temp1", "Temp16",
        ):
            assert label in many_throttle_text, label
        assert "Temp0" not in many_throttle_text

        cpu_svg = output_dir / "plots" / "cpu-busy.svg"
        run_plot([
            "scripts/plot_cpu.py", str(cpu_path),
            "--preset", "busy", "--top", "2", "-o", str(cpu_svg),
        ])
        cpu_text = cpu_svg.read_text(encoding="utf-8")
        assert "CPU Busy%" in cpu_text
        assert "CPU 0 · Busy%" in cpu_text
        assert "CPU 64 · Busy%" in cpu_text

        cpu_y2_svg = output_dir / "plots" / "cpu-y2.svg"
        run_plot([
            "scripts/plot_cpu.py", str(cpu_path),
            "--y", "busy_percent", "--y2", "freq",
            "--cpu", "0", "-o", str(cpu_y2_svg),
        ])
        cpu_y2_text = cpu_y2_svg.read_text(encoding="utf-8")
        assert "CPU Busy% vs Freq" in cpu_y2_text
        assert "Busy%" in cpu_y2_text and "Freq (MHz)" in cpu_y2_text
        assert "left axis" not in cpu_y2_text

        hotspot_svg = output_dir / "plots" / "hotspot.svg"
        hotspot_result = run_plot([
            "scripts/plot_cpu.py", str(cpu_path),
            "--preset", "hotspot", "-o", str(hotspot_svg),
        ])
        hotspot_text = hotspot_svg.read_text(encoding="utf-8")
        assert "CPU Hotspot (top 2 of 2 CPUs by max)" in hotspot_text
        assert "CPU 0" in hotspot_text and "CPU 64" in hotspot_text
        assert "CPU 0 · Busy%" not in hotspot_text
        assert "CPU 0 · Freq" not in hotspot_text

        # A zero-span first input must not clip later inputs in comparison mode.
        later_summary = output_dir / "summary-later.json"
        later_summary.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base + 100 + interval,
                "timestamp_ns": (base + 100 + interval) * 1_000_000_000,
                "summary": {
                    "freq": 2_250 + interval * 10,
                    "power00": 121_000 + interval * 100,
                    "power02": 123_000 + interval * 100,
                    "temp0": 46.0 + interval,
                },
            }
            for interval in range(1, 5)
        ]), encoding="utf-8")
        later_cpu = output_dir / "cpus-later.json"
        later_cpu.write_text(json.dumps([
            {
                "schema_version": 9,
                "interval": interval,
                "duration_us": 1_000_000,
                "timestamp": base + 100 + interval,
                "timestamp_ns": (base + 100 + interval) * 1_000_000_000,
                "cpus": [
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2_120 + interval * 10,
                     "busy_percent": 22.0 + interval},
                    {"cpu": 64, "package": 1, "core": 0, "node": 0,
                     "freq": 2_150 + interval * 10,
                     "busy_percent": 32.0 + interval},
                ],
            }
            for interval in range(1, 5)
        ]), encoding="utf-8")

        comparison_summary = output_dir / "plots" / "compare-summary.svg"
        run_plot([
            "scripts/plot_sum.py", str(summary_path), str(later_summary),
            "--preset", "power", "--label", "before", "--label", "after",
            "-o", str(comparison_summary),
        ])
        comparison_text = comparison_summary.read_text(encoding="utf-8")
        assert "Power — comparison" in comparison_text
        assert "before · Power1" in comparison_text
        assert "before · Power3" in comparison_text
        assert "after · Power1" in comparison_text
        assert "after · Power3" in comparison_text
        assert "elapsed time (s)" in comparison_text

        comparison_cpu = output_dir / "plots" / "compare-cpu.svg"
        run_plot([
            "scripts/plot_cpu.py", str(cpu_path), str(later_cpu),
            "--y", "busy_percent", "--y2", "freq", "--cpu", "0",
            "--label", "before", "--label", "after",
            "-o", str(comparison_cpu),
        ])
        comparison_cpu_text = comparison_cpu.read_text(encoding="utf-8")
        assert "CPU Busy% vs Freq — comparison" in comparison_cpu_text
        assert "before · CPU 0" in comparison_cpu_text
        assert "after · CPU 0" in comparison_cpu_text
        assert "before · CPU 0 · Busy%" not in comparison_cpu_text
        assert "elapsed time (s)" in comparison_cpu_text

        # Content detection and explicit recovery reach the renderers.
        ndjson = output_dir / "summary.capture"
        records = json.loads(summary_path.read_text(encoding="utf-8"))
        ndjson.write_text(
            "".join(json.dumps(record) + "\n" for record in records)
            + '{"schema_version":9,"interval":5,"summary":',
            encoding="utf-8",
        )
        recovered = run_plot([
            "scripts/plot_sum.py", str(ndjson), "--recover-tail",
            "--preset", "power", "-o",
            str(output_dir / "plots" / "recovered.svg"),
        ])
        assert "discarded 1 incomplete NDJSON tail record" in recovered.stderr

        # Direct inspection: titles, panel counts, legends, and x axes.
        summary_series = plot_sum.load_summary_series(summary_path)
        original_summary_save = plot_sum.save_figure
        inspected = {}

        def inspect_summary_panels(fig, path):
            inspected["axes"] = len(fig.axes)
            inspected["ylabels"] = [axis.get_ylabel() for axis in fig.axes]
            inspected["title"] = (
                fig._suptitle.get_text() if fig._suptitle else None
            )
            inspected["legends"] = len(fig.legends)
            inspected["axis_legends"] = [
                [
                    text.get_text()
                    for text in axis.get_legend().get_texts()
                ] if axis.get_legend() else []
                for axis in fig.axes
            ]
            inspected["width"] = fig.get_size_inches()[0]
            inspected["texts"] = [
                text.get_text() for axis in fig.axes for text in axis.texts
            ]
            inspected["xlims"] = [axis.get_xlim() for axis in fig.axes]
            original_summary_save(fig, path)

        plot_sum.save_figure = inspect_summary_panels
        try:
            plot_sum.plot_summary(
                summary_series, ["freq"], ["temp0"],
                output_dir / "plots" / "inspect-y2.png",
                "Freq vs Temp1", 1,
            )
        finally:
            plot_sum.save_figure = original_summary_save
        assert inspected["axes"] == 2
        assert inspected["ylabels"] == ["Freq (MHz)", "Temp1 (degC)"]
        assert inspected["title"] == "Freq vs Temp1"
        assert inspected["legends"] == 0
        assert inspected["axis_legends"] == [[], []]
        assert inspected["width"] == 12.0
        assert inspected["texts"] == []
        assert inspected["xlims"][0] == inspected["xlims"][1]

        inspected.clear()
        plot_sum.save_figure = inspect_summary_panels
        try:
            plot_sum.plot_summary_panels(
                summary_series,
                [["freq"], ["temp0", "temp1"], ["power00", "power02"]],
                output_dir / "plots" / "inspect-throttle.png",
                "Throttle", 1,
            )
        finally:
            plot_sum.save_figure = original_summary_save
        assert inspected["axes"] == 3
        assert inspected["ylabels"] == [
            "Freq (MHz)", "Temp1, Temp2 (degC)", "Power1, Power3 (mW)"
        ]
        assert inspected["title"] == "Throttle"
        # Each multi-series panel carries its own legend; single-series panels
        # do not, and there is no figure-level shared legend.
        assert inspected["legends"] == 0
        assert inspected["axis_legends"] == [
            [], ["Temp1", "Temp2"], ["Power1", "Power3"],
        ]
        assert inspected["width"] > 12.0
        assert inspected["texts"] == []

        temp_series = plot_sum.load_summary_series(summary_path)
        original_summary_save = plot_sum.save_figure
        temp_legends = {}

        def inspect_temp_legend(fig, path):
            legend = fig.axes[0].get_legend()
            temp_legends["labels"] = [
                text.get_text() for text in legend.get_texts()
            ]
            temp_legends["figure_legends"] = len(fig.legends)
            temp_legends["title"] = (
                fig._suptitle.get_text() if fig._suptitle else None
            )
            original_summary_save(fig, path)

        plot_sum.save_figure = inspect_temp_legend
        try:
            plot_sum.plot_summary(
                temp_series, ["temp0", "temp1"], [],
                output_dir / "plots" / "inspect-temp.png", "Temp", 1,
            )
        finally:
            plot_sum.save_figure = original_summary_save
        assert temp_legends["labels"] == ["Temp1", "Temp2"]
        assert temp_legends["figure_legends"] == 0
        assert temp_legends["title"] == "Temp"

        many_temps_series = plot_sum.load_summary_series(many_temps_path)
        many_legends = {}

        def inspect_many_temp_legends(fig, path):
            legend = fig.axes[0].get_legend()
            many_legends["labels"] = [
                text.get_text() for text in legend.get_texts()
            ]
            many_legends["figure_legends"] = len(fig.legends)
            many_legends["colors"] = [
                line.get_color() for line in fig.axes[0].lines
            ]
            many_legends["ylabels"] = [
                axis.get_ylabel() for axis in fig.axes
            ]
            many_legends["title"] = (
                fig._suptitle.get_text() if fig._suptitle else None
            )
            original_summary_save(fig, path)

        plot_sum.save_figure = inspect_many_temp_legends
        try:
            plot_sum.plot_summary(
                many_temps_series, all_temps, [],
                output_dir / "plots" / "inspect-all-temps.png", "Temp", 1,
            )
        finally:
            plot_sum.save_figure = original_summary_save
        assert many_legends["labels"] == [
            f"Temp{index + 1}" for index in range(16)
        ]
        assert many_legends["figure_legends"] == 0
        assert len(many_legends["colors"]) == 16
        assert len(set(many_legends["colors"])) == 16
        plt, _mdates = load_plotting_modules()
        expected_tab10 = [
            plt.get_cmap("tab10")(index) for index in range(10)
        ]
        assert list(many_legends["colors"][:10]) == expected_tab10
        assert many_legends["ylabels"] == ["Value (degC)"]
        assert many_legends["title"] == "Temp"

        # CPU panels: legend labels, line styles, and elapsed alignment.
        cpu_before = plot_cpu.load_cpu_series(cpu_path)
        cpu_after = plot_cpu.load_cpu_series(later_cpu)
        cpu_lines = {}
        original_cpu_save = plot_cpu.save_figure

        def inspect_cpu_panels(fig, path):
            cpu_lines["axes"] = len(fig.axes)
            cpu_lines["ylabels"] = [axis.get_ylabel() for axis in fig.axes]
            cpu_lines["title"] = (
                fig._suptitle.get_text() if fig._suptitle else None
            )
            cpu_lines["legend"] = [
                text.get_text() for text in fig.legends[0].get_texts()
            ]
            cpu_lines["labels"] = {}
            for axis in fig.axes:
                for line in axis.lines:
                    cpu_lines["labels"][line.get_label()] = line
            cpu_lines["xlabel"] = fig.axes[-1].get_xlabel()
            cpu_lines["texts"] = [
                text.get_text() for axis in fig.axes for text in axis.texts
            ]
            original_cpu_save(fig, path)

        plot_cpu.save_figure = inspect_cpu_panels
        try:
            plot_cpu.plot_cpu_comparison(
                [cpu_before, cpu_after], ["before", "after"], [0, 64],
                "busy_percent", "freq",
                output_dir / "plots" / "inspect-cpu-compare.png",
                "CPU Busy% vs Freq — comparison", 1,
                sources=[cpu_path, later_cpu],
            )
        finally:
            plot_cpu.save_figure = original_cpu_save
        assert cpu_lines["axes"] == 2
        assert cpu_lines["ylabels"] == ["Busy%", "Freq (MHz)"]
        assert cpu_lines["title"] == "CPU Busy% vs Freq — comparison"
        assert cpu_lines["xlabel"] == "elapsed time (s)"
        assert cpu_lines["texts"] == []
        assert set(cpu_lines["legend"]) == {
            "before · CPU 0", "after · CPU 0",
            "before · CPU 64", "after · CPU 64",
        }
        for cpu_id in (0, 64):
            before_busy = cpu_lines["labels"][f"before · CPU {cpu_id} · Busy%"]
            after_busy = cpu_lines["labels"][f"after · CPU {cpu_id} · Busy%"]
            before_freq = cpu_lines["labels"][f"before · CPU {cpu_id} · Freq"]
            after_freq = cpu_lines["labels"][f"after · CPU {cpu_id} · Freq"]
            assert before_busy.get_color() == after_busy.get_color()
            assert before_freq.get_color() == after_freq.get_color()
            assert before_busy.get_color() == before_freq.get_color()
            assert before_busy.get_linestyle() == "-"
            assert after_busy.get_linestyle() == "--"
            assert before_freq.get_linestyle() == "-"
            assert after_freq.get_linestyle() == "--"
            assert before_busy.get_alpha() is None
            assert before_busy.get_linewidth() == 1.8
            assert before_freq.get_linewidth() == 1.8
        assert (
            cpu_lines["labels"]["before · CPU 0 · Busy%"].get_color()
            != cpu_lines["labels"]["before · CPU 64 · Busy%"].get_color()
        )
        assert list(
            cpu_lines["labels"]["before · CPU 0 · Busy%"].get_xdata()
        ) == [0.0, 1.0, 2.0, 3.0]
        assert comparison_line_style(0) == "-"
        assert comparison_line_style(1) == "--"
        assert comparison_line_style(4) == "-"

        # Summary comparison also aligns by elapsed time and uses per-panel
        # legends.
        summary_before = plot_sum.load_summary_series(summary_path)
        summary_after = plot_sum.load_summary_series(later_summary)
        summary_capture = {}

        def capture_summary_comparison(fig, path):
            summary_capture["axes"] = len(fig.axes)
            summary_capture["xlabel"] = fig.axes[-1].get_xlabel()
            summary_capture["figure_legends"] = len(fig.legends)
            summary_capture["axis_legends"] = [
                [
                    text.get_text()
                    for text in axis.get_legend().get_texts()
                ] if axis.get_legend() else []
                for axis in fig.axes
            ]
            summary_capture["legend"] = [
                label
                for labels in summary_capture["axis_legends"]
                for label in labels
            ]
            summary_capture["texts"] = [
                text.get_text() for axis in fig.axes for text in axis.texts
            ]
            summary_capture["lines"] = {}
            for axis in fig.axes:
                for line in axis.lines:
                    summary_capture["lines"][line.get_label()] = line
            original_summary_save(fig, path)

        plot_sum.save_figure = capture_summary_comparison
        try:
            plot_sum.plot_summary_comparison(
                [summary_before, summary_after], ["before", "after"],
                ["power00", "power02"], ["temp0"],
                output_dir / "plots" / "inspect-summary-compare.png",
                "Power1, Power3 vs Temp1 — comparison", 1,
                sources=[summary_path, later_summary],
            )
        finally:
            plot_sum.save_figure = original_summary_save
        assert summary_capture["axes"] == 2
        assert summary_capture["xlabel"] == "elapsed time (s)"
        assert summary_capture["figure_legends"] == 0
        assert [len(labels) for labels in summary_capture["axis_legends"]] == [
            4, 2,
        ]
        assert set(summary_capture["legend"]) == {
            "before · Power1", "after · Power1",
            "before · Power3", "after · Power3",
            "before · Temp1", "after · Temp1",
        }
        assert summary_capture["texts"] == []
        assert list(
            summary_capture["lines"]["before · Power1"].get_xdata()
        ) == [0.0, 1.0, 2.0, 3.0]

        # A 6-10 panel grid falls back to one shared legend instead of
        # squeezing per-panel legends into a two-column layout.
        grid_capture = {}

        def inspect_grid_legend(fig, path):
            grid_capture["figure_legends"] = len(fig.legends)
            grid_capture["axis_legends"] = [
                len(axis.get_legend().get_texts())
                if axis.get_legend() else 0
                for axis in fig.axes
            ]
            grid_capture["width"] = fig.get_size_inches()[0]
            original_summary_save(fig, path)

        plot_sum.save_figure = inspect_grid_legend
        try:
            plot_sum.plot_summary_panels(
                summary_series,
                [["freq", "temp0"]] + [["temp0"]] * 5,
                output_dir / "plots" / "inspect-grid.png", "Grid", 1,
            )
        finally:
            plot_sum.save_figure = original_summary_save
        assert grid_capture["figure_legends"] == 1
        # The 5x2 grid creates ten axes; unused right axes stay hidden.
        assert len(grid_capture["axis_legends"]) == 10
        assert all(count == 0 for count in grid_capture["axis_legends"])
        assert grid_capture["width"] == 18.0

        # One-sample and sparse-series behavior remains visible.
        one_path = output_dir / "one.json"
        one_path.write_text(json.dumps([{
            "schema_version": 9,
            "interval": 1,
            "duration_us": 1_000_000,
            "timestamp": base,
            "timestamp_ns": base * 1_000_000_000,
            "summary": {"freq": 2200.0},
        }]), encoding="utf-8")
        one_series = plot_sum.load_summary_series(one_path)
        one_xlim = {}

        def capture_one(fig, path):
            one_xlim["xlim"] = fig.axes[0].get_xlim()
            one_xlim["markers"] = [
                line.get_marker() for line in fig.axes[0].lines
            ]
            original_summary_save(fig, path)

        plot_sum.save_figure = capture_one
        try:
            plot_sum.plot_summary(
                one_series, ["freq"], [],
                output_dir / "plots" / "one.png", "Freq", 1,
            )
        finally:
            plot_sum.save_figure = original_summary_save
        expected_xlim = (
            one_series.x_values[0] - timedelta(seconds=1),
            one_series.x_values[0] + timedelta(seconds=1),
        )
        import matplotlib.dates as mdates

        expected_numbers = mdates.date2num(expected_xlim)
        assert math.isclose(one_xlim["xlim"][0], expected_numbers[0], abs_tol=1e-6)
        assert math.isclose(one_xlim["xlim"][1], expected_numbers[1], abs_tol=1e-6)
        assert one_xlim["markers"] == ["o"]

        count = 12000
        x_values = list(range(count))
        frequency = [2200.0] * count
        frequency[1734], frequency[8657] = 9000.0, -9000.0
        for index in range(3000, 3050):
            frequency[index] = math.nan
        large_series = plot_sum.SeriesData(
            x_values=x_values, x_label="sample",
            rows=[{"freq": frequency[index]} for index in range(count)],
            numeric_fields=["freq"],
        )
        decimated = {}

        def inspect_decimated(fig, path):
            line = fig.axes[0].lines[0]
            xs = [int(value) for value in line.get_xdata()]
            ys = list(line.get_ydata())
            decimated["label"] = line.get_label()
            decimated["length"] = len(xs)
            decimated["first"] = xs[0]
            decimated["last"] = xs[-1]
            decimated["extrema"] = (
                xs[xs.index(1734)], xs[xs.index(8657)]
            )
            decimated["gap"] = math.isnan(ys[xs.index(3000)])
            decimated["marker"] = line.get_marker()
            original_summary_save(fig, path)

        plot_sum.save_figure = inspect_decimated
        try:
            plot_sum.plot_summary(
                large_series, ["freq"], [],
                output_dir / "plots" / "large.svg", "Freq", 1,
            )
        finally:
            plot_sum.save_figure = original_summary_save
        assert decimated["label"] == "Freq"
        assert decimated["length"] <= DEFAULT_PLOT_POINTS + 4
        assert decimated["length"] < count // 2
        assert decimated["first"] == 0 and decimated["last"] == count - 1
        assert decimated["extrema"] == (1734, 8657)
        assert decimated["gap"] is True
        assert decimated["marker"] in (None, "None")

        # Sample-index single-point axes get a +/-0.5 range as well.
        plt, _mdates = load_plotting_modules()
        fig, axis = create_plot_axes(plt, "sample")
        try:
            configure_time_axis(axis, [7], None)
            assert axis.get_xlim() == (6.5, 7.5)
        finally:
            plt.close(fig)

    print("plot render tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
