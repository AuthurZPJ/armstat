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
require_membw=${ARMSTAT_REQUIRE_MEMBW:-0}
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
require_boolean ARMSTAT_REQUIRE_MEMBW "$require_membw"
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
grep -F -- "-a/--all includes MemBW and package rows; default, -S, and --with-cpu omit MemBW." "$tmp_dir/help.txt" >/dev/null
grep -F -- "Narrow terminal: -S -s freq" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Short options are case-sensitive" "$tmp_dir/help.txt" >/dev/null
grep -F -- "'-' and '_' are interchangeable" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Migration: --all is now the full view (-a) and --with-cpu is the common CPU view;" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Column groups (aliases):" "$tmp_dir/help.txt" >/dev/null
grep -F -- "sysstat, irq" "$tmp_dir/help.txt" >/dev/null
"$armstat_bin" --all --with_cpu --Summary --Joules --no_headers \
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
              "Runtime[ns]", "memory_read[bytes]", "package_power[mW]",
              "temperature_policy:"):
    assert label in raw.stdout, (label, raw.stdout)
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
mem_bw_supported=$(probe_value mem_bw_supported)
mem_bw_candidates=$(probe_value mem_bw_candidates)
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
assert any(re.fullmatch(r"temp[0-3]", key) for key in summary), summary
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
case $package_power_candidates:$mem_bw_candidates in
*[!0-9:]*|:*|*:)
	echo "target-test could not parse sensor candidate counts" >&2
	exit 1
	;;
esac
case $pmu_cycles:$mem_bw_supported:$uncore_freq_supported in
yes:yes:yes|yes:yes:no|yes:no:yes|yes:no:no|no:yes:yes|no:yes:no|no:no:yes|no:no:no)
	;;
*)
	echo "target-test could not parse probe capability flags" >&2
	exit 1
	;;
	esac
if [ "$package_power_candidates" -ne 1 ]; then
	test "$package_power_mw" = unavailable
	test -z "$(probe_value package_power_source)"
fi
if [ "$package_power_candidates" -gt 1 ]; then
	grep -F 'package_power_note: ambiguous; expected exactly one' \
		"$tmp_dir/probe.txt" >/dev/null
fi
if [ "$mem_bw_candidates" -eq 1 ]; then
	test "$mem_bw_supported" = yes
else
	test "$mem_bw_supported" = no
	test -z "$(probe_value mem_bw_source)"
fi
if [ "$mem_bw_candidates" -gt 1 ]; then
	grep -F 'mem_bw_note: ambiguous; expected exactly one' \
		"$tmp_dir/probe.txt" >/dev/null
fi
if [ "$pmu_cycles" = no ]; then
	grep -F 'pmu_note: unavailable; check perf permissions, kernel PMU support' \
		"$tmp_dir/probe.txt" >/dev/null
fi

"$armstat_bin" --probe -f json -o "$tmp_dir/probe.json"
python3 - "$tmp_dir/probe.json" "$online_cpus" "$tracked_cpus" \
	"$idle_states" "$temp_sensors" \
	"$package_power_candidates" "$mem_bw_candidates" \
	"$uncore_freq_supported" "$pmu_cycles" "$cpufreq_cpu" \
	"$cpufreq_driver" "$freq_source" <<'PY'
import json
import sys

path, online, tracked, idle_states, temp_sensors = sys.argv[1:6]
power_candidates, mem_bw_candidates, uncore_supported, pmu_cycles = sys.argv[6:10]
text_cpufreq_cpu, text_cpufreq_driver, text_freq_source = sys.argv[10:13]
with open(path, encoding="utf-8") as stream:
    probe = json.load(stream)

