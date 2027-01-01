# armstat

<p align="center">
  <b>English</b> | <a href="README.zh-CN.md">简体中文</a>
</p>

`armstat` monitors ARM64 Linux servers in the style of `turbostat`: CPU
frequency, Busy/Idle, idle states, power and energy, temperature, PMU counters,
and IPC. It reads Linux `sysfs`, `procfs`, `hwmon`, and `perf_event_open()`
interfaces and exports timestamped text, JSON, NDJSON, or CSV. Plotting helpers,
JSON Schemas, structured diagnostics, one-command evidence bundles, and an
optional MCP stdio adapter are included for automation.

The initial target is **Huawei Kunpeng**. Other ARM64 systems may provide
compatible basic metrics. Each Kunpeng model needs
[target acceptance](docs/REFERENCE.md#arm64-target-acceptance) before deployment;
container tests alone do not establish hardware support.

## Quick Start

Build with a C compiler and `make` on ARM64 Linux, with `/proc` and `/sys`
mounted:

```bash
make
./armstat --probe
./armstat -i 1 -n 5
./armstat --with-cpu -i 1 -n 5
./armstat -a -i 1 -n 5
./armstat -S -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` shows which sources are available; `--probe -f json` writes the
schema-2 report as a JSON object. `--list -f json` writes list v2 metadata
(groups, fields, JSON paths, availability, PMU events, notes); `--bundle DIR`
writes a complete evidence directory. The default view (`armstat` or `-S`) prints
common SUM columns; `--with-cpu` adds the common CPU columns and rows; `-a`/
`--all` (same as `-s all`) selects every registered field, including MemBW, plus
package and CPU rows. Raw PMU counters remain explicit via `-p`/`-I` or `-s pmu`.
PMU/IPC usually requires root or a permissive
`/proc/sys/kernel/perf_event_paranoid`. Optional telemetry depends on the
server's interfaces and discovered sensor labels.

An installed build provides `armstat`, `armstat-plot-summary`,
`armstat-plot-cpu`, `armstat-mcp`, JSON Schemas under
`PREFIX/share/armstat/schemas`, and `man armstat`; plotting needs Python 3 and
matplotlib, while the collector and MCP adapter have no third-party Python
dependency. See the [reference](docs/REFERENCE.md) for builds, installation, and
full contracts.

## Reading the Output

Common columns are the default output; no extra flag or suffix is needed.
Human reading order is fixed:

- **SUM common**: `Freq`, `UncoreFreq`, `Busy%`, `IPC`, `Power`,
  `Temp0`...`Temp3` (discovered sensor slots), `LPI-0`...`LPI-N`
  (discovered cpuidle states, at most eight).
- **CPU common** (after the `CPU` row key): `Pkg`, `Core`, `Node`, `Freq`,
  `Min`, `Max`, `Governor`, `Boost`, `Busy%`, `IPC`, `LPI-0`...`LPI-N`.

`IPC`, `UncoreFreq`, temperature slots, and LPI states are present only when
available and discovered. The built-in views are:

| Mode | Rows and columns per interval |
|---|---|
| Default | One `SUM` row with the 17 common SUM columns |
| `-S`, `--summary` | Summary-only; same common SUM view by default |
| `--with-cpu` | No explicit `-s`: common SUM plus the 18 common CPU fields/rows, no package rows; with explicit `-s`: selected fields plus the 18 common CPU fields/rows (no common SUM); package rows follow the selection |
| `-s cpu` | CPU-only common shortcut: 18 common CPU fields/rows, without SUM |
| `-a`, `--all`, `-s all` | Full view: all 62 registered fields, including MemBW, plus package and CPU rows; raw PMU remains explicit |
| `-s ...` | Declarative union of the requested groups/fields; common defaults are not added; `-H` subtracts |
| `-S -a`, `-S --all`, `-S -s all` | Summary-only full view: all summary fields, including MemBW, with no CPU/package rows |

Selection is **declarative and order-independent**. Every `-s`/`--show` token
contributes to one union; repeated `-s` options can appear in any order and are
merged. `-H`/`--hide` always subtracts from the final selection, regardless of
where it appears; there is no first-`-s` reset, no hide restoration, and no
order-dependent `-H all` trick. A later `-a` does not re-enable fields hidden by
`-H`. `-H all` clears every field and raw PMU column, so normal sampling startup
fails with `runtime.no_output_columns` (structurally empty selections are
rejected during argument resolution; selections that can become empty only after
discovery, such as `-s temp` on a sensorless platform, fail the same startup
check after discovery). `--list`, `--probe`, and `-D` ignore view selection and
are not subject to this empty-selection error. To select a single metric, name
it explicitly, for example `-S -s energy`, `-S -s ipc`, or
`-S -s pmu -p cycles`.

`-a` and `--all` are the same full view as `-s all`: all 62 registered fields,
including MemBW, plus package and CPU rows. Raw PMU counters are not part of the
full view; request them with `-p`/`-I` or explicit `-s pmu` (`-s pmu` defaults
to `cycles,instructions` unless `-p` gives a custom list). `-a`/`--all`/`-s all`
can be narrowed with `-H`, for example `-a -H membw` or `-a -H cpu`. `-s
all,membw` remains accepted for compatibility but is redundant because `-s all`
already includes MemBW. `--with-cpu` is the common-CPU view, not the full view;
`-a` is not an alias for `--with-cpu`, and `--all` is valid (while `--export`
and `-O` are not).

Groups that select CPU rows (`cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`) add CPU rows; `-S` suppresses
CPU/package rows and keeps summary-only fields. `cpu` is the CPU-only common
shortcut, so `-S -s cpu`, `-S -s cpu_irq`, and `-S -s pkg` have no summary
fields and fail startup validation. The row-enabling groups behave as follows:
`-s freq` shows SUM and CPU frequency rows; `-s idle` shows SUM and CPU
Busy/Idle/IOWait/LPI plus the summary `TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%`
bounds; `-s ipc` shows SUM and CPU IPC using the cycles/instructions pair, with
no raw PMU columns; `-s pmu` shows SUM and CPU raw PMU; and `-s sysstat`/`-s irq`
shows summary CtxSw/IRQs/SoftIRQs plus CPU IRQ rows. `power`, `temp`, `membw`,
and `energy` are summary-only groups. `-s freq,idle` therefore includes CPU rows;
for a reliably narrow summary table use `-S -s freq` (typically under 80
columns, even with UncoreFreq) or `-S -s summary_freq_mhz,busy_percent`;
`-S -s freq,idle` is summary-only, but it adds the three busy-bound columns and
one column per discovered LPI state, so it is narrow only when few LPI states
exist.

`--with-cpu` with no explicit `-s` adds the 18 common CPU fields and rows to the
common SUM view, with no package rows. With an explicit `-s`, it adds only those
common CPU fields/rows to the selected fields; it does not add the common SUM
fields, and package rows follow the selected fields. `-S --with-cpu` therefore
equals the common SUM view, and `-S -s freq --with-cpu` is summary-only `Freq`.
`-s cpu --with-cpu` is the same CPU-only shortcut as `-s cpu`.

`-H` can hide groups or exact fields and always wins. `-H cpu` removes CPU rows
and all CPU-scope fields (summary and package rows may remain); `-H pkg` removes
package rows, all package-scope fields, and the CPU `Pkg` field; `-H pmu` hides
raw PMU columns while preserving IPC fields; `-H ipc` hides IPC fields while
preserving raw PMU columns; `-H membw` hides MemBW; `-H all` hides everything
and fails normal sampling startup as described above. For example, both
`-a -H freq` and `-H freq -a` hide Freq, and `-a -H cpu` keeps summary and
package rows without CPU rows or CPU fields.

`-J` adds `Energy` to any selected view (default, explicit `-s`, `-a`/`--all`,
`-s all`, or `-S`), and `-H energy` removes it. `-p` appends the requested raw
PMU counters; a custom list containing both literal `cycles` and `instructions`
also computes IPC where IPC fields are selected (for example in the default
common view), while keeping the requested raw columns and adding no extra
events. A single-event or nonliteral list such as `-p cycles` does not compute
IPC. `-I` adds summary and CPU IPC fields plus raw cycles/instructions, supplying
any missing baseline event. `-s ipc` selects summary and CPU IPC without raw
counts; `-s pmu` selects raw PMU without IPC fields; `-H pmu` and `-H ipc`
separate the two. Without an explicit `-s`, `-p` and `-I` keep common SUM
columns and include common CPU rows (unless `-S`, `-H cpu`, or `-H all`
suppresses rows, or `-H pmu` removes the raw PMU trigger); with an explicit
`-s`, they add the requested PMU/IPC columns to that selection. `-P` disables perf-backed
collection and conflicts with explicit PMU/IPC requests (`-I`, `-p`, `-s
ipc`/`-s pmu`, or IPC fields, even when hidden), but is compatible with
`-a`/`--all`/`-s all`/`--with-cpu`; IPC is then unavailable and no raw PMU is
collected. `-D` ignores view selection, is compatible with `-a`/`--all`/`-s
all`/`-P`/`-H all`, and conflicts with explicit PMU/IPC requests.

Summary idle bounds and CPU IRQ are uncommon. `-s idle` includes the summary
`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` fields and CPU Busy/Idle/IOWait/LPI rows;
`-S -s idle` keeps only the summary table. `-s sysstat`/`-s irq` emits summary
CtxSw/IRQs/SoftIRQs plus CPU `IRQ` rows; `-S -s sysstat` emits only the summary
fields. Use `-s cpu_irq` for the exact CPU IRQ field (with CPU rows); `-s IRQ`
selects the `sysstat` group because group aliases take precedence over labels.
`-a`/`--all`/`-s all` include the summary fields and CPU IRQ; default, `-S`, and
`--with-cpu` do not.

Uncommon fields are not part of the default views. Select them explicitly:

- **SUM uncommon**: `Idle%`, `IOWait%`, `TotlBusy%`, `AnyBusyMin%`,
  `AnyBusyMax%`, `Energy` (`-J` adds it), `MemBW` (`-a`/`--all`/`-s all` include
  it), `CtxSw`, `IRQs`, `SoftIRQs`.
- **CPU uncommon**: `LPI-0_usage`...`LPI-N_usage`, `Idle%`, `IOWait%`, and
  `IRQ` (`cpu_irq`).
- **Package**: all six package-scope fields (`Pkg`, `Freq`, `Busy%`, `Idle%`,
  `IOWait%`, `CPUs`) are uncommon; request package rows with `-s pkg`,
  `-s package`, an exact package field, or `-a`/`--all`/`-s all`.

`-S` emits only summary-scope fields and suppresses CPU/package rows. `-S`
alone is the common SUM view; `-S -a`, `-S --all`, and `-S -s all` emit all
summary fields, including MemBW. `-S -s freq`, `-S -s idle`, `-S -s ipc`,
`-S -s sysstat`, and `-S -s all` emit only their summary fields. A selection
that leaves no summary field under `-S` (for example `-S -s cpu`,
`-S -s cpu_irq`, or `-S -s pkg`) fails startup validation. A selection that can
become empty only after platform discovery (for example `-S -s temp` without
sensors, or `-s uncore_freq` without an uncore source) also fails startup with
`runtime.no_output_columns`.

Common fields are tagged `common: true` in `--list -f json`; group metadata
also carries `enables_cpu_rows`, `included_in_all`, and `opt_in`, and note 2
describes the declarative selection and group-to-row rules. The full registry
order and view matrix are in the
[column selection contract](docs/REFERENCE.md#column-selection).

The first periodic result follows one complete interval. `-n 1` measures one
interval and exits; `-n 0` runs until interrupted. The default interval is one
second; the accepted range is `0.000001`–`31536000` seconds. Rate formulas use the
measured window, which can differ from the requested interval.

When only `SUM` is emitted, text uses one timestamped data row per interval.
Other views use interval blocks with timestamps and measured duration. Text
timestamps retain the date and timezone at millisecond precision. Headers
include units; `CtxSw[/int]`, for example, means a count over the interval when
that uncommon field is selected. `-q` hides only the startup banner;
`--quiet-all` also hides headers,
timestamps, and interval markers. In an interactive terminal with a reported
height and width, headers repeat automatically according to the screen height.
`-N N` overrides this with a repeat every N samples; `-N 0` disables automatic
repeats. Redirected or piped output, or a terminal with no usable dimensions,
prints headers only at startup and on layout changes unless `-N N` is set.

**Narrow terminals:** the default columns are not reduced. With eight discovered
LPI states, the default SUM table is about 163 columns wide; `--with-cpu` and
`-s cpu` CPU rows are about 185, and `-a`/`--all`/`-s all` (all 62 fields plus
package rows) is substantially wider. Reliable narrow recipes are `-S -s freq`
(typically under 80 columns, even with UncoreFreq) and
`-S -s summary_freq_mhz,busy_percent`. `-S -s freq,idle` is useful when the
platform exposes few LPI states; it adds the three summary busy-bound columns
plus one column per discovered LPI state, so eight states make it much wider.
When interactive TTY text with automatic headers exceeds the terminal width,
armstat prints a one-time stderr hint (an `info` JSON line with
`--diagnostics=json`) recommending `-S -s freq` or `-s`/`-H` to choose fewer
columns; help also mentions `-S -s freq,idle` for few LPI states.
Pipes/redirection, explicit `-N`, and `--quiet-all` do not prompt. `-S -s ...`,
exact field IDs, or `-H` can reduce width further.

`SUM` combines fields with different scopes:

| Field family | Meaning |
|---|---|
| Frequency, Busy/Idle | Averages across valid selected CPUs |
| LPI states | Each state's average, requiring valid data from every selected CPU |
| PMU | Sum of selected CPUs' interval counts, requiring all CPU groups to be valid |
| System counters | Global interval counts |
| Power, temperature, memory bandwidth | Platform sources with their own sensor scope; summary temperature uses slots 0–3 |

Package rows are hidden in the default and `--with-cpu` views; request them
with `-s pkg` (or `package`), an exact field such as `pkg_freq_mhz`, or
`-a`/`--all`/`-s all`. All package-scope fields are uncommon. Package rows group
selected CPUs by physical package ID. CPU rows use real Linux CPU IDs and are sorted by ID; package
topology remains available for CPU identification and plotting.

### Important measurements

| Field | Unit | Selection | Interpretation |
|---|---|---|---|
| `Freq`, `UncoreFreq` | MHz | Common SUM; CPU `Freq` common | Current frequency sample; UncoreFreq is summary-only |
| `Min`, `Max`, `Governor`, `Boost` | MHz, text, bool | CPU common | Configured limits, governor, and boost |
| `Busy%`, `IPC` | %, instructions/cycle | Common | Utilization; IPC is instructions divided by cycles |
| `Idle%`, `IOWait%` | % | Uncommon: `-s idle` or `-s all` (`-S` for summary only) | Interval utilization and I/O-wait accounting |
| `TotlBusy%` | % | Uncommon: `-s idle` or `-s all` (`-S` for summary only) | Sum of valid selected CPU `Busy%`, range 0..N*100 (N = valid selected CPUs); software approximation of turbostat `Totl%C0` |
| `AnyBusyMin%`, `AnyBusyMax%` | % | Uncommon: `-s idle` or `-s all` | Strict bounds on at-least-one-valid-selected-CPU busy: `max(valid selected CPU Busy%)` and `min(100, TotlBusy%)`; no exact ARM64 `Any%C0` equivalent |
| `LPI-N` | % | Common when discovered | State N's cpuidle time increment divided by the interval |
| `LPI-N_usage` | /s | Uncommon: `-s idle-usage` or `-s all` | Per-CPU state entry-count increment per second |
| `Power` | mW | Common | Package sensor power |
| `Energy` | J | Uncommon; `-J` adds to common views | Estimated interval energy alongside power |
| `Temp0` ... `Temp3` | °C | Common when discovered | Summary sensor slots 0–3 |
| `MemBW` | MiB/s | Included by `-a`/`--all`/`-s all`; explicit `-s membw`/`-s mem_bw` | Rate from a platform memory-read byte counter |
| `CtxSw`, `IRQs`, `SoftIRQs` (summary) | count/interval | Uncommon: `-s sysstat` or `-s all` | Summary interval counts from `/proc/stat`, not per-second rates |
| `IRQ` (per-CPU) | count/interval | Uncommon: `-s sysstat`/`-s irq`, `-s cpu_irq`, or `-s all` | Per-CPU `/proc/interrupts` interval delta; distinct from summary `IRQs` |
| Raw PMU | count/interval | Explicit `-p`, `-I`, or `-s pmu` | Selected event deltas; not in `-a`/`--all`/`-s all` |

`TotlBusy%` is the sum of `Busy%` over valid selected CPUs (0..N*100, where N is
the number of valid selected CPUs). `AnyBusyMin%` is the maximum `Busy%` over
valid selected CPUs; `AnyBusyMax%` is `min(100, TotlBusy%)`. The fraction of time
with at least one valid selected CPU busy lies between those strict bounds. Only
CPUs with valid `Busy%` participate, and no valid CPU makes all three fields
unavailable. These are software estimates
from per-CPU `Busy%`, not hardware C0. ARM64 has no generic equivalent of the
Intel package `MSR_PKG_ANY_CORE_C0_RES` used by turbostat `Any%C0`, so armstat
reports lower/upper bounds instead of fabricating a single exact Any value.

Per-CPU `IRQ` (`cpu_irq`) is distinct from summary `IRQs`: it sums that CPU's
`/proc/interrupts` column across interrupt rows and reports the interval delta.
Summary `IRQs` remains the global `/proc/stat` `intr` delta; the two are not
guaranteed to match. If `/proc/interrupts` is unreadable, lacks a selected
CPU's column, or has no complete per-CPU count row, per-CPU IRQ is unavailable
for the affected CPU(s); startup and other fields are unaffected.

`Freq` is a point sample, including at `SUM` and package scope. It is not an
interval-average or busy frequency. Display precision does not imply sensor
accuracy. Full [sources and formulas](docs/REFERENCE.md#metric-invariants-and-sources)
are maintained in the reference.

`Temp0`–`Temp3` are summary slots 0–3 (stable IDs `temp_vdie0`–`temp_vdie3`).
Runtime text headers use the discovered sensor label (sanitized and truncated
to 31 bytes, falling back to `TempN`), while JSON/CSV keys remain
`temp0`–`temp3`. Temperatures are reported only in summary sensor slots; armstat
does not report per-CPU or per-core temperature. See
[sensor discovery and missing data](docs/REFERENCE.md#sensor-mapping-and-missing-data).

### Busy/Idle and LPI

The default `--busy-source auto` uses `/proc/stat` on every CPU, including
`nohz_full` CPUs. `Busy%` is common, while `Idle%`, `IOWait%`, `TotlBusy%`,
`AnyBusyMin%`, and `AnyBusyMax%` are uncommon (select them with `-s idle` or
`-s all`; use `-S -s idle` for summary only). Idle% includes iowait, so
`Busy% = 100 - Idle%` and `IOWait%` is an explanatory subset rather than a third
bucket; short intervals can show
`USER_HZ` quantization, so use about one second. `--busy-source schedstat` is a
diagnostic option with per-CPU procstat fallback: task runtime settles at context
switches, so ongoing execution can be missing. `task-clock` is its compatibility
alias. See [Busy/Idle and LPI](docs/REFERENCE.md#busyidle-and-lpi).

Each LPI state reports its own sysfs interval statistic, independent of `Idle%`
and other columns; hiding a state does not redistribute time, and there is no
default `IdleGap` column. cpuidle settles time on state exit, so a long idle
period can report zero earlier and over 100% on exit; values are preserved and
software accounting does not prove hardware depth. States 0–7 are exposed;
`--probe` names up to 16 discovered states. Unavailable states are independent;
recovered counters need a new baseline. Values are `-` in text, `null` in
JSON/NDJSON, empty in CSV; without cpuidle, LPI is hidden and Busy/Idle works.
Startup fails if the selected view leaves only CPU row IDs without data columns.


## Common Commands

```bash
armstat -n 1                           # One complete interval (common SUM)
armstat -D                              # Immediate raw proc/sysfs snapshot
armstat -q -- sleep 2                    # One interval around a command
armstat --with-cpu -i 1 -n 10          # Common SUM + common CPU rows
armstat --with-cpu -c 0,1,4-7          # Common CPU view for selected CPUs
armstat --with-cpu -c 0..3             # Same range as 0-3
armstat --with-cpu -c core             # One representative online CPU per core
armstat --with-cpu -c package          # One representative online CPU per package
armstat -s cpu                         # CPU common columns/rows without SUM
armstat -s cpu,freq,idle                # SUM and CPU rows for chosen metrics
armstat -s freq,idle                    # SUM + CPU frequency/utilization/LPI rows
armstat -s idle                         # SUM busy bounds + CPU Busy/Idle/IOWait/LPI
armstat -S -s idle                      # Summary Busy/Idle/IOWait + Totl/Any bounds
armstat -s sysstat                      # Summary CtxSw/IRQs/SoftIRQs + CPU IRQ rows
armstat -S -s sysstat                   # Summary CtxSw/IRQs/SoftIRQs only
armstat -s cpu_irq                      # Per-CPU IRQ only (CPU rows)
armstat -S -s freq                      # Narrow summary
armstat -S -s summary_freq_mhz,busy_percent  # Minimal narrow summary
armstat -S -s freq,idle                 # Summary; busy bounds + LPI add columns
armstat -s freq-config                 # CPU frequency limits, governor, boost
armstat -s idle-usage                  # CPU idle-state entries per second
armstat --all                          # Full view: all 62 fields + package rows (MemBW included)
armstat -a -H membw                    # Full view without MemBW
armstat -a -H cpu                      # Full view, summary + package rows only
armstat -a -H pkg                      # Full view without package rows/fields
armstat -s pkg_freq_mhz                 # Package frequency only
armstat -s power,temp                   # Power and temperature
armstat -s temp                         # Summary temperature slots
armstat -H temp                         # Hide temperature
armstat -H ipc                          # Hide IPC fields, keep raw PMU if requested
armstat -H pmu                          # Hide raw PMU, keep IPC fields if selected
armstat -P                             # Disable perf-backed PMU collection
armstat -s ipc                          # SUM and CPU IPC, no raw PMU columns
armstat -s pmu                          # Raw PMU (cycles,instructions by default)
armstat -p cycles,instructions          # Raw counts + IPC where IPC fields are selected
armstat -p cycles                       # Raw cycles only (no IPC)
armstat -I                             # Add IPC + raw cycles/instructions
armstat -J                             # Add Energy to the selected view
armstat -S -s energy                    # Only summary Energy
armstat -S -s ipc                       # Only summary IPC
armstat -S -s pmu -p cycles             # Only summary raw cycles
```

`-c`/`--cpu` filters sampling resources and CPU-derived `SUM` values, not just
displayed rows; platform sensors and global counters keep their own scope. It
accepts real CPU IDs/ranges such as `0,1,4-7` or `0..3` (both range spellings are
equivalent; mixing separators is rejected), or the standalone keywords `core`
and `package` (case-insensitive, surrounding whitespace allowed, must be used
alone). `core` selects the first online CPU per `(package, core)` and `package`
selects the first online CPU per package, in ascending CPU ID order, using Linux sysfs
topology; selection is resolved during inventory initialization and re-resolved
after hotplug. `-c core` is accepted during parsing (so `--list -c core` works),
but normal sampling requires readable Linux topology and fails with
`cpu.keyword_topology` otherwise. Mixing a keyword with other tokens reports
`cpu.keyword_mixed` (`must be used alone`); malformed ranges or IDs report a
short error with a `Next:` hint. The default summary covers selected CPUs and
stays visible with common CPU rows (`--with-cpu -c 0-3`); `-s cpu` stays
CPU-only, and `-S --cpu ...` gives a filtered summary alone. See
[column selection](docs/REFERENCE.md#column-selection) for full rules.

Group names are case-insensitive and take precedence over exact stable IDs,
which take precedence over text/JSON aliases. Shared aliases do not expand row
scopes. Groups with `enables_cpu_rows` (`cpu`, `core`, `numa`, `freq`,
`freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`) enable CPU rows
when selected; `-S` suppresses CPU/package rows and keeps summary-only fields.
`freq` selects current frequency/UncoreFreq; `freq-config` selects
Min/Max/Governor/Boost; `idle` selects LPI residency, Busy/Idle/IOWait, and the
summary Totl/Any busy bounds; `idle-usage` selects per-CPU state-entry rates;
`sysstat` selects summary CtxSw/IRQs/SoftIRQs plus per-CPU `IRQ` rows; `power`,
`temp`, `membw`, and `energy` are summary-only groups. `-s all` includes
everything, including MemBW, package rows, and CPU rows; `--with-cpu` adds only
the common CPU fields/rows. `-H` always subtracts, so `-a -H membw` and
`-H membw -a` are equivalent; `-a -H freq` and `-H freq -a` both hide Freq.
Slow configuration refreshes share cpufreq reads under a time budget, with
failed/expired values unavailable and `-d` reporting refresh time, sweep
duration, and data age. `MemBW` is included by `-a`/`--all`/`-s all` and can
also be selected explicitly with `-s membw` (or `mem`) or `-s mem_bw`; default,
`-S`, and `--with-cpu` omit it.

Use `armstat --list` for field IDs, scopes, units, text labels, JSON keys,
column groups, common flags, group metadata, and PMU names. Text field rows use
a leading `*` for common fields (`* marks default/common fields (same as JSON
"common": true).`), include `groups=`, and the footer states that `-a`/`--all`
and `-s all` select all registered fields and package rows including MemBW,
that raw PMU stays explicit (`-p`/`-I` or `-s pmu`), and that `--cpu` accepts
IDs/ranges or `core`/`package`. `--list -f json` emits `list_schema_version: 2`
with group objects (`name`, `aliases`, `description`, `field_group`,
`row_group`, `enables_cpu_rows`, `included_in_all`, `opt_in`), field metadata
(`id`, `scope`, `type`, `unit`, `label`, `json_key`, `json_path`,
`description`, `availability`, `common`, `groups`), PMU event metadata, and
nine notes. The registry currently has 62 fields (35 common): package 6,
summary 27 (17 common, 10 uncommon), and CPU 29 (18 common, 11 uncommon); there
are 16 column groups, 17 PMU events, and 9 notes. `membw` has
`included_in_all: true` and `opt_in: false`; `pmu` has `included_in_all: false`
and `opt_in: true`; `all` has `included_in_all: false` and
`enables_cpu_rows: false`. Note 2 covers declarative/union selection, `-a`/
`--all`/`-s all` including MemBW, `--with-cpu`, `-S`, `-H` (including `-H all`),
and CPU-row groups; note 5 covers raw PMU selection via `-p`/`-I`/`-s pmu`; note
7 covers `included_in_all`/`opt_in` and MemBW in all; note 8 covers the common
default, `-S`, `--with-cpu`, and `-a`/`--all`/`-s all` including MemBW with raw
PMU explicit. Fields are ordered package, summary, then CPU, with common fields
before uncommon fields in each scope. `armstat --help` has been rewritten around
a short purpose line, `Common tasks` examples, a declarative selection
paragraph, grouped `Sampling`/`Views`/`Metrics`/`Output`/`Automation`/`Discovery and help`
sections, notes (including `--all` vs `--with-cpu`, `-H all`, narrow-terminal
guidance, command/probe/list/bundle/diagnostics rules), and the column-group
list; it also documents short-option case sensitivity and long-option spelling
variants. See
[probe and list contracts](docs/REFERENCE.md#probe-and-list-contracts) for the
full v2 metadata contract.

### Command Mode and Raw Snapshots

`armstat [options] -- command [args...]` measures one interval around the
command's execution, including collection, launch, and wait overheads. Statistics
cover selected CPUs and platform sources, not only the command's process, and go
to stderr by default while the command keeps stdout and stderr. With `-f json`,
`ndjson`, or `csv`, use `-o FILE`; otherwise statistics and child stderr share a
stream. Explicit `-i`, `-n`, `-D`, `--probe`, and `-l` conflict with command mode.

Initialization failure (including a stop request during initialization) prevents
execution and reports the interruption. Statistics are emitted even when the
command fails, and armstat returns its exit code: 127 not found, 126 other exec
failure, or 128 plus signal number; monitoring/output failure returns 1. INT,
TERM, and QUIT are forwarded to the command's process group; HUP is forwarded
unless both sides inherited SIG_IGN (for example under `nohup`). Foreground
terminal access and shell job control are preserved. `-o -` and paths resolving
to stdout (`/dev/stdout`, `/dev/fd/1`, `/proc/self/fd/1`) are rejected in command
mode; omit `-o` or use `-o FILE`.

`-D`/`--dump` immediately prints one diagnostic text snapshot without waiting for
an interval: cumulative counters and current sensors with units, no deltas or
percentages. `-c` limits CPUs; view/field selections do not restrict it. It is
compatible with `-a`/`--all`/`-s all`, `-P`, and `-H all` because it ignores
column selection. Its temperature section prints `temperature_policy`, then a
`Slot Label Temperature[mC] Source` table when sensors exist. It cannot be
combined with a command, explicit `-i`/`-n`, `--probe`, `-l`, non-text formats, or
explicit PMU/IPC requests (`-p`, `-I`, `-s pmu`, `-s ipc`, or IPC fields); `-q`
and `-N` do not alter the body. See the
[output contract](docs/REFERENCE.md#output-contract).


### Unattended Captures and Signals

Interval mode handles INT, TERM, HUP, and QUIT gracefully. INT, TERM, and QUIT
stop the capture even when a non-interactive background shell ignored them; an
inherited HUP ignore is preserved so `nohup`-style runs keep going. A stop
request interrupts the wait; an interval already collecting/outputting completes
first, then completed output is flushed and a JSON array closed. NDJSON and CSV
keep only complete flushed records (CSV may be empty). An unbounded capture
(`-n 0`) exits 0 after a stop request; a bounded capture interrupted before N
intervals also exits 0, writes completed samples, and reports on stderr:

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

The count can be 0 (JSON is then `[]`); check this diagnostic or the sample count
when a complete bounded capture matters. `-o -` writes statistics/discovery metadata to
stdout; command mode rejects it and stdout aliases. See
[signals and partial captures](docs/REFERENCE.md#signals-and-partial-captures).


### For turbostat Users

Canonical aliases are `-a`/`--all` (full view), `--with-cpu` (common CPU view,
long option only), `-n`/`--num-iterations`, `-N`/`--header-iterations`,
`-S`/`--summary`, `-J`/`--joules`, `-o`/`--out`/`--output`, and `-D`/`--dump`.
Long options are case-insensitive and treat `-` and `_` as equivalent, so
`--Summary`/`--summary`, `--with-cpu`/`--with_cpu`,
`--num-iterations`/`--num_iterations`, `--quiet-all`/`--quiet_all`/`--no-headers`,
and `--out`/`--output` all work. Short options are case-sensitive: `-s` show vs
`-S` summary, `-p` PMU vs `-P` no-perf, `-d` debug vs `-D` dump, and `-a` all;
`-?` also prints help. `--all` is valid and is the full view; `--with-cpu` is
the common CPU view; `--export` and `-O` are rejected. Unknown options produce a
short two-line error with a spelling suggestion when available (for example
`Error: unrecognized option '--summry'` followed by `Next: did you mean
'--summary'? Run 'armstat --help' for all options.`) instead of the full help;
JSON diagnostics mode reports the same as a `cli.unrecognized_option` JSON error
plus result. `-P`/`--no-perf` disables PMU collection and perf probing in
`--probe`; explicit PMU/IPC requests conflict with it, while `-a`/`--all`/
`--with-cpu` do not. Probe is available only as `--probe`. Busy/Idle source
selection is unchanged.

armstat retains its own field groups, formats, and one-second default; it is
not a fully compatible replacement. `-a`/`--all` and `-s all` select every
registered field, including MemBW, plus package and CPU rows; raw PMU remains
explicit via `-p`/`-I` or `-s pmu`. `--with-cpu` adds only the common CPU fields
and rows. Groups `freq`, `idle`, `pmu`, `sysstat`, and `ipc` select CPU rows
unless `-S` is used; use `-S -s freq` for a narrow summary table and
`-p cycles,instructions` when raw cycles/instructions should also compute IPC
in a view where IPC fields are selected (`-p cycles` alone does not).
Read familiar-looking fields as follows:

| turbostat concept | armstat meaning |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` is a current sysfs sample, not an interval or busy frequency |
| Hardware C0 `Busy%` | Default `Busy%` uses software `/proc/stat` accounting |
| `Totl%C0` | `TotlBusy%` sums valid selected CPU `Busy%`; a software approximation, not a package MSR |
| `Any%C0` | No generic ARM64 equivalent of Intel's package `MSR_PKG_ANY_CORE_C0_RES`; armstat reports strict `AnyBusyMin%`/`AnyBusyMax%` bounds, not an exact hardware Any |
| `IRQ` | Summary `IRQs` is the global `/proc/stat` `intr` delta; per-CPU `IRQ` (`cpu_irq`) sums `/proc/interrupts` per-CPU columns and is a different measurement |
| Idle residency | `LPI-N` is a separate cpuidle interval statistic; its sum need not equal `Idle%` |
| Power in W / energy in J | `Power` uses mW; `-J` adds estimated interval `Energy[J]` alongside power |

### PMU

```bash
armstat -p cycles,instructions   # Raw cycles/instructions + IPC
armstat -p cycles                # Raw cycles only (no IPC)
armstat -p cache-misses,branches
armstat -p 0x11
```

Common views (default, `-S`, `--with-cpu`, `-a`/`--all`, `-s all`, and
`-s cpu`) attempt IPC using `cycles,instructions`; automatic IPC adds neither
raw counter columns nor CPU rows (N selected CPUs need 2N perf descriptors). If
any CPU event group cannot initialize, automatic IPC is hidden and counters
closed, silently unless `-d` is enabled. `-H ipc` hides IPC fields and prevents
automatic IPC collection when no raw request remains; explicit raw requests
(`-p`/`-I`/`-s pmu`) still show raw columns, and `-H pmu` hides only those raw
columns while keeping IPC fields if selected. `-P` disables perf-backed
collection; it conflicts with explicit PMU/IPC requests but is compatible with
`-a`/`--all`/`--with-cpu`, where IPC becomes unavailable and no raw PMU is
collected. Per-CPU `IRQ` is not a PMU event: it comes from `/proc/interrupts`
and does not use perf descriptors.

`-p` selects raw event counts and appends raw PMU columns to the selected view.
A custom list that contains both literal event names `cycles` and `instructions`
(comma-separated, with optional spaces around commas) also displays IPC where
IPC fields are selected (for example in the default common view); the requested
raw cycles/instructions columns remain shown and no extra events are appended or
automatic PMU discovery started. In an explicit `-s` selection that does not
include IPC, the pair adds raw columns only; add `-I` or select IPC fields to
display IPC. A list without both names (`-p cycles`, `-p instructions`, or
`-p 0x11,instructions`) does not compute IPC; add `-I` or explicitly select IPC
to request it, which supplies the missing baseline event. `-I` adds summary and
CPU IPC fields plus raw cycles/instructions. Without an explicit `-s`, `-p` and
`-I` keep common SUM columns and include common CPU rows (unless `-S` suppresses
them), so `-p cycles` shows raw cycles plus common SUM/CPU columns without IPC,
while `-p cycles,instructions` also includes IPC. `-s ipc` selects SUM and CPU
IPC without raw counts; `-s pmu` selects raw PMU (default `cycles,instructions`
unless `-p` gives a custom list); `-s cpu_ipc` selects CPU IPC. `-H ipc` hides
IPC fields while leaving requested raw PMU visible; `-H pmu` hides raw PMU while
leaving selected IPC fields visible. `-H all` clears every field and raw PMU
column and fails normal sampling startup with `runtime.no_output_columns`, even
when combined with `-a`, `-s`, `-J`, `-I`, or `-p`. If PMU initialization fails
for a custom `-p` list, explicit-`-p` diagnostics still apply and the selected
raw/IPC columns remain unavailable; later invalid reads likewise keep IPC as
`-`, `null`, or empty cells, preserving CSV layout.

Raw events require `0x`/`0X` plus hexadecimal digits within 64 bits; unknown or
duplicate names and lists over 16 events are rejected, while known events that
cannot be opened stay visible as unavailable. `mem-read`/`mem-write` count retired
loads/stores, not bytes; optional events depend on the CPU. Reduce CPUs/events if
perf groups exceed hardware or descriptor capacity. A group can open but never
run when it exceeds PMU counters or is blocked by another perf user; armstat warns
after two consecutive unscheduled intervals of the same kind, once per episode,
with independent all-CPU/partial diagnostics. Explicit requests warn without
`-d`; automatic IPC only with `-d`; baseline reads are not classified. Explicit
failures name likely causes (permissions, descriptor limit, unavailable
CPU/event, unsupported event); automatic IPC reports only with `-d`. Full rules:
[PMU reference](docs/REFERENCE.md#pmu).

## Export and Plot

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat -S -f ndjson -o summary.ndjson -i 1
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat --all -f json -o full.json -i 1 -n 60
armstat-plot-summary summary.json --preset freq
armstat-plot-cpu cpus.csv --preset busy --top 8
armstat-plot-cpu cpus.csv --preset freq --cpu-filter 0-3
armstat-plot-cpu cpus.csv --group-by node --y busy --top 8
armstat -S -s idle -f json -o idle.json -i 1 -n 60
armstat-plot-summary idle.json --preset busy-bounds
armstat -s sysstat -f json -o sysstat.json -i 1 -n 60
armstat-plot-cpu sysstat.json --preset irq --top 8
armstat-plot-summary before.json after.json --preset freq \
  --label before --label after
armstat-plot-cpu before.csv after.csv --y busy --cpu-filter 0-3 \
  --start-time 2026-03-28T10:40:00+08:00 \
  --end-time 2026-03-28T10:45:00+08:00
```

`-o`/`--out`/`--output` writes statistics to a file. JSON is an interval-object array;
NDJSON writes and flushes one complete object per line for long captures/live
consumers; CSV uses summary, package, CPU, or mixed rows by scope. All carry
`schema_version=9`, interval number, measured duration, and timestamps; loaders
accept version 9 only. `-o -` writes to stdout; command mode rejects it and
stdout aliases. Default JSON has only `summary`, with common SUM fields in
registry order (`freq`, `uncore_freq`, `busy_percent`, `ipc`, `power`,
`temp0`...`temp3`, `lpi0`...`lpi7`, as available); default CSV has `Scope=SUM`
and the same fields. `--with-cpu` adds `cpus` with the 18 common CPU fields and
no packages. `-a`/`--all`/`-s all` add `packages` and `cpus` with every
registered field, including MemBW and package rows; raw PMU columns still
require `-p`/`-I` or `-s pmu`. Default JSON/CSV omit `idle_percent`,
`iowait_percent`, `total_busy_percent`, `any_busy_min_percent`,
`any_busy_max_percent`, `energy`, `mem_bw`, `ctx_switches`, `interrupts`,
`soft_interrupts`, CPU `lpi*_usage`, CPU `idle_percent`/`iowait_percent`,
and CPU `irq`; select them explicitly (`-J` adds Energy, `-s idle` adds busy
bounds, `-s sysstat` adds summary counters and CPU IRQ, `-a`/`--all`/`-s all`
adds everything including MemBW).

CSV requires a fixed layout: a capability change altering columns stops capture
before the affected interval with a nonzero exit; restart CSV or use JSON/NDJSON.
Existing outputs open only after initialization and baseline collection; later
failures retain the written prefix; a new capture overwrites the target.

Plot loaders detect JSON arrays and NDJSON by content. `--recover-tail` discards
one final unterminated record and reports it on stderr (JSON/CSV reject it);
complete malformed records and earlier corruption remain errors. `--sample-range
START:END` limits retained samples; `--cpu-filter` also limits CPU series.
Use `--list-fields` (and `--list-cpus` for CPU plots) on a single input to
inspect usable series. `--cpu-filter` accepts CPU IDs/ranges such as `0,1,4-7`
or `0..3` (ascending only; reversed ranges, empty items, mixed separators within
a range, and IDs above 1023 are rejected) and warns while skipping requested IDs
absent from the export. For a single input, standalone `core` or `package`
selects the first CPU per package/core from exported topology; keywords cannot
be mixed with IDs and are rejected for comparisons.
Multiple inputs overlay captures; repeat `--label` once per input (defaults to
stems, duplicates numbered). `--start-time`/`--end-time` select a closed
wall-clock window (ISO 8601 with offset or naive local time, or Unix seconds)
after `--sample-range`. Whole-second end bounds (integer Unix seconds or ISO
without fractional seconds) include that entire second, an ISO date-only end
covers the whole local calendar day, fractional end bounds remain exact instants,
and `--start-time` remains exact. Summary comparisons need identical resolved
fields or presets; a summary input with no numeric data for a field in the
selected window/CPUs is skipped with a warning naming it, and a requested field
with no data in any input is an error. CPU comparisons overlay the intersection
after `--cpu-filter`, warning about missing requested IDs. CPU plots allow at
most 8 CPUs or groups by default (`--max-cpus N` raises the limit) for single,
grouped, and comparison
plots; each CPU or group can draw up to two lines with `--y2`. Comparisons over
the limit error instead of warning, and `--top` output must also fit.
`--group-by`/`--top` are single-input only, and non-default `--rank-by` requires
`--top` (so it is rejected for comparisons). Comparison names start with
`compare__`, while a single input keeps its name and legend
unless `--label` is given. Large plots preserve extrema and gaps;
ranking/smoothing use all selected samples. Series with at most 20 finite points
get circle markers, and single/zero-span axes get an explicit range (time ±1 s,
sample ±0.5), so one-sample captures remain visible; comparison ranges cover all
inputs. Comparison colors identify the metric (summary) or CPU (CPU) across
inputs, while line styles on both axes
distinguish inputs (`-`, `--`, `:`, `-.`; right-axis lines are thinner and
lighter); single-input styling and legend labels are unchanged. Styles repeat
after four inputs and CPU colors after 20 CPUs, so split very large comparisons
or rely on labels.

Plot presets resolve against fields actually exported: `freq`, `power`, `temp`,
and `power-temp` work with default common exports when their sources exist;
summary `idle-lpi` requires `Idle%` plus exported LPI state fields, `busy-bounds`
requires the three busy-bound fields, and `sysstat` requires
`CtxSw`/`IRQs`/`SoftIRQs` (plus MemBW when exported). Capture them with
`-s idle` and `-s sysstat` (or `-a`/`--all`/`-s all`, which include MemBW and
package rows as well). CPU presets are `freq`, `idle`, `busy`, `iowait`, `ipc`,
and `irq`: `freq`/`busy` work with `--with-cpu` common CPU rows, `idle`/`iowait`
need CPU idle fields (`-s cpu,idle` or `-a`/`--all`/`-s all`), `ipc` needs PMU
events (`-p cycles,instructions --with-cpu`), and `irq` needs per-CPU IRQ rows
(`-s sysstat` or `-a`/`--all`/`-s all`). Temperature is summary-only: CPU rows
never carry it, so `armstat-plot-cpu --preset temp` is rejected with guidance to
use `armstat-plot-summary --preset temp` on a summary export. CPU LPI states
remain explicit (`--y lpi0`...`lpi7`); no multi-state CPU LPI preset exists.
`--list-fields` shows what an export contains; unknown fields suggest close
names from fields actually present, known fields absent from the export point to
the capture command rather than a different metric, and fields that are present
but have no numeric values in the selected window/CPUs report that gap. Missing
preset fields suggest the capture command. See
[plotting exports](docs/REFERENCE.md#plotting-exports) and
[multiple captures and wall-clock windows](docs/REFERENCE.md#multiple-captures-and-wall-clock-windows).

### Evidence Bundles and Automation

Machine-readable contracts are listed in
[schemas/README.md](schemas/README.md) and validated by five Draft 2020-12
schemas under [schemas/](schemas/): list v2, interval v9, probe v2, diagnostics
v1, and evidence manifest v1. Installed builds place them under
`PREFIX/share/armstat/schemas`. `make schemas` regenerates them from
`--list -f json`; `make schema-check` (also run by `make test`) verifies the
checked-in files.

`armstat --list -f json` is static metadata (list v2): `groups` objects carry
`name`/`aliases`/`description`/`field_group`/`row_group`/`enables_cpu_rows`/
`included_in_all`/`opt_in`; `fields` carry `id`/`scope`/`type`/`unit`/`label`/
`json_key`/`json_path`/`description`/`availability`/`common`/`groups`;
`pmu_events` carry `name`/`description`/`unit`/`json_paths`; and `notes`
summarize selection, availability, PMU/CSV path, common-view rules, and schema
conventions. Fields are ordered package, summary, then CPU, with common fields
before uncommon fields in each scope. `--list` is not a platform probe; use
`--probe` for live capabilities.

Structured diagnostics and completeness checking:

```bash
armstat --diagnostics=json --require-complete -S -f json \
  -o capture.json -i 1 -n 5
```

`--diagnostics=json` (or `--diagnostics json`) writes JSON Lines to stderr with
`diagnostic_schema_version: 1`: `error` (`code`, `message`, `next`), `warning`
(`code`, `message`), `info`/`debug` (`message`; debug requires `-d`), and a final
`result` (`status`, `exit_code`, `mode`, interval counters, `complete`,
`interrupted_by`). Stdout stays the normal data stream; `--help`, `--version`,
and `--list` also emit a result, and CLI parse errors are pre-scanned so they
remain JSON in JSON mode. With `--require-complete`, a bounded interval capture
or bundle interrupted before `-n N` exits 1 with `runtime.incomplete_capture`
instead of the default exit 0; partial samples remain valid. Command mode's
child stderr is not wrapped and can interleave with JSON Lines; use `-o FILE`.
See [structured diagnostics](docs/REFERENCE.md#structured-diagnostics).

One-command evidence bundles:

```bash
armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
```

`--bundle DIR` writes a new directory (existing directories are rejected and
never overwritten) containing the capture (`capture.ndjson` by default, or
`capture.json`/`capture.csv`/`capture.txt` with explicit `-f`), `probe.json`
(probe schema 2), `fields.json` (list schema 2), `version.txt`, and
`manifest.json` (manifest schema 1). It is interval-only and conflicts with
`-o`, `--probe`, `--list`, `-D`, and command mode. The probe sidecar is produced
by a forked armstat probe child with the same permissions and CPU/Busy-source/
PMU/IPC selection; it is open-only, so confirm scheduling and per-CPU
availability in the capture. Probe/fields/version failure removes the newly
created directory; later initialization or capture failure leaves it and writes
a manifest with error/interrupted status. The capture follows the same view
rules as other interval output: without a selection it contains common SUM
columns; `--with-cpu` adds the common CPU fields/rows; `-s ...` adds selected
groups/fields; `-a`/`--all`/`-s all` capture all 62 registered fields, including
MemBW, plus package and CPU rows. `fields.json` includes each field's `common`
flag and all 62 registry entries. `-a`/`--all`/`-s all` bundles include the
summary busy bounds and CPU IRQ; `-s idle` and `-s sysstat` capture them
selectively. `--require-complete` applies
to bounded bundles with `-n N`; `-n 0` remains a valid unbounded capture. See
[evidence bundles](docs/REFERENCE.md#evidence-bundles-and-automation) for the
manifest fields and lifecycle.

Manual sidecars remain supported for separate runs, using the same permissions
and explicit PMU/IPC selection:

```bash
armstat --probe -f json -o probe.json      # probe_schema_version 2
armstat --list -f json -o fields.json      # list_schema_version 2
armstat -v > armstat-version.txt
armstat --with-cpu -f ndjson -o capture.ndjson -i 1 -n 300
```

Probe/list describe one moment and are not embedded in the capture; keep them
beside it and do not treat probe as proof of scheduling or per-CPU availability.

MCP adapter (`armstat-mcp`, installed from `scripts/armstat_mcp.py`) speaks
newline-delimited JSON-RPC 2.0 over stdio and exposes `armstat_list`,
`armstat_probe`, `armstat_capture`, and `armstat_bundle`. It resolves the
executable from `--armstat`, then `ARMSTAT_BIN`, then `PATH`; run
`armstat-mcp --self-test` for the hermetic mock-backed self-test. Capture and
bundle tools require bounded `iterations` (1–3600), force `--diagnostics=json`
and `--require-complete`, enforce timeouts, and return structured errors
(`isError: true`) rather than fake data; `armstat_bundle` requires a new
directory. Capture and bundle calls follow the same selection rules: with no
selection arguments, they capture common SUM columns only; pass `show` groups or
fields (for example `show: "cpu"` for CPU common rows or `show: "all"` for the
full view, which includes MemBW and package rows), `hide`, `pmu_events`, or
`ipc` to change the selection. MCP has no `--with-cpu` argument; use `show`
groups/fields to build the view. `armstat_list` returns the v2 registry with
`common` flags, `enables_cpu_rows`/`included_in_all`/`opt_in` group metadata, and
human-order metadata. An `armstat_capture` or `armstat_bundle` call whose
`pmu_events` list names both `cycles` and `instructions` likewise returns IPC
where IPC fields are selected; other custom lists do not imply it unless `ipc`
is requested. It is local-only, has no command-mode tool, and
on non-ARM hosts `armstat_list` still works while probe/capture return structured
errors. A client entry is for example:

```json
{"mcpServers":{"armstat":{"command":"armstat-mcp","args":["--armstat","/usr/bin/armstat"]}}}
```

See [MCP adapter](docs/REFERENCE.md#mcp-adapter) for tool arguments, limits, and
error codes.

Automation boundaries to keep in mind: bounded captures interrupted before `-n`
normally exit 0 with valid partial data (use `--require-complete` to fail);
`-n 0` has no finite target; command-mode child stderr is not part of the
diagnostics stream; the bundle probe is an open-only forked child; and MCP
timeouts/failures can leave a partial bundle directory that must be removed
before retrying. Compare captures offline with multiple plotting inputs,
`--label`, and optional `--start-time`/`--end-time`.

## Platform Limits and Troubleshooting

### Scope and Boundaries

armstat is an interval sampler for ARM64 Linux servers. It reports Linux
sysfs/procfs/hwmon/perf sources and does not replace cpupower (frequency and
governor policy management), lm-sensors (full sensor discovery and
configuration), or perf (arbitrary event tracing and call stacks). It is not a
daemon, remote collector, time-series database, or web dashboard, and does not
provide per-core power or temperature. VM/container runs and host structural
tests validate contracts and portability only; confirm telemetry on each target
model. See [scope and boundaries](docs/REFERENCE.md#scope-and-boundaries).

Power requires exactly one `power_meter/power1_average` source; memory bandwidth
requires exactly one `mem_bytes_read` source. Ambiguous discovery leaves the
metric unavailable and is reported by `--probe`; uncore devfreq likewise
requires a unique source.

Temperature discovery always uses labeled sensors, independent of NUMA:
`thermal_zoneN/temp` then `hwmonN/tempM_input` in numeric order fill slots 0–15
with duplicate labels suffixed `#2`, `#3`, and so on. Slots 0–3 back summary
`temp_vdie0`–`temp_vdie3` / JSON `temp0`–`temp3`; text headers use the discovered
label (sanitized, truncated to 31 bytes, fallback `TempN`, collision suffixes).
Absent slots are hidden; CPU rows never carry temperature; negative temperatures
are preserved; per-core power/temperature are unavailable. The former
`ARMSTAT_TEMP_POLICY` override and legacy modes/policies were removed; setting it
no longer changes discovery. See
[sensor mapping](docs/REFERENCE.md#sensor-mapping-and-missing-data).

CPU IDs above 1023 are outside the compiled representation; armstat warns and
samples representable online IDs. There are no dedicated core aggregate rows.
`-c core` and `-c package` select one representative online CPU per core or
package in ascending CPU ID order using `/sys/devices/system/cpu/cpuN/topology/core_id`
and `physical_package_id`; the keywords must be used alone (mixed tokens report
`cpu.keyword_mixed`), are accepted during parsing for static commands such as
`--list -c core`, and fail at runtime with `cpu.keyword_topology` if Linux
topology is unreadable. Selection is re-resolved after hotplug. Hotplug rebuilds
CPU-dependent state and establishes a new baseline before output resumes.
Per-CPU `IRQ` depends on `/proc/interrupts`: if that file is unreadable, lacks a
selected CPU column, or has no complete per-CPU count row, only per-CPU IRQ for
the affected CPU(s) is unavailable; summary `IRQs` (`/proc/stat`) and other
fields are unaffected.

For missing or unexpected data, start with:

```bash
armstat --probe
armstat --list
armstat -d -i 1 -n 2
```

`--probe` reports platform identity, topology, candidate sources, temperature
policy and sensors, cpufreq availability, Busy/Idle policy, idle-state names,
and open-only PMU results. Text starts with `armstat probe` and
`probe_schema_version: 2`; `-f json` emits one object with identity/topology
scalars (including `nohz_full_cpus`) plus CPU, idle, busy-source, cpufreq,
uncore, power, temperature, memory-bandwidth, and PMU objects. It checks `cycles`
and requested event groups on the first selected CPU only, not scheduling or
per-CPU availability; current `Freq` reads only `cpuinfo_cur_freq` and
`scaling_cur_freq` is availability-only. `--list` reports the static registry in
text (leading `*` marks common fields, with a legend and footer explaining
`-a`/`--all`/`-s all` including MemBW and raw PMU remaining explicit) or list v2
JSON (`list_schema_version: 2`). Discovery is independent of `-s`/`-H` (explicit
PMU/IPC requests may add requested-event probing).

`--probe` cannot be combined with `-i`, `-n`, `-N`, `-J`, `-l`, `-D`, command
mode, or non-text/json formats; `-P` skips perf probing but conflicts with
explicit PMU/IPC requests. `-c`, `-B`, `-d`, and `-o` remain available. `--list`
accepts text/json and `-o`, ignores measurement/view options, and conflicts with
`--probe`, `-D`, command mode, and non-text/json formats. Exact field lists and
error rules are in the [probe and list contracts](docs/REFERENCE.md#probe-and-list-contracts).

## Development and Documentation

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux runtime checks
```

Target acceptance covers probe/list v2 common metadata and field order, list
text `*` common markers/legend/footer and group metadata
(`enables_cpu_rows`, `included_in_all`, `opt_in`), the rewritten `--help`,
declarative/order-independent `-s` union and `-H` subtraction, `-a`/`--all`/
`-s all` full views including MemBW and package rows, `--with-cpu` common CPU
behavior, `-H all` empty-selection failure, long-option case/`-`/`_` variants,
short-option case sensitivity, concise unknown-option errors and suggestions,
`-c` range spellings (`0-3`/`0..3`) plus `core`/`package` keywords and their
errors, group-row selections such as `-s ipc` CPU IPC rows without raw PMU
columns and `-s sysstat` summary counters plus CPU IRQ, the 62-field registry
and busy-bound/CPU-IRQ semantics, temperature sensors, raw-dump rows,
requested-event probes, absent `cpu.temp`/`cpu_temp_c`, `-o -`, signals,
partial captures, signal-ignore handling, structured diagnostics and results,
`--require-complete`, a complete evidence bundle with manifest, and resources.
The summary soak uses `-S -a`, which now selects all summary fields (including
sysstat, MemBW, Energy, and busy bounds), equivalent to `-S -s all`;
`target_resources` also budgets `/proc/interrupts` (proc count 3) without
changing the automatic FD ceiling formula. See
[ARM64 target acceptance](docs/REFERENCE.md#arm64-target-acceptance).

On a non-ARM host, run host checks with an isolated build
(`make O=/tmp/armstat-build test`); this also runs the MCP self-test and schema
check. Target acceptance, NDJSON runtime, and real MCP probe/capture/bundle data
require ARM64 Linux; render/terminal checks (including narrow-terminal
width-hint tests) depend on matplotlib and a working PTY. See
[build and validation](docs/REFERENCE.md#build-and-validation).

- [Reference](docs/REFERENCE.md): architecture, formulas, exports, plotting,
  diagnostics, evidence bundles, JSON Schemas, MCP, builds, installation, and
  target acceptance.
- [schemas/README.md](schemas/README.md): schema validation examples and limits.
- `man armstat`; source-tree `AGENTS.md` for contribution rules.

The project is licensed under GPL-2.0; see [COPYING](COPYING).
