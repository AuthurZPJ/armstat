#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""End-to-end tests for the static HTML report generator."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "plot_report.py"
BASE = 1_774_665_600


def run_report(arguments: list[str]):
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


def summary_samples(count: int = 5):
    return [
        {
            "schema_version": 9,
            "interval": index,
            "duration_us": 1_000_000,
            "timestamp": BASE + index,
            "timestamp_ns": (BASE + index) * 1_000_000_000,
            "timestamp_iso": f"2026-03-28T10:40:0{index}+08:00",
            "summary": {
                "freq": 2_200.0 + index * 10,
                "uncore00": 1_600.0 + index * 10,
                "uncore01": 1_700.0 + index * 10,
                "power00": 100_000.0 + index * 100,
                "power01": 101_000.0 + index * 100,
                **{
                    f"temp{temp_index}": 45.0 + temp_index + index
                    for temp_index in range(16)
                },
                "ipc": 1.2 + index * 0.05,
                "busy_percent": 20.0 + index,
            },
        }
        for index in range(1, count + 1)
    ]


def cpu_samples(count: int = 3, cpus: int = 10):
    return [
        {
            "schema_version": 9,
            "interval": index,
            "duration_us": 1_000_000,
            "timestamp": BASE + index,
            "timestamp_ns": (BASE + index) * 1_000_000_000,
            "timestamp_iso": f"2026-03-28T10:40:0{index}+08:00",
            "cpus": [
                {
                    "cpu": cpu,
                    "package": cpu // 2,
                    "core": cpu,
                    "node": cpu // 4,
                    "freq": 2_000.0 + cpu * 10 + index,
                    "busy_percent": 10.0 + cpu * 5 + index,
                    "ipc": 1.1 + (cpu % 4) * 0.1 + index * 0.01,
                }
                for cpu in range(cpus)
            ],
        }
        for index in range(1, count + 1)
    ]


def probe_payload():
    return {
        "probe_schema_version": 2,
        "armstat_version": "9.9.9",
        "hostname": "arm-node-01",
        "arch": "aarch64",
        "kernel_release": "6.8.0-test",
        "cpu_model": "Neoverse-V2",
        "cpu_implementer": "0x41",
        "cpu_part": "0xd4f",
        "midr": "0x410fd4f0",
        "euid": 0,
        "perf_event_paranoid": 2,
        "cpu": {
            "online": 16,
            "tracked": 16,
            "selected": [0, 1],
            "sockets": 2,
            "cores_per_socket": 4,
            "cpus_per_core": 1,
            "numa_nodes": 2,
        },
        "idle": {"backend": "cpuidle", "states": 2, "names": ["WFI", "powerdown"]},
        "busy_source": {"requested": "auto", "effective": "procstat"},
        "nohz_full_cpus": 0,
        "cpufreq": {
            "available": True,
            "cpu": 0,
            "driver": "cpufreq-dt",
            "cpuinfo_cur_freq": True,
            "scaling_cur_freq": True,
            "source": "sysfs",
        },
        "uncore_frequency": {"supported": False},
        "package_power": {"supported": False},
        "temperature": {"supported": True},
        "pmu": {
            "no_perf": False,
            "cycles": True,
            "probe_cpu": 0,
            "cycles_errno": None,
            "cycles_error": None,
            "requested_events": [],
            "requested_open": None,
            "requested_errno": None,
            "requested_error": None,
            "note": "",
        },
    }


