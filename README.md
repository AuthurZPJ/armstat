# armstat

<p align="center">
  <b>English</b> | <a href="README.zh-CN.md">简体中文</a>
</p>

`armstat` monitors ARM64 Linux servers in the style of `turbostat`: CPU
frequency, Busy/Idle, idle states, power, temperature, PMU counters, and IPC. It
reads Linux `sysfs`, `procfs`, `hwmon`, and `perf_event_open()` interfaces and
exports timestamped text, JSON, NDJSON, or CSV. Plotting helpers, JSON Schemas,
structured diagnostics, one-command evidence bundles, and an optional MCP stdio
adapter are included for automation.

The initial target is **Huawei Kunpeng**. Other ARM64 systems may provide
compatible basic metrics. Each Kunpeng model needs
[target acceptance](docs/REFERENCE.md#arm64-target-acceptance) before deployment;
container tests alone do not establish hardware support.

## Quick Start

Build with a C compiler supporting 128-bit integer types (GCC or Clang) and
`make` on ARM64 Linux, with `/proc` and `/sys` mounted:

```bash
make
./armstat --probe
./armstat -i 1 -n 5
./armstat --with-cpu -i 1 -n 5
./armstat -a -i 1 -n 5
./armstat -S -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` shows available sources; `--probe -f json` writes the schema-2 report.
`--list -f json` writes list v2 metadata; `--bundle DIR` writes an evidence
directory. The default view (`armstat` or `-S`) prints common SUM columns;
`--with-cpu` adds common CPU columns and rows; `-a`/`--all` (same as `-s all`)
selects every registered field plus package and CPU rows. Raw PMU counters remain
explicit via `-p`/`-I` or `-s pmu`. PMU/IPC usually requires root or a permissive
`/proc/sys/kernel/perf_event_paranoid`; optional telemetry depends on the server's
interfaces and discovered sensor labels.

An installed build provides `armstat`, `armstat-plot` (`summary`, `cpu`, and
`report` subcommands), `armstat-mcp`, JSON Schemas under
`PREFIX/share/armstat/schemas`, and `man armstat`. Plotting needs Python 3 and
matplotlib; the collector and MCP adapter have no third-party Python dependency.
See the [reference](docs/REFERENCE.md) for full contracts.

Prebuilt ARM64 Linux packages are published on the
[Releases](https://github.com/AuthurZPJ/armstat/releases) page: an openEuler
24.03 LTS aarch64 RPM (install it with `sudo yum install ./armstat-*.rpm`) and
a relocatable install tarball. For openEuler 24.03 LTS, a
[GitHub Pages yum repository](https://authurzpj.github.io/armstat/) also lets
you install by name after adding
`https://authurzpj.github.io/armstat/armstat.repo`:

```bash
sudo curl -fsSL -o /etc/yum.repos.d/armstat.repo \
  https://authurzpj.github.io/armstat/armstat.repo
sudo yum install -y armstat
```

The RPM pulls in `python3-matplotlib`; the tarball requires Python 3 and
matplotlib for plotting. See
[packaging/README.md](packaging/README.md) for build and repository details.

## Reading the Output

Common columns are the default. Human reading order is fixed:

- **SUM common**: `Freq`, `Uncore00`–`Uncore03`, `Busy%`, `IPC`, power meter
  slots (`power1`–`power6` or discovered labels; JSON/CSV `power00`–`power05`),
  temperature slots (`Temp1`–`Temp16` or discovered labels; JSON/CSV `temp0`–
  `temp15`), and `LPI-0`–`LPI-N` (discovered cpuidle states, at most eight).
- **CPU common** (after `CPU`): `Pkg`, `Core`, `Node`, `Freq`, `Min`, `Max`,
  `Governor`, `Boost`, `Busy%`, `IPC`, and `LPI-0`–`LPI-N`.

`IPC`, uncore UIDs, power meters, temperature sensors, and LPI states appear only
when available and discovered; undiscovered slots are hidden.

| Mode | Rows and columns |
|---|---|
| Default, `-S`, `--summary` | One `SUM` row with 37 common SUM fields; at runtime about 21 + discovered temperature sensors (21 base columns with no temperature) |
| `--with-cpu` | No explicit `-s`: common SUM plus 18 common CPU fields/rows, no package rows. With explicit `-s`: selected fields plus 18 common CPU fields/rows (no common SUM); package rows follow selection |
| `-s cpu` | CPU-only common shortcut: 18 common CPU fields/rows, no SUM |
| `-a`, `--all`, `-s all` | All 80 registered fields plus package and CPU rows; raw PMU remains explicit |
| `-s ...` | Declarative union of requested groups/fields; common defaults are not added; `-H` subtracts |
| `-S -a`, `-S --all`, `-S -s all` | Summary-only full view: all 45 summary fields, no CPU/package rows |

`Uncore00`–`Uncore03` are summary-only current-frequency samples (MHz); `power00`–
`power05` are summary-only per-meter power fields (mW, up to six `power_meter`
devices); `temp0`–`temp15` are 16 summary-only temperature slots (°C, discovered
labels or static `Temp1`–`Temp16`, fixed machine keys). CPU rows never carry
temperature, power, or uncore fields. See
[sensor mapping](docs/REFERENCE.md#sensor-mapping-and-missing-data).

`Freq` is a current point sample. `Busy%` is the procstat non-idle complement
(`100 - Idle%`, `Idle = idle + iowait`), including steal and guest time already in
user/nice; on a VM it means "not idle", not hardware C0. Summary/package means use
only valid CPUs. Iowait is unreliable and validated independently; over-interval
deltas clamp. LPI states are independent cpuidle statistics and need not sum to
`Idle%`. See [Busy/Idle and LPI](docs/REFERENCE.md#busyidle-and-lpi).

Uncommon fields are not in default views:

- **SUM uncommon**: `Idle%`, `IOWait%`, `TotlBusy%`, `AnyBusyMin%`,
  `AnyBusyMax%`, `CtxSw`, `IRQs`, `SoftIRQs`.
- **CPU uncommon**: `LPI-0_usage`–`LPI-N_usage`, `Idle%`, `IOWait%`, `IRQ`
  (`cpu_irq`).
- **Package**: `Pkg`, `Freq`, `Busy%`, `Idle%`, `IOWait%`, `CPUs`; request with
  `-s pkg`, `-s package`, an exact package field, or `-a`/`--all`/`-s all`.

`TotlBusy%` sums valid selected CPU `Busy%`; `AnyBusyMin%` is their maximum and
`AnyBusyMax%` is `min(100, TotlBusy%)`. In procstat mode these are guaranteed,
possibly loose bounds on at-least-one-CPU busy time, not temporal min/max or
hardware Any, and not schedstat time bounds. Per-CPU `IRQ` is the
`/proc/interrupts` column delta; summary `IRQs` is the `/proc/stat` `intr` delta,
so they need not match. See [Per-CPU IRQ](docs/REFERENCE.md#per-cpu-irq).

`-S` suppresses CPU/package rows. `-s freq`, `-s idle`, `-s ipc`, `-s pmu`, and
`-s sysstat` select CPU rows too; use `-S -s ...` for summary-only output. A
selection that leaves no data columns under `-S` (for example `-S -s cpu` or
`-S -s pkg`) fails startup. When only discovered sources can disappear (for
example `-S -s temp` without sensors), startup fails after discovery with
`runtime.no_output_columns`. `--list`, `--probe`, and `-D` ignore view selection.

**Narrow terminals:** default columns are not reduced. The reliable narrow recipe
is `-S -s summary_freq_mhz,busy_percent`; `-S -s freq` stays narrow only with
few/no uncore UIDs. Interactive TTY text prints a one-time hint when a table
exceeds terminal width; pipes, redirection, explicit `-N`, and `--quiet-all` do
not prompt. See [Text](docs/REFERENCE.md#text).

## Common Commands

```bash
armstat -n 1                           # one complete interval (common SUM)
armstat -D                             # immediate raw proc/sysfs snapshot
armstat -q -- sleep 2                  # one interval around a command
armstat --with-cpu -i 1 -n 10          # common SUM + common CPU rows
armstat --with-cpu -c 0,1,4-7          # selected CPUs
armstat --with-cpu -c core             # one representative per core
armstat -s cpu                         # CPU common columns/rows without SUM
armstat -s freq,idle                   # SUM + CPU frequency/utilization/LPI
armstat -S -s idle                     # summary Busy/Idle/IOWait + bounds
armstat -s sysstat                     # summary counters + CPU IRQ rows
armstat -s cpu_irq                     # per-CPU IRQ only
armstat -S -s summary_freq_mhz,busy_percent  # minimal narrow summary
armstat -a                             # all 80 fields + package/CPU rows
armstat -a -H uncore                   # full view without uncore UIDs
armstat -a -H cpu                      # summary + package rows only
armstat -s power,temp                  # power meters and temperature
armstat -S -s power00                  # one power meter
armstat -H power                       # hide power meters
armstat -H temp                        # hide temperature
armstat -s ipc                         # SUM + CPU IPC, no raw PMU
armstat -s pmu                         # raw PMU (cycles,instructions)
armstat -p cycles,instructions         # raw counts + IPC where selected
armstat -I                             # IPC + raw cycles/instructions
armstat -P                             # disable perf-backed collection
```

Selection is declarative and order-independent: repeated `-s` tokens form one
union, and `-H` always subtracts regardless of position. `-a` is not an alias for
`--with-cpu`; `--export` and `-O` are rejected. `-H cpu` removes CPU rows and CPU
fields; `-H pkg` removes package rows/fields and CPU `Pkg`; `-H pmu` and `-H ipc`
separate raw PMU from IPC; `-H uncore` hides only UID fields while leaving `Freq`;
`-H freq` hides `Freq` and all UID fields. `-H all` clears everything and fails
during argument resolution with `runtime.no_output_columns`. Full group/alias and view rules:
[column selection](docs/REFERENCE.md#column-selection).

`-c`/`--cpu` filters sampling resources and CPU-derived SUM values, not just
displayed rows. It accepts real CPU IDs/ranges (`0,1,4-7`, `0..3`) or standalone
keywords `core`/`package` (first online CPU per core/package, not aggregation).
Keywords must be used alone; malformed ranges and mixed tokens fail with a short
error. `-c core` is accepted during parsing for static commands, but sampling
requires readable Linux topology. Requested IDs absent from an export are skipped
with a warning in plots. See [CPU filtering](docs/REFERENCE.md#cpu-filtering).

`-p` appends raw event columns. A custom list containing both literal `cycles` and
`instructions` also computes IPC where IPC fields are selected; `-p cycles` alone
does not. `-I` supplies a missing baseline pair and shows raw counts plus IPC.
`-s ipc` selects summary/CPU IPC without raw counts; `-s pmu` selects raw PMU
without IPC. `-P` disables perf and conflicts with explicit PMU/IPC requests.
Explicit PMU/IPC failures retain unavailable columns; automatic IPC is silent
unless `-d` is enabled. Full rules: [PMU](docs/REFERENCE.md#pmu).

Command mode (`armstat [options] -- command [args...]`) measures one interval around
the command, including collection/launch/wait overheads. Statistics go to stderr
by default while the child keeps stdout/stderr; with JSON/NDJSON/CSV use `-o FILE`.
It returns the command's exit code (127 not found, 126 exec failure, 128+signal),
and monitoring/output failure returns 1. INT/TERM/QUIT are forwarded to the child
process group; inherited SIGHUP ignore is preserved. `-i`, `-n`, `-D`, `--probe`,
and `-l` conflict with command mode. See
[command mode and output lifecycle](docs/REFERENCE.md#output-lifecycle).

Interval mode handles INT/TERM/HUP/QUIT gracefully and closes JSON output.
Interrupted bounded captures (`-n N`) still exit 0 with completed samples and
print `armstat: interrupted by SIGTERM after 2 of 5 requested intervals`;
`--require-complete` makes that case exit 1 with `runtime.incomplete_capture`.
`-n 0` runs until stopped. See
[signals and partial captures](docs/REFERENCE.md#signals-and-partial-captures).

`-D` prints one raw snapshot with cumulative counters and current sensors, no
deltas/rates, and ignores view selection. It supports power meter, uncore UID, and
temperature sensor rows; see [Text](docs/REFERENCE.md#text).

For turbostat users, `armstat` keeps its own field groups, formats, and one-second
default:

| turbostat concept | armstat meaning |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` is a current sysfs sample, not interval/busy frequency |
| Hardware C0 `Busy%` | Software procstat non-idle complement (excludes idle/iowait; includes steal/guest) |
| `Totl%C0` | `TotlBusy%`, a software sum of valid selected CPU `Busy%` |
| `Any%C0` | No generic ARM64 equivalent; `AnyBusyMin%`/`AnyBusyMax%` are guaranteed, possibly loose procstat bounds |
| `IRQ` | Summary `IRQs` is global `/proc/stat`; per-CPU `IRQ` is `/proc/interrupts` |
| Idle residency | `LPI-N` are independent cpuidle statistics; sum need not equal `Idle%` |
| Power in W | `power00`–`power05` are per-meter hwmon power in mW; no energy/joules |

## Export and Plot

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat-plot summary summary.json
armstat-plot summary summary.json --preset temp
armstat-plot summary summary.json --preset temp --chart box
armstat-plot summary summary.json --preset busy --chart hist
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot summary summary.json --preset throttle --stats
armstat-plot cpu cpus.csv
armstat-plot cpu cpus.csv --preset hotspot
armstat-plot cpu cpus.csv --preset busy --chart heatmap
armstat-plot cpu cpus.csv --preset busy --chart bar --top 8
armstat-plot summary before.json after.json --preset freq \
  --label before --label after
armstat-plot report summary.json cpus.csv -o report.html
```

JSON is an interval-object array; NDJSON writes one complete object per line for
long captures; CSV uses summary/package/CPU/mixed rows by scope. All carry
`schema_version=9`, interval number, measured duration, and timestamps; loaders
accept version 9 only. Default JSON/CSV have common SUM fields; `--with-cpu` adds
18 common CPU fields; `-a`/`--all`/`-s all` add packages and all 80 fields; raw PMU
remains explicit. CSV requires a fixed layout: a capability change that alters
columns stops capture before the affected interval; restart CSV or use JSON/NDJSON.
`-o -` writes to stdout; command mode rejects it and stdout aliases. See
[JSON](docs/REFERENCE.md#json), [NDJSON](docs/REFERENCE.md#ndjson), and
[CSV](docs/REFERENCE.md#csv).

Plotting helpers are offline viewers for saved exports. JSON arrays, NDJSON, and
current CSV are detected by content; `--recover-tail` discards one truncated final
NDJSON record. `armstat-plot summary` plots summary exports, `armstat-plot cpu`
plots per-CPU exports, and `armstat-plot report` builds HTML. With no
`--preset`/`--y`, summary plots available `freq`/uncore, power, temperature, `ipc`,
and `busy_percent` (`Summary Overview`); CPU plots available `freq`,
`busy_percent`, and `ipc` (`CPU Overview`). Missing fields are skipped with a
warning.

`--chart` selects the rendering: `line` (default) draws time-series panels;
summary also supports `box` and `hist` distributions; CPU also supports
`heatmap` (CPU/group × time, all selected CPUs by default), `bar` (average
ranking with min–max whiskers), and `box` (per-CPU/group distributions).
Non-line charts are single-input, do not use `--smooth`, and append the chart
name to auto-generated file names.

Summary line charts with 1–5 panels place a legend beside each multi-series
panel; single-series panels omit legends. A 6–10 panel grid, panels with more
than 16 series, and CPU/group charts keep one shared legend.

Summary presets: `freq`, `power`, `temp`, `busy`, `ipc`, and `throttle` (same
fields/order as the overview; single input). CPU presets: `freq`, `busy`, `ipc`,
and `hotspot` (Busy%+Freq, top 8 by max Busy%; single input). `power` and `temp`
plot all available numeric slots; labels are `Power1`–`Power6` and `Temp1`–
`Temp16`. `--y`/`--y1` plus `--y2`..`--y10` add up to ten panels. Legacy
`power`/`temp` JSON fields remain selectable with `--y power`/`--y temp`; old CSV
`power`/temperature headers canonicalize to `power00`/`temp0`–`temp3`; MemBW and
energy are not canonical plot fields (legacy exports retaining `mem_bw` can still
select it explicitly). Multiple inputs enable comparison mode (strict fields,
elapsed or wall alignment, at most 4 inputs and 8 common CPUs). Full plotting rules:
[plotting exports](docs/REFERENCE.md#plotting-exports).

### HTML Reports

`armstat-plot report` builds a static, self-contained HTML report from saved
exports or an evidence bundle. It embeds Summary/CPU Overview SVG charts,
Summary distribution box plots, a CPU heatmap, metric cards (including Uncore,
per-power, and Temp), statistics tables, per-CPU statistics, warnings, and
provenance. No server, external scripts, or network is used. Pass one summary
export and one CPU export, or one combined export; comparison
reports are not supported. `--last`, `--sample-range`, `--start-time`/`--end-time`,
`-c/--cpu`, `--probe-json`, and `--smooth` filter or annotate the report. See
[HTML reports](docs/REFERENCE.md#html-reports). Inputs must have consistent
per-sample scope; a section without default overview fields is skipped with a
warning.

## Evidence Bundles and Automation

Machine-readable contracts are validated by five Draft 2020-12 schemas under
[schemas/](schemas/): list v2, interval v9, probe v2, diagnostics v1, and manifest
v1. `make schemas` regenerates them from `--list -f json`; `make schema-check`
(also run by `make test`) verifies them. `armstat --list -f json` is static
metadata; `--probe` reads live capabilities. See
[schemas/README.md](schemas/README.md) and
[probe and list contracts](docs/REFERENCE.md#probe-and-list-contracts).

Structured diagnostics and completeness checking:

```bash
armstat --diagnostics=json --require-complete -S -f json \
  -o capture.json -i 1 -n 5
```

`--diagnostics=json` writes JSON Lines on stderr (`diagnostic_schema_version: 1`)
with error/warning/info/debug events and a final result record; stdout remains the
normal data stream. `--require-complete` makes an interrupted bounded capture exit
1 with `runtime.incomplete_capture` instead of the default 0. See
[structured diagnostics](docs/REFERENCE.md#structured-diagnostics).

One-command evidence bundles:

```bash
armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
```

`--bundle DIR` writes a new directory containing the capture (NDJSON by default),
`probe.json`, `fields.json`, `version.txt`, and `manifest.json`; existing
directories are rejected and never overwritten. It is interval-only and conflicts
with `-o`, `--probe`, `--list`, `-D`, and command mode. Probe/fields/version failure
removes the directory; later failure keeps it with an error/interrupted manifest.
See [evidence bundles](docs/REFERENCE.md#evidence-bundles-and-automation).

MCP adapter (`armstat-mcp`) speaks newline-delimited JSON-RPC 2.0 over stdio and
exposes `armstat_list`, `armstat_probe`, `armstat_capture`, and `armstat_bundle`.
Run `armstat-mcp --self-test` for the hermetic self-test; capture/bundle require
bounded iterations, force JSON diagnostics/`--require-complete`, enforce timeouts,
and return structured errors. MCP has no `--with-cpu`/`-S`; use `show`/`hide`. See
[MCP adapter](docs/REFERENCE.md#mcp-adapter).

## Platform Limits and Troubleshooting

armstat is an interval sampler for ARM64 Linux servers; it does not replace
cpupower, lm-sensors, or perf, and is not a daemon, remote collector, time-series
database, or web dashboard. VM/container runs and host structural tests validate
contracts and portability only; confirm telemetry on each target model. See
[scope and boundaries](docs/REFERENCE.md#scope-and-boundaries).

Power discovery maps up to six `power_meter` hwmon devices to `power00`–`power05`;
uncore maps up to four UID slots; temperature maps up to 16 thermal/hwmon slots
(duplicate labels get `#2`; no cross-source deduplication, so one physical sensor
may occupy two slots). Memory bandwidth is not reported. Full discovery rules:
[sensor mapping](docs/REFERENCE.md#sensor-mapping-and-missing-data).

CPU IDs above 1023 are unrepresentable; armstat warns and samples representable
online IDs. `-c core`/`-c package` require readable Linux topology and re-resolve on
hotplug. Per-CPU IRQ needs a readable `/proc/interrupts` with the selected CPU's
column and one complete per-CPU count row; otherwise only that IRQ is unavailable.

For missing or unexpected data, start with:

```bash
armstat --probe
armstat --list
armstat -d -i 1 -n 2
```

`--probe` reports identity, topology, cpufreq, Busy/Idle policy, idle-state names,
uncore devices, power meters, temperature sensors, and open-only PMU results; it
conflicts with `-i`, `-n`, `-N`, `-l`, `-D`, command mode, and non-text/JSON
formats. `--list` is static metadata and conflicts with `--probe`, `-D`, command
mode, and non-text/JSON formats. Exact fields are in the
[probe and list contracts](docs/REFERENCE.md#probe-and-list-contracts).

## Development and Documentation

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux runtime checks
```

Target acceptance covers metadata, selection, probe/list, formats, signals,
diagnostics, bundles, resources, capability flags (FREQ, PMU, CPUIDLE, POWER, TEMP,
UNCORE), and the summary soak (`-S -a`). The resource monitor and soak are opt-in:
set `ARMSTAT_SOAK_ITERATIONS` to a positive value (CI uses 1000). See
[ARM64 target acceptance](docs/REFERENCE.md#arm64-target-acceptance).

On a non-ARM host, run host checks with `make O=/tmp/armstat-build test`; target
acceptance, NDJSON runtime, and real MCP data require ARM64 Linux; rendering needs
matplotlib and terminal tests need a PTY. See
[build and validation](docs/REFERENCE.md#build-and-validation).

- [Reference](docs/REFERENCE.md): architecture, formulas, full contracts,
  exports, plotting, diagnostics, bundles, schemas, MCP, builds, installation, and
  target acceptance.
- [schemas/README.md](schemas/README.md): schema validation examples and limits.
- `man armstat`; source-tree `AGENTS.md` for contribution rules.

The project is licensed under GPL-2.0; see [COPYING](COPYING).
