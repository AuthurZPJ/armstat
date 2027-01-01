#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Test CSV streaming performance and memory usage."""

import sys
import os
import json
import tempfile
import tracemalloc
from pathlib import Path

# Add scripts directory to path
ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plot_sum
import plot_cpu


def secure_temp_path(suffix: str) -> Path:
    """Create a private temporary file path without a name-generation race."""
    fd, name = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    return Path(name)


def generate_summary_csv(num_samples: int) -> Path:
    """Generate a test summary CSV file."""
    path = secure_temp_path(".csv")
    temp_columns = ",".join(f"temp{index}" for index in range(16))
    temp_values = ",".join(f"{45.0 + index:.2f}" for index in range(16))
    with path.open("w") as f:
        f.write(
            "schema_version,interval,timestamp,timestamp_iso,Scope,freq,"
            "uncore00,power00,power01,power02,power03,power04,power05,"
            f"busy_percent,idle_percent,{temp_columns}\n"
        )
        for i in range(1, num_samples + 1):
            powers = ",".join(
                f"{100000.0 + i + index:.2f}" for index in range(6)
            )
            f.write(
                f"9,{i},1774665600,2026-03-28T10:40:00+0800,SUM,2200.00,"
                f"1600.00,{powers},50.00,50.00,{temp_values}\n"
            )
    return path


def generate_cpu_csv(num_samples: int, num_cpus: int) -> Path:
    """Generate a test CPU CSV file."""
    path = secure_temp_path(".csv")
    with path.open("w") as f:
        f.write("schema_version,interval,timestamp,timestamp_iso,CPU,freq,busy_percent,idle_percent\n")
        for i in range(1, num_samples + 1):
            for cpu in range(num_cpus):
                f.write(f"9,{i},1774665600,2026-03-28T10:40:00+0800,{cpu},2200.00,50.00,50.00\n")
    return path


def measure_memory(func, *args, **kwargs):
    """Measure peak memory usage of a function."""
    tracemalloc.start()
    result = func(*args, **kwargs)
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return result, peak


def test_summary_csv_streaming():
    """Test summary CSV streaming."""
    print("\n=== Summary CSV Streaming Test ===")
    
    # Generate test file with 10000 samples
    csv_path = generate_summary_csv(10000)
    
    try:
        # Test 1: Full load (no streaming)
        series1, mem1 = measure_memory(plot_sum.load_summary_series, csv_path)
        print(f"Full load: {len(series1.rows)} rows, {mem1 / 1024:.1f} KB peak memory")
        
        # Test 2: Streaming load with sample_range
        series2, mem2 = measure_memory(
            plot_sum.load_summary_series, csv_path, "100:200"
        )
        print(f"Stream load (100:200): {len(series2.rows)} rows, {mem2 / 1024:.1f} KB peak memory")
        
        # Verify correctness
        assert len(series1.rows) == 10000, f"Expected 10000 rows, got {len(series1.rows)}"
        assert len(series2.rows) == 101, f"Expected 101 rows (100-200 inclusive), got {len(series2.rows)}"
        assert [
            field for field in series1.numeric_fields
            if field.startswith("power")
        ] == [f"power{index:02d}" for index in range(6)]
        assert [
            field for field in series1.numeric_fields
            if field.startswith("temp")
        ] == [f"temp{index}" for index in range(16)]
        assert float(series2.rows[0]["power00"]) == 100100.0
        assert float(series2.rows[0]["power05"]) == 100105.0
        assert float(series2.rows[0]["temp0"]) == 45.0
        assert float(series2.rows[0]["temp4"]) == 49.0
        assert float(series2.rows[0]["temp15"]) == 60.0
        assert plot_sum.resolve_preset(series1, "temp")[0] == [
            f"temp{index}" for index in range(16)
        ]
        
        # Verify memory reduction
        reduction = (mem1 - mem2) / mem1 * 100
        print(f"Memory reduction: {reduction:.1f}%")
        
        assert reduction > 50, "Summary range must reduce peak retained memory"
        print("✓ Streaming significantly reduces memory usage")
            
    finally:
        csv_path.unlink()


