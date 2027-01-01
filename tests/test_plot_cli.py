#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Tests for the unified armstat-plot dispatcher."""

from __future__ import annotations

import importlib.util
import json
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
            "timestamp": BASE + index,
            "timestamp_ns": (BASE + index) * 1_000_000_000,
            "summary": {
                "freq": 2_200.0 + index * 10,
                "power00": 100_000.0 + index * 100,
                "power02": 102_000.0 + index * 100,
                "temp0": 45.0 + index,
                "temp4": 49.0 + index,
                "temp15": 60.0 + index,
                "ipc": 1.2 + index * 0.05,
                "busy_percent": 20.0 + index,
            },
        }
        for index in range(1, 4)
    ]


def cpu_export():
    return [
        {
            "schema_version": 9,
            "interval": index,
            "timestamp": BASE + index,
            "timestamp_ns": (BASE + index) * 1_000_000_000,
            "cpus": [
                {
                    "cpu": cpu,
                    "package": 0,
                    "core": cpu,
                    "node": 0,
                    "freq": 2_000.0 + cpu * 10 + index,
                    "busy_percent": 10.0 + cpu * 5 + index,
                    "ipc": 1.1 + index * 0.02,
                }
                for cpu in range(2)
            ],
        }
        for index in range(1, 4)
    ]


def main() -> int:
    help_result = run_plot(["--help"])
    assert help_result.returncode == 0, help_result.stderr
    for phrase in (
        "Usage: armstat-plot <command>",
        "summary",
        "cpu",
        "report",
        "armstat-plot report",
    ):
        assert phrase in help_result.stdout, phrase

    unknown = run_plot(["bogus"])
    assert unknown.returncode != 0
    assert "Unknown command 'bogus'" in unknown.stderr

    if importlib.util.find_spec("matplotlib") is None:
        if os.environ.get("ARMSTAT_REQUIRE_PLOT_RENDER") == "1":
            print(
                "plot cli tests: FAIL "
                "(ARMSTAT_REQUIRE_PLOT_RENDER=1 but matplotlib is not installed)",
                file=sys.stderr,
            )
            return 1
        print("plot cli tests: SKIP (matplotlib is not installed)")
        return 0

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        summary_path = write_json(root / "summary.json", summary_export())
        cpu_path = write_json(root / "cpus.json", cpu_export())

        summary_help = run_plot(["summary", "--help"])
        assert summary_help.returncode == 0, summary_help.stderr
        assert "armstat-plot summary" in summary_help.stdout
        assert "--preset" in summary_help.stdout

        cpu_help = run_plot(["cpu", "--help"])
        assert cpu_help.returncode == 0, cpu_help.stderr
        assert "armstat-plot cpu" in cpu_help.stdout
        assert "--preset" in cpu_help.stdout

        report_help = run_plot(["report", "--help"])
        assert report_help.returncode == 0, report_help.stderr
        assert "armstat-plot report" in report_help.stdout
        assert "--probe-json" in report_help.stdout

        summary_list = run_plot(["summary", str(summary_path), "--list-fields"])
        assert summary_list.returncode == 0, summary_list.stderr
        for token in ("mem_bw", "membw", "MemBW", "MiB/s"):
            assert token not in summary_list.stdout, token

        summary_svg = root / "summary.svg"
        result = run_plot([
            "summary", str(summary_path), "-o", str(summary_svg),
        ])
        assert result.returncode == 0, result.stderr
        assert summary_svg.exists()
        summary_text = summary_svg.read_text(encoding="utf-8")
        assert "<svg" in summary_text[:1_000]
        for label in (
            "Temp1, Temp5, Temp16 (degC)", "Temp1", "Temp5", "Temp16",
        ):
            assert label in summary_text, label
        assert "Temp0" not in summary_text

        temp_svg = root / "summary-temp.svg"
        result = run_plot([
            "summary", str(summary_path), "--preset", "temp",
            "-o", str(temp_svg),
        ])
        assert result.returncode == 0, result.stderr
        temp_text = temp_svg.read_text(encoding="utf-8")
        for label in (
            "Temp1, Temp5, Temp16 (degC)", "Temp1", "Temp5", "Temp16",
        ):
            assert label in temp_text, label
        assert "Temp0" not in temp_text

        cpu_svg = root / "cpu.svg"
        result = run_plot([
            "cpu", str(cpu_path), "-c", "0", "-o", str(cpu_svg),
        ])
        assert result.returncode == 0, result.stderr
        assert cpu_svg.exists()
        assert "<svg" in cpu_svg.read_text(encoding="utf-8")[:1_000]

        report_path = root / "report.html"
        result = run_plot([
            "report", str(summary_path), str(cpu_path),
            "-o", str(report_path),
        ])
        assert result.returncode == 0, result.stderr
        report_text = report_path.read_text(encoding="utf-8")
        assert "Summary overview" in report_text
        assert "CPU overview" in report_text
        assert "data:image/svg+xml;base64," in report_text
        assert "Power1 (mW)" in report_text
        assert "Power3 (mW)" in report_text
        assert "Temp (degC)" in report_text
        assert "max across 3 sensor(s)" in report_text
        for label in (
            "Temp1 (degC)", "Temp5 (degC)", "Temp16 (degC)",
        ):
            assert f"<td>{label}</td>" in report_text, label
        assert "Temp0 (degC)" not in report_text
        for token in ("MemBW", "mem_bw", "MiB/s"):
            assert token not in report_text, token

        legacy_mem_bw_path = write_json(
            root / "legacy-mem-bw.json",
            [{
                "schema_version": 9,
                "interval": 1,
                "timestamp": BASE + 1,
                "timestamp_ns": (BASE + 1) * 1_000_000_000,
                "summary": {"freq": 2_200.0, "mem_bw": 1_234.5},
            }],
        )
        legacy_mem_bw_svg = root / "legacy-mem-bw.svg"
        result = run_plot([
            "summary", str(legacy_mem_bw_path),
            "-o", str(legacy_mem_bw_svg),
        ])
        assert result.returncode == 0, result.stderr
        legacy_mem_bw_text = legacy_mem_bw_svg.read_text(encoding="utf-8")
        assert "Summary Overview" in legacy_mem_bw_text
        assert "Freq (MHz)" in legacy_mem_bw_text
        for token in ("MemBW", "mem_bw", "MiB/s"):
            assert token not in legacy_mem_bw_text, token

        rejected_svg = root / "rejected-mem-bw.svg"
        result = run_plot([
            "summary", str(summary_path), "--y", "mem_bw",
            "-o", str(rejected_svg),
        ])
        assert result.returncode != 0
        assert "Unknown field 'mem_bw'" in result.stderr
        assert not rejected_svg.exists()

        result = run_plot([
            "summary", str(summary_path), "--preset", "membw",
            "-o", str(rejected_svg),
        ])
        assert result.returncode != 0
        assert "invalid choice: 'membw'" in result.stderr
        assert not rejected_svg.exists()

    print("plot cli tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
