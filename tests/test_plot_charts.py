#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Render and validation tests for non-line armstat-plot chart types."""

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
SCRIPT = ROOT / "scripts" / "plot.py"
BASE = 1_774_665_600


def run_plot(arguments: list[str]):
    environment = os.environ.copy()
    environment["MPLBACKEND"] = "Agg"
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )


def write_json(path: Path, payload) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def summary_export():
    return [
        {
            "schema_version": 9,
            "interval": index,
            "duration_us": 1_000_000,
            "timestamp": BASE + index,
            "timestamp_ns": (BASE + index) * 1_000_000_000,
            "summary": {
                "freq": 2_200.0 + index * 10,
                "power00": 100_000.0,
                "temp0": 40.0 + index,
                "temp1": 41.0 + index,
                "temp2": 42.0 + index,
                "ipc": 1.2 + index * 0.05,
                "busy_percent": 20.0 + index * 3,
            },
        }
        for index in range(1, 7)
    ]


def cpu_export(cpu_count: int = 10, samples: int = 6):
    rows = []
    for index in range(1, samples + 1):
        cpus = []
        for cpu in range(cpu_count):
            cpus.append({
                "cpu": cpu,
                "package": 0,
                "core": cpu,
                "node": 0,
                "freq": 2_000.0 + cpu * 10 + index,
                "busy_percent": cpu * 2.0 + index,
                "ipc": 1.0 + index * 0.02,
            })
        rows.append({
            "schema_version": 9,
            "interval": index,
            "duration_us": 1_000_000,
            "timestamp": BASE + index,
            "timestamp_ns": (BASE + index) * 1_000_000_000,
            "cpus": cpus,
        })
    return rows


def require_svg(path: Path, expected: tuple[str, ...]) -> str:
    assert path.exists(), path
    text = path.read_text(encoding="utf-8")
    assert "<svg" in text[:1_000], path
    for label in expected:
        assert label in text, (path.name, label)
    return text


