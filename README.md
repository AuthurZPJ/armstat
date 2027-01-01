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
./armstat -a -i 1 -n 5
./armstat -S -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` shows which sources are available; `--probe -f json` writes the
schema-2 report as a JSON object. `--list -f json` writes list v2 metadata
(groups, fields, JSON paths, availability, PMU events, notes); `--bundle DIR`
writes a complete evidence directory. The default view (`armstat` or `-S`) prints
common SUM columns; `-a`/`--with-cpu` adds common CPU columns and rows; `-s all`
selects the full base view. PMU/IPC usually requires root or a permissive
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
| Default or `-S` | One `SUM` row with common SUM columns only |
| `-a`, `--with-cpu` | Common SUM plus common CPU rows; no package rows |
| `-s cpu` | CPU common columns and rows only, without SUM |
| `-s all` | Full base view: package rows plus common and uncommon base columns |
| Explicit `-s` | Only the requested groups or fields; common defaults are not added |

Groups that select CPU rows (`cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`) add CPU rows; `-S` suppresses
CPU/package rows and keeps summary-only fields. The `irq` alias selects the
`sysstat` group. `cpu` is the CPU-only common shortcut (so `-S -s cpu` has no
summary fields and fails startup). `freq`, `idle`, `pmu`, `sysstat`, and `ipc`
are the row-enabling groups highlighted here: `-s freq` shows SUM and CPU
frequency rows; `-s idle` shows SUM and CPU Busy/Idle/IOWait/LPI plus the
summary `TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` bounds; `-s ipc` shows SUM and
CPU IPC using the cycles/instructions pair, with no raw PMU columns; `-s pmu`
shows SUM and CPU raw PMU; and `-s sysstat`/`-s irq` shows summary
CtxSw/IRQs/SoftIRQs plus CPU IRQ rows. `power`, `temp`, `membw`, and `energy`
stay summary-only. `-s freq,idle` therefore includes CPU rows; for a reliably
narrow summary table use `-S -s freq` (typically under 80 columns, even with
UncoreFreq) or `-S -s summary_freq_mhz,busy_percent`; `-S -s freq,idle` is
summary-only, but it adds the three busy-bound columns and one column per
discovered LPI state, so it is narrow only when few LPI states exist.

Summary idle bounds and CPU IRQ are uncommon. `-s idle` includes the summary
`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` fields and CPU Busy/Idle/IOWait/LPI rows;
`-S -s idle` keeps only the summary table. `-s sysstat`/`-s irq` emits summary
CtxSw/IRQs/SoftIRQs plus CPU `IRQ` rows; `-S -s sysstat` emits only the summary
fields. Use `-s cpu_irq` for the exact CPU IRQ field (with CPU rows); `-s IRQ`
selects the `sysstat` group because group aliases take precedence over labels.
`-s all` includes both the new summary fields and CPU IRQ; default and
`-a`/`--with-cpu` do not.

Uncommon fields are not part of the default views. Select them explicitly:

- **SUM uncommon**: `Idle%`, `IOWait%`, `TotlBusy%`, `AnyBusyMin%`,
  `AnyBusyMax%`, `Energy` (`-J` adds it to common views), `MemBW`, `CtxSw`,
  `IRQs`, `SoftIRQs`.
- **CPU uncommon**: `LPI-0_usage`...`LPI-N_usage`, `Idle%`, `IOWait%`, and
  `IRQ` (`cpu_irq`).
- **Package**: all six package-scope fields (`Pkg`, `Freq`, `Busy%`, `Idle%`,
  `IOWait%`, `CPUs`) are uncommon; request package rows with `-s pkg`,
  `-s package`, an exact package field, or `-s all`.

`-S` emits only summary-scope fields: `-S -a` (or `-S --with-cpu`) still
produces the common SUM view; `-S -s freq`, `-S -s idle`, `-S -s ipc`,
`-S -s sysstat`, and `-S -s all` emit only their summary fields, with no CPU or
package rows. A selection that leaves no summary field under `-S` (for example
`-S -s cpu` or `-S -s pkg`) fails normal startup validation.

`-s all` is still the full base view (the name is unchanged): it includes package
rows and all non-opt-in fields, including uncommon base columns and the new
idle busy bounds/CPU IRQ, but never `MemBW` or raw PMU counters; request those
with `-s all,membw`, `-s membw` (or `mem`), `-s mem_bw`, and `-p`/`-I`. `-a`'s
long option is `--with-cpu`; `--all` is no longer accepted, so only `-s all`
names the full base selection.
`-J` adds `Energy` to common views: `-J`, `-J -a`, `-a -J`, and `-s cpu -J`
include it, and `-H all -J` leaves only `Energy`.

`-p` appends the requested raw PMU counters; a custom list containing both literal
`cycles` and `instructions` also computes IPC for the selected view, while a
single-event list such as `-p cycles` does not (see [PMU](#pmu)). `-I` adds raw
cycles/instructions and IPC. Without an explicit `-s`, `-p` and `-I` keep common
SUM columns and, when CPU rows are emitted, common CPU columns. `-P` hides IPC
from common views and conflicts with explicit PMU/IPC requests.

`-H` hides the named groups or fields from the current view. Order matters
around views and `-H all`: `-a -H all`, `-J -H all`, and `-s cpu -H all` select
nothing and fail normal startup validation (`runtime.no_output_columns`), as
does `-H all` alone. `-H all -a` clears the hide and restores the common view;
`-H all -J` leaves only `Energy`; `-H all -I` leaves only IPC and its raw PMU
counters; `-H all -p cycles` leaves only the requested raw PMU. Likewise, a
later `-a` clears an earlier `-H` (so `-a -H freq` hides Freq, while `-H freq -a`
shows it again); a later explicit `-s` restores a hidden group or field.

Common fields are tagged `common: true` in `--list -f json`; group metadata
also carries `enables_cpu_rows`, and note 2 describes the group-to-row rule. The
full registry order and view matrix are in the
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
LPI states, the default SUM table is about 163 columns wide and `-a`/`-s cpu`
about 185; discovered temperature slots can widen it further. Reliable narrow
recipes are `-S -s freq` (typically under 80 columns, even with UncoreFreq) and
`-S -s summary_freq_mhz,busy_percent`. `-S -s freq,idle` is useful when the
platform exposes few LPI states; it adds the three summary busy-bound columns
plus one column per discovered LPI state, so eight states make it much wider.
When interactive TTY text with automatic
headers exceeds the terminal width, armstat prints a one-time stderr hint (an
`info` JSON line with `--diagnostics=json`) recommending `-S -s freq` or
`-s`/`-H` to choose fewer columns; help also mentions `-S -s freq,idle` for few
LPI states. Pipes/redirection, explicit `-N`, and `--quiet-all` do not prompt.
`-S -s ...`, exact field IDs, or `-H` can reduce width further.

`SUM` combines fields with different scopes:

| Field family | Meaning |
|---|---|
| Frequency, Busy/Idle | Averages across valid selected CPUs |
| LPI states | Each state's average, requiring valid data from every selected CPU |
| PMU | Sum of selected CPUs' interval counts, requiring all CPU groups to be valid |
| System counters | Global interval counts |
| Power, temperature, memory bandwidth | Platform sources with their own sensor scope; summary temperature uses slots 0–3 |

Package rows are hidden in the default and `-a` views; request them with
`-s pkg` (or `package`), an exact field such as `pkg_freq_mhz`, or `-s all`. All
package-scope fields are uncommon. Package rows group selected CPUs by physical
package ID. CPU rows use real Linux CPU IDs and are sorted by ID; package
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
| `MemBW` | MiB/s | Opt-in: `-s membw`/`-s mem_bw` | Rate from a platform memory-read byte counter |
| `CtxSw`, `IRQs`, `SoftIRQs` (summary) | count/interval | Uncommon: `-s sysstat` or `-s all` | Summary interval counts from `/proc/stat`, not per-second rates |
| `IRQ` (per-CPU) | count/interval | Uncommon: `-s sysstat`/`-s irq`, `-s cpu_irq`, or `-s all` | Per-CPU `/proc/interrupts` interval delta; distinct from summary `IRQs` |
| Raw PMU | count/interval | Explicit `-p` or `-I` | Selected event deltas; not in `-s all` |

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
armstat --with-cpu -i 1 -n 10          # Common SUM + CPU columns/rows (-a alias)
armstat --with-cpu -c 0,1,4-7          # Common CPU view for selected CPUs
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
armstat -s all                         # Full base view with package rows
armstat -s all,membw                   # Also request memory-read bandwidth
armstat -s pkg_freq_mhz                 # Package frequency only
armstat -s power,temp                   # Power and temperature
armstat -s temp                         # Summary temperature slots
armstat -H temp                         # Hide temperature
armstat -H ipc                          # Skip automatic IPC collection
armstat -P                             # Disable perf-backed PMU collection
armstat -s ipc                          # SUM and CPU IPC, explicit diagnostics
armstat -p cycles,instructions          # Raw counts + IPC for the selected view
armstat -I                             # Add raw cycles/instructions + IPC
armstat -J                             # Add Energy to common views
armstat -H all -J                      # Only Energy in the summary
```

