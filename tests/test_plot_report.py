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
        "uncore_frequency": {
            "supported": True,
            "device": "HISI04F1:00",
            "mhz": 1200.0,
            "candidate_count": 2,
            "candidates": ["HISI04F1:00", "HISI04F1:02"],
            "devices": [
                {"uid": "00", "device": "HISI04F1:00", "mhz": 1200.0},
                {"uid": "02", "device": "HISI04F1:02", "mhz": None},
            ],
        },
        "package_power": {
            "available": True,
            "mw": 1000,
            "source": "/sys/class/hwmon/hwmon0/power1_average",
            "candidate_count": 1,
            "candidates": ["/sys/class/hwmon/hwmon0/power1_average"],
            "meters": [{
                "index": 0,
                "label": "PSU A",
                "source": "/sys/class/hwmon/hwmon0/power1_average",
                "mw": 1000,
            }],
        },
        "temperature": {
            "policy": "sensors",
            "sensor_count": 1,
            "per_core_power": False,
            "sensors": [{
                "slot": 0,
                "label": "board",
                "source": "hwmon",
                "path": "/sys/class/hwmon/hwmon0/temp1_input",
                "value_mc": 45000,
            }],
        },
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
            "--cpu",
            "temperature slots",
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
            "<title>armstat-plot report</title>",
            '<p class="eyebrow">armstat-plot report</p>',
            "Summary overview",
            "Distributions",
            "Box plots show the median",
            "CPU overview",
            "CPU heatmap",
            "Heatmap shows",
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
            "The line chart shows the top 8 of 10 CPUs by max Busy%",
            "data:image/svg+xml;base64,",
        ):
            assert phrase in text, phrase
        assert text.count("data:image/svg+xml;base64,") == 4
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
        assert summary_text.count("data:image/svg+xml;base64,") == 2
        assert "Distributions" in summary_text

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
        assert cpu_text.count("data:image/svg+xml;base64,") == 2
        assert "CPU heatmap" in cpu_text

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
            "Uncore devices", "HISI04F1:00",
            "Power meters", "PSU A",
            "Temperature labels", "0:board",
            "Busy source effective", "procstat",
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
            "probe.json",
            "version.txt",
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

        # Bundle capture paths must stay inside the bundle and be regular
        # JSON/NDJSON/CSV files.
        outside = write_json(root / "outside.json", summary_samples(1))
        escape_bundle = root / "escape-bundle"
        escape_bundle.mkdir()
        write_json(escape_bundle / "manifest.json", {
            "manifest_schema_version": 1,
            "capture": {"file": "../outside.json"},
        })
        escape_html = root / "escape.html"
        result = run_report([
            str(escape_bundle), "-o", str(escape_html),
        ])
        assert result.returncode != 0
        assert "escapes the bundle" in result.stderr
        assert "Traceback" not in result.stderr
        assert not escape_html.exists()

        dot_bundle = root / "dot-bundle"
        dot_bundle.mkdir()
        write_json(dot_bundle / "manifest.json", {
            "manifest_schema_version": 1,
            "capture": {"file": "."},
        })
        result = run_report([
            str(dot_bundle), "-o", str(root / "dot.html"),
        ])
        assert result.returncode != 0
        assert "not a regular file" in result.stderr
        assert "Traceback" not in result.stderr

        absolute_bundle = root / "absolute-bundle"
        absolute_bundle.mkdir()
        write_json(absolute_bundle / "manifest.json", {
            "manifest_schema_version": 1,
            "capture": {"file": str(outside)},
        })
        result = run_report([
            str(absolute_bundle), "-o", str(root / "absolute.html"),
        ])
        assert result.returncode != 0
        assert "must be relative" in result.stderr
        assert "Traceback" not in result.stderr

        link_bundle = root / "link-bundle"
        link_bundle.mkdir()
        os.symlink(outside, link_bundle / "capture-link.json")
        write_json(link_bundle / "manifest.json", {
            "manifest_schema_version": 1,
            "capture": {"file": "capture-link.json"},
        })
        result = run_report([
            str(link_bundle), "-o", str(root / "link.html"),
        ])
        assert result.returncode != 0
        assert "escapes the bundle" in result.stderr
        assert "Traceback" not in result.stderr

        # Corrupt or non-UTF-8 inputs fail concisely, without tracebacks.
        bad_json = root / "bad.json"
        bad_json.write_text('[{"summary": {"freq": 1', encoding="utf-8")
        result = run_report([str(bad_json), "-o", str(root / "bad.html")])
        assert result.returncode != 0
        assert "Could not read" in result.stderr
        assert "Traceback" not in result.stderr

        bad_utf = root / "bad-utf.json"
        bad_utf.write_bytes(
            b'[{"schema_version": 9, "interval": 1, "timestamp": 1, '
            b'"summary": {"freq": 1}, "x": "\xff"}]'
        )
        result = run_report([str(bad_utf), "-o", str(root / "bad-utf.html")])
        assert result.returncode != 0
        assert "Could not read" in result.stderr
        assert "Traceback" not in result.stderr

        bad_manifest_bundle = root / "bad-manifest-bundle"
        bad_manifest_bundle.mkdir()
        (bad_manifest_bundle / "manifest.json").write_bytes(b'{"x": "\xff"}')
        (bad_manifest_bundle / "capture.json").write_text(
            json.dumps(summary_samples(1)), encoding="utf-8"
        )
        result = run_report([
            str(bad_manifest_bundle), "-o", str(root / "bad-manifest.html"),
        ])
        assert result.returncode != 0
        assert "Traceback" not in result.stderr

        bad_probe = root / "bad-probe.json"
        bad_probe.write_bytes(b'{"x": "\xff"}')
        result = run_report([
            str(summary_path), "--probe-json", str(bad_probe),
            "-o", str(root / "bad-probe.html"),
        ])
        assert result.returncode != 0
        assert "Traceback" not in result.stderr

        # Mixed per-sample scope is rejected instead of silently dropping a
        # section.
        mixed_summary = root / "mixed-summary.ndjson"
        first_both = summary_samples(1)[0]
        first_both["cpus"] = cpu_samples(1, 1)[0]["cpus"]
        cpu_only = cpu_samples(1, 1)[0]
        mixed_summary.write_text(
            json.dumps(first_both) + "\n" + json.dumps(cpu_only) + "\n",
            encoding="utf-8",
        )
        result = run_report([
            str(mixed_summary), "-o", str(root / "mixed-summary.html"),
        ])
        assert result.returncode != 0
        assert "does not contain a summary object" in result.stderr
        assert "Traceback" not in result.stderr
        assert not (root / "mixed-summary.html").exists()

        mixed_cpu = root / "mixed-cpu.ndjson"
        mixed_cpu.write_text(
            json.dumps(cpu_only) + "\n" + json.dumps(first_both) + "\n",
            encoding="utf-8",
        )
        result = run_report([
            str(mixed_cpu), "-o", str(root / "mixed-cpu.html"),
        ])
        assert result.returncode != 0
        assert "Traceback" not in result.stderr

        empty_cpus = root / "empty-cpus.ndjson"
        empty_record = summary_samples(1)[0]
        empty_record["interval"] = 2
        empty_record["timestamp"] = BASE + 2
        empty_record["timestamp_ns"] = (BASE + 2) * 1_000_000_000
        empty_record["cpus"] = []
        empty_cpus.write_text(
            json.dumps(first_both) + "\n" + json.dumps(empty_record) + "\n",
            encoding="utf-8",
        )
        result = run_report([
            str(empty_cpus), "-o", str(root / "empty-cpus.html"),
        ])
        assert result.returncode != 0
        assert "does not contain any CPU rows" in result.stderr
        assert "Traceback" not in result.stderr

        # Output may not overwrite any input or evidence source.
        summary_before = summary_path.read_text(encoding="utf-8")
        result = run_report([
            str(summary_path), "-o", str(summary_path),
        ])
        assert result.returncode != 0
        assert "Refusing to overwrite" in result.stderr
        assert summary_path.read_text(encoding="utf-8") == summary_before

        capture_before = (bundle / "capture.ndjson").read_text(encoding="utf-8")
        result = run_report([
            str(bundle), "-o", str(bundle / "capture.ndjson"),
        ])
        assert result.returncode != 0
        assert "Refusing to overwrite" in result.stderr
        assert (bundle / "capture.ndjson").read_text(
            encoding="utf-8"
        ) == capture_before

        # CPU overview fields are selected from the CPUs actually requested.
        partial_cpu = write_json(root / "partial-cpu.json", [{
            "schema_version": 9,
            "interval": 1,
            "timestamp": BASE + 1,
            "cpus": [
                {"cpu": 0, "package": 0, "core": 0, "node": 0,
                 "freq": 2000.0, "ipc": 1.0},
                {"cpu": 1, "package": 0, "core": 1, "node": 0,
                 "freq": None, "ipc": 2.0},
            ],
        }])
        partial_html = root / "partial-cpu.html"
        result = run_report([
            str(partial_cpu), "-c", "1", "-o", str(partial_html),
        ])
        assert result.returncode == 0, result.stderr
        partial_text = partial_html.read_text(encoding="utf-8")
        assert "CPU 1" in partial_text
        assert "IPC" in partial_text
        assert "Freq, Busy%" in partial_text

        sparse_freq = root / "sparse-freq.json"
        sparse_cpus = []
        for cpu in range(10):
            row = {
                "cpu": cpu,
                "package": cpu // 2,
                "core": cpu,
                "node": cpu // 4,
                "busy_percent": 10.0 + cpu,
            }
            if cpu < 2:
                row["freq"] = 2000.0 + cpu
            sparse_cpus.append(row)
        write_json(sparse_freq, [{
            "schema_version": 9,
            "interval": 1,
            "timestamp": BASE + 1,
            "cpus": sparse_cpus,
        }])
        sparse_freq_html = root / "sparse-freq.html"
        result = run_report([
            str(sparse_freq), "-o", str(sparse_freq_html),
        ])
        assert result.returncode == 0, result.stderr
        sparse_text = sparse_freq_html.read_text(encoding="utf-8")
        assert "CPU chart skipped field(s) with no numeric data" in sparse_text
        assert "Freq (MHz) avg</span>" not in sparse_text

        # A section without default overview fields is skipped with a
        # warning when another section is reportable.
        sysstat_summary = write_json(root / "sysstat-summary.json", [{
            "schema_version": 9,
            "interval": 1,
            "timestamp": BASE + 1,
            "summary": {
                "ctx_switches": 10,
                "interrupts": 20,
                "soft_interrupts": 30,
            },
        }])
        sysstat_cpu = write_json(root / "sysstat-cpu.json", cpu_samples(1, 1))
        combined_html = root / "sysstat-combined.html"
        result = run_report([
            str(sysstat_summary), str(sysstat_cpu),
            "-o", str(combined_html),
        ])
        assert result.returncode == 0, result.stderr
        combined_text = combined_html.read_text(encoding="utf-8")
        assert "Summary section skipped" in combined_text
        assert 'id="summary"' not in combined_text
        assert 'id="cpu"' in combined_text

        irq_cpu = write_json(root / "irq-cpu.json", [{
            "schema_version": 9,
            "interval": 1,
            "timestamp": BASE + 1,
            "cpus": [{
                "cpu": 0, "package": 0, "core": 0, "node": 0, "irq": 5,
            }],
        }])
        irq_combined_html = root / "irq-combined.html"
        result = run_report([
            str(summary_path), str(irq_cpu),
            "-o", str(irq_combined_html),
        ])
        assert result.returncode == 0, result.stderr
        irq_text = irq_combined_html.read_text(encoding="utf-8")
        assert "CPU section skipped" in irq_text
        assert 'id="summary"' in irq_text
        assert 'id="cpu"' not in irq_text

        result = run_report([
            str(sysstat_summary), "-o", str(root / "sysstat-only.html"),
        ])
        assert result.returncode != 0
        assert "default overview fields" in result.stderr
        assert "--preset" not in result.stderr
        assert "--y" not in result.stderr

        # A probe schema other than 2 is rejected.
        bad_version_probe = write_json(root / "bad-version-probe.json", {
            "probe_schema_version": 1,
        })
        result = run_report([
            str(summary_path), "--probe-json", str(bad_version_probe),
            "-o", str(root / "bad-version.html"),
        ])
        assert result.returncode != 0
        assert "unsupported probe_schema_version" in result.stderr

        # Running against "." inside a bundle writes the report next to the
        # bundle, not as "__report.html" inside it.
        cwd_bundle = root / "cwd-bundle"
        cwd_bundle.mkdir()
        write_json(cwd_bundle / "manifest.json", {
            "manifest_schema_version": 1,
            "capture": {"file": "capture.json"},
        })
        write_json(cwd_bundle / "capture.json", summary_samples(1))
        environment = os.environ.copy()
        environment["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "."],
            cwd=cwd_bundle,
            env=environment,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert (root / "cwd-bundle__report.html").exists()
        assert not (cwd_bundle / "__report.html").exists()

    print("plot report tests: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