def main() -> int:
    if importlib.util.find_spec("matplotlib") is None:
        if os.environ.get("ARMSTAT_REQUIRE_PLOT_RENDER") == "1":
            print(
                "plot chart tests: FAIL "
                "(ARMSTAT_REQUIRE_PLOT_RENDER=1 but matplotlib is not installed)",
                file=sys.stderr,
            )
            return 1
        print("plot chart tests: SKIP (matplotlib is not installed)")
        return 0

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        summary_path = write_json(root / "summary.json", summary_export())
        cpu_path = write_json(root / "cpus.json", cpu_export())

        summary_help = run_plot(["summary", "--help"])
        assert summary_help.returncode == 0, summary_help.stderr
        assert "--chart {line,box,hist}" in summary_help.stdout
        cpu_help = run_plot(["cpu", "--help"])
        assert cpu_help.returncode == 0, cpu_help.stderr
        assert "--chart {line,heatmap,bar,box}" in cpu_help.stdout
        report_help = run_plot(["report", "--help"])
        assert report_help.returncode == 0, report_help.stderr
        assert "CPU heatmap" in report_help.stdout
        assert "distributions box plots" in report_help.stdout

        # Summary box plots keep one panel per unit family and use the
        # preset's resolved temperature slots.
        box_svg = root / "summary-temp-box.svg"
        result = run_plot([
            "summary", str(summary_path), "--preset", "temp",
            "--chart", "box", "-o", str(box_svg),
        ])
        assert result.returncode == 0, result.stderr
        box_text = require_svg(
            box_svg, ("Temp1", "Temp2", "Temp3", "Temp — distributions")
        )
        assert "Temp4" not in box_text

        hist_svg = root / "summary-temp-hist.svg"
        result = run_plot([
            "summary", str(summary_path), "--preset", "temp",
            "--chart", "hist", "-o", str(hist_svg),
        ])
        assert result.returncode == 0, result.stderr
        hist_text = require_svg(
            hist_svg, ("Temp1", "Temp2", "Temp3", "Temp — histograms")
        )
        assert "Temp4" not in hist_text

        # A constant field must not produce a zero-width histogram range.
        const_hist = root / "summary-power-hist.svg"
        result = run_plot([
            "summary", str(summary_path), "--y", "power00",
            "--chart", "hist", "-o", str(const_hist),
        ])
        assert result.returncode == 0, result.stderr
        require_svg(const_hist, ("Power1 — histogram",))

        # Auto-generated names distinguish new chart types from line plots.
        result = run_plot([
            "summary", str(summary_path), "--preset", "busy",
            "--chart", "box",
        ])
        assert result.returncode == 0, result.stderr
        assert (root / "summary__preset_busy__box.png").exists()
        assert not (root / "summary__preset_busy.png").exists()

        # CPU heatmaps are single-field defaults (Busy%) and do not apply the
        # automatic top-8 rule, so all ten CPUs stay visible.
        heatmap_png = root / "cpus__cpu0-9_10cpus__overview__heatmap.png"
        result = run_plot([
            "cpu", str(cpu_path), "--CHART", "HEATMAP",
        ])
        assert result.returncode == 0, result.stderr
        assert heatmap_png.exists()
        assert not (root / "cpus__top8_cpu2-9_8cpus__overview__heatmap.png").exists()

        heatmap_svg = root / "cpu-heatmap.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "busy",
            "--chart", "heatmap", "-o", str(heatmap_svg),
        ])
        assert result.returncode == 0, result.stderr
        heatmap_text = require_svg(
            heatmap_svg,
            ("CPU Busy% — heatmap", "CPU 0", "CPU 9", "Busy%"),
        )
        assert "top 8" not in heatmap_text

        hotspot_heatmap = root / "cpu-hotspot-heatmap.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "hotspot",
            "--chart", "heatmap", "-o", str(hotspot_heatmap),
        ])
        assert result.returncode == 0, result.stderr
        hotspot_text = require_svg(
            hotspot_heatmap,
            ("CPU Hotspot (top 8 of 10 CPUs by max) — Busy% heatmap",),
        )
        assert "CPU 9" in hotspot_text

        # Ranking bars show the average with a min-max whisker; the auto-top
        # rule still applies, and groups use aggregate series.
        bar_png = root / "cpus__top8_cpu2-9_8cpus__preset_busy__bar.png"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "busy", "--chart", "bar",
        ])
        assert result.returncode == 0, result.stderr
        assert bar_png.exists()

        bar_svg = root / "cpu-bar.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "busy",
            "--chart", "bar", "-o", str(bar_svg),
        ])
        assert result.returncode == 0, result.stderr
        bar_text = require_svg(
            bar_svg,
            (
                "CPU Busy% (top 8 of 10 CPUs by avg Busy%) — ranking",
                "CPU 9",
            ),
        )
        assert "CPU 0" not in bar_text
        assert "CPU 1" not in bar_text

        group_bar = root / "cpu-group-bar.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "busy", "--chart", "bar",
            "--group-by", "core", "--top", "4", "-o", str(group_bar),
        ])
        assert result.returncode == 0, result.stderr
        require_svg(
            group_bar,
            (
                "CPU Busy% (top 4 of 10 groups by avg Busy%) by core — ranking",
                "Pkg 0 / Core 9",
            ),
        )

        # CPU box plots cover one panel per field and support multiple fields.
        cpu_box = root / "cpu-busy-box.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "busy", "--chart", "box",
            "--top", "4", "-o", str(cpu_box),
        ])
        assert result.returncode == 0, result.stderr
        cpu_box_text = require_svg(
            cpu_box,
            (
                "CPU Busy% (top 4 of 10 CPUs by avg Busy%) — distribution",
                "CPU 6", "CPU 9",
            ),
        )
        assert "CPU 0" not in cpu_box_text

        hotspot_box = root / "cpu-hotspot-box.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "hotspot", "--chart", "box",
            "--top", "4", "-o", str(hotspot_box),
        ])
        assert result.returncode == 0, result.stderr
        require_svg(
            hotspot_box,
            (
                "CPU Hotspot (top 4 of 10 CPUs by max) — distributions",
                "Freq (MHz)", "Busy%",
            ),
        )

        hotspot_bar = root / "cpu-hotspot-bar.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--preset", "hotspot", "--chart", "bar",
            "--top", "4", "-o", str(hotspot_bar),
        ])
        assert result.returncode == 0, result.stderr
        require_svg(
            hotspot_bar,
            (
                "CPU Hotspot (top 4 of 10 CPUs by max) — "
                "Busy% average ranking",
                "CPU 9",
            ),
        )

        overview_box = root / "cpu-overview-box.svg"
        result = run_plot([
            "cpu", str(cpu_path), "--chart", "box",
            "-o", str(overview_box),
        ])
        assert result.returncode == 0, result.stderr
        require_svg(
            overview_box,
            (
                "CPU Overview (top 8 of 10 CPUs by max Busy%) — "
                "distributions",
                "Freq (MHz)", "Busy%", "IPC",
            ),
        )

        # Heatmap downsampling averages time buckets per row and preserves
        # missing-data cells.
        sys.path.insert(0, str(ROOT / "scripts"))
        import plot_cpu
        from types import SimpleNamespace

        matrix, left, right = plot_cpu._heatmap_matrix(
            [0, 1, 2, 3, 4, 5, 6, 7],
            [
                [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
                [math.nan] * 8,
            ],
            None,
            max_columns=2,
        )
        assert matrix.shape == (2, 2)
        assert matrix[0, 0] == 2.5
        assert matrix[0, 1] == 6.5
        assert math.isnan(matrix[1, 0])
        assert math.isnan(matrix[1, 1])
        assert left == -0.5
        assert right == 7.5

        # Bar/box display order is by average, independent of how top-N was
        # ranked: CPU 0 has the highest peak but the lowest average.
        fake = SimpleNamespace(samples=[
            {0: {"busy_percent": 90.0}, 1: {"busy_percent": 40.0},
             2: {"busy_percent": 10.0}},
            {0: {"busy_percent": 0.0}, 1: {"busy_percent": 40.0},
             2: {"busy_percent": 10.0}},
            {0: {"busy_percent": 0.0}, 1: {"busy_percent": 40.0},
             2: {"busy_percent": 10.0}},
        ])
        ordered = plot_cpu._average_chart_entities(
            fake, [0, 1, 2], {}, None, "busy_percent", "avg"
        )
        assert ordered == [1, 0, 2]

        # Non-line charts are single-input and reject smoothing/extra fields.
        result = run_plot([
            "summary", str(summary_path), str(summary_path),
            "--preset", "busy", "--chart", "box",
        ])
        assert result.returncode != 0
        assert "only supports a single input" in result.stderr

        for chart in ("box", "hist"):
            result = run_plot([
                "summary", str(summary_path), "--preset", "busy",
                "--chart", chart, "--smooth", "2",
            ])
            assert result.returncode != 0
            assert "--smooth is only supported with --chart line" in result.stderr

        result = run_plot([
            "cpu", str(cpu_path), str(cpu_path),
            "--preset", "busy", "--chart", "heatmap",
        ])
        assert result.returncode != 0
        assert "only supports a single input" in result.stderr

        result = run_plot([
            "cpu", str(cpu_path), "--y", "busy_percent", "--y2", "freq",
            "--chart", "heatmap",
        ])
        assert result.returncode != 0
        assert "plots one field" in result.stderr

        result = run_plot([
            "cpu", str(cpu_path), "--preset", "busy", "--chart", "box",
            "--smooth", "2",
        ])
        assert result.returncode != 0
        assert "--smooth is only supported with --chart line" in result.stderr

    print("plot chart tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
