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
grep -F -- "Common tasks:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Selection is declarative and order-independent:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Sampling:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Views:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Metrics:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Output:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Automation:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Discovery and help:" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--num-iterations <count>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--header-iterations <count>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--busy-source <src>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--pmu-events <evts>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--no-perf" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--with-cpu" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-a, --all" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--out, --output <file>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "'-' writes stdout" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--quiet-all, --no-headers" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--diagnostics <fmt>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--require-complete" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--bundle <dir>" "$tmp_dir/help.txt" >/dev/null
grep -F -- "default: 0 = unlimited" "$tmp_dir/help.txt" >/dev/null
grep -F -- "text, json, ndjson, csv" "$tmp_dir/help.txt" >/dev/null
grep -F -- "With -f json/ndjson/csv, use -o FILE" "$tmp_dir/help.txt" >/dev/null
grep -F -- "--probe cannot be combined" "$tmp_dir/help.txt" >/dev/null
if grep -F -- "--probe cannot be combined with -i, -n, -N, or -J" "$tmp_dir/help.txt" >/dev/null; then
	echo "help unexpectedly still lists -J as a --probe conflict" >&2
	exit 1
fi
if grep -F -- "-J, --joules" "$tmp_dir/help.txt" >/dev/null; then
	echo "help unexpectedly still documents -J/--joules" >&2
	exit 1
fi
grep -F -- "--list is static metadata" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Short options are case-sensitive" "$tmp_dir/help.txt" >/dev/null
grep -F -- "'-' and '_' are interchangeable" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Groups that select CPU rows" "$tmp_dir/help.txt" >/dev/null
grep -F -- "cpu, core, numa, freq, freq-config, idle, idle-usage," "$tmp_dir/help.txt" >/dev/null
grep -F -- "pmu, sysstat, ipc) add CPU rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-S keeps summary-only fields and suppresses CPU/package rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-H/--hide always subtracts, regardless of order; -H all leaves no output and fails" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Select a single metric with -s (e.g. -S -s power00) instead of -H all tricks." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-c filters sampling resources and CPU-derived SUM, not just displayed rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "core/package" "$tmp_dir/help.txt" >/dev/null
grep -F -- "0..3" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-a/--all includes package rows; default, -S, and --with-cpu omit package rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-s sysstat/irq adds summary sysstat + CPU IRQ rows; -s cpu_irq selects CPU IRQ alone." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-p cycles,instructions enables IPC while the requested raw PMU columns stay shown;" "$tmp_dir/help.txt" >/dev/null
grep -F -- "-s uncore or -s uncore_freq selects all uncore UID fields; -s uncore00 selects one UID." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-s power selects all ACPI power meters; -s power00 selects one meter." "$tmp_dir/help.txt" >/dev/null
grep -F -- "-s temp selects all discovered temperature sensors (up to 16); -s temp0 selects one." "$tmp_dir/help.txt" >/dev/null
grep -F -- "common summary (37 common SUM fields; absent sensors are hidden); --with-cpu adds the 18 common CPU fields/rows." "$tmp_dir/help.txt" >/dev/null
grep -F -- "Narrow terminal: -S -s summary_freq_mhz,busy_percent is reliable; -S -s freq stays" "$tmp_dir/help.txt" >/dev/null
grep -F -- "narrow only when few/no uncore UID columns are exposed." "$tmp_dir/help.txt" >/dev/null
grep -F -- "Migration: --all is now the full view (-a) and --with-cpu is the common CPU view;" "$tmp_dir/help.txt" >/dev/null
grep -F -- "Column groups (aliases):" "$tmp_dir/help.txt" >/dev/null
grep -F -- "sysstat, irq" "$tmp_dir/help.txt" >/dev/null
grep -F -- "uncore, uncore_freq" "$tmp_dir/help.txt" >/dev/null
if grep -F -- "energy, joules" "$tmp_dir/help.txt" >/dev/null; then
	echo "help unexpectedly still lists the removed energy group" >&2
	exit 1
fi
if grep -F -- "membw" "$tmp_dir/help.txt" >/dev/null; then
	echo "help unexpectedly still lists the removed membw group" >&2
	exit 1
fi
if grep -F -- "MemBW" "$tmp_dir/help.txt" >/dev/null; then
	echo "help unexpectedly still mentions MemBW" >&2
	exit 1
