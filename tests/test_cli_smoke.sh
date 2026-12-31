#!/bin/sh
# SPDX-License-Identifier: GPL-2.0

set -eu

src_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
armstat_bin=${ARMSTAT_BIN:-./armstat}
case $armstat_bin in
/*)
	;;
*)
	armstat_bin=$(CDPATH= cd -- "$(dirname -- "$armstat_bin")" && pwd)/$(basename -- "$armstat_bin")
	;;
esac
tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/armstat-cli.XXXXXX")

cleanup()
{
	rm -rf "$tmp_dir"
}
trap cleanup EXIT HUP INT TERM

"$armstat_bin" --help >"$tmp_dir/help.txt"
"$armstat_bin" -h >/dev/null
grep -F -- "--num_iterations <count>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--header_iterations <count>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--Summary" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--Joules" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--out <file>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "'-' writes stdout" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--Dump" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--no-perf" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--quiet-all" "$tmp_dir/help.txt" >/dev/null
grep -F -- "0 = unlimited" "$tmp_dir/help.txt" >/dev/null
grep -F -- "default: 0 = unlimited" "$tmp_dir/help.txt" >/dev/null
grep -F -- "text, json, ndjson, csv" "$tmp_dir/help.txt" >/dev/null
grep -F -- "With -f json/ndjson/csv, use -o FILE" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--probe cannot be combined" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--list is static metadata" "$tmp_dir/help.txt" >/dev/null
"$armstat_bin" -f json -l >"$tmp_dir/list.json" 2>"$tmp_dir/list-json.stderr"
test ! -s "$tmp_dir/list-json.stderr"
python3 - "$tmp_dir/list.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    data = json.load(stream)
assert data["list_schema_version"] == 1
assert "cpu" in data["groups"] and "all" in data["groups"]
fields = {field["id"]: field for field in data["fields"]}
assert fields["summary_freq_mhz"]["scope"] == "summary"
assert fields["summary_freq_mhz"]["unit"] == "MHz"
assert fields["temp_vdie0"]["scope"] == "summary"
assert fields["temp_vdie0"]["groups"] == ["temp"]
assert "cpu_temp_c" not in fields
assert "cycles" in data["pmu_events"]
PY
"$armstat_bin" -l >"$tmp_dir/list.txt" 2>"$tmp_dir/list.stderr"
test ! -s "$tmp_dir/list.stderr"
grep -F -- "Exact fields (stable ID" "$tmp_dir/list.txt" >/dev/null
grep -F -- "summary_freq_mhz" "$tmp_dir/list.txt" >/dev/null
grep -F -- "temp_vdie0" "$tmp_dir/list.txt" >/dev/null
if grep -F -- "cpu_temp_c" "$tmp_dir/list.txt" >/dev/null; then
	echo "list text unexpectedly exposed cpu_temp_c" >&2
	exit 1
fi
grep -F -- "unit=MHz" "$tmp_dir/list.txt" >/dev/null
grep -F -- "unit=MiB/s" "$tmp_dir/list.txt" >/dev/null
grep -F -- "type=boolean" "$tmp_dir/list.txt" >/dev/null
grep -F -- "groups):" "$tmp_dir/list.txt" >/dev/null
for group in package core numa freq idle power temp ipc membw sysstat energy; do
	grep -F -- "groups=$group" "$tmp_dir/list.txt" >/dev/null
done
python3 - "$tmp_dir/list.txt" <<'PY'
from pathlib import Path
import sys

rows = [
    line for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
    if " groups=" in line
]
assert len(rows) >= 58, len(rows)
positions = {line.index(" groups=") for line in rows}
assert len(positions) == 1, sorted(positions)
PY
mkdir "$tmp_dir/dash-cwd"
(
	cd "$tmp_dir/dash-cwd"
	"$armstat_bin" -l -o - >"$tmp_dir/list-dash.txt" 2>"$tmp_dir/list-dash.stderr"
)
test ! -s "$tmp_dir/list-dash.stderr"
grep -F -- "Exact fields (stable ID" "$tmp_dir/list-dash.txt" >/dev/null
test ! -e "$tmp_dir/dash-cwd/-"
"$armstat_bin" -f json -l -o - >"$tmp_dir/list-dash.json" \
	2>"$tmp_dir/list-dash-json.stderr"
test ! -s "$tmp_dir/list-dash-json.stderr"
python3 - "$tmp_dir/list-dash.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    data = json.load(stream)
assert data["list_schema_version"] == 1
assert any(field["id"] == "temp_vdie0" and field["groups"] == ["temp"]
           for field in data["fields"])
assert not any(field["id"] == "cpu_temp_c" for field in data["fields"])
PY
test ! -e "$tmp_dir/dash-cwd/-"
"$armstat_bin" -v >"$tmp_dir/version.txt"
grep -Fx "armstat version $(sed -n '1p' "$src_dir/VERSION")" \
	"$tmp_dir/version.txt" >/dev/null

expect_cli_error()
{
	if "$armstat_bin" "$@" >"$tmp_dir/cli.stdout" 2>"$tmp_dir/cli.stderr"; then
		echo "invalid CLI unexpectedly succeeded: $*" >&2
		exit 1
	else
		cli_ec=$?
	fi
	test "$cli_ec" -eq 1
}

# Canonical long options parse before the platform-independent list exit.
"$armstat_bin" --num_iterations 0 --header_iterations 0 --Summary --Joules \
	--out "$tmp_dir/list-option.out" --no-perf -l >"$tmp_dir/canonical.txt" \
	2>"$tmp_dir/canonical.stderr"
test ! -s "$tmp_dir/canonical.stderr"
test ! -s "$tmp_dir/canonical.txt"
test -s "$tmp_dir/list-option.out"
grep -F -- "summary_freq_mhz" "$tmp_dir/list-option.out" >/dev/null
for removed in --num-iterations --header-iterations --output --export -O; do
	expect_cli_error "$removed" 1
done
for removed in --summary --joules --dump; do
	expect_cli_error "$removed"
done
expect_cli_error -P -I
grep -F -- "--no-perf cannot be combined" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -I -P
expect_cli_error -D -f json
grep -F -- "--Dump requires text" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -D -f ndjson
grep -F -- "--Dump requires text" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --
grep -F -- "-- requires a command" "$tmp_dir/cli.stderr" >/dev/null
if (cd "$tmp_dir/dash-cwd" && "$armstat_bin" -o - -- true \
	>"$tmp_dir/dash-command.stdout" 2>"$tmp_dir/dash-command.stderr"); then
	echo "command mode with -o - unexpectedly succeeded" >&2
	exit 1
else
	dash_command_ec=$?
fi
test "$dash_command_ec" -eq 1
test ! -s "$tmp_dir/dash-command.stdout"
grep -F -- "command mode cannot use '-o -'" "$tmp_dir/dash-command.stderr" >/dev/null
grep -F -- "Next: omit -o" "$tmp_dir/dash-command.stderr" >/dev/null
test ! -e "$tmp_dir/dash-cwd/-"
for stdout_alias in /dev/stdout /dev/fd/1; do
	if [ ! -e "$stdout_alias" ]; then
		continue
	fi
	if (cd "$tmp_dir/dash-cwd" && "$armstat_bin" -o "$stdout_alias" -- true \
		>"$tmp_dir/dash-alias.stdout" 2>"$tmp_dir/dash-alias.stderr"); then
		echo "command mode with stdout alias $stdout_alias unexpectedly succeeded" >&2
		exit 1
	else
		alias_ec=$?
	fi
	test "$alias_ec" -eq 1
	test ! -s "$tmp_dir/dash-alias.stdout"
	grep -F -- "resolves to stdout" "$tmp_dir/dash-alias.stderr" >/dev/null
	grep -F -- "Next: omit -o" "$tmp_dir/dash-alias.stderr" >/dev/null
done
test ! -e "$tmp_dir/dash-cwd/-"
if ln -sf /dev/stdout "$tmp_dir/dash-cwd/stdout-link" 2>/dev/null; then
	if (cd "$tmp_dir/dash-cwd" && \
		"$armstat_bin" -o "$tmp_dir/dash-cwd/stdout-link" -- true \
		>"$tmp_dir/dash-symlink.stdout" 2>"$tmp_dir/dash-symlink.stderr"); then
		echo "command mode with a stdout symlink unexpectedly succeeded" >&2
		exit 1
	else
		symlink_ec=$?
	fi
	test "$symlink_ec" -eq 1
	test ! -s "$tmp_dir/dash-symlink.stdout"
	grep -F -- "resolves to stdout" "$tmp_dir/dash-symlink.stderr" >/dev/null
fi
test ! -e "$tmp_dir/dash-cwd/-"
expect_cli_error true -n 1
grep -F -- "Use -- before a command" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -i 1 -- true
grep -F -- "command mode cannot be combined" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --probe -l
grep -F -- "--probe cannot be combined with --list" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --probe -n 1
grep -F -- "--probe cannot be combined with -i, -n, -N, or -J" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --probe -J
grep -F -- "--probe cannot be combined with -i, -n, -N, or -J" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --probe -f csv
grep -F -- "--probe supports only text or json output" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -f ndjson -l
grep -F -- "--list supports only text or json output" "$tmp_dir/cli.stderr" >/dev/null
test ! -s "$tmp_dir/cli.stdout"

if "$armstat_bin" --definitely-not-an-armstat-option >"$tmp_dir/bad-option.stdout" \
	2>"$tmp_dir/bad-option.stderr"; then
	echo "unknown option unexpectedly succeeded" >&2
	exit 1
fi
test ! -s "$tmp_dir/bad-option.stdout"
grep -F -- "unrecognized option" "$tmp_dir/bad-option.stderr" >/dev/null

if "$armstat_bin" -i not-a-number >/dev/null 2>&1; then
	echo "invalid interval unexpectedly succeeded" >&2
	exit 1
fi

if "$armstat_bin" -i 0 >/dev/null 2>&1; then
	echo "zero interval unexpectedly succeeded" >&2
	exit 1
fi

if "$armstat_bin" -n -1 >/dev/null 2>&1; then
	echo "negative iteration count unexpectedly succeeded" >&2
	exit 1
fi

if "$armstat_bin" -N not-a-number >/dev/null 2>&1; then
	echo "invalid header interval unexpectedly succeeded" >&2
	exit 1
fi

if "$armstat_bin" -N -1 >/dev/null 2>&1; then
	echo "negative header interval unexpectedly succeeded" >&2
	exit 1
fi

if "$armstat_bin" -f xml >/dev/null 2>&1; then
	echo "unknown output format unexpectedly succeeded" >&2
	exit 1
fi

if "$armstat_bin" -s not-a-real-field >"$tmp_dir/unknown-field.stdout" \
	2>"$tmp_dir/unknown-field.stderr"; then
	echo "unknown field unexpectedly succeeded" >&2
	exit 1
fi
test ! -s "$tmp_dir/unknown-field.stdout"
grep -F -- "unknown column group/field 'not-a-real-field'" \
	"$tmp_dir/unknown-field.stderr" >/dev/null
grep -F -- "Next: run 'armstat --list'" \
	"$tmp_dir/unknown-field.stderr" >/dev/null

if "$armstat_bin" --busy-source mystery >/dev/null 2>&1; then
	echo "unknown busy source unexpectedly succeeded" >&2
	exit 1
fi

# --probe must not crash regardless of platform; exit 0 (success) or 1
# (init failure on non-ARM) are both acceptable, but signals are not.
if "$armstat_bin" --probe >/dev/null 2>&1; then
	probe_ec=0
else
	probe_ec=$?
fi
if [ "$probe_ec" -ne 0 ] && [ "$probe_ec" -ne 1 ]; then
	echo "--probe exited with unexpected code $probe_ec" >&2
	exit 1
fi

# The no-perf capability probe must skip perf rather than act as old -P.
if "$armstat_bin" -P --probe >"$tmp_dir/no-perf-probe.out" \
	2>"$tmp_dir/no-perf-probe.stderr"; then
	grep -F -- "disabled by --no-perf; perf was not probed" \
		"$tmp_dir/no-perf-probe.out" >/dev/null
else
	no_perf_probe_ec=$?
	test "$no_perf_probe_ec" -eq 1
fi

# A platform-init failure must not truncate a previous valid capture.
printf '%s\n' 'previous-valid-export' >"$tmp_dir/existing.out"
if "$armstat_bin" --probe -o "$tmp_dir/existing.out" >/dev/null 2>&1; then
	:
else
	grep -Fx 'previous-valid-export' "$tmp_dir/existing.out" >/dev/null
fi
