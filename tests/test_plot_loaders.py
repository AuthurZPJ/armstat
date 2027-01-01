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
                        "summary": {"freq": 99, "power": 1000},
                        "cpus": [{"cpu": 0, "freq": 100, "package": 0,
                                  "idle_percent": 90.0,
                                  "pmu": {"cycles": 10, "instructions": 20}},
                                 {"cpu": 1, "freq": 200, "package": 1,
                                  "idle_percent": 80.0,
                                  "pmu": {"cycles": 30, "instructions": 40}}],
                    }]), encoding="utf-8")
                else:
                    path.write_text(
                        "schema_version,interval,Scope,CPU,Package,summary.freq,summary.power,"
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
                     "--y", "freq", "--cpu-filter", "99"],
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
                 "summary": {"power": 10 ** 400}},
                {"schema_version": 9, "interval": 2,
                 "summary": {"power": 1000}},
            ]), encoding="utf-8")
            series = armstat_loader.load_summary_series(path)
            values = plot_sum.extract_series(series.rows, "power")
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
        self.assertEqual(plot_sum.field_axis_label(["power"]), "power (mW)")
        self.assertEqual(
            plot_cpu.field_axis_label(["lpi0_usage"]), "lpi0_usage (/s)"
        )
        self.assertEqual(
            plot_sum.field_axis_label(["unknown", "power"]),
            "unknown, power (mW)",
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
            {"power": float("inf"), "temp0": 45.0}
        ])

        self.assertNotIn("power", fields)
        self.assertIn("temp0", fields)

    def test_non_finite_values_become_plot_gaps(self):
        rows = [
            {"power": 10.0},
            {"power": float("inf")},
            {"power": "-inf"},
            {"power": 40.0},
        ]

        values = plot_sum.extract_series(rows, "power")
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
                    "uncore_freq": 1600.0,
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
        self.assertIn("uncore_freq", series.numeric_fields)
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
                    "uncore_freq": 1600.0,
                },
            }
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path)
            left_fields, right_fields, _ = plot_sum.resolve_preset(series, "freq")

        self.assertEqual(left_fields, ["freq", "uncore_freq"])
        self.assertEqual(right_fields, [])

    def test_summary_presets_reject_missing_required_fields(self):
        series = plot_sum.SeriesData(
            x_values=[1],
            x_label="sample",
            rows=[{"temp0": 45.0}],
            numeric_fields=["temp0"],
        )

        for preset in (
            "freq", "power", "power-temp", "idle-lpi", "busy-bounds", "sysstat"
        ):
            with self.subTest(preset=preset), self.assertRaises(SystemExit):
                plot_sum.resolve_preset(series, preset)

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
                "summary": {"freq": None, "power": 120000.0},
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "summary.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            series = plot_sum.load_summary_series(path, "2:2")

        self.assertNotIn("freq", series.numeric_fields)
        self.assertIn("power", series.numeric_fields)
        self.assertIn("freq", series.available_fields)
        self.assertIn("power", series.available_fields)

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

    def test_sysstat_preset_treats_memory_bandwidth_as_optional(self):
        fields = ["ctx_switches", "interrupts", "soft_interrupts"]
        series = plot_sum.SeriesData(
            x_values=[1],
            x_label="sample",
            rows=[{field: 1 for field in fields}],
            numeric_fields=fields,
        )

        left_fields, right_fields, _ = plot_sum.resolve_preset(series, "sysstat")

        self.assertEqual(left_fields, fields)
        self.assertEqual(right_fields, [])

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
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,Scope,CPU,Package,summary.power,package.freq,cpu.freq,summary.pmu.cycles,cpu.pmu.cycles\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,SUM,,,120000,,,999,\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,PKG,,0,,2200.00,,,\n"
            "9,1,1774665600,1774665600123456789,2026-03-28T10:40:00.123456789+0800,CPU,0,,,,2200.00,,123\n"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "mixed.csv"
            path.write_text(content, encoding="utf-8")
            series = plot_sum.load_summary_series(path)

        self.assertEqual(len(series.rows), 1)
        self.assertIn("power", series.numeric_fields)
        self.assertIn("pmu.cycles", series.numeric_fields)

    def test_summary_csv_range_counts_only_summary_rows(self):
        content = (
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,Scope,CPU,Package,summary.power,package.freq,cpu.freq\n"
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
        self.assertEqual(series.rows[0]["power"], "200")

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
            "schema_version,interval,timestamp,timestamp_ns,timestamp_iso,Scope,CPU,Package,summary.power,package.freq,cpu.freq,summary.pmu.cycles,cpu.pmu.cycles\n"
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
            ("freq", "idle", "busy", "iowait", "ipc", "irq"),
        )
        self.assertNotIn("temp", plot_cpu.PRESETS)
        self.assertEqual(
            plot_sum.PRESET_NAMES,
            (
                "freq", "power", "temp", "power-temp", "idle-lpi",
                "busy-bounds", "sysstat",
            ),
        )
        self.assertEqual(plot_cpu.parse_cpu_preset("FREQ"), "freq")
        with self.assertRaisesRegex(
            argparse.ArgumentTypeError,
            "CPU temperature is summary-only.*"
            "armstat-plot-summary --preset temp",
        ):
            plot_cpu.parse_cpu_preset("temp")
        with self.assertRaisesRegex(
            argparse.ArgumentTypeError,
            r"invalid choice: 'bogus'.*freq, idle, busy, iowait, ipc, irq",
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
            "armstat-plot-summary --preset temp",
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
            self.assertIn("armstat-plot-summary --preset temp", stderr)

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
        for requested in ("temp", "temp0", "temperature"):
            with self.subTest(requested=requested):
                with self.assertRaisesRegex(
                    SystemExit,
                    "Temperature is a summary-only field; use "
                    "'armstat-plot-summary --preset temp'",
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
                    "summary": {"freq": 2200.0, "power": 120000.0},
                }],
            )
            for field, pattern in (
                ("irq", "For summary interrupts use 'interrupts'"),
                ("temp", "Temperature is a summary-only field"),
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
                         "--cpu-filter", "1"],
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
                        "power": 120000.0,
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
                "full.json", {"freq": 2200.0, "temp0": 45.0, "temp1": None}
            )
            gap = write_summary(
                "gap.json", {"freq": None, "temp0": None, "temp1": None}
            )
            gap_more = write_summary(
                "gap-more.json",
                {"freq": None, "temp0": None, "temp1": None, "temp2": None},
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
            # comparison aligns to A's numeric temp0 and warns rather than
            # reporting that the preset resolves to different fields.
            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(full), str(gap), "--preset", "temp",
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

            lpi_full = write_summary(
                "lpi-full.json",
                {
                    "busy_percent": 1.0,
                    "idle_percent": 99.0,
                    "lpi0": 50.0,
                    "lpi1": None,
                },
            )
            lpi_gap = write_summary(
                "lpi-gap.json",
                {
                    "busy_percent": 1.0,
                    "idle_percent": 99.0,
                    "lpi0": None,
                    "lpi1": None,
                },
            )
            exc, render, _stdout, stderr = self.run_main(
                plot_sum,
                [str(lpi_full), str(lpi_gap), "--preset", "idle-lpi",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsNone(exc)
            self.assertTrue(render.called)
            self.assertIn(
                "Warning: skipping summary 'lpi0' lines with no numeric "
                "data: B",
                stderr,
            )
            self.assertEqual(
                render.call_args.args[2],
                ["busy_percent", "idle_percent", "lpi0"],
            )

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

            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(gap), str(gap_more), "--preset", "temp",
                 "--label", "A", "--label", "B"],
                "plot_summary_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("no numeric values", str(exc))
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
            ("idle", ("freq",), "Capture CPU idle rows"),
            ("iowait", ("freq",), "Capture CPU iowait rows"),
            ("ipc", ("freq",), "Capture PMU events"),
            ("irq", ("freq",), "Capture CPU IRQ rows"),
        )
        for preset, fields, hint in cpu_cases:
            with self.subTest(preset=preset):
                with self.assertRaisesRegex(SystemExit, hint) as context:
                    plot_cpu.resolve_preset(cpu_series(fields), preset)
                message = str(context.exception)
                self.assertIn(preset, message)
                self.assertIn("Use --list-fields", message)
        for preset, hint in (
            ("idle-lpi", "Capture idle statistics"),
            ("busy-bounds", "Capture idle statistics"),
            ("sysstat", "Capture sysstat summary rows"),
        ):
            with self.subTest(summary_preset=preset):
                with self.assertRaisesRegex(SystemExit, hint) as context:
                    plot_sum.resolve_preset(
                        summary_series(["freq"]), preset
                    )
                message = str(context.exception)
                self.assertIn(preset, message)
                self.assertIn("armstat -S -s", message)
        for preset in ("temp", "power-temp"):
            with self.subTest(temp_preset=preset):
                with self.assertRaisesRegex(
                    SystemExit,
                    "does not contain any summary temperature field",
                ) as context:
                    plot_sum.resolve_preset(
                        summary_series(["power"]), preset
                    )
                self.assertIn("temperature sensors", str(context.exception))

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
                [str(cpu_path), "--preset", "irq"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("Capture CPU IRQ rows", str(exc))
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
                [str(summary_path), "--preset", "busy-bounds"],
                "plot_summary",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn("Capture idle statistics", str(exc))
            self.assertFalse(render.called)

    def test_summary_busy_bounds_preset_resolves_and_rejects_missing(self):
        fields = [
            "total_busy_percent",
            "any_busy_min_percent",
            "any_busy_max_percent",
        ]
        series = plot_sum.SeriesData(
            x_values=[1], x_label="sample",
            rows=[{field: 1.0 for field in fields}],
            numeric_fields=fields,
        )
        left, right, title = plot_sum.resolve_preset(series, "busy-bounds")
        self.assertEqual(left, fields)
        self.assertEqual(right, [])
        self.assertEqual(title, "armstat summary: busy bounds")

        for missing_index, missing_field in enumerate(fields):
            partial = [
                field for index, field in enumerate(fields)
                if index != missing_index
            ]
            with self.subTest(missing=missing_field):
                partial_series = plot_sum.SeriesData(
                    x_values=[1], x_label="sample",
                    rows=[{field: 1.0 for field in partial}],
                    numeric_fields=partial,
                )
                with self.assertRaisesRegex(
                    SystemExit,
                    f"requires fields missing.*{missing_field}",
                ) as context:
                    plot_sum.resolve_preset(
                        partial_series, "busy-bounds"
                    )
                self.assertIn(
                    "Capture idle statistics", str(context.exception)
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = self.write_json(
                Path(tmpdir), "summary.json",
                [{
                    "schema_version": 9, "interval": 1,
                    "timestamp": self.BASE,
                    "summary": {
                        "freq": 2200.0,
                        "total_busy_percent": 120.0,
                        "any_busy_min_percent": 60.0,
                        "any_busy_max_percent": 100.0,
                    },
                }],
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_sum,
                [str(path), "--preset", "busy-bounds"],
                "plot_summary",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[1], fields)
            self.assertEqual(args[2], [])
            self.assertEqual(args[4], "armstat summary: busy bounds")

    def test_cpu_irq_preset_and_capture_hint(self):
        series = plot_cpu.CpuSeriesData(
            x_values=[1], x_label="sample",
            samples=[{0: {"irq": 42.0, "freq": 2200.0}}],
            cpu_ids=[0], numeric_fields=["freq", "irq"],
        )
        left, right, title = plot_cpu.resolve_preset(series, "irq")
        self.assertEqual(left, "irq")
        self.assertIsNone(right)
        self.assertEqual(title, "armstat CPUs: IRQ")

        missing = plot_cpu.CpuSeriesData(
            x_values=[1], x_label="sample",
            samples=[{0: {"freq": 2200.0}}],
            cpu_ids=[0], numeric_fields=["freq"],
        )
        with self.assertRaisesRegex(
            SystemExit, "Capture CPU IRQ rows"
        ) as context:
            plot_cpu.resolve_preset(missing, "irq")
        self.assertIn("armstat -s sysstat", str(context.exception))

        with tempfile.TemporaryDirectory() as tmpdir:
            path = self.write_json(
                Path(tmpdir), "cpus.json",
                self.cpu_export([{
                    "cpu": 0, "package": 0, "core": 0, "node": 0,
                    "freq": 2200.0, "irq": 42.0,
                }]),
            )
            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(path), "--preset", "irq"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            args = render.call_args.args
            self.assertEqual(args[2], "irq")
            self.assertIsNone(args[3])
            self.assertEqual(args[5], "armstat CPUs: IRQ")

    def test_no_field_error_lists_presets_and_help_epilogs(self):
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
                plot_cpu, [str(cpu_path)], "plot_cpu_series"
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "Available presets: freq, idle, busy, iowait, ipc, irq",
                str(exc),
            )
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
                plot_sum, [str(summary_path)], "plot_summary"
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertIn(
                "Available presets: freq, power, temp, power-temp, "
                "idle-lpi, busy-bounds, sysstat",
                str(exc),
            )
            self.assertFalse(render.called)

        for script, phrases in (
            ("plot_cpu.py", (
                "Common tasks:",
                "Preset captures:",
                "Selection and limits:",
                "Time window:",
                "--max-cpus N",
                "CPU rows never carry temperature",
                "armstat-plot-summary --preset temp",
                "standalone 'core' or 'package'",
                "At most 8 CPUs or groups",
            )),
            ("plot_sum.py", (
                "Common tasks:",
                "Preset captures:",
                "Time window:",
                "busy-bounds",
                "idle-lpi",
                "whole-second --end-time includes that entire second",
                "Temperature is a summary-only field",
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

    def test_group_by_topology_hint_and_rank_by_requires_top(self):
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
            self.assertRegex(
                str(exc),
                "--rank-by is only meaningful together with --top",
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
            ("0-1..3", "Invalid --cpu-filter token"),
            ("0..3-5", "Invalid --cpu-filter token"),
            ("0-1-3", "Invalid --cpu-filter token"),
            ("0...3", "Invalid --cpu-filter token"),
            ("-1", "Invalid --cpu-filter token"),
            ("a", "Invalid --cpu-filter token"),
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
                [str(path), "--y", "freq", "--cpu-filter", "0..2"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], [0, 1, 2])
            for expr, pattern in (
                ("3-0", "ascending"),
                ("1024", "between 0 and 1023"),
                ("0-1..3", "Invalid --cpu-filter token"),
                ("0,core", "must be used alone"),
            ):
                with self.subTest(cli_filter=expr):
                    exc, render, _stdout, _stderr = self.run_main(
                        plot_cpu,
                        [str(path), "--y", "freq",
                         "--cpu-filter", expr],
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
                [str(path), "--y", "freq", "--cpu-filter", "0,9"],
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
                         "--cpu-filter", keyword],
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
                 "--cpu-filter", "core"],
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
                         "--cpu-filter", f"0,{keyword}"],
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
                         "--cpu-filter", keyword],
                        "plot_cpu_series",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertIn("topology field(s)", str(exc))
                    self.assertIn(
                        "Capture with 'armstat --with-cpu'", str(exc)
                    )
                    self.assertFalse(render.called)

    def test_cpu_max_cpus_limit_single_grouped_and_comparison(self):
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
            ten = self.write_json(
                root, "ten.json", self.cpu_export(rows)
            )
            ten2 = self.write_json(
                root, "ten2.json", self.cpu_export(rows)
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu, [str(ten), "--y", "freq"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertRegex(
                str(exc),
                "selected plot contains 10 CPUs, exceeding --max-cpus 8",
            )
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--max-cpus", "10"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(10)))
            self.assertEqual(
                render.call_args.args[4],
                root / "ten__cpu0-9_10cpus__freq.png",
            )

            exc, render, _stdout, _stderr = self.run_main(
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

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--top", "9"],
                "plot_cpu_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertRegex(
                str(exc),
                "selected top 9 CPUs exceed --max-cpus 8",
            )
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--top", "9",
                 "--max-cpus", "9"],
                "plot_cpu_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[1], list(range(1, 10)))

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--group-by", "core"],
                "plot_group_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertRegex(
                str(exc),
                "grouped plot contains 10 groups, exceeding --max-cpus 8",
            )
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--group-by", "core",
                 "--max-cpus", "10"],
                "plot_group_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(len(render.call_args.args[1]), 10)
            self.assertEqual(
                render.call_args.args[5],
                root / "ten__core_10groups__freq.png",
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--group-by", "core",
                 "--top", "8"],
                "plot_group_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(len(render.call_args.args[1]), 8)
            self.assertEqual(
                render.call_args.args[5],
                root / "ten__top8_core_8groups__freq.png",
            )

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--group-by", "core",
                 "--top", "9"],
                "plot_group_series",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertRegex(
                str(exc),
                "selected top 9 groups exceed --max-cpus 8",
            )
            self.assertFalse(render.called)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), "--y", "freq", "--group-by", "core",
                 "--top", "9", "--max-cpus", "9"],
                "plot_group_series",
            )
            self.assertIsNone(exc)
            self.assertEqual(len(render.call_args.args[1]), 9)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), str(ten2), "--y", "freq"],
                "plot_cpu_comparison",
            )
            self.assertIsInstance(exc, SystemExit)
            self.assertRegex(
                str(exc),
                "comparison contains 10 common CPUs, exceeding "
                "--max-cpus 8",
            )
            self.assertFalse(render.called)

            exc, render, _stdout, cli_stderr = self.run_main(
                plot_cpu,
                [str(ten), str(ten2), "--y", "freq", "--max-cpus", "10"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[2], list(range(10)))
            self.assertNotIn("Warning", cli_stderr)

            exc, render, _stdout, _stderr = self.run_main(
                plot_cpu,
                [str(ten), str(ten2), "--y", "freq",
                 "--cpu-filter", "0..3"],
                "plot_cpu_comparison",
            )
            self.assertIsNone(exc)
            self.assertEqual(render.call_args.args[2], [0, 1, 2, 3])

            for value, pattern in (
                ("0", "must be a positive integer"),
                ("-1", "must be a positive integer"),
                ("x", "invalid positive integer value"),
            ):
                with self.subTest(max_cpus=value):
                    exc, render, _stdout, cli_stderr = self.run_main(
                        plot_cpu,
                        [str(ten), "--y", "freq",
                         "--max-cpus", value],
                        "plot_cpu_series",
                    )
                    self.assertIsInstance(exc, SystemExit)
                    self.assertEqual(exc.code, 2)
                    self.assertRegex(cli_stderr, pattern)
                    self.assertFalse(render.called)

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

        class FakeMdates:
            AutoDateLocator = FakeLocator
            ConciseDateFormatter = FakeFormatter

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
        self.assertIsInstance(axis.xaxis.locator, FakeLocator)
        self.assertIsInstance(axis.xaxis.formatter, FakeFormatter)
        self.assertEqual(axis.xaxis.locator.tz, plus_eight)
        self.assertEqual(axis.xaxis.formatter.tz, plus_eight)

        axis = FakeAxis()
        plot_render.configure_time_axis(
            axis, [stamp, stamp + timedelta(seconds=1)], FakeMdates
        )
        self.assertIsNone(axis.xlim)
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
                    "power": 100000.0 + index,
                    "temp0": None if index == 3 else 40.0 + index,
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
            "Scope,freq,power,temp0\n"
        ]
        for sample in samples:
            summary = sample["summary"]
            temp = "" if summary["temp0"] is None else f"{summary['temp0']:.1f}"
            lines.append(
                f"9,{sample['interval']},{sample['timestamp']},"
                f"{sample['timestamp_ns']},{sample['timestamp_iso']},SUM,"
                f"{summary['freq']:.1f},{summary['power']:.1f},{temp}\n"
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
        same = [summary(["freq", "power"]), summary(["freq", "power"])]
        self.assertEqual(
            armstat_loader.resolve_common_field("Freq", same, sources), "freq"
        )
        with self.assertRaisesRegex(SystemExit, "Unknown field 'power'.*b.json"):
            armstat_loader.resolve_common_field(
                "power", [summary(["power"]), summary(["freq"])], sources
            )
        with self.assertRaisesRegex(SystemExit, "resolves differently"):
            armstat_loader.resolve_common_field(
                "freq",
                [summary(["freq"]), summary(["cpu.freq"])],
                sources,
            )

        left, right, title = plot_sum.resolve_common_preset(
            same, sources, "power"
        )
        self.assertEqual(left, ["power"])
        self.assertEqual(right, [])
        self.assertIn("power", title)
        with self.assertRaisesRegex(SystemExit, "different fields"):
            plot_sum.resolve_common_preset(
                [summary(["freq", "uncore_freq"]), summary(["freq"])],
                sources,
                "freq",
            )
        with self.assertRaisesRegex(SystemExit, "requires fields missing"):
            plot_sum.resolve_common_preset(
                [summary(["power"]), summary(["freq"])], sources, "power"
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
        self.assertIn("frequency", title)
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
                first, ["power"], [], preset="power"
            ),
            Path("/tmp/a/run__preset_power.png"),
        )
        comparison = plot_sum.build_comparison_output_path(
            [first, second],
            ["run (1)", "run (2)"],
            ["power"],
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
            self.assertEqual(args[2], ["power"])
            self.assertEqual(args[3], [])
            self.assertEqual(
                args[4],
                output_dir / "compare__run_1__vs__run_2__preset_power.png",
            )
            self.assertEqual(args[5], "armstat summary: power (comparison)")
            self.assertEqual(render.call_args.kwargs["sources"], [first, second])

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
            sample["summary"]["uncore_freq"] = 1600.0
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "plain.json"
            second = root / "uncore.json"
            first.write_text(json.dumps(without_uncore), encoding="utf-8")
            second.write_text(json.dumps(with_uncore), encoding="utf-8")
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
            self.assertIsNone(args[6])
            self.assertEqual(render.call_args.kwargs["sources"], [first, second])

            with patch.object(
                sys, "argv",
                [
                    "plot_cpu.py", str(first), str(second),
                    "--preset", "busy", "--cpu-filter", "1",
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
                args[6], "armstat CPUs: busy (comparison)"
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
                (["--y", "freq", "--label", "only"], "exactly one --label"),
                (["--y", "freq", "--cpu-filter", "0,2"], "no CPU IDs in common"),
                (["--y", "freq", "--cpu-filter", "9"], "does not match any CPU"),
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

    def test_cpu_cli_multi_right_axis_and_many_common_cpus(self):
        cpu_ids = tuple(range(10))
        samples = self.cpu_samples([cpu_ids, cpu_ids])
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            first.write_text(json.dumps(samples), encoding="utf-8")
            second.write_text(json.dumps(samples), encoding="utf-8")

            # Comparisons now enforce the unified --max-cpus limit (default 8)
            # instead of warning and continuing with ten CPUs.
            for arguments, message in (
                (["--y", "freq", "--y2", "busy_percent"],
                 "10 common CPUs, exceeding --max-cpus 8"),
                (["--y", "freq", "--y2", "busy_percent",
                  "--max-cpus", "9"],
                 "10 common CPUs, exceeding --max-cpus 9"),
            ):
                with self.subTest(arguments=arguments):
                    with patch.object(
                        sys, "argv",
                        ["plot_cpu.py", str(first), str(second), *arguments],
                    ), patch.object(
                        plot_cpu, "plot_cpu_comparison"
                    ) as render:
                        with self.assertRaisesRegex(SystemExit, message):
                            plot_cpu.main()
                    self.assertFalse(render.called)

            stderr = io.StringIO()
            with patch.object(
                sys, "argv",
                [
                    "plot_cpu.py", str(first), str(second),
                    "--y", "freq", "--y2", "busy_percent",
                    "--max-cpus", "10",
                ],
            ), patch.object(plot_cpu, "plot_cpu_comparison") as render, \
                    patch("sys.stderr", stderr):
                self.assertEqual(plot_cpu.main(), 0)
            args = render.call_args.args
            self.assertEqual(args[2], list(cpu_ids))
            self.assertEqual(args[3], "freq")
            self.assertEqual(args[4], "busy_percent")
            self.assertEqual(
                args[5],
                root / (
                    "compare__first__vs__second__cpu0-9_10cpus__"
                    "freq__vs__busy_percent.png"
                ),
            )
            self.assertNotIn("Warning", stderr.getvalue())
            self.assertNotIn("consider narrowing", stderr.getvalue())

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
            "summary": {"freq": 2200.0, "power": 120000.0, "temp0": 45.0},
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