def test_summary_csv_legacy_power_alias():
    """A legacy power column canonicalizes to power00."""
    path = secure_temp_path(".csv")
    try:
        path.write_text(
            "schema_version,interval,timestamp,timestamp_iso,Scope,"
            "freq,power\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,2200.00,100000.00\n",
            encoding="utf-8",
        )
        series = plot_sum.load_summary_series(path, fields=["power_mw"])
        assert series.numeric_fields == ["power00"]
        assert series.rows[0]["power00"] == "100000.00"
        assert plot_sum.resolve_preset(series, "power")[0] == ["power00"]
    finally:
        path.unlink()


def test_summary_csv_legacy_temp_aliases():
    """Legacy vdie/temp_vdie headers canonicalize to temp0..temp3."""
    path = secure_temp_path(".csv")
    try:
        path.write_text(
            "schema_version,interval,timestamp,timestamp_iso,Scope,"
            "freq,vdie0,temp_vdie1,temp_vdie3,temp4,temp15\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,"
            "2200.00,40.00,41.00,43.00,44.00,55.00\n",
            encoding="utf-8",
        )
        series = plot_sum.load_summary_series(path)
        assert series.numeric_fields == [
            "freq", "temp0", "temp1", "temp3", "temp4", "temp15"
        ]
        assert series.rows[0]["temp0"] == "40.00"
        assert series.rows[0]["temp1"] == "41.00"
        assert series.rows[0]["temp3"] == "43.00"
        assert series.rows[0]["temp15"] == "55.00"
        assert plot_sum.resolve_preset(series, "temp")[0] == [
            "temp0", "temp1", "temp3", "temp4", "temp15"
        ]
        projected = plot_sum.load_summary_series(
            path, fields=["vdie0", "temp_vdie3"]
        )
        assert projected.numeric_fields == ["temp0", "temp3"]
        assert projected.rows[0]["temp0"] == "40.00"
        assert projected.rows[0]["temp3"] == "43.00"
    finally:
        path.unlink()


def test_summary_csv_legacy_mem_bw_header():
    """A legacy mem_bw column stays a raw field, not a canonical metric."""
    path = secure_temp_path(".csv")
    try:
        path.write_text(
            "schema_version,interval,timestamp,timestamp_iso,Scope,"
            "freq,mem_bw\n"
            "9,1,1774665600,2026-03-28T10:40:00+0800,SUM,"
            "2200.00,1234.50\n",
            encoding="utf-8",
        )
        series = plot_sum.load_summary_series(path)
        assert series.numeric_fields == ["freq", "mem_bw"]
        assert series.rows[0]["mem_bw"] == "1234.50"
        assert plot_sum.field_list_label("mem_bw") == "mem_bw"
        panels, skipped = plot_sum.build_summary_overview(series)
        assert panels == [["freq"]]
        assert skipped == ["Power", "Temp", "IPC", "Busy%"]
        assert plot_sum.resolve_preset(series, "freq")[0] == ["freq"]
    finally:
        path.unlink()


def test_cpu_csv_streaming():
    """Test CPU CSV streaming."""
    print("\n=== CPU CSV Streaming Test ===")
    
    # Generate test file with 1000 samples, 8 CPUs
    csv_path = generate_cpu_csv(1000, 8)
    
    try:
        # Test 1: Full load (no streaming)
        series1, mem1 = measure_memory(plot_cpu.load_cpu_series, csv_path)
        print(f"Full load: {len(series1.samples)} samples, {mem1 / 1024:.1f} KB peak memory")
        
        # Test 2: Streaming load with sample_range
        series2, mem2 = measure_memory(
            plot_cpu.load_cpu_series, csv_path, "100:200"
        )
        print(f"Stream load (100:200): {len(series2.samples)} samples, {mem2 / 1024:.1f} KB peak memory")
        
        # Verify correctness
        assert len(series1.samples) == 1000, f"Expected 1000 samples, got {len(series1.samples)}"
        assert len(series2.samples) == 101, f"Expected 101 samples (100-200 inclusive), got {len(series2.samples)}"
        
        # Verify memory reduction
        reduction = (mem1 - mem2) / mem1 * 100
        print(f"Memory reduction: {reduction:.1f}%")
        
        assert reduction > 50, "CPU range must reduce peak retained memory"
        print("✓ Streaming significantly reduces memory usage")

        projected, projected_memory = measure_memory(
            plot_cpu.load_cpu_series, csv_path, cpu_filter=[3], fields=["freq"]
        )
        assert len(projected.samples) == 1000
        assert projected.cpu_ids == [3]
        assert projected.numeric_fields == ["freq"]
        assert all(set(sample) == {3} and set(sample[3]) == {"freq"}
                   for sample in projected.samples)
        assert projected_memory < mem1 * 0.4, "CPU/field projection must occur before retention"
        print(f"CPU3/freq projection: {projected_memory / 1024:.1f} KB peak memory")
            
    finally:
        csv_path.unlink()