fi
grep -F -- "-S -s freq               frequency summary (plus exposed uncore UIDs)" "$tmp_dir/help.txt" >/dev/null
"$armstat_bin" -f json -l >"$tmp_dir/list.json" 2>"$tmp_dir/list-json.stderr"
test ! -s "$tmp_dir/list-json.stderr"
python3 - "$tmp_dir/list.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    data = json.load(stream)
assert data["list_schema_version"] == 2
groups = {group["name"]: group for group in data["groups"]}
assert "cpu" in groups and "all" in groups
assert groups["package"]["aliases"] == ["pkg", "package"]
assert groups["package"]["row_group"] == "package"
assert groups["package"]["included_in_all"] is True
assert groups["pmu"]["opt_in"] is True
assert groups["pmu"]["included_in_all"] is False
assert groups["all"]["included_in_all"] is False
assert groups["all"]["enables_cpu_rows"] is False
assert len(data["groups"]) == 15
assert "membw" not in groups
assert groups["uncore"]["aliases"] == ["uncore", "uncore_freq"]
assert groups["uncore"]["row_group"] == "none"
assert groups["uncore"]["enables_cpu_rows"] is False
assert groups["uncore"]["included_in_all"] is True
assert groups["uncore"]["opt_in"] is False
assert "HISI04F1" in groups["uncore"]["description"]
assert "UID" in groups["uncore"]["description"]
assert groups["power"]["aliases"] == ["power"]
assert groups["power"]["row_group"] == "none"
assert groups["power"]["enables_cpu_rows"] is False
assert groups["power"]["included_in_all"] is True
assert groups["power"]["opt_in"] is False
assert "ACPI power meter" in groups["power"]["description"]
assert "energy" not in groups
for name in ("cpu", "core", "numa", "freq", "freq-config", "idle",
             "idle-usage", "pmu", "ipc", "sysstat"):
    assert groups[name]["enables_cpu_rows"] is True, name
for name in ("package", "uncore", "power", "temp", "all"):
    assert groups[name]["enables_cpu_rows"] is False, name
assert groups["sysstat"]["aliases"] == ["sysstat", "irq"]
assert "CPU IRQ" in groups["sysstat"]["description"]
assert "cpu_irq" in groups["sysstat"]["description"]
assert all(group["description"] for group in data["groups"])
fields = {field["id"]: field for field in data["fields"]}
assert len(data["fields"]) == 80
assert sum(1 for field in data["fields"] if field["common"]) == 55
assert sum(1 for field in data["fields"] if field["scope"] == "summary") == 45
assert sum(1 for field in data["fields"] if field["scope"] == "cpu") == 29
assert sum(1 for field in data["fields"] if field["scope"] == "package") == 6
assert fields["summary_freq_mhz"]["scope"] == "summary"
assert fields["summary_freq_mhz"]["unit"] == "MHz"
assert fields["summary_freq_mhz"]["json_path"] == "summary.freq"
assert fields["summary_freq_mhz"]["description"]
assert fields["summary_freq_mhz"]["availability"]
assert "temp_vdie0" not in fields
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
    assert "slot" in field["availability"]
assert fields["freq_mhz"]["json_path"] == "cpus[].freq"
assert fields["pkg_freq_mhz"]["json_path"] == "packages[].freq"
assert fields["pkg_id"]["json_path"] == "packages[].package"
assert "cpu_temp_c" not in fields
assert fields["summary_freq_mhz"]["common"] is True
assert fields["temp0"]["common"] is True
assert fields["cpu_busy_percent"]["common"] is True
assert fields["idle_state0"]["common"] is True
assert fields["idle_percent"]["common"] is False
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
assert "mem_bw" not in fields
assert "membw" not in groups
assert "uncore_freq" not in fields
assert "power_mw" not in fields
assert "energy_joules" not in fields
for uid in range(4):
    field = fields[f"uncore{uid:02d}"]
    assert field["scope"] == "summary"
    assert field["type"] == "number"
    assert field["unit"] == "MHz"
    assert field["label"] == f"Uncore{uid:02d}"
    assert field["json_key"] == f"uncore{uid:02d}"
    assert field["json_path"] == f"summary.uncore{uid:02d}"
    assert field["groups"] == ["freq", "uncore"]
    assert field["common"] is True
    assert "devfreq" in field["description"]
    assert "HISI04F1" in field["availability"]
