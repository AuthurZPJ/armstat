#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Minimal smoke tests for armstat plotting loaders.

These tests intentionally avoid matplotlib and only validate that current
machine-readable exports can be parsed by the helper scripts.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import math
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load module from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


plot_sum = load_module("plot_sum", SCRIPTS / "plot_sum.py")
plot_cpu = load_module("plot_cpu", SCRIPTS / "plot_cpu.py")
armstat_loader = sys.modules["armstat_loader"]
plot_utils = load_module("plot_utils", SCRIPTS / "plot_utils.py")
plot_render = sys.modules["plot_render"]
plot_core = sys.modules["plot_core"]


class PlotLoaderTests(unittest.TestCase):
    def test_ndjson_content_detection_and_projection_match_json(self):
        data = [{"schema_version": 9, "interval": index,
                 "summary": {"freq": index, "unused": 99},
                 "cpus": [{"cpu": cpu, "freq": index + cpu, "unused": 99}
                          for cpu in (0, 4)]}
                for index in range(1, 4)]
        with tempfile.TemporaryDirectory() as tmpdir:
            for suffix in ("ndjson", "jsonl", "json", "csv", "capture"):
                path = Path(tmpdir) / f"samples.{suffix}"
                # A complete final line without a newline is valid NDJSON.
                path.write_text("\n".join(json.dumps(item) for item in data), encoding="utf-8")
                with self.subTest(suffix=suffix):
                    summary = armstat_loader.load_summary_series(path, "2:2", fields=["freq"])
                    cpus = armstat_loader.load_cpu_series(path, "2:2", cpu_filter=[4], fields=["Freq"])
                    self.assertEqual(summary.x_values, [2])
                    self.assertEqual(summary.rows[0]["freq"], 2)
                    self.assertNotIn("unused", summary.rows[0])
                    self.assertEqual(cpus.samples, [{4: {"freq": 6}}])
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(len(armstat_loader.load_summary_series(path).rows), 3)

    def test_ndjson_strict_validation_covers_unselected_tail(self):
        first = '{"schema_version":9,"interval":1,"summary":{"freq":1},"cpus":[{"cpu":0,"freq":1}]}\n'
        bad = [
            "7", "[]", "", '{"schema_version":9,"interval":2,"summary":{"freq":1,"freq":2}}',
            '{"schema_version":9,"interval":2,"summary":{"freq":NaN}}',
            '{"schema_version":9,"interval":2,"summary":{"freq":Infinity}}',
            '{"schema_version":8,"interval":2,"summary":{}}',
            '{"schema_version":9,"interval":3,"summary":{}}',
            '{"schema_version":9,"interval":2}',
            '{"schema_version":9,"interval":2,"summary":{"freq":invalid}}',
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "bad.ndjson"
            for tail in bad:
                path.write_text(first + tail + "\n", encoding="utf-8")
                for recovery in (False, True):
                    with self.subTest(tail=tail, recovery=recovery), self.assertRaises(SystemExit):
                        armstat_loader.load_summary_series(path, "1:1", fields=["freq"],
                                                           recover_tail=recovery)
            for cpus in ('[7]', '[{"cpu":0},{"cpu":0}]', '[{"cpu":0.5}]', '[]'):
                path.write_text(first + '{"schema_version":9,"interval":2,"cpus":' + cpus + '}\n',
                                encoding="utf-8")
                with self.subTest(cpus=cpus), self.assertRaises(SystemExit):
                    armstat_loader.load_cpu_series(path, "1:1", cpu_filter=[0], fields=["freq"])

    def test_ndjson_streams_large_lines_without_whole_file_reads(self):
        padding = ('brackets ]},[ and quote " and unicode 汉字 ' * 5000)
        samples = [{"schema_version": 9, "interval": index,
                    "summary": {"freq": index, "padding": padding},
                    "cpus": [{"cpu": 0, "freq": index, "padding": padding}]}
                   for index in range(1, 4)]
        original_open = Path.open
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "stream.ndjson"
            path.write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in samples),
                            encoding="utf-8")

            class StreamReader:
                def __init__(self, handle):
                    self.handle = handle

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    self.handle.close()

                def read(self, size=-1):
                    if size <= 0:
                        raise AssertionError("unbounded NDJSON read")
                    return self.handle.read(size)

                def __iter__(self):
                    return iter(self.handle)

            with patch.object(Path, "open", lambda source, *args, **kwargs:
                              StreamReader(original_open(source, *args, **kwargs))), patch.object(
                Path, "read_text", side_effect=AssertionError("whole-file NDJSON read")
            ):
                summary = armstat_loader.load_summary_series(path, "2:2", fields=["freq"])
                cpus = armstat_loader.load_cpu_series(path, "2:2", cpu_filter=[0], fields=["freq"])
            self.assertEqual(summary.rows[0]["freq"], 2)
            self.assertNotIn("padding", summary.rows[0])
            self.assertEqual(cpus.samples, [{0: {"freq": 2}}])

    def test_ndjson_tail_recovery_accepts_only_incomplete_object_prefixes(self):
        first = '{"schema_version":9,"interval":1,"summary":{"freq":1},"cpus":[{"cpu":0,"freq":1}]}\n'
        final = json.dumps({"schema_version": 9, "interval": 2,
                            "summary": {"freq": -1.234e-123, "text": 'quote " \\ 汉字\n',
                                        "nested": [{"truth": True, "missing": None}]},
                            "cpus": [{"cpu": 0, "freq": 2}]}, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cut.jsonl"
            # Every byte boundary in a valid emitted record is a recovery candidate.
            raw_final = final.encode("utf-8")
            for end in range(1, len(raw_final)):
                path.write_bytes(first.encode("utf-8") + raw_final[:end])
                with self.subTest(end=end), patch.object(sys, "stderr", new_callable=io.StringIO) as stderr:
                    series = armstat_loader.load_summary_series(path, recover_tail=True)
                    self.assertEqual(len(series.rows), 1)
                    self.assertIn("discarded 1 incomplete NDJSON tail record", stderr.getvalue())
            path.write_text(first + final, encoding="utf-8")
            with patch.object(sys, "stderr", new_callable=io.StringIO) as stderr:
                self.assertEqual(len(armstat_loader.load_summary_series(path, recover_tail=True).rows), 2)
                self.assertEqual(stderr.getvalue(), "")
            path.write_text(first + '{"schema_version":9,"interval":2,"summary":', encoding="utf-8")
            with self.assertRaises(SystemExit):
                armstat_loader.load_summary_series(path)
            with patch.object(sys, "stderr", new_callable=io.StringIO):
                self.assertEqual(len(armstat_loader.load_cpu_series(path, recover_tail=True).samples), 1)

    def test_ndjson_recovery_does_not_hide_complete_or_earlier_damage(self):
        first = '{"schema_version":9,"interval":1,"summary":{"freq":1}}\n'
        bad = ['{"x":invalid', '{"x":01', '{"x":1eZ', '{"x":"bad\\q',
               '{"x":"bad\\uZZ', '{"x":1,"x":', '{"x":{"a":1,"a":',
               '{"x":NaN,', '{"x":Infinity,', '{"x":[1,]', '{"x":true trailing',
               '{"schema_version":9,"interval":2,"summary":{}} garbage',
               '{"schema_version":8,"interval":2,"summary":{}}',
               '{"schema_version":9,"interval":3,"summary":{}}']
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "bad.ndjson"
            for tail in bad:
                path.write_text(first + tail, encoding="utf-8")
                with self.subTest(tail=tail), self.assertRaises(SystemExit):
                    armstat_loader.load_summary_series(path, recover_tail=True)
            for content in (first + '{"x":\n', first + '{"x":\n' + first,
                            '[' + first.rstrip() + ',{"x":'):
                path.write_text(content, encoding="utf-8")
                with self.subTest(content=content), self.assertRaises(SystemExit):
                    armstat_loader.load_summary_series(path, recover_tail=True)
            path.write_bytes(first.encode("utf-8") + b'{"x":"\xff')
            with self.assertRaises(SystemExit):
                armstat_loader.load_summary_series(path, recover_tail=True)

    def test_ndjson_plot_cli_exposes_recovery_and_warning(self):
        first = '{"schema_version":9,"interval":1,"summary":{"freq":1},"cpus":[{"cpu":0,"freq":1}]}\n'
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cut.ndjson"
            path.write_text(first + '{"schema_version":9,"interval":2,"summary":', encoding="utf-8")
            for script in ("plot_sum.py", "plot_cpu.py"):
                command = [sys.executable, str(SCRIPTS / script), str(path), "--list-fields"]
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                result = subprocess.run(command + ["--recover-tail"], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("freq", result.stdout)
                self.assertIn("discarded 1 incomplete NDJSON tail record", result.stderr)

    def test_json_and_ndjson_overflow_numbers_preserve_gap_semantics(self):
        samples = ['{"schema_version":9,"interval":1,"summary":{"freq":1e400},'
                   '"cpus":[{"cpu":0,"freq":-1e400}]}',
                   '{"schema_version":9,"interval":2,"summary":{"freq":2},'
                   '"cpus":[{"cpu":0,"freq":3}]}']
        with tempfile.TemporaryDirectory() as tmpdir:
            for suffix in ("json", "ndjson"):
                path = Path(tmpdir) / f"overflow.{suffix}"
                path.write_text("[" + ",".join(samples) + "]" if suffix == "json" else "\n".join(samples),
                                encoding="utf-8")
                summary = armstat_loader.load_summary_series(path)
                cpus = armstat_loader.load_cpu_series(path)
                with self.subTest(suffix=suffix):
                    self.assertEqual(summary.numeric_fields, ["freq"])
                    self.assertEqual(cpus.numeric_fields, ["freq"])
                    self.assertTrue(math.isnan(plot_sum.extract_series(summary.rows, "freq")[0]))
                    self.assertTrue(math.isnan(plot_cpu.extract_series(cpus.samples, 0, "freq")[0]))
                    self.assertEqual(summary.rows[1]["freq"], 2)
                    self.assertEqual(cpus.samples[1][0]["freq"], 3)
            path.write_text(samples[0] + '\n{"summary":{"freq":1e400,"text":"cut', encoding="utf-8")
            with patch.object(sys, "stderr", new_callable=io.StringIO):
                self.assertEqual(len(armstat_loader.load_summary_series(path, recover_tail=True).rows), 1)

    def test_json_streaming_handles_chunk_boundaries_without_whole_file_read(self):
        padding = ('brackets ]},[ and quote " and backslash \\ ' * 4000) + "汉字"
        data = [
            {"schema_version": 9, "interval": index,
             "summary": {"freq": index, "nested": {"padding": padding}},
             "cpus": [{"cpu": 0, "freq": index, "padding": padding}]}
            for index in range(1, 4)
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "chunks.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            reads = []
            original_open = Path.open

            class BoundedReader:
                def __init__(self, handle):
                    self.handle = handle

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    self.handle.close()

                def read(self, size=-1):
                    reads.append(size)
                    if size <= 0:
                        raise AssertionError("unbounded JSON read")
                    return self.handle.read(size)

            def open_bounded(source, *args, **kwargs):
                handle = original_open(source, *args, **kwargs)
                return BoundedReader(handle) if source == path else handle

            with patch.object(Path, "open", open_bounded), patch.object(
                Path, "read_text", side_effect=AssertionError("whole-file JSON read")
            ):
                summary = plot_sum.load_summary_series(path, "2:2", fields=["freq"])
                cpus = plot_cpu.load_cpu_series(path, "2:2", cpu_filter=[0], fields=["freq"])

        self.assertGreater(len(reads), 4)
        self.assertEqual(reads[0], 64 * 1024)
        self.assertLess(max(reads), len(json.dumps(data, ensure_ascii=False)) // 2)
        self.assertEqual(summary.x_values, [2])
        self.assertEqual(summary.rows[0]["freq"], 2)
        self.assertNotIn("nested.padding", summary.rows[0])
        self.assertEqual(cpus.samples, [{0: {"freq": 2}}])

    def test_incremental_json_matches_decoder_across_literal_and_escape_boundaries(self):
        data = [{"schema_version": 9, "interval": index, "summary": {
            "freq": 1.234e123, "signed": -1.234e-123, "fraction": 1.234,
            "truth": True, "false": False, "missing": None,
            '[]"\\key': [{}, [], 'quote " and backslash \\ and unicode 汉字', '\n\t\u1234'],
        }} for index in range(1, 4)]
        original_open = Path.open
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "boundaries.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            for limit in range(1, 65):
                class ShortReader:
                    def __enter__(self):
                        self.handle = original_open(path, "r", encoding="utf-8")
                        return self

                    def __exit__(self, *args):
                        self.handle.close()

                    def read(self, size):
                        return self.handle.read(min(size, limit))

                with self.subTest(chunk=limit), patch.object(
                    Path, "open", lambda *args, **kwargs: ShortReader()
                ):
                    self.assertEqual(list(armstat_loader.iter_json_samples(path)), data)

    def test_json_projection_still_rejects_damage_outside_selected_window(self):
        first = '{"schema_version":9,"interval":1,"summary":{"freq":1}}'
        padding = json.dumps('escaped " \\ ],{} ' * 7000)
        bad_samples = [
            '7',
            '{"schema_version":8,"interval":2,"summary":{}}',
            '{"schema_version":9,"interval":3,"summary":{}}',
            '{"schema_version":9,"interval":2,"cpus":[]}',
            '{"schema_version":9,"interval":2,"summary":{"freq":NaN}}',
            '{"schema_version":9,"interval":2,"summary":{"padding":' + padding +
            ',"freq":1,"freq":2}}',
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "bad.json"
            for second in bad_samples:
                with self.subTest(second=second[:70]):
                    path.write_text(f"[{first},{second}]", encoding="utf-8")
                    with self.assertRaises(SystemExit):
                        plot_sum.load_summary_series(path, "1:1", fields=["freq"])
            for tail in (",]", "] trailing", "][]", "", ","):
                with self.subTest(tail=tail):
                    path.write_text("[" + first + tail, encoding="utf-8")
                    with self.assertRaises(SystemExit):
                        plot_sum.load_summary_series(path, "1:1", fields=["freq"])

    def test_cpu_projection_does_not_hide_invalid_or_duplicate_cpu_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            for suffix in ("json", "csv"):
                path = Path(tmpdir) / f"cpus.{suffix}"
                for bad_id in (-1, 1.5, 1):
                    with self.subTest(suffix=suffix, cpu=bad_id):
                        if suffix == "json":
                            path.write_text(json.dumps([
                                {"schema_version": 9, "interval": 1,
                                 "cpus": [{"cpu": 0, "freq": 100}]},
                                {"schema_version": 9, "interval": 2,
                                 "cpus": [{"cpu": 1, "freq": 200},
                                          {"cpu": bad_id, "freq": 300}]},
                            ]), encoding="utf-8")
                        else:
                            path.write_text(
                                "schema_version,interval,CPU,freq\n"
                                "9,1,0,100\n9,2,1,200\n" + f"9,2,{bad_id},300\n",
                                encoding="utf-8",
                            )
                        with self.assertRaises(SystemExit):
                            plot_cpu.load_cpu_series(path, "1:1", cpu_filter=[0], fields=["freq"])

    def test_csv_projection_checks_schema_and_interval_after_selected_window(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "records.csv"
            for loader, header, first, bad_rows in (
                (plot_sum.load_summary_series, "schema_version,interval,Scope,freq\n",
                 "9,1,SUM,100\n", ("8,2,SUM,200\n", "9,3,SUM,200\n", "9,2,SUM\n")),
                (plot_cpu.load_cpu_series, "schema_version,interval,CPU,freq\n",
                 "9,1,0,100\n", ("8,2,1,200\n", "9,3,1,200\n", "9,2,1\n")),
            ):
                for bad in bad_rows:
                    with self.subTest(loader=loader.__name__, bad=bad):
                        path.write_text(header + first + bad, encoding="utf-8")
                        with self.assertRaises(SystemExit):
                            loader(path, "1:1", fields=["freq"])

    def test_streaming_ranges_preserve_bounds_and_original_sample_indices(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            for suffix in ("json", "csv"):
                path = Path(tmpdir) / f"records.{suffix}"
                if suffix == "json":
                    path.write_text(json.dumps([
                        {"schema_version": 9, "interval": index,
                         "summary": {"freq": index}, "cpus": [{"cpu": 0, "freq": index}]}
                        for index in range(1, 4)
                    ]), encoding="utf-8")
                else:
                    path.write_text(
                        "schema_version,interval,Scope,CPU,Package,summary.freq,cpu.freq\n" +
                        "".join(f"9,{i},SUM,,,{i},\n9,{i},CPU,0,,,{i}\n" for i in range(1, 4)),
                        encoding="utf-8",
                    )
                for expr, expected in (("2:", [2, 3]), (":2", [1, 2]), ("2-9", [2, 3])):
                    with self.subTest(suffix=suffix, expr=expr):
                        self.assertEqual(plot_sum.load_summary_series(path, expr).x_values, expected)
                        self.assertEqual(plot_cpu.load_cpu_series(path, expr).x_values, expected)
                for loader in (plot_sum.load_summary_series, plot_cpu.load_cpu_series):
                    with self.assertRaisesRegex(SystemExit, "contains only 3 samples"):
                        loader(path, "4:9")
                    for expr in ("0:2", "3:2", "x:2", "2"):
                        with self.subTest(suffix=suffix, expr=expr), self.assertRaises(SystemExit):
                            loader(path, expr)

    def test_cpu_and_field_projection_preserves_aliases_and_scope(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            for suffix in ("json", "csv"):
                path = Path(tmpdir) / f"records.{suffix}"
                if suffix == "json":
                    path.write_text(json.dumps([{
                        "schema_version": 9, "interval": 1,
                        "summary": {"freq": 99, "power00": 1000},
                        "cpus": [{"cpu": 0, "freq": 100, "package": 0,
                                  "idle_percent": 90.0,
                                  "pmu": {"cycles": 10, "instructions": 20}},
                                 {"cpu": 1, "freq": 200, "package": 1,
                                  "idle_percent": 80.0,
                                  "pmu": {"cycles": 30, "instructions": 40}}],
                    }]), encoding="utf-8")
                else:
                    path.write_text(
                        "schema_version,interval,Scope,CPU,Package,summary.freq,summary.power00,"
                        "cpu.freq,cpu.package,cpu.idle_percent,cpu.pmu.cycles,cpu.pmu.instructions\n"
                        "9,1,SUM,,,99,1000,,,,,\n"
                        "9,1,CPU,0,,,,100,0,90.0,10,20\n"
                        "9,1,CPU,1,,,,200,1,80.0,30,40\n", encoding="utf-8",
                    )
                summary = plot_sum.load_summary_series(path, fields=["summary_freq_mhz"])
                cpus = plot_cpu.load_cpu_series(path, cpu_filter=[1], fields=["Freq", "cycles"])
                self.assertEqual(summary.numeric_fields, ["freq"])
                self.assertEqual(cpus.cpu_ids, [1])
                self.assertEqual(cpus.numeric_fields, ["freq", "pmu.cycles"])
                self.assertEqual(set(cpus.samples[0][1]), {"freq", "pmu.cycles"})
                self.assertEqual(plot_cpu.extract_series(cpus.samples, 1, "freq"), [200])

    def test_unmatched_cpu_filter_is_reported_before_missing_projected_fields(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            for suffix in ("json", "csv"):
                path = Path(tmpdir) / f"cpus.{suffix}"
                if suffix == "json":
                    path.write_text(json.dumps([{
                        "schema_version": 9, "interval": 1,
                        "cpus": [{"cpu": 0, "freq": 2200}],
                    }]), encoding="utf-8")
                else:
                    path.write_text("schema_version,interval,CPU,freq\n9,1,0,2200\n",
                                    encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, str(SCRIPTS / "plot_cpu.py"), str(path),
                     "--y", "freq", "--cpu", "99"],
                    text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn("CPU filter does not match any CPU", result.stderr)
                self.assertNotIn("Unknown field", result.stderr)

    def test_rolling_smoothing_preserves_window_gaps_and_has_linear_scan_work(self):
        import plot_utils

        values = [math.nan if i % 23 == 0 else math.inf if i % 29 == 0 else (i % 11 - 5) * 0.7
                  for i in range(2500)]
        for window in (1, 2, 17, 2048, 3000):
            calls = 0
            original_finite = math.isfinite

            def counted_finite(value):
                nonlocal calls
                calls += 1
                return original_finite(value)

            with patch.object(plot_utils.math, "isfinite", counted_finite):
                actual = plot_sum.smooth_series(values, window)
            self.assertLess(calls, 9 * len(values))
            for index, value in enumerate(values):
                if not math.isfinite(value):
                    self.assertTrue(math.isnan(actual[index]))
                    continue
                bucket = [v for v in values[max(0, index - window + 1):index + 1]
                          if math.isfinite(v)]
                self.assertAlmostEqual(actual[index], sum(bucket) / len(bucket), places=10)

        overflow = plot_sum.smooth_series([1e308, 1e308, 3.0, 4.0], 2)
        self.assertEqual(overflow[1], 1e308)
        self.assertEqual(overflow[-1], 3.5)
        three = plot_sum.smooth_series([1e308, 1e308, 1.0], 3)[-1]
        self.assertTrue(math.isfinite(three))
        self.assertAlmostEqual(three / 1e308, 2 / 3)
        cancelled = plot_sum.smooth_series([1e308, 1e308, -1e308, -1e308, 3.0, 4.0], 2)
        self.assertEqual(cancelled, [1e308, 1e308, 0.0, -1e308, -5e307, 3.5])
        self.assertEqual(plot_sum.smooth_series([1e100, 1.0, 2.0], 2)[-1], 1.5)

    def test_render_downsampling_keeps_extrema_and_missing_interval_boundaries(self):
        import plot_utils

        x_values = list(range(10000))
        values = [0.0] * len(x_values)
        peaks = [index + offset for index in range(0, 10000, 2000) for offset in (123, 999)]
        for index, point in enumerate(peaks):
            values[point] = 100.0 + index if index % 2 == 0 else -100.0 - index
        for index in range(4500, 4550):
            values[index] = math.nan
        reduced_x, reduced_y = plot_utils.downsample_series(x_values, values, max_points=20)
        self.assertLessEqual(len(reduced_x), 24)
        self.assertEqual(reduced_x[0], 0)
        self.assertEqual(reduced_x[-1], 9999)
        self.assertTrue(set(peaks).issubset(reduced_x))
        for point in (4499, 4500, 4549, 4550):
            self.assertIn(point, reduced_x)
        self.assertTrue(math.isnan(reduced_y[reduced_x.index(4500)]))
        self.assertEqual(list(reduced_x), sorted(set(reduced_x)))
        short_x = [1, 2]
        short_y = [1.0, math.nan]
        self.assertIs(plot_utils.downsample_series(short_x, short_y)[0], short_x)

    def test_nanosecond_timestamp_offset_is_preserved(self):
        for fraction in ("", ".1", ".123", ".123456", ".123456789"):
            for offset, seconds in (
                ("+08:00", 28800), ("+0800", 28800),
                ("-03:30", -12600), ("-0330", -12600), ("Z", 0),
            ):
                with self.subTest(fraction=fraction, offset=offset):
                    zone = armstat_loader.parse_timestamp_timezone(
                        f"2026-03-28T12:00:00{fraction}{offset}"
                    )
                    self.assertEqual(zone.utcoffset(None).total_seconds(), seconds)

    def test_oversized_json_integers_become_gaps(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "oversized.json"
            path.write_text(json.dumps([
                {"schema_version": 9, "interval": 1,
                 "summary": {"power00": 10 ** 400}},
                {"schema_version": 9, "interval": 2,
                 "summary": {"power00": 1000}},
            ]), encoding="utf-8")
            series = armstat_loader.load_summary_series(path)
            values = plot_sum.extract_series(series.rows, "power00")
            self.assertTrue(math.isnan(values[0]))
            self.assertEqual(values[1], 1000)

    def test_plot_parent_failure_has_clean_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            parent = Path(tmpdir) / "not-a-directory"
            parent.write_text("keep me", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "Could not write plot"):
                plot_sum.save_figure(None, parent / "plot.png")
            self.assertEqual(parent.read_text(encoding="utf-8"), "keep me")

    def test_field_units_cover_power_and_lpi_usage(self):
        for index in range(6):
            field = f"power{index:02d}"
            with self.subTest(field=field):
                self.assertEqual(plot_sum.field_axis_label([field]),
                                 f"{field} (mW)")
                self.assertEqual(plot_core.field_unit(field), "mW")
                self.assertEqual(
                    plot_core.field_display_label(field),
                    f"Power{index + 1}",
                )
        self.assertEqual(
            plot_sum.field_axis_label(
                ["power00", "power01"], raw_labels=False
            ),
            "Power1, Power2 (mW)",
        )
        self.assertEqual(
            plot_core.field_unit("power"), "mW"
        )
        self.assertEqual(plot_core.field_display_label("power"), "Power")
        self.assertEqual(
            plot_cpu.field_axis_label(["lpi0_usage"]), "lpi0_usage (/s)"
        )
        self.assertEqual(
            plot_sum.field_axis_label(["unknown", "power00"]),
            "unknown, power00 (mW)",
        )

    def test_p1_busy_bounds_and_cpu_irq_units_and_aliases(self):
        self.assertEqual(
            plot_sum.field_axis_label(["total_busy_percent"]),
            "total_busy_percent (%)",
        )
        self.assertEqual(
            plot_sum.field_axis_label(["any_busy_min_percent"]),
            "any_busy_min_percent (%)",
        )
        self.assertEqual(
            plot_sum.field_axis_label(["any_busy_max_percent"]),
            "any_busy_max_percent (%)",
        )
        self.assertEqual(
            plot_cpu.field_list_label("irq"), "irq [count/interval]"
        )
        self.assertEqual(
            armstat_loader.resolve_field_name(
                "totlbusy", ["total_busy_percent"]
            ),
            "total_busy_percent",
        )
        self.assertEqual(
            armstat_loader.resolve_field_name(
                "total_busy_percent", ["total_busy_percent"]
            ),
            "total_busy_percent",
        )
        self.assertEqual(
            armstat_loader.resolve_field_name(
                "anybusymin", ["any_busy_min_percent"]
            ),
            "any_busy_min_percent",
        )
        self.assertEqual(
            armstat_loader.resolve_field_name(
                "anybusymax", ["any_busy_max_percent"]
            ),
            "any_busy_max_percent",
        )
        self.assertEqual(
            armstat_loader.resolve_field_name("cpu_irq", ["irq"]), "irq"
        )
        self.assertEqual(
            armstat_loader.resolve_field_name("irq", ["irq"]), "irq"
        )
        self.assertEqual(
            armstat_loader.resolve_field_name("irqs", ["interrupts"]),
            "interrupts",
        )
        with self.assertRaises(SystemExit):
            armstat_loader.resolve_field_name(
                "irq", ["interrupts", "ctx_switches"]
            )

        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "total_busy_percent": 120.0,
                    "any_busy_min_percent": 60.0,
                    "any_busy_max_percent": 100.0,
                },
                "cpus": [{"cpu": 0, "irq": 42}],
            }
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            summary_path = Path(tmpdir) / "summary.json"
            summary_path.write_text(json.dumps(data), encoding="utf-8")
            summary = plot_sum.load_summary_series(summary_path)
            cpu_path = Path(tmpdir) / "cpus.json"
            cpu_path.write_text(json.dumps(data), encoding="utf-8")
            cpus = plot_cpu.load_cpu_series(cpu_path)

        self.assertIn("total_busy_percent", summary.numeric_fields)
        self.assertIn("any_busy_min_percent", summary.numeric_fields)
        self.assertIn("any_busy_max_percent", summary.numeric_fields)
        self.assertEqual(
            plot_sum.resolve_field_name(
                "totlbusy", summary.numeric_fields
            ),
            "total_busy_percent",
        )
        self.assertIn("irq", cpus.numeric_fields)
        self.assertEqual(
            plot_cpu.resolve_field_name("cpu_irq", cpus.numeric_fields),
            "irq",
        )

    def test_smoothing_preserves_missing_sample_gaps(self):
        values = plot_sum.smooth_series([10.0, 20.0, math.nan, 40.0], 3)

        self.assertEqual(values[:2], [10.0, 15.0])
        self.assertTrue(math.isnan(values[2]))
        self.assertEqual(values[3], 30.0)

    def test_failed_plot_write_preserves_existing_destination(self):
        class FailingFigure:
            def savefig(self, path, **_kwargs):
                Path(path).write_bytes(b"partial")
                raise RuntimeError("render failed")

        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "plot.png"
            output.write_bytes(b"previous complete image")

            with self.assertRaisesRegex(SystemExit, "Could not write plot"):
                plot_sum.save_figure(FailingFigure(), output)

            self.assertEqual(output.read_bytes(), b"previous complete image")
            self.assertEqual(list(output.parent.glob(".plot.*.png")), [])

    def test_atomic_plot_write_preserves_destination_permissions(self):
        class SuccessfulFigure:
            def savefig(self, path, **_kwargs):
                Path(path).write_bytes(b"complete image")

        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "plot.png"
            output.write_bytes(b"previous image")
            os.chmod(output, 0o640)

            plot_sum.save_figure(SuccessfulFigure(), output)

            self.assertEqual(output.read_bytes(), b"complete image")
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o640)

            new_output = Path(tmpdir) / "new-plot.png"
            previous_umask = os.umask(0o027)
            try:
                plot_sum.save_figure(SuccessfulFigure(), new_output)
            finally:
                os.umask(previous_umask)

            self.assertEqual(stat.S_IMODE(new_output.stat().st_mode), 0o640)

    def test_non_finite_values_are_not_exposed_as_fields(self):
        fields = armstat_loader.collect_numeric_fields([
            {"power00": float("inf"), "temp0": 45.0}
        ])

        self.assertNotIn("power00", fields)
        self.assertIn("temp0", fields)

    def test_non_finite_values_become_plot_gaps(self):
        rows = [
            {"power00": 10.0},
            {"power00": float("inf")},
            {"power00": "-inf"},
            {"power00": 40.0},
        ]

        values = plot_sum.extract_series(rows, "power00")
        smoothed = plot_sum.smooth_series(values, 2)

        self.assertEqual(values[0], 10.0)
        self.assertTrue(math.isnan(values[1]))
        self.assertTrue(math.isnan(values[2]))
        self.assertEqual(values[3], 40.0)
        self.assertEqual(smoothed[0], 10.0)
        self.assertTrue(math.isnan(smoothed[1]))
        self.assertTrue(math.isnan(smoothed[2]))
        self.assertEqual(smoothed[3], 40.0)

    def test_non_finite_topology_values_are_not_used_as_groups(self):
        series = plot_cpu.CpuSeriesData(
            x_values=[1, 2],
            x_label="sample",
            samples=[
                {0: {"node": float("inf"), "freq": 2000.0}},
                {0: {"node": 1, "freq": 2100.0}},
            ],
            cpu_ids=[0],
            numeric_fields=["freq", "node"],
        )

        groups, group_label = plot_cpu.build_cpu_groups(series, [0], "node")

        self.assertEqual(group_label, "node")
        self.assertEqual(groups, {1: [0]})

    def test_partial_timestamps_fall_back_to_one_sample_axis(self):
        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "timestamp": 1774665600,
                "summary": {"freq": 2100.0},
            },
            {
                "schema_version": 9,
                "interval": 2,
                "timestamp": None,
                "summary": {"freq": 2200.0},
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path)

        self.assertEqual(series.x_label, "sample")
        self.assertEqual(series.x_values, [1, 2])

    def test_missing_and_malformed_inputs_fail_cleanly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "missing.json"
            malformed = Path(tmpdir) / "malformed.json"
            malformed.write_text("[{", encoding="utf-8")

            with self.assertRaisesRegex(SystemExit, "Could not read"):
                plot_sum.load_summary_series(missing)
            with self.assertRaisesRegex(SystemExit, "Could not read"):
                plot_sum.load_summary_series(malformed)

    def test_fractional_cpu_ids_are_rejected(self):
        data = [{
            "schema_version": 9,
            "interval": 1,
            "cpus": [{"cpu": 0.5, "freq": 2200.0}],
        }]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cpus.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "invalid CPU ID"):
                plot_cpu.load_cpu_series(path)

    def test_duplicate_cpu_ids_are_rejected(self):
        json_data = [{
            "schema_version": 9,
            "interval": 1,
            "cpus": [
                {"cpu": 4, "freq": 2100.0},
                {"cpu": 4, "freq": 2200.0},
            ],
        }]
        csv_data = (
            "schema_version,interval,timestamp,CPU,freq\n"
            "9,1,1774665600,4,2100\n"
            "9,1,1774665600,4,2200\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "duplicate.json"
            csv_path = Path(tmpdir) / "duplicate.csv"
            json_path.write_text(json.dumps(json_data), encoding="utf-8")
            csv_path.write_text(csv_data, encoding="utf-8")

            with self.assertRaisesRegex(SystemExit, "duplicate CPU ID 4"):
                plot_cpu.load_cpu_series(json_path)
            with self.assertRaisesRegex(SystemExit, "duplicate CPU ID 4"):
                plot_cpu.load_cpu_series(csv_path)

    def test_malformed_csv_structure_is_rejected_cleanly(self):
        malformed_inputs = {
            "duplicate column": (
                "schema_version,interval,Scope,freq,freq\n"
                "9,1,SUM,2100,2200\n",
                "duplicate summary CSV columns: freq",
            ),
            "extra cell": (
                "schema_version,interval,Scope,freq\n"
                "9,1,SUM,2100,unexpected\n",
                "contains more cells than its CSV header",
            ),
            "missing cell": (
                "schema_version,interval,Scope,freq\n"
                "9,1,SUM\n",
                "contains fewer cells than its CSV header",
            ),
        }

        for name, (content, message) in malformed_inputs.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                path = Path(tmpdir) / "summary.csv"
                path.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, message):
                    plot_sum.load_summary_series(path)

    def test_csv_range_still_rejects_damage_outside_selected_window(self):
        content = (
            "schema_version,interval,Scope,freq\n"
            "9,1,SUM,2100\n"
            "9,2,SUM\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.csv"
            path.write_text(content, encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "contains fewer cells"):
                plot_sum.load_summary_series(path, "1:1")

    def test_noncontiguous_intervals_are_rejected(self):
        json_data = [
            {"schema_version": 9, "interval": 1, "summary": {"freq": 2100}},
            {"schema_version": 9, "interval": 3, "summary": {"freq": 2200}},
        ]
        csv_data = (
            "schema_version,interval,Scope,freq\n"
            "9,1,SUM,2100\n"
            "9,3,SUM,2200\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "summary.json"
            csv_path = Path(tmpdir) / "summary.csv"
            json_path.write_text(json.dumps(json_data), encoding="utf-8")
            csv_path.write_text(csv_data, encoding="utf-8")

            with self.assertRaisesRegex(SystemExit, "expected 2"):
                plot_sum.load_summary_series(json_path)
            with self.assertRaisesRegex(SystemExit, "expected 2"):
                plot_sum.load_summary_series(csv_path)

    def test_malformed_json_structure_is_rejected_cleanly(self):
        malformed_inputs = {
            "non-object sample": (
                '[{"schema_version": 9, "interval": 1, '
                '"summary": {"freq": 2100}}, 7]',
                plot_sum.load_summary_series,
                "sample 2 is not a JSON object",
            ),
            "missing summary": (
                '[{"schema_version": 9, "interval": 1, "cpus": []}]',
                plot_sum.load_summary_series,
                "does not contain a summary object",
            ),
            "missing cpus": (
                '[{"schema_version": 9, "interval": 1, "summary": {}}]',
                plot_cpu.load_cpu_series,
                "does not contain a cpus array",
            ),
            "non-object CPU row": (
                '[{"schema_version": 9, "interval": 1, "cpus": [4]}]',
                plot_cpu.load_cpu_series,
                "CPU entry 1 is not a JSON object",
            ),
            "empty CPU rows": (
                '[{"schema_version": 9, "interval": 1, "cpus": []}]',
                plot_cpu.load_cpu_series,
                "does not contain any CPU rows",
            ),
            "duplicate JSON key": (
                '[{"schema_version": 9, "summary": '
                '{"freq": 2100, "freq": 2200}}]',
                plot_sum.load_summary_series,
                "duplicate JSON key 'freq'",
            ),
            "non-standard JSON number": (
                '[{"schema_version": 9, "summary": {"freq": NaN}}]',
                plot_sum.load_summary_series,
                "non-standard JSON constant 'NaN'",
            ),
        }

        for name, (content, loader, message) in malformed_inputs.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                path = Path(tmpdir) / "input.json"
                path.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, message):
                    loader(path)

    def test_lpi_values_above_100_survive_json_and_csv(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "lpi.json"
            csv_path = Path(tmpdir) / "lpi.csv"
            json_path.write_text(json.dumps([{
                "schema_version": 9, "interval": 1,
                "summary": {"idle_percent": 80, "lpi0": 125},
                "cpus": [{"cpu": 0, "lpi0": 200}],
            }]), encoding="utf-8")
            csv_path.write_text(
                "schema_version,interval,Scope,CPU,Package,summary.lpi0,cpu.lpi0\n"
                "9,1,SUM,,,125,\n"
                "9,1,CPU,0,,,200\n", encoding="utf-8",
            )
            for path in (json_path, csv_path):
                summary = plot_sum.load_summary_series(path)
                cpus = plot_cpu.load_cpu_series(path)
                self.assertEqual(plot_sum.extract_series(summary.rows, "lpi0"), [125])
                self.assertEqual(float(cpus.samples[0][0]["lpi0"]), 200)

    def test_old_residual_lpi_schema_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "old.json"
            csv_path = Path(tmpdir) / "old.csv"
            json_path.write_text(json.dumps([{
                "schema_version": 8, "interval": 1,
                "summary": {"lpi0": 80},
                "cpus": [{"cpu": 0, "lpi0": 80}],
            }]), encoding="utf-8")
            csv_path.write_text(
                "schema_version,interval,Scope,CPU,Package,summary.lpi0,cpu.lpi0\n"
                "8,1,SUM,,,80,\n"
                "8,1,CPU,0,,,80\n", encoding="utf-8",
            )
            for path in (json_path, csv_path):
                for loader in (plot_sum.load_summary_series,
                               plot_cpu.load_cpu_series):
                    with self.assertRaisesRegex(SystemExit, "schema_version=8"):
                        loader(path)

    def test_schema_version_is_required_and_integral(self):
        invalid_versions = (None, 8.9, "8.5", float("inf"))

        for version in invalid_versions:
            item = {
                "interval": 1,
                "timestamp": 1774665600,
                "summary": {"freq": 2200.0},
            }
            if version is not None:
                item["schema_version"] = version

            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmpdir:
                path = Path(tmpdir) / "summary.json"
                path.write_text(json.dumps([item]), encoding="utf-8")
                with self.assertRaises(SystemExit):
                    plot_sum.load_summary_series(path)

    def test_csv_schema_version_is_required(self):
        content = (
            "schema_version,interval,timestamp,timestamp_iso,Scope,freq\n"
            ",1,1774665600,2026-03-28T10:40:00+0800,SUM,2200\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.csv"
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(SystemExit):
                plot_sum.load_summary_series(path)

    def test_legacy_summary_csv_layout_is_rejected(self):
        content = (
            "schema_version,interval,timestamp,timestamp_iso,SUM,freq\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,2200\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.csv"
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(SystemExit):
                plot_sum.load_summary_series(path)

    def test_summary_json_loader_accepts_schema_version(self):
        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "duration_us": 1000123,
                "timestamp": 1774665600,
                "timestamp_ns": 1774665600123456789,
                "summary": {
                    "freq": 2200.0,
                    "uncore00": 1600.0,
                    "uncore01": 1700.0,
                    "busy_percent": 1.0,
                    "temp0": 45.0,
                },
            }
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path)

        self.assertEqual(series.x_label, "time (UTC)")
        self.assertIn("freq", series.numeric_fields)
        self.assertIn("uncore00", series.numeric_fields)
        self.assertIn("uncore01", series.numeric_fields)
        self.assertNotIn("uncore_freq", series.numeric_fields)
        self.assertNotIn("duration_us", series.numeric_fields)
        self.assertEqual(len(series.rows), 1)
        self.assertEqual(series.x_values[0].microsecond, 123457)
        self.assertEqual(
            plot_sum.resolve_field_name("freq", series.numeric_fields),
            "freq",
        )

    def test_summary_freq_preset_includes_uncore_when_available(self):
        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "freq": 2200.0,
                    "uncore00": 1600.0,
                },
            }
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path)
            left_fields, right_fields, _ = plot_sum.resolve_preset(series, "freq")

        self.assertEqual(left_fields, ["freq", "uncore00"])
        self.assertEqual(right_fields, [])

    def test_summary_overview_groups_available_uncore_in_freq_panel(self):
        def series(fields):
            return plot_sum.SeriesData(
                x_values=[1],
                x_label="sample",
                rows=[{field: 1.0 for field in fields}],
                numeric_fields=list(fields),
            )

        panels, skipped = plot_sum.build_summary_overview(series([
            "freq", "uncore00", "uncore01", "power02", "power00",
            "power05", "temp0", "ipc", "busy_percent",
        ]))
        expected_panels = [
            ["freq", "uncore00", "uncore01"],
            ["power00", "power02", "power05"],
            ["temp0"],
            ["ipc"],
            ["busy_percent"],
        ]
        self.assertEqual(panels, expected_panels)
        self.assertEqual(skipped, [])

        panels, skipped = plot_sum.build_summary_overview(series([
            "uncore03", "uncore00", "busy_percent",
        ]))
        self.assertEqual(
            panels, [["uncore00", "uncore03"], ["busy_percent"]]
        )
        self.assertEqual(skipped, ["Freq", "Power", "Temp", "IPC"])

        throttle_panels, throttle_title = plot_sum.resolve_preset_panels(
            series([
                "freq", "uncore00", "uncore01", "power02", "power00",
                "power05", "temp0", "ipc", "busy_percent",
            ]),
            "throttle",
        )
        self.assertEqual(throttle_panels, expected_panels)
        self.assertEqual(throttle_title, "Throttle")

    def test_summary_temp_overview_throttle_and_preset_cover_all_slots(self):
        def series(fields):
            return plot_sum.SeriesData(
                x_values=[1], x_label="sample",
                rows=[{field: 1.0 for field in fields}],
                numeric_fields=list(fields),
            )

        all_temps = [f"temp{index}" for index in range(16)]
        full_fields = [
            "freq", "power00", *all_temps, "ipc", "busy_percent",
        ]
        expected_panels = [
            ["freq"], ["power00"], all_temps, ["ipc"], ["busy_percent"],
        ]
        panels, skipped = plot_sum.build_summary_overview(
            series(full_fields)
        )
        self.assertEqual(panels, expected_panels)
        self.assertEqual(skipped, [])
        throttle_panels, throttle_title = plot_sum.resolve_preset_panels(
            series(full_fields), "throttle"
        )
        self.assertEqual(throttle_panels, expected_panels)
        self.assertEqual(throttle_title, "Throttle")
        self.assertEqual(
            plot_sum.resolve_preset(series(full_fields), "temp"),
            (all_temps, [], "Temp"),
        )

        sparse = series(["freq", "temp4", "temp7", "temp15"])
        panels, skipped = plot_sum.build_summary_overview(sparse)
        self.assertEqual(panels, [["freq"], ["temp4", "temp7", "temp15"]])
        self.assertEqual(skipped, ["Power", "IPC", "Busy%"])
        self.assertEqual(
            plot_sum.resolve_preset(sparse, "temp"),
            (["temp4", "temp7", "temp15"], [], "Temp"),
        )

        # A slot exported as null in the window is not added to the overview.
        null_slot = plot_sum.SeriesData(
            x_values=[1], x_label="sample",
            rows=[{"temp0": 45.0, "temp4": None}],
            numeric_fields=["temp0"],
        )
        panels, skipped = plot_sum.build_summary_overview(null_slot)
        self.assertEqual(panels, [["temp0"]])
        self.assertEqual(
            skipped, ["Freq", "Power", "IPC", "Busy%"]
        )
        self.assertEqual(
            plot_sum.resolve_preset(null_slot, "temp"),
            (["temp0"], [], "Temp"),
        )

        # A literal legacy "temp" field is not one of the temp0..temp15 slots.
        legacy = series(["freq", "temp"])
        panels, skipped = plot_sum.build_summary_overview(legacy)
        self.assertEqual(panels, [["freq"]])
        self.assertEqual(skipped, ["Power", "Temp", "IPC", "Busy%"])
        with self.assertRaisesRegex(
            SystemExit, "does not contain any summary temperature field"
        ):
            plot_sum.resolve_preset(legacy, "temp")

    def test_summary_power_preset_includes_numeric_power_meters_in_order(self):
        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "freq": 2200.0,
                    "power05": 15000.0,
                    "power02": 12000.0,
                    "power01": None,
                    "power00": 10000.0,
                },
            }
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path)
            left_fields, right_fields, title = plot_sum.resolve_preset(
                series, "power"
            )
            with patch.object(
                sys, "argv",
                ["plot_sum.py", str(path), "--preset", "power"],
            ), patch.object(plot_sum, "plot_summary") as render, \
                    patch("sys.stdout", io.StringIO()):
                self.assertEqual(plot_sum.main(), 0)

        self.assertEqual(
            plot_sum.PRESET_FIELDS["power"],
            ["power00", "power01", "power02", "power03", "power04",
             "power05"],
        )
        self.assertEqual(left_fields, ["power00", "power02", "power05"])
        self.assertEqual(right_fields, [])
        self.assertEqual(title, "Power")
        self.assertEqual(
            render.call_args.args[1],
            ["power00", "power02", "power05"],
        )

        only_third = plot_sum.SeriesData(
            x_values=[1], x_label="sample",
            rows=[{"power03": 13000.0}],
            numeric_fields=["power03"],
        )
        self.assertEqual(
            plot_sum.resolve_preset(only_third, "power"),
            (["power03"], [], "Power"),
        )
        self.assertEqual(
            plot_sum.resolve_preset_panels(only_third, "throttle")[0],
            [["power03"]],
        )

        # Present power fields with no numeric values are not a valid preset.
        no_values = plot_sum.SeriesData(
            x_values=[1], x_label="sample",
            rows=[{"power00": None, "power01": None}],
            numeric_fields=[],
            available_fields=["power00", "power01"],
        )
        with self.assertRaisesRegex(
            SystemExit,
            r"does not contain any numeric summary power field "
            r"\(power00\.\.power05\); the 'power' preset requires at least "
            r"one\..*Capture with "
            r"'armstat -S -f json -o summary\.json'.*Use --list-fields",
        ):
            plot_sum.resolve_preset(no_values, "power")

    def test_summary_freq_preset_includes_multiple_uncore_uids_in_order(self):
        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "freq": 2200.0,
                    "uncore03": 1803.0,
                    "uncore01": 1801.0,
                    "uncore00": 1800.0,
                },
            }
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path)
            left_fields, right_fields, title = plot_sum.resolve_preset(
                series, "freq"
            )
            with patch.object(
                sys, "argv",
                ["plot_sum.py", str(path), "--preset", "freq"],
            ), patch.object(plot_sum, "plot_summary") as render, \
                    patch("sys.stdout", io.StringIO()):
                self.assertEqual(plot_sum.main(), 0)

        self.assertEqual(
            plot_sum.PRESET_FIELDS["freq"],
            ["freq", "uncore00", "uncore01", "uncore02", "uncore03"],
        )
        self.assertEqual(
            left_fields, ["freq", "uncore00", "uncore01", "uncore03"]
        )
        self.assertEqual(right_fields, [])
        self.assertEqual(title, "Freq")
        self.assertEqual(
            render.call_args.args[1],
            ["freq", "uncore00", "uncore01", "uncore03"],
        )

    def test_uncore_uid_fields_labels_aliases_and_hints(self):
        for uid in range(4):
            field = f"uncore{uid:02d}"
            with self.subTest(field=field):
                self.assertEqual(plot_core.field_unit(field), "MHz")
                self.assertEqual(
                    plot_core.field_display_label(field), f"Uncore{uid:02d}"
                )
                self.assertEqual(
                    plot_sum.field_list_label(field), f"{field} [MHz]"
                )
        self.assertEqual(plot_core.field_unit("uncore_freq"), "MHz")
        self.assertEqual(
            plot_core.field_display_label("uncore_freq"), "UncoreFreq"
        )

        available = [
            "freq", "uncore00", "uncore01", "uncore02", "uncore03",
        ]
        for alias in (
            "uncore", "uncorefreq", "uncoremhz", "uncore_freq",
            "uncore00", "Uncore00",
        ):
            with self.subTest(alias=alias):
                self.assertEqual(
                    armstat_loader.resolve_field_name(alias, available),
                    "uncore00",
                )
                self.assertEqual(
                    armstat_loader.canonicalize_csv_key(alias), "uncore00"
                )
        self.assertEqual(
            armstat_loader.resolve_field_name("uncore03", available),
            "uncore03",
        )

        with self.assertRaisesRegex(
            SystemExit,
            r"Did you mean 'uncore00'\? Capture with "
            r"'armstat -S -f json -o summary.json'",
        ):
            armstat_loader.resolve_field_name(
                "uncore", ["freq", "busy_percent"], kind="summary"
            )
        with self.assertRaisesRegex(
            SystemExit,
            "Capture with 'armstat -S -f json -o summary.json'",
        ) as context:
            armstat_loader.resolve_field_name(
                "uncore00", ["freq", "busy_percent"], kind="summary"
            )
        self.assertNotIn("Did you mean", str(context.exception))

        for requested in ("uncore00", "uncore", "uncore_freq"):
            with self.subTest(cpu_requested=requested):
                with self.assertRaisesRegex(
                    SystemExit,
                    "Summary-only field; plot it with "
                    "'armstat-plot summary' and a summary export",
                ):
                    armstat_loader.resolve_field_name(
                        requested, ["freq", "busy_percent"], kind="cpu"
                    )

    def test_power_meter_fields_labels_aliases_hints_and_energy_removed(self):
        for index in range(6):
            field = f"power{index:02d}"
            with self.subTest(field=field):
                self.assertEqual(plot_core.field_unit(field), "mW")
                self.assertEqual(
                    plot_core.field_display_label(field),
                    f"Power{index + 1}",
                )
                self.assertEqual(
                    plot_sum.field_list_label(field), f"{field} [mW]"
                )
        # Legacy raw fields remain readable; canonical IDs are power00..05.
        self.assertEqual(plot_core.field_unit("power"), "mW")
        self.assertEqual(plot_core.field_display_label("power"), "Power")

        available = [
            "freq", "power00", "power01", "power02", "power05",
        ]
        for alias in (
            "power", "power_mw", "power(mw)", "Power", "power00",
            "POWER00", "power05",
        ):
            expected = "power05" if alias.lower() == "power05" else "power00"
            with self.subTest(alias=alias):
                self.assertEqual(
                    armstat_loader.resolve_field_name(alias, available),
                    expected,
                )
                self.assertEqual(
                    armstat_loader.canonicalize_csv_key(
                        f"summary.{alias}"
                    ),
                    expected,
                )
        self.assertEqual(
            armstat_loader.resolve_field_name("power02", available),
            "power02",
        )

        with self.assertRaisesRegex(
            SystemExit,
            r"Did you mean 'power00'\? Capture with "
            r"'armstat -S -f json -o summary.json'",
        ):
            armstat_loader.resolve_field_name(
                "power", ["freq", "busy_percent"], kind="summary"
            )
        with self.assertRaisesRegex(
            SystemExit,
            "Capture with 'armstat -S -f json -o summary.json'",
        ) as context:
            armstat_loader.resolve_field_name(
                "power00", ["freq", "busy_percent"], kind="summary"
            )
        self.assertNotIn("Did you mean", str(context.exception))

        for requested in ("power00", "power", "power_mw", "power(mw)"):
            with self.subTest(cpu_requested=requested):
                with self.assertRaisesRegex(
                    SystemExit,
                    "Summary-only field; plot it with "
                    "'armstat-plot summary' and a summary export",
                ):
                    armstat_loader.resolve_field_name(
                        requested, ["freq", "busy_percent"], kind="cpu"
                    )

        # Energy and its aliases are gone: no labels, units, aliases, or hints.
        self.assertNotIn("energy", plot_core.FIELD_UNITS)
        self.assertNotIn("energy", plot_core.FIELD_LABELS)
        self.assertNotIn("Energy", plot_core.FIELD_LABELS.values())
        self.assertIsNone(plot_core.field_unit("energy"))
        self.assertEqual(plot_core.field_display_label("energy"), "energy")
        for alias in ("energy", "joules", "energy_joules"):
            self.assertNotIn(alias, armstat_loader.FIELD_ALIASES)
        for kind in ("summary", "cpu"):
            for requested in ("energy", "joules", "energy_joules"):
                with self.subTest(kind=kind, requested=requested):
                    with self.assertRaises(SystemExit) as context:
                        armstat_loader.resolve_field_name(
                            requested, ["freq", "power00", "busy_percent"],
                            kind=kind,
                        )
                    message = str(context.exception)
                    self.assertIn(
                        f"Unknown field '{requested}'", message
                    )
                    self.assertNotIn("Did you mean", message)
                    self.assertNotIn("Capture with", message)
                    self.assertNotIn("armstat -S -s energy", message)
                    self.assertNotIn("Summary-only", message)

        self.assertNotIn("energy", plot_sum.PRESET_NAMES)
        self.assertNotIn("energy", plot_sum.PRESET_FIELDS)
        self.assertNotIn("energy", plot_sum.SUMMARY_HELP_EPILOG.lower())
        self.assertNotIn("joule", plot_sum.SUMMARY_HELP_EPILOG.lower())

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "summary.json"
            path.write_text(json.dumps([{
                "schema_version": 9, "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "freq": 2200.0,
                    "power00": 10000.0,
                    "power01": 11000.0,
                    "power02": 12000.0,
                },
            }]), encoding="utf-8")
            projected = armstat_loader.load_summary_series(
                path, fields=["power"]
            )
            self.assertEqual(projected.numeric_fields, ["power00"])
            self.assertEqual(projected.rows[0]["power00"], 10000.0)
            self.assertNotIn("power01", projected.rows[0])

            legacy_path = root / "legacy-summary.json"
            legacy_path.write_text(json.dumps([{
                "schema_version": 9, "interval": 1,
                "timestamp": 1774665600,
                "summary": {"freq": 2200.0, "power": 10000.0},
            }]), encoding="utf-8")
            legacy = armstat_loader.load_summary_series(
                legacy_path, fields=["power"]
            )
            self.assertEqual(legacy.numeric_fields, ["power"])
            self.assertEqual(
                armstat_loader.resolve_field_name(
                    "power", armstat_loader.field_candidates(legacy),
                    kind="summary",
                ),
                "power",
            )
            self.assertEqual(
                plot_core.field_display_label("power"), "Power"
            )

            legacy_csv = root / "legacy-summary.csv"
            legacy_csv.write_text(
                "schema_version,interval,Scope,power\n"
                "9,1,SUM,10000\n", encoding="utf-8",
            )
            csv_series = armstat_loader.load_summary_series(
                legacy_csv, fields=["power_mw"]
            )
            self.assertEqual(csv_series.numeric_fields, ["power00"])
            self.assertEqual(csv_series.rows[0]["power00"], "10000")

    def test_mem_bw_removed_from_fields_aliases_hints_and_legacy_exports(self):
        # MemBW metadata, aliases, and capture hints are gone.
        self.assertNotIn("mem_bw", plot_core.FIELD_UNITS)
        self.assertNotIn("MiB/s", plot_core.FIELD_UNITS.values())
        self.assertNotIn("mem_bw", plot_core.FIELD_LABELS)
        self.assertNotIn("MemBW", plot_core.FIELD_LABELS.values())
        self.assertIsNone(plot_core.field_unit("mem_bw"))
        self.assertEqual(plot_core.field_display_label("mem_bw"), "mem_bw")
        self.assertEqual(plot_sum.field_list_label("mem_bw"), "mem_bw")
        for alias in ("mem", "mem_bw", "membw"):
            self.assertNotIn(alias, armstat_loader.FIELD_ALIASES)
        self.assertNotIn("mem_bw", armstat_loader.FIELD_ALIASES.values())

        for kind in ("summary", "cpu"):
            for requested in ("mem_bw", "membw", "mem"):
                with self.subTest(kind=kind, requested=requested):
                    with self.assertRaises(SystemExit) as context:
                        armstat_loader.resolve_field_name(
                            requested,
                            ["freq", "power00", "busy_percent"],
                            kind=kind,
                        )
                    message = str(context.exception)
                    self.assertIn(f"Unknown field '{requested}'", message)
                    self.assertNotIn("Did you mean", message)
                    self.assertNotIn("Capture with", message)
                    self.assertNotIn("armstat -S -s membw", message)
                    self.assertNotIn("Summary-only", message)

        self.assertNotIn("membw", plot_sum.PRESET_NAMES)
        self.assertNotIn("mem_bw", plot_sum.PRESET_NAMES)
        self.assertNotIn("mem_bw", plot_sum.PRESET_FIELDS)
        self.assertNotIn(
            "mem_bw",
            [
                field
                for fields in plot_sum.PRESET_FIELDS.values()
                for field in fields
            ],
        )
        self.assertNotIn("mem_bw", plot_sum.SUMMARY_OVERVIEW_FIELDS)
        self.assertNotIn("membw", plot_sum.SUMMARY_OVERVIEW_FIELDS)
        self.assertNotIn("membw", plot_cpu.PRESET_NAMES)
        self.assertNotIn("mem_bw", plot_cpu.PRESET_NAMES)
        for help_text in (
            plot_sum.SUMMARY_HELP_EPILOG.lower(),
            plot_cpu.CPU_HELP_EPILOG.lower(),
        ):
            self.assertNotIn("membw", help_text)
            self.assertNotIn("mem_bw", help_text)
            self.assertNotIn("memory bandwidth", help_text)
            self.assertNotIn("mib/s", help_text)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary_path = root / "summary.json"
            summary_path.write_text(json.dumps([{
                "schema_version": 9, "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "freq": 2200.0,
                    "power00": 10000.0,
                    "busy_percent": 12.0,
                },
            }]), encoding="utf-8")
            current = plot_sum.load_summary_series(summary_path)
            listed = io.StringIO()
            with patch("sys.stdout", listed):
                plot_sum.list_fields(current)
            summary_listing = listed.getvalue()
            for token in ("mem_bw", "membw", "MemBW", "MiB/s"):
                self.assertNotIn(token, summary_listing)

            cpu_path = root / "cpus.json"
            cpu_path.write_text(json.dumps([{
                "schema_version": 9, "interval": 1,
                "timestamp": 1774665600,
                "cpus": [{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "busy_percent": 2.0,
                }],
            }]), encoding="utf-8")
            current_cpus = plot_cpu.load_cpu_series(cpu_path)
            cpu_listed = io.StringIO()
            with patch("sys.stdout", cpu_listed):
                plot_cpu.list_fields(current_cpus)
            cpu_listing = cpu_listed.getvalue()
            for token in ("mem_bw", "membw", "MemBW", "MiB/s"):
                self.assertNotIn(token, cpu_listing)

            # Legacy CSV headers are not canonicalized to a current field.
            self.assertEqual(
                armstat_loader.canonicalize_csv_key("summary.mem_bw"),
                "mem_bw",
            )
            self.assertEqual(
                armstat_loader.canonicalize_csv_key("summary.membw"),
                "membw",
            )
            legacy_csv = root / "legacy-mem-bw.csv"
            legacy_csv.write_text(
                "schema_version,interval,Scope,freq,mem_bw\n"
                "9,1,SUM,2200.00,1234.50\n",
                encoding="utf-8",
            )
            legacy = plot_sum.load_summary_series(legacy_csv)
            self.assertEqual(legacy.numeric_fields, ["freq", "mem_bw"])
            self.assertEqual(legacy.rows[0]["mem_bw"], "1234.50")
            self.assertEqual(
                plot_sum.build_summary_overview(legacy),
                ([["freq"]], ["Power", "Temp", "IPC", "Busy%"]),
            )
            self.assertEqual(
                plot_sum.resolve_preset(legacy, "freq"),
                (["freq"], [], "Freq"),
            )
            throttle_stderr = io.StringIO()
            with patch("sys.stderr", throttle_stderr):
                throttle_panels, throttle_title = (
                    plot_sum.resolve_preset_panels(legacy, "throttle")
                )
            self.assertEqual(throttle_panels, [["freq"]])
            self.assertEqual(throttle_title, "Throttle")
            self.assertNotIn("MemBW", throttle_stderr.getvalue())
            self.assertNotIn("mem_bw", throttle_stderr.getvalue())
            with self.assertRaises(SystemExit) as context:
                armstat_loader.resolve_field_name(
                    "membw", armstat_loader.field_candidates(legacy),
                    kind="summary",
                )
            self.assertIn("Unknown field 'membw'", str(context.exception))

            # Legacy summary JSON records do not auto-select mem_bw either.
            legacy_json = root / "legacy-mem-bw.json"
            legacy_json.write_text(json.dumps([{
                "schema_version": 9, "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "freq": 2200.0,
                    "power00": 10000.0,
                    "busy_percent": 12.0,
                    "mem_bw": 1234.5,
                },
            }]), encoding="utf-8")
            legacy_series = plot_sum.load_summary_series(legacy_json)
            self.assertIn("mem_bw", legacy_series.numeric_fields)
            self.assertEqual(
                armstat_loader.resolve_field_name(
                    "mem_bw",
                    armstat_loader.field_candidates(legacy_series),
                    kind="summary",
                ),
                "mem_bw",
            )
            self.assertEqual(
                plot_sum.build_summary_overview(legacy_series),
                ([["freq"], ["power00"], ["busy_percent"]],
                 ["Temp", "IPC"]),
            )
            self.assertEqual(
                plot_sum.resolve_preset(legacy_series, "power"),
                (["power00"], [], "Power"),
            )
            self.assertEqual(
                plot_sum.resolve_preset(legacy_series, "freq"),
                (["freq"], [], "Freq"),
            )

            only_mem_bw = root / "only-mem-bw.json"
            only_mem_bw.write_text(json.dumps([{
                "schema_version": 9, "interval": 1,
                "timestamp": 1774665600,
                "summary": {"mem_bw": 1234.5},
            }]), encoding="utf-8")
            with self.assertRaises(SystemExit) as context:
                plot_sum.build_summary_overview(
                    plot_sum.load_summary_series(only_mem_bw)
                )
            message = str(context.exception)
            self.assertIn(
                "does not contain any numeric data for the summary overview "
                "(Freq/Uncore, Power, Temp, IPC, Busy%)",
                message,
            )
            self.assertNotIn("MemBW", message)
            self.assertNotIn("mem_bw", message)

    def test_temperature_fields_labels_aliases_and_hints(self):
        self.assertEqual(
            plot_core.TEMP_FIELDS,
            tuple(f"temp{index}" for index in range(16)),
        )
        self.assertEqual(plot_sum.PRESET_TEMP_FIELDS, plot_core.TEMP_FIELDS)
        self.assertEqual(
            plot_sum.PRESET_FIELDS["temp"], list(plot_core.TEMP_FIELDS)
        )
        self.assertEqual(
            plot_sum.PRESET_FIELDS["throttle"],
            [
                "freq", *plot_core.UNCORE_FIELDS, *plot_core.POWER_FIELDS,
                *plot_core.TEMP_FIELDS, "ipc", "busy_percent",
            ],
        )
        for index in range(16):
            field = f"temp{index}"
            with self.subTest(field=field):
                self.assertEqual(plot_core.field_unit(field), "degC")
                self.assertEqual(
                    plot_core.field_display_label(field),
                    f"Temp{index + 1}",
                )
                self.assertEqual(
                    plot_sum.field_list_label(field),
                    f"{field} [degC]",
                )
                self.assertEqual(
                    plot_sum.field_axis_label([field], raw_labels=False),
                    f"Temp{index + 1} (degC)",
                )
        self.assertEqual(plot_core.field_unit("temp"), "degC")
        self.assertEqual(plot_core.field_display_label("temp"), "Temp")
        self.assertEqual(
            plot_sum.field_axis_label(
                ["temp0", "temp1"], raw_labels=False
            ),
            "Temp1, Temp2 (degC)",
        )

        available = ["freq", *plot_core.TEMP_FIELDS]
        for index in range(16):
            for alias in (f"temp{index}", f"TEMP{index}", f"Temp{index}"):
                with self.subTest(alias=alias):
                    self.assertEqual(
                        armstat_loader.resolve_field_name(alias, available),
                        f"temp{index}",
                    )
        for index in range(4):
            for alias in (
                f"vdie{index}",
                f"vdie{index}(c)",
                f"temp_vdie{index}",
            ):
                with self.subTest(alias=alias):
                    self.assertEqual(
                        armstat_loader.resolve_field_name(alias, available),
                        f"temp{index}",
                    )
                    self.assertEqual(
                        armstat_loader.canonicalize_csv_key(alias),
                        f"temp{index}",
                    )
                    self.assertEqual(
                        armstat_loader.canonicalize_csv_key(
                            f"summary.{alias}"
                        ),
                        f"temp{index}",
                    )
        self.assertEqual(
            armstat_loader.canonicalize_csv_key("summary.temp15"),
            "temp15",
        )
        self.assertEqual(
            armstat_loader.resolve_field_name(
                "temp_vdie3", ["freq", "temp3", "temp4"]
            ),
            "temp3",
        )

        # A bare temp/temperature request lists every available slot in slot
        # order, and a single slot becomes the suggestion.
        with self.assertRaises(SystemExit) as context:
            armstat_loader.resolve_field_name("temp", available)
        message = str(context.exception)
        self.assertNotIn("Did you mean", message)
        self.assertIn(
            "Available temperature fields: "
            + ", ".join(f"temp{index}" for index in range(16))
            + ".",
            message,
        )
        with self.assertRaises(SystemExit) as context:
            armstat_loader.resolve_field_name(
                "temp", ["freq", "temp15", "temp4", "temp0"]
            )
        self.assertIn(
            "Available temperature fields: temp0, temp4, temp15.",
            str(context.exception),
        )
        with self.assertRaisesRegex(SystemExit, r"Did you mean 'temp7'\?"):
            armstat_loader.resolve_field_name("temp", ["freq", "temp7"])
        with self.assertRaises(SystemExit) as context:
            armstat_loader.resolve_field_name("temp16", available)
        message = str(context.exception)
        self.assertNotIn("Did you mean", message)
        self.assertIn(
            "Available temperature fields: temp0, temp1, ", message
        )

        # Temperature is summary-only: summary and CPU requests both point at
        # the summary temp preset instead of suggesting another metric.
        for requested in (
            "temp", "temperature", "temp0", "temp4", "temp15",
            "vdie0", "temp_vdie3",
        ):
            with self.subTest(summary_requested=requested):
                with self.assertRaisesRegex(
                    SystemExit,
                    "Temperature is a summary-only field; use "
                    "'armstat-plot summary --preset temp'",
                ):
                    armstat_loader.resolve_field_name(
                        requested, ["freq", "busy_percent"], kind="summary"
                    )
            with self.subTest(cpu_requested=requested):
                with self.assertRaises(SystemExit) as context:
                    armstat_loader.resolve_field_name(
                        requested, ["freq", "busy_percent"], kind="cpu"
                    )
                self.assertIn(
                    "Temperature is a summary-only field; use "
                    "'armstat-plot summary --preset temp' with a summary "
                    "export.",
                    str(context.exception),
                )

    def test_temperature_fields_loader_csv_and_legacy_aliases(self):
        all_temps = [f"temp{index}" for index in range(16)]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary = {
                "schema_version": 9, "interval": 1,
                "timestamp": 1774665600,
                "summary": {
                    "freq": 2200.0,
                    "power00": 100000.0,
                    **{
                        f"temp{index}": 40.0 + index
                        for index in range(16)
                    },
                    "ipc": 1.2,
                    "busy_percent": 10.0,
                },
            }
            json_path = root / "summary.json"
            json_path.write_text(json.dumps([summary]), encoding="utf-8")
            series = plot_sum.load_summary_series(json_path)
            self.assertEqual(
                series.numeric_fields,
                [
                    "busy_percent", "freq", "ipc", "power00",
                    *all_temps,
                ],
            )
            self.assertEqual(
                [field for field in series.available_fields
                 if field.startswith("temp")],
                all_temps,
            )
            self.assertEqual(
                plot_sum.resolve_preset(series, "temp"),
                (all_temps, [], "Temp"),
            )
            panels, title = plot_sum.resolve_preset_panels(
                series, "throttle"
            )
            self.assertEqual(
                panels,
                [
                    ["freq"], ["power00"], all_temps,
                    ["ipc"], ["busy_percent"],
                ],
            )
            self.assertEqual(title, "Throttle")

            listed = io.StringIO()
            with patch("sys.stdout", listed):
                plot_sum.list_fields(series)
            listed_temps = [
                line.strip().split()[0]
                for line in listed.getvalue().splitlines()
                if line.strip().startswith("temp")
            ]
            self.assertEqual(listed_temps, all_temps)

            projected = armstat_loader.load_summary_series(
                json_path,
                fields=["vdie0", "temp_vdie1", "temp4", "temp15"],
            )
            self.assertEqual(
                projected.numeric_fields,
                ["temp0", "temp1", "temp4", "temp15"],
            )
            self.assertEqual(projected.rows[0]["temp0"], 40.0)
            self.assertEqual(projected.rows[0]["temp4"], 44.0)
            self.assertEqual(projected.rows[0]["temp15"], 55.0)

            csv_path = root / "summary.csv"
            temp_columns = ",".join(all_temps)
            temp_values = ",".join(
                f"{40.0 + index:.2f}" for index in range(16)
            )
            csv_path.write_text(
                "schema_version,interval,timestamp,timestamp_iso,Scope,"
                f"freq,{temp_columns}\n"
                "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,"
                f"2200.00,{temp_values}\n",
                encoding="utf-8",
            )
            csv_series = plot_sum.load_summary_series(csv_path)
            self.assertEqual(
                csv_series.numeric_fields, ["freq", *all_temps]
            )
            self.assertEqual(csv_series.rows[0]["temp0"], "40.00")
            self.assertEqual(csv_series.rows[0]["temp15"], "55.00")
            self.assertEqual(
                plot_sum.resolve_preset(csv_series, "temp"),
                (all_temps, [], "Temp"),
            )

            legacy_csv = root / "legacy-temp.csv"
            legacy_csv.write_text(
                "schema_version,interval,timestamp,timestamp_iso,Scope,"
                "freq,vdie0,temp_vdie1,temp_vdie3,temp4,temp15\n"
                "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,"
                "2200.00,40.00,41.00,43.00,44.00,55.00\n",
                encoding="utf-8",
            )
            legacy_series = plot_sum.load_summary_series(legacy_csv)
            self.assertEqual(
                legacy_series.numeric_fields,
                ["freq", "temp0", "temp1", "temp3", "temp4", "temp15"],
            )
            self.assertEqual(legacy_series.rows[0]["temp0"], "40.00")
            self.assertEqual(legacy_series.rows[0]["temp1"], "41.00")
            self.assertEqual(legacy_series.rows[0]["temp3"], "43.00")
            alias_projected = armstat_loader.load_summary_series(
                legacy_csv, fields=["vdie0", "temp_vdie1"]
            )
            self.assertEqual(
                alias_projected.numeric_fields, ["temp0", "temp1"]
            )
            self.assertEqual(
                plot_sum.resolve_preset(legacy_series, "temp"),
                (["temp0", "temp1", "temp3", "temp4", "temp15"], [], "Temp"),
            )

    def test_summary_presets_reject_missing_required_fields(self):
        series = plot_sum.SeriesData(
            x_values=[1],
            x_label="sample",
            rows=[{"temp4": 45.0, "temp15": 46.0}],
            numeric_fields=["temp4", "temp15"],
        )

        for preset in ("freq", "power", "busy", "ipc"):
            with self.subTest(preset=preset), self.assertRaises(SystemExit):
                plot_sum.resolve_preset(series, preset)
        panels, title = plot_sum.resolve_preset_panels(series, "throttle")
        self.assertEqual(panels, [["temp4", "temp15"]])
        self.assertEqual(title, "Throttle")
        empty_series = plot_sum.SeriesData(
            x_values=[1], x_label="sample", rows=[{}], numeric_fields=[]
        )
        with self.assertRaises(SystemExit):
            plot_sum.resolve_preset_panels(empty_series, "throttle")
        with self.assertRaises(SystemExit) as context:
            plot_sum.resolve_preset(empty_series, "temp")
        self.assertIn("temp0..temp15", str(context.exception))
        self.assertEqual(
            plot_sum.resolve_preset(series, "temp"),
            (["temp4", "temp15"], [], "Temp"),
        )

    def test_json_sample_range_recomputes_retained_numeric_fields(self):
        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "summary": {"freq": 2200.0},
            },
            {
                "schema_version": 9,
                "interval": 2,
                "summary": {"freq": None, "power00": 120000.0},
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path, "2:2")

        self.assertNotIn("freq", series.numeric_fields)
        self.assertIn("power00", series.numeric_fields)
        self.assertIn("freq", series.available_fields)
        self.assertIn("power00", series.available_fields)

    def test_sample_range_rejects_start_beyond_input(self):
        data = [
            {"schema_version": 9, "interval": 1, "summary": {"freq": 2100.0}},
            {"schema_version": 9, "interval": 2, "summary": {"freq": 2200.0}},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(SystemExit):
                plot_sum.load_summary_series(path, "3:4")

    def test_summary_csv_loader_accepts_canonical_fields(self):
        content = (
            "schema_version,interval,timestamp,timestamp_iso,Scope,freq,busy_percent\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,2200.00,1.00\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_sum.load_summary_series(path)

        self.assertEqual(series.x_label, "time (UTC+08:00)")
        self.assertEqual(len(series.rows), 1)
        self.assertIn("freq", series.numeric_fields)

    def test_summary_csv_loader_accepts_current_scope_and_duration(self):
        content = (
            "schema_version,interval,duration_us,timestamp,timestamp_ns,"
            "timestamp_iso,Scope,freq,busy_percent\n"
            "9,1,1000123,1774665600,1774665600123456789,"
            "2026-03-28T10:40:00.123456789+08:00,SUM,2200.00,1.00\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_sum.load_summary_series(path)

        self.assertEqual(len(series.rows), 1)
        self.assertIn("freq", series.numeric_fields)
        self.assertNotIn("duration_us", series.numeric_fields)
        self.assertEqual(
            plot_sum.resolve_field_name("freq", series.numeric_fields),
            "freq",
        )

    def test_summary_csv_loader_accepts_high_lpi_columns(self):
        content = (
            "schema_version,interval,timestamp,timestamp_iso,Scope,lpi4\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,12.50\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_sum.load_summary_series(path)

        self.assertIn("lpi4", series.numeric_fields)
        self.assertEqual(plot_sum.resolve_field_name("lpi-4", series.numeric_fields), "lpi4")

    def test_summary_csv_loader_accepts_mixed_scope_csv(self):
        content = (
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,Scope,CPU,Package,summary.power00,package.freq,cpu.freq,summary.pmu.cycles,cpu.pmu.cycles\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,SUM,,,120000,,,999,\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,PKG,,0,,2200.00,,,\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,CPU,0,,,,2200.00,,123\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "mixed.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_sum.load_summary_series(path)

        self.assertEqual(len(series.rows), 1)
        self.assertIn("power00", series.numeric_fields)
        self.assertIn("pmu.cycles", series.numeric_fields)

    def test_summary_csv_range_counts_only_summary_rows(self):
        content = (
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,Scope,CPU,Package,summary.power00,package.freq,cpu.freq\n"
            "9,1,1774665600,1774665600100000000,,SUM,,,100,,\n"
            "9,1,1774665600,1774665600100000000,,PKG,,0,,2200,\n"
            "9,1,1774665600,1774665600100000000,,CPU,0,,,,2200\n"
            "9,2,1774665600,1774665600200000000,,SUM,,,200,,\n"
            "9,2,1774665600,1774665600200000000,,PKG,,0,,2300,\n"
            "9,2,1774665600,1774665600200000000,,CPU,0,,,,2300\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "mixed.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_sum.load_summary_series(path, "2:2")

        self.assertEqual(len(series.rows), 1)
        self.assertEqual(series.rows[0]["power00"], "200")

    def test_cpu_json_loader_accepts_schema_version(self):
        data = [
            {
                "schema_version": 9,
                "interval": 1,
                "timestamp": 1774665600,
                "cpus": [
                    {
                        "cpu": 0,
                        "freq": 2200.0,
                        "busy_percent": 1.0,
                        "pmu": {"cycles": 123},
                    }
                ],
            }
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cpus.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_cpu.load_cpu_series(path)

        self.assertEqual(series.cpu_ids, [0])
        self.assertEqual(series.x_label, "time (UTC)")
        self.assertIn("freq", series.numeric_fields)
        self.assertEqual(
            plot_cpu.resolve_field_name("freq", series.numeric_fields), "freq"
        )

    def test_cpu_csv_loader_accepts_canonical_fields(self):
        content = (
            "schema_version,interval,timestamp,timestamp_iso,CPU,freq,busy_percent,idle_percent\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,0,2200.00,1.00,99.00\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cpus.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_cpu.load_cpu_series(path)

        self.assertEqual(series.cpu_ids, [0])
        self.assertEqual(series.x_label, "time (UTC+08:00)")
        self.assertIn("idle_percent", series.numeric_fields)

    def test_cpu_csv_loader_accepts_high_lpi_usage_columns(self):
        content = (
            "schema_version,interval,timestamp,timestamp_iso,CPU,lpi4_usage\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,0,12.50\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cpus.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_cpu.load_cpu_series(path)

        self.assertIn("lpi4_usage", series.numeric_fields)
        self.assertEqual(
            plot_cpu.resolve_field_name("idle_state_usage4", series.numeric_fields),
            "lpi4_usage",
        )

    def test_cpu_csv_loader_accepts_mixed_scope_csv(self):
        content = (
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,Scope,CPU,Package,summary.power00,package.freq,cpu.freq,summary.pmu.cycles,cpu.pmu.cycles\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,SUM,,,120000,,,999,\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,PKG,,0,,2200.00,,,\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,CPU,0,,,,2200.00,,123\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "mixed.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_cpu.load_cpu_series(path)

        self.assertEqual(series.cpu_ids, [0])
        self.assertIn("freq", series.numeric_fields)
        self.assertIn("pmu.cycles", series.numeric_fields)

    def test_cpu_csv_range_exposes_only_selected_cpu_ids(self):
        content = (
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,CPU,freq\n"
            "9,1,1774665600,1774665600100000000,,0,2100\n"
            "9,2,1774665600,1774665600200000000,,1,2200\n"
            "9,3,1774665600,1774665600300000000,,2,2300\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cpus.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_cpu.load_cpu_series(path, "2:2")

        self.assertEqual(series.cpu_ids, [1])
        self.assertEqual(len(series.samples), 1)
        self.assertEqual(set(series.samples[0]), {1})

    def test_core_groups_include_package_identity(self):
        series = plot_cpu.CpuSeriesData(
            x_values=[1],
            x_label="sample",
            samples=[{
                0: {"package": 0, "core": 0, "freq": 2000.0},
                1: {"package": 0, "core": 0, "freq": 2100.0},
                64: {"package": 1, "core": 0, "freq": 2200.0},
            }],
            cpu_ids=[0, 1, 64],
            numeric_fields=["package", "core", "freq"],
        )

        groups, group_label = plot_cpu.build_cpu_groups(
            series, series.cpu_ids, "core"
        )

        self.assertEqual(group_label, "core")
        self.assertEqual(groups, {(0, 0): [0, 1], (1, 0): [64]})
        self.assertEqual(
            plot_cpu.format_group_name(group_label, (1, 0)), "pkg1/core0"
        )

    def test_selected_cpus_must_have_plot_data(self):
        series = plot_cpu.CpuSeriesData(
            x_values=[1],
            x_label="sample",
            samples=[{0: {"freq": None}, 1: {"freq": 2200.0}}],
            cpu_ids=[0, 1],
            numeric_fields=["freq"],
        )

        with self.assertRaises(SystemExit):
            plot_cpu.require_cpu_field_data(series, [0], ["freq"])

        plot_cpu.require_cpu_field_data(series, [1], ["freq"])

    def test_cpus_and_groups_without_primary_data_are_filtered(self):
        series = plot_cpu.CpuSeriesData(
            x_values=[1],
            x_label="sample",
            samples=[{
                0: {"package": 0, "core": 0, "freq": None},
                1: {"package": 0, "core": 1, "freq": 2200.0},
            }],
            cpu_ids=[0, 1],
            numeric_fields=["package", "core", "freq"],
        )

        cpu_ids, skipped = plot_cpu.filter_cpu_ids_with_data(
            series, series.cpu_ids, "freq"
        )
        groups, _ = plot_cpu.build_cpu_groups(
            series, series.cpu_ids, "core"
        )
        groups, skipped_groups = plot_cpu.filter_groups_with_data(
            series, groups, "freq"
        )

        self.assertEqual(cpu_ids, [1])
        self.assertEqual(skipped, [0])
        self.assertEqual(groups, {(0, 1): [1]})
        self.assertEqual(skipped_groups, [(0, 0)])

    def test_keep_last_samples_trims_loaded_series(self):
        summary = armstat_loader.SeriesData(
            x_values=[1, 2, 3, 4],
            x_label="sample",
            rows=[{"freq": float(index)} for index in range(1, 5)],
            numeric_fields=["freq"],
            available_fields=["freq", "power00"],
        )
        trimmed = armstat_loader.keep_last_samples(summary, 2)
        self.assertEqual(trimmed.x_values, [3, 4])
        self.assertEqual(
            trimmed.rows, [{"freq": 3.0}, {"freq": 4.0}]
        )
        self.assertEqual(trimmed.available_fields, ["freq", "power00"])
        for count in (4, 9, None):
            with self.subTest(count=count):
                self.assertIs(
                    armstat_loader.keep_last_samples(summary, count),
                    summary,
                )
        with self.assertRaises(ValueError):
            armstat_loader.keep_last_samples(summary, 0)

        cpu = armstat_loader.CpuSeriesData(
            x_values=[1, 2, 3],
            x_label="sample",
            samples=[{0: {"freq": float(index)}} for index in range(1, 4)],
            cpu_ids=[0],
            numeric_fields=["freq"],
            available_fields=["freq"],
        )
        trimmed_cpu = armstat_loader.keep_last_samples(cpu, 2)
        self.assertEqual(trimmed_cpu.x_values, [2, 3])
        self.assertEqual(
            trimmed_cpu.samples,
            [{0: {"freq": 2.0}}, {0: {"freq": 3.0}}],
        )
        self.assertEqual(trimmed_cpu.cpu_ids, [0])

    def test_combined_loader_matches_separate_loaders(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            records = []
            for index in range(1, 4):
                records.append({
                    "schema_version": 9,
                    "interval": index,
                    "duration_us": 1_000_000,
                    "timestamp": 1_774_665_600 + index,
                    "timestamp_ns": (1_774_665_600 + index) * 1_000_000_000,
                    "summary": {
                        "freq": 2_200.0 + index,
                        "busy_percent": 20.0 + index,
                    },
                    "cpus": [{
                        "cpu": 0,
                        "package": 0,
                        "core": 0,
                        "node": 0,
                        "freq": 2_000.0 + index,
                        "busy_percent": 10.0 + index,
                    }],
                })
            json_path = root / "combined.json"
            json_path.write_text(json.dumps(records), encoding="utf-8")
            ndjson_path = root / "combined.ndjson"
            ndjson_path.write_text(
                "".join(json.dumps(record) + "\n" for record in records),
                encoding="utf-8",
            )
            for path, sample_range in (
                (json_path, None),
                (json_path, "2:3"),
                (ndjson_path, None),
                (ndjson_path, "2:3"),
            ):
                with self.subTest(path=path.name, sample_range=sample_range):
                    combined_summary, combined_cpu = (
                        armstat_loader.load_combined_series(
                            path, sample_range
                        )
                    )
                    summary = armstat_loader.load_summary_series(
                        path, sample_range
                    )
                    cpu = armstat_loader.load_cpu_series(
                        path, sample_range
                    )
                    self.assertEqual(combined_summary, summary)
                    self.assertEqual(combined_cpu, cpu)

            csv_path = root / "combined.csv"
            csv_lines = [
                "schema_version,interval,duration_us,timestamp,timestamp_ns,"
                "Scope,CPU,Package,summary.freq,summary.busy_percent,"
                "cpu.freq,cpu.busy_percent"
            ]
            for index in range(1, 4):
                timestamp = 1_774_665_600 + index
                csv_lines.append(
                    f"9,{index},1000000,{timestamp},"
                    f"{timestamp * 1_000_000_000},SUM,,,"
                    f"{2_200.0 + index},{20.0 + index},,"
                )
                csv_lines.append(
                    f"9,{index},1000000,{timestamp},"
                    f"{timestamp * 1_000_000_000},CPU,0,0,,,"
                    f"{2_000.0 + index},{10.0 + index}"
                )
            csv_path.write_text(
                "\n".join(csv_lines) + "\n", encoding="utf-8"
            )
            for sample_range in (None, "2:3"):
                with self.subTest(path=csv_path.name,
                                  sample_range=sample_range):
                    combined_summary, combined_cpu = (
                        armstat_loader.load_combined_series(
                            csv_path, sample_range
                        )
                    )
                    summary = armstat_loader.load_summary_series(
                        csv_path, sample_range
                    )
                    cpu = armstat_loader.load_cpu_series(
                        csv_path, sample_range
                    )
                    self.assertEqual(combined_summary, summary)
                    self.assertEqual(combined_cpu, cpu)

            for path in (json_path, ndjson_path, csv_path):
                for sample_range in (None, "2:3"):
                    with self.subTest(last_path=path.name,
                                      sample_range=sample_range):
                        summary = armstat_loader.load_summary_series(
                            path, sample_range
                        )
                        cpu = armstat_loader.load_cpu_series(
                            path, sample_range
                        )
                        trimmed_summary = (
                            armstat_loader.load_summary_series(
                                path, sample_range, last=2
                            )
                        )
                        trimmed_cpu = armstat_loader.load_cpu_series(
                            path, sample_range, last=2
                        )
                        self.assertEqual(
                            trimmed_summary,
                            armstat_loader.keep_last_samples(summary, 2),
                        )
                        self.assertEqual(
                            trimmed_cpu,
                            armstat_loader.keep_last_samples(cpu, 2),
                        )
                        combined_summary, combined_cpu = (
                            armstat_loader.load_combined_series(
                                path, sample_range, last=2
                            )
                        )
                        self.assertEqual(combined_summary, trimmed_summary)
                        self.assertEqual(combined_cpu, trimmed_cpu)


class PlotBehaviorRegressionTests(unittest.TestCase):
    BASE = 1774665600
    NS = 1_000_000_000

    def write_json(self, root: Path, name: str, payload) -> Path:
        path = root / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def cpu_export(self, rows, *, timestamp=None, timestamp_ns=None):
        base = self.BASE if timestamp is None else timestamp
        return [{
            "schema_version": 9,
            "interval": 1,
            "duration_us": 1_000_000,
            "timestamp": base,
            "timestamp_ns": (
                self.BASE * self.NS + 123_456_789
                if timestamp_ns is None else timestamp_ns
            ),
            "timestamp_iso": "2026-03-28T02:40:00.123456789+00:00",
            "cpus": rows,
        }]

    def run_main(self, module, argv, target):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(
            sys, "argv", [f"{module.__name__}.py", *argv]
        ), patch.object(module, target) as render, \
                patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            try:
                rc = module.main()
            except SystemExit as exc:
                return exc, render, stdout.getvalue(), stderr.getvalue()
        return None, render, stdout.getvalue(), stderr.getvalue()

    def test_cpu_preset_names_and_removed_temp_guidance(self):
        self.assertEqual(
            plot_cpu.PRESET_NAMES,
            ("freq", "busy", "ipc", "hotspot"),
        )
        self.assertNotIn("temp", plot_cpu.PRESETS)
        self.assertEqual(
            plot_sum.PRESET_NAMES,
            ("freq", "power", "temp", "busy", "ipc", "throttle"),
        )
        self.assertEqual(plot_cpu.parse_cpu_preset("FREQ"), "freq")
        with self.assertRaisesRegex(
            argparse.ArgumentTypeError,
            "CPU temperature is summary-only.*"
            "armstat-plot summary --preset temp",
        ):
            plot_cpu.parse_cpu_preset("temp")
        with self.assertRaisesRegex(
            argparse.ArgumentTypeError,
            r"invalid choice: 'bogus'.*freq, busy, ipc, hotspot",
        ):
            plot_cpu.parse_cpu_preset("bogus")

        series = plot_cpu.CpuSeriesData(
            x_values=[1], x_label="sample",
            samples=[{0: {"freq": 2000.0}}],
            cpu_ids=[0], numeric_fields=["freq"],
        )
        with self.assertRaisesRegex(
            SystemExit,
            "CPU temperature is summary-only.*"
            "armstat-plot summary --preset temp",
        ):
            plot_cpu.resolve_preset(series, "temp")
        with self.assertRaisesRegex(SystemExit, "Unknown CPU preset 'bogus'"):
            plot_cpu.resolve_preset(series, "bogus")

        with tempfile.TemporaryDirectory() as tmpdir:
            path = self.write_json(
                Path(tmpdir), "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "busy_percent": 2.0,
                }]),
            )
            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(path), "--preset", "temp"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertEqual(exc.code, 2)
            self.assertFalse(render.called)
            self.assertIn("CPU temperature is summary-only", stderr)
            self.assertIn("armstat-plot summary --preset temp", stderr)

    def test_field_resolution_suggestions_and_summary_only_hints(self):
        with self.assertRaisesRegex(SystemExit, r"Did you mean 'freq'\?"):
            plot_sum.resolve_field_name("frq", ["freq"])
        with self.assertRaisesRegex(
            SystemExit, r"Did you mean 'idle_percent'\?"
        ):
            plot_cpu.resolve_field_name("idle", ["freq", "busy_percent"])
        with self.assertRaisesRegex(
            SystemExit, r"Did you mean 'idle_percent'\?"
        ):
            armstat_loader.resolve_field_name("idle_", ["idle_percent"])
        with self.assertRaisesRegex(
            SystemExit, r"Did you mean 'interrupts'\?"
        ):
            armstat_loader.resolve_field_name(
                "irq", ["interrupts", "ctx_switches"]
            )
        with self.assertRaisesRegex(
            SystemExit,
            "For summary interrupts use 'interrupts'; per-CPU IRQ needs "
            "'armstat -s sysstat'",
        ):
            armstat_loader.resolve_field_name(
                "irq", ["freq", "busy_percent"]
            )
        for requested in (
            "temp", "temperature", "temp0", "temp4", "temp15",
            "vdie0", "temp_vdie3",
        ):
            with self.subTest(requested=requested):
                with self.assertRaisesRegex(
                    SystemExit,
                    "Temperature is a summary-only field; use "
                    "'armstat-plot summary --preset temp'",
                ):
                    armstat_loader.resolve_field_name(
                        requested, ["freq", "busy_percent"]
                    )
        with self.assertRaisesRegex(
            SystemExit, "Use --list-fields to inspect fields available"
        ):
            armstat_loader.resolve_field_name("bogus", ["freq"])

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cpu_path = self.write_json(
                root, "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "busy_percent": 2.0,
                }]),
            )
            for field, pattern in (
                ("frq", r"Did you mean 'freq'\?"),
                ("temp", "Temperature is a summary-only field"),
                ("temp4", "Temperature is a summary-only field"),
                ("temp15", "Temperature is a summary-only field"),
                ("vdie0", "Temperature is a summary-only field"),
                ("temp_vdie3", "Temperature is a summary-only field"),
                ("idle", r"Did you mean 'idle_percent'\?"),
                ("irq", "per-CPU IRQ needs 'armstat -s sysstat'"),
            ):
                with self.subTest(field=field):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(cpu_path), "--y", field],
                        "plot_cpu_series",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertRegex(str(exc), pattern)
                    self.assertFalse(render.called)
            summary_path = self.write_json(
                root, "summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {"freq": 2200.0, "power00": 120000.0},
                }],
            )
            for field, pattern in (
                ("irq", "For summary interrupts use 'interrupts'"),
                ("temp", "Temperature is a summary-only field"),
                ("temp4", "Temperature is a summary-only field"),
                ("temp15", "Temperature is a summary-only field"),
                ("frq", r"Did you mean 'freq'\?"),
            ):
                with self.subTest(summary_field=field):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_sum,
                        [str(summary_path), "--y", field],
                        "plot_summary",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertRegex(str(exc), pattern)
                    self.assertFalse(render.called)
            summary_irq_path = self.write_json(
                root, "summary-irq.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {"freq": 2200.0, "interrupts": 456.0},
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_irq_path), "--y", "irq"],
                "plot_summary",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("Did you mean 'interrupts'?", str(exc))
            self.assertFalse(render.called)

            summary_temp_path = self.write_json(
                root, "summary-temp-all.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0,
                        **{
                            f"temp{index}": 40.0 + index
                            for index in range(16)
                        },
                    },
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_temp_path), "--y", "temp"],
                "plot_summary",
            )
            self.assertIsInstance(exc, SystemExit)
            message = str(exc)
            self.assertNotIn("Did you mean", message)
            self.assertIn(
                "Available temperature fields: "
                + ", ".join(f"temp{index}" for index in range(16))
                + ".",
                message,
            )
            self.assertFalse(render.called)

            # Legacy vdie/temp_vdie spellings still select temp0..temp3.
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [
                    str(summary_temp_path),
                    "--y", "vdie0", "--y2", "temp_vdie3",
                ],
                "plot_summary",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], ["temp0"])
            self.assertEqual(args[2], ["temp3"])
            self.assertEqual(args[4], "Temp1 vs Temp4")

    def test_export_field_availability_and_missing_value_errors(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary_path = self.write_json(
                root, "summary-null.json",
                [
                    {
                        "schema_version": 9, "interval": 1,
                        "timestamp": self.BASE,
                        "timestamp_ns": self.BASE * self.NS,
                        "summary": {"freq": 2200.0, "busy_percent": 1.0},
                    },
                    {
                        "schema_version": 9, "interval": 2,
                        "timestamp": self.BASE + 1,
                        "timestamp_ns": (self.BASE + 1) * self.NS,
                        "summary": {"freq": None, "busy_percent": 2.0},
                    },
                ],
            )
            series = armstat_loader.load_summary_series(
                summary_path, "2:2", fields=["freq"]
            )
            self.assertEqual(series.numeric_fields, [])
            self.assertIn("freq", series.available_fields)
            self.assertIn("busy_percent", series.available_fields)

            summary_csv = root / "summary-null.csv"
            summary_csv.write_text(
                "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,"
                "Scope,freq,busy_percent\n"
                f"9,1,{self.BASE},{self.BASE * self.NS},"
                "2026-03-28T10:40:00+08:00,SUM,2200.0,1.0\n"
                f"9,2,{self.BASE + 1},{(self.BASE + 1) * self.NS},"
                "2026-03-28T10:40:01+08:00,SUM,,2.0\n",
                encoding="utf-8",
            )
            csv_series = armstat_loader.load_summary_series(
                summary_csv, "2:2", fields=["freq"]
            )
            self.assertEqual(csv_series.numeric_fields, [])
            self.assertIn("freq", csv_series.available_fields)
            self.assertIn("busy_percent", csv_series.available_fields)

            cpu_path = self.write_json(
                root, "cpu-null.json",
                self.cpu_export([
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2200.0, "busy_percent": 2.0},
                    {"cpu": 1, "package": 0, "core": 1, "node": 0,
                     "freq": None, "busy_percent": 3.0},
                ]),
            )
            cpus = armstat_loader.load_cpu_series(
                cpu_path, cpu_filter=[1], fields=["freq"]
            )
            self.assertEqual(cpus.numeric_fields, [])
            self.assertIn("freq", cpus.available_fields)
            self.assertIn("busy_percent", cpus.available_fields)

            cpu_csv = root / "cpu-null.csv"
            cpu_csv.write_text(
                "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,"
                "CPU,package,core,node,freq,busy_percent\n"
                f"9,1,{self.BASE},{self.BASE * self.NS},"
                "2026-03-28T10:40:00+08:00,0,0,0,0,2200.0,2.0\n"
                f"9,1,{self.BASE},{self.BASE * self.NS},"
                "2026-03-28T10:40:00+08:00,1,0,1,0,,3.0\n",
                encoding="utf-8",
            )
            csv_cpus = armstat_loader.load_cpu_series(
                cpu_csv, cpu_filter=[1], fields=["freq"]
            )
            self.assertEqual(csv_cpus.numeric_fields, [])
            self.assertIn("freq", csv_cpus.available_fields)
            self.assertIn("busy_percent", csv_cpus.available_fields)

            for arguments in (["--y", "freq"], ["--preset", "freq"]):
                with self.subTest(summary_arguments=arguments):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_sum,
                        [str(summary_path), *arguments,
                         "--start-time", str(self.BASE + 1),
                         "--end-time", str(self.BASE + 1)],
                        "plot_summary",
                    )
                    self.assertRegex(
                        str(exc),
                        "Field 'freq' has no numeric values for the selected "
                        "samples and time range",
                    )
                    self.assertFalse(render.called)
            for arguments in (["--y", "freq"], ["--preset", "freq"]):
                with self.subTest(cpu_arguments=arguments):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(cpu_path), *arguments,
                         "--cpu", "1"],
                        "plot_cpu_series",
                    )
                    self.assertRegex(
                        str(exc),
                        "Field 'freq' has no numeric values for the selected "
                        "CPUs and sample range",
                    )
                    self.assertFalse(render.called)

    def test_field_errors_do_not_suggest_different_metrics(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary_path = self.write_json(
                root, "default-summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0,
                        "busy_percent": 1.0,
                        "power00": 120000.0,
                    },
                }],
            )
            for field, hint in (
                ("total_busy_percent", "armstat -S -s idle"),
                ("any_busy_min_percent", "armstat -S -s idle"),
                ("idle_percent", "armstat -S -s idle"),
                ("soft_interrupts", "armstat -S -s sysstat"),
            ):
                with self.subTest(summary_field=field):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_sum,
                        [str(summary_path), "--y", field],
                        "plot_summary",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertNotIn("Did you mean", str(exc))
                    self.assertIn(hint, str(exc))
                    self.assertFalse(render.called)

            cpu_path = self.write_json(
                root, "cpu-basic.json",
                self.cpu_export([
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2200.0, "busy_percent": 2.0},
                ]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--y", "lpi0"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertNotIn("Did you mean", str(exc))
            self.assertIn("Capture with 'armstat -s cpu,idle", str(exc))
            self.assertFalse(render.called)

            temp_path = self.write_json(
                root, "summary-temp.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {"freq": 2200.0, "temp0": 45.0},
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(temp_path), "--y", "temp1"],
                "plot_summary",
            )
            self.assertRegex(str(exc), r"Did you mean 'temp0'\?")
            self.assertNotIn("summary-only", str(exc))
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--y", "temp_v"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertNotIn("Did you mean", str(exc))
            self.assertFalse(render.called)

            for field in ("lpi0_usage", "idle_state_usage0"):
                with self.subTest(cpu_usage=field):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(cpu_path), "--y", field],
                        "plot_cpu_series",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertIn("armstat -s idle-usage", str(exc))
                    self.assertNotIn("armstat -s cpu,idle", str(exc))
                    self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--y", "lpi0_usage"],
                "plot_summary",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("CPU-only idle-usage field", str(exc))
            self.assertIn("armstat -s idle-usage", str(exc))
            self.assertFalse(render.called)

            with self.assertRaises(SystemExit) as context:
                armstat_loader.resolve_field_name(
                    "lpi", [f"lpi{index}" for index in range(8)]
                )
            self.assertNotIn("Did you mean", str(context.exception))
            with self.assertRaises(SystemExit) as context:
                armstat_loader.resolve_field_name(
                    "temp", ["temp0", "temp1", "temp2", "temp3"]
                )
            message = str(context.exception)
            self.assertNotIn("Did you mean", message)
            self.assertIn(
                "Available temperature fields: temp0, temp1, temp2, temp3.",
                message,
            )
            all_temps = [f"temp{index}" for index in range(16)]
            with self.assertRaises(SystemExit) as context:
                armstat_loader.resolve_field_name("temp", all_temps)
            message = str(context.exception)
            self.assertNotIn("Did you mean", message)
            self.assertIn(
                "Available temperature fields: "
                + ", ".join(all_temps) + ".",
                message,
            )
            with self.assertRaises(SystemExit) as context:
                armstat_loader.resolve_field_name("temp16", all_temps)
            message = str(context.exception)
            self.assertNotIn("Did you mean", message)
            self.assertIn(
                "Available temperature fields: temp0, temp1, ", message
            )

    def test_mem_bw_removed_from_cli_fields_presets_and_overview(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary_path = self.write_json(
                root, "summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0,
                        "power00": 120000.0,
                        "busy_percent": 12.0,
                    },
                }],
            )
            cpu_path = self.write_json(
                root, "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "busy_percent": 2.0,
                }]),
            )
            for module, path, target in (
                (plot_sum, summary_path, "plot_summary"),
                (plot_cpu, cpu_path, "plot_cpu_series"),
            ):
                for field in ("mem_bw", "membw"):
                    with self.subTest(
                        module=module.__name__, field=field
                    ):
                        exc, render, _stdout, stderr = self.run_main(
                            module, [str(path), "--y", field], target
                        )
                        self.assertIsInstance(exc, SystemExit)
                        message = str(exc)
                        self.assertIn(f"Unknown field '{field}'", message)
                        self.assertNotIn("Did you mean", message)
                        self.assertNotIn("Capture with", message)
                        self.assertFalse(render.called)
                        self.assertNotIn("MemBW", stderr)
            for module, path, target in (
                (plot_sum, summary_path, "plot_summary"),
                (plot_cpu, cpu_path, "plot_cpu_series"),
            ):
                with self.subTest(preset_module=module.__name__):
                    exc, render, _stdout, stderr = self.run_main(
                        module, [str(path), "--preset", "membw"], target
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertEqual(exc.code, 2)
                    self.assertFalse(render.called)
                    self.assertIn("invalid choice: 'membw'", stderr)

            legacy_path = self.write_json(
                root, "legacy-summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0,
                        "busy_percent": 12.0,
                        "mem_bw": 1234.5,
                    },
                }],
            )
            exc, render, _stdout, stderr = self.run_main(
                plot_sum, [str(legacy_path)], "plot_summary"
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], ["freq"])
            self.assertEqual(args[2], ["busy_percent"])
            self.assertEqual(args[4], "Summary Overview")
            self.assertIn(
                "Warning: default summary overview skipped unavailable "
                "fields: Power, Temp, IPC.",
                stderr,
            )
            self.assertNotIn("MemBW", stderr)
            self.assertNotIn("mem_bw", stderr)

    def test_summary_comparison_reports_data_gaps_per_input(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            def write_summary(name, summary):
                return self.write_json(
                    root, name,
                    [{
                        "schema_version": 9, "interval": 1,
                        "timestamp": self.BASE,
                        "timestamp_ns": self.BASE * self.NS,
                        "summary": summary,
                    }],
                )

            full = write_summary(
                "full.json", {
                    "freq": 2200.0, "temp0": 45.0, "temp1": None,
                    "temp4": 49.0, "temp15": 60.0,
                }
            )
            gap = write_summary(
                "gap.json", {
                    "freq": None, "temp0": None, "temp1": None,
                    "temp4": None, "temp15": None,
                }
            )
            gap_more = write_summary(
                "gap-more.json",
                {
                    "freq": None, "temp0": None, "temp1": None,
                    "temp2": None, "temp4": None, "temp15": None,
                },
            )

            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--y", "freq",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            self.assertTrue(render.called)
            self.assertIn(
                "Warning: skipping summary 'freq' lines with no numeric "
                "data: B",
                stderr,
            )

            # B exports temp0/temp1 keys but both are null in the window; the
            # explicit field is still resolved and only B's line is skipped.
            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--y", "temp0",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            self.assertTrue(render.called)
            self.assertIn(
                "Warning: skipping summary 'temp0' lines with no numeric "
                "data: B",
                stderr,
            )
            args = render.call_args.args
            self.assertEqual(args[2], ["temp0"])
            self.assertEqual(args[3], [])

            # High temperature slots follow the same per-input gap handling.
            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--y", "temp15",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            self.assertTrue(render.called)
            self.assertIn(
                "Warning: skipping summary 'temp15' lines with no numeric "
                "data: B",
                stderr,
            )
            args = render.call_args.args
            self.assertEqual(args[2], ["temp15"])
            self.assertEqual(args[3], [])

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(gap), str(gap_more), "--y", "freq",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertRegex(
                str(exc),
                "Field 'freq' has no numeric values in the selected samples "
                "and time range of any input",
            )
            self.assertFalse(render.called)

    def test_preset_missing_field_capture_hints(self):
        def cpu_series(fields):
            return plot_cpu.CpuSeriesData(
                x_values=[1], x_label="sample",
                samples=[{0: {field: 1.0 for field in fields}}],
                cpu_ids=[0], numeric_fields=list(fields),
            )

        def summary_series(fields):
            return plot_sum.SeriesData(
                x_values=[1], x_label="sample",
                rows=[{field: 1.0 for field in fields}],
                numeric_fields=list(fields),
            )

        cpu_cases = (
            ("freq", ("busy_percent",),
             "Capture with 'armstat --with-cpu"),
            ("busy", ("freq",),
             "Capture with 'armstat --with-cpu"),
            ("ipc", ("freq",), "Capture PMU events"),
            ("hotspot", ("freq",),
             "Capture with 'armstat --with-cpu"),
        )
        for preset, fields, hint in cpu_cases:
            with self.subTest(preset=preset):
                with self.assertRaisesRegex(SystemExit, hint) as context:
                    plot_cpu.resolve_preset(cpu_series(fields), preset)
                message = str(context.exception)
                self.assertIn(preset, message)
                self.assertIn("Use --list-fields", message)
        for preset, fields, hint in (
            ("freq", ("busy_percent",), "Capture with 'armstat -S -f json"),
            ("power", ("freq",), "Capture with 'armstat -S -f json"),
            ("busy", ("freq",), "Capture with 'armstat -S -f json"),
            ("ipc", ("freq",), "Capture PMU events"),
        ):
            with self.subTest(summary_preset=preset):
                with self.assertRaisesRegex(SystemExit, hint) as context:
                    if preset == "throttle":
                        plot_sum.resolve_preset_panels(
                            summary_series(fields), preset
                        )
                    else:
                        plot_sum.resolve_preset(
                            summary_series(fields), preset
                        )
                message = str(context.exception)
                self.assertIn(preset, message)
                self.assertIn("Use --list-fields", message)
        for preset in ("temp",):
            with self.subTest(temp_preset=preset):
                with self.assertRaisesRegex(
                    SystemExit,
                    "does not contain any summary temperature field",
                ) as context:
                    if preset == "throttle":
                        plot_sum.resolve_preset_panels(
                            summary_series(["power00", "freq"]), preset
                        )
                    else:
                        plot_sum.resolve_preset(
                            summary_series(["power00"]), preset
                        )
                self.assertIn("temperature sensors", str(context.exception))
                self.assertIn("temp0..temp15", str(context.exception))

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cpu_path = self.write_json(
                root, "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0,
                }]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--preset", "ipc"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("Capture PMU events", str(exc))
            self.assertFalse(render.called)
            summary_path = self.write_json(
                root, "summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {"freq": 2200.0},
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--preset", "throttle"],
                "plot_summary",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], ["freq"])
            self.assertEqual(args[4], "Throttle")
            self.assertIn(
                "Warning: throttle preset skipped unavailable fields: "
                "Power, Temp, IPC, Busy%.",
                _stderr,
            )

    def test_summary_busy_and_throttle_presets(self):
        busy_series = plot_sum.SeriesData(
            x_values=[1], x_label="sample",
            rows=[{"busy_percent": 12.0}],
            numeric_fields=["busy_percent"],
        )
        left, right, title = plot_sum.resolve_preset(busy_series, "busy")
        self.assertEqual(left, ["busy_percent"])
        self.assertEqual(right, [])
        self.assertEqual(title, "Busy%")

        throttle_series = plot_sum.SeriesData(
            x_values=[1], x_label="sample",
            rows=[{
                "freq": 2200.0, "temp0": 45.0, "temp1": 46.0,
                "temp4": 49.0, "temp15": 60.0,
                "power02": 120002.0, "power00": 120000.0,
                "power05": 120005.0, "ipc": 1.4,
                "busy_percent": 12.0,
            }],
            numeric_fields=[
                "freq", "temp0", "temp1", "temp4", "temp15", "power02",
                "power00", "power05", "ipc", "busy_percent",
            ],
        )
        panels, title = plot_sum.resolve_preset_panels(
            throttle_series, "throttle"
        )
        self.assertEqual(
            panels,
            [["freq"], ["power00", "power02", "power05"],
             ["temp0", "temp1", "temp4", "temp15"], ["ipc"],
             ["busy_percent"]],
        )
        self.assertEqual(title, "Throttle")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            busy_path = self.write_json(
                root, "busy.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {"busy_percent": 12.0},
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(busy_path), "--preset", "busy"],
                "plot_summary",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], ["busy_percent"])
            self.assertEqual(args[2], [])
            self.assertEqual(args[4], "Busy%")

            throttle_path = self.write_json(
                root, "throttle.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0, "temp0": 45.0, "temp1": 46.0,
                        "temp4": 49.0, "temp15": 60.0,
                        "power02": 120002.0, "power00": 120000.0,
                        "power05": 120005.0, "ipc": 1.4,
                        "busy_percent": 12.0,
                    },
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(throttle_path), "--preset", "throttle"],
                "plot_summary_panels",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(
                args[1],
                [["freq"], ["power00", "power02", "power05"],
                 ["temp0", "temp1", "temp4", "temp15"], ["ipc"],
                 ["busy_percent"]],
            )
            self.assertEqual(args[3], "Throttle")
            self.assertEqual(
                args[2], root / "throttle__preset_throttle.png"
            )

    def test_cpu_ipc_and_hotspot_presets(self):
        ipc_series = plot_cpu.CpuSeriesData(
            x_values=[1], x_label="sample",
            samples=[{0: {"freq": 2200.0, "ipc": 1.4}}],
            cpu_ids=[0], numeric_fields=["freq", "ipc"],
        )
        left, right, title = plot_cpu.resolve_preset(ipc_series, "ipc")
        self.assertEqual(left, "ipc")
        self.assertIsNone(right)
        self.assertEqual(title, "CPU IPC")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ipc_path = self.write_json(
                root, "ipc.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "ipc": 1.4,
                }]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ipc_path), "--preset", "ipc"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[2], "ipc")
            self.assertIsNone(args[3])
            self.assertEqual(args[5], "CPU IPC")

            hotspot_path = self.write_json(
                root, "hotspot.json",
                self.cpu_export([
                    {
                        "cpu": cpu, "package": 0, "core": cpu, "node": 0,
                        "freq": 2000.0 + cpu,
                        "busy_percent": 10.0 + cpu,
                    }
                    for cpu in range(10)
                ]),
            )
            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(hotspot_path), "--preset", "hotspot"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], list(range(2, 10)))
            self.assertEqual(args[2], "busy_percent")
            self.assertEqual(args[3], "freq")
            self.assertEqual(
                args[5],
                "CPU Hotspot (top 8 of 10 CPUs by max)",
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(hotspot_path), "--preset", "hotspot",
                 "-c", "0-9"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(10)))
            self.assertIn(
                "top 10 of 10 CPUs", render.call_args.args[5]
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(hotspot_path), "--preset", "hotspot",
                 "--group-by", "core"],
                "plot_group_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(len(render.call_args.args[1]), 10)

            partial_path = self.write_json(
                root, "partial-cpu.json",
                self.cpu_export([
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2000.0, "ipc": 1.0},
                    {"cpu": 1, "package": 0, "core": 1, "node": 0,
                     "ipc": 2.0},
                ]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(partial_path), "-c", "core"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], [0, 1])
            self.assertEqual(render.call_args.args[2], "freq")
            self.assertEqual(render.call_args.args[3], "ipc")
            self.assertNotIn("Warning", stderr)

    def test_no_numeric_field_error_lists_presets_and_help_epilogs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cpu_path = self.write_json(
                root, "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                }]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu, [str(cpu_path)], "plot_cpu_series"
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "numeric data for the CPU overview",
                str(exc),
            )
            self.assertFalse(render.called)
            summary_path = self.write_json(
                root, "summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {},
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum, [str(summary_path)], "plot_summary"
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "numeric data for the summary overview",
                str(exc),
            )
            self.assertFalse(render.called)

        for script, phrases in (
            ("plot_cpu.py", (
                "Common tasks:",
                "Preset captures:",
                "Selection and limits:",
                "Extensions (optional):",
                "Time window:",
                "CPU rows never carry temperature",
                "summary temp0..temp15",
                "armstat-plot summary --preset temp",
                "Select CPUs like armstat -c",
                "representatives, not aggregation",
                "With no --preset/--y",
                "plots with more than 8 CPUs",
                "--top N",
                "rank by max of the primary field",
                "estimated line count",
                "hotspot",
                "--raw-labels",
                "Multiple INPUTs",
                "--last",
            )),
            ("plot_sum.py", (
                "Common tasks:",
                "Preset captures:",
                "Extensions (optional):",
                "Time window:",
                "throttle",
                "With no --preset/--y",
                "default overview fields",
                "--stats",
                "--raw-labels",
                "whole-second --end-time includes that entire second",
                "Temperature is a summary-only field",
                "temp0..temp15 / Temp1..Temp16",
                "--last",
            )),
        ):
            with self.subTest(script=script):
                result = subprocess.run(
                    [sys.executable, str(SCRIPTS / script), "--help"],
                    cwd=ROOT, capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                for phrase in phrases:
                    self.assertIn(phrase, result.stdout)

    def test_group_by_topology_hint_and_rank_by_behavior(self):
        def series(fields):
            return plot_cpu.CpuSeriesData(
                x_values=[1], x_label="sample",
                samples=[{0: {field: 1.0 for field in fields}}],
                cpu_ids=[0], numeric_fields=list(fields),
            )

        with self.assertRaisesRegex(
            SystemExit,
            "Could not derive any CPU groups for --group-by core",
        ) as context:
            plot_cpu.build_cpu_groups(series(["freq"]), [0], "core")
        message = str(context.exception)
        self.assertIn(
            "numeric topology field(s) package and core", message
        )
        self.assertIn("Capture with 'armstat --with-cpu'", message)
        with self.assertRaisesRegex(
            SystemExit, r"numeric topology field\(s\) node"
        ):
            plot_cpu.build_cpu_groups(series(["freq"]), [0], "node")

        partial_topology = plot_cpu.CpuSeriesData(
            x_values=[1], x_label="sample",
            samples=[{
                0: {"freq": 1.0, "package": 0, "core": 0, "node": 0},
                1: {"freq": 2.0, "package": 0, "node": 0},
            }],
            cpu_ids=[0, 1],
            numeric_fields=["freq", "package", "core", "node"],
        )
        with self.assertRaisesRegex(
            SystemExit, r"missing for CPU\(s\) 1"
        ):
            plot_cpu.build_cpu_groups(
                partial_topology, [0, 1], "core"
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            no_topo = self.write_json(
                root, "no-topology.json",
                self.cpu_export([{"cpu": 0, "freq": 2200.0}]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(no_topo), "--y", "freq", "--group-by", "core"],
                "plot_group_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("Capture with 'armstat --with-cpu'", str(exc))
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(no_topo), "--y", "freq", "--rank-by", "max"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "--rank-by is only meaningful together with --top.",
                str(exc),
            )
            self.assertFalse(render.called)

            topo = self.write_json(
                root, "topology.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0,
                }]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(topo), "--y", "freq", "--rank-by", "max",
                 "--top", "1"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], [0])

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(topo), "--y", "freq", "--aggregate", "max"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertRegex(
                str(exc),
                "--aggregate is only meaningful together with --group-by",
            )
            self.assertFalse(render.called)

    def test_cpu_filter_grammar_ranges_and_errors(self):
        self.assertIsNone(plot_cpu.parse_cpu_list(None))
        self.assertEqual(plot_cpu.parse_cpu_list("0-3"), [0, 1, 2, 3])
        self.assertEqual(plot_cpu.parse_cpu_list("0..3"), [0, 1, 2, 3])
        self.assertEqual(plot_cpu.parse_cpu_list("0 .. 3"), [0, 1, 2, 3])
        self.assertEqual(
            plot_cpu.parse_cpu_list("0, 1, 4..7"), [0, 1, 4, 5, 6, 7]
        )
        self.assertEqual(plot_cpu.parse_cpu_list("1023"), [1023])
        self.assertEqual(plot_cpu.parse_cpu_list("2-2"), [2])

        for expr, pattern in (
            ("3-0", "ascending"),
            ("3..0", "ascending"),
            ("", "at least one CPU ID"),
            ("  ", "at least one CPU ID"),
            (",1", "empty list item"),
            ("1,", "empty list item"),
            ("1,,2", "empty list item"),
            ("0-3,", "empty list item"),
            ("0-1..3", "Invalid -c/--cpu token"),
            ("0..3-5", "Invalid -c/--cpu token"),
            ("0-1-3", "Invalid -c/--cpu token"),
            ("0...3", "Invalid -c/--cpu token"),
            ("-1", "Invalid -c/--cpu token"),
            ("a", "Invalid -c/--cpu token"),
            ("1024", "between 0 and 1023"),
            ("0-1024", "between 0 and 1023"),
            ("1023-1024", "between 0 and 1023"),
            ("core", "must be used alone"),
            ("0,core", "must be used alone, without CPU IDs"),
            ("core,package", "must be used alone, without CPU IDs"),
        ):
            with self.subTest(expr=expr):
                with self.assertRaisesRegex(SystemExit, pattern):
                    plot_cpu.parse_cpu_list(expr)
        self.assertEqual(plot_cpu.cpu_filter_keyword(" CORE "), "core")
        self.assertEqual(
            plot_cpu.cpu_filter_keyword("package"), "package"
        )
        self.assertIsNone(plot_cpu.cpu_filter_keyword("0,core"))

        with tempfile.TemporaryDirectory() as tmpdir:
            path = self.write_json(
                Path(tmpdir), "cpus.json",
                self.cpu_export([
                    {
                        "cpu": cpu, "package": 0, "core": cpu,
                        "node": 0, "freq": 2000.0 + cpu,
                    }
                    for cpu in range(4)
                ]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(path), "--y", "freq", "--cpu", "0..2"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], [0, 1, 2])

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(path), "--y", "freq", "-c", "0,2"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], [0, 2])

            exc, render, _stdout, cli_stderr = self.run_main(
                plot_cpu,
                [str(path), "--y", "freq", "--cpu-filter", "0"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertEqual(exc.code, 2)
            self.assertIn(
                "unrecognized arguments: --cpu-filter", cli_stderr
            )
            self.assertFalse(render.called)

            for expr, pattern in (
                ("3-0", "ascending"),
                ("1024", "between 0 and 1023"),
                ("0-1..3", "Invalid -c/--cpu token"),
                ("0,core", "must be used alone"),
            ):
                with self.subTest(cli_filter=expr):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(path), "--y", "freq",
                         "--cpu", expr],
                        "plot_cpu_series",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertRegex(str(exc), pattern)
                    self.assertFalse(render.called)

    def test_cpu_filter_missing_ids_warn_and_skip(self):
        def series(cpu_ids):
            return plot_cpu.CpuSeriesData(
                x_values=[1], x_label="sample",
                samples=[{
                    cpu: {"freq": 2000.0 + cpu} for cpu in cpu_ids
                }],
                cpu_ids=list(cpu_ids),
                numeric_fields=["freq"],
            )

        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            selected = plot_cpu.select_cpu_ids(series([0, 1, 2]), "0,9")
        self.assertEqual(selected, [0])
        self.assertIn(
            "requested CPU IDs not present in this export: 9",
            stderr.getvalue(),
        )
        with self.assertRaisesRegex(
            SystemExit, "does not match any CPU in the export"
        ):
            plot_cpu.select_cpu_ids(series([0, 1, 2]), "9")

        sources = [Path("first.json"), Path("second.json")]
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            common = plot_cpu.select_comparison_cpu_ids(
                [series([0, 1]), series([1, 2])], sources, "0,1,9"
            )
        self.assertEqual(common, [1])
        warnings = stderr.getvalue()
        self.assertIn("not present in first.json: 9", warnings)
        self.assertIn("not present in second.json: 0,9", warnings)

        with tempfile.TemporaryDirectory() as tmpdir:
            path = self.write_json(
                Path(tmpdir), "cpus.json",
                self.cpu_export([
                    {"cpu": 0, "package": 0, "core": 0, "node": 0,
                     "freq": 2200.0},
                    {"cpu": 1, "package": 0, "core": 1, "node": 0,
                     "freq": 2300.0},
                ]),
            )
            exc, render, _stdout, cli_stderr = self.run_main(
                plot_cpu,
                [str(path), "--y", "freq", "--cpu", "0,9"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], [0])
            self.assertIn(
                "requested CPU IDs not present in this export: 9",
                cli_stderr,
            )

    def test_cpu_filter_keywords_select_representatives_from_topology(self):
        rows = [
            {"cpu": 0, "package": 0, "core": 0, "node": 0,
             "freq": 2000.0, "busy_percent": 20.0},
            {"cpu": 1, "package": 0, "core": 0, "node": 0,
             "freq": 2100.0, "busy_percent": 21.0},
            {"cpu": 2, "package": 0, "core": 1, "node": 0,
             "freq": 2200.0, "busy_percent": 22.0},
            {"cpu": 64, "package": 1, "core": 0, "node": 0,
             "freq": 2300.0, "busy_percent": 23.0},
            {"cpu": 65, "package": 1, "core": 0, "node": 0,
             "freq": 2400.0, "busy_percent": 24.0},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = self.write_json(
                root, "cpus.json", self.cpu_export(rows)
            )
            series = plot_cpu.load_cpu_series(path)
            self.assertEqual(
                plot_cpu.select_representative_cpu_ids(series, "core"),
                [0, 2, 64],
            )
            self.assertEqual(
                plot_cpu.select_representative_cpu_ids(series, "package"),
                [0, 64],
            )
            self.assertEqual(
                plot_cpu.select_cpu_ids(series, "core"), [0, 2, 64]
            )
            for keyword, expected_ids, filename in (
                ("core", [0, 2, 64], "cpus__cpu0-64_3cpus__freq.png"),
                ("PACKAGE", [0, 64], "cpus__cpu0-64_2cpus__freq.png"),
            ):
                with self.subTest(keyword=keyword):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(path), "--y", "freq",
                         "--cpu", keyword],
                        "plot_cpu_series",
                    )
                    self.assertIsNone(exc)
                    self.assertEqual(
                        render.call_args.args[1], expected_ids
                    )
                    self.assertEqual(
                        render.call_args.args[4], root / filename
                    )

            other = self.write_json(
                root, "other.json", self.cpu_export(rows)
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(path), str(other), "--y", "freq",
                 "--cpu", "core"],
                "plot_cpu_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("only supports a single input", str(exc))
            self.assertFalse(render.called)

            for keyword in ("core", "package"):
                with self.subTest(mixed_keyword=keyword):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(path), "--y", "freq",
                         "--cpu", f"0,{keyword}"],
                        "plot_cpu_series",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertIn("must be used alone", str(exc))
                    self.assertFalse(render.called)

            no_topology = self.write_json(
                root, "no-topology.json",
                self.cpu_export([
                    {"cpu": 0, "freq": 2200.0},
                    {"cpu": 1, "freq": 2300.0},
                ]),
            )
            no_topo_series = plot_cpu.load_cpu_series(no_topology)
            for keyword, field_text in (
                ("core", "package/core"),
                ("package", "package"),
            ):
                with self.subTest(missing_topology=keyword):
                    with self.assertRaisesRegex(
                        SystemExit,
                        f"topology field\\(s\\) {field_text} are missing",
                    ) as context:
                        plot_cpu.select_representative_cpu_ids(
                            no_topo_series, keyword
                        )
                    self.assertIn(
                        "Capture with 'armstat --with-cpu'",
                        str(context.exception),
                    )
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(no_topology), "--y", "freq",
                         "--cpu", keyword],
                        "plot_cpu_series",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertIn("topology field(s)", str(exc))
                    self.assertIn(
                        "Capture with 'armstat --with-cpu'", str(exc)
                    )
                    self.assertFalse(render.called)

    def test_cpu_explicit_selection_and_line_guard(self):
        self.assertEqual(plot_cpu.DEFAULT_CPU_PLOT_LIMIT, 8)
        rows = [
            {
                "cpu": cpu, "package": cpu // 2, "core": cpu,
                "node": cpu // 2, "freq": 2000.0 + cpu,
                "busy_percent": 10.0 + cpu,
            }
            for cpu in range(10)
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ten = self.write_json(root, "ten.json", self.cpu_export(rows))

            exc, render, _stdout, stderr = self.run_main(
                plot_cpu, [str(ten)],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(2, 10)))
            self.assertEqual(
                render.call_args.args[4],
                root / "ten__top8_cpu2-9_8cpus__overview.png",
            )
            self.assertEqual(
                render.call_args.args[5],
                "CPU Overview (top 8 of 10 CPUs by max Busy%)",
            )
            self.assertIn(
                "Warning: default CPU overview skipped unavailable fields: "
                "IPC.",
                stderr,
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu, [str(ten), "--y", "freq"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(2, 10)))
            self.assertEqual(
                render.call_args.args[4],
                root / "ten__top8_cpu2-9_8cpus__freq.png",
            )
            self.assertEqual(
                render.call_args.args[5],
                "CPU Freq (top 8 of 10 CPUs by avg Freq)",
            )

            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--cpu", "0-9"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(10)))
            self.assertEqual(
                render.call_args.args[4],
                root / "ten__cpu0-9_10cpus__freq.png",
            )
            self.assertEqual(render.call_args.args[5], "CPU Freq")
            self.assertNotIn("Warning", stderr)

            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--top", "8"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(2, 10)))
            self.assertEqual(
                render.call_args.args[4],
                root / "ten__top8_cpu2-9_8cpus__freq.png",
            )
            self.assertEqual(
                render.call_args.args[5],
                "CPU Freq (top 8 of 10 CPUs by avg Freq)",
            )
            self.assertNotIn("Warning", stderr)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--top", "9"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(1, 10)))
            self.assertEqual(
                render.call_args.args[5],
                "CPU Freq (top 9 of 10 CPUs by avg Freq)",
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--group-by", "core"],
                "plot_group_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(len(render.call_args.args[1]), 10)
            self.assertEqual(
                render.call_args.args[5],
                root / "ten__core_10groups__freq.png",
            )
            self.assertEqual(render.call_args.args[6], "CPU Freq by core")

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--group-by", "core",
                 "--aggregate", "max", "--top", "4"],
                "plot_group_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(len(render.call_args.args[1]), 4)
            self.assertEqual(
                render.call_args.args[5],
                root / "ten__top4_core_4groups__freq.png",
            )
            self.assertEqual(
                render.call_args.args[6],
                "CPU Freq by core (top 4 of 10 groups by avg Freq)",
            )

            thirteen = self.write_json(
                root, "thirteen.json",
                self.cpu_export([
                    {
                        "cpu": cpu, "package": 0, "core": cpu, "node": 0,
                        "freq": 2000.0 + cpu,
                        "busy_percent": 10.0 + cpu,
                    }
                    for cpu in range(13)
                ]),
            )
            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(thirteen), "--y", "freq", "--y2", "busy_percent",
                 "--cpu", "0-12"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertIn(
                "Warning: this plot can draw up to 26 lines "
                "(13 CPUs × 1 input(s) × 2 field(s))",
                stderr,
            )

            exc, render, _stdout, cli_stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--max-cpus", "4"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertEqual(exc.code, 2)
            self.assertIn("unrecognized arguments: --max-cpus", cli_stderr)
            self.assertFalse(render.called)

    def test_summary_comparison_warns_above_line_limit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            values = {f"temp{slot}": 40.0 + slot for slot in range(16)}
            first = self.write_json(root, "first.json", [{
                "schema_version": 9, "interval": 1,
                "timestamp": self.BASE, "summary": values,
            }])
            second = self.write_json(root, "second.json", [{
                "schema_version": 9, "interval": 1,
                "timestamp": self.BASE + 1, "summary": values,
            }])
            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(first), str(second), "--preset", "temp",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            self.assertTrue(render.called)
            self.assertIn("Warning: this comparison can draw up to 32 lines",
                          stderr)

    def test_cpu_comparison_limits(self):
        rows = [
            {
                "cpu": cpu, "package": 0, "core": cpu, "node": 0,
                "freq": 2000.0 + cpu,
                "busy_percent": 10.0 + cpu,
            }
            for cpu in range(10)
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ten = self.write_json(root, "ten.json", self.cpu_export(rows))
            ten2 = self.write_json(root, "ten2.json", self.cpu_export(rows))

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), str(ten2), "--y", "freq"],
                "plot_cpu_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "The comparison contains 10 common CPUs, exceeding the "
                "comparison limit of 8.",
                str(exc),
            )
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), str(ten2), "--y", "freq",
                 "--cpu", "0-7"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[2], list(range(8)))
            self.assertEqual(
                render.call_args.args[6], "CPU Freq — comparison"
            )

            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(ten), str(ten2), "--y", "freq", "--y2", "busy_percent",
                 "--cpu", "0-7"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            self.assertIn(
                "Warning: this plot can draw up to 32 lines "
                "(8 CPUs × 2 input(s) × 2 field(s))",
                stderr,
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten)] * 5 + ["--y", "freq"],
                "plot_cpu_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "Comparison supports at most 4 inputs.", str(exc)
            )
            self.assertFalse(render.called)

    def test_default_overviews_and_base_presets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            all_temps = [f"temp{index}" for index in range(16)]
            summary_path = self.write_json(
                root, "summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0, "power02": 100002.0,
                        "power00": 100000.0, "power05": 100005.0,
                        **{
                            f"temp{index}": 45.0 + index
                            for index in range(16)
                        },
                        "busy_percent": 10.0, "ipc": 1.4,
                    },
                }],
            )
            exc, render, _stdout, stderr = self.run_main(
                plot_sum, [str(summary_path)], "plot_summary_panels"
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(
                args[1],
                [["freq"], ["power00", "power02", "power05"],
                 all_temps, ["ipc"], ["busy_percent"]],
            )
            self.assertEqual(args[3], "Summary Overview")
            self.assertEqual(
                args[2], root / "summary__overview.png"
            )
            self.assertNotIn("Warning", stderr)

            for preset, fields, title in (
                ("freq", ["freq"], "Freq"),
                ("power", ["power00", "power02", "power05"], "Power"),
                ("temp", all_temps, "Temp"),
                ("busy", ["busy_percent"], "Busy%"),
                ("ipc", ["ipc"], "IPC"),
            ):
                with self.subTest(summary_preset=preset):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_sum,
                        [str(summary_path), "--preset", preset],
                        "plot_summary",
                    )
                    self.assertIsNone(exc)
                    args = render.call_args.args
                    self.assertEqual(args[1], fields)
                    self.assertEqual(args[2], [])
                    self.assertEqual(args[4], title)

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--y", "freq", "--y2", "temp0"],
                "plot_summary",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], ["freq"])
            self.assertEqual(args[2], ["temp0"])
            self.assertEqual(args[4], "Freq vs Temp1")

            for arguments, left, right, title in (
                (["--y", "temp15"], ["temp15"], [], "Temp16"),
                (["--y", "temp4", "--y2", "temp15"],
                 ["temp4"], ["temp15"], "Temp5 vs Temp16"),
                (["--y", "temp0", "--y2", "temp15"],
                 ["temp0"], ["temp15"], "Temp1 vs Temp16"),
            ):
                with self.subTest(summary_temp_arguments=arguments):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_sum,
                        [str(summary_path), *arguments],
                        "plot_summary",
                    )
                    self.assertIsNone(exc)
                    args = render.call_args.args
                    self.assertEqual(args[1], left)
                    self.assertEqual(args[2], right)
                    self.assertEqual(args[4], title)

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--y1", "freq", "--y2", "power00",
                 "--y3", "temp0", "--y4", "ipc", "--y5", "busy_percent"],
                "plot_summary_panels",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(
                args[1],
                [["freq"], ["power00"], ["temp0"], ["ipc"],
                 ["busy_percent"]],
            )
            self.assertEqual(
                args[3], "Summary: Freq, Power1, Temp1, IPC, Busy%"
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--y", "power"],
                "plot_summary",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], ["power00"])
            self.assertEqual(args[2], [])
            self.assertEqual(args[4], "Power1")

            cpu_path = self.write_json(
                root, "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "busy_percent": 10.0, "ipc": 1.4,
                }]),
            )
            exc, render, _stdout, stderr = self.run_main(
                plot_cpu, [str(cpu_path)], "plot_cpu_series"
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], [0])
            self.assertEqual(args[2], "freq")
            self.assertEqual(args[3], "busy_percent")
            self.assertEqual(render.call_args.kwargs["extra_fields"], ["ipc"])
            self.assertEqual(args[5], "CPU Overview")
            self.assertNotIn("Warning", stderr)

            for preset, field, title in (
                ("freq", "freq", "CPU Freq"),
                ("busy", "busy_percent", "CPU Busy%"),
                ("ipc", "ipc", "CPU IPC"),
            ):
                with self.subTest(cpu_preset=preset):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(cpu_path), "--preset", preset],
                        "plot_cpu_series",
                    )
                    self.assertIsNone(exc)
                    args = render.call_args.args
                    self.assertEqual(args[2], field)
                    self.assertIsNone(args[3])
                    self.assertEqual(args[5], title)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--y", "busy_percent", "--y2", "freq"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[2], "busy_percent")
            self.assertEqual(args[3], "freq")
            self.assertEqual(args[5], "CPU Busy% vs Freq")

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--y1", "freq", "--y2", "busy_percent",
                 "--y3", "ipc"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[2], "freq")
            self.assertEqual(args[3], "busy_percent")
            self.assertEqual(render.call_args.kwargs["extra_fields"], ["ipc"])
            self.assertEqual(args[5], "CPU: Freq, Busy%, IPC")

    def test_human_labels_and_raw_labels_cli_titles(self):
        self.assertEqual(
            plot_cpu.format_group_name("node", 0, raw_labels=False),
            "Node 0",
        )
        self.assertEqual(
            plot_cpu.format_group_name("node", 0, raw_labels=True),
            "node0",
        )
        self.assertEqual(
            plot_cpu.format_group_name("core", (1, 2), raw_labels=False),
            "Pkg 1 / Core 2",
        )
        self.assertEqual(
            plot_cpu.format_group_name("core", (1, 2), raw_labels=True),
            "pkg1/core2",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cpu_path = self.write_json(
                root, "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "busy_percent": 10.0,
                }]),
            )
            summary_path = self.write_json(
                root, "summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0, "busy_percent": 10.0,
                        "temp0": 45.0, "temp4": 49.0, "temp15": 60.0,
                    },
                }],
            )
            for arguments, target, title_index, title, raw in (
                (["--y", "freq", "--y2", "busy_percent"],
                 "plot_cpu_series", 5,
                 "CPU Freq vs Busy%", False),
                (["--y", "freq", "--y2", "busy_percent", "--raw-labels"],
                 "plot_cpu_series", 5,
                 "CPU freq vs busy_percent", True),
                (["--y", "freq", "--group-by", "core"],
                 "plot_group_series", 6,
                 "CPU Freq by core", False),
                (["--y", "freq", "--group-by", "core", "--raw-labels"],
                 "plot_group_series", 6,
                 "CPU freq by core", True),
            ):
                with self.subTest(cpu_arguments=arguments):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(cpu_path), *arguments],
                        target,
                    )
                    self.assertIsNone(exc)
                    self.assertEqual(
                        render.call_args.args[title_index], title
                    )
                    self.assertEqual(
                        render.call_args.kwargs["raw_labels"], raw
                    )

            for arguments, title, raw in (
                (["--y", "freq", "--y2", "busy_percent"],
                 "Freq vs Busy%", False),
                (["--y", "freq", "--y2", "busy_percent", "--raw-labels"],
                 "freq vs busy_percent", True),
                (["--y", "temp0", "--y2", "temp15"],
                 "Temp1 vs Temp16", False),
                (["--y", "temp0", "--y2", "temp15", "--raw-labels"],
                 "temp0 vs temp15", True),
                (["--y", "temp4"],
                 "Temp5", False),
                (["--y", "temp4", "--raw-labels"],
                 "temp4", True),
            ):
                with self.subTest(summary_arguments=arguments):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_sum,
                        [str(summary_path), *arguments],
                        "plot_summary",
                    )
                    self.assertIsNone(exc)
                    self.assertEqual(render.call_args.args[4], title)
                    self.assertEqual(
                        render.call_args.kwargs["raw_labels"], raw
                    )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--y", "freq", "--raw-labels",
                 "--cpu", "0"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(
                render.call_args.args[5], "CPU freq"
            )
            self.assertTrue(render.call_args.kwargs["raw_labels"])

    def test_summary_comparison_strict_fields_and_no_common_fields(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            def summary(root, name, values):
                return self.write_json(root, name, [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": values,
                }])

            full = summary(
                root, "full.json",
                {"freq": 2200.0, "temp0": 45.0, "power00": 100_000.0},
            )
            gap = summary(
                root, "gap.json",
                {"freq": 2100.0, "power00": 110_000.0},
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--y", "temp0", "--y2", "power00",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("Unknown field 'temp0'", str(exc))
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--preset", "temp",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "does not contain any summary temperature field", str(exc)
            )
            self.assertFalse(render.called)

            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--common-fields", "--preset", "freq",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertEqual(exc.code, 2)
            self.assertIn(
                "unrecognized arguments: --common-fields", stderr
            )
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--y", "freq", "--y2", "power00",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[2], ["freq"])
            self.assertEqual(args[3], ["power00"])
            self.assertEqual(args[5], "Freq vs Power1 — comparison")
            self.assertFalse(render.call_args.kwargs["raw_labels"])

            more_power = summary(
                root, "more-power.json",
                {"freq": 2200.0, "power00": 100_000.0,
                 "power01": 101_000.0},
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(full), str(more_power), "--preset", "power",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("resolves to different fields", str(exc))
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--preset", "freq",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[2], ["freq"])
            self.assertEqual(args[3], [])
            self.assertEqual(args[5], "Freq — comparison")

    def test_cpu_comparison_inventory_warning_and_alignment(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            def cpu(name, cpu_ids, *, sparse=False, offset=0):
                rows = []
                for cpu_id in cpu_ids:
                    row = {
                        "cpu": cpu_id, "package": 0,
                        "core": cpu_id, "node": 0,
                        "busy_percent": 10.0 + cpu_id,
                    }
                    if not (sparse and cpu_id == 1):
                        row["freq"] = 2000.0 + cpu_id
                    rows.append(row)
                return self.write_json(
                    root, name,
                    self.cpu_export(
                        rows, timestamp=self.BASE + offset,
                        timestamp_ns=(self.BASE + offset) * self.NS,
                    ),
                )

            before = cpu("before.json", [0, 1, 2])
            after = cpu("after.json", [1, 2, 3], offset=100)
            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(before), str(after), "--y", "freq",
                 "--label", "before", "--label", "after"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[2], [1, 2])
            self.assertEqual(args[6], "CPU Freq — comparison")
            self.assertNotIn("notes", render.call_args.kwargs)
            self.assertEqual(render.call_args.kwargs["align"], "elapsed")
            self.assertIn(
                "Warning: comparison uses only CPUs present in every input "
                "(1,2)",
                stderr,
            )

            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(before), str(after), "--y", "freq",
                 "--cpu", "0-3", "--align", "wall",
                 "--label", "before", "--label", "after"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[2], [1, 2])
            self.assertEqual(render.call_args.kwargs["align"], "wall")
            self.assertNotIn("notes", render.call_args.kwargs)
            self.assertIn(
                "requested CPU IDs not present in", stderr
            )

            sparse_a = cpu("sparse-a.json", [0, 1], sparse=True)
            sparse_b = cpu("sparse-b.json", [0, 1], sparse=True)
            exc, render, _stdout, stderr = self.run_main(
                plot_cpu,
                [str(sparse_a), str(sparse_b), "--y", "freq",
                 "--label", "A", "--label", "B"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[2], [0])
            self.assertNotIn("notes", render.call_args.kwargs)
            self.assertIn(
                "skipping CPUs with no numeric 'freq' data in any input: 1",
                stderr,
            )

    def test_stats_summary_and_cpu_ranking(self):
        self.assertEqual(
            plot_core.nearest_rank_percentile([1, 2, 3, 4, 5], 0.95), 5
        )
        self.assertEqual(
            plot_core.nearest_rank_percentile(
                [float(value) for value in range(1, 101)], 0.95
            ),
            95.0,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary_path = self.write_json(
                root, "summary.json",
                [
                    {
                        "schema_version": 9, "interval": index,
                        "timestamp": self.BASE + index,
                        "timestamp_ns": (self.BASE + index) * self.NS,
                        "summary": {
                            "freq": 2200.0 + index * 10,
                            "power00": 100000.0 + index * 100,
                            "power02": 120000.0 + index * 100,
                            "temp0": 45.0 + index,
                            "temp4": 49.0 + index,
                            "temp15": 60.0 + index,
                        },
                    }
                    for index in range(1, 6)
                ],
            )
            exc, _render, stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--y", "freq", "--stats"],
                "plot_summary",
            )
            self.assertIsNone(exc)
            self.assertIn(
                "stats: 5 samples, 2026-03-28 02:40:01..2026-03-28 02:40:05",
                stdout,
            )
            self.assertIn(
                "Freq: n=5, min=2210, avg=2230, max=2250, p95=2250, "
                "peak=2026-03-28 02:40:05 (2250)",
                stdout,
            )
            self.assertIn("wrote ", stdout)

            exc, _render, stdout, _stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--preset", "throttle", "--stats"],
                "plot_summary_panels",
            )
            self.assertIsNone(exc)
            for field in (
                "Freq:", "Temp1:", "Temp5:", "Temp16:",
                "Power1:", "Power3:",
            ):
                self.assertIn(field, stdout)
            self.assertIn("Temp1: n=5, min=46, avg=48, max=50", stdout)
            self.assertIn("Temp16: n=5, min=61, avg=63, max=65", stdout)
            self.assertIn("min=100100", stdout)
            self.assertIn("Power3: n=5, min=120100", stdout)

            cpu_path = self.write_json(
                root, "cpus.json",
                self.cpu_export([
                    {
                        "cpu": cpu, "package": 0, "core": cpu, "node": 0,
                        "freq": 2000.0 + cpu,
                        "busy_percent": 50.0 - cpu * 5.0,
                    }
                    for cpu in range(10)
                ]),
            )
            exc, _render, stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--preset", "busy", "--top", "4",
                 "--stats"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertIn("Top CPUs by Busy% (avg):", stdout)
            self.assertIn("1. CPU 0:", stdout)
            self.assertIn("2. CPU 1:", stdout)
            self.assertIn("Not shown: CPU 4,CPU 5,CPU 6,CPU 7,CPU 8,CPU 9",
                          stdout)

            exc, _render, stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--preset", "hotspot", "--stats"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertIn("Top CPUs by Busy% (max):", stdout)
            self.assertIn("Not shown: CPU 8,CPU 9", stdout)
            self.assertIn("Secondary Freq for the same CPUs:", stdout)

            exc, _render, stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--group-by", "core", "--y", "busy_percent",
                 "--aggregate", "max", "--top", "2", "--stats"],
                "plot_group_series",
            )
            self.assertIsNone(exc)
            self.assertIn(
                "Top groups by Busy% (avg of max aggregates):", stdout
            )
            self.assertIn("Pkg 0 / Core 0", stdout)
            self.assertIn("Not shown:", stdout)

            exc, _render, stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), str(cpu_path), "--y", "freq",
                 "--cpu", "0-1", "--label", "before",
                 "--label", "after", "--stats"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            self.assertIn("stats [before]:", stdout)
            self.assertIn("stats [after]:", stdout)
            self.assertIn("Freq by CPU:", stdout)

    def test_sparse_markers_and_axis_ranges_without_matplotlib(self):
        class FakeXAxis:
            def __init__(self):
                self.locator = None
                self.formatter = None

            def set_major_locator(self, locator):
                self.locator = locator

            def set_major_formatter(self, formatter):
                self.formatter = formatter

        class FakeAxis:
            def __init__(self):
                self.xaxis = FakeXAxis()
                self.lines = []
                self.xlim = None

            def plot(self, x, y, **kwargs):
                self.lines.append((list(x), list(y), kwargs))
                return [object()]

            def set_xlim(self, left, right):
                self.xlim = (left, right)

        class FakeLocator:
            def __init__(self, tz=None):
                self.tz = tz

        class FakeFormatter:
            def __init__(self, locator, tz=None):
                self.locator = locator
                self.tz = tz

        class FakeSecondLocator:
            def __init__(self, interval=None, tz=None):
                self.interval = interval
                self.tz = tz

        class FakeDateFormatter:
            def __init__(self, fmt, tz=None):
                self.fmt = fmt
                self.tz = tz

        class FakeMdates:
            AutoDateLocator = FakeLocator
            ConciseDateFormatter = FakeFormatter
            SecondLocator = FakeSecondLocator
            DateFormatter = FakeDateFormatter

        def plot_one(values, **kwargs):
            axis = FakeAxis()
            handles, labels = [], []
            plot_render.plot_series_line(
                axis, handles, labels, list(range(len(values))), values, 1,
                label="series", color="#123456", linewidth=2.0,
                **kwargs,
            )
            return axis, handles, labels

        self.assertEqual(plot_render.SPARSE_MARKER_LIMIT, 20)
        axis, handles, labels = plot_one([1.0] * 20)
        style = axis.lines[-1][2]
        self.assertEqual(style["marker"], "o")
        self.assertEqual(style["markersize"], 4)
        self.assertEqual(style["linestyle"], "-")
        self.assertNotIn("alpha", style)
        self.assertEqual(labels, ["series"])
        self.assertEqual(len(handles), 1)

        axis, _, _ = plot_one([1.0] * 21)
        self.assertNotIn("marker", axis.lines[-1][2])
        axis, _, _ = plot_one([1.0])
        self.assertEqual(axis.lines[-1][2]["marker"], "o")
        axis, _, _ = plot_one([1.0] * 20 + [math.nan] * 80)
        self.assertEqual(axis.lines[-1][2]["marker"], "o")
        axis, _, _ = plot_one([1.0] * 21 + [math.nan] * 79)
        self.assertNotIn("marker", axis.lines[-1][2])
        axis, _, _ = plot_one([1.0, 2.0], linestyle="--", alpha=0.65)
        self.assertEqual(axis.lines[-1][2]["marker"], "o")
        self.assertEqual(axis.lines[-1][2]["linestyle"], "--")
        self.assertEqual(axis.lines[-1][2]["alpha"], 0.65)

        self.assertEqual(
            plot_render.COMPARISON_LINE_STYLES, ("-", "--", ":", "-.")
        )
        self.assertEqual(
            [plot_render.comparison_line_style(i) for i in range(6)],
            ["-", "--", ":", "-.", "-", "--"],
        )
        with self.assertRaises(TypeError):
            plot_render.comparison_line_style(0, secondary=True)

        plus_eight = timezone(timedelta(hours=8))
        stamp = datetime(2026, 3, 28, 10, 40, tzinfo=plus_eight)
        axis = FakeAxis()
        plot_render.configure_time_axis(axis, [stamp], FakeMdates)
        self.assertEqual(
            axis.xlim,
            (stamp - timedelta(seconds=1), stamp + timedelta(seconds=1)),
        )
        self.assertIsInstance(axis.xaxis.locator, FakeSecondLocator)
        self.assertIsInstance(axis.xaxis.formatter, FakeDateFormatter)
        self.assertEqual(axis.xaxis.locator.interval, 1)
        self.assertEqual(axis.xaxis.locator.tz, plus_eight)
        self.assertEqual(axis.xaxis.formatter.fmt, "%Y-%m-%d %H:%M:%S")
        self.assertEqual(axis.xaxis.formatter.tz, plus_eight)

        axis = FakeAxis()
        plot_render.configure_time_axis(
            axis, [stamp, stamp + timedelta(seconds=1)], FakeMdates
        )
        self.assertIsNone(axis.xlim)
        self.assertIsInstance(axis.xaxis.locator, FakeSecondLocator)
        axis = FakeAxis()
        plot_render.configure_time_axis(
            axis, [stamp, stamp + timedelta(seconds=6)], FakeMdates
        )
        self.assertIsInstance(axis.xaxis.locator, FakeLocator)
        self.assertIsInstance(axis.xaxis.formatter, FakeDateFormatter)
        self.assertEqual(axis.xaxis.formatter.fmt, "%H:%M:%S")
        self.assertEqual(axis.xaxis.formatter.tz, plus_eight)

        axis = FakeAxis()
        plot_render.configure_time_axis(
            axis, [stamp, stamp + timedelta(minutes=11)], FakeMdates
        )
        self.assertIsInstance(axis.xaxis.locator, FakeLocator)
        self.assertIsInstance(axis.xaxis.formatter, FakeFormatter)

        class LegacyMdates:
            AutoDateLocator = FakeLocator
            ConciseDateFormatter = FakeFormatter

        axis = FakeAxis()
        plot_render.configure_time_axis(axis, [stamp], LegacyMdates)
        self.assertIsInstance(axis.xaxis.locator, FakeLocator)
        self.assertIsInstance(axis.xaxis.formatter, FakeFormatter)

        axis = FakeAxis()
        plot_render.configure_time_axis(axis, [stamp, stamp], FakeMdates)
        self.assertEqual(
            axis.xlim,
            (stamp - timedelta(seconds=1), stamp + timedelta(seconds=1)),
        )
        axis = FakeAxis()
        plot_render.configure_time_axis(axis, [7], None)
        self.assertEqual(axis.xlim, (6.5, 7.5))
        axis = FakeAxis()
        plot_render.configure_time_axis(axis, [1, 2], None)
        self.assertIsNone(axis.xlim)
        for x_values in ([], [True], [math.nan], [stamp, 1]):
            with self.subTest(x_values=x_values):
                axis = FakeAxis()
                plot_render.configure_time_axis(axis, x_values, FakeMdates)
                self.assertIsNone(axis.xlim)

    def test_last_samples_cli_trims_after_filters(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary_path = self.write_json(
                root,
                "summary.json",
                [
                    {
                        "schema_version": 9,
                        "interval": index,
                        "timestamp": self.BASE + index,
                        "timestamp_ns": (self.BASE + index) * self.NS,
                        "summary": {
                            "freq": 2000.0 + index,
                            "busy_percent": 10.0 + index,
                        },
                    }
                    for index in range(1, 7)
                ],
            )
            for arguments, expected in (
                (["--y", "freq", "--last", "2"], [2005.0, 2006.0]),
                (
                    ["--y", "freq", "--sample-range", "2:6",
                     "--last", "2"],
                    [2005.0, 2006.0],
                ),
                (
                    ["--y", "freq", "--last", "10"],
                    [2001.0, 2002.0, 2003.0, 2004.0, 2005.0, 2006.0],
                ),
            ):
                with self.subTest(arguments=arguments):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_sum,
                        [str(summary_path), *arguments],
                        "plot_summary",
                    )
                    self.assertIsNone(exc)
                    series = render.call_args.args[0]
                    self.assertEqual(
                        [row["freq"] for row in series.rows], expected
                    )
                    self.assertEqual(len(series.x_values), len(expected))

            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(summary_path), "--y", "freq", "--last", "0"],
                "plot_summary",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("positive integer", stderr)
            self.assertFalse(render.called)

            cpu_path = self.write_json(
                root,
                "cpus.json",
                [
                    {
                        "schema_version": 9,
                        "interval": index,
                        "timestamp": self.BASE + index,
                        "timestamp_ns": (self.BASE + index) * self.NS,
                        "cpus": [{
                            "cpu": 0,
                            "package": 0,
                            "core": 0,
                            "node": 0,
                            "freq": 2000.0 + index,
                            "busy_percent": 10.0 + index,
                        }],
                    }
                    for index in range(1, 7)
                ],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(cpu_path), "--y", "freq", "--last", "2"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            series = render.call_args.args[0]
            self.assertEqual(
                [sample[0]["freq"] for sample in series.samples],
                [2005.0, 2006.0],
            )
            self.assertEqual(len(series.x_values), 2)

            second_path = self.write_json(
                root,
                "summary2.json",
                [
                    {
                        "schema_version": 9,
                        "interval": index,
                        "timestamp": self.BASE + index,
                        "timestamp_ns": (self.BASE + index) * self.NS,
                        "summary": {"freq": 3000.0 + index},
                    }
                    for index in range(1, 5)
                ],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [
                    str(summary_path), str(second_path),
                    "--preset", "freq", "--last", "2",
                ],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            series_list = render.call_args.args[0]
            self.assertEqual(
                [row["freq"] for row in series_list[0].rows],
                [2005.0, 2006.0],
            )
            self.assertEqual(
                [row["freq"] for row in series_list[1].rows],
                [3003.0, 3004.0],
            )


class PlotComparisonAndTimeWindowTests(unittest.TestCase):
    BASE = 1774665600

    def summary_samples(self):
        return [
            {
                "schema_version": 9,
                "interval": index,
                "timestamp": self.BASE + index,
                "timestamp_ns": (self.BASE + index) * 1_000_000_000,
                "timestamp_iso": f"2026-03-28T10:40:0{index}+08:00",
                "summary": {
                    "freq": 2000.0 + index,
                    "power00": 100000.0 + index,
                    "power01": 100100.0 + index,
                    "temp0": None if index == 3 else 40.0 + index,
                    "temp4": 50.0 + index,
                    "temp15": 60.0 + index,
                },
            }
            for index in range(1, 5)
        ]

    def cpu_samples(self, cpu_sets):
        samples = []
        for index, cpu_ids in enumerate(cpu_sets, start=1):
            samples.append({
                "schema_version": 9,
                "interval": index,
                "timestamp": self.BASE + index,
                "timestamp_ns": (self.BASE + index) * 1_000_000_000,
                "timestamp_iso": f"2026-03-28T10:40:0{index}+08:00",
                "cpus": [
                    {
                        "cpu": cpu,
                        "package": cpu // 2,
                        "core": cpu,
                        "node": 0,
                        "freq": 2000.0 + index + cpu,
                        "busy_percent": 10.0 + index,
                        "idle_percent": 90.0 - index,
                        "iowait_percent": 1.0,
                        "irq": 40 + cpu,
                    }
                    for cpu in cpu_ids
                ],
            })
        return samples

    def write_summary_csv(self, path, samples):
        lines = [
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,"
            "Scope,freq,power00,power01,temp0,temp4,temp15\n"
        ]
        for sample in samples:
            summary = sample["summary"]
            temp = "" if summary["temp0"] is None else f"{summary['temp0']:.1f}"
            lines.append(
                f"9,{sample['interval']},{sample['timestamp']},"
                f"{sample['timestamp_ns']},{sample['timestamp_iso']},SUM,"
                f"{summary['freq']:.1f},{summary['power00']:.1f},"
                f"{summary['power01']:.1f},{temp},"
                f"{summary['temp4']:.1f},{summary['temp15']:.1f}\n"
            )
        path.write_text("".join(lines), encoding="utf-8")

    def write_cpu_csv(self, path, samples):
        lines = [
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,"
            "CPU,package,core,node,freq,busy_percent,idle_percent,"
            "iowait_percent,irq\n"
        ]
        for sample in samples:
            for row in sample["cpus"]:
                lines.append(
                    f"9,{sample['interval']},{sample['timestamp']},"
                    f"{sample['timestamp_ns']},{sample['timestamp_iso']},"
                    f"{row['cpu']},{row['package']},{row['core']},"
                    f"{row['node']},{row['freq']:.1f},"
                    f"{row['busy_percent']:.1f},{row['idle_percent']:.1f},"
                    f"{row['iowait_percent']:.1f},{row['irq']}\n"
                )
        path.write_text("".join(lines), encoding="utf-8")

    def test_time_bounds_parse_iso_unix_and_local_values(self):
        expected = self.BASE * 1_000_000_000
        self.assertEqual(
            armstat_loader.parse_time_bound("2026-03-28T10:40:00+08:00"),
            expected,
        )
        self.assertEqual(
            armstat_loader.parse_time_bound("2026-03-28T02:40:00Z"),
            expected,
        )
        self.assertEqual(
            armstat_loader.parse_time_bound("2026-03-28T10:40:00+0800"),
            expected,
        )
        self.assertEqual(
            armstat_loader.parse_time_bound(
                "2026-03-28T10:40:00.123456789+08:00"
            ),
            expected + 123_456_789,
        )
        self.assertEqual(armstat_loader.parse_time_bound(self.BASE), expected)
        self.assertEqual(
            armstat_loader.parse_time_bound(str(self.BASE)), expected
        )
        self.assertEqual(
            armstat_loader.parse_time_bound(f"{self.BASE}.123456789"),
            expected + 123_456_789,
        )
        naive = datetime(2026, 3, 28, 10, 40, 0).astimezone().timestamp()
        self.assertEqual(
            armstat_loader.parse_time_bound("2026-03-28T10:40:00"),
            int(naive) * 1_000_000_000,
        )
        self.assertIsNone(armstat_loader.parse_time_window(None, None))
        self.assertEqual(
            armstat_loader.parse_time_window(self.BASE, None),
            (expected, None),
        )
        # Whole-second end bounds cover that entire second; fractional bounds
        # remain exact instants and start bounds are never widened.
        whole_end = expected + 1_000_000_000 - 1
        self.assertEqual(
            armstat_loader.parse_time_window(None, self.BASE),
            (None, whole_end),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(None, str(self.BASE)),
            (None, whole_end),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(None, float(self.BASE)),
            (None, whole_end),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(
                None, "2026-03-28T10:40:00+08:00"
            ),
            (None, whole_end),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(None, "2026-03-28T10:40:00"),
            (None, int(naive) * 1_000_000_000 + 1_000_000_000 - 1),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(
                None, "2026-03-28T10:40:00.123456789+08:00"
            ),
            (None, expected + 123_456_789),
        )
        # Whole-second Z/compact-offset bounds are inclusive; fractional
        # seconds in those forms remain exact instants.
        for whole_bound in (
            "2026-03-28T02:40:00Z",
            "2026-03-28T10:40:00+0800",
        ):
            with self.subTest(whole_bound=whole_bound):
                self.assertEqual(
                    armstat_loader.parse_time_window(None, whole_bound),
                    (None, whole_end),
                )
        for fractional_bound in (
            "2026-03-28T02:40:00.5Z",
            "2026-03-28T10:40:00.5+0800",
        ):
            with self.subTest(fractional_bound=fractional_bound):
                self.assertEqual(
                    armstat_loader.parse_time_window(None, fractional_bound),
                    (None, expected + 500_000_000),
                )
        # ISO 8601 also permits a comma decimal separator; those bounds are
        # exact instants too and keep nanosecond precision.
        for comma_bound in (
            "2026-03-28T02:40:00,5Z",
            "2026-03-28T10:40:00,5+08:00",
            "2026-03-28T10:40:00,5+0800",
        ):
            with self.subTest(comma_bound=comma_bound):
                self.assertEqual(
                    armstat_loader.parse_time_window(None, comma_bound),
                    (None, expected + 500_000_000),
                )
        self.assertEqual(
            armstat_loader.parse_time_window(
                None, "2026-03-28T10:40:00,123456789+08:00"
            ),
            (None, expected + 123_456_789),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(None, f"{self.BASE}.5"),
            (None, expected + 500_000_000),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(None, self.BASE + 0.5),
            (None, expected + 500_000_000),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(
                "2026-03-28T10:40:00+08:00", None
            ),
            (expected, None),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(
                "2026-03-28T10:40:00.5+08:00", None
            ),
            (expected + 500_000_000, None),
        )
        self.assertEqual(
            armstat_loader.parse_time_window(self.BASE, self.BASE),
            (expected, whole_end),
        )
        day_start = int(datetime(2026, 3, 28).astimezone().timestamp())
        day_start_ns = day_start * 1_000_000_000
        day_end_ns = (
            int(datetime(2026, 3, 29).astimezone().timestamp())
            * 1_000_000_000 - 1
        )
        self.assertEqual(
            armstat_loader.parse_time_bound("2026-03-28"), day_start_ns
        )
        self.assertEqual(
            armstat_loader.parse_time_window(None, "2026-03-28"),
            (None, day_end_ns),
        )
        for invalid in ("", "not-a-time", "2026-13-01T00:00:00", "NaN"):
            with self.subTest(invalid=invalid), self.assertRaises(SystemExit):
                armstat_loader.parse_time_bound(invalid)
        with self.assertRaisesRegex(SystemExit, "must not be later"):
            armstat_loader.parse_time_window(self.BASE + 2, self.BASE + 1)
        with self.assertRaisesRegex(SystemExit, "must not be later"):
            armstat_loader.parse_time_window(self.BASE + 1, self.BASE)
        self.assertEqual(
            armstat_loader.parse_time_window(self.BASE + 1, self.BASE + 1),
            (
                (self.BASE + 1) * 1_000_000_000,
                (self.BASE + 1) * 1_000_000_000 + 1_000_000_000 - 1,
            ),
        )

    def test_summary_time_window_filters_formats_and_recomputes_fields(self):
        samples = self.summary_samples()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            json_path = root / "summary.json"
            json_path.write_text(json.dumps(samples), encoding="utf-8")
            ndjson_path = root / "summary.ndjson"
            ndjson_path.write_text(
                "".join(json.dumps(sample) + "\n" for sample in samples),
                encoding="utf-8",
            )
            csv_path = root / "summary.csv"
            self.write_summary_csv(csv_path, samples)

            for path in (json_path, ndjson_path, csv_path):
                with self.subTest(path=path.name):
                    series = plot_sum.load_summary_series(
                        path,
                        start_time=self.BASE + 2,
                        end_time=self.BASE + 4,
                    )
                    self.assertEqual(len(series.rows), 3)
                    self.assertEqual(
                        [float(row["freq"]) for row in series.rows],
                        [2002.0, 2003.0, 2004.0],
                    )
                    self.assertIn("temp0", series.numeric_fields)
                    self.assertIn("temp4", series.numeric_fields)
                    self.assertIn("temp15", series.numeric_fields)
                    self.assertEqual(series.x_label, "time (UTC+08:00)")
                    self.assertEqual(len(series.x_values), 3)
                    self.assertTrue(all(
                        isinstance(value, datetime)
                        for value in series.x_values
                    ))

                    exact = plot_sum.load_summary_series(
                        path,
                        start_time=self.BASE + 3,
                        end_time=self.BASE + 3,
                    )
                    self.assertEqual(len(exact.rows), 1)
                    self.assertNotIn("temp0", exact.numeric_fields)
                    self.assertIn("temp4", exact.numeric_fields)
                    self.assertIn("temp15", exact.numeric_fields)

                    ranged = plot_sum.load_summary_series(
                        path,
                        "2:3",
                        start_time=self.BASE + 3,
                        end_time=self.BASE + 4,
                    )
                    self.assertEqual(len(ranged.rows), 1)
                    self.assertEqual(float(ranged.rows[0]["freq"]), 2003.0)

                    with self.assertRaisesRegex(
                        SystemExit, "no summary samples in the requested time window"
                    ):
                        plot_sum.load_summary_series(
                            path,
                            "4:4",
                            start_time=self.BASE + 2,
                            end_time=self.BASE + 3,
                        )
                    with self.assertRaisesRegex(
                        SystemExit, "no summary samples in the requested time window"
                    ):
                        plot_sum.load_summary_series(
                            path, start_time=self.BASE + 10
                        )

    def test_summary_time_window_rejects_missing_timestamps_and_iso_only(self):
        samples = self.summary_samples()
        iso_only = [
            {
                key: value for key, value in sample.items()
                if key not in ("timestamp", "timestamp_ns")
            }
            for sample in samples
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            iso_path = root / "iso.json"
            iso_path.write_text(json.dumps(iso_only), encoding="utf-8")
            series = plot_sum.load_summary_series(
                iso_path,
                start_time=self.BASE + 2,
                end_time=self.BASE + 3,
            )
            self.assertEqual(len(series.rows), 2)
            self.assertEqual(series.x_label, "time (UTC+08:00)")

            csv_path = root / "iso.csv"
            csv_path.write_text(
                "schema_version,interval,timestamp_iso,Scope,freq\n"
                "9,1,2026-03-28T10:40:01+08:00,SUM,2001.0\n"
                "9,2,2026-03-28T10:40:02+08:00,SUM,2002.0\n",
                encoding="utf-8",
            )
            csv_series = plot_sum.load_summary_series(
                csv_path,
                start_time=self.BASE + 2,
                end_time=self.BASE + 2,
            )
            self.assertEqual(len(csv_series.rows), 1)
            self.assertEqual(float(csv_series.rows[0]["freq"]), 2002.0)
            self.assertEqual(csv_series.x_label, "time (UTC+08:00)")

            missing = samples[:]
            missing[1] = {
                key: value for key, value in missing[1].items()
                if key not in ("timestamp", "timestamp_ns", "timestamp_iso")
            }
            missing_path = root / "missing.json"
            missing_path.write_text(json.dumps(missing), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "sample 2 has no comparable timestamp"):
                plot_sum.load_summary_series(
                    missing_path, start_time=self.BASE + 1
                )

            no_time_csv = root / "no-time.csv"
            no_time_csv.write_text(
                "schema_version,interval,Scope,freq\n9,1,SUM,2001.0\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(SystemExit, "sample 1 has no comparable timestamp"):
                plot_sum.load_summary_series(no_time_csv, start_time=self.BASE)

    def test_cpu_time_window_filters_formats_and_cpu_ids(self):
        samples = self.cpu_samples([(0, 1), (0, 2), (1, 2), (0, 1)])
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            json_path = root / "cpus.json"
            json_path.write_text(json.dumps(samples), encoding="utf-8")
            ndjson_path = root / "cpus.ndjson"
            ndjson_path.write_text(
                "".join(json.dumps(sample) + "\n" for sample in samples),
                encoding="utf-8",
            )
            csv_path = root / "cpus.csv"
            self.write_cpu_csv(csv_path, samples)

            for path in (json_path, ndjson_path, csv_path):
                with self.subTest(path=path.name):
                    series = plot_cpu.load_cpu_series(
                        path,
                        start_time=self.BASE + 2,
                        end_time=self.BASE + 3,
                    )
                    self.assertEqual(len(series.samples), 2)
                    self.assertEqual(series.cpu_ids, [0, 1, 2])
                    self.assertIn("freq", series.numeric_fields)
                    self.assertIn("idle_percent", series.numeric_fields)
                    self.assertEqual(series.x_label, "time (UTC+08:00)")

                    filtered = plot_cpu.load_cpu_series(
                        path,
                        cpu_filter=[1],
                        start_time=self.BASE + 2,
                        end_time=self.BASE + 3,
                    )
                    self.assertEqual(len(filtered.samples), 2)
                    self.assertEqual(filtered.cpu_ids, [1])
                    self.assertEqual(filtered.samples[0], {})
                    self.assertIn(1, filtered.samples[1])

                    ranged = plot_cpu.load_cpu_series(
                        path,
                        "1:2",
                        start_time=self.BASE + 2,
                        end_time=self.BASE + 2,
                    )
                    self.assertEqual(len(ranged.samples), 1)
                    self.assertEqual(ranged.cpu_ids, [0, 2])

                    with self.assertRaisesRegex(
                        SystemExit, "no per-CPU samples in the requested time window"
                    ):
                        plot_cpu.load_cpu_series(
                            path, start_time=self.BASE + 10
                        )

    def test_cpu_time_window_rejects_missing_timestamps(self):
        samples = self.cpu_samples([(0, 1), (0, 1)])
        samples[1] = {
            key: value for key, value in samples[1].items()
            if key not in ("timestamp", "timestamp_ns", "timestamp_iso")
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            json_path = root / "missing.json"
            json_path.write_text(json.dumps(samples), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "sample 2 has no comparable timestamp"):
                plot_cpu.load_cpu_series(json_path, start_time=self.BASE + 1)

            csv_path = root / "missing.csv"
            csv_path.write_text(
                "schema_version,interval,CPU,freq\n9,1,0,2100.0\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(SystemExit, "sample 1 has no comparable timestamp"):
                plot_cpu.load_cpu_series(csv_path, start_time=self.BASE)

    def test_input_labels_default_explicit_and_disambiguated(self):
        paths = [
            Path("/tmp/a/run.json"),
            Path("/tmp/b/run.json"),
            Path("/tmp/c/other.ndjson"),
        ]
        self.assertEqual(
            plot_utils.resolve_input_labels(paths, None),
            ["run (1)", "run (2)", "other"],
        )
        self.assertEqual(
            plot_utils.resolve_input_labels(paths[:2], [" baseline ", "candidate"]),
            ["baseline", "candidate"],
        )
        collision = plot_utils.resolve_input_labels(
            paths, ["a", "a", "a (1)"]
        )
        self.assertEqual(len(collision), len(set(collision)))
        self.assertEqual(collision, ["a (2)", "a (3)", "a (1)"])
        with self.assertRaisesRegex(SystemExit, "exactly one --label per input"):
            plot_utils.resolve_input_labels(paths[:2], ["only"])
        with self.assertRaisesRegex(SystemExit, "must not be empty"):
            plot_utils.resolve_input_labels(paths[:1], ["  "])
        self.assertEqual(
            plot_utils.comparison_label_component(["run (1)", "run/2", "run 1"]),
            "run_1__vs__run_2__vs__run_1_2",
        )

    def test_comparable_fields_and_presets(self):
        def summary(fields):
            return plot_sum.SeriesData(
                x_values=[1], x_label="sample",
                rows=[{field: 1.0 for field in fields}],
                numeric_fields=list(fields),
            )

        def cpus(fields):
            return plot_cpu.CpuSeriesData(
                x_values=[1], x_label="sample",
                samples=[{0: {field: 1.0 for field in fields}}],
                cpu_ids=[0], numeric_fields=list(fields),
            )

        sources = [Path("a.json"), Path("b.json")]
        same = [
            summary(["freq", "power00"]),
            summary(["freq", "power00"]),
        ]
        self.assertEqual(
            armstat_loader.resolve_common_field("Freq", same, sources), "freq"
        )
        with self.assertRaisesRegex(SystemExit, "Unknown field 'power'.*b.json"):
            armstat_loader.resolve_common_field(
                "power", [summary(["power00"]), summary(["freq"])], sources
            )
        with self.assertRaisesRegex(SystemExit, "resolves differently"):
            armstat_loader.resolve_common_field(
                "freq",
                [summary(["freq"]), summary(["cpu.freq"])],
                sources,
            )

        left, right, title = plot_sum.resolve_common_preset(
            same, sources, "power", plot_sum.resolve_preset
        )
        self.assertEqual(left, ["power00"])
        self.assertEqual(right, [])
        self.assertEqual(title, "Power")
        with self.assertRaisesRegex(SystemExit, "different fields"):
            plot_sum.resolve_common_preset(
                [summary(["freq", "uncore00"]), summary(["freq"])],
                sources,
                "freq",
                plot_sum.resolve_preset,
            )
        with self.assertRaisesRegex(
            SystemExit, "does not contain any numeric summary power field"
        ):
            plot_sum.resolve_common_preset(
                [summary(["power00"]), summary(["freq"])], sources, "power",
                plot_sum.resolve_preset,
            )
        with self.assertRaisesRegex(SystemExit, "different fields"):
            plot_sum.resolve_common_preset(
                [
                    summary(["power00", "power01"]),
                    summary(["power00"]),
                ],
                sources,
                "power",
                plot_sum.resolve_preset,
            )

        all_temps = [f"temp{index}" for index in range(16)]
        left, right, title = plot_sum.resolve_common_preset(
            [summary(all_temps), summary(all_temps)], sources, "temp",
            plot_sum.resolve_preset,
        )
        self.assertEqual((left, right, title), (all_temps, [], "Temp"))
        left, right, title = plot_sum.resolve_common_preset(
            [
                summary(["freq", "temp0", "temp4", "temp15"]),
                summary(["freq", "temp0", "temp4", "temp15"]),
            ],
            sources,
            "temp",
            plot_sum.resolve_preset,
        )
        self.assertEqual(left, ["temp0", "temp4", "temp15"])
        self.assertEqual(right, [])
        self.assertEqual(title, "Temp")
        with self.assertRaisesRegex(SystemExit, "different fields"):
            plot_sum.resolve_common_preset(
                [
                    summary(["freq", "temp0", "temp4"]),
                    summary(["freq", "temp0"]),
                ],
                sources,
                "temp",
                plot_sum.resolve_preset,
            )
        with self.assertRaisesRegex(
            SystemExit, "does not contain any summary temperature field"
        ):
            plot_sum.resolve_common_preset(
                [summary(["temp0"]), summary(["freq"])], sources, "temp",
                plot_sum.resolve_preset,
            )

        cpu_same = [
            cpus(["freq", "busy_percent"]),
            cpus(["freq", "busy_percent"]),
        ]
        left, right, title = plot_cpu.resolve_common_preset(
            cpu_same, sources, "freq"
        )
        self.assertEqual(left, "freq")
        self.assertIsNone(right)
        self.assertEqual(title, "CPU Freq")
        with self.assertRaisesRegex(SystemExit, "Unknown field 'freq'.*b.json"):
            plot_cpu.resolve_common_preset(
                [cpus(["freq"]), cpus(["busy_percent"])], sources, "freq"
            )

    def test_comparison_cpu_intersection_and_cpu_filter(self):
        def series(cpu_ids):
            return plot_cpu.CpuSeriesData(
                x_values=[1], x_label="sample",
                samples=[{
                    cpu: {"freq": 2000.0 + cpu} for cpu in cpu_ids
                }],
                cpu_ids=list(cpu_ids),
                numeric_fields=["freq"],
            )

        first = series([0, 1])
        second = series([1, 2])
        sources = [Path("first.json"), Path("second.json")]
        self.assertEqual(
            plot_cpu.select_comparison_cpu_ids([first, second], sources, None),
            [1],
        )
        self.assertEqual(
            plot_cpu.select_comparison_cpu_ids([first, second], sources, "0,1"),
            [1],
        )
        with self.assertRaisesRegex(SystemExit, "no CPU IDs in common"):
            plot_cpu.select_comparison_cpu_ids([first, second], sources, "0,2")
        with self.assertRaisesRegex(SystemExit, "does not match any CPU in second.json"):
            plot_cpu.select_comparison_cpu_ids([first, second], sources, "0")
        with self.assertRaisesRegex(SystemExit, "does not match any CPU in first.json"):
            plot_cpu.select_comparison_cpu_ids([first, second], sources, "9")
        with self.assertRaisesRegex(SystemExit, "no CPU IDs in common"):
            plot_cpu.select_comparison_cpu_ids(
                [series([0]), series([1])], sources, None
            )

    def test_comparable_axes_alignment_and_mixed_axis_error(self):
        plus_eight = timezone(timedelta(hours=8))
        first = plot_sum.SeriesData(
            x_values=[
                datetime(2026, 3, 28, 10, 40, 0, tzinfo=plus_eight),
                datetime(2026, 3, 28, 10, 40, 1, tzinfo=plus_eight),
            ],
            x_label="time (UTC+08:00)",
            rows=[{"freq": 1.0}, {"freq": 2.0}],
            numeric_fields=["freq"],
        )
        second = plot_sum.SeriesData(
            x_values=[
                datetime(2026, 3, 28, 2, 40, 0, tzinfo=timezone.utc),
                datetime(2026, 3, 28, 2, 40, 1, tzinfo=timezone.utc),
            ],
            x_label="time (UTC)",
            rows=[{"freq": 3.0}, {"freq": 4.0}],
            numeric_fields=["freq"],
        )
        sources = [Path("first.json"), Path("second.json")]
        self.assertEqual(
            plot_utils.require_comparable_x_axes([first, second], sources),
            "time",
        )
        aligned, x_label = plot_utils.align_comparison_x_axes(
            [first, second], sources
        )
        self.assertEqual(x_label, "elapsed time (s)")
        self.assertEqual(aligned[0], [0.0, 1.0])
        self.assertEqual(aligned[1], [0.0, 1.0])
        aligned, x_label = plot_utils.align_comparison_x_axes(
            [first, second], sources, align="wall"
        )
        self.assertEqual(x_label, "time (UTC+08:00)")
        self.assertEqual(aligned[0], first.x_values)
        self.assertEqual(
            aligned[1][0].astimezone(timezone.utc),
            second.x_values[0],
        )
        self.assertEqual(aligned[1][0].utcoffset(), timedelta(hours=8))

        sample_first = plot_sum.SeriesData(
            x_values=[1, 2], x_label="sample",
            rows=[{"freq": 1.0}, {"freq": 2.0}],
            numeric_fields=["freq"],
        )
        self.assertEqual(
            plot_utils.require_comparable_x_axes(
                [sample_first, sample_first], sources
            ),
            "sample",
        )
        aligned, x_label = plot_utils.align_comparison_x_axes(
            [sample_first, sample_first], sources
        )
        self.assertEqual(x_label, "elapsed samples")
        self.assertEqual(aligned, [[0, 1], [0, 1]])
        aligned, x_label = plot_utils.align_comparison_x_axes(
            [sample_first, sample_first], sources, align="wall"
        )
        self.assertEqual(x_label, "sample")
        self.assertEqual(aligned, [[1, 2], [1, 2]])
        with self.assertRaisesRegex(SystemExit, "different x-axis types"):
            plot_utils.require_comparable_x_axes(
                [first, sample_first], sources
            )

    def test_comparison_output_paths_and_single_compatibility(self):
        first = Path("/tmp/a/run.json")
        second = Path("/tmp/b/run.json")
        out_dir = Path("/tmp/out")
        self.assertEqual(
            plot_sum.build_output_path(
                first, ["power00"], [], preset="power"
            ),
            Path("/tmp/a/run__preset_power.png"),
        )
        comparison = plot_sum.build_comparison_output_path(
            [first, second],
            ["run (1)", "run (2)"],
            ["power00"],
            [],
            preset="power",
        )
        self.assertEqual(
            comparison,
            Path("/tmp/a/compare__run_1__vs__run_2__preset_power.png"),
        )
        self.assertEqual(
            plot_sum.build_comparison_output_path(
                [first, second], ["baseline", "candidate"],
                ["freq"], ["temp0"], output_dir=out_dir, extension="svg",
            ),
            out_dir / "compare__baseline__vs__candidate__freq__vs__temp0.svg",
        )

        cpu_input = Path("/tmp/cpus.csv")
        self.assertEqual(
            plot_cpu.build_output_path(
                cpu_input, [1, 2], "freq", None, None, None, None, None, "png"
            ),
            Path("/tmp/cpus__cpu1-2_2cpus__freq.png"),
        )
        cpu_comparison = plot_cpu.build_comparison_output_path(
            [first, second],
            ["a", "b"],
            [1, 2, 4],
            "freq",
            "busy_percent",
            "busy",
            out_dir,
            "svg",
        )
        self.assertEqual(
            cpu_comparison,
            out_dir
            / "compare__a__vs__b__cpu1-4_3cpus__preset_busy__vs__busy_percent.svg",
        )

    def test_summary_cli_multi_input_window_labels_and_output(self):
        samples = self.summary_samples()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "a").mkdir()
            (root / "b").mkdir()
            first = root / "a" / "run.json"
            second = root / "b" / "run.json"
            first.write_text(json.dumps(samples), encoding="utf-8")
            second.write_text(json.dumps(samples), encoding="utf-8")
            output_dir = root / "plots"

            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(first), str(second),
                    "--preset", "power",
                    "--start-time", str(self.BASE + 2),
                    "--end-time", str(self.BASE + 3),
                    "--output-dir", str(output_dir),
                ],
            ), patch.object(plot_sum, "plot_summary_comparison") as render:
                self.assertEqual(plot_sum.main(), 0)
            args = render.call_args.args
            self.assertEqual([len(series.rows) for series in args[0]], [2, 2])
            self.assertEqual(args[1], ["run (1)", "run (2)"])
            self.assertEqual(args[2], ["power00", "power01"])
            self.assertEqual(args[3], [])
            self.assertEqual(
                args[4],
                output_dir / "compare__run_1__vs__run_2__preset_power.png",
            )
            self.assertEqual(args[5], "Power — comparison")
            self.assertEqual(render.call_args.kwargs["sources"], [first, second])
            self.assertEqual(render.call_args.kwargs["align"], "elapsed")

            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(first), str(second),
                    "--y", "freq", "--y2", "temp0",
                    "--label", "before", "--label", "after",
                    "--sample-range", "2:4",
                    "--output", str(root / "custom"),
                ],
            ), patch.object(plot_sum, "plot_summary_comparison") as render:
                self.assertEqual(plot_sum.main(), 0)
            args = render.call_args.args
            self.assertEqual([len(series.rows) for series in args[0]], [3, 3])
            self.assertEqual(args[1], ["before", "after"])
            self.assertEqual(args[2], ["freq"])
            self.assertEqual(args[3], ["temp0"])
            self.assertEqual(args[4], root / "custom.png")
            self.assertEqual(args[5], "Freq vs Temp1 — comparison")

            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(first), str(second),
                    "--preset", "temp",
                ],
            ), patch.object(plot_sum, "plot_summary_comparison") as render:
                self.assertEqual(plot_sum.main(), 0)
            args = render.call_args.args
            self.assertEqual(args[1], ["run (1)", "run (2)"])
            self.assertEqual(args[2], ["temp0", "temp4", "temp15"])
            self.assertEqual(args[3], [])
            self.assertEqual(args[5], "Temp — comparison")

            with patch.object(
                sys, "argv",
                ["plot_sum.py", str(first), str(second), "--list-fields"],
            ):
                with self.assertRaisesRegex(SystemExit, "single input"):
                    plot_sum.main()
            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(first), str(second),
                    "--preset", "power",
                    "--label", "only-one",
                ],
            ):
                with self.assertRaisesRegex(SystemExit, "exactly one --label"):
                    plot_sum.main()

    def test_summary_cli_rejects_inconsistent_presets_and_single_label(self):
        samples = self.summary_samples()
        without_uncore = samples
        with_uncore = json.loads(json.dumps(samples))
        for sample in with_uncore:
            sample["summary"]["uncore00"] = 1600.0
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "plain.json"
            second = root / "uncore.json"
            with_extra_temp = json.loads(json.dumps(samples))
            for sample in with_extra_temp:
                sample["summary"]["temp7"] = 55.0
            third = root / "temp.json"
            first.write_text(json.dumps(without_uncore), encoding="utf-8")
            second.write_text(json.dumps(with_uncore), encoding="utf-8")
            third.write_text(json.dumps(with_extra_temp), encoding="utf-8")
            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(first), str(second),
                    "--preset", "freq",
                ],
            ):
                with self.assertRaisesRegex(SystemExit, "different fields"):
                    plot_sum.main()

            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(first), str(third),
                    "--preset", "temp",
                ],
            ):
                with self.assertRaisesRegex(SystemExit, "different fields"):
                    plot_sum.main()

            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(first), "--preset", "power",
                    "--label", "baseline",
                ],
            ), patch.object(plot_sum, "plot_summary") as render:
                self.assertEqual(plot_sum.main(), 0)
            self.assertEqual(render.call_args.kwargs["input_label"], "baseline")
            self.assertEqual(
                render.call_args.args[3],
                first.with_name("plain__preset_power.png"),
            )

    def test_cpu_cli_multi_input_intersection_window_and_output(self):
        first_samples = self.cpu_samples([(0, 1)] * 4)
        second_samples = self.cpu_samples([(1, 2)] * 4)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            first.write_text(json.dumps(first_samples), encoding="utf-8")
            second.write_text(json.dumps(second_samples), encoding="utf-8")
            output_dir = root / "plots"

            with patch.object(
                sys, "argv",
                [
                    "plot_cpu.py", str(first), str(second),
                    "--y", "freq",
                    "--start-time", str(self.BASE + 2),
                    "--end-time", str(self.BASE + 3),
                    "--output-dir", str(output_dir),
                ],
            ), patch.object(plot_cpu, "plot_cpu_comparison") as render:
                self.assertEqual(plot_cpu.main(), 0)
            args = render.call_args.args
            self.assertEqual([len(series.samples) for series in args[0]], [2, 2])
            self.assertEqual(args[1], ["first", "second"])
            self.assertEqual(args[2], [1])
            self.assertEqual(args[3], "freq")
            self.assertIsNone(args[4])
            self.assertEqual(
                args[5],
                output_dir / "compare__first__vs__second__cpu1__freq.png",
            )
            self.assertEqual(
                args[6], "CPU Freq — comparison"
            )
            self.assertEqual(render.call_args.kwargs["sources"], [first, second])
            self.assertEqual(render.call_args.kwargs["align"], "elapsed")

            with patch.object(
                sys, "argv",
                [
                    "plot_cpu.py", str(first), str(second),
                    "--preset", "busy", "--cpu", "1",
                    "--label", "before", "--label", "after",
                    "--output", str(root / "custom"),
                ],
            ), patch.object(plot_cpu, "plot_cpu_comparison") as render:
                self.assertEqual(plot_cpu.main(), 0)
            args = render.call_args.args
            self.assertEqual(args[1], ["before", "after"])
            self.assertEqual(args[2], [1])
            self.assertEqual(args[3], "busy_percent")
            self.assertEqual(args[4], None)
            self.assertEqual(args[5], root / "custom.png")
            self.assertEqual(
                args[6], "CPU Busy% — comparison"
            )

    def test_cpu_cli_multi_input_rejections(self):
        first_samples = self.cpu_samples([(0, 1)] * 2)
        second_samples = self.cpu_samples([(1, 2)] * 2)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            first.write_text(json.dumps(first_samples), encoding="utf-8")
            second.write_text(json.dumps(second_samples), encoding="utf-8")

            cases = [
                (["--list-fields"], "single input"),
                (["--list-cpus"], "single input"),
                (["--y", "freq", "--group-by", "core"], "--group-by is not supported"),
                (["--y", "freq", "--top", "1"], "--top is not supported"),
                (["--y", "freq", "--rank-by", "max"],
                 "--rank-by is only meaningful together with --top"),
                (["--preset", "hotspot"],
                 "hotspot' preset is single-input only"),
                (["--y", "freq", "--label", "only"], "exactly one --label"),
                (["--y", "freq", "--cpu", "0,2"], "no CPU IDs in common"),
                (["--y", "freq", "--cpu", "9"], "does not match any CPU"),
                (["--preset", "ipc"], "Unknown field 'ipc'"),
            ]
            for arguments, message in cases:
                with self.subTest(arguments=arguments):
                    with patch.object(
                        sys, "argv",
                        ["plot_cpu.py", str(first), str(second), *arguments],
                    ):
                        with self.assertRaisesRegex(SystemExit, message):
                            plot_cpu.main()

            with patch.object(
                sys, "argv",
                [
                    "plot_cpu.py", str(first), "--y", "freq",
                    "--label", "baseline",
                ],
            ), patch.object(plot_cpu, "plot_cpu_series") as render:
                self.assertEqual(plot_cpu.main(), 0)
            self.assertEqual(render.call_args.kwargs["input_label"], "baseline")
            self.assertEqual(
                render.call_args.args[4],
                first.with_name("first__cpu0-1_2cpus__freq.png"),
            )

    def test_time_window_nanosecond_boundaries_and_field_priority(self):
        base = self.BASE
        half_ns = base * 1_000_000_000 + 500_000_000
        samples = [
            {
                "schema_version": 9, "interval": 1,
                "timestamp": base + 100,
                "timestamp_ns": half_ns,
                "timestamp_iso": "2026-03-28T10:40:00+08:00",
                "summary": {"freq": 2100.0},
            },
            {
                "schema_version": 9, "interval": 2,
                "timestamp": base + 10,
                "timestamp_iso": "2026-03-28T10:40:00+08:00",
                "summary": {"freq": 2200.0},
            },
            {
                "schema_version": 9, "interval": 3,
                "timestamp_iso": "2026-03-28T10:40:02+08:00",
                "summary": {"freq": 2300.0},
            },
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "priority.json"
            path.write_text(json.dumps(samples), encoding="utf-8")
            # A whole-second end bound includes the sub-second sample.
            inclusive = plot_sum.load_summary_series(
                path, "1:1", start_time=base, end_time=base
            )
            self.assertEqual(len(inclusive.rows), 1)
            self.assertEqual(float(inclusive.rows[0]["freq"]), 2100.0)
            # Fractional bounds remain exact instants, and start is exact.
            for start_time, end_time in (
                (base, f"{base}.499999999"),
                (f"{base}.500000001", base + 1),
            ):
                with self.subTest(start=start_time, end=end_time):
                    with self.assertRaisesRegex(
                        SystemExit, "no summary samples"
                    ):
                        plot_sum.load_summary_series(
                            path, "1:1",
                            start_time=start_time, end_time=end_time,
                        )
            exact = plot_sum.load_summary_series(
                path, "1:1",
                start_time=base + 0.5,
                end_time=base + 0.5,
            )
            self.assertEqual(len(exact.rows), 1)
            self.assertEqual(float(exact.rows[0]["freq"]), 2100.0)

            with self.assertRaisesRegex(SystemExit, "no summary samples"):
                plot_sum.load_summary_series(
                    path, "2:2", start_time=base, end_time=base + 1
                )
            whole_second = plot_sum.load_summary_series(
                path, "2:2", end_time=base + 10
            )
            self.assertEqual(len(whole_second.rows), 1)
            self.assertEqual(float(whole_second.rows[0]["freq"]), 2200.0)
            numeric = plot_sum.load_summary_series(
                path, "2:2", start_time=base + 10, end_time=base + 10
            )
            self.assertEqual(float(numeric.rows[0]["freq"]), 2200.0)

            iso = plot_sum.load_summary_series(path, "3:3", end_time=base + 2)
            self.assertEqual(len(iso.rows), 1)
            self.assertEqual(float(iso.rows[0]["freq"]), 2300.0)
            self.assertEqual(iso.x_label, "time (UTC+08:00)")

    def test_end_time_inclusive_whole_second_with_real_subsecond_export(self):
        base = self.BASE
        sub_ns = base * 1_000_000_000 + 123_456_789
        samples = [{
            "schema_version": 9,
            "interval": 1,
            "duration_us": 1_000_000,
            "timestamp": base,
            "timestamp_ns": sub_ns,
            "timestamp_iso": "2026-03-28T02:40:00.123456789+00:00",
            "summary": {"freq": 2200.0, "power00": 120000.0, "temp0": 45.0},
        }]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(samples), encoding="utf-8")

            for end_time in (
                base,
                str(base),
                float(base),
                "2026-03-28T02:40:00+00:00",
                "2026-03-28T02:40:00.123456789+00:00",
            ):
                with self.subTest(end_time=end_time):
                    series = plot_sum.load_summary_series(
                        path, end_time=end_time
                    )
                    self.assertEqual(len(series.rows), 1)
                    self.assertEqual(float(series.rows[0]["freq"]), 2200.0)

            # One nanosecond earlier than the sample is an exact instant.
            with self.assertRaisesRegex(SystemExit, "no summary samples"):
                plot_sum.load_summary_series(
                    path, end_time="2026-03-28T02:40:00.123456788+00:00"
                )
            # Start bounds stay exact: they include the sample at the second
            # boundary but not later sub-second samples.
            self.assertEqual(
                len(plot_sum.load_summary_series(
                    path, start_time=base
                ).rows),
                1,
            )
            with self.assertRaisesRegex(SystemExit, "no summary samples"):
                plot_sum.load_summary_series(path, start_time=base + 1)
            with self.assertRaisesRegex(SystemExit, "no summary samples"):
                plot_sum.load_summary_series(path, start_time=base + 0.2)

            # start > adjusted end is rejected; equal whole-second bounds work.
            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(path), "--preset", "power",
                    "--start-time", str(base + 1),
                    "--end-time", str(base),
                ],
            ):
                with self.assertRaisesRegex(SystemExit, "must not be later"):
                    plot_sum.main()
            with patch.object(
                sys, "argv",
                [
                    "plot_sum.py", str(path), "--preset", "power",
                    "--start-time", str(base),
                    "--end-time", str(base),
                ],
            ), patch.object(plot_sum, "plot_summary") as render:
                self.assertEqual(plot_sum.main(), 0)
            self.assertEqual(len(render.call_args.args[0].rows), 1)

    def test_end_time_iso_date_only_covers_whole_local_day(self):
        day_start = int(datetime(2026, 3, 28).astimezone().timestamp())
        next_day_start = int(
            datetime(2026, 3, 29).astimezone().timestamp()
        )
        second = 1_000_000_000
        day_ns = (next_day_start - day_start) * second
        offsets = (
            123_456_789,
            day_ns // 2 + 500_000_000,
            day_ns - 1,
            day_ns,
        )
        samples = [
            {
                "schema_version": 9,
                "interval": index,
                "timestamp_ns": day_start * second + offset,
                "summary": {"freq": 2000.0 + index - 1},
            }
            for index, offset in enumerate(offsets, start=1)
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "day.json"
            path.write_text(json.dumps(samples), encoding="utf-8")

            whole_day = plot_sum.load_summary_series(
                path, end_time="2026-03-28"
            )
            self.assertEqual(
                [float(row["freq"]) for row in whole_day.rows],
                [2000.0, 2001.0, 2002.0],
            )

            naive_end = plot_sum.load_summary_series(
                path, end_time="2026-03-28T23:59:59"
            )
            self.assertEqual(
                [float(row["freq"]) for row in naive_end.rows],
                [2000.0, 2001.0, 2002.0],
            )
            exact_end = plot_sum.load_summary_series(
                path, end_time="2026-03-28T23:59:59.999999999"
            )
            self.assertEqual(len(exact_end.rows), 3)
            short_end = plot_sum.load_summary_series(
                path, end_time="2026-03-28T23:59:59.999999998"
            )
            self.assertEqual(
                [float(row["freq"]) for row in short_end.rows],
                [2000.0, 2001.0],
            )

            start_midnight = plot_sum.load_summary_series(
                path, start_time="2026-03-28T00:00:00"
            )
            self.assertEqual(len(start_midnight.rows), 4)
            start_after_first = plot_sum.load_summary_series(
                path, start_time="2026-03-28T00:00:00.2"
            )
            self.assertEqual(
                [float(row["freq"]) for row in start_after_first.rows],
                [2001.0, 2002.0, 2003.0],
            )
            next_day_start = plot_sum.load_summary_series(
                path, start_time="2026-03-29"
            )
            self.assertEqual(
                [float(row["freq"]) for row in next_day_start.rows],
                [2003.0],
            )

    def test_end_time_iso_date_only_respects_dst(self):
        script = "\n".join([
            "import sys",
            "from datetime import datetime",
            "sys.path.insert(0, sys.argv[1])",
            "import armstat_loader as loader",
            "",
            "def epoch_ns(day):",
            "    return int(datetime.fromisoformat(day).astimezone().timestamp()) * 1_000_000_000",
            "",
            "spring = (epoch_ns('2026-03-09') - epoch_ns('2026-03-08')) // 3_600_000_000_000",
            "fall = (epoch_ns('2026-11-02') - epoch_ns('2026-11-01')) // 3_600_000_000_000",
            "if spring != 23 or fall != 25:",
            "    print('SKIP', spring, fall)",
            "    raise SystemExit(0)",
            "for day, next_day in (('2026-03-08', '2026-03-09'),",
            "                      ('2026-11-01', '2026-11-02')):",
            "    expected = epoch_ns(next_day) - 1",
            "    actual = loader.parse_time_window(None, day)[1]",
            "    assert actual == expected, (day, actual, expected)",
            "try:",
            "    loader.parse_time_window('2026-03-09', '2026-03-08')",
            "except SystemExit:",
            "    pass",
            "else:",
            "    raise AssertionError('start after date-only end was accepted')",
            "print('OK')",
        ])
        environment = os.environ.copy()
        environment["TZ"] = "America/New_York"
        result = subprocess.run(
            [sys.executable, "-c", script, str(SCRIPTS)],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(result.stdout.strip(), ("OK", "SKIP"))

    def test_time_window_naive_local_and_one_sided_bounds(self):
        base = self.BASE
        samples = [
            {
                "schema_version": 9, "interval": index,
                "timestamp": base + index,
                "summary": {"freq": 2000.0 + index},
            }
            for index in range(1, 4)
        ]
        naive_local = datetime.fromtimestamp(base + 2).isoformat(
            timespec="seconds"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "local.json"
            path.write_text(json.dumps(samples), encoding="utf-8")
            series = plot_sum.load_summary_series(
                path, start_time=naive_local, end_time=naive_local
            )
            self.assertEqual(len(series.rows), 1)
            self.assertEqual(float(series.rows[0]["freq"]), 2002.0)

            end_only = plot_sum.load_summary_series(
                path, end_time=base + 1
            )
            self.assertEqual(
                [float(row["freq"]) for row in end_only.rows], [2001.0]
            )
            start_only = plot_sum.load_summary_series(
                path, start_time=base + 3
            )
            self.assertEqual(
                [float(row["freq"]) for row in start_only.rows], [2003.0]
            )

    def test_multi_input_sample_axis_fallback_cli(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary_samples = self.summary_samples()
            for sample in summary_samples:
                sample.pop("timestamp")
                sample.pop("timestamp_ns")
                sample.pop("timestamp_iso")
            first = root / "first.json"
            second = root / "second.json"
            first.write_text(json.dumps(summary_samples), encoding="utf-8")
            second.write_text(json.dumps(summary_samples), encoding="utf-8")
            with patch.object(
                sys, "argv",
                ["plot_sum.py", str(first), str(second), "--preset", "power"],
            ), patch.object(plot_sum, "plot_summary_comparison") as render:
                self.assertEqual(plot_sum.main(), 0)
            args = render.call_args.args
            self.assertTrue(all(
                series.x_label == "sample" for series in args[0]
            ))
            self.assertEqual(args[0][0].x_values, [1, 2, 3, 4])
            self.assertEqual(
                args[4], root / "compare__first__vs__second__preset_power.png"
            )

            cpu_samples = self.cpu_samples([(0, 1)] * 4)
            for sample in cpu_samples:
                sample.pop("timestamp")
                sample.pop("timestamp_ns")
                sample.pop("timestamp_iso")
            cpu_first = root / "cpu-first.json"
            cpu_second = root / "cpu-second.json"
            cpu_first.write_text(json.dumps(cpu_samples), encoding="utf-8")
            cpu_second.write_text(json.dumps(cpu_samples), encoding="utf-8")
            with patch.object(
                sys, "argv",
                [
                    "plot_cpu.py", str(cpu_first), str(cpu_second),
                    "--y", "freq",
                ],
            ), patch.object(plot_cpu, "plot_cpu_comparison") as render:
                self.assertEqual(plot_cpu.main(), 0)
            args = render.call_args.args
            self.assertTrue(all(
                series.x_label == "sample" for series in args[0]
            ))
            self.assertEqual(args[0][0].x_values, [1, 2, 3, 4])
            self.assertEqual(args[2], [0, 1])
            self.assertEqual(
                args[5],
                root / (
                    "compare__cpu-first__vs__cpu-second__cpu0-1_2cpus__freq.png"
                ),
            )

            timed = root / "timed.json"
            timed.write_text(
                json.dumps(self.summary_samples()), encoding="utf-8"
            )
            with patch.object(
                sys, "argv",
                ["plot_sum.py", str(first), str(timed), "--preset", "power"],
            ):
                with self.assertRaisesRegex(SystemExit, "different x-axis types"):
                    plot_sum.main()


if __name__ == "__main__":
    unittest.main()