assert probe["probe_schema_version"] == 2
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
temperature_sensors = temperature["sensors"]
assert len(temperature_sensors) == int(temp_sensors)
assert len({sensor["slot"] for sensor in temperature_sensors}) == len(temperature_sensors)
for sensor in temperature_sensors:
    assert isinstance(sensor["slot"], int) and sensor["slot"] >= 0
    assert isinstance(sensor["label"], str) and sensor["label"]
    assert isinstance(sensor["path"], str) and sensor["path"]
    assert sensor["source"] in ("thermal_zone", "hwmon")
    assert sensor["value_mc"] is None or isinstance(sensor["value_mc"], int)
    assert "numa_node" not in sensor
assert probe["package_power"]["candidate_count"] == int(power_candidates)
assert probe["memory_bandwidth"]["candidate_count"] == int(mem_bw_candidates)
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
for key in ("uncore_frequency", "package_power", "memory_bandwidth"):
    count = probe[key]["candidate_count"]
    candidates = probe[key]["candidates"]
    assert isinstance(count, int)
    assert len(candidates) <= count
    assert all(isinstance(path, str) and path for path in candidates)
    if 0 < count <= 16:
        assert len(candidates) == count
if probe["uncore_frequency"]["supported"] and probe["uncore_frequency"]["candidate_count"] == 1:
    assert probe["uncore_frequency"]["device"] == probe["uncore_frequency"]["candidates"][0]
if probe["package_power"]["available"] and probe["package_power"]["candidate_count"] == 1:
    assert probe["package_power"]["source"] == probe["package_power"]["candidates"][0]
if probe["memory_bandwidth"]["supported"] and probe["memory_bandwidth"]["candidate_count"] == 1:
    assert probe["memory_bandwidth"]["source"] == probe["memory_bandwidth"]["candidates"][0]
PY

python3 - "$armstat_bin" "$tmp_dir/probe.json" "$sample_interval" <<'PY'
import json
import subprocess
import sys

binary, probe_path, interval = sys.argv[1:]
with open(probe_path, encoding="utf-8") as stream:
    sensors = json.load(stream)["temperature"]["sensors"]