for meter in range(6):
    field = fields[f"power{meter:02d}"]
    assert field["scope"] == "summary"
    assert field["type"] == "number"
    assert field["unit"] == "mW"
    assert field["label"] == f"power{meter + 1}"
    assert field["json_key"] == f"power{meter:02d}"
    assert field["json_path"] == f"summary.power{meter:02d}"
    assert field["groups"] == ["power"]
    assert field["common"] is True
    assert "ACPI power meter" in field["description"]
    assert "power_meter" in field["availability"]
field_ids = [field["id"] for field in data["fields"]]
assert field_ids[:6] == [
    "pkg_id", "pkg_freq_mhz", "pkg_busy_percent", "pkg_idle_percent",
    "pkg_iowait_percent", "pkg_cpu_count",
]
common_sum = [
    "summary_freq_mhz",
    "uncore00", "uncore01", "uncore02", "uncore03",
    "busy_percent", "ipc",
    "power00", "power01", "power02", "power03", "power04", "power05",
    "temp0", "temp1", "temp2", "temp3", "temp4", "temp5", "temp6",
    "temp7", "temp8", "temp9", "temp10", "temp11", "temp12", "temp13",
    "temp14", "temp15",
    "sum_idle_state0", "sum_idle_state1", "sum_idle_state2", "sum_idle_state3",
    "sum_idle_state4", "sum_idle_state5", "sum_idle_state6", "sum_idle_state7",
]
common_cpu = [
    "package", "core", "numa_node", "freq_mhz", "min_freq_mhz", "max_freq_mhz",
    "governor", "boost", "cpu_busy_percent", "cpu_ipc",
    "idle_state0", "idle_state1", "idle_state2", "idle_state3",
    "idle_state4", "idle_state5", "idle_state6", "idle_state7",
]
assert [field["id"] for field in data["fields"] if field["common"]] == (
    common_sum + common_cpu
)
assert field_ids.index("summary_freq_mhz") < field_ids.index("uncore00")
assert field_ids.index("uncore00") < field_ids.index("uncore01")
assert field_ids.index("uncore03") < field_ids.index("busy_percent")
assert field_ids.index("busy_percent") < field_ids.index("ipc")
assert field_ids.index("ipc") < field_ids.index("power00")
assert field_ids.index("power00") < field_ids.index("power01")
assert field_ids.index("power05") < field_ids.index("temp0")
assert field_ids.index("temp0") < field_ids.index("temp15")
assert field_ids.index("temp15") < field_ids.index("sum_idle_state0")
assert field_ids.index("idle_percent") < field_ids.index("iowait_percent")
assert field_ids.index("cpu_idle_percent") < field_ids.index("cpu_iowait_percent")
assert field_ids.index("idle_state7") < field_ids.index("idle_state_usage0")
assert field_ids.index("iowait_percent") < field_ids.index("total_busy_percent")
assert field_ids.index("total_busy_percent") < field_ids.index("any_busy_min_percent")
assert field_ids.index("any_busy_min_percent") < field_ids.index("any_busy_max_percent")
assert field_ids.index("any_busy_max_percent") < field_ids.index("ctx_switches")
assert "mem_bw" not in field_ids
assert field_ids.index("ctx_switches") < field_ids.index("interrupts")
assert field_ids.index("interrupts") < field_ids.index("soft_interrupts")
assert field_ids.index("cpu_iowait_percent") < field_ids.index("cpu_irq")
assert field_ids[-1] == "cpu_irq"
pmu_events = {event["name"]: event for event in data["pmu_events"]}
assert "cycles" in pmu_events
assert pmu_events["cycles"]["unit"] == "count/interval"
assert pmu_events["cycles"]["json_paths"] == [
    "summary.pmu.cycles", "cpus[].pmu.cycles"
]
assert "not bytes" in pmu_events["mem-read"]["description"]
assert data["notes"] and all(isinstance(note, str) for note in data["notes"])
assert len(data["notes"]) == 9
assert any("common" in note for note in data["notes"])
assert "Groups that select CPU rows" in data["notes"][1]
assert "-S suppresses CPU/package rows and keeps summary-only fields" in data["notes"][1]
assert "pmu, sysstat, ipc" in data["notes"][1]
notes_text = "\n".join(data["notes"])
for keyword in ("declarative", "-H/--hide", "-H all", "--with-cpu", "common"):
    assert keyword in notes_text, keyword