`--cpu` filters sampling, including PMU resources and CPU-derived aggregates;
platform sensors and global counters retain their own scope. The default summary
covers selected CPUs and stays visible with common CPU rows (`-a -c 0-3`, or
`--with-cpu -c 0-3`); package rows follow explicit selection. `-s cpu` stays
CPU-only; use `-S --cpu ...` for a filtered summary alone. See
[column selection](docs/REFERENCE.md#column-selection) for full rules.

`freq`, `idle`, `pmu`, `sysstat`, and `ipc` add CPU rows when selected (unless
`-S`). `freq` selects current frequency/UncoreFreq; `freq-config` selects
Min/Max/Governor/Boost; `idle` selects LPI residency, Busy/Idle/IOWait, and the
summary Totl/Any busy bounds; `idle-usage` selects per-CPU state-entry rates;
`sysstat` selects summary CtxSw/IRQs/SoftIRQs plus per-CPU `IRQ` rows; `power`,
`temp`, `membw`, and `energy` remain summary-only groups. Without an explicit
`-s`, `-a`/`--with-cpu` uses the common CPU columns (including
Min/Max/Governor/Boost and Pkg/Core/Node) and omits package rows, Idle%/IOWait%,
the busy bounds, sysstat/CPU IRQ, and LPI usage; `-s all` adds those base groups.
Slow configuration refreshes share cpufreq reads
under a time budget, with failed/expired values unavailable and `-d` reporting
refresh time, sweep duration, and data age. `MemBW` is opt-in via `-s membw` (or
`mem`) or `-s mem_bw`; default, `-S`, `-a`, and `-s all` do not enable it.

Group names are case-insensitive and precede stable IDs/aliases; shared aliases
do not expand row scopes, while groups with `enables_cpu_rows` (`cpu`, `core`,
`numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`)
enable CPU rows when selected; `-S` keeps their output summary-only. An explicit `-s`
replaces the common default; repeated `-s` options extend the whitelist, while
a later `-a` (or `--with-cpu`) retains the existing live extension (for example,
`-s mem_bw -a` keeps `mem_bw` and adds live columns instead of switching to the
common `-a` view). `-a -s cpu` uses the CPU shortcut; `-s cpu -a` keeps the
expanded live view. `-s`/`-H` whitelist, union, explicit-restore, row-scope,
`-H` exclusion, and startup-error rules are specified in the
[column selection contract](docs/REFERENCE.md#column-selection). `-s cpu` alone
supplies CPU common columns without SUM; independent `-p`, `-I`, and `-J` retain
the required summary columns.

Use `armstat --list` for field IDs, scopes, units, text labels, JSON keys,
column groups, common flags, `enables_cpu_rows` group metadata, and PMU names.
Text rows include a `groups=` column and a footer describing group-to-row rules
and the `-s all` exceptions; use `-f json` for full metadata. `--list -f json`
emits `list_schema_version: 2` with group objects (roles, `enables_cpu_rows`, and
opt-in policy), field metadata (`json_path`, `description`, `availability`,
`common`, `groups`), PMU event descriptions/units/JSON paths, and nine notes
(including common-view and group-row rules). The registry currently has 62
fields (35 common): package 6, summary 27 (17 common, 10 uncommon), and CPU 29
(18 common, 11 uncommon); there are 16 column groups, 17 PMU events, and 9
notes. Groups that select CPU rows (`cpu`, `core`, `numa`, `freq`,
`freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`) have
`enables_cpu_rows: true`; `power`, `temp`, `membw`, `energy`, `package`, and
`all` do not. Fields are ordered package, summary, then CPU, with common fields
before uncommon fields in each scope. The P1 fields are additive interval v9
properties: the interval schema is regenerated without a version bump, while the
list schema remains v2. Stable field IDs are the clearest script tokens.
`armstat --help` lists all options and summarizes the common views, group-to-row
rule (including `sysstat`/`irq` and CPU IRQ), uncommon busy bounds and CPU IRQ,
`-s all` exceptions, `-p` pair-IPC behavior,
former `--all` migration, and narrow-terminal recipe (`-S -s freq`, or
`-S -s freq,idle` when few LPI states exist, or `-s`/`-H`). See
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

`-D`/`--Dump` immediately prints one diagnostic text snapshot without waiting for
an interval: cumulative counters and current sensors with units, no deltas or
percentages. `-c` limits CPUs; view/field selections do not restrict it. Its
temperature section prints `temperature_policy`, then a
`Slot Label Temperature[mC] Source` table when sensors exist. It cannot be
combined with a command, explicit `-i`/`-n`, `--probe`, `-l`, non-text formats, or
explicit PMU/IPC requests; `-q` and `-N` do not alter the body. See the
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

Canonical aliases are `-a`/`--with-cpu`, `-n`/`--num_iterations`,
`-N`/`--header_iterations`, `-S`/`--Summary`, `-J`/`--Joules`, `-o`/`--out`,
and `-D`/`--Dump`. Long options are case-sensitive; previous spellings, the old
`--all` spelling (use `-a`/`--with-cpu`, or `-s all` for the full base view),
and `-O` are no longer accepted. `-P`/`--no-perf` disables PMU collection and
perf probing in `--probe`; explicit PMU/IPC requests conflict with it. Probe is
available only as `--probe`. Busy/Idle source selection is unchanged.

armstat retains its own field groups, formats, and one-second default; it is
not a fully compatible replacement. `-s all` remains the full base selection
(package rows and all non-opt-in fields; MemBW and raw PMU stay opt-in). Groups
`freq`, `idle`, `pmu`, `sysstat`, and `ipc` select CPU rows unless `-S` is used;
use `-S -s freq` for a narrow summary table and `-p cycles,instructions` when raw
cycles/instructions should also compute IPC (`-p cycles` alone does not).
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

Default/common views (`armstat`, `-S`, `-a`, `-s all`, and `-s cpu`) attempt
IPC using `cycles,instructions`; automatic IPC adds neither raw counter columns
nor CPU rows (N selected CPUs need 2N perf descriptors). If any CPU event group
cannot initialize, automatic IPC is hidden and counters closed, silently unless
`-d` is enabled. `-H ipc` disables automatic collection and hides IPC columns;
other `-s` whitelists collect IPC only when requested. `-P` disables
perf-backed collection and conflicts with explicit PMU/IPC requests. Per-CPU
`IRQ` is not a PMU event: it comes from `/proc/interrupts` and does not use perf
descriptors.

`-p` selects raw event counts and appends raw PMU columns to the selected view.
A custom list that contains both literal event names `cycles` and `instructions`
(comma-separated, with optional spaces around commas) also displays IPC for the
selected summary and CPU scope; the requested raw cycles/instructions columns
remain shown and no extra events are appended or automatic PMU discovery started.
`-p cycles,instructions` therefore shows raw counts plus IPC. A list without
both names (`-p cycles`, `-p instructions`, or `-p 0x11,instructions`) does not
compute IPC; add `-I` or explicitly select IPC to request it, which
supplies the missing baseline event. `-I` adds raw cycles/instructions and IPC.
Without an explicit `-s`, `-p` and `-I` keep common SUM columns and include
common CPU rows (unless `-S` suppresses them), so `-p cycles` shows raw cycles
plus common SUM/CPU columns without IPC, while `-p cycles,instructions` also
includes IPC. `-s ipc` selects SUM and CPU IPC without raw counts; `-s cpu_ipc`
selects CPU IPC. With `-H all`, only explicitly requested fields remain:
`-H all -J` is Energy only, `-H all -I` is IPC plus raw PMU, and
`-H all -p cycles` is raw cycles only. If PMU initialization fails for a custom
`-p` list, explicit-`-p` diagnostics still apply and the selected raw/IPC columns
remain unavailable; later invalid reads likewise keep IPC as `-`, `null`, or
empty cells, preserving CSV layout.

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
armstat -a -f csv -o cpus.csv -i 1 -n 60
armstat-plot-summary summary.json --preset freq
armstat-plot-cpu cpus.csv --preset busy --top 8
armstat-plot-cpu cpus.csv --group-by node --y busy
armstat-plot-summary before.json after.json --preset freq \
  --label before --label after
armstat-plot-cpu before.csv after.csv --y busy --cpu-filter 0-3 \
  --start-time 2026-03-28T10:40:00+08:00 \
  --end-time 2026-03-28T10:45:00+08:00
```

`-o`/`--out` writes statistics to a file. JSON is an interval-object array;
NDJSON writes and flushes one complete object per line for long captures/live
consumers; CSV uses summary, package, CPU, or mixed rows by scope. All carry
`schema_version=9`, interval number, measured duration, and timestamps; loaders
accept version 9 only. `-o -` writes to stdout; command mode rejects it and
stdout aliases. Default JSON has only `summary`, with common SUM fields in
registry order (`freq`, `uncore_freq`, `busy_percent`, `ipc`, `power`,
`temp0`...`temp3`, `lpi0`...`lpi7`, as available); default CSV has `Scope=SUM`
and the same fields. `-a` adds `cpus` with common CPU fields; package rows need
explicit selection or `-s all`. Default JSON/CSV omit `idle_percent`,
`iowait_percent`, `total_busy_percent`, `any_busy_min_percent`,
`any_busy_max_percent`, `energy`, `ctx_switches`, `interrupts`,
`soft_interrupts`, `mem_bw`, CPU `lpi*_usage`, CPU `idle_percent`/`iowait_percent`,
and CPU `irq`; select them explicitly (`-J` adds Energy, `-s idle` adds busy
bounds, `-s sysstat` adds summary counters and CPU IRQ).

CSV requires a fixed layout: a capability change altering columns stops capture
before the affected interval with a nonzero exit; restart CSV or use JSON/NDJSON.
Existing outputs open only after initialization and baseline collection; later
failures retain the written prefix; a new capture overwrites the target.

Plot loaders detect JSON arrays and NDJSON by content. `--recover-tail` discards
one final unterminated record and reports it on stderr (JSON/CSV reject it);
complete malformed records and earlier corruption remain errors. `--sample-range
START:END` limits retained samples; `--cpu-filter` also limits CPU series.
Use `--list-fields` (and `--list-cpus` for CPU plots) on a single input to
inspect usable series.
Multiple inputs overlay captures; repeat `--label` once per input (defaults to
stems, duplicates numbered). `--start-time`/`--end-time` select a closed
wall-clock window (ISO 8601 with offset or naive local time, or Unix seconds)
after `--sample-range`; summary comparisons need identical resolved fields or
presets, and CPU comparisons overlay the intersection after `--cpu-filter`.
`--group-by`/`--top` are single-input only; comparison names start with
`compare__`, while a single input keeps its name and legend unless `--label` is
given. Large plots preserve extrema and gaps; ranking/smoothing use all selected
samples. Plot presets resolve against fields actually exported: `freq`,
`power`, `temp`, and `power-temp` work with default common exports when their
sources exist, while summary `idle-lpi` requires `Idle%` plus exported LPI
state fields and summary `sysstat` requires `CtxSw`/`IRQs`/`SoftIRQs`; capture
those with `-s idle` and
`-s sysstat` (or `-s all`; use `-s all,membw` if MemBW should feed `sysstat`).
The new per-CPU IRQ and busy-bound fields do not change plot presets: the
summary `sysstat` preset still uses summary CtxSw/IRQs/SoftIRQs (plus MemBW when
exported) and does not require CPU IRQ.
CPU `idle`/`iowait` presets need CPU idle fields, for example `-s cpu,idle` or
`-s all`; `freq`, `busy`, and `ipc` work with `-a` common CPU rows.
`--list-fields` shows what an export contains. See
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
armstat --bundle evidence -a -f ndjson -i 1 -n 300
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
columns; add `-a`, `-s ...`, or `-s all` to capture CPU or uncommon data, and
`fields.json` includes each field's `common` flag and all 62 registry entries.
`-s all` bundles include the summary busy bounds and CPU IRQ; `-s idle` and
`-s sysstat` capture them selectively. `--require-complete` applies
to bounded bundles with `-n N`; `-n 0` remains a valid unbounded capture. See
[evidence bundles](docs/REFERENCE.md#evidence-bundles-and-automation) for the
manifest fields and lifecycle.

Manual sidecars remain supported for separate runs, using the same permissions
and explicit PMU/IPC selection:

```bash
armstat --probe -f json -o probe.json      # probe_schema_version 2
armstat --list -f json -o fields.json      # list_schema_version 2
armstat -v > armstat-version.txt
armstat -a -f ndjson -o capture.ndjson -i 1 -n 300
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
full base view), `hide`, `pmu_events`, or `ipc` to change the selection.
`armstat_list` returns the v2 registry with `common` flags, `enables_cpu_rows`
group metadata, and human-order metadata. An `armstat_capture` or
`armstat_bundle` call whose `pmu_events` list names both `cycles` and
`instructions` likewise returns IPC; other custom lists do not imply it unless
`ipc` is requested. It is local-only, has no command-mode tool, and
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
Hotplug rebuilds CPU-dependent state and establishes a new baseline before
output resumes. Per-CPU `IRQ` depends on `/proc/interrupts`: if that file is
unreadable, lacks a selected CPU column, or has no complete per-CPU count row,
only per-CPU IRQ for the affected CPU(s) is unavailable; summary `IRQs`
(`/proc/stat`) and other fields are unaffected.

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
text or list v2 JSON (`list_schema_version: 2`). Discovery is independent of
`-s`/`-H` (explicit PMU/IPC requests may add requested-event probing).

`--probe` cannot be combined with `-i`, `-n`, `-N`, `-J`, `-l`, `-D`, command
mode, or non-text/json formats; `-P` skips perf probing but conflicts with
explicit PMU/IPC requests. `-c`, `-B`, `-d`, and `-o` remain available. `--list`
accepts text/json and `-o`, ignores measurement/view options, and conflicts with
`--probe` and non-text/json formats. Exact field lists and error rules are in the
[probe and list contracts](docs/REFERENCE.md#probe-and-list-contracts).

## Development and Documentation

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux runtime checks
```

Target acceptance covers probe/list v2 common metadata and field order, group
`enables_cpu_rows` and footer metadata, `--help` text, `--with-cpu`
acceptance and `--all` rejection, common default and `-a` field sets,
group-row selections such as `-s ipc` CPU IPC rows without raw PMU
columns and `-s sysstat` summary counters plus CPU IRQ, the 62-field
registry and busy-bound/CPU-IRQ semantics, temperature sensors, raw-dump rows,
requested-event probes, absent
`cpu.temp`/`cpu_temp_c`, `-o -`, signals, partial captures, signal-ignore
handling, structured diagnostics and results, `--require-complete`, a complete
evidence bundle with manifest, and resources;
see [ARM64 target acceptance](docs/REFERENCE.md#arm64-target-acceptance).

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