def main() -> int:
    if importlib.util.find_spec("matplotlib") is None:
        if os.environ.get("ARMSTAT_REQUIRE_PLOT_RENDER") == "1":
            print(
                "plot report tests: FAIL "
                "(ARMSTAT_REQUIRE_PLOT_RENDER=1 but matplotlib is not installed)",
                file=sys.stderr,
            )
            return 1
        print("plot report tests: SKIP (matplotlib is not installed)")
        return 0

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        summary_path = write_json(root / "summary.json", summary_samples())
        cpu_path = write_json(root / "cpus.json", cpu_samples())

        help_result = run_report(["--help"])
        assert help_result.returncode == 0, help_result.stderr
        for phrase in (
            "Common tasks:",
            "Report contents:",
            "--probe-json",
            "--last",
            "-c, --cpu",
            "Option conventions:",
        ):
            assert phrase in help_result.stdout, phrase

        report_path = root / "report.html"
        result = run_report([
            str(summary_path), str(cpu_path), "-o", str(report_path),
        ])
        assert result.returncode == 0, result.stderr
        text = report_path.read_text(encoding="utf-8")
        for phrase in (
            "<!DOCTYPE html>",
            "<title>armstat report</title>",
            "Summary overview",
            "CPU overview",
            "Per-CPU statistics",
            "Statistics",
            "Provenance",
            "Busy%",
            "Freq (MHz)",
            "Uncore (MHz)",
            "Uncore00 (MHz)",
            "Power1 (mW)",
            "Power2 (mW)",
            "Temp (degC)",
            "max across 16 sensor(s)",
            "IPC (instructions/cycle)",
            "Charts show the top 8 of 10 CPUs by max Busy%",
            "data:image/svg+xml;base64,",
        ):
            assert phrase in text, phrase
        assert text.count("data:image/svg+xml;base64,") == 2
        assert "<script" not in text
        assert "<link" not in text
        assert "http://" not in text
        assert "https://" not in text
        assert "CPU 9" in text
        assert "Power (mW)" not in text
        assert "Energy" not in text
        assert "MemBW" not in text
        assert "mem_bw" not in text
        assert "MiB/s" not in text
        for label in ("Power1 (mW)", "Power2 (mW)"):
            assert f'<span class="card-label">{label}</span>' in text, label
            assert f"<td>{label}</td>" in text, label
        assert '<span class="card-label">Temp (degC)</span>' in text
        for label in (
            "Temp1 (degC)", "Temp2 (degC)", "Temp5 (degC)",
            "Temp16 (degC)",
        ):
            assert f"<td>{label}</td>" in text, label
        assert "Temp0 (degC)" not in text
        assert "Temp17" not in text

        sparse_temps = write_json(
            root / "sparse-temps.json",
            [{
                "schema_version": 9,
                "interval": 1,
                "timestamp": BASE + 1,
                "summary": {
                    "freq": 2200.0,
                    "temp4": 50.0,
                    "temp15": 60.0,
                },
            }],
        )
        sparse_temps_path = root / "sparse-temps.html"
        result = run_report([
            str(sparse_temps), "-o", str(sparse_temps_path),
        ])
        assert result.returncode == 0, result.stderr
        sparse_temps_text = sparse_temps_path.read_text(encoding="utf-8")
        assert '<span class="card-label">Temp (degC)</span>' in sparse_temps_text
        assert "max across 2 sensor(s)" in sparse_temps_text
        assert "<td>Temp5 (degC)</td>" in sparse_temps_text
        assert "<td>Temp16 (degC)</td>" in sparse_temps_text
        assert "Temp1 (degC)" not in sparse_temps_text

        title_path = root / "escaped.html"
        result = run_report([
            str(summary_path),
            "--title", "<b>test & report</b>",
            "--out", str(title_path),
        ])
        assert result.returncode == 0, result.stderr
        escaped = title_path.read_text(encoding="utf-8")
        assert "&lt;b&gt;test &amp; report&lt;/b&gt;" in escaped
        assert "<b>test & report</b>" not in escaped

        summary_only = root / "summary-only.html"
        result = run_report([str(summary_path), "-o", str(summary_only)])
        assert result.returncode == 0, result.stderr
        summary_text = summary_only.read_text(encoding="utf-8")
        assert 'id="summary"' in summary_text
        assert 'id="cpu"' not in summary_text

        cpu_only = root / "cpu-only.html"
        result = run_report([
            str(cpu_path), "-c", "0", "-o", str(cpu_only),
        ])
        assert result.returncode == 0, result.stderr
        cpu_text = cpu_only.read_text(encoding="utf-8")
        assert 'id="cpu"' in cpu_text
        assert 'id="summary"' not in cpu_text
        assert ">CPU 0<" in cpu_text
        assert ">CPU 1<" not in cpu_text
        assert "Charts and table use the 1 selected CPU(s)" in cpu_text

        last_path = root / "last.html"
        result = run_report([
            str(summary_path), "--last", "2", "-o", str(last_path),
        ])
        assert result.returncode == 0, result.stderr
        last_text = last_path.read_text(encoding="utf-8")
        assert "<td>2</td>" in last_text
        assert "Last samples" in last_text

        minimal_summary = write_json(
            root / "minimal-summary.json",
            [{
                "schema_version": 9,
                "interval": 1,
                "timestamp": BASE + 1,
                "summary": {"freq": 2200.0, "busy_percent": 10.0},
            }],
        )
        minimal_path = root / "minimal.html"
        result = run_report([
            str(minimal_summary), "-o", str(minimal_path),
        ])
        assert result.returncode == 0, result.stderr
        minimal_text = minimal_path.read_text(encoding="utf-8")
        assert 'id="warnings"' in minimal_text
        assert (
            "Summary overview skipped unavailable field(s): "
            "Power, Temp, IPC."
        ) in minimal_text
        assert "Power1 (mW)" not in minimal_text

        legacy_mem_bw = write_json(
            root / "legacy-mem-bw.json",
            [{
                "schema_version": 9,
                "interval": 1,
                "timestamp": BASE + 1,
                "summary": {"freq": 2200.0, "mem_bw": 1234.5},
            }],
        )
        legacy_mem_bw_path = root / "legacy-mem-bw.html"
        result = run_report([
            str(legacy_mem_bw), "-o", str(legacy_mem_bw_path),
        ])
        assert result.returncode == 0, result.stderr
        legacy_mem_bw_text = legacy_mem_bw_path.read_text(encoding="utf-8")
        assert "Freq (MHz)" in legacy_mem_bw_text
        assert (
            "Summary overview skipped unavailable field(s): "
            "Power, Temp, IPC, Busy%."
        ) in legacy_mem_bw_text
        for token in ("MemBW", "mem_bw", "MiB/s"):
            assert token not in legacy_mem_bw_text, token

        probe_path = write_json(root / "probe.json", probe_payload())
        probe_report = root / "probe.html"
        result = run_report([
            str(summary_path), "--probe-json", str(probe_path),
            "-o", str(probe_report),
        ])
        assert result.returncode == 0, result.stderr
        probe_text = probe_report.read_text(encoding="utf-8")
        for phrase in (
            "arm-node-01", "Neoverse-V2", "6.8.0-test", "9.9.9",
            "2 socket(s)", "2 NUMA node(s)",
        ):
            assert phrase in probe_text, phrase
        assert "memory_bandwidth" not in probe_text
        assert "MemBW" not in probe_text
        assert "MiB/s" not in probe_text

        bundle = root / "evidence"
        bundle.mkdir()
        records = summary_samples(3)
        for record, cpu_record in zip(records, cpu_samples(3, 2)):
            record["cpus"] = cpu_record["cpus"]
        (bundle / "capture.ndjson").write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        write_json(bundle / "probe.json", probe_payload())
        (bundle / "version.txt").write_text(
            "armstat version 9.9.9\n", encoding="utf-8"
        )
        write_json(bundle / "fields.json", {})
        write_json(bundle / "manifest.json", {
            "manifest_schema_version": 1,
            "armstat_version": "9.9.9",
            "mode": "bundle",
            "status": "ok",
            "exit_code": 0,
            "created_at_unix": BASE,
            "created_at_utc": "2026-03-28T02:40:00Z",
            "command": [
                "armstat", "--bundle", "evidence", "--with-cpu",
                "-f", "ndjson",
            ],
            "capture": {
                "file": "capture.ndjson",
                "format": "ndjson",
                "schema_version": 9,
                "requested_intervals": 3,
                "emitted_intervals": 3,
                "complete": True,
                "interrupted_by": None,
            },
            "probe": {
                "file": "probe.json",
                "schema_version": 2,
                "status": "ok",
            },
            "fields": {
                "file": "fields.json",
                "list_schema_version": 2,
                "status": "ok",
            },
            "version_file": "version.txt",
            "diagnostics": "text",
        })
        bundle_report = root / "bundle-report.html"
        result = run_report([
            str(bundle), "-o", str(bundle_report),
        ])
        assert result.returncode == 0, result.stderr
        bundle_text = bundle_report.read_text(encoding="utf-8")
        for phrase in (
            "bundle evidence/",
            "arm-node-01",
            "Neoverse-V2",
            "9.9.9",
            "armstat --bundle evidence --with-cpu -f ndjson",
            "capture.ndjson",
            "id=\"summary\"",
            "id=\"cpu\"",
        ):
            assert phrase in bundle_text, phrase
        assert "memory_bandwidth" not in bundle_text
        assert "MemBW" not in bundle_text
        assert 'id="warnings"' not in bundle_text

        manifest_path = bundle / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["capture"]["complete"] = False
        manifest["capture"]["interrupted_by"] = "SIGINT"
        write_json(manifest_path, manifest)
        incomplete_report = root / "incomplete.html"
        result = run_report([
            str(bundle), "-o", str(incomplete_report),
        ])
        assert result.returncode == 0, result.stderr
        incomplete_text = incomplete_report.read_text(encoding="utf-8")
        assert "Bundle capture is marked incomplete." in incomplete_text
        assert "Bundle capture was interrupted by SIGINT." in incomplete_text

        text_bundle = root / "text-bundle"
        text_bundle.mkdir()
        (text_bundle / "capture.txt").write_text("text\n", encoding="utf-8")
        result = run_report([
            str(text_bundle), "-o", str(root / "text.html"),
        ])
        assert result.returncode != 0
        assert "text capture" in result.stderr

        result = run_report([
            str(summary_path), str(minimal_summary),
            "-o", str(root / "duplicate.html"),
        ])
        assert result.returncode != 0
        assert "comparison reports" in result.stderr

    print("plot report tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