def test_json_range_streaming():
    """JSON now applies the same inclusive range while loading as CSV."""
    print("\n=== JSON Loading Test ===")
    
    # Generate a small JSON file
    json_path = secure_temp_path(".json")
    data = [
        {
            "schema_version": 9,
            "interval": i,
            "timestamp": 1774665600 + i,
            "summary": {"freq": 2200.0, "busy_percent": 50.0}
        }
        for i in range(1, 101)
    ]
    json_path.write_text(json.dumps(data))
    
    try:
        series1, _ = measure_memory(plot_sum.load_summary_series, json_path)
        series2, _ = measure_memory(plot_sum.load_summary_series, json_path, "10:20")
        
        assert len(series1.rows) == 100, f"Expected 100 rows, got {len(series1.rows)}"
        assert len(series2.rows) == 11, f"Expected 11 selected rows, got {len(series2.rows)}"
        assert [row["__interval_index"] for row in series2.rows] == list(range(10, 21))
        print("✓ JSON retains only the selected inclusive range")
        
    finally:
        json_path.unlink()


def test_json_cpu_projection_memory():
    """Memory follows selected samples/CPUs/fields, plus one decoded sample."""
    path = secure_temp_path(".json")
    try:
        with path.open("w", encoding="utf-8") as handle:
            handle.write("[")
            for index in range(1, 1001):
                if index > 1:
                    handle.write(",")
                json.dump({
                    "schema_version": 9, "interval": index,
                    "cpus": [
                        {"cpu": cpu, "freq": 2000.0 + index,
                         "busy_percent": 50.0, "idle_percent": 50.0,
                         "pmu": {f"event_{event}": index + event for event in range(8)}}
                        for cpu in range(16)
                    ],
                }, handle)
            handle.write("]")
        full, full_memory = measure_memory(plot_cpu.load_cpu_series, path)
        projected, projected_memory = measure_memory(
            plot_cpu.load_cpu_series, path, cpu_filter=[3], fields=["freq"]
        )
        window, window_memory = measure_memory(
            plot_cpu.load_cpu_series, path, "100:200", cpu_filter=[3], fields=["freq"]
        )
        assert len(full.samples) == len(projected.samples) == 1000
        assert len(window.samples) == 101
        assert projected.cpu_ids == window.cpu_ids == [3]
        assert window.numeric_fields == ["freq"]
        assert all(set(sample) == {3} and set(sample[3]) == {"freq"}
                   for sample in projected.samples)
        assert projected_memory < full_memory * 0.35
        assert window_memory < full_memory * 0.2
        print(f"JSON full: {full_memory / 1024:.1f} KB; CPU3/freq: "
              f"{projected_memory / 1024:.1f} KB; window: {window_memory / 1024:.1f} KB")
    finally:
        path.unlink()


if __name__ == "__main__":
    print("Testing CSV streaming optimization...")
    
    try:
        test_summary_csv_streaming()
        test_summary_csv_legacy_power_alias()
        test_summary_csv_legacy_temp_aliases()
        test_summary_csv_legacy_mem_bw_header()
        test_cpu_csv_streaming()
        test_json_range_streaming()
        test_json_cpu_projection_memory()
        
        print("\n" + "="*50)
        print("All streaming tests passed!")
        print("="*50)
        
    except AssertionError as e:
        print(f"\n✗ Test failed: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
