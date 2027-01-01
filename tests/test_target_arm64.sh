#!/bin/sh
# SPDX-License-Identifier: GPL-2.0

set -eu

src_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
armstat_bin=${ARMSTAT_BIN:-./armstat}
case $armstat_bin in
/*)
	armstat_abs=$armstat_bin
	;;
*)
	armstat_abs=$(CDPATH= cd -- "$(dirname -- "$armstat_bin")" && pwd)/$(basename -- "$armstat_bin")
	;;
esac
sample_interval=${ARMSTAT_TARGET_INTERVAL:-0.1}
sample_count=${ARMSTAT_TARGET_SAMPLES:-5}
soak_iterations=${ARMSTAT_SOAK_ITERATIONS:-0}
soak_interval=${ARMSTAT_SOAK_INTERVAL:-1}
max_rss_kib=${ARMSTAT_MAX_RSS_KIB:-262144}
max_open_fds=${ARMSTAT_MAX_OPEN_FDS:-}
max_open_fds_explicit=0
if [ -n "$max_open_fds" ]; then
	max_open_fds_explicit=1
fi
max_diagnostic_lines=${ARMSTAT_MAX_DIAGNOSTIC_LINES:-16}
min_valid_percent=${ARMSTAT_MIN_VALID_PERCENT:-95}
require_freq=${ARMSTAT_REQUIRE_FREQ:-0}
require_pmu=${ARMSTAT_REQUIRE_PMU:-0}
require_cpuidle=${ARMSTAT_REQUIRE_CPUIDLE:-0}
require_power=${ARMSTAT_REQUIRE_POWER:-0}
require_temp=${ARMSTAT_REQUIRE_TEMP:-0}
require_uncore=${ARMSTAT_REQUIRE_UNCORE:-0}
tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/armstat-target.XXXXXX")
child_pid=
monitor_pid=

cleanup()
{
	if [ -n "$monitor_pid" ]; then
		kill -TERM "$monitor_pid" 2>/dev/null || true
		wait "$monitor_pid" 2>/dev/null || true
	fi
	if [ -n "$child_pid" ] && kill -0 "$child_pid" 2>/dev/null; then
		kill -TERM "$child_pid" 2>/dev/null || true
		wait "$child_pid" 2>/dev/null || true
	fi
	rm -rf "$tmp_dir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

require_positive_integer()
{
	name=$1
	value=$2
	case $value in
	''|*[!0-9]*|0)
		echo "$name must be a positive integer" >&2
		exit 1
		;;
	esac
}

require_boolean()
{
	name=$1
	value=$2
	case $value in
	0|1)
		;;
	*)
		echo "$name must be 0 or 1" >&2
		exit 1
		;;
	esac
}

require_percentage()
{
	name=$1
	value=$2
	case $value in
	''|*[!0-9]*)
		echo "$name must be an integer from 1 through 100" >&2
		exit 1
		;;
	esac
	if [ "$value" -lt 1 ] || [ "$value" -gt 100 ]; then
		echo "$name must be an integer from 1 through 100" >&2
		exit 1
	fi
}

probe_value()
{
	awk -v key="$1:" '$1 == key { print $2; exit }' "$tmp_dir/probe.txt"
}

require_probe_yes()
{
	name=$1
	value=$2
	if [ "$value" != yes ]; then
		echo "target-test requires $name, but --probe reported ${value:-missing}" >&2
		exit 1
	fi
}

case $soak_iterations in
''|*[!0-9]*)
	echo "ARMSTAT_SOAK_ITERATIONS must be a non-negative integer" >&2
	exit 1
	;;
esac
require_positive_integer ARMSTAT_TARGET_SAMPLES "$sample_count"
require_positive_integer ARMSTAT_MAX_RSS_KIB "$max_rss_kib"
if [ "$max_open_fds_explicit" -eq 1 ]; then
	require_positive_integer ARMSTAT_MAX_OPEN_FDS "$max_open_fds"
fi
require_positive_integer ARMSTAT_MAX_DIAGNOSTIC_LINES "$max_diagnostic_lines"
require_percentage ARMSTAT_MIN_VALID_PERCENT "$min_valid_percent"
require_boolean ARMSTAT_REQUIRE_FREQ "$require_freq"
require_boolean ARMSTAT_REQUIRE_PMU "$require_pmu"
require_boolean ARMSTAT_REQUIRE_CPUIDLE "$require_cpuidle"
require_boolean ARMSTAT_REQUIRE_POWER "$require_power"
require_boolean ARMSTAT_REQUIRE_TEMP "$require_temp"
require_boolean ARMSTAT_REQUIRE_UNCORE "$require_uncore"

wait_for_sampling_ready()
{
	ready_pid=$1
	attempt=0
	while kill -0 "$ready_pid" 2>/dev/null && [ "$attempt" -lt 300 ]; do
		for fd_path in "/proc/$ready_pid/fd/"*; do
			fd_target=$(readlink "$fd_path" 2>/dev/null || true)
			if [ "$fd_target" = "/proc/stat" ]; then
				return 0
			fi
		done
		attempt=$((attempt + 1))
		sleep 0.1
	done

	echo "target-test timed out waiting for armstat sampling readiness" >&2
	return 1
}

wait_for_first_sample()
{
	sample_file=$1
	attempt=0
	while [ "$attempt" -lt 300 ]; do
		if [ -s "$sample_file" ] &&
			grep -q 'schema_version' "$sample_file"; then
			return 0
		fi
		attempt=$((attempt + 1))
		sleep 0.02
	done

	echo "target-test timed out waiting for the first emitted sample" >&2
	return 1
}

case $(uname -s) in
Linux)
	;;
*)
	echo "target-test requires Linux" >&2
	exit 1
	;;
esac

case $(uname -m) in
aarch64|arm64)
	;;
*)
	echo "target-test requires an ARM64 host" >&2
	exit 1
	;;
esac

test -x "$armstat_bin"

python3 - "$armstat_bin" <<'PY'
import json
import re
import subprocess
import sys

result = subprocess.run(
    [sys.argv[1], "-P", "-q", "-d", "-i", ".01", "-n", "3", "-f", "json"],
    capture_output=True, text=True, check=True,
)
samples = json.loads(result.stdout)
assert len(samples) == 3
timings = re.findall(
    r"^Debug: interval (\d+) collect=(\d+\.\d+) ms "
    r"aggregate=(\d+\.\d+) ms output=(\d+\.\d+) ms skipped=(\d+) "
    r"slow=(\d+\.\d+) ms budget=(\d+\.\d+) ms refreshed=(\d+) config_reads=(\d+) "
    r"sweep=(pending|\d+\.\d+ ms) age=(\d+\.\d+) ms stale=(\d+) unavailable=(\d+)$",
    result.stderr, re.MULTILINE,
)
assert [int(row[0]) for row in timings] == [1, 2, 3], result.stderr
assert int(timings[-1][4]) == 0
assert all(0 <= float(row[6]) <= 2 for row in timings), timings
PY

for early_option in --help --version --list; do
	if "$armstat_bin" "$early_option" >/dev/full 2>"$tmp_dir/full.stderr"; then
		echo "target-test $early_option ignored an output write failure" >&2
		exit 1
	fi
	grep -F 'failed to finalize output' "$tmp_dir/full.stderr" >/dev/null
done

"$armstat_bin" --help >"$tmp_dir/help.txt"
grep -F -- "Common tasks:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Selection is declarative and order-independent:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Sampling:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Views:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Metrics:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Output:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Automation:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Discovery and help:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-a, --all" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--with-cpu" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Groups that select CPU rows" "$tmp_dir/help.txt" >/dev/null
grep -F -- "cpu, core, numa, freq, freq-config, idle, idle-usage," "$tmp_dir/help.txt" >/dev/null
grep -F -- "pmu, sysstat, ipc) add CPU rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-S keeps summary-only fields and suppresses CPU/package rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-H/--hide always subtracts, regardless of order; -H all leaves no output and fails" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-s sysstat/irq adds summary sysstat + CPU IRQ rows; -s cpu_irq selects CPU IRQ alone." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-p cycles,instructions enables IPC while the requested raw PMU columns stay shown;" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-c filters sampling resources and CPU-derived SUM, not just displayed rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-a/--all includes package rows; default, -S, and --with-cpu omit package rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "Narrow terminal: -S -s summary_freq_mhz,busy_percent is reliable; -S -s freq stays" "$tmp_dir/help.txt" >/dev/null
grep -F -- "narrow only when few/no uncore UID columns are exposed." "$tmp_dir/help.txt" >/dev/null
grep -F -- "Short options are case-sensitive" "$tmp_dir/help.txt" >/dev/null
grep -F -- "'-' and '_' are interchangeable" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Migration: --all is now the full view (-a) and --with-cpu is the common CPU view;" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Column groups (aliases):" "$tmp_dir/help.txt" >/dev/null
grep -F -- "sysstat, irq" "$tmp_dir/help.txt" >/dev/null
grep -F -- "uncore, uncore_freq" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-s uncore or -s uncore_freq selects all uncore UID fields; -s uncore00 selects one UID." \
	"$tmp_dir/help.txt" >/dev/null
grep -F -- "-s power selects all ACPI power meters; -s power00 selects one meter." \
	"$tmp_dir/help.txt" >/dev/null
grep -Fx -- "  power" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-s temp selects all discovered temperature sensors (up to 16); -s temp0 selects one." \
	"$tmp_dir/help.txt" >/dev/null
grep -Fx -- "  temp" "$tmp_dir/help.txt" >/dev/null
if grep -E -i -- 'membw|mem_bw|memory bandwidth|memory_read' "$tmp_dir/help.txt" >/dev/null; then
	echo "target-test help still mentions removed MemBW support" >&2
	exit 1
fi
"$armstat_bin" --all --with_cpu --Summary --no_headers \
	--list -f json >"$tmp_dir/with-cpu-list.json" \
	2>"$tmp_dir/with-cpu-list.stderr"
test ! -s "$tmp_dir/with-cpu-list.stderr"
python3 - "$tmp_dir/with-cpu-list.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    assert json.load(stream)["list_schema_version"] == 2
PY
for alias in --Dump --dump --require_complete --require-complete; do
	"$armstat_bin" "$alias" --help >"$tmp_dir/alias-help.txt" \
		2>"$tmp_dir/alias-help.stderr"
	test ! -s "$tmp_dir/alias-help.stderr"
	grep -F -- "Usage: armstat [options]" "$tmp_dir/alias-help.txt" >/dev/null
done
"$armstat_bin" --help --summry >"$tmp_dir/help-unknown.txt" \
	2>"$tmp_dir/help-unknown.stderr"
test ! -s "$tmp_dir/help-unknown.stderr"
grep -F -- "Usage: armstat [options]" "$tmp_dir/help-unknown.txt" >/dev/null
if "$armstat_bin" --summry --help >"$tmp_dir/unknown-help.stdout" \
	2>"$tmp_dir/unknown-help.stderr"; then
	echo "target-test --summry --help unexpectedly succeeded" >&2
	exit 1
fi
test "$(wc -l <"$tmp_dir/unknown-help.stderr")" -eq 2
grep -F -- "Error: unrecognized option '--summry'" "$tmp_dir/unknown-help.stderr" >/dev/null
grep -F -- "Next: did you mean '--summary'? Run 'armstat --help' for all options." \
	"$tmp_dir/unknown-help.stderr" >/dev/null
if grep -F -- "Usage: armstat" "$tmp_dir/unknown-help.stderr" >/dev/null; then
	echo "target-test unknown option printed full help" >&2
	exit 1
fi
for removed_option in -J --joules; do
	if "$armstat_bin" "$removed_option" --list \
		>"$tmp_dir/removed-option.stdout" \
		2>"$tmp_dir/removed-option.stderr"; then
		echo "target-test removed option $removed_option unexpectedly succeeded" >&2
		exit 1
	fi
	test ! -s "$tmp_dir/removed-option.stdout"
	test "$(wc -l <"$tmp_dir/removed-option.stderr")" -eq 2
	grep -F -- "Error: unrecognized option '$removed_option'" \
		"$tmp_dir/removed-option.stderr" >/dev/null
	grep -F -- "Next: run 'armstat --help' for all options." \
		"$tmp_dir/removed-option.stderr" >/dev/null
done
for removed_energy in -s -H; do
	if "$armstat_bin" "$removed_energy" energy --list \
		>"$tmp_dir/removed-energy.stdout" \
		2>"$tmp_dir/removed-energy.stderr"; then
		echo "target-test removed energy selector $removed_energy unexpectedly succeeded" >&2
		exit 1
	fi
	test ! -s "$tmp_dir/removed-energy.stdout"
	grep -F -- "unknown column group/field 'energy'" \
		"$tmp_dir/removed-energy.stderr" >/dev/null
done
for removed_temp in temp_vdie0 temp_vdie1 temp_vdie2 temp_vdie3 temp_vdie; do
	for removed_selector in -s -H; do
		if "$armstat_bin" "$removed_selector" "$removed_temp" --list \
			>"$tmp_dir/removed-temp.stdout" \
			2>"$tmp_dir/removed-temp.stderr"; then
			echo "target-test removed temperature selector $removed_selector $removed_temp unexpectedly succeeded" >&2
			exit 1
		fi
		test ! -s "$tmp_dir/removed-temp.stdout"
		grep -F -- "unknown column group/field '$removed_temp'" \
			"$tmp_dir/removed-temp.stderr" >/dev/null
	done
done
for cpu_list in 0..3 0-3 core CORE package " package "; do
	"$armstat_bin" -c "$cpu_list" --list -f json \
		>"$tmp_dir/cpu-filter-ok.json" 2>"$tmp_dir/cpu-filter-ok.stderr"
	test ! -s "$tmp_dir/cpu-filter-ok.stderr"
	python3 - "$tmp_dir/cpu-filter-ok.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    assert json.load(stream)["list_schema_version"] == 2
PY
done
if "$armstat_bin" -c core,package --list >"$tmp_dir/bad-cpu.stdout" \
	2>"$tmp_dir/bad-cpu.stderr"; then
	echo "target-test invalid CPU keyword combination unexpectedly succeeded" >&2
	exit 1
fi
test "$(wc -l <"$tmp_dir/bad-cpu.stderr")" -eq 2
grep -F -- "must be used alone" "$tmp_dir/bad-cpu.stderr" >/dev/null
grep -F -- "Next: use core or package alone" "$tmp_dir/bad-cpu.stderr" >/dev/null
if "$armstat_bin" -c 3..1 --list >"$tmp_dir/bad-range.stdout" \
	2>"$tmp_dir/bad-range.stderr"; then
	echo "target-test reversed CPU range unexpectedly succeeded" >&2
	exit 1
fi
test "$(wc -l <"$tmp_dir/bad-range.stderr")" -eq 2
grep -F -- "invalid --cpu range '3..1'" "$tmp_dir/bad-range.stderr" >/dev/null
grep -F -- "Next: use start <= end, e.g. 0-3 or 0..3" "$tmp_dir/bad-range.stderr" >/dev/null

python3 - "$armstat_bin" "$sample_interval" <<'PY'
import subprocess
import sys

binary, interval = sys.argv[1:]
process = subprocess.Popen(
    [binary, "-S", "-f", "json", "-i", interval, "-n", "1"],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
assert process.stdout is not None
assert process.stderr is not None
process.stdout.close()
stderr = process.stderr.read().decode("utf-8", errors="replace")
returncode = process.wait()
assert returncode == 1, (returncode, stderr)
assert "failed to finalize output" in stderr, stderr
PY

"$armstat_bin" --probe >"$tmp_dir/probe.txt"
probe_schema_version=$(probe_value probe_schema_version)
online_cpus=$(probe_value online_cpus)
tracked_cpus=$(probe_value tracked_cpus)
test "$(probe_value busy_source_requested)" = auto
test "$(probe_value busy_source_effective)" = procstat
if [ "$probe_schema_version" != 2 ]; then
	echo "target-test requires probe_schema_version 2" >&2
	exit 1
fi
for probe_key in armstat_version hostname arch kernel_release cpu_model \
	cpu_implementer cpu_part midr euid perf_event_paranoid selected_cpus \
	cpufreq_cpu cpufreq_driver cpufreq_cpuinfo_cur_freq \
	cpufreq_scaling_cur_freq freq_source; do
	grep -F "  $probe_key: " "$tmp_dir/probe.txt" >/dev/null
done
case $online_cpus:$tracked_cpus in
*[!0-9:]*|:*)
	echo "target-test could not parse probe CPU counts" >&2
	exit 1
	;;
esac
test "$online_cpus" -gt 0
test "$tracked_cpus" -gt 0
test "$tracked_cpus" -le "$online_cpus"
if grep -E -i -- 'mem_bw|membw|memory_bandwidth|memory_read' "$tmp_dir/probe.txt" >/dev/null; then
	echo "target-test probe text still mentions removed MemBW support" >&2
	exit 1
fi

# New command and raw modes must work without perf access.
python3 - "$armstat_bin" "$tmp_dir" "$sample_interval" <<'PY'
import csv
import json
import os
from pathlib import Path
import subprocess
import sys

binary, directory, interval = sys.argv[1:]
root = Path(directory)
cpu = int(Path("/sys/devices/system/cpu/online").read_text().split(",")[0].split("-")[0])

def run(options, command=None, env=None, pass_fds=()):
    argv = [binary, *options]
    if command is not None:
        argv += ["--", *command]
    return subprocess.run(argv, capture_output=True, text=True, env=env,
                          pass_fds=pass_fds, timeout=30)

child = ["/bin/sh", "-c",
         "printf 'command-stdout\\n'; printf 'command-stderr\\n' >&2; sleep 0.02"]
text = run(["-P", "-q", "-c", str(cpu)], child)
assert text.returncode == 0, text.stderr
assert text.stdout == "command-stdout\n", text.stdout
assert "command-stderr\n" in text.stderr
assert "Timestamp" in text.stderr and "SUM" in text.stderr, text.stderr
assert "ARM Server Performance Monitor" not in text.stderr, text.stderr

# Machine statistics also default to stderr without mixing into child stdout.
quiet_child = ["/bin/sh", "-c", "printf 'command-stdout\\n'; sleep 0.02"]
for fmt in ("json", "csv"):
    result = run(["-P", "-q", "-c", str(cpu), "-s", "busy_percent", "-f", fmt],
                 quiet_child)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "command-stdout\n", result.stdout
    if fmt == "json":
        sample, = json.loads(result.stderr)
        assert sample["schema_version"] == 9 and sample["interval"] == 1
        assert sample["duration_us"] > 0 and "busy_percent" in sample["summary"]
    else:
        row, = csv.DictReader(result.stderr.splitlines())
        assert row["Scope"] == "SUM" and row["interval"] == "1", row
        assert int(row["duration_us"]) > 0 and "busy_percent" in row

# Replacing stdout's FD must preserve a regular stderr file and its position.
stderr_path = root / "command-stderr.out"
with stderr_path.open("w") as stream:
    stream.write("existing-stderr\n")
    stream.flush()
    result = subprocess.run(
        [binary, "-P", "-q", "-c", str(cpu), "-s", "busy_percent", "--", *child],
        stdout=subprocess.PIPE, stderr=stream, text=True, timeout=30,
    )
assert result.returncode == 0
assert result.stdout == "command-stdout\n", result.stdout
stderr_text = stderr_path.read_text()
assert stderr_text.startswith("existing-stderr\n"), stderr_text
assert "command-stderr\n" in stderr_text, stderr_text
assert "Timestamp" in stderr_text and "SUM" in stderr_text, stderr_text

fd_check = """
import os
import sys
assert os.read(int(sys.argv[1]), 64) == b'kept-user-fd'
for entry in os.listdir('/proc/self/fd'):
    if int(entry) <= 2:
        continue
    try:
        target = os.readlink('/proc/self/fd/' + entry)
    except FileNotFoundError:
        continue
    assert not (target.startswith('/sys/') or
                target in ('/proc/stat', '/proc/schedstat') or
                'perf_event' in target), (entry, target)
print('command-stdout')
sys.stderr.write('command-stderr\\n')
"""
user_path = root / "command-user-fd"
user_path.write_bytes(b"kept-user-fd")
for fmt in ("json", "csv"):
    path = root / f"command.{fmt}"
    options = ["-P", "-q", "-c", str(cpu), "-f", fmt, "--out", str(path)]
    if fmt == "json":
        with user_path.open("rb") as user_stream:
            fd = user_stream.fileno()
            result = run(options, [sys.executable, "-c", fd_check, str(fd)],
                         pass_fds=(fd,))
    else:
        result = run(options, child)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "command-stdout\n", result.stdout
    assert "command-stderr\n" in result.stderr, result.stderr
    assert "schema_version" not in result.stderr and "Timestamp" not in result.stderr
    if fmt == "json":
        sample, = json.loads(path.read_text())
        assert sample["schema_version"] == 9 and sample["interval"] == 1
        assert sample["duration_us"] > 0
        assert isinstance(sample["summary"], dict)
        assert "cpus" not in sample and "packages" not in sample
        assert "ipc" not in sample["summary"] and "pmu" not in sample["summary"]
    else:
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 1 and rows[0]["Scope"] == "SUM", rows
        assert all(row["schema_version"] == "9" and row["interval"] == "1"
                   and int(row["duration_us"]) > 0 for row in rows)

# A numeric CPU filter keeps SUM in the periodic common-CPU view too.
for fmt in ("json", "csv"):
    path = root / f"filtered.{fmt}"
    result = run(["-P", "--with-cpu", "-c", str(cpu), "-f", fmt, "--out", str(path),
                  "-i", interval, "--num_iterations", "1"])
    assert result.returncode == 0, result.stderr
    if fmt == "json":
        sample, = json.loads(path.read_text())
        assert sample["interval"] == 1 and isinstance(sample["summary"], dict)
        assert [row["cpu"] for row in sample["cpus"]] == [cpu]
        assert "packages" not in sample
    else:
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert {row["Scope"] for row in rows} == {"SUM", "CPU"}, rows
        assert len(rows) == 2 and all(row["interval"] == "1" for row in rows)
        assert [int(row["CPU"]) for row in rows if row["Scope"] == "CPU"] == [cpu]

failed = run(["-P", "-q", "-c", str(cpu)],
             ["/bin/sh", "-c", "sleep 0.02; exit 7"])
assert failed.returncode == 7, failed.stderr
assert "Timestamp" in failed.stderr and "SUM" in failed.stderr, failed.stderr
missing = run(["-P", "-q", "-c", str(cpu)], [str(root / "nonexistent-command")])
assert missing.returncode == 127, missing.stderr
assert "cannot execute" in missing.stderr and "SUM" in missing.stderr, missing.stderr

marker = root / "command-started"
mark = ["/bin/sh", "-c", 'touch "$1"', "sh", str(marker)]
previous = root / "command-init.out"
previous.write_text("previous-valid-output\n")
output = run(["-P", "-c", str(cpu), "--out", str(root)], mark)
assert output.returncode == 1 and not marker.exists(), output.stderr
assert "cannot open output file" in output.stderr, output.stderr

# Raw diagnostics retain their body despite quiet/header/field selections.
raw = run(["-P", "-D", "-q", "-N", "1", "-s", "freq", "-c", str(cpu)])
assert raw.returncode == 0, raw.stderr
assert raw.stdout.startswith("armstat raw snapshot\n"), raw.stdout
for label in ("/proc/stat", "/proc/schedstat", "Idle+IOWait[jiffies]",
              "Runtime[ns]", "temperature_policy:"):
    assert label in raw.stdout, (label, raw.stdout)
for removed in ("memory_read[bytes]", "Memory read counter",
                "memory_bandwidth", "mem_bw", "membw"):
    assert removed not in raw.stdout, (removed, raw.stdout)
for meter in range(6):
    for label in (f"power_meter_{meter:02d}_label:",
                  f"power_meter_{meter:02d}_source:",
                  f"power_meter_{meter:02d}[mW]:"):
        assert label in raw.stdout, (label, raw.stdout)
assert "package_power[mW]" not in raw.stdout
assert "power_meter_06" not in raw.stdout
assert "Power is normalized from the hwmon source unit to mW." in raw.stdout
assert "temp_cpu_mapping:" not in raw.stdout
(root / "raw-dump.txt").write_text(raw.stdout, encoding="utf-8")
assert "tracked_cpus: 1" in raw.stdout
assert "--- interval" not in raw.stdout and "duration_us" not in raw.stdout
assert "Busy%" not in raw.stdout and "schema_version" not in raw.stdout
try:
    json.loads(raw.stdout)
except json.JSONDecodeError:
    pass
else:
    raise AssertionError("raw Dump unexpectedly emitted interval JSON")

probe = run(["-P", "--probe"])
assert probe.returncode == 0, probe.stderr
assert "pmu_cycles: no" in probe.stdout
assert "pmu_note: disabled by --no-perf; perf was not probed" in probe.stdout
PY

idle_states=$(probe_value idle_states)
temp_sensors=$(probe_value temp_sensors)
temperature_policy=$(probe_value temperature_policy)
package_power_mw=$(probe_value package_power_mw)
package_power_candidates=$(probe_value package_power_candidates)
pmu_cycles=$(probe_value pmu_cycles)
uncore_freq_supported=$(probe_value uncore_freq_supported)
cpufreq_cpu=$(probe_value cpufreq_cpu)
cpufreq_driver=$(probe_value cpufreq_driver)
freq_source=$(probe_value freq_source)

case $idle_states:$temp_sensors in
*[!0-9:]*|:*|*:)
	echo "target-test could not parse probe idle/temperature counts" >&2
	exit 1
	;;
esac
if [ "$temp_sensors" -gt 16 ]; then
	echo "target-test probe reported more than 16 temperature sensors: $temp_sensors" >&2
	exit 1
fi
test "$temperature_policy" = sensors
grep -F 'temperature_policy:' "$tmp_dir/raw-dump.txt" >/dev/null
if grep -F 'temp_cpu_mapping:' "$tmp_dir/raw-dump.txt" >/dev/null; then
	echo "target-test raw dump unexpectedly reported CPU temperature mapping" >&2
	exit 1
fi
if [ "$temp_sensors" -gt 0 ]; then
	grep -F 'Slot Label' "$tmp_dir/raw-dump.txt" >/dev/null
else
	grep -F 'temperature[mC]: -' "$tmp_dir/raw-dump.txt" >/dev/null
	if grep -F 'Slot Label' "$tmp_dir/raw-dump.txt" >/dev/null; then
		echo "target-test raw dump included a temperature table without sensors" >&2
		exit 1
	fi
fi
if [ "$temp_sensors" -gt 0 ]; then
	for temp_args in "-S -s temp" "-s temp"; do
		# shellcheck disable=SC2086
		"$armstat_bin" $temp_args -f json -i "$sample_interval" -n 1 \
			>"$tmp_dir/temp-selection.json" \
			2>"$tmp_dir/temp-selection.stderr"
		python3 - "$tmp_dir/temp-selection.json" <<'PY'
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)
assert len(samples) == 1
summary = samples[0].get("summary", {})
assert summary and all(
    re.fullmatch(r"temp(?:[0-9]|1[0-5])", key) for key in summary
), summary
assert "cpus" not in samples[0] and "packages" not in samples[0]
PY
	done
fi
case $package_power_mw in
unavailable)
	;;
''|*[!0-9]*)
	echo "target-test could not parse probe package power" >&2
	exit 1
	;;
	esac
case $package_power_candidates in
''|*[!0-9]*)
	echo "target-test could not parse package power candidate count" >&2
	exit 1
	;;
esac
case $pmu_cycles:$uncore_freq_supported in
yes:yes|yes:no|no:yes|no:no)
	;;
*)
	echo "target-test could not parse probe capability flags" >&2
	exit 1
	;;
	esac
if [ "$package_power_candidates" -eq 0 ]; then
	test "$package_power_mw" = unavailable
fi
if grep -F 'package_power_note:' "$tmp_dir/probe.txt" >/dev/null; then
	echo "target-test probe still emitted the removed package_power_note" >&2
	exit 1
fi
if [ "$pmu_cycles" = no ]; then
	grep -F 'pmu_note: unavailable; check perf permissions, kernel PMU support' \
		"$tmp_dir/probe.txt" >/dev/null
fi

"$armstat_bin" --probe -f json -o "$tmp_dir/probe.json"
python3 - "$tmp_dir/probe.json" "$online_cpus" "$tracked_cpus" \
	"$idle_states" "$temp_sensors" \
	"$package_power_candidates" \
	"$uncore_freq_supported" "$pmu_cycles" "$cpufreq_cpu" \
	"$cpufreq_driver" "$freq_source" <<'PY'
import json
import math
from pathlib import Path
import re
import sys

path, online, tracked, idle_states, temp_sensors = sys.argv[1:6]
power_candidates, uncore_supported, pmu_cycles = sys.argv[6:9]
text_cpufreq_cpu, text_cpufreq_driver, text_freq_source = sys.argv[9:12]
with open(path, encoding="utf-8") as stream:
    probe = json.load(stream)

assert probe["probe_schema_version"] == 2
assert "memory_bandwidth" not in probe
serialized_probe = json.dumps(probe)
for removed in ("memory_bandwidth", "mem_bw", "membw"):
    assert removed not in serialized_probe, removed
assert isinstance(probe["armstat_version"], str) and probe["armstat_version"]
for key in ("hostname", "arch", "kernel_release", "cpu_model",
            "cpu_implementer", "cpu_part", "midr"):
    assert key in probe
assert isinstance(probe["euid"], int)
assert probe["perf_event_paranoid"] is None or isinstance(probe["perf_event_paranoid"], int)
assert probe["cpu"]["online"] == int(online)
assert probe["cpu"]["tracked"] == int(tracked)
selected = probe["cpu"]["selected"]
assert isinstance(selected, list) and len(selected) == int(tracked)
assert len(set(selected)) == len(selected)
assert all(isinstance(cpu, int) and cpu >= 0 for cpu in selected)
assert probe["idle"]["states"] == int(idle_states)
assert len(probe["idle"]["names"]) == min(int(idle_states), 16)
assert probe["busy_source"]["requested"] == "auto"
assert probe["busy_source"]["effective"] == "procstat"
assert isinstance(probe["nohz_full_cpus"], int)
temperature = probe["temperature"]
assert temperature["policy"] == "sensors"
assert "cpu_temp_mapping" not in temperature
assert temperature["sensor_count"] == int(temp_sensors)
assert 0 <= temperature["sensor_count"] <= 16
temperature_sensors = temperature["sensors"]
assert len(temperature_sensors) == int(temp_sensors)
assert len(temperature_sensors) <= 16
assert [sensor["slot"] for sensor in temperature_sensors] == list(
    range(len(temperature_sensors)))
assert len({sensor["label"] for sensor in temperature_sensors}) == len(temperature_sensors)
for sensor in temperature_sensors:
    assert isinstance(sensor["slot"], int) and 0 <= sensor["slot"] < 16
    assert isinstance(sensor["label"], str) and sensor["label"]
    assert isinstance(sensor["path"], str) and sensor["path"]
    assert sensor["source"] in ("thermal_zone", "hwmon")
    assert sensor["value_mc"] is None or isinstance(sensor["value_mc"], int)
    assert "numa_node" not in sensor

def read_temp_text(path, size):
    """Mirror power_sensor.c read_temp_text/sysfs_read_str byte handling."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return b""
    chunk = data[:size - 1]
    if b"\n" in chunk:
        line = chunk.split(b"\n", 1)[0]
    elif len(data) <= size - 1:
        line = chunk
    else:
        return b""
    return line.strip(b" \t\n\r\v\f")

def temp_expected_labels(sensors):
    """Mirror power_sensor.c discovery labels, including #N deduplication."""
    used = []
    expected = []
    fallbacks = []
    for sensor in sensors:
        source = sensor["source"]
        path = sensor["path"]
        fallback = False
        if source == "thermal_zone":
            match = re.fullmatch(
                r"/sys/class/thermal/thermal_zone(\d+)/temp", path)
            assert match, path
            zone = match.group(1)
            label = read_temp_text(
                f"/sys/class/thermal/thermal_zone{zone}/type", 160)
            if not label:
                label = f"thermal_zone{zone}".encode("ascii")
        elif source == "hwmon":
            match = re.fullmatch(
                r"/sys/class/hwmon/hwmon(\d+)/temp(\d+)_input", path)
            assert match, path
            chip, channel = match.groups()
            label = read_temp_text(
                f"/sys/class/hwmon/hwmon{chip}/temp{channel}_label", 64)
            if not label:
                label = f"temp{channel}".encode("ascii")
                fallback = True
        else:
            raise AssertionError((source, path))
        unique = label[:159]
        suffix = 1
        while unique in used:
            suffix += 1
            unique = (label[:146] + b"#" + str(suffix).encode("ascii"))[:159]
        used.append(unique)
        expected.append(unique)
        fallbacks.append(fallback)
    return expected, fallbacks

expected_temp_labels, _ = temp_expected_labels(
    temperature_sensors)
for sensor, expected in zip(temperature_sensors, expected_temp_labels):
    assert sensor["label"].encode("utf-8") == expected, \
        (sensor, expected, expected_temp_labels)
assert probe["package_power"]["candidate_count"] == int(power_candidates)
assert probe["uncore_frequency"]["supported"] == (uncore_supported == "yes")
assert probe["pmu"]["cycles"] == (pmu_cycles == "yes")
assert probe["pmu"]["no_perf"] is False
assert probe["pmu"]["requested_events"] is None
assert probe["pmu"]["requested_open"] is None
assert isinstance(probe["pmu"]["note"], str) and probe["pmu"]["note"]
cpufreq = probe["cpufreq"]
assert isinstance(cpufreq["available"], bool)
if cpufreq["available"]:
    assert isinstance(cpufreq["cpu"], int)
    assert isinstance(cpufreq["cpuinfo_cur_freq"], bool)
    assert isinstance(cpufreq["scaling_cur_freq"], bool)
    assert cpufreq["source"] in ("cpuinfo_cur_freq", "none")
    assert str(cpufreq["cpu"]) == text_cpufreq_cpu
    assert cpufreq["source"] == text_freq_source
    if cpufreq["driver"] is None:
        assert text_cpufreq_driver == "unavailable"
    else:
        assert cpufreq["driver"] == text_cpufreq_driver
else:
    assert cpufreq["source"] is None
    assert text_cpufreq_cpu == "unavailable"
    assert text_cpufreq_driver == "unavailable"
    assert text_freq_source == "none"
for key in ("uncore_frequency", "package_power"):
    count = probe[key]["candidate_count"]
    candidates = probe[key]["candidates"]
    assert isinstance(count, int)
    assert len(candidates) <= count
    assert all(isinstance(path, str) and path for path in candidates)
    if 0 < count <= 16:
        assert len(candidates) == count
    if count > 16:
        assert len(candidates) == 16
uncore = probe["uncore_frequency"]
assert {"supported", "device", "mhz", "candidate_count", "candidates",
        "devices"}.issubset(uncore)
assert isinstance(uncore["supported"], bool)
assert isinstance(uncore["devices"], list) and len(uncore["devices"]) <= 4
assert uncore["supported"] == bool(uncore["devices"])
device_uids = []
for device in uncore["devices"]:
    assert set(device) == {"uid", "device", "mhz"}, device
    assert isinstance(device["uid"], str) and re.fullmatch(r"0[0-3]", device["uid"]), device
    assert isinstance(device["device"], str) and device["device"], device
    assert device["device"] in uncore["candidates"], device
    assert device["mhz"] is None or (
        isinstance(device["mhz"], (int, float)) and
        not isinstance(device["mhz"], bool) and
        math.isfinite(device["mhz"]) and device["mhz"] > 0
    ), device
    device_uids.append(device["uid"])
assert device_uids == sorted(set(device_uids)), device_uids
if uncore["devices"]:
    assert uncore["device"] == uncore["devices"][0]["device"]
    assert uncore["mhz"] == uncore["devices"][0]["mhz"]
else:
    assert uncore["device"] is None and uncore["mhz"] is None
if uncore["supported"] and uncore["candidate_count"] == 1:
    assert uncore["device"] == uncore["candidates"][0]
power = probe["package_power"]
assert {"available", "mw", "source", "candidate_count", "candidates",
        "meters"}.issubset(power)
assert "note" not in power
assert isinstance(power["available"], bool)
assert isinstance(power["meters"], list) and len(power["meters"]) <= 6
assert len(power["meters"]) == min(power["candidate_count"], 6), \
    (len(power["meters"]), power["candidate_count"])
readable_meters = [meter for meter in power["meters"]
                   if meter["mw"] is not None]
assert power["available"] == bool(readable_meters)
if readable_meters:
    first_readable = readable_meters[0]
    assert power["mw"] == first_readable["mw"]
    assert power["source"] == first_readable["source"]
else:
    assert power["mw"] is None and power["source"] is None
for index, meter in enumerate(power["meters"]):
    assert set(meter) == {"index", "label", "source", "mw"}, meter
    assert meter["index"] == index, meter
    assert isinstance(meter["label"], str) and meter["label"], meter
    assert isinstance(meter["source"], str) and meter["source"].startswith("/"), meter
    assert meter["source"] in power["candidates"], (meter, power["candidates"])
    assert meter["mw"] is None or (
        isinstance(meter["mw"], int) and not isinstance(meter["mw"], bool) and
        meter["mw"] >= 0
    ), meter
PY

python3 - "$tmp_dir/probe.txt" "$tmp_dir/probe.json" \
	"$tmp_dir/raw-dump.txt" <<'PY'
import json
import re
import sys

fields = {}
with open(sys.argv[1], encoding="utf-8") as stream:
    for line in stream:
        if ":" in line:
            key, value = line.strip().split(":", 1)
            fields[key] = value.strip()
with open(sys.argv[2], encoding="utf-8") as stream:
    probe = json.load(stream)
temperature = probe["temperature"]
sensors = temperature["sensors"]
assert int(fields["temp_sensors"]) == len(sensors)
for index, sensor in enumerate(sensors):
    assert int(fields[f"temp_sensor_{index}_slot"]) == sensor["slot"], \
        (index, sensor)
    assert fields[f"temp_sensor_{index}_label"] == sensor["label"], \
        (index, sensor)
    assert fields[f"temp_sensor_{index}_source"] == sensor["source"], \
        (index, sensor)
    assert fields[f"temp_sensor_{index}_path"] == sensor["path"], \
        (index, sensor)
    value = fields.get(f"temp_sensor_{index}_value_mc")
    assert value == "unavailable" or (
        value is not None and re.fullmatch(r"-?\d+", value)), (index, value)
for index in range(len(sensors), 16):
    assert f"temp_sensor_{index}_slot" not in fields
uncore = probe["uncore_frequency"]
devices = uncore["devices"]
assert fields["uncore_freq_supported"] == ("yes" if uncore["supported"] else "no")
assert int(fields["uncore_freq_candidates"]) == uncore["candidate_count"]
for index, candidate in enumerate(uncore["candidates"]):
    assert fields[f"uncore_freq_candidate_{index}"] == candidate, index
for index, device in enumerate(devices):
    assert fields[f"uncore_device_{index}_uid"] == device["uid"], (index, device)
    assert fields[f"uncore_device_{index}_device"] == device["device"], (index, device)
    mhz = fields.get(f"uncore_device_{index}_mhz")
    if device["mhz"] is None:
        assert mhz == "unavailable", (index, mhz)
    else:
        assert mhz is not None and abs(float(mhz) - device["mhz"]) <= 0.01, \
            (index, mhz, device["mhz"])
if devices:
    assert fields["uncore_freq_device"] == devices[0]["device"]
    if devices[0]["mhz"] is None:
        assert "uncore_freq_mhz" not in fields
    else:
        assert abs(float(fields["uncore_freq_mhz"]) - devices[0]["mhz"]) <= 0.01
else:
    assert "uncore_freq_device" not in fields
    assert "uncore_freq_mhz" not in fields
for index in range(len(devices), 4):
    assert f"uncore_device_{index}_uid" not in fields
power = probe["package_power"]
meters = power["meters"]
assert int(fields["package_power_candidates"]) == power["candidate_count"]
assert fields["package_power_mw"] == (
    "unavailable" if power["mw"] is None else str(power["mw"]))
if power["source"] is None:
    assert "package_power_source" not in fields
else:
    assert fields["package_power_source"] == power["source"]
for index, meter in enumerate(meters):
    assert int(fields[f"power_meter_{index}_index"]) == meter["index"] == index
    assert fields[f"power_meter_{index}_label"] == meter["label"], (index, meter)
    assert fields[f"power_meter_{index}_source"] == meter["source"], (index, meter)
    mw = fields.get(f"power_meter_{index}_mw")
    if meter["mw"] is None:
        assert mw == "unavailable", (index, mw)
    else:
        assert mw is not None and int(mw) == meter["mw"], \
            (index, mw, meter["mw"])
for index in range(len(meters), 6):
    assert f"power_meter_{index}_index" not in fields
assert "package_power_note" not in fields

raw = {}
with open(sys.argv[3], encoding="utf-8") as stream:
    for line in stream:
        if ":" in line:
            key, value = line.strip().split(":", 1)
            raw[key] = value.strip()
for index in range(6):
    assert f"power_meter_{index:02d}_label" in raw
    assert f"power_meter_{index:02d}_source" in raw
    assert f"power_meter_{index:02d}[mW]" in raw
    if index < len(meters):
        meter = meters[index]
        assert raw[f"power_meter_{index:02d}_source"] == meter["source"], \
            (index, meter)
        label = raw[f"power_meter_{index:02d}_label"]
        if label == "-":
            assert meter["label"] in ("-", f"power{index + 1}"), (index, meter)
        else:
            assert label == meter["label"], (index, label, meter)
    else:
        assert raw[f"power_meter_{index:02d}_label"] == "-"
        assert raw[f"power_meter_{index:02d}_source"] == "-"
assert "package_power[mW]" not in raw

with open(sys.argv[3], encoding="utf-8") as stream:
    raw_lines = stream.read().splitlines()
if sensors:
    header_index = next(
        index for index, line in enumerate(raw_lines)
        if line.strip().startswith("Slot") and
        "Temperature[mC]" in line and "Source" in line)
    table = []
    for line in raw_lines[header_index + 1:]:
        if not line.strip():
            break
        match = re.match(r"^[ \t]*(\d+)[ \t]+", line)
        assert match, line
        table.append((int(match.group(1)), line))
    assert [slot for slot, _ in table] == [sensor["slot"] for sensor in sensors], \
        table
    for sensor, (slot, line) in zip(sensors, table):
        assert line.endswith(" " + sensor["path"]), (line, sensor)
        middle = line[:-(len(sensor["path"]) + 1)]
        match = re.match(r"^[ \t]*\d+[ \t]+(.*?)[ \t]+(-?\d+|-)[ \t]*$",
                         middle)
        assert match, (line, middle)
        assert match.group(1).strip(" \t") == sensor["label"], \
            (match.group(1), sensor, line)
        assert match.group(2) == "-" or re.fullmatch(r"-?\d+", match.group(2))
else:
    assert any("temperature[mC]: -" in line for line in raw_lines), raw_lines
    assert not any(
        "Temperature[mC]" in line and line.strip().startswith("Slot")
        for line in raw_lines)
PY

python3 - "$armstat_bin" "$tmp_dir/probe.json" "$sample_interval" <<'PY'
import json
import re
import subprocess
import sys
from pathlib import Path

binary, probe_path, interval = sys.argv[1:]
with open(probe_path, encoding="utf-8") as stream:
    probe = json.load(stream)

def temp_fallback_flags(sensors):
    flags = []
    for sensor in sensors:
        fallback = False
        if sensor["source"] == "hwmon":
            match = re.fullmatch(
                r"/sys/class/hwmon/hwmon(\d+)/temp(\d+)_input",
                sensor["path"])
            if match:
                chip, channel = match.groups()
                try:
                    data = Path(
                        f"/sys/class/hwmon/hwmon{chip}/"
                        f"temp{channel}_label"
                    ).read_bytes()[:63]
                except OSError:
                    data = b""
                if b"\n" in data:
                    data = data.split(b"\n", 1)[0]
                fallback = not data.strip(b" \t\n\r\v\f")
        flags.append(fallback)
    return flags

def header_labels(labels, prefix, unit, fallbacks=None):
    """Mirror columns.c label sanitization, fallback, ID/static-label safety."""
    if prefix == "temp":
        reserved = (
            [f"temp{slot}".encode("ascii") for slot in range(16)] +
            [f"Temp{slot + 1}".encode("ascii") for slot in range(16)]
        )
    elif prefix == "power":
        reserved = (
            [f"power{slot:02d}".encode("ascii") for slot in range(6)] +
            [f"power{slot + 1}".encode("ascii") for slot in range(6)]
        )
    else:
        reserved = []
    expected = []
    for index, label in enumerate(labels):
        if fallbacks and index < len(fallbacks) and fallbacks[index]:
            candidate = f"Temp{index + 1}".encode("ascii")
        else:
            sanitized = bytearray()
            for byte in label.encode("utf-8"):
                if byte < 0x20 or byte == 0x7f or byte in (0x20, 0x09):
                    byte = 0x5f
                if len(sanitized) + 1 >= 32:
                    break
                sanitized.append(byte)
            candidate = bytes(sanitized) or (
                f"{prefix}{index + 1}".encode("ascii")
            )
        own_static = (
            f"Temp{index + 1}".encode("ascii")
            if prefix == "temp"
            else f"power{index + 1}".encode("ascii")
        )
        unique = candidate
        suffix = 1
        while unique in expected or (
            unique in reserved and unique != own_static
        ):
            suffix += 1
            unique = candidate[:18] + b"#" + str(suffix).encode("ascii")
        expected.append(unique)
    unit_suffix = b"[" + unit.encode("ascii") + b"]"
    return [label + unit_suffix for label in expected]

def text_header(args):
    result = subprocess.run(
        [binary, *args, "-i", interval, "-n", "1"],
        capture_output=True, timeout=30,
    )
    assert result.returncode == 0, (args, result.stderr)
    return next(line for line in result.stdout.splitlines()
                if line.startswith(b"Timestamp"))

sensors = probe["temperature"]["sensors"]
if sensors:
    expected = header_labels([sensor["label"] for sensor in sensors],
                             "temp", "degC",
                             temp_fallback_flags(sensors))
    for args in (["-S", "-s", "temp"], ["-s", "temp"]):
        header = text_header(args)
        tokens = header.split()
        assert tokens[:2] == [b"Timestamp", b"SUM"], (args, header)
        assert tokens[2:] == expected, (args, tokens[2:], expected, header)
    header = text_header(["-S", "-s", "temp0"])
    tokens = header.split()
    assert tokens[:2] == [b"Timestamp", b"SUM"], header
    assert tokens[2:] == expected[:1], (tokens[2:], expected[:1], header)
power_meters = probe["package_power"]["meters"]
if power_meters:
    expected = header_labels([meter["label"] for meter in power_meters],
                             "power", "mW")
    header = text_header(["-S", "-s", "power"])
    tokens = header.split()
    assert tokens[:2] == [b"Timestamp", b"SUM"], header
    assert tokens[2:] == expected, (tokens[2:], expected, header)
PY

"$armstat_bin" -P --probe -f json -o "$tmp_dir/probe-noperf.json"
python3 - "$tmp_dir/probe-noperf.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    probe = json.load(stream)
pmu = probe["pmu"]
assert pmu["no_perf"] is True
assert pmu["cycles"] is False
assert pmu["requested_events"] is None
assert pmu["requested_open"] is None
assert pmu["note"] == "disabled by --no-perf; perf was not probed"
PY

"$armstat_bin" --probe -p cache-misses -f json -o "$tmp_dir/probe-requested.json"
"$armstat_bin" --probe -I -f json -o "$tmp_dir/probe-ipc.json"
"$armstat_bin" --probe -s ipc -f json -o "$tmp_dir/probe-ipc-selection.json"
python3 - "$tmp_dir/probe-requested.json" "$tmp_dir/probe-ipc.json" \
	"$tmp_dir/probe-ipc-selection.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    requested = json.load(stream)["pmu"]
with open(sys.argv[2], encoding="utf-8") as stream:
    ipc = json.load(stream)["pmu"]
with open(sys.argv[3], encoding="utf-8") as stream:
    ipc_selection = json.load(stream)["pmu"]

assert requested["requested_events"] == ["cache-misses"]
assert isinstance(requested["requested_open"], bool)
assert requested["probe_cpu"] is None or isinstance(requested["probe_cpu"], int)
if requested["requested_open"]:
    assert requested["requested_errno"] is None
else:
    assert isinstance(requested["requested_errno"], int)
assert ipc["requested_events"] == ["cycles", "instructions"]
assert isinstance(ipc["requested_open"], bool)
if ipc["requested_open"]:
    assert ipc["requested_errno"] is None
else:
    assert isinstance(ipc["requested_errno"], int)
assert ipc_selection["requested_events"] == ["cycles", "instructions"]
assert isinstance(ipc_selection["requested_open"], bool)
if ipc_selection["requested_open"]:
    assert ipc_selection["requested_errno"] is None
else:
    assert isinstance(ipc_selection["requested_errno"], int)
PY

"$armstat_bin" --list -f json -o "$tmp_dir/list.json"
python3 - "$tmp_dir/list.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    data = json.load(stream)
assert data["list_schema_version"] == 2
groups = {group["name"]: group for group in data["groups"]}
assert len(data["groups"]) == 15
assert "cpu" in groups and "all" in groups
assert "membw" not in groups
assert groups["package"]["aliases"] == ["pkg", "package"]
assert groups["pmu"]["opt_in"] is True
assert groups["pmu"]["included_in_all"] is False
assert groups["all"]["included_in_all"] is False
assert groups["all"]["enables_cpu_rows"] is False
for name in ("cpu", "core", "numa", "freq", "freq-config", "idle",
             "idle-usage", "pmu", "sysstat", "ipc"):
    assert groups[name]["enables_cpu_rows"] is True, name
for name in ("package", "power", "temp", "uncore", "all"):
    assert groups[name]["enables_cpu_rows"] is False, name
assert "energy" not in groups
assert groups["power"]["aliases"] == ["power"]
assert groups["power"]["field_group"] == "power"
assert groups["power"]["row_group"] == "none"
assert groups["power"]["included_in_all"] is True
assert groups["power"]["opt_in"] is False
assert "ACPI power meter" in groups["power"]["description"]
assert "power1..power6" in groups["power"]["description"]
assert groups["temp"]["aliases"] == ["temp"]
assert groups["temp"]["field_group"] == "temp"
assert groups["temp"]["row_group"] == "none"
assert groups["temp"]["included_in_all"] is True
assert groups["temp"]["opt_in"] is False
assert "up to 16 discovered sensors" in groups["temp"]["description"]
assert "Temp1..Temp16" in groups["temp"]["description"]
assert groups["uncore"]["aliases"] == ["uncore", "uncore_freq"]
assert groups["uncore"]["field_group"] == "uncore"
assert groups["uncore"]["row_group"] == "none"
assert groups["uncore"]["included_in_all"] is True
assert groups["uncore"]["opt_in"] is False
assert "HISI04F1:00..03" in groups["uncore"]["description"]
assert groups["sysstat"]["aliases"] == ["sysstat", "irq"]
assert "CPU IRQ" in groups["sysstat"]["description"]
assert "cpu_irq" in groups["sysstat"]["description"]
fields = {field["id"]: field for field in data["fields"]}
assert len(data["fields"]) == 80
assert sum(1 for field in data["fields"] if field["common"]) == 55
assert sum(1 for field in data["fields"] if field["scope"] == "summary") == 45
assert sum(1 for field in data["fields"]
           if field["scope"] == "summary" and field["common"]) == 37
assert sum(1 for field in data["fields"]
           if field["scope"] == "summary" and not field["common"]) == 8
assert sum(1 for field in data["fields"] if field["scope"] == "cpu") == 29
assert sum(1 for field in data["fields"]
           if field["scope"] == "cpu" and field["common"]) == 18
assert sum(1 for field in data["fields"]
           if field["scope"] == "cpu" and not field["common"]) == 11
assert sum(1 for field in data["fields"] if field["scope"] == "package") == 6
assert fields["summary_freq_mhz"]["scope"] == "summary"
assert fields["summary_freq_mhz"]["json_path"] == "summary.freq"
assert fields["summary_freq_mhz"]["description"]
assert "uncore_freq" not in fields
assert "power_mw" not in fields
assert "energy_joules" not in fields
assert "mem_bw" not in fields
assert "membw" not in fields
assert not any(field_id.startswith("mem_bw") for field_id in fields)
assert "temp_vdie0" not in fields
assert not any(field_id.startswith("temp_vdie") for field_id in fields)
for idx in range(6):
    field = fields[f"power0{idx}"]
    assert field["scope"] == "summary"
    assert field["unit"] == "mW"
    assert field["label"] == f"power{idx + 1}"
    assert field["json_path"] == f"summary.power0{idx}"
    assert field["groups"] == ["power"]
    assert field["common"] is True
    assert "ACPI power meter" in field["description"]
    assert "power1_average" in field["availability"]
for uid in range(4):
    field = fields[f"uncore0{uid}"]
    assert field["scope"] == "summary"
    assert field["unit"] == "MHz"
    assert field["label"] == f"Uncore0{uid}"
    assert field["json_path"] == f"summary.uncore0{uid}"
    assert field["groups"] == ["freq", "uncore"]
    assert field["common"] is True
    assert f"UID 0{uid}" in field["description"]
    assert f"HISI04F1:0{uid}" in field["availability"]
    assert "legacy keyword" in field["availability"]
for slot in range(16):
    field = fields[f"temp{slot}"]
    assert field["scope"] == "summary"
    assert field["type"] == "number"
    assert field["unit"] == "degC"
    assert field["label"] == f"Temp{slot + 1}"
    assert field["json_key"] == f"temp{slot}"
    assert field["json_path"] == f"summary.temp{slot}"
    assert field["groups"] == ["temp"]
    assert field["common"] is True
    assert "discovered sensor slot" in field["description"]
    assert f"slot {slot}" in field["availability"]
    assert "up to 16" in field["availability"]
assert "cpu_temp_c" not in fields
assert fields["summary_freq_mhz"]["common"] is True
assert fields["temp0"]["common"] is True
assert fields["idle_percent"]["common"] is False
assert fields["cpu_busy_percent"]["common"] is True
assert fields["idle_state_usage0"]["common"] is False
assert fields["total_busy_percent"]["scope"] == "summary"
assert fields["total_busy_percent"]["label"] == "TotlBusy%"
assert fields["total_busy_percent"]["json_path"] == "summary.total_busy_percent"
assert fields["total_busy_percent"]["unit"] == "%"
assert fields["total_busy_percent"]["groups"] == ["idle"]
assert fields["total_busy_percent"]["common"] is False
assert "software" in fields["total_busy_percent"]["description"]
assert fields["any_busy_min_percent"]["label"] == "AnyBusyMin%"
assert fields["any_busy_min_percent"]["json_path"] == "summary.any_busy_min_percent"
assert fields["any_busy_min_percent"]["groups"] == ["idle"]
assert fields["any_busy_min_percent"]["common"] is False
assert "lower bound" in fields["any_busy_min_percent"]["description"].lower()
assert fields["any_busy_max_percent"]["label"] == "AnyBusyMax%"
assert fields["any_busy_max_percent"]["json_path"] == "summary.any_busy_max_percent"
assert fields["any_busy_max_percent"]["groups"] == ["idle"]
assert fields["any_busy_max_percent"]["common"] is False
assert "upper bound" in fields["any_busy_max_percent"]["description"].lower()
assert "valid" in fields["total_busy_percent"]["availability"].lower()
assert fields["cpu_irq"]["scope"] == "cpu"
assert fields["cpu_irq"]["label"] == "IRQ"
assert fields["cpu_irq"]["json_path"] == "cpus[].irq"
assert fields["cpu_irq"]["unit"] == "count/interval"
assert fields["cpu_irq"]["groups"] == ["sysstat"]
assert fields["cpu_irq"]["common"] is False
assert "/proc/interrupts" in fields["cpu_irq"]["description"]
assert "Err" in fields["cpu_irq"]["description"]
field_ids = [field["id"] for field in data["fields"]]
assert field_ids.index("pkg_busy_percent") < field_ids.index("pkg_idle_percent")
assert (field_ids.index("summary_freq_mhz") < field_ids.index("uncore00") <
        field_ids.index("uncore01") < field_ids.index("uncore02") <
        field_ids.index("uncore03") < field_ids.index("busy_percent") <
        field_ids.index("ipc") < field_ids.index("power00") <
        field_ids.index("power01") < field_ids.index("power02") <
        field_ids.index("power03") < field_ids.index("power04") <
        field_ids.index("power05") < field_ids.index("temp0"))
assert (field_ids[field_ids.index("temp0"):field_ids.index("sum_idle_state0")]
        == [f"temp{slot}" for slot in range(16)])
assert field_ids.index("temp15") < field_ids.index("sum_idle_state0")
assert (field_ids.index("cpu_busy_percent") < field_ids.index("cpu_ipc") <
        field_ids.index("idle_state0"))
assert field_ids.index("idle_state0") < field_ids.index("idle_state_usage0")
assert field_ids.index("idle_percent") < field_ids.index("iowait_percent")
assert field_ids.index("iowait_percent") < field_ids.index("total_busy_percent")
assert field_ids.index("total_busy_percent") < field_ids.index("any_busy_min_percent")
assert field_ids.index("any_busy_min_percent") < field_ids.index("any_busy_max_percent")
assert field_ids.index("any_busy_max_percent") < field_ids.index("ctx_switches")
assert field_ids.index("ctx_switches") < field_ids.index("interrupts")
assert field_ids.index("interrupts") < field_ids.index("soft_interrupts")
assert field_ids.index("soft_interrupts") < field_ids.index("package")
assert field_ids.index("cpu_iowait_percent") < field_ids.index("cpu_irq")
assert field_ids[-1] == "cpu_irq"
pmu_events = {event["name"]: event for event in data["pmu_events"]}
assert "cycles" in pmu_events
assert pmu_events["cycles"]["unit"] == "count/interval"
assert "not bytes" in pmu_events["mem-read"]["description"]
assert len(data["notes"]) == 9
notes_text = "\n".join(data["notes"])
for keyword in ("declarative", "-H/--hide", "-H all", "--with-cpu", "common"):
    assert keyword in notes_text, keyword
for removed in ("MemBW", "membw", "mem_bw", "memory bandwidth"):
    assert removed.lower() not in notes_text.lower(), removed
PY

if [ "$require_pmu" -eq 1 ]; then
	require_probe_yes PMU "$pmu_cycles"
fi
if [ "$require_cpuidle" -eq 1 ] && [ "$idle_states" -eq 0 ]; then
	echo "target-test requires cpuidle states, but --probe reported none" >&2
	exit 1
fi
if [ "$require_cpuidle" -eq 1 ]; then
	visible_idle_states=$idle_states
	if [ "$visible_idle_states" -gt 8 ]; then
		visible_idle_states=8
	fi
	state=0
	while [ "$state" -lt "$visible_idle_states" ]; do
		state_name=$(probe_value "idle_state_${state}_name")
		if [ -z "$state_name" ]; then
			echo "target-test requires a name for cpuidle state $state" >&2
			exit 1
		fi
		state=$((state + 1))
	done
fi
if [ "$require_power" -eq 1 ]; then
	python3 - "$tmp_dir/probe.json" <<'PY'
import json
import math
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    power = json.load(stream)["package_power"]
meters = power["meters"]
if not power["available"] or not meters:
    raise SystemExit("target-test requires power meter support, but --probe reported no readable meter")
values = [meter.get("mw") for meter in meters]
if not any(isinstance(value, (int, float)) and not isinstance(value, bool) and
           math.isfinite(value) and value > 0 for value in values):
    raise SystemExit("target-test requires at least one positive power meter mw")
PY
fi
if [ "$require_temp" -eq 1 ] && [ "$temp_sensors" -eq 0 ]; then
	echo "target-test requires temperature sensors, but --probe reported none" >&2
	exit 1
fi
if [ "$require_uncore" -eq 1 ]; then
	python3 - "$tmp_dir/probe.json" <<'PY'
import json
import math
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    uncore = json.load(stream)["uncore_frequency"]
devices = uncore["devices"]
if not uncore["supported"] or not devices:
    raise SystemExit("target-test requires uncore frequency support, but --probe reported no UID device")
values = [device.get("mhz") for device in devices]
if not any(isinstance(value, (int, float)) and not isinstance(value, bool) and
           math.isfinite(value) and value > 0 for value in values):
    raise SystemExit("target-test requires at least one readable uncore UID frequency")
PY
fi

if "$armstat_bin" --probe -o /dev/full 2>"$tmp_dir/probe-full.stderr"; then
	echo "target-test --probe ignored an output write failure" >&2
	exit 1
fi
grep -F 'failed to finalize output' "$tmp_dir/probe-full.stderr" >/dev/null

"$armstat_bin" -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/default.json" 2>"$tmp_dir/default.stderr"
python3 - "$tmp_dir/default.json" "$tmp_dir/probe.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)
with open(sys.argv[2], encoding="utf-8") as stream:
    probe = json.load(stream)

assert len(samples) == 1
sample = samples[0]
assert sample.get("schema_version") == 9
assert isinstance(sample.get("summary"), dict)
assert "pmu" not in sample["summary"]
assert "mem_bw" not in sample["summary"]
assert "packages" not in sample
assert "cpus" not in sample
summary = sample["summary"]
assert {"freq", "busy_percent"}.issubset(summary)
available_uncore = {
    f"uncore{device['uid']}" for device in probe["uncore_frequency"]["devices"]
}
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}
assert available_uncore.issubset(summary), (available_uncore, sorted(summary))
assert available_power.issubset(summary), (available_power, sorted(summary))
assert {key for key in summary if key.startswith("power")} == available_power, \
    sorted(summary)
assert available_temp.issubset(summary), (available_temp, sorted(summary))
assert {key for key in summary if key.startswith("temp")} == available_temp, \
    sorted(summary)
assert "uncore_freq" not in summary
assert "idle_percent" not in summary and "iowait_percent" not in summary
assert "ctx_switches" not in summary and "energy" not in summary
assert "power" not in summary and "energy_joules" not in summary
assert "total_busy_percent" not in summary
assert "any_busy_min_percent" not in summary
assert "any_busy_max_percent" not in summary
common_order = (
    ["freq"] + [f"uncore0{uid}" for uid in range(4)] +
    ["busy_percent", "ipc"] + [f"power0{index}" for index in range(6)] +
    [f"temp{index}" for index in range(16)] +
    [f"lpi{index}" for index in range(8)]
)
assert list(summary) == [key for key in common_order if key in summary], \
    (list(summary), common_order)
PY
if grep -E 'perf_event_open|PMU init failed|Failed to start PMU|PMU needs' \
	"$tmp_dir/default.stderr" >/dev/null; then
	echo "target-test automatic IPC produced a PMU failure diagnostic" >&2
	exit 1
fi
python3 "$src_dir/scripts/plot_sum.py" "$tmp_dir/default.json" \
	--list-fields >/dev/null

"$armstat_bin" -f csv -i "$sample_interval" -n 1 \
	>"$tmp_dir/default.csv"
python3 - "$tmp_dir/default.csv" "$tmp_dir/probe.json" <<'PY'
import csv
import json
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
with open(sys.argv[2], encoding="utf-8") as stream:
    probe = json.load(stream)
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}

assert len(rows) == 2
assert rows[0][:7] == [
    "schema_version", "interval", "duration_us", "timestamp", "timestamp_ns",
    "timestamp_iso", "Scope",
]
assert "CPU" not in rows[0] and "Package" not in rows[0]
assert not any(column.startswith("pmu.") for column in rows[0])
assert "mem_bw" not in rows[0]
assert not any(column.startswith(("summary.", "package.", "cpu."))
               for column in rows[0])
header = rows[0]
assert available_power.issubset(header), (available_power, header)
assert {column for column in header if column.startswith("power")} == available_power, \
    header
assert available_temp.issubset(header), (available_temp, header)
assert {column for column in header if column.startswith("temp")} == available_temp, \
    header
common_order = (
    ["freq"] + [f"uncore0{uid}" for uid in range(4)] +
    ["busy_percent", "ipc"] + [f"power0{index}" for index in range(6)] +
    [f"temp{index}" for index in range(16)] +
    [f"lpi{index}" for index in range(8)]
)
assert header[7:] == [key for key in common_order if key in header], \
    (header[7:], common_order)
assert "idle_percent" not in header and "iowait_percent" not in header
assert "ctx_switches" not in header and "energy" not in header
assert "power" not in header and "energy_joules" not in header
assert "total_busy_percent" not in header
assert "any_busy_min_percent" not in header
assert "any_busy_max_percent" not in header
assert rows[1][0] == "9" and rows[1][6] == "SUM"
assert len(rows[0]) == len(rows[1])
PY

python3 "$src_dir/scripts/plot_sum.py" "$tmp_dir/default.csv" \
	--list-fields >/dev/null

# Removed MemBW selectors are unknown and fail before starting unrelated PMU.
for removed_selector in -s -H; do
	for removed_membw in membw mem mem_bw; do
		if "$armstat_bin" "$removed_selector" "$removed_membw" \
			-f json -i "$sample_interval" -n 1 \
			>"$tmp_dir/removed-membw.stdout" \
			2>"$tmp_dir/removed-membw.stderr"; then
			echo "target-test removed MemBW selector $removed_selector $removed_membw unexpectedly succeeded" >&2
			exit 1
		fi
		test ! -s "$tmp_dir/removed-membw.stdout"
		grep -F -- "unknown column group/field '$removed_membw'" \
			"$tmp_dir/removed-membw.stderr" >/dev/null
		if grep -E 'perf_event_open|PMU init failed' \
			"$tmp_dir/removed-membw.stderr" >/dev/null; then
			echo "target-test removed MemBW selector $removed_selector $removed_membw attempted PMU initialization" >&2
			exit 1
		fi
	done
done
if "$armstat_bin" -s all,membw -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/removed-membw-all.stdout" \
	2>"$tmp_dir/removed-membw-all.stderr"; then
	echo "target-test -s all,membw unexpectedly succeeded" >&2
	exit 1
fi
test ! -s "$tmp_dir/removed-membw-all.stdout"
grep -F -- "unknown column group/field 'membw'" \
	"$tmp_dir/removed-membw-all.stderr" >/dev/null

# Hiding automatic IPC removes its fields without changing the selected rows.
"$armstat_bin" -H ipc -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/hidden-ipc.json" 2>"$tmp_dir/hidden-ipc.stderr"
python3 - "$tmp_dir/hidden-ipc.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    sample, = json.load(stream)
assert "ipc" not in sample["summary"] and "pmu" not in sample["summary"]
assert "cpus" not in sample and "packages" not in sample
PY
if grep -E 'perf_event_open|PMU init failed' "$tmp_dir/hidden-ipc.stderr" >/dev/null; then
	echo "target-test hidden IPC attempted PMU initialization" >&2
	exit 1
fi

# Explicit IPC-only selection retains its unavailable column and omits counts.
"$armstat_bin" -s ipc -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/ipc-only.json" 2>"$tmp_dir/ipc-only.stderr"
"$armstat_bin" -s cpu_ipc -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/cpu-ipc-only.json" 2>"$tmp_dir/cpu-ipc-only.stderr"
"$armstat_bin" -p cache-misses -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/custom-pmu.json" 2>"$tmp_dir/custom-pmu.stderr"
python3 - "$tmp_dir/ipc-only.json" "$tmp_dir/cpu-ipc-only.json" \
	"$tmp_dir/custom-pmu.json" <<'PY'
import json
import sys

def sample(path):
    with open(path, encoding="utf-8") as stream:
        record, = json.load(stream)
    return record

ipc, cpu_ipc, custom = map(sample, sys.argv[1:])
assert set(ipc["summary"]) == {"ipc"}
assert ipc["cpus"] and all("ipc" in cpu for cpu in ipc["cpus"])
assert all("pmu" not in cpu for cpu in ipc["cpus"])
assert "pmu" not in ipc["summary"]
assert "packages" not in ipc
assert "summary" not in cpu_ipc and "packages" not in cpu_ipc
assert cpu_ipc["cpus"] and all("ipc" in cpu for cpu in cpu_ipc["cpus"])
assert all("pmu" not in cpu for cpu in cpu_ipc["cpus"])
assert "ipc" not in custom["summary"]
assert "pmu" in custom["summary"]
counts = custom["summary"]["pmu"]
assert counts is None or set(counts) == {"cache-misses"}
PY

# sysstat selects summary sysstat plus CPU IRQ rows; -S keeps summary only.
"$armstat_bin" -s sysstat -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/sysstat-group.json" 2>"$tmp_dir/sysstat-group.stderr"
"$armstat_bin" -S -s sysstat -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/sysstat-summary.json" 2>"$tmp_dir/sysstat-summary.stderr"
"$armstat_bin" -s idle -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/idle-bounds.json" 2>"$tmp_dir/idle-bounds.stderr"
python3 - "$tmp_dir/sysstat-group.json" "$tmp_dir/sysstat-summary.json" \
	"$tmp_dir/idle-bounds.json" \
	"$([ -r /proc/interrupts ] && echo 1 || echo 0)" <<'PY'
import json
import math
import sys

def load(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)

group_sample, = load(sys.argv[1])
summary_sample, = load(sys.argv[2])
idle_sample, = load(sys.argv[3])
interrupts_readable = sys.argv[4] == "1"

assert set(group_sample["summary"]) == {
    "ctx_switches", "interrupts", "soft_interrupts"
}
assert isinstance(group_sample.get("cpus"), list) and group_sample["cpus"]
irq_values = []
for cpu in group_sample["cpus"]:
    assert "irq" in cpu, cpu
    irq = cpu["irq"]
    assert irq is None or (
        isinstance(irq, (int, float)) and not isinstance(irq, bool) and
        math.isfinite(irq) and irq >= 0 and float(irq).is_integer()
    ), irq
    if irq is not None:
        irq_values.append(irq)
if interrupts_readable:
    assert irq_values, group_sample["cpus"]

assert set(summary_sample["summary"]) == {
    "ctx_switches", "interrupts", "soft_interrupts"
}
assert "cpus" not in summary_sample and "packages" not in summary_sample

summary = idle_sample["summary"]
for key in ("total_busy_percent", "any_busy_min_percent", "any_busy_max_percent"):
    assert key in summary, summary
    value = summary[key]
    assert isinstance(value, (int, float)) and not isinstance(value, bool)
    assert math.isfinite(value), (key, value)
total = summary["total_busy_percent"]
low = summary["any_busy_min_percent"]
high = summary["any_busy_max_percent"]
assert low <= high + 1e-6, (low, high)
assert total + 1e-6 >= low, (total, low)
assert abs(high - min(100.0, total)) <= 0.011, (high, total)
assert isinstance(idle_sample.get("cpus"), list) and idle_sample["cpus"]
assert all("busy_percent" in cpu for cpu in idle_sample["cpus"])
PY

# Unselected LPI reporting must not generate an unrelated cpuidle warning.
"$armstat_bin" -s summary_freq_mhz -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/frequency-only.json" 2>"$tmp_dir/frequency-only.stderr"
if grep -E 'cpuidle|perf_event_open|PMU init failed' \
	"$tmp_dir/frequency-only.stderr" >/dev/null; then
	echo "target-test frequency-only selection produced an unrelated collector diagnostic" >&2
	exit 1
fi

# Probe describes the platform even when all display fields are hidden.
"$armstat_bin" --probe -H all >"$tmp_dir/hidden-probe.txt"
python3 - "$tmp_dir/probe.txt" "$tmp_dir/hidden-probe.txt" <<'PY'
import sys

def fields(path):
    result = {}
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            if ":" in line:
                key, value = line.strip().split(":", 1)
                result[key] = value.strip()
    return result

full, hidden = map(fields, sys.argv[1:])
for key in ["probe_schema_version", "armstat_version", "hostname", "arch",
            "kernel_release", "euid", "perf_event_paranoid", "selected_cpus",
            "tracked_cpus", "idle_states", "temperature_policy",
            "temp_sensors",
            "uncore_freq_supported", "cpufreq_cpu", "freq_source"]:
    assert hidden[key] == full[key], (key, full.get(key), hidden.get(key))
for key in full:
    assert not key.startswith("mem_bw") and "memory_bandwidth" not in key, key
for key, value in full.items():
    if key.startswith(("temp_sensor_", "uncore_freq_", "uncore_device_",
                       "package_power_", "power_meter_")):
        assert hidden.get(key) == value, (key, value, hidden.get(key))
for state in range(min(int(full["idle_states"]), 16)):
    key = f"idle_state_{state}_name"
    assert hidden[key] == full[key], (key, full.get(key), hidden.get(key))
PY

"$armstat_bin" -i "$sample_interval" -n 2 >"$tmp_dir/default.txt"
python3 - "$tmp_dir/default.txt" <<'PY'
import re
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    output = stream.read()
assert "--- interval" not in output
lines = output.splitlines()
header = next(i for i, line in enumerate(lines) if line.startswith("Timestamp"))
rows = lines[header:]
assert len(rows) == 3 and all(rows), rows
assert all(re.match(r"\d{4}-\d{2}-\d{2}T.*\.\d{3}[+-]\d{2}:\d{2}\s+SUM", row)
           for row in rows[1:]), rows
PY

if [ "$idle_states" -eq 0 ]; then
	for selector in idle-usage lpi0_usage; do
		for format in text json csv; do
			if "$armstat_bin" -s "$selector" -f "$format" \
				-i "$sample_interval" -n 1 \
				>"$tmp_dir/empty-cpu.stdout" 2>"$tmp_dir/empty-cpu.stderr"; then
				echo "target-test unavailable usage-only view unexpectedly succeeded" >&2
				exit 1
			fi
			test ! -s "$tmp_dir/empty-cpu.stdout"
			grep -F 'cannot produce data' "$tmp_dir/empty-cpu.stderr" >/dev/null
		done
	done

	"$armstat_bin" -s idle-usage,summary_freq_mhz -f json \
		-i "$sample_interval" -n 1 >"$tmp_dir/usage-with-summary.json"
	python3 - "$tmp_dir/usage-with-summary.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)
assert len(samples) == 1
assert "freq" in samples[0]["summary"]
PY
fi

printf '%s\n' 'previous-valid-export' >"$tmp_dir/existing.out"
if "$armstat_bin" -S -s cpu -o "$tmp_dir/existing.out" -i "$sample_interval" \
	-n 1 >"$tmp_dir/invalid.stdout" 2>"$tmp_dir/invalid.stderr"; then
	echo "target-test mode-incompatible selection unexpectedly succeeded" >&2
	exit 1
fi
grep -F 'cannot produce data' "$tmp_dir/invalid.stderr" >/dev/null
grep -Fx 'previous-valid-export' "$tmp_dir/existing.out" >/dev/null

"$armstat_bin" --with-cpu -f json -i "$sample_interval" -n "$sample_count" \
	>"$tmp_dir/samples.json"
python3 - "$tmp_dir/samples.json" "$sample_count" "$tracked_cpus" \
	"$require_freq" "$tmp_dir/probe.json" <<'PY'
import json
from datetime import datetime
import math
import re
import sys

def reject_constant(value):
    raise ValueError(f"non-standard JSON constant: {value}")

def parse_rfc3339_ns(value):
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{9}[+-]\d{2}:\d{2}",
        value,
    ), value
    # Older Python accepts at most microseconds in fromisoformat().
    return datetime.fromisoformat(value[:26] + value[29:])

def finite_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and
            math.isfinite(value))

def valid_busy_idle(record):
    busy = record.get("busy_percent")
    idle = record.get("idle_percent")
    if not (finite_number(busy) and 0 <= busy <= 100):
        return False
    if idle is None:
        return True
    return (finite_number(idle) and 0 <= idle <= 100 and
            abs((busy + idle) - 100) <= 0.15)

path, expected_text, tracked_text, require_freq_text, probe_path = sys.argv[1:]
with open(path, encoding="utf-8") as stream:
    samples = json.load(stream, parse_constant=reject_constant)
with open(probe_path, encoding="utf-8") as stream:
    probe = json.load(stream)
expected = int(expected_text)
tracked = int(tracked_text)
require_freq = require_freq_text == "1"
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}
common_order = (
    ["freq"] + [f"uncore0{uid}" for uid in range(4)] +
    ["busy_percent", "ipc"] + [f"power0{index}" for index in range(6)] +
    [f"temp{index}" for index in range(16)] +
    [f"lpi{index}" for index in range(8)]
)
assert len(samples) == expected, (len(samples), expected)
assert all(sample.get("schema_version") == 9 for sample in samples)
assert [sample.get("interval") for sample in samples] == list(range(1, expected + 1))
assert all(isinstance(sample.get("duration_us"), int) and
           sample["duration_us"] > 0 for sample in samples)
assert all(isinstance(sample.get("timestamp"), int) for sample in samples)
assert all(isinstance(sample.get("timestamp_ns"), int) for sample in samples)
assert all(sample["timestamp_ns"] // 1_000_000_000 == sample["timestamp"]
           for sample in samples)
assert all(left["timestamp_ns"] < right["timestamp_ns"]
           for left, right in zip(samples, samples[1:]))
assert all(isinstance(sample.get("timestamp_iso"), str) for sample in samples)
assert all("." in sample["timestamp_iso"] for sample in samples)
assert all(parse_rfc3339_ns(sample["timestamp_iso"])
           for sample in samples)

summaries = [sample.get("summary", {}) for sample in samples]
assert any(valid_busy_idle(summary) for summary in summaries), summaries
for summary in summaries:
    assert "idle_percent" not in summary and "iowait_percent" not in summary
    assert "ctx_switches" not in summary and "energy" not in summary
    assert "power" not in summary and "energy_joules" not in summary
    assert "total_busy_percent" not in summary
    assert "any_busy_min_percent" not in summary
    assert "any_busy_max_percent" not in summary
    assert available_power.issubset(summary), (available_power, sorted(summary))
    assert {key for key in summary if key.startswith("power")} == available_power, \
        sorted(summary)
    assert available_temp.issubset(summary), (available_temp, sorted(summary))
    assert {key for key in summary if key.startswith("temp")} == available_temp, \
        sorted(summary)
    keys = list(summary)
    assert keys == [key for key in common_order if key in summary], \
        (keys, common_order)
if require_freq:
    assert any(finite_number(summary.get("freq")) and summary["freq"] > 0
               for summary in summaries), "summary Freq remained unavailable"

per_cpu = {}
for sample in samples:
    cpus = sample.get("cpus")
    assert isinstance(cpus, list) and len(cpus) == tracked, len(cpus or [])
    ids = [cpu.get("cpu") for cpu in cpus]
    assert all(isinstance(cpu_id, int) and not isinstance(cpu_id, bool)
               for cpu_id in ids), ids
    assert len(set(ids)) == len(ids), ids
    for cpu in cpus:
        per_cpu.setdefault(cpu["cpu"], []).append(cpu)

assert len(per_cpu) == tracked, (len(per_cpu), tracked)
for cpu_id, records in per_cpu.items():
    assert any(valid_busy_idle(record) for record in records), \
        f"CPU {cpu_id} Busy/Idle remained unavailable"
    for record in records:
        assert {"package", "core", "node", "freq", "min", "max",
                "governor", "boost", "busy_percent"}.issubset(record), record
        assert "idle_percent" not in record and "iowait_percent" not in record
        assert "irq" not in record
        keys = list(record)
        assert (keys.index("package") < keys.index("core") <
                keys.index("node") < keys.index("freq") <
                keys.index("min") < keys.index("max") <
                keys.index("governor") < keys.index("boost") <
                keys.index("busy_percent"))
    if require_freq:
        assert any(finite_number(record.get("freq")) and record["freq"] > 0
                   for record in records), \
            f"CPU {cpu_id} cpuinfo_cur_freq remained unavailable"
PY

# -a/--all/-s all select every registered field and package rows; -S keeps
# the full summary-only surface and suppresses rows.
python3 - "$armstat_bin" "$tmp_dir" "$sample_interval" <<'PY'
import json
from pathlib import Path
import subprocess
import sys

binary, root, interval = sys.argv[1:]
with open(Path(root) / "probe.json", encoding="utf-8") as stream:
    probe = json.load(stream)
available_uncore = {
    f"uncore{device['uid']}" for device in probe["uncore_frequency"]["devices"]
}
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}"
    for sensor in probe["temperature"]["sensors"]
}
available_lpi = {
    f"lpi{state}" for state in range(min(probe["idle"]["states"], 8))
}
expected_summary = (
    {"freq", "busy_percent", "idle_percent", "iowait_percent",
     "total_busy_percent", "any_busy_min_percent", "any_busy_max_percent",
     "ctx_switches", "interrupts", "soft_interrupts"} |
    available_uncore | available_power | available_temp | available_lpi
)

def run(args):
    result = subprocess.run(
        [binary, *args, "-f", "json", "-i", interval, "-n", "1"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, (args, result.stderr)
    samples = json.loads(result.stdout)
    assert len(samples) == 1, (args, len(samples))
    return samples[0]

full_views = {}
for name, args in (
    ("a", ["-P", "-a"]),
    ("all", ["-P", "--all"]),
    ("sall", ["-P", "-s", "all"]),
):
    sample = run(args)
    full_views[name] = sample
    summary = sample.get("summary", {})
    assert set(summary) == expected_summary, \
        (name, sorted(set(summary) ^ expected_summary))
    assert "mem_bw" not in summary
    assert available_uncore.issubset(summary), (name, available_uncore, sorted(summary))
    assert available_power.issubset(summary), (name, available_power, sorted(summary))
    assert {key for key in summary if key.startswith("power")} == available_power, \
        (name, sorted(summary))
    assert available_temp.issubset(summary), (name, available_temp, sorted(summary))
    assert {key for key in summary if key.startswith("temp")} == available_temp, \
        (name, sorted(summary))
    assert "uncore_freq" not in summary
    assert "energy" not in summary and "power" not in summary
    assert "energy_joules" not in summary and "power_mw" not in summary
    assert isinstance(sample.get("packages"), list) and sample["packages"]
    assert isinstance(sample.get("cpus"), list) and sample["cpus"]
    for cpu in sample["cpus"]:
        assert {"idle_percent", "iowait_percent", "irq"}.issubset(cpu)
    # -P suppresses automatic IPC; raw PMU is never implicit in -a.
    assert "ipc" not in summary and all("ipc" not in cpu for cpu in sample["cpus"])
    assert "pmu" not in summary and all("pmu" not in cpu for cpu in sample["cpus"])

def field_sets(sample):
    return (
        set(sample["summary"]),
        set(sample["packages"][0]),
        set(sample["cpus"][0]),
    )

assert field_sets(full_views["a"]) == field_sets(full_views["all"]) == \
    field_sets(full_views["sall"]), [field_sets(sample) for sample in full_views.values()]

summary_views = {}
for name, args in (
    ("sa", ["-P", "-S", "-a"]),
    ("ssall", ["-P", "-S", "-s", "all"]),
):
    sample = run(args)
    summary_views[name] = sample
    summary = sample.get("summary", {})
    # -S -a selects every registered summary field available on this host:
    # 45 registered; -P suppresses IPC, and absent power/uncore/temp/LPI slots
    # are not materialized.
    assert set(summary) == expected_summary, \
        (name, sorted(set(summary) ^ expected_summary))
    assert "mem_bw" not in summary
    assert available_uncore.issubset(summary), (name, available_uncore, sorted(summary))
    assert available_power.issubset(summary), (name, available_power, sorted(summary))
    assert {key for key in summary if key.startswith("power")} == available_power, \
        (name, sorted(summary))
    assert available_temp.issubset(summary), (name, available_temp, sorted(summary))
    assert {key for key in summary if key.startswith("temp")} == available_temp, \
        (name, sorted(summary))
    assert "uncore_freq" not in summary
    assert "energy" not in summary and "power" not in summary
    assert "energy_joules" not in summary and "power_mw" not in summary
    assert "cpus" not in sample and "packages" not in sample

assert set(summary_views["sa"]["summary"]) == set(summary_views["ssall"]["summary"])

# --with-cpu adds only common CPU fields/rows: default also keeps common SUM,
# an explicit -s adds no common SUM, and -S suppresses the CPU rows.
common_cpu = run(["-P", "--with-cpu"])
common_summary = common_cpu["summary"]
assert {"freq", "busy_percent"}.issubset(common_summary)
assert available_uncore.issubset(common_summary), (available_uncore, sorted(common_summary))
assert available_power.issubset(common_summary), (available_power, sorted(common_summary))
assert {key for key in common_summary if key.startswith("power")} == available_power, \
    sorted(common_summary)
assert available_temp.issubset(common_summary), (available_temp, sorted(common_summary))
assert {key for key in common_summary if key.startswith("temp")} == available_temp, \
    sorted(common_summary)
assert set(common_summary) == (
    {"freq", "busy_percent"} | available_uncore | available_power |
    available_temp | available_lpi
), sorted(common_summary)
assert {"idle_percent", "mem_bw", "energy", "power", "ctx_switches",
        "total_busy_percent", "any_busy_min_percent",
        "any_busy_max_percent"}.isdisjoint(common_summary)
assert isinstance(common_cpu.get("cpus"), list) and common_cpu["cpus"]
assert "packages" not in common_cpu
assert {"irq", "idle_percent", "iowait_percent", "lpi0_usage"}.isdisjoint(
    common_cpu["cpus"][0])

explicit_cpu = run(["-P", "-s", "ctx_switches", "--with-cpu"])
assert set(explicit_cpu["summary"]) == {"ctx_switches"}
assert isinstance(explicit_cpu.get("cpus"), list) and explicit_cpu["cpus"]
assert "packages" not in explicit_cpu

summary_cpu = run(["-P", "-S", "--with-cpu"])
assert set(summary_cpu["summary"]) == set(common_summary)
assert "cpus" not in summary_cpu and "packages" not in summary_cpu

idle_cpu = run(["-P", "-s", "idle", "--with-cpu"])
assert "freq" not in idle_cpu["summary"]
assert "total_busy_percent" in idle_cpu["summary"]
assert isinstance(idle_cpu.get("cpus"), list) and idle_cpu["cpus"]
assert all({"freq", "busy_percent", "idle_percent", "iowait_percent"}.issubset(cpu)
           for cpu in idle_cpu["cpus"])

assert field_sets(run(["-P", "-a", "--with-cpu"])) == field_sets(full_views["a"])
PY

# Declarative -s/-H, -H all, PMU/IPC, and group row behavior.
python3 - "$armstat_bin" "$tmp_dir" "$sample_interval" <<'PY'
import json
import subprocess
import sys
from pathlib import Path

binary, root, interval = sys.argv[1:]
root = Path(root)
with open(root / "probe.json", encoding="utf-8") as stream:
    probe = json.load(stream)
available_uncore = {
    f"uncore{device['uid']}" for device in probe["uncore_frequency"]["devices"]
}
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}

def run(args):
    return subprocess.run(
        [binary, *args], capture_output=True, text=True, timeout=30,
    )

def sample(args):
    result = run([*args, "-f", "json", "-i", interval, "-n", "1"])
    assert result.returncode == 0, (args, result.stderr)
    samples = json.loads(result.stdout)
    assert len(samples) == 1, (args, len(samples))
    return samples[0]

def keys(sample):
    packages = sample.get("packages", [])
    cpus = sample.get("cpus", [])
    return (
        set(sample.get("summary", {})),
        set(packages[0]) if packages else None,
        set(cpus[0]) if cpus else None,
    )

# -H all is final subtraction regardless of -I/-p/-a/-s/-S order and
# structural empty selections fail before touching an existing output file.
existing = root / "declarative-existing.json"
existing.write_text("previous-valid-export\n", encoding="utf-8")
empty_cases = [
    ["-H", "all"],
    ["-H", "all", "-I"],
    ["-I", "-H", "all"],
    ["-H", "all", "-p", "cycles"],
    ["-p", "cycles", "-H", "all"],
    ["-H", "all", "-a"],
    ["-a", "-H", "all"],
    ["-H", "all", "-s", "all"],
    ["-s", "all", "-H", "all"],
    ["-H", "all", "--with-cpu"],
    ["--with-cpu", "-H", "all"],
    ["-s", "pmu", "-H", "pmu"],
    ["-H", "pmu", "-s", "pmu"],
    ["-s", "ipc", "-H", "ipc"],
    ["-H", "ipc", "-s", "ipc"],
    ["-s", "temp", "-H", "temp"],
    ["-H", "temp", "-s", "temp"],
    ["-s", "temp0", "-H", "temp0"],
    ["-S", "-s", "cpu"],
    ["-S", "-s", "cpu_irq"],
    ["-S", "-s", "pkg"],
]
for args in empty_cases:
    result = run([*args, "-f", "json", "-i", interval, "-n", "1",
                  "-o", str(existing)])
    assert result.returncode == 1, (args, result.returncode, result.stderr)
    assert "selected columns cannot produce data" in result.stderr, (args, result.stderr)
    assert existing.read_text(encoding="utf-8") == "previous-valid-export\n", args

# Declarative order symmetry.
first = sample(["-H", "ipc", "-s", "all"])
second = sample(["-s", "all", "-H", "ipc"])
assert keys(first) == keys(second)
assert "ipc" not in first["summary"]
assert all("ipc" not in cpu for cpu in first["cpus"])
assert first.get("packages") and first.get("cpus")

first = sample(["-p", "cycles,instructions", "-H", "pmu", "-s", "all"])
second = sample(["-s", "all", "-H", "pmu", "-p", "cycles,instructions"])
assert keys(first) == keys(second)
assert "pmu" not in first["summary"]
assert all("pmu" not in cpu for cpu in first["cpus"])
assert "ipc" in first["summary"] and all("ipc" in cpu for cpu in first["cpus"])

first = sample(["-H", "ipc", "-p", "cycles,instructions", "-s", "all"])
second = sample(["-p", "cycles,instructions", "-s", "all", "-H", "ipc"])
assert keys(first) == keys(second)
assert "ipc" not in first["summary"]
assert all("ipc" not in cpu for cpu in first["cpus"])
assert "pmu" in first["summary"]
assert all("pmu" in cpu for cpu in first["cpus"])

# PMU/IPC selection semantics.
single = sample(["-p", "cycles"])
assert "pmu" in single["summary"]
assert all("pmu" in cpu for cpu in single["cpus"])
assert "ipc" not in single["summary"]
assert all("ipc" not in cpu for cpu in single["cpus"])

pair = sample(["-p", "cycles,instructions"])
assert "pmu" in pair["summary"] and "ipc" in pair["summary"]
assert all("pmu" in cpu and "ipc" in cpu for cpu in pair["cpus"])

explicit_ipc = sample(["-I"])
assert "pmu" in explicit_ipc["summary"] and "ipc" in explicit_ipc["summary"]
assert all("pmu" in cpu and "ipc" in cpu for cpu in explicit_ipc["cpus"])

ipc_group = sample(["-s", "ipc"])
assert "ipc" in ipc_group["summary"]
assert all("ipc" in cpu for cpu in ipc_group["cpus"])
assert "pmu" not in ipc_group["summary"]
assert all("pmu" not in cpu for cpu in ipc_group["cpus"])

pmu_group = sample(["-s", "pmu"])
assert "pmu" in pmu_group["summary"]
assert all("pmu" in cpu for cpu in pmu_group["cpus"])
assert "ipc" not in pmu_group["summary"]
assert all("ipc" not in cpu for cpu in pmu_group["cpus"])

pmu_summary = sample(["-s", "pmu", "-S"])
assert "pmu" in pmu_summary["summary"]
assert "cpus" not in pmu_summary and "packages" not in pmu_summary

hidden_cpu = sample(["-p", "cycles", "-H", "cpu"])
assert "pmu" in hidden_cpu["summary"]
assert "cpus" not in hidden_cpu and "packages" not in hidden_cpu

hidden_pmu = sample(["-p", "cycles", "-H", "pmu"])
assert "pmu" not in hidden_pmu["summary"]
assert "cpus" not in hidden_pmu and "packages" not in hidden_pmu

hidden_ipc_raw = sample(["-H", "ipc", "-p", "cycles,instructions"])
assert "pmu" in hidden_ipc_raw["summary"]
assert all("pmu" in cpu for cpu in hidden_ipc_raw["cpus"])
assert "ipc" not in hidden_ipc_raw["summary"]
assert all("ipc" not in cpu for cpu in hidden_ipc_raw["cpus"])

hidden_pmu_ipc = sample(["-H", "pmu", "-p", "cycles,instructions"])
assert "ipc" in hidden_pmu_ipc["summary"]
assert "pmu" not in hidden_pmu_ipc["summary"]
assert "cpus" not in hidden_pmu_ipc and "packages" not in hidden_pmu_ipc

# -H cpu / -H pkg row and field behavior with the full view.
without_cpu = sample(["-P", "-a", "-H", "cpu"])
assert {"idle_percent", "ctx_switches"}.issubset(without_cpu["summary"])
assert "mem_bw" not in without_cpu["summary"]
assert without_cpu.get("packages")
assert "cpus" not in without_cpu

without_pkg = sample(["-P", "-a", "-H", "pkg"])
assert {"idle_percent", "ctx_switches"}.issubset(without_pkg["summary"])
assert "mem_bw" not in without_pkg["summary"]
assert without_pkg.get("cpus")
assert "packages" not in without_pkg
assert all("package" not in cpu for cpu in without_pkg["cpus"])

# -s sysstat -H cpu_irq still has summary sysstat and CPU rows (identity only).
sysstat_summary = sample(["-s", "sysstat", "-H", "cpu_irq"])
assert set(sysstat_summary["summary"]) == {
    "ctx_switches", "interrupts", "soft_interrupts"
}
assert isinstance(sysstat_summary.get("cpus"), list) and sysstat_summary["cpus"]
assert all(set(cpu) == {"cpu"} for cpu in sysstat_summary["cpus"])

sysstat_no_cpu = sample(["-s", "sysstat", "-H", "cpu"])
assert set(sysstat_no_cpu["summary"]) == {
    "ctx_switches", "interrupts", "soft_interrupts"
}
assert "cpus" not in sysstat_no_cpu

# Uncore UID group aliases select every exposed UID; freq includes them,
# and -H uncore hides them without touching summary Freq.
freq_view = sample(["-S", "-s", "freq"])
assert set(freq_view["summary"]) == {"freq"} | available_uncore, \
    sorted(freq_view["summary"])
assert "cpus" not in freq_view and "packages" not in freq_view
if available_uncore:
    for selector in ("uncore", "uncore_freq"):
        selected = sample(["-S", "-s", selector])
        assert set(selected["summary"]) == available_uncore, \
            (selector, sorted(selected["summary"]))
        assert "cpus" not in selected and "packages" not in selected
    if "uncore00" in available_uncore:
        one_uid = sample(["-S", "-s", "uncore00"])
        assert set(one_uid["summary"]) == {"uncore00"}
        assert "cpus" not in one_uid and "packages" not in one_uid
else:
    for selector in ("uncore", "uncore_freq"):
        result = run(["-S", "-s", selector, "-f", "json", "-i", interval, "-n", "1"])
        assert result.returncode == 1, (selector, result.returncode, result.stderr)
        assert "selected columns cannot produce data" in result.stderr, \
            (selector, result.stderr)
hidden_uncore = sample(["-P", "-S", "-a", "-H", "uncore"])
assert {"freq", "busy_percent"}.issubset(hidden_uncore["summary"])
assert not any(key.startswith("uncore0") for key in hidden_uncore["summary"]), \
    sorted(hidden_uncore["summary"])
assert "cpus" not in hidden_uncore and "packages" not in hidden_uncore
hidden_freq = sample(["-P", "-S", "-a", "-H", "freq"])
assert "freq" not in hidden_freq["summary"]
assert not any(key.startswith("uncore0") for key in hidden_freq["summary"]), \
    sorted(hidden_freq["summary"])
assert "busy_percent" in hidden_freq["summary"]

# Power meter group selects every exposed meter; -s power00 selects one,
# and -H power hides all meter fields.
if available_power:
    for args in (["-s", "power"], ["-S", "-s", "power"]):
        selected = sample(args)
        assert set(selected["summary"]) == available_power, \
            (args, sorted(selected["summary"]))
        assert "cpus" not in selected and "packages" not in selected
    one_power = sample(["-S", "-s", "power00"])
    assert set(one_power["summary"]) == {"power00"}
    assert "cpus" not in one_power and "packages" not in one_power
    if len(available_power) > 1:
        partial = sample(["-S", "-s", "power", "-H", "power00"])
        assert set(partial["summary"]) == available_power - {"power00"}, \
            sorted(partial["summary"])
        assert "cpus" not in partial and "packages" not in partial
    hidden_one = sample(["-P", "-S", "-a", "-H", "power00"])
    assert "power00" not in hidden_one["summary"]
    assert (available_power - {"power00"}).issubset(hidden_one["summary"])
else:
    for selector in ("power", "power00"):
        result = run(["-S", "-s", selector, "-f", "json", "-i", interval, "-n", "1"])
        assert result.returncode == 1, (selector, result.returncode, result.stderr)
        assert "selected columns cannot produce data" in result.stderr, \
            (selector, result.stderr)
hidden_power = sample(["-P", "-S", "-a", "-H", "power"])
assert {"freq", "busy_percent"}.issubset(hidden_power["summary"])
assert not any(key.startswith("power") for key in hidden_power["summary"]), \
    sorted(hidden_power["summary"])
assert "cpus" not in hidden_power and "packages" not in hidden_power

# Temperature sensor group selects every discovered slot; -s temp0 selects
# one, and -H temp/temp0 hide all or one discovered temperature field.
if available_temp:
    assert "temp0" in available_temp
    for args in (["-s", "temp"], ["-S", "-s", "temp"]):
        selected = sample(args)
        assert set(selected["summary"]) == available_temp, \
            (args, sorted(selected["summary"]))
        assert "cpus" not in selected and "packages" not in selected
    one_temp = sample(["-S", "-s", "temp0"])
    assert set(one_temp["summary"]) == {"temp0"}
    assert "cpus" not in one_temp and "packages" not in one_temp
    if len(available_temp) > 1:
        partial = sample(["-S", "-s", "temp", "-H", "temp0"])
        assert set(partial["summary"]) == available_temp - {"temp0"}, \
            sorted(partial["summary"])
        assert "cpus" not in partial and "packages" not in partial
    hidden_one = sample(["-P", "-S", "-a", "-H", "temp0"])
    assert "temp0" not in hidden_one["summary"]
    assert (available_temp - {"temp0"}).issubset(hidden_one["summary"])
    assert {key for key in hidden_one["summary"]
            if key.startswith("temp")} == available_temp - {"temp0"}
    hidden_available = [
        "-S", "-s", "temp", "-H", ",".join(sorted(available_temp)),
    ]
    result = run([*hidden_available, "-f", "json", "-i", interval, "-n", "1"])
    assert result.returncode == 1, \
        (hidden_available, result.returncode, result.stderr)
    assert "selected columns cannot produce data" in result.stderr, \
        (hidden_available, result.stderr)
else:
    for selector in ("temp", "temp0"):
        result = run(["-S", "-s", selector, "-f", "json", "-i", interval, "-n", "1"])
        assert result.returncode == 1, (selector, result.returncode, result.stderr)
        assert "selected columns cannot produce data" in result.stderr, \
            (selector, result.stderr)
hidden_temp = sample(["-P", "-S", "-a", "-H", "temp"])
assert {"freq", "busy_percent"}.issubset(hidden_temp["summary"])
assert not any(key.startswith("temp") for key in hidden_temp["summary"]), \
    sorted(hidden_temp["summary"])
assert "cpus" not in hidden_temp and "packages" not in hidden_temp

# -P and -D are allowed with full/common views; -P hides IPC fields.
for args, expected_cpus in (
    (["-P", "-a"], True),
    (["-P", "-s", "all"], True),
    (["-P", "--with-cpu"], True),
):
    sample_data = sample(args)
    assert "ipc" not in sample_data["summary"]
    assert all("ipc" not in cpu for cpu in sample_data.get("cpus", []))
    assert ("cpus" in sample_data) == expected_cpus

for args in (["-D", "-a"], ["-D", "-s", "all"]):
    result = run(args)
    assert result.returncode == 0, (args, result.stderr)
    assert result.stdout.startswith("armstat raw snapshot\n"), (args, result.stdout[:80])
PY

# -c ranges and core/package keywords select real CPUs and filter SUM.
python3 - "$armstat_bin" "$sample_interval" <<'PY'
import json
import math
import subprocess
import sys
from pathlib import Path

binary, interval = sys.argv[1:]

def run(args):
    return subprocess.run(
        [binary, *args, "-f", "json", "-i", interval, "-n", "1"],
        capture_output=True, text=True, timeout=30,
    )

def full_sample(cpu_expr):
    result = run(["-P", "--all", "-c", cpu_expr])
    assert result.returncode == 0, (cpu_expr, result.stderr)
    samples = json.loads(result.stdout)
    assert len(samples) == 1, (cpu_expr, len(samples))
    return samples[0]

def online_cpus():
    text = Path("/sys/devices/system/cpu/online").read_text().strip()
    result = []
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start, end = (int(part) for part in token.split("-", 1))
            result.extend(range(start, end + 1))
        else:
            result.append(int(token))
    return sorted(set(result))

def finite(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))

def check_sum(sample, expected_ids):
    assert set(expected_ids), "empty CPU filter result"
    cpu_ids = {cpu.get("cpu") for cpu in sample.get("cpus", [])}
    assert cpu_ids == set(expected_ids), (cpu_ids, expected_ids)
    summary = sample.get("summary", {})
    assert "busy_percent" in summary and "total_busy_percent" in summary, summary
    total = summary["total_busy_percent"]
    assert total is None or finite(total), total
    valid_busy = [
        cpu.get("busy_percent") for cpu in sample.get("cpus", [])
        if finite(cpu.get("busy_percent")) and
        0 <= cpu["busy_percent"] <= 100
    ]
    if valid_busy:
        assert total is not None, "total busy bound missing with valid CPU rows"
        assert abs(total - sum(valid_busy)) <= 0.02 * len(valid_busy) + 0.02, \
            (total, valid_busy)

online = online_cpus()
assert online, "no online CPUs"
online_set = set(online)

# Test the largest contiguous run of at most four online CPUs starting at CPU 0
# when it is online (otherwise at the first online CPU).
base = 0 if 0 in online_set else online[0]
cpu_run = [base]
for cpu in range(base + 1, base + 4):
    if cpu not in online_set:
        break
    cpu_run.append(cpu)
for n in range(len(cpu_run) - 1, -1, -1):
    dotted = full_sample(f"{base}..{base + n}")
    dashed = full_sample(f"{base}-{base + n}")
    expected = list(range(base, base + n + 1))
    check_sum(dotted, expected)
    check_sum(dashed, expected)
    assert set(cpu.get("cpu") for cpu in dotted["cpus"]) == \
        set(cpu.get("cpu") for cpu in dashed["cpus"])

topology = {}
topology_ok = True
for cpu in online:
    base = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
    try:
        package = int((base / "physical_package_id").read_text().strip())
        core = int((base / "core_id").read_text().strip())
    except (OSError, ValueError):
        topology_ok = False
        break
    # Match the CLI's fallbacks for kernels exposing -1 sentinels.
    if core < 0:
        core = cpu
    if package < 0:
        package = 0
    topology[cpu] = (package, core)

if topology_ok:
    first_per_core = {}
    first_per_package = {}
    for cpu in online:
        package, core = topology[cpu]
        first_per_core.setdefault((package, core), cpu)
        first_per_package.setdefault(package, cpu)

    core_sample = full_sample("core")
    core_ids = [cpu.get("cpu") for cpu in core_sample.get("cpus", [])]
    assert set(core_ids) == set(first_per_core.values()), \
        (core_ids, sorted(first_per_core.values()))
    pairs = [(cpu.get("package"), cpu.get("core"))
             for cpu in core_sample["cpus"]]
    assert len(pairs) == len(set(pairs)), pairs
    check_sum(core_sample, core_ids)

    package_sample = full_sample("package")
    package_ids = [cpu.get("cpu") for cpu in package_sample.get("cpus", [])]
    assert set(package_ids) == set(first_per_package.values()), \
        (package_ids, sorted(first_per_package.values()))
    packages = [cpu.get("package") for cpu in package_sample["cpus"]]
    assert len(packages) == len(set(packages)), packages
    check_sum(package_sample, package_ids)
else:
    print("target-test: topology files unavailable; skipping core/package CPU "
          "filter checks")
PY

printf '%s\n' 'previous-valid-export' >"$tmp_dir/option-output.json"
"$armstat_bin" -S -s ctx_switches -f json -i "$sample_interval" -n 1 \
	--out "$tmp_dir/option-output.json"
python3 - "$tmp_dir/option-output.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)

assert len(samples) == 1
assert samples[0].get("schema_version") == 9
assert isinstance(samples[0].get("summary", {}).get("ctx_switches"), int)
PY

"$armstat_bin" --probe --out "$tmp_dir/probe-option-output.txt"
grep -F 'probe_schema_version: 2' "$tmp_dir/probe-option-output.txt" >/dev/null

(
	cd "$tmp_dir"
	"$armstat_abs" -S -s ctx_switches -f json -i "$sample_interval" -n 1 \
		-o - >"$tmp_dir/dash-stdout.json" 2>"$tmp_dir/dash-stdout.stderr"
	"$armstat_abs" --probe -f json -o - \
		>"$tmp_dir/dash-probe.json" 2>"$tmp_dir/dash-probe.stderr"
	"$armstat_abs" --list -f json -o - \
		>"$tmp_dir/dash-list.json" 2>"$tmp_dir/dash-list.stderr"
)
test ! -e "$tmp_dir/-"
test ! -s "$tmp_dir/dash-list.stderr"
python3 - "$tmp_dir/dash-stdout.json" "$tmp_dir/dash-probe.json" \
	"$tmp_dir/dash-list.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    sample, = json.load(stream)
assert sample.get("schema_version") == 9
assert isinstance(sample.get("summary", {}).get("ctx_switches"), int)
with open(sys.argv[2], encoding="utf-8") as stream:
    probe = json.load(stream)
assert probe["probe_schema_version"] == 2
with open(sys.argv[3], encoding="utf-8") as stream:
    listing = json.load(stream)
assert listing["list_schema_version"] == 2
groups = {group["name"]: group for group in listing["groups"]}
assert groups["cpu"]["enables_cpu_rows"] is True
assert groups["freq"]["enables_cpu_rows"] is True
assert groups["idle"]["enables_cpu_rows"] is True
assert groups["ipc"]["enables_cpu_rows"] is True
assert groups["pmu"]["enables_cpu_rows"] is True
assert groups["sysstat"]["enables_cpu_rows"] is True
assert groups["uncore"]["enables_cpu_rows"] is False
assert groups["uncore"]["aliases"] == ["uncore", "uncore_freq"]
assert groups["power"]["enables_cpu_rows"] is False
assert groups["power"]["aliases"] == ["power"]
assert groups["temp"]["enables_cpu_rows"] is False
assert groups["temp"]["aliases"] == ["temp"]
assert any(field["id"] == "temp0" and field["groups"] == ["temp"]
           for field in listing["fields"])
assert any(field["id"] == "temp15" and field["groups"] == ["temp"]
           for field in listing["fields"])
assert not any(field["id"].startswith("temp_vdie")
               for field in listing["fields"])
assert any(field["id"] == "uncore00" and field["groups"] == ["freq", "uncore"]
           for field in listing["fields"])
assert any(field["id"] == "power00" and field["groups"] == ["power"]
           for field in listing["fields"])
assert not any(field["id"] in ("power_mw", "energy_joules")
               for field in listing["fields"])
assert not any(field["id"] == "cpu_temp_c" for field in listing["fields"])
PY
"$armstat_bin" --list --out "$tmp_dir/list-option-output.txt"
grep -F 'Exact fields (* = default common; stable ID' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F 'groups):' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F 'groups=temp' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '* marks default/common fields (same as JSON "common": true).' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '-a/--all and -s all select all registered fields and package rows; raw PMU stays explicit (-p/-I or -s pmu).' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- 'Groups that select CPU rows' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- 'pmu, sysstat, ipc' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '-S suppresses CPU/package rows and keeps summary-only fields.' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '-s irq is the sysstat group alias (summary sysstat + CPU IRQ); use -s cpu_irq for the CPU IRQ field alone.' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^  \* summary_freq_mhz ' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^  \* uncore00 .*groups=freq,uncore$' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^  \* uncore03 .*groups=freq,uncore$' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F 'uncore, uncore_freq' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^  \* power00 .*groups=power$' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^  \* power05 .*groups=power$' "$tmp_dir/list-option-output.txt" >/dev/null
grep -Fx '  power' "$tmp_dir/list-option-output.txt" >/dev/null
grep -Fx '  temp' "$tmp_dir/list-option-output.txt" >/dev/null
temp_slot=0
while [ "$temp_slot" -lt 16 ]; do
	temp_id="temp$temp_slot"
	temp_text="Temp$((temp_slot + 1))"
	grep -E "^  \* $temp_id .*text=$temp_text .*groups=temp$" \
		"$tmp_dir/list-option-output.txt" >/dev/null
	temp_slot=$((temp_slot + 1))
done
grep -E '^    total_busy_percent ' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^    cpu_irq ' "$tmp_dir/list-option-output.txt" >/dev/null
if grep -E '^  [ *] uncore_freq ' "$tmp_dir/list-option-output.txt" >/dev/null; then
	echo "target-test list text still exposes the removed uncore_freq field" >&2
	exit 1
fi
if grep -E '^  [ *] (energy_joules|power_mw) ' "$tmp_dir/list-option-output.txt" >/dev/null; then
	echo "target-test list text still exposes a removed energy/power field" >&2
	exit 1
fi
if grep -E '^  [ *] temp_vdie' "$tmp_dir/list-option-output.txt" >/dev/null; then
	echo "target-test list text still exposes a removed temperature field" >&2
	exit 1
fi
if grep -Fx '  energy, joules' "$tmp_dir/list-option-output.txt" >/dev/null; then
	echo "target-test list text still exposes the removed energy group" >&2
	exit 1
fi
if grep -E -i -- 'membw|mem_bw|memory bandwidth|memory_read' "$tmp_dir/list-option-output.txt" >/dev/null; then
	echo "target-test list text still mentions removed MemBW support" >&2
	exit 1
fi
python3 - "$tmp_dir/list-option-output.txt" <<'PY'
from pathlib import Path
import sys

rows = [
    line for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
    if " groups=" in line
]
assert len(rows) == 80, len(rows)
assert sum(1 for line in rows if line.startswith("  * ")) == 55
assert len({line.index(" groups=") for line in rows}) == 1
PY

if "$armstat_bin" -S -s ctx_switches -f json -i "$sample_interval" -n 1 \
	--out "$tmp_dir" 2>"$tmp_dir/output-directory.stderr"; then
	echo "target-test writing to a directory unexpectedly succeeded" >&2
	exit 1
fi
grep -F 'cannot open output file' "$tmp_dir/output-directory.stderr" >/dev/null

"$armstat_bin" -a -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/mixed.json"
python3 - "$tmp_dir/mixed.json" "$tmp_dir/probe.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)
with open(sys.argv[2], encoding="utf-8") as stream:
    probe = json.load(stream)
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}

assert len(samples) == 1
sample = samples[0]
assert sample.get("schema_version") == 9
packages = sample.get("packages")
assert isinstance(packages, list) and packages
for package in packages:
    assert isinstance(package.get("package"), int)
    assert "package_id" not in package
    assert {"package", "freq", "busy_percent", "idle_percent",
            "iowait_percent", "cpu_count"}.issubset(package)
summary = sample.get("summary", {})
assert available_power.issubset(summary), (available_power, sorted(summary))
assert {key for key in summary if key.startswith("power")} == available_power, \
    sorted(summary)
assert available_temp.issubset(summary), (available_temp, sorted(summary))
assert {key for key in summary if key.startswith("temp")} == available_temp, \
    sorted(summary)
assert "energy" not in summary and "power" not in summary
assert "energy_joules" not in summary and "power_mw" not in summary
summary_keys = list(summary)
assert [key for key in summary_keys if key.startswith("power")] == \
    sorted(available_power)
assert [key for key in summary_keys if key.startswith("temp")] == [
    f"temp{slot}" for slot in range(16) if f"temp{slot}" in available_temp
]
for key in ("idle_percent", "iowait_percent", "total_busy_percent",
            "any_busy_min_percent", "any_busy_max_percent",
            "ctx_switches", "interrupts", "soft_interrupts"):
    assert key in summary, key
assert "mem_bw" not in summary
assert "pmu" not in summary
cpus = sample.get("cpus")
assert isinstance(cpus, list) and cpus
for cpu in cpus:
    assert {"package", "core", "node", "freq", "min", "max",
            "governor", "boost", "busy_percent", "idle_percent",
            "iowait_percent", "irq"}.issubset(cpu)
    # Automatic IPC is hidden when PMU initialization is unavailable.
    assert cpu.get("ipc") is None or isinstance(cpu["ipc"], (int, float))
    assert "pmu" not in cpu
    assert cpu.get("governor") is None or isinstance(cpu["governor"], str)
    assert cpu.get("boost") is None or isinstance(cpu["boost"], bool)
PY

if [ "$require_pmu" -eq 1 ]; then
	"$armstat_bin" -S -I -f json -i "$sample_interval" -n "$sample_count" \
		>"$tmp_dir/required-pmu.json"
	python3 - "$tmp_dir/required-pmu.json" <<'PY'
import json
import math
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)

valid = []
for sample in samples:
    summary = sample.get("summary", {})
    pmu = summary.get("pmu")
    ipc = summary.get("ipc")
    if not isinstance(pmu, dict):
        continue
    cycles = pmu.get("cycles")
    instructions = pmu.get("instructions")
    numeric_ipc = (isinstance(ipc, (int, float)) and
                   not isinstance(ipc, bool) and math.isfinite(ipc))
    if (isinstance(cycles, int) and not isinstance(cycles, bool) and
            isinstance(instructions, int) and
            not isinstance(instructions, bool) and numeric_ipc):
        valid.append((cycles, instructions, ipc))

assert valid, "PMU/IPC remained unavailable during required sampling"
assert any(cycles > 0 and instructions > 0 and ipc >= 0
           for cycles, instructions, ipc in valid), valid
PY
fi

if [ "$require_cpuidle" -eq 1 ] || [ "$require_power" -eq 1 ] || \
	[ "$require_temp" -eq 1 ] || [ "$require_uncore" -eq 1 ]; then
	"$armstat_bin" -S -s idle,power,temp,uncore_freq -f json \
		-i "$sample_interval" -n "$sample_count" \
		>"$tmp_dir/required-telemetry.json"
	python3 - "$tmp_dir/required-telemetry.json" "$require_cpuidle" \
		"$require_power" "$require_temp" "$require_uncore" <<'PY'
import json
import math
import re
import sys

path = sys.argv[1]
require_idle, require_power, require_temp, require_uncore = (
    value == "1" for value in sys.argv[2:]
)

with open(path, encoding="utf-8") as stream:
    summaries = [sample.get("summary", {}) for sample in json.load(stream)]
for summary in summaries:
    assert "mem_bw" not in summary

def finite_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and
            math.isfinite(value))

def require_any(name, values, predicate=lambda value: True):
    valid = [value for value in values
             if finite_number(value) and predicate(value)]
    assert valid, f"{name} remained unavailable during required sampling"

if require_idle:
    idle_values = [value for summary in summaries
                   for key, value in summary.items()
                   if re.fullmatch(r"lpi[0-7]", key)]
    require_any("cpuidle", idle_values, lambda value: value >= 0)
if require_power:
    power_values = [value for summary in summaries
                    for key, value in summary.items()
                    if re.fullmatch(r"power0[0-5]", key)]
    require_any("power", power_values, lambda value: value >= 0)
if require_temp:
    temp_values = [value for summary in summaries
                   for key, value in summary.items()
                   if re.fullmatch(r"temp(?:[0-9]|1[0-5])", key)]
    require_any("temperature", temp_values)
if require_uncore:
    uncore_values = [value for summary in summaries
                     for key, value in summary.items()
                     if re.fullmatch(r"uncore0[0-3]", key)]
    require_any("uncore frequency", uncore_values, lambda value: value > 0)
PY
fi

if [ "$require_cpuidle" -eq 1 ]; then
	"$armstat_bin" --all -s idle_state_usage0 -f json \
		-i "$sample_interval" -n "$sample_count" \
		>"$tmp_dir/required-cpuidle-usage.json"
	python3 - "$tmp_dir/required-cpuidle-usage.json" <<'PY'
import json
import math
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)

values = [
    cpu.get("lpi0_usage")
    for sample in samples
    for cpu in sample.get("cpus", [])
]
valid = [
    value for value in values
    if isinstance(value, (int, float)) and not isinstance(value, bool)
    and math.isfinite(value) and value >= 0
]
assert valid, "LPI-0_usage remained unavailable during required sampling"
PY
	python3 "$src_dir/scripts/plot_cpu.py" \
		"$tmp_dir/required-cpuidle-usage.json" --list-fields >/dev/null
fi

"$armstat_bin" -S -a -f csv -i "$sample_interval" -n "$sample_count" \
	>"$tmp_dir/samples.csv"
python3 - "$tmp_dir/samples.csv" "$sample_count" "$tmp_dir/probe.json" <<'PY'
import csv
import json
import sys

path, expected_text, probe_path = sys.argv[1:]
with open(path, newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
with open(probe_path, encoding="utf-8") as stream:
    probe = json.load(stream)
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}
expected = int(expected_text)
assert len(rows) == expected + 1, (len(rows), expected + 1)
assert rows[0][:7] == [
    "schema_version", "interval", "duration_us", "timestamp", "timestamp_ns",
    "timestamp_iso", "Scope",
]
assert all(row[0] == "9" for row in rows[1:])
assert [int(row[1]) for row in rows[1:]] == list(range(1, expected + 1))
assert all(int(row[2]) > 0 for row in rows[1:])
assert all(int(row[4]) // 1_000_000_000 == int(row[3]) for row in rows[1:])
assert all(row[6] == "SUM" for row in rows[1:])
assert len({len(row) for row in rows}) == 1
assert all(cell != "-" for row in rows[1:] for cell in row)
header = rows[0]
assert {"freq", "busy_percent"}.issubset(header)
assert available_power.issubset(header), (available_power, header)
assert {column for column in header if column.startswith("power")} == available_power, \
    header
assert available_temp.issubset(header), (available_temp, header)
assert {column for column in header if column.startswith("temp")} == available_temp, \
    header
assert {"idle_percent", "iowait_percent", "ctx_switches", "interrupts",
        "soft_interrupts", "total_busy_percent",
        "any_busy_min_percent", "any_busy_max_percent"}.issubset(header), header
assert "mem_bw" not in header
assert "CPU" not in header and "Package" not in header
assert not any(column.startswith(("cpu.", "package.", "summary."))
               for column in header)
summary_order = (
    ["freq"] + [f"uncore0{uid}" for uid in range(4)] +
    ["busy_percent", "ipc"] + [f"power0{index}" for index in range(6)] +
    [f"temp{index}" for index in range(16)] +
    [f"lpi{index}" for index in range(8)] +
    ["idle_percent", "iowait_percent", "total_busy_percent",
     "any_busy_min_percent", "any_busy_max_percent",
     "ctx_switches", "interrupts", "soft_interrupts"]
)
assert header[7:] == [key for key in summary_order if key in header], \
    (header[7:], summary_order)
assert "energy" not in header and "power" not in header
assert "energy_joules" not in header and "power_mw" not in header
PY

python3 "$src_dir/scripts/plot_sum.py" "$tmp_dir/samples.csv" \
	--list-fields >/dev/null

# Common CPU output omits package aggregates and slowly changing configuration.
"$armstat_bin" --with-cpu -f csv -i "$sample_interval" -n 1 \
	>"$tmp_dir/live.csv"
python3 - "$tmp_dir/live.csv" "$tmp_dir/probe.json" <<'PY'
import csv
import json
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
with open(sys.argv[2], encoding="utf-8") as stream:
    probe = json.load(stream)
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}
header = rows[0]
assert {row[header.index("Scope")] for row in rows[1:]} == {"SUM", "CPU"}
assert {"cpu.package", "cpu.core", "cpu.node", "cpu.freq", "cpu.min",
        "cpu.max", "cpu.governor", "cpu.boost",
        "cpu.busy_percent"}.issubset(header)
assert "cpu.idle_percent" not in header and "cpu.iowait_percent" not in header
assert "cpu.temp" not in header
assert not any("_usage" in column or column.startswith("package.") for column in header)
assert "summary.mem_bw" not in header
assert "summary.idle_percent" not in header and "summary.ctx_switches" not in header
assert "summary.total_busy_percent" not in header
assert "summary.any_busy_min_percent" not in header
assert "summary.any_busy_max_percent" not in header
assert "cpu.irq" not in header
assert "summary.energy" not in header and "summary.power" not in header
assert {"summary.freq", "summary.busy_percent"}.issubset(header)
assert {f"summary.{key}" for key in available_power}.issubset(header), header
summary_order = (
    ["freq"] + [f"uncore0{uid}" for uid in range(4)] +
    ["busy_percent", "ipc"] + [f"power0{index}" for index in range(6)] +
    [f"temp{index}" for index in range(16)] +
    [f"lpi{index}" for index in range(8)]
)
summary_columns = [column for column in header if column.startswith("summary.")]
assert summary_columns == [
    f"summary.{key}" for key in summary_order
    if f"summary.{key}" in header
], summary_columns
assert {
    column[len("summary."):] for column in summary_columns
    if column.startswith("summary.power")
} == available_power, summary_columns
assert {
    column[len("summary."):] for column in summary_columns
    if column.startswith("summary.temp")
} == available_temp, summary_columns
assert (header.index("cpu.package") < header.index("cpu.core") <
        header.index("cpu.node") < header.index("cpu.freq") <
        header.index("cpu.min") < header.index("cpu.max") <
        header.index("cpu.governor") < header.index("cpu.boost") <
        header.index("cpu.busy_percent"))
assert header.index("summary.freq") < header.index("summary.busy_percent")
assert len({len(row) for row in rows}) == 1
PY

"$armstat_bin" -s all -f csv -i "$sample_interval" -n 1 \
	>"$tmp_dir/mixed.csv"
python3 - "$tmp_dir/mixed.csv" "$tmp_dir/probe.json" <<'PY'
import csv
import json
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
with open(sys.argv[2], encoding="utf-8") as stream:
    probe = json.load(stream)
available_power = {
    f"power{index:02d}"
    for index in range(len(probe["package_power"]["meters"]))
}
available_temp = {
    f"temp{sensor['slot']}" for sensor in probe["temperature"]["sensors"]
}
assert len(rows) > 3
header = rows[0]
assert header[:9] == [
    "schema_version", "interval", "duration_us", "timestamp", "timestamp_ns",
    "timestamp_iso", "Scope", "CPU", "Package",
]
assert len({len(row) for row in rows}) == 1
scopes = {row[6] for row in rows[1:]}
assert {"SUM", "PKG", "CPU"}.issubset(scopes), scopes
assert {"cpu.min", "cpu.max", "cpu.governor", "cpu.boost"}.issubset(header)
assert "summary.mem_bw" not in header
assert {"package.freq", "package.busy_percent", "package.idle_percent",
        "package.iowait_percent", "package.cpu_count"}.issubset(header)
assert {"summary.idle_percent", "summary.iowait_percent",
        "summary.ctx_switches", "summary.interrupts",
        "summary.soft_interrupts"}.issubset(header)
assert {"summary.total_busy_percent", "summary.any_busy_min_percent",
        "summary.any_busy_max_percent", "cpu.irq"}.issubset(header)
assert "summary.energy" not in header and "summary.power" not in header
summary_order = (
    ["freq"] + [f"uncore0{uid}" for uid in range(4)] +
    ["busy_percent", "ipc"] + [f"power0{index}" for index in range(6)] +
    [f"temp{index}" for index in range(16)] +
    [f"lpi{index}" for index in range(8)] +
    ["idle_percent", "iowait_percent", "total_busy_percent",
     "any_busy_min_percent", "any_busy_max_percent",
     "ctx_switches", "interrupts", "soft_interrupts"]
)
summary_columns = [column for column in header if column.startswith("summary.")]
assert summary_columns == [
    f"summary.{key}" for key in summary_order
    if f"summary.{key}" in header
], summary_columns
assert {
    column[len("summary."):] for column in summary_columns
    if column.startswith("summary.power")
} == available_power, summary_columns
assert {
    column[len("summary."):] for column in summary_columns
    if column.startswith("summary.temp")
} == available_temp, summary_columns
for row in rows[1:]:
    assert row[0] == "9"
    assert int(row[2]) > 0
    if row[6] == "SUM":
        assert row[7] == "" and row[8] == ""
    elif row[6] == "PKG":
        assert row[7] == "" and row[8] != ""
    elif row[6] == "CPU":
        assert row[7] != "" and row[8] == ""
PY

python3 "$src_dir/scripts/plot_cpu.py" "$tmp_dir/mixed.csv" \
	--list-fields >/dev/null

"$armstat_bin" -s pkg_freq_mhz -f csv -i "$sample_interval" -n 1 \
	>"$tmp_dir/package.csv"
python3 - "$tmp_dir/package.csv" <<'PY'
import csv
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
assert len(rows) > 1
assert rows[0][:8] == [
    "schema_version", "interval", "duration_us", "timestamp", "timestamp_ns",
    "timestamp_iso", "Package", "freq",
]
assert len({len(row) for row in rows}) == 1
assert all(row[0] == "9" and int(row[2]) > 0 and row[6] != ""
           for row in rows[1:])
PY

"$armstat_bin" -s pkg_id -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/package-identity.json"
python3 - "$tmp_dir/package-identity.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)

assert len(samples) == 1
packages = samples[0].get("packages")
assert isinstance(packages, list) and packages
assert all(set(package) == {"package"} and isinstance(package["package"], int)
           for package in packages)
PY

for signal_name in INT TERM HUP QUIT; do
	signal_json="$tmp_dir/signal_$signal_name.json"
	"$armstat_bin" -S -f json -i 5 -n 0 >"$signal_json" &
	child_pid=$!
	wait_for_sampling_ready "$child_pid"
	kill -"$signal_name" "$child_pid"
	wait "$child_pid"
	child_pid=
	python3 - "$signal_json" <<'PY'
import json
import sys

def reject_constant(value):
    raise ValueError(f"non-standard JSON constant: {value}")

with open(sys.argv[1], encoding="utf-8") as stream:
    assert json.load(stream, parse_constant=reject_constant) == []
PY
	done

for signal_name in INT TERM HUP QUIT; do
	partial_json="$tmp_dir/partial_$signal_name.json"
	partial_err="$tmp_dir/partial_$signal_name.stderr"
	"$armstat_bin" -S -f json -i 1 -n 3 >"$partial_json" 2>"$partial_err" &
	child_pid=$!
	wait_for_sampling_ready "$child_pid"
	wait_for_first_sample "$partial_json"
	kill -"$signal_name" "$child_pid"
	wait "$child_pid"
	child_pid=
	python3 - "$partial_json" "$partial_err" <<'PY'
import json
import sys

def reject_constant(value):
    raise ValueError(f"non-standard JSON constant: {value}")

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream, parse_constant=reject_constant)
assert 0 < len(samples) < 3, samples
with open(sys.argv[2], encoding="utf-8") as stream:
    diagnostics = stream.read()
assert f"after {len(samples)} of 3 requested intervals" in diagnostics, diagnostics
PY
done

for partial_format in ndjson csv; do
	partial_file="$tmp_dir/partial.$partial_format"
	partial_err="$tmp_dir/partial.$partial_format.stderr"
	"$armstat_bin" -S -f "$partial_format" -i 1 -n 3 \
		>"$partial_file" 2>"$partial_err" &
	child_pid=$!
	wait_for_sampling_ready "$child_pid"
	wait_for_first_sample "$partial_file"
	kill -TERM "$child_pid"
	wait "$child_pid"
	child_pid=
	python3 - "$partial_file" "$partial_err" "$partial_format" <<'PY'
import csv
import json
import sys

path, stderr_path, output_format = sys.argv[1:]
if output_format == "ndjson":
    with open(path, encoding="utf-8") as stream:
        records = [json.loads(line) for line in stream if line.strip()]
else:
    with open(path, newline="", encoding="utf-8") as stream:
        records = list(csv.DictReader(stream))
assert 0 < len(records) < 3, records
with open(stderr_path, encoding="utf-8") as stream:
    diagnostics = stream.read()
assert f"after {len(records)} of 3 requested intervals" in diagnostics, diagnostics
PY
done

# --require-complete turns an interrupted bounded capture into exit 1 while
# keeping the partial data valid and emitting structured completion state.
require_json="$tmp_dir/require-partial.json"
require_err="$tmp_dir/require-partial.stderr"
"$armstat_bin" --diagnostics=json --require-complete -S -f json -i 1 -n 3 \
	>"$require_json" 2>"$require_err" &
child_pid=$!
wait_for_sampling_ready "$child_pid"
wait_for_first_sample "$require_json"
kill -TERM "$child_pid"
if wait "$child_pid"; then
	echo "target-test --require-complete accepted a partial capture" >&2
	exit 1
else
	require_ec=$?
fi
child_pid=
test "$require_ec" -eq 1
python3 - "$require_json" "$require_err" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)
assert 0 < len(samples) < 3, samples
records = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8")
           if line.strip()]
assert any(record.get("level") == "error" and
           record.get("code") == "runtime.incomplete_capture"
           for record in records), records
assert any(record.get("level") == "info" and
           "interrupted by SIGTERM" in record.get("message", "")
           for record in records), records
result = records[-1]
assert result["level"] == "result"
assert result["status"] == "interrupted"
assert result["exit_code"] == 1 and result["mode"] == "interval"
assert result["requested_intervals"] == 3
assert result["emitted_intervals"] == len(samples)
assert result["complete"] is False
assert result["interrupted_by"] == "SIGTERM"
PY

python3 - "$armstat_bin" "$tmp_dir" <<'PY'
import json
import os
import signal
import subprocess
import sys
import time

binary, root = sys.argv[1:]

def ignore_signals(*signals):
    def setup():
        for sig in signals:
            signal.signal(sig, signal.SIG_IGN)
    return setup

def wait_ready(process):
    deadline = time.monotonic() + 10
    while process.poll() is None and time.monotonic() < deadline:
        try:
            fds = os.listdir(f"/proc/{process.pid}/fd")
        except FileNotFoundError:
            break
        ready = False
        for fd in fds:
            try:
                if os.readlink(f"/proc/{process.pid}/fd/{fd}") == "/proc/stat":
                    ready = True
                    break
            except OSError:
                pass
        if ready:
            break
        time.sleep(0.02)
    assert process.poll() is None, "armstat exited before signal test readiness"

def cleanup(process):
    if process.poll() is None:
        process.kill()
        process.wait(timeout=5)

def read_json(name):
    with open(os.path.join(root, name), encoding="utf-8") as stream:
        return json.load(stream)

def read_text(name):
    with open(os.path.join(root, name), encoding="utf-8") as stream:
        return stream.read()

with open(os.path.join(root, "hup-ignored.json"), "w",
          encoding="utf-8") as out, open(os.path.join(root, "hup-ignored.stderr"),
                                         "w", encoding="utf-8") as err:
    process = subprocess.Popen(
        [binary, "-S", "-f", "json", "-i", "2", "-n", "1"],
        stdout=out, stderr=err,
        preexec_fn=ignore_signals(signal.SIGHUP),
    )
    try:
        wait_ready(process)
        process.send_signal(signal.SIGHUP)
        status = process.wait(timeout=15)
    finally:
        cleanup(process)
assert status == 0, status
samples = read_json("hup-ignored.json")
assert len(samples) == 1, samples
diagnostics = read_text("hup-ignored.stderr")
assert "interrupted by" not in diagnostics, diagnostics

for name, sig in (("INT", signal.SIGINT), ("TERM", signal.SIGTERM),
                  ("QUIT", signal.SIGQUIT)):
    json_name = f"ignored-{name}.json"
    err_name = f"ignored-{name}.stderr"
    with open(os.path.join(root, json_name), "w",
              encoding="utf-8") as out, open(os.path.join(root, err_name),
                                             "w", encoding="utf-8") as err:
        process = subprocess.Popen(
            [binary, "-S", "-f", "json", "-i", "1", "-n", "0"],
            stdout=out, stderr=err, preexec_fn=ignore_signals(sig),
        )
        try:
            wait_ready(process)
            process.send_signal(sig)
            status = process.wait(timeout=15)
        finally:
            cleanup(process)
    assert status == 0, (name, status)
    assert read_json(json_name) == [], name
    diagnostics = read_text(err_name)
    assert "interrupted by" not in diagnostics, diagnostics
PY

if [ "$soak_iterations" -gt 0 ]; then
	set -- "$armstat_bin" -S -a -f json -i "$soak_interval" \
		-n "$soak_iterations"
	if [ "$require_pmu" -eq 1 ]; then
		set -- "$@" -I
	fi
	# Budget expected sources before starting armstat; never infer a ceiling
	# from the observed peak. Shared policies still need one current fd/CPU.
	python3 "$src_dir/tests/target_resources.py" prepare --parent "$$" \
		>"$tmp_dir/soak-resource-plan.json"
	"$@" >"$tmp_dir/soak.json" 2>"$tmp_dir/soak.stderr" &
	child_pid=$!
	set -- python3 "$src_dir/tests/target_resources.py" monitor \
		--pid "$child_pid" --plan "$tmp_dir/soak-resource-plan.json" \
		--max-rss-kib "$max_rss_kib" --sample-interval "$soak_interval"
	if [ "$max_open_fds_explicit" -eq 1 ]; then
		set -- "$@" --max-open-fds "$max_open_fds"
	fi
	"$@" &
	monitor_pid=$!
	if ! wait "$monitor_pid"; then
		monitor_pid=
		echo "target-test soak resource monitoring failed" >&2
		exit 1
	fi
	monitor_pid=
	if ! wait "$child_pid"; then
		child_pid=
		echo "target-test soak capture failed" >&2
		exit 1
	fi
	child_pid=
	diagnostic_lines=$(wc -l <"$tmp_dir/soak.stderr" | tr -d ' ')
	if [ "$diagnostic_lines" -gt "$max_diagnostic_lines" ]; then
		echo "target-test soak diagnostics exceeded limit: $diagnostic_lines > $max_diagnostic_lines" >&2
		sed -n '1,20p' "$tmp_dir/soak.stderr" >&2
		exit 1
	fi
	if [ "$diagnostic_lines" -gt 0 ]; then
		echo "target-test: soak emitted $diagnostic_lines bounded diagnostic line(s):" >&2
		sed -n '1,20p' "$tmp_dir/soak.stderr" >&2
	fi
	python3 - "$tmp_dir/soak.json" "$soak_iterations" \
		"$min_valid_percent" "$require_freq" "$require_pmu" \
		"$require_cpuidle" "$require_power" "$require_temp" \
		"$require_uncore" <<'PY'
import json
import math
import re
import sys

def reject_constant(value):
    raise ValueError(f"non-standard JSON constant: {value}")

def finite_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and
            math.isfinite(value))

def valid_busy_idle(summary):
    busy = summary.get("busy_percent")
    idle = summary.get("idle_percent")
    if not (finite_number(busy) and 0 <= busy <= 100):
        return False
    if idle is None:
        return True
    return (finite_number(idle) and 0 <= idle <= 100 and
            abs((busy + idle) - 100) <= 0.15)

path, expected_text, minimum_text = sys.argv[1:4]
(require_freq, require_pmu, require_cpuidle, require_power, require_temp,
 require_uncore) = (value == "1" for value in sys.argv[4:])
with open(path, encoding="utf-8") as stream:
    samples = json.load(stream, parse_constant=reject_constant)
expected = int(expected_text)
minimum_percent = int(minimum_text)
assert len(samples) == expected, (len(samples), expected)
assert all(sample.get("schema_version") == 9 for sample in samples)
assert [sample.get("interval") for sample in samples] == list(range(1, expected + 1))
assert all(isinstance(sample.get("duration_us"), int) and
           sample["duration_us"] > 0 for sample in samples)
assert all(sample["timestamp_ns"] // 1_000_000_000 == sample["timestamp"]
           for sample in samples)

summaries = [sample.get("summary", {}) for sample in samples]
for summary in summaries:
    assert "mem_bw" not in summary

def require_valid_ratio(name, predicate):
    valid = sum(bool(predicate(summary)) for summary in summaries)
    required = (len(summaries) * minimum_percent + 99) // 100
    assert valid >= required, \
        f"{name} valid samples {valid}/{len(summaries)}; need {required}"
    print(f"target-test: soak {name} valid {valid}/{len(summaries)}")

require_valid_ratio("Busy/Idle", valid_busy_idle)
if require_freq:
    require_valid_ratio(
        "Freq",
        lambda summary: finite_number(summary.get("freq")) and
        summary["freq"] > 0,
    )
if require_pmu:
    def valid_pmu(summary):
        pmu = summary.get("pmu")
        return (isinstance(pmu, dict) and
                isinstance(pmu.get("cycles"), int) and
                not isinstance(pmu.get("cycles"), bool) and
                isinstance(pmu.get("instructions"), int) and
                not isinstance(pmu.get("instructions"), bool) and
                finite_number(summary.get("ipc")))
    require_valid_ratio("PMU/IPC", valid_pmu)
if require_cpuidle:
    require_valid_ratio(
        "cpuidle",
        lambda summary: any(
            re.fullmatch(r"lpi[0-7]", key) and finite_number(value) and
            value >= 0
            for key, value in summary.items()
        ),
    )
if require_power:
    require_valid_ratio(
        "power",
        lambda summary: any(
            re.fullmatch(r"power0[0-5]", key) and finite_number(value) and
            value >= 0
            for key, value in summary.items()
        ),
    )
if require_temp:
    require_valid_ratio(
        "temperature",
        lambda summary: any(
            re.fullmatch(r"temp(?:[0-9]|1[0-5])", key) and finite_number(value)
            for key, value in summary.items()
        ),
    )
if require_uncore:
    require_valid_ratio(
        "uncore frequency",
        lambda summary: any(
            re.fullmatch(r"uncore0[0-3]", key) and finite_number(value) and
            value > 0
            for key, value in summary.items()
        ),
    )
PY
fi

# Structured diagnostics: JSON Lines on stderr, clean stdout, final result.
"$armstat_bin" --diagnostics=json --require-complete -P -S \
	-s ctx_switches -f json -i "$sample_interval" -n 1 \
	-o "$tmp_dir/ai-interval.json" >"$tmp_dir/ai-diagnostics.stdout" \
	2>"$tmp_dir/ai-diagnostics.jsonl"
test ! -s "$tmp_dir/ai-diagnostics.stdout"
python3 - "$tmp_dir/ai-interval.json" "$tmp_dir/ai-diagnostics.jsonl" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    sample, = json.load(stream)
assert sample["schema_version"] == 9
assert isinstance(sample["summary"].get("ctx_switches"), int)
records = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8")
           if line.strip()]
assert all(record["diagnostic_schema_version"] == 1 for record in records)
result = records[-1]
assert result["level"] == "result" and result["mode"] == "interval"
assert result["status"] == "ok" and result["exit_code"] == 0
assert result["requested_intervals"] == 1
assert result["emitted_intervals"] == 1
assert result["complete"] is True and result["interrupted_by"] is None
PY

# Evidence bundle: one command writes capture, sidecars, version, and manifest.
bundle_dir="$tmp_dir/evidence-bundle"
"$armstat_bin" --bundle "$bundle_dir" -P -S -s ctx_switches -f json \
	-i "$sample_interval" -n 1 >"$tmp_dir/bundle.stdout" \
	2>"$tmp_dir/bundle.stderr"
test ! -s "$tmp_dir/bundle.stdout"
for bundle_file in capture.json probe.json fields.json version.txt manifest.json; do
	test -s "$bundle_dir/$bundle_file"
done
grep -F 'armstat version' "$bundle_dir/version.txt" >/dev/null
python3 - "$bundle_dir" <<'PY'
import json
import os
import sys

root = sys.argv[1]
with open(os.path.join(root, "manifest.json"), encoding="utf-8") as stream:
    manifest = json.load(stream)
assert manifest["manifest_schema_version"] == 1
assert manifest["mode"] == "bundle"
assert manifest["status"] == "ok" and manifest["exit_code"] == 0
assert manifest["diagnostics"] == "text"
assert isinstance(manifest["armstat_version"], str) and manifest["armstat_version"]
assert isinstance(manifest["created_at_unix"], int)
assert isinstance(manifest["created_at_utc"], str)
assert "--bundle" in manifest["command"]
assert manifest["version_file"] == "version.txt"
assert manifest["probe"] == {
    "file": "probe.json", "schema_version": 2, "status": "ok"
}
assert manifest["fields"] == {
    "file": "fields.json", "list_schema_version": 2, "status": "ok"
}
capture = manifest["capture"]
assert capture == {
    "file": "capture.json",
    "format": "json",
    "schema_version": 9,
    "requested_intervals": 1,
    "emitted_intervals": 1,
    "complete": True,
    "interrupted_by": None,
}
with open(os.path.join(root, "capture.json"), encoding="utf-8") as stream:
    sample, = json.load(stream)
assert sample["schema_version"] == 9
assert isinstance(sample["summary"].get("ctx_switches"), int)
with open(os.path.join(root, "probe.json"), encoding="utf-8") as stream:
    assert json.load(stream)["probe_schema_version"] == 2
with open(os.path.join(root, "fields.json"), encoding="utf-8") as stream:
    assert json.load(stream)["list_schema_version"] == 2
PY

# Real MCP adapter smoke: list, bounded capture, and evidence bundle.
python3 - "$src_dir/scripts/armstat_mcp.py" "$armstat_abs" "$tmp_dir" \
	"$sample_interval" <<'PY'
import json
import os
import subprocess
import sys

script, binary, root, interval = sys.argv[1:]
process = subprocess.Popen(
    [sys.executable, script, "--armstat", binary],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    text=True,
)

def rpc(payload):
    process.stdin.write(json.dumps(payload) + "\n")
    process.stdin.flush()
    line = process.stdout.readline()
    assert line, "MCP server closed stdout unexpectedly"
    return json.loads(line)

try:
    init = rpc({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "target-test", "version": "1"},
        },
    })
    assert init["result"]["serverInfo"]["name"] == "armstat-mcp"
    process.stdin.write(json.dumps({
        "jsonrpc": "2.0", "method": "notifications/initialized",
    }) + "\n")
    process.stdin.flush()
    tools = rpc({
        "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {},
    })
    assert [tool["name"] for tool in tools["result"]["tools"]] == [
        "armstat_list", "armstat_probe", "armstat_capture", "armstat_bundle"
    ]

    listing = rpc({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "armstat_list", "arguments": {}},
    })["result"]
    assert listing["isError"] is False
    assert listing["structuredContent"]["list_schema_version"] == 2

    capture = rpc({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {
            "name": "armstat_capture",
            "arguments": {
                "iterations": 1,
                "interval": float(interval),
                "format": "json",
                "no_perf": True,
                "show": "ctx_switches",
                "timeout_seconds": 60,
            },
        },
    })["result"]
    assert capture["isError"] is False, capture
    captured = capture["structuredContent"]
    assert captured["complete"] is True
    assert captured["requested_intervals"] == 1
    assert captured["emitted_intervals"] == 1
    assert len(captured["records"]) == 1
    assert captured["records"][0]["schema_version"] == 9
    assert isinstance(captured["records"][0]["summary"]["ctx_switches"], int)

    bundle_dir = os.path.join(root, "mcp-bundle")
    bundle = rpc({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {
            "name": "armstat_bundle",
            "arguments": {
                "directory": bundle_dir,
                "iterations": 1,
                "interval": float(interval),
                "format": "json",
                "no_perf": True,
                "show": "ctx_switches",
                "timeout_seconds": 60,
            },
        },
    })["result"]
    assert bundle["isError"] is False, bundle
    bundled = bundle["structuredContent"]
    assert bundled["complete"] is True
    assert bundled["manifest"]["status"] == "ok"
    assert os.path.isfile(os.path.join(bundle_dir, "manifest.json"))
    assert "capture.json" in bundled["files"]
    assert "probe.json" in bundled["files"]
finally:
    process.stdin.close()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    stderr = process.stderr.read()
    if process.returncode not in (0, -15):
        raise AssertionError(f"MCP server exited {process.returncode}: {stderr}")
PY

echo "target-test: ARM64 Linux runtime checks passed"