assert "MemBW" not in notes_text
assert "membw" not in notes_text
PY
"$armstat_bin" -l >"$tmp_dir/list.txt" 2>"$tmp_dir/list.stderr"
test ! -s "$tmp_dir/list.stderr"
grep -F -- "Built-in column groups:" "$tmp_dir/list.txt" >/dev/null
grep -F -- "Exact fields (* = default common; stable ID" "$tmp_dir/list.txt" >/dev/null
grep -F -- "summary_freq_mhz" "$tmp_dir/list.txt" >/dev/null
grep -F -- "temp0" "$tmp_dir/list.txt" >/dev/null
grep -F -- "temp15" "$tmp_dir/list.txt" >/dev/null
grep -F -- "text=Temp1" "$tmp_dir/list.txt" >/dev/null
grep -F -- "text=Temp16" "$tmp_dir/list.txt" >/dev/null
grep -F -- "groups=temp" "$tmp_dir/list.txt" >/dev/null
grep -F -- "total_busy_percent" "$tmp_dir/list.txt" >/dev/null
grep -F -- "any_busy_min_percent" "$tmp_dir/list.txt" >/dev/null
grep -F -- "any_busy_max_percent" "$tmp_dir/list.txt" >/dev/null
grep -F -- "cpu_irq" "$tmp_dir/list.txt" >/dev/null
grep -F -- "uncore00" "$tmp_dir/list.txt" >/dev/null
grep -F -- "Uncore03" "$tmp_dir/list.txt" >/dev/null
grep -F -- "groups=freq,uncore" "$tmp_dir/list.txt" >/dev/null
grep -F -- "uncore, uncore_freq" "$tmp_dir/list.txt" >/dev/null
grep -F -- "power00" "$tmp_dir/list.txt" >/dev/null
grep -F -- "power05" "$tmp_dir/list.txt" >/dev/null
grep -F -- "text=power1" "$tmp_dir/list.txt" >/dev/null
grep -F -- "text=power6" "$tmp_dir/list.txt" >/dev/null
grep -F -- "groups=power" "$tmp_dir/list.txt" >/dev/null
grep -F -- "TotlBusy%" "$tmp_dir/list.txt" >/dev/null
grep -F -- "AnyBusyMin%" "$tmp_dir/list.txt" >/dev/null
grep -F -- "AnyBusyMax%" "$tmp_dir/list.txt" >/dev/null
grep -F -- "text=IRQ" "$tmp_dir/list.txt" >/dev/null
if grep -F -- "cpu_temp_c" "$tmp_dir/list.txt" >/dev/null; then
	echo "list text unexpectedly exposed cpu_temp_c" >&2
	exit 1
fi
grep -F -- "unit=MHz" "$tmp_dir/list.txt" >/dev/null
if grep -F -- "unit=MiB/s" "$tmp_dir/list.txt" >/dev/null; then
	echo "list text unexpectedly still exposes MiB/s (MemBW)" >&2
	exit 1
fi
if grep -F -- "membw" "$tmp_dir/list.txt" >/dev/null; then
	echo "list text unexpectedly still lists membw" >&2
	exit 1
fi
if grep -F -- "MemBW" "$tmp_dir/list.txt" >/dev/null; then
	echo "list text unexpectedly still mentions MemBW" >&2
	exit 1
fi
grep -F -- "type=boolean" "$tmp_dir/list.txt" >/dev/null
grep -F -- "groups):" "$tmp_dir/list.txt" >/dev/null
grep -F -- "* marks default/common fields (same as JSON \"common\": true)." "$tmp_dir/list.txt" >/dev/null
grep -F -- "-a/--all and -s all select all registered fields and package rows; raw PMU stays explicit (-p/-I or -s pmu)." "$tmp_dir/list.txt" >/dev/null
grep -F -- "Use -f json for field descriptions" "$tmp_dir/list.txt" >/dev/null
grep -F -- "Groups that select CPU rows" "$tmp_dir/list.txt" >/dev/null
grep -F -- "pmu, sysstat, ipc" "$tmp_dir/list.txt" >/dev/null
grep -F -- "-S suppresses CPU/package rows and keeps summary-only fields." "$tmp_dir/list.txt" >/dev/null
grep -F -- "-s irq is the sysstat group alias (summary sysstat + CPU IRQ); use -s cpu_irq for the CPU IRQ field alone." "$tmp_dir/list.txt" >/dev/null
grep -E '^  \* summary_freq_mhz ' "$tmp_dir/list.txt" >/dev/null
grep -E '^  \* uncore00 ' "$tmp_dir/list.txt" >/dev/null
grep -E '^  \* power00 ' "$tmp_dir/list.txt" >/dev/null
grep -E '^  \* power05 ' "$tmp_dir/list.txt" >/dev/null
grep -E '^    total_busy_percent ' "$tmp_dir/list.txt" >/dev/null
grep -E '^    cpu_irq ' "$tmp_dir/list.txt" >/dev/null
for group in package core numa freq idle power temp ipc sysstat; do
	grep -F -- "groups=$group" "$tmp_dir/list.txt" >/dev/null