if sensors:
    raw = sensors[0]["label"].encode("utf-8")
    if all(0x20 <= byte < 0x7f for byte in raw):
        expected = "".join(
            "_" if byte in (0x09, 0x20) or byte < 0x20 or byte == 0x7f
            else chr(byte)
            for byte in raw
        )[:31]
        result = subprocess.run(
            [binary, "-S", "-s", "temp", "-i", interval, "-n", "1"],
            capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr
        header = next(line for line in result.stdout.splitlines()
                      if line.startswith("Timestamp"))
        assert expected in header, (expected, header)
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
assert "cpu" in groups and "all" in groups
assert groups["package"]["aliases"] == ["pkg", "package"]
assert groups["pmu"]["opt_in"] is True
assert groups["pmu"]["included_in_all"] is False
assert groups["membw"]["included_in_all"] is True
assert groups["membw"]["opt_in"] is False
assert groups["all"]["included_in_all"] is False
assert groups["all"]["enables_cpu_rows"] is False
for name in ("cpu", "core", "numa", "freq", "freq-config", "idle",
             "idle-usage", "pmu", "sysstat", "ipc"):
    assert groups[name]["enables_cpu_rows"] is True, name
for name in ("package", "power", "temp", "membw", "energy", "all"):
    assert groups[name]["enables_cpu_rows"] is False, name
assert groups["sysstat"]["aliases"] == ["sysstat", "irq"]
assert "CPU IRQ" in groups["sysstat"]["description"]
assert "cpu_irq" in groups["sysstat"]["description"]
fields = {field["id"]: field for field in data["fields"]}
assert len(data["fields"]) == 62
assert sum(1 for field in data["fields"] if field["common"]) == 35
assert sum(1 for field in data["fields"] if field["scope"] == "summary") == 27
assert sum(1 for field in data["fields"] if field["scope"] == "cpu") == 29
assert sum(1 for field in data["fields"] if field["scope"] == "package") == 6
assert fields["summary_freq_mhz"]["scope"] == "summary"
assert fields["summary_freq_mhz"]["json_path"] == "summary.freq"
assert fields["summary_freq_mhz"]["description"]
assert fields["temp_vdie0"]["groups"] == ["temp"]
assert fields["temp_vdie0"]["json_path"] == "summary.temp0"
assert "cpu_temp_c" not in fields
assert fields["summary_freq_mhz"]["common"] is True
assert fields["temp_vdie0"]["common"] is True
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
assert fields["mem_bw"]["scope"] == "summary"
assert fields["mem_bw"]["groups"] == ["membw"]
assert fields["mem_bw"]["common"] is False
field_ids = [field["id"] for field in data["fields"]]
assert field_ids.index("pkg_busy_percent") < field_ids.index("pkg_idle_percent")
assert (field_ids.index("summary_freq_mhz") < field_ids.index("busy_percent") <
        field_ids.index("ipc") < field_ids.index("power_mw"))
assert field_ids.index("temp_vdie3") < field_ids.index("sum_idle_state0")
assert (field_ids.index("cpu_busy_percent") < field_ids.index("cpu_ipc") <
        field_ids.index("idle_state0"))
assert field_ids.index("idle_state0") < field_ids.index("idle_state_usage0")
assert field_ids.index("iowait_percent") < field_ids.index("total_busy_percent")
assert field_ids.index("total_busy_percent") < field_ids.index("any_busy_min_percent")
assert field_ids.index("any_busy_min_percent") < field_ids.index("any_busy_max_percent")
assert field_ids.index("any_busy_max_percent") < field_ids.index("energy_joules")
assert field_ids.index("cpu_iowait_percent") < field_ids.index("cpu_irq")
assert field_ids[-1] == "cpu_irq"
pmu_events = {event["name"]: event for event in data["pmu_events"]}
assert "cycles" in pmu_events
assert pmu_events["cycles"]["unit"] == "count/interval"
assert "not bytes" in pmu_events["mem-read"]["description"]
assert len(data["notes"]) == 9
notes_text = "\n".join(data["notes"])
for keyword in ("declarative", "-H/--hide", "-H all", "MemBW", "--with-cpu", "common"):
    assert keyword in notes_text, keyword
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
if [ "$require_power" -eq 1 ] && [ "$package_power_mw" = unavailable ]; then
	echo "target-test requires package power, but --probe reported unavailable" >&2
	exit 1
fi
if [ "$require_power" -eq 1 ]; then
	package_power_source=$(probe_value package_power_source)
	case $package_power_source in
	/*)
		;;
	*)
		echo "target-test requires an identified package power source" >&2
		exit 1
		;;
	esac
fi
if [ "$require_temp" -eq 1 ] && [ "$temp_sensors" -eq 0 ]; then
	echo "target-test requires temperature sensors, but --probe reported none" >&2
	exit 1
fi
if [ "$require_membw" -eq 1 ]; then
	require_probe_yes "memory bandwidth" "$mem_bw_supported"
	mem_bw_source=$(probe_value mem_bw_source)
	case $mem_bw_source in
	/*)
		;;
	*)
		echo "target-test requires an identified memory bandwidth source" >&2
		exit 1
		;;
	esac
fi
if [ "$require_uncore" -eq 1 ]; then
	require_probe_yes "uncore frequency" "$uncore_freq_supported"
	uncore_freq_mhz=$(probe_value uncore_freq_mhz)
	if ! awk -v value="$uncore_freq_mhz" \
		'BEGIN { exit value !~ /^[0-9]+([.][0-9]+)?$/ }'; then
		echo "target-test requires a readable uncore frequency" >&2
		exit 1
	fi
fi

if "$armstat_bin" --probe -o /dev/full 2>"$tmp_dir/probe-full.stderr"; then
	echo "target-test --probe ignored an output write failure" >&2
	exit 1
fi
grep -F 'failed to finalize output' "$tmp_dir/probe-full.stderr" >/dev/null

"$armstat_bin" -f json -i "$sample_interval" -n 1 \
	>"$tmp_dir/default.json" 2>"$tmp_dir/default.stderr"
python3 - "$tmp_dir/default.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)

assert len(samples) == 1
sample = samples[0]
assert sample.get("schema_version") == 9
assert isinstance(sample.get("summary"), dict)
assert "pmu" not in sample["summary"]
assert "mem_bw" not in sample["summary"]
assert "packages" not in sample
assert "cpus" not in sample
summary = sample["summary"]
assert {"freq", "busy_percent", "power"}.issubset(summary)
assert "idle_percent" not in summary and "iowait_percent" not in summary
assert "ctx_switches" not in summary and "energy" not in summary
assert "total_busy_percent" not in summary
assert "any_busy_min_percent" not in summary
assert "any_busy_max_percent" not in summary
summary_keys = list(summary)
assert (summary_keys.index("freq") < summary_keys.index("busy_percent") <
        summary_keys.index("power"))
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
python3 - "$tmp_dir/default.csv" <<'PY'
import csv
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))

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
assert header.index("freq") < header.index("busy_percent") < header.index("power")
assert "idle_percent" not in header and "iowait_percent" not in header
assert "ctx_switches" not in header and "energy" not in header
assert "total_busy_percent" not in header
assert "any_busy_min_percent" not in header
assert "any_busy_max_percent" not in header
assert rows[1][0] == "9" and rows[1][6] == "SUM"
assert len(rows[0]) == len(rows[1])
PY

python3 "$src_dir/scripts/plot_sum.py" "$tmp_dir/default.csv" \
	--list-fields >/dev/null

# Rare bandwidth sources remain selectable without starting unrelated PMU.
for selection in membw mem mem_bw; do
	"$armstat_bin" -s "$selection" -f json -i "$sample_interval" -n 1 \
		>"$tmp_dir/explicit-$selection.json" \
		2>"$tmp_dir/explicit-$selection.stderr"
	python3 - "$tmp_dir/explicit-$selection.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    sample, = json.load(stream)
assert set(sample["summary"]) == {"mem_bw"}
assert "cpus" not in sample and "packages" not in sample
PY
	if grep -E 'perf_event_open|PMU init failed' \
		"$tmp_dir/explicit-$selection.stderr" >/dev/null; then
		echo "target-test bandwidth-only view attempted PMU initialization" >&2
		exit 1
	fi
done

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
            "temp_sensors", "mem_bw_supported",
            "uncore_freq_supported", "cpufreq_cpu", "freq_source"]:
    assert hidden[key] == full[key], (key, full.get(key), hidden.get(key))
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
	"$require_freq" <<'PY'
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

path, expected_text, tracked_text, require_freq_text = sys.argv[1:]
with open(path, encoding="utf-8") as stream:
    samples = json.load(stream, parse_constant=reject_constant)
expected = int(expected_text)
tracked = int(tracked_text)
require_freq = require_freq_text == "1"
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
    assert "total_busy_percent" not in summary
    assert "any_busy_min_percent" not in summary
    assert "any_busy_max_percent" not in summary
    if "freq" in summary and "busy_percent" in summary and "power" in summary:
        keys = list(summary)
        assert keys.index("freq") < keys.index("busy_percent") < keys.index("power")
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

# -a/--all/-s all select every registered field and package rows, including
# MemBW; -S keeps the full summary-only surface and suppresses rows.
python3 - "$armstat_bin" "$tmp_dir" "$sample_interval" <<'PY'
import json
import subprocess
import sys

binary, root, interval = sys.argv[1:]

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
    assert {
        "mem_bw", "idle_percent", "iowait_percent", "total_busy_percent",
        "any_busy_min_percent", "any_busy_max_percent", "energy",
        "ctx_switches", "interrupts", "soft_interrupts",
    }.issubset(summary), (name, sorted(summary))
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
    assert {
        "freq", "busy_percent", "power", "idle_percent",
        "iowait_percent", "total_busy_percent", "any_busy_min_percent",
        "any_busy_max_percent", "energy", "mem_bw", "ctx_switches",
        "interrupts", "soft_interrupts",
    }.issubset(summary), (name, sorted(summary))
    assert "cpus" not in sample and "packages" not in sample

assert set(summary_views["sa"]["summary"]) == set(summary_views["ssall"]["summary"])

# --with-cpu adds only common CPU fields/rows: default also keeps common SUM,
# an explicit -s adds no common SUM, and -S suppresses the CPU rows.
common_cpu = run(["-P", "--with-cpu"])
common_summary = common_cpu["summary"]
assert {"freq", "busy_percent", "power"}.issubset(common_summary)
assert {"idle_percent", "mem_bw", "energy", "ctx_switches",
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

# -H all is final subtraction regardless of -J/-I/-p/-a/-s/-S order and
# structural empty selections fail before touching an existing output file.
existing = root / "declarative-existing.json"
existing.write_text("previous-valid-export\n", encoding="utf-8")
empty_cases = [
    ["-H", "all"],
    ["-H", "all", "-J"],
    ["-J", "-H", "all"],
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
assert {"mem_bw", "idle_percent", "ctx_switches"}.issubset(without_cpu["summary"])
assert without_cpu.get("packages")
assert "cpus" not in without_cpu

without_pkg = sample(["-P", "-a", "-H", "pkg"])
assert {"mem_bw", "idle_percent", "ctx_switches"}.issubset(without_pkg["summary"])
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
assert any(field["id"] == "temp_vdie0" and field["groups"] == ["temp"]
           for field in listing["fields"])
assert not any(field["id"] == "cpu_temp_c" for field in listing["fields"])
PY
"$armstat_bin" --list --out "$tmp_dir/list-option-output.txt"
grep -F 'Exact fields (* = default common; stable ID' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F 'groups):' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F 'groups=temp' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '* marks default/common fields (same as JSON "common": true).' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '-a/--all and -s all select all registered fields and package rows, including MemBW; raw PMU stays explicit (-p/-I or -s pmu).' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- 'Groups that select CPU rows' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- 'pmu, sysstat, ipc' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '-S suppresses CPU/package rows and keeps summary-only fields.' "$tmp_dir/list-option-output.txt" >/dev/null
grep -F -- '-s irq is the sysstat group alias (summary sysstat + CPU IRQ); use -s cpu_irq for the CPU IRQ field alone.' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^  \* summary_freq_mhz ' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^    total_busy_percent ' "$tmp_dir/list-option-output.txt" >/dev/null
grep -E '^    cpu_irq ' "$tmp_dir/list-option-output.txt" >/dev/null
python3 - "$tmp_dir/list-option-output.txt" <<'PY'
from pathlib import Path
import sys

rows = [
    line for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
    if " groups=" in line
]
assert len(rows) >= 62, len(rows)
assert sum(1 for line in rows if line.startswith("  * ")) == 35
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
python3 - "$tmp_dir/mixed.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    samples = json.load(stream)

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
for key in ("idle_percent", "iowait_percent", "total_busy_percent",
            "any_busy_min_percent", "any_busy_max_percent", "energy",
            "mem_bw", "ctx_switches", "interrupts", "soft_interrupts"):
    assert key in summary, key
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
	[ "$require_temp" -eq 1 ] || [ "$require_membw" -eq 1 ] || \
	[ "$require_uncore" -eq 1 ]; then
	"$armstat_bin" -S -s idle,power,temp,membw,uncore_freq -f json \
		-i "$sample_interval" -n "$sample_count" \
		>"$tmp_dir/required-telemetry.json"
	python3 - "$tmp_dir/required-telemetry.json" "$require_cpuidle" \
		"$require_power" "$require_temp" "$require_membw" \
		"$require_uncore" <<'PY'
import json
import math
import re
import sys

path = sys.argv[1]
require_idle, require_power, require_temp, require_membw, require_uncore = (
    value == "1" for value in sys.argv[2:]
)

with open(path, encoding="utf-8") as stream:
    summaries = [sample.get("summary", {}) for sample in json.load(stream)]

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
    require_any("package power", [summary.get("power") for summary in summaries],
                lambda value: value >= 0)
if require_temp:
    temp_values = [value for summary in summaries
                   for key, value in summary.items()
                   if re.fullmatch(r"temp[0-3]", key)]
    require_any("temperature", temp_values)
if require_membw:
    require_any("memory bandwidth",
                [summary.get("mem_bw") for summary in summaries],
                lambda value: value >= 0)
if require_uncore:
    require_any("uncore frequency",
                [summary.get("uncore_freq") for summary in summaries],
                lambda value: value > 0)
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
python3 - "$tmp_dir/samples.csv" "$sample_count" <<'PY'
import csv
import sys

path, expected_text = sys.argv[1:]
with open(path, newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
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
assert {"freq", "busy_percent", "power"}.issubset(header)
assert {"idle_percent", "iowait_percent", "ctx_switches", "interrupts",
        "soft_interrupts", "energy", "mem_bw", "total_busy_percent",
        "any_busy_min_percent", "any_busy_max_percent"}.issubset(header), header
assert "CPU" not in header and "Package" not in header
assert not any(column.startswith(("cpu.", "package.", "summary."))
               for column in header)
assert header.index("freq") < header.index("busy_percent") < header.index("power")
PY

python3 "$src_dir/scripts/plot_sum.py" "$tmp_dir/samples.csv" \
	--list-fields >/dev/null

# Common CPU output omits package aggregates and slowly changing configuration.
"$armstat_bin" --with-cpu -f csv -i "$sample_interval" -n 1 \
	>"$tmp_dir/live.csv"
python3 - "$tmp_dir/live.csv" <<'PY'
import csv
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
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
assert {"summary.freq", "summary.busy_percent", "summary.power"}.issubset(header)
assert (header.index("cpu.package") < header.index("cpu.core") <
        header.index("cpu.node") < header.index("cpu.freq") <
        header.index("cpu.min") < header.index("cpu.max") <
        header.index("cpu.governor") < header.index("cpu.boost") <
        header.index("cpu.busy_percent"))
assert (header.index("summary.freq") < header.index("summary.busy_percent") <
        header.index("summary.power"))
assert len({len(row) for row in rows}) == 1
PY

"$armstat_bin" -s all -f csv -i "$sample_interval" -n 1 \
	>"$tmp_dir/mixed.csv"
python3 - "$tmp_dir/mixed.csv" <<'PY'
import csv
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as stream:
    rows = list(csv.reader(stream))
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
assert "summary.mem_bw" in header
assert {"package.freq", "package.busy_percent", "package.idle_percent",
        "package.iowait_percent", "package.cpu_count"}.issubset(header)
assert {"summary.idle_percent", "summary.iowait_percent",
        "summary.ctx_switches", "summary.interrupts",
        "summary.soft_interrupts"}.issubset(header)
assert {"summary.total_busy_percent", "summary.any_busy_min_percent",
        "summary.any_busy_max_percent", "cpu.irq"}.issubset(header)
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
		"$require_membw" "$require_uncore" <<'PY'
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
 require_membw, require_uncore) = (value == "1" for value in sys.argv[4:])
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
        lambda summary: finite_number(summary.get("power")) and
        summary["power"] >= 0,
    )
if require_temp:
    require_valid_ratio(
        "temperature",
        lambda summary: any(
            re.fullmatch(r"temp[0-3]", key) and finite_number(value)
            for key, value in summary.items()
        ),
    )
if require_membw:
    require_valid_ratio(
        "memory bandwidth",
        lambda summary: finite_number(summary.get("mem_bw")) and
        summary["mem_bw"] >= 0,
    )
if require_uncore:
    require_valid_ratio(
        "uncore frequency",
        lambda summary: finite_number(summary.get("uncore_freq")) and
        summary["uncore_freq"] > 0,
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