done
python3 - "$tmp_dir/list.txt" <<'PY'
from pathlib import Path
import sys

rows = [
    line for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
    if " groups=" in line
]
assert len(rows) >= 80, len(rows)
positions = {line.index(" groups=") for line in rows}
assert len(positions) == 1, sorted(positions)
assert sum(1 for line in rows if line.startswith("  * ")) == 55
assert any(line.startswith("  * uncore00 ") for line in rows)
assert any(line.startswith("  * uncore03 ") for line in rows)
assert any(line.startswith("  * power00 ") for line in rows)
assert any(line.startswith("  * power05 ") for line in rows)
assert any(line.startswith("    total_busy_percent ") for line in rows)
assert any(line.startswith("    cpu_irq ") for line in rows)
for slot in range(16):
    line, = [row for row in rows if row.startswith(f"  * temp{slot} ")]
    assert f"text=Temp{slot + 1}" in line, line
    assert f"json=temp{slot}" in line, line
    assert "groups=temp" in line, line
ids = [row.split()[1] for row in rows]
assert ids.index("power05") < ids.index("temp0") < ids.index("temp15")
assert ids.index("temp15") < ids.index("sum_idle_state0")
PY
mkdir "$tmp_dir/dash-cwd"
(
	cd "$tmp_dir/dash-cwd"
	"$armstat_bin" -l -o - >"$tmp_dir/list-dash.txt" 2>"$tmp_dir/list-dash.stderr"
)
test ! -s "$tmp_dir/list-dash.stderr"
grep -F -- "Exact fields (* = default common; stable ID" "$tmp_dir/list-dash.txt" >/dev/null
test ! -e "$tmp_dir/dash-cwd/-"
"$armstat_bin" -f json -l -o - >"$tmp_dir/list-dash.json" \
	2>"$tmp_dir/list-dash-json.stderr"
test ! -s "$tmp_dir/list-dash-json.stderr"
python3 - "$tmp_dir/list-dash.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    data = json.load(stream)
assert data["list_schema_version"] == 2
groups = {group["name"]: group for group in data["groups"]}
assert groups["cpu"]["enables_cpu_rows"] is True
assert groups["all"]["included_in_all"] is False
fields = {field["id"]: field for field in data["fields"]}
assert fields["temp0"]["json_path"] == "summary.temp0"
assert any(field["id"] == "temp15" and field["groups"] == ["temp"]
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

# Long options are case-insensitive and accept '-' or '_' spellings.
"$armstat_bin" --num-iterations 0 --header-iterations 0 --summary \
	--out "$tmp_dir/list-option.out" --no-perf -l >"$tmp_dir/canonical.txt" \
	2>"$tmp_dir/canonical.stderr"
test ! -s "$tmp_dir/canonical.stderr"
test ! -s "$tmp_dir/canonical.txt"
test -s "$tmp_dir/list-option.out"
grep -F -- "summary_freq_mhz" "$tmp_dir/list-option.out" >/dev/null
for alias in --Summary --summary --all --with-cpu \
	--with_cpu --quiet-all --quiet_all --no-headers; do
	"$armstat_bin" "$alias" -l >"$tmp_dir/alias-list.txt" \
		2>"$tmp_dir/alias-list.stderr"
	test ! -s "$tmp_dir/alias-list.stderr"
	grep -F -- "Built-in column groups:" "$tmp_dir/alias-list.txt" >/dev/null
done
"$armstat_bin" --num_iterations 1 --header_iterations 1 \
	--busy_source auto --no_perf --no_headers --with_cpu --list -f json \
	>"$tmp_dir/alias-underscore.json" 2>"$tmp_dir/alias-underscore.stderr"
test ! -s "$tmp_dir/alias-underscore.stderr"
python3 - "$tmp_dir/alias-underscore.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    assert json.load(stream)["list_schema_version"] == 2
PY
"$armstat_bin" --num-iterations 1 --header-iterations 1 \
	--busy-source auto --no-perf --out - --list -f json \
	>"$tmp_dir/alias-canonical.json" 2>"$tmp_dir/alias-canonical.stderr"
test ! -s "$tmp_dir/alias-canonical.stderr"
python3 - "$tmp_dir/alias-canonical.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    assert json.load(stream)["list_schema_version"] == 2
PY
"$armstat_bin" --pmu-events cycles --list -f json \
	>"$tmp_dir/alias-pmu.json" 2>"$tmp_dir/alias-pmu.stderr"
test ! -s "$tmp_dir/alias-pmu.stderr"
"$armstat_bin" --pmu_events cycles --output - --list -f json \
	>"$tmp_dir/alias-pmu-underscore.json" 2>"$tmp_dir/alias-pmu-underscore.stderr"
test ! -s "$tmp_dir/alias-pmu-underscore.stderr"
for alias in --Dump --dump --require-complete --require_complete; do
	"$armstat_bin" "$alias" --help >"$tmp_dir/alias-help.txt" \
		2>"$tmp_dir/alias-help.stderr"
	test ! -s "$tmp_dir/alias-help.stderr"
	grep -F -- "Usage: armstat [options]" "$tmp_dir/alias-help.txt" >/dev/null
done
"$armstat_bin" --all --help >"$tmp_dir/all-help.txt" \
	2>"$tmp_dir/all-help.stderr"
test ! -s "$tmp_dir/all-help.stderr"
grep -F -- "Usage: armstat [options]" "$tmp_dir/all-help.txt" >/dev/null
"$armstat_bin" --help --summry >"$tmp_dir/help-then-unknown.txt" \
	2>"$tmp_dir/help-then-unknown.stderr"
test ! -s "$tmp_dir/help-then-unknown.stderr"
grep -F -- "Usage: armstat [options]" "$tmp_dir/help-then-unknown.txt" >/dev/null

for removed in --export -O -J --joules; do
	if "$armstat_bin" "$removed" >"$tmp_dir/removed.stdout" \
		2>"$tmp_dir/removed.stderr"; then
		echo "removed option unexpectedly succeeded: $removed" >&2
		exit 1
	fi
	test ! -s "$tmp_dir/removed.stdout"
	test "$(wc -l <"$tmp_dir/removed.stderr")" -eq 2
	grep -F -- "Error: unrecognized option '$removed'" "$tmp_dir/removed.stderr" >/dev/null
	if grep -F -- "Usage: armstat" "$tmp_dir/removed.stderr" >/dev/null; then
		echo "removed option printed full help instead of a short error" >&2
		exit 1
	fi
done
if "$armstat_bin" --summry >"$tmp_dir/misspelled.stdout" \
	2>"$tmp_dir/misspelled.stderr"; then
	echo "misspelled option unexpectedly succeeded" >&2
	exit 1
fi
test ! -s "$tmp_dir/misspelled.stdout"
test "$(wc -l <"$tmp_dir/misspelled.stderr")" -eq 2
grep -F -- "Error: unrecognized option '--summry'" "$tmp_dir/misspelled.stderr" >/dev/null
grep -F -- "Next: did you mean '--summary'? Run 'armstat --help' for all options." \
	"$tmp_dir/misspelled.stderr" >/dev/null
if grep -F -- "Usage: armstat" "$tmp_dir/misspelled.stderr" >/dev/null; then
	echo "misspelled option printed full help instead of a short error" >&2
	exit 1
fi
if "$armstat_bin" --summry --help >"$tmp_dir/unknown-first.stdout" \
	2>"$tmp_dir/unknown-first.stderr"; then
	echo "--summry --help unexpectedly succeeded" >&2
	exit 1
fi
grep -F -- "Error: unrecognized option '--summry'" \
	"$tmp_dir/unknown-first.stderr" >/dev/null
grep -F -- "did you mean '--summary'" "$tmp_dir/unknown-first.stderr" >/dev/null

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
for bad_cpu in core,package core,1 package,0; do
	if "$armstat_bin" -c "$bad_cpu" --list >"$tmp_dir/bad-cpu.stdout" \
		2>"$tmp_dir/bad-cpu.stderr"; then
		echo "invalid CPU keyword combination unexpectedly succeeded: $bad_cpu" >&2
		exit 1
	fi
	test ! -s "$tmp_dir/bad-cpu.stdout"
	test "$(wc -l <"$tmp_dir/bad-cpu.stderr")" -eq 2
	grep -F -- "must be used alone" "$tmp_dir/bad-cpu.stderr" >/dev/null
	grep -F -- "Next: use core or package alone" "$tmp_dir/bad-cpu.stderr" >/dev/null
	grep -F -- "0..3" "$tmp_dir/bad-cpu.stderr" >/dev/null
done
if "$armstat_bin" -c 3..1 --list >"$tmp_dir/bad-range.stdout" \
	2>"$tmp_dir/bad-range.stderr"; then
	echo "reversed CPU range unexpectedly succeeded" >&2
	exit 1
fi
test ! -s "$tmp_dir/bad-range.stdout"
test "$(wc -l <"$tmp_dir/bad-range.stderr")" -eq 2
grep -F -- "invalid --cpu range '3..1'" "$tmp_dir/bad-range.stderr" >/dev/null
grep -F -- "Next: use start <= end, e.g. 0-3 or 0..3" "$tmp_dir/bad-range.stderr" >/dev/null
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
grep -F -- "--probe cannot be combined with -i, -n, or -N" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --probe -J
grep -F -- "Error: unrecognized option '-J'" "$tmp_dir/cli.stderr" >/dev/null
if grep -F -- "--probe cannot be combined" "$tmp_dir/cli.stderr" >/dev/null; then
	echo "removed -J unexpectedly reported a --probe conflict" >&2
	exit 1
fi
grep -F -- "--probe cannot be combined" "$tmp_dir/help.txt" >/dev/null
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
test "$(wc -l <"$tmp_dir/bad-option.stderr")" -eq 2
grep -F -- "Error: unrecognized option '--definitely-not-an-armstat-option'" \
	"$tmp_dir/bad-option.stderr" >/dev/null
grep -F -- "Next: run 'armstat --help' for all options." \
	"$tmp_dir/bad-option.stderr" >/dev/null
if grep -F -- "Usage: armstat" "$tmp_dir/bad-option.stderr" >/dev/null; then
	echo "unknown option printed full help instead of a short error" >&2
	exit 1
fi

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

# Uncore UID groups/aliases select structurally, so hiding every selected UID
# fails before discovery; -s freq includes all four UID fields.
expect_cli_error -s uncore00 -H uncore00
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s uncore -H all
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s uncore_freq -H uncore00,uncore01,uncore02,uncore03
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s freq -H freq_mhz,summary_freq_mhz,uncore
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null

# Power group selection is structural too: hiding every selected meter fails
# before discovery, while hiding one leaves the rest of the group.
expect_cli_error -s power -H power00,power01,power02,power03,power04,power05
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s power00 -H power00
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -H energy
grep -F -- "unknown column group/field 'energy'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s energy
grep -F -- "unknown column group/field 'energy'" "$tmp_dir/cli.stderr" >/dev/null

# Temperature selection is structural too: the group selects all 16 slots,
# hiding every selected slot fails before discovery, and old temp_vdie IDs are
# unknown rather than aliases.
expect_cli_error -s temp -H temp
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s temp -H temp0,temp1,temp2,temp3,temp4,temp5,temp6,temp7,temp8,temp9,temp10,temp11,temp12,temp13,temp14,temp15
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s temp0 -H temp0
grep -F -- "selected columns cannot produce data" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s temp_vdie0
grep -F -- "unknown column group/field 'temp_vdie0'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -H temp_vdie0
grep -F -- "unknown column group/field 'temp_vdie0'" "$tmp_dir/cli.stderr" >/dev/null

# MemBW was removed: its group, aliases, field, and all-unions are unknown.
expect_cli_error -s membw
grep -F -- "unknown column group/field 'membw'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s mem
grep -F -- "unknown column group/field 'mem'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s mem_bw
grep -F -- "unknown column group/field 'mem_bw'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -H membw
grep -F -- "unknown column group/field 'membw'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -H mem_bw
grep -F -- "unknown column group/field 'mem_bw'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s all,membw
grep -F -- "unknown column group/field 'membw'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -s all -s membw
grep -F -- "unknown column group/field 'membw'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error -H membw -s all
grep -F -- "unknown column group/field 'membw'" "$tmp_dir/cli.stderr" >/dev/null

if "$armstat_bin" --busy-source mystery >/dev/null 2>&1; then
	echo "unknown busy source unexpectedly succeeded" >&2
	exit 1
fi

# JSON diagnostics: errors and the final result event are JSON Lines on stderr.
expect_cli_error --diagnostics=json -s not-a-real-field
test ! -s "$tmp_dir/cli.stdout"
python3 - "$tmp_dir/cli.stderr" <<'PY'
import json
import sys

records = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8")]
errors = [record for record in records if record["level"] == "error"]
assert errors and errors[-1]["code"] == "cli.unknown_field"
assert "--list" in errors[-1]["next"]
result = records[-1]
assert result["level"] == "result"
assert result["status"] == "error" and result["exit_code"] == 1
assert result["mode"] == "cli"
assert result["requested_intervals"] is None
assert result["emitted_intervals"] is None
assert result["complete"] is None
assert result["interrupted_by"] is None
assert all(record["diagnostic_schema_version"] == 1 for record in records)
PY

expect_cli_error --diagnostics=json --summry
test ! -s "$tmp_dir/cli.stdout"
python3 - "$tmp_dir/cli.stderr" <<'PY'
import json
import sys

records = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8")]
errors = [record for record in records if record["level"] == "error"]
assert errors and errors[-1]["code"] == "cli.unrecognized_option"
assert "unrecognized option '--summry'" in errors[-1]["message"]
assert "did you mean '--summary'" in errors[-1]["next"]
result = records[-1]
assert result["level"] == "result"
assert result["status"] == "error" and result["exit_code"] == 1
assert result["mode"] == "cli"
assert all(record["diagnostic_schema_version"] == 1 for record in records)
PY

"$armstat_bin" --diagnostics=json --list -f json >"$tmp_dir/diag-list.json" \
	2>"$tmp_dir/diag-list.stderr"
python3 - "$tmp_dir/diag-list.json" "$tmp_dir/diag-list.stderr" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    assert json.load(stream)["list_schema_version"] == 2
records = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8")]
assert len(records) == 1
assert records[0]["level"] == "result" and records[0]["mode"] == "list"
assert records[0]["status"] == "ok" and records[0]["exit_code"] == 0
assert records[0]["complete"] is None
PY

"$armstat_bin" --diagnostics json --help >"$tmp_dir/diag-help.out" \
	2>"$tmp_dir/diag-help.err"
grep -F -- "--diagnostics <fmt>" "$tmp_dir/diag-help.out" >/dev/null
python3 - "$tmp_dir/diag-help.err" <<'PY'
import json
import sys

result, = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8")]
assert result["level"] == "result" and result["mode"] == "help"
assert result["status"] == "ok" and result["exit_code"] == 0
PY

expect_cli_error --diagnostics=yaml -l
grep -F -- "unknown diagnostics format 'yaml'" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --require-complete -l
grep -F -- "--require-complete applies only to interval captures" \
	"$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --require-complete -i 1
grep -F -- "--require-complete requires a bounded capture" \
	"$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --bundle "$tmp_dir/not-created" --probe
grep -F -- "--bundle cannot be combined with --probe or --list" \
	"$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --bundle "$tmp_dir/not-created" -o "$tmp_dir/out"
grep -F -- "--bundle writes its own files" "$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --bundle "$tmp_dir/not-created" -- true
grep -F -- "--bundle cannot be combined with command mode" \
	"$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --bundle "$tmp_dir/not-created" -D
grep -F -- "--bundle cannot be combined with -D" \
	"$tmp_dir/cli.stderr" >/dev/null
expect_cli_error --bundle "" -n 1
grep -F -- "--bundle requires a directory" "$tmp_dir/cli.stderr" >/dev/null
test ! -e "$tmp_dir/not-created"

mkdir "$tmp_dir/existing-bundle"
if "$armstat_bin" --bundle "$tmp_dir/existing-bundle" -n 1 \
	>"$tmp_dir/bundle-exists.stdout" 2>"$tmp_dir/bundle-exists.stderr"; then
	echo "bundle unexpectedly reused an existing directory" >&2
	exit 1
fi
grep -F -- "already exists" "$tmp_dir/bundle-exists.stderr" >/dev/null
test -z "$(ls -A "$tmp_dir/existing-bundle")"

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
