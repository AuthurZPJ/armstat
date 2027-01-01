# armstat

<p align="center">
  <b>English</b> | <a href="README.zh-CN.md">简体中文</a>
</p>

`armstat` monitors ARM64 Linux servers in the style of `turbostat`: CPU
frequency, Busy/Idle, idle states, power, temperature, PMU counters,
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
`--all` (same as `-s all`) selects every registered field plus package and CPU
rows. Raw PMU counters remain explicit via `-p`/`-I` or `-s pmu`.
PMU/IPC usually requires root or a permissive
`/proc/sys/kernel/perf_event_paranoid`. Optional telemetry depends on the
server's interfaces and discovered sensor labels.

An installed build provides `armstat`, `armstat-plot` (subcommands `summary`,
`cpu`, and `report`), `armstat-mcp`, JSON Schemas under
`PREFIX/share/armstat/schemas`, and `man armstat`; plotting needs Python 3 and
matplotlib, while the collector and MCP adapter have no third-party Python
dependency. See the [reference](docs/REFERENCE.md) for builds, installation, and
full contracts.

## Reading the Output

Common columns are the default output; no extra flag or suffix is needed.
Human reading order is fixed:

- **SUM common**: `Freq`, `Uncore00`...`Uncore03`, `Busy%`, `IPC`,
  `power1`...`power6` (discovered power meter slots; text headers use
  `power1_label` when present, JSON/CSV keys are `power00`...`power05`, at most
  six), `temp1`...`temp16` (discovered temperature sensor labels; text headers
  use the discovered label and fall back to `temp1`...`temp16`, JSON/CSV keys
  are `temp0`...`temp15`, at most 16), `LPI-0`...`LPI-N` (discovered cpuidle
  states, at most eight).
- **CPU common** (after the `CPU` row key): `Pkg`, `Core`, `Node`, `Freq`,
  `Min`, `Max`, `Governor`, `Boost`, `Busy%`, `IPC`, `LPI-0`...`LPI-N`.

`IPC`, `Uncore00`...`Uncore03`, power meter slots, temperature slots, and LPI
states are present only when available and discovered; an undiscovered uncore
UID, power meter slot, or temperature slot is hidden. The built-in views are:

| Mode | Rows and columns per interval |
|---|---|
| Default | One `SUM` row with the 37 common SUM fields; at runtime only discovered sources appear (about 21 + discovered temperature sensors, or 21 base columns with no temperature sensors) |
| `-S`, `--summary` | Summary-only; same common SUM view by default |
| `--with-cpu` | No explicit `-s`: 37 common SUM fields plus the 18 common CPU fields/rows, no package rows; with explicit `-s`: selected fields plus the 18 common CPU fields/rows (no common SUM); package rows follow the selection |
| `-s cpu` | CPU-only common shortcut: 18 common CPU fields/rows, without SUM |
| `-a`, `--all`, `-s all` | Full view: all 80 registered fields plus package and CPU rows; raw PMU remains explicit |
| `-s ...` | Declarative union of the requested groups/fields; common defaults are not added; `-H` subtracts |
| `-S -a`, `-S --all`, `-S -s all` | Summary-only full view: all 45 summary fields, with no CPU/package rows |

`Uncore00`–`Uncore03` are summary-only current-frequency point samples in MHz
for ACPI `HISI04F1` devfreq UIDs 00–03
(`/sys/class/devfreq/HISI04F1:00`–`:03/cur_freq`). Legacy devfreq devices
whose names contain `uncore`, `interconnect`, `fabric`, `noc`, `cci`, `ccn`, or
`cmn` fill any remaining UID slots; at most four UID fields exist, and further
matching devices appear only in `--probe` candidates. The `freq` group includes
all UID fields; the summary-only `uncore` group (alias `uncore_freq`) selects
all four, `-s uncore00` selects one, and `-H uncore` hides all four.
`uncore_freq` is no longer a field ID.

`power00`–`power05` are summary-only per-meter power fields in mW for
`/sys/class/hwmon/hwmon*` devices whose `name` is `power_meter` and that expose
`power1_average` directly under `hwmonX/` or under `hwmonX/device/` (the
pre-v6.15 path). Candidates are ordered by numeric hwmon index and fill slots 0–5;
further candidates appear only in `--probe` candidates. Text headers use the
hwmon `power1_label` when present, otherwise `power1`...`power6` by slot
(sanitized and truncated to 31 bytes, with `#2`-style suffixes for duplicate
labels); JSON/CSV keys are always `power00`–`power05`. The `power` group selects
all power fields and remains summary-only; `-s power00` selects one, and
`-H power` hides all power fields. Energy (joules) is not provided, so there is
no `energy` field or group: `-J`/`--joules` and `-H energy` are not accepted.

Selection is **declarative and order-independent**. Every `-s`/`--show` token
contributes to one union; repeated `-s` options can appear in any order and are
merged. `-H`/`--hide` always subtracts from the final selection, regardless of
where it appears; there is no first-`-s` reset, no hide restoration, and no
order-dependent `-H all` trick. A later `-a` does not re-enable fields hidden by
`-H`. `-H all` clears every field and raw PMU column, so normal sampling startup
fails with `runtime.no_output_columns` (structurally empty selections are
rejected during argument resolution; selections that can become empty only after
discovery, such as `-s temp` on a sensorless platform or `-s power`/`-s power00`
without a power meter, fail the same startup check after discovery). `--list`, `--probe`,
and `-D` ignore view selection and
are not subject to this empty-selection error. To select a single metric, name
it explicitly, for example `-S -s power00`, `-S -s ipc`, or
`-S -s pmu -p cycles`.

`-a` and `--all` are the same full view as `-s all`: all 80 registered fields
plus package and CPU rows. Raw PMU counters are not part of the full view;
request them with `-p`/`-I` or explicit `-s pmu` (`-s pmu` defaults to
`cycles,instructions` unless `-p` gives a custom list). `-a`/`--all`/`-s all`
can be narrowed with `-H`, for example `-a -H uncore` or `-a -H cpu`.
`--with-cpu` is the common-CPU view, not the full view; `-a` is not an alias for
`--with-cpu`, and `--all` is valid (while `--export` and `-O` are not).

MemBW was removed: `-s membw`, `-s mem`, `-s mem_bw`, `-H membw`, and
`-s all,membw` are unknown items, and the full view no longer includes a
memory-bandwidth field. MemBW depended on a non-mainline, vendor-BSP-specific
`/sys/class/memory/mem*/mem_bytes_read` interface that is read-only and
unsuitable for multi-instance `unique`; mainline DDRC/CMN PMU alternatives are
not implemented.

Groups that select CPU rows (`cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`) add CPU rows; `-S` suppresses
CPU/package rows and keeps summary-only fields. `cpu` is the CPU-only common
shortcut, so `-S -s cpu`, `-S -s cpu_irq`, and `-S -s pkg` have no summary
fields and fail startup validation. The row-enabling groups behave as follows:
`-s freq` shows SUM and CPU frequency rows; `-s idle` shows SUM and CPU
Busy/Idle/IOWait/LPI plus the summary `TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%`
bounds; `-s ipc` shows SUM and CPU IPC using the cycles/instructions pair, with
no raw PMU columns; `-s pmu` shows SUM and CPU raw PMU; and `-s sysstat`/`-s irq`
shows summary CtxSw/IRQs/SoftIRQs plus CPU IRQ rows. `power`, `temp`, and
`uncore` are summary-only groups. `-s freq,idle` therefore includes CPU rows;
for a reliably narrow summary table use `-S -s summary_freq_mhz,busy_percent`
(or `-S -s freq` when few or no uncore UID columns are exposed);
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
preserving raw PMU columns; `-H uncore` hides `Uncore00`–`Uncore03`; `-H power`
hides all power meter fields; `-H freq` hides
`Freq` and all four UID fields; `-H all`
hides everything and fails normal sampling startup as described above. For
example, both `-a -H freq` and `-H freq -a` hide Freq and the uncore UID
fields, `-a -H uncore` keeps `Freq` but hides all four UID fields, `-a -H power`
keeps `Freq` but hides all power meter fields, and `-a -H cpu` keeps summary
and package rows without CPU rows or CPU fields.

`-p` appends the requested raw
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
  `AnyBusyMax%`, `CtxSw`, `IRQs`, `SoftIRQs`.
- **CPU uncommon**: `LPI-0_usage`...`LPI-N_usage`, `Idle%`, `IOWait%`, and
  `IRQ` (`cpu_irq`).
- **Package**: all six package-scope fields (`Pkg`, `Freq`, `Busy%`, `Idle%`,
  `IOWait%`, `CPUs`) are uncommon; request package rows with `-s pkg`,
  `-s package`, an exact package field, or `-a`/`--all`/`-s all`.

`-S` emits only summary-scope fields and suppresses CPU/package rows. `-S`
alone is the common SUM view; `-S -a`, `-S --all`, and `-S -s all` emit all
45 summary fields. `-S -s freq`, `-S -s idle`, `-S -s ipc`,
`-S -s sysstat`, and `-S -s all` emit only their summary fields. A selection
that leaves no summary field under `-S` (for example `-S -s cpu`,
`-S -s cpu_irq`, or `-S -s pkg`) fails startup validation. A selection that can
become empty only after platform discovery (for example `-S -s temp` without
sensors, `-s uncore` without an uncore source, or `-s power`/`-s power00` without
a power meter) also fails startup with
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
LPI states and the maximum discovered sensors, the default SUM table is very
wide; each discovered temperature sensor adds a column (up to 16), each
discovered power meter adds a column (up to six), and each exposed uncore UID
adds a column (up to four). `--with-cpu` and `-s cpu` CPU rows are also wide,
and `-a`/`--all`/`-s all` (all 80 fields plus package rows) is substantially
wider. The reliable narrow recipe is `-S -s summary_freq_mhz,busy_percent`;
`-S -s freq` stays narrow only when few or no uncore UID columns are exposed
(3–4 UIDs can exceed 80 columns). `-S -s freq,idle` is useful when the
platform exposes few LPI states; it adds the three summary busy-bound columns
plus one column per discovered LPI state, so eight states make it much wider.
When interactive TTY text with automatic headers exceeds the terminal width,
armstat prints a one-time stderr hint (an `info` JSON line with
`--diagnostics=json`) recommending `-S -s summary_freq_mhz,busy_percent` (or
`-S -s freq` when few/no uncore UID columns exist) or `-s`/`-H` to choose fewer
columns; help repeats that guidance.
Pipes/redirection, explicit `-N`, and `--quiet-all` do not prompt. `-S -s ...`,
exact field IDs, or `-H` can reduce width further.

`SUM` combines fields with different scopes:

| Field family | Meaning |
|---|---|
| Frequency, Busy/Idle | Averages across valid selected CPUs |
| LPI states | Each state's average, requiring valid data from every selected CPU |
| PMU | Sum of selected CPUs' interval counts, requiring all CPU groups to be valid |
| System counters | Global interval counts |
| Power meters, temperature | Platform sources with their own sensor scope; each power meter is independent and summary temperature uses up to 16 discovered sensor slots |

Package rows are hidden in the default and `--with-cpu` views; request them
with `-s pkg` (or `package`), an exact field such as `pkg_freq_mhz`, or
`-a`/`--all`/`-s all`. All package-scope fields are uncommon. Package rows group
selected CPUs by physical package ID. CPU rows use real Linux CPU IDs and are sorted by ID; package
topology remains available for CPU identification and plotting.

### Important measurements

| Field | Unit | Selection | Interpretation |
|---|---|---|---|
| `Freq`, `Uncore00`...`Uncore03` | MHz | Common SUM; CPU `Freq` common | Current frequency point samples; the four `UncoreNN` fields are summary-only devfreq UID samples |
| `Min`, `Max`, `Governor`, `Boost` | MHz, text, bool | CPU common | Configured limits, governor, and boost |
| `Busy%`, `IPC` | %, instructions/cycle | Common | Busy% = 100 - Idle% (non-idle complement: includes steal and guest time already counted in user/nice; excludes idle/iowait); IPC = instructions divided by cycles |
| `Idle%`, `IOWait%` | % | Uncommon: `-s idle` or `-s all` (`-S` for summary only) | Procstat Idle includes iowait; iowait is unreliable and its valid set can differ from Idle/Busy |
| `TotlBusy%` | % | Uncommon: `-s idle` or `-s all` (`-S` for summary only) | Sum of valid selected CPU `Busy%`, range 0..N*100 (N = valid selected CPUs); software approximation of turbostat `Totl%C0`, not hardware C0 |
| `AnyBusyMin%`, `AnyBusyMax%` | % | Uncommon: `-s idle` or `-s all` | Guaranteed lower/upper bounds (may be loose; procstat mode) on at-least-one-valid-selected-CPU busy: `max(valid selected CPU Busy%)` and `min(100, TotlBusy%)`; not temporal min/max and not applicable as time bounds in schedstat mode |
| `LPI-N` | % | Common when discovered | State N's cpuidle time increment divided by the interval |
| `LPI-N_usage` | /s | Uncommon: `-s idle-usage` or `-s all` | Per-CPU state entry-count increment per second |
| `power00`...`power05` (`power1`...`power6` or discovered `power1_label`) | mW | Common when discovered; `-s power`/`-s power00` for explicit selection | Per-meter endpoint-average power; up to six `power_meter` sensors |
| `temp0`...`temp15` (`temp1`...`temp16` or discovered labels) | °C | Common when discovered; `-s temp`/`-s temp0` for explicit selection | Summary sensor slots 0–15 |
| `CtxSw`, `IRQs`, `SoftIRQs` (summary) | count/interval | Uncommon: `-s sysstat` or `-s all` | Summary interval counts from `/proc/stat`, not per-second rates |
| `IRQ` (per-CPU) | count/interval | Uncommon: `-s sysstat`/`-s irq`, `-s cpu_irq`, or `-s all` | Per-CPU `/proc/interrupts` interval delta; distinct from summary `IRQs` |
| Raw PMU | count/interval | Explicit `-p`, `-I`, or `-s pmu` | Selected event deltas; not in `-a`/`--all`/`-s all` |

`TotlBusy%` is the sum of `Busy%` over valid selected CPUs (0..N*100, where N is
the number of valid selected CPUs). `AnyBusyMin%` is the maximum `Busy%` over
valid selected CPUs; `AnyBusyMax%` is `min(100, TotlBusy%)`. For procstat time
fractions, the fraction of time with at least one valid selected CPU busy lies
between those guaranteed lower/upper bounds, which may be loose and are not
temporal minima/maxima. They do not apply as time bounds in schedstat mode.
Only CPUs with valid `Busy%` participate, and no valid CPU makes all three
fields unavailable. These are software estimates from per-CPU `Busy%`, not
hardware C0. ARM64 has no generic equivalent of the Intel package
`MSR_PKG_ANY_CORE_C0_RES` used by turbostat `Any%C0`, so armstat reports
lower/upper bounds instead of fabricating a single exact Any value.

Per-CPU `IRQ` (`cpu_irq`) is distinct from summary `IRQs`: it sums that CPU's
`/proc/interrupts` column across interrupt rows and reports the interval delta.
Global error rows (`Err:` on ARM64; `ERR:`/`MIS:` on x86) are skipped, including
the single-CPU ARM64 case.
Summary `IRQs` remains the global `/proc/stat` `intr` delta; the two are not
guaranteed to match. If `/proc/interrupts` is unreadable, lacks a selected
CPU's column, or has no complete per-CPU count row, per-CPU IRQ is unavailable
for the affected CPU(s); startup and other fields are unaffected.

`Freq` is a point sample, including at `SUM` and package scope. It is not an
interval-average or busy frequency. Display precision does not imply sensor
accuracy. Full [sources and formulas](docs/REFERENCE.md#metric-invariants-and-sources)
are maintained in the reference.

`temp0`–`temp15` are summary slots 0–15: 16 summary-only, common fields in °C
whose field IDs, JSON keys, and CSV keys are all `temp0`–`temp15`. Static
labels are `temp1`–`temp16`; runtime text headers use the discovered sensor
label (sanitized and truncated to 31 bytes, falling back to `temp1`–`temp16`),
with `#2`-style suffixes for collisions. The summary-only `temp` group selects
all 16 slots, `-s temp0` selects one, and `-H temp` hides all temperature
fields; the former `temp_vdie0`–`temp_vdie3` field IDs are removed, so
`-s temp_vdie0` is an unknown item. Interval JSON and CSV carry only the
numeric values under `temp0`–`temp15`; slot, label, source, and path are
discovery metadata reported by `--probe` (and shown in `-D`'s sensor table).
Temperatures are reported only in summary sensor slots; armstat does not report
per-CPU or per-core temperature. See
[sensor discovery and missing data](docs/REFERENCE.md#sensor-mapping-and-missing-data).

`power00`–`power05` are summary slots 0–5 for discovered `power_meter` hwmon
devices. Runtime text headers use the hwmon `power1_label` when present, else
`power1`...`power6` by slot (sanitized, truncated to 31 bytes, `#2`-style
collision suffixes); JSON/CSV keys remain `power00`–`power05`. Power is reported
only in summary slots; armstat does not report per-core power, cumulative
energy, or interval joules. See
[sensor discovery and missing data](docs/REFERENCE.md#sensor-mapping-and-missing-data).

### Busy/Idle and LPI

The default `--busy-source auto` (and explicit `procstat`) use `/proc/stat` on
every selected CPU, including `nohz_full`. Procstat `Idle%` is
`(idle+iowait)/interval` and `Busy% = 100 - Idle%`; Busy% is the non-idle
complement and includes `user`, `nice`, `system`, `irq`, `softirq`, `steal`,
and guest time already counted in `user`/`nice`, while idle and iowait are
excluded. On a VM, Busy% means "not idle", not "executing", and is not hardware
C0. Kernel iowait is unreliable and can decrease; armstat validates idle and
iowait independently, so summary/package IOWait can be available when
Idle/Busy is not and is not guaranteed to be an Idle subset (schedstat mode
does not guarantee it either). Deltas larger than the measured interval are
clamped to it (possibly showing Idle%=100/Busy%=0 or IOWait%=100); only
conversion overflow or invalid USER_HZ is unavailable. Short intervals show
USER_HZ quantization (typically 10 ms ticks) and procfs read-offset effects;
use about one second. Under NO_HZ, `/proc/stat` idle/iowait can deviate from
wall time; `nohz_full` is only counted for probe and does not change source
selection. `--busy-source schedstat` is a diagnostic path: task runtime settles
at context switches (ongoing execution, idle IRQ/softirq time, and
long-running/nohz_full tasks can be missing), runtime deltas are clamped, and
unsupported or unreadable records fall back per CPU to procstat; `task-clock`
is its alias.

`Busy%` is common, while `Idle%`, `IOWait%`, `TotlBusy%`, `AnyBusyMin%`, and
`AnyBusyMax%` are uncommon (select them with `-s idle` or `-s all`; use
`-S -s idle` for summary only). Summary and package means average only valid
CPUs, so the denominator can vary; package `CPUs` is the tracked count, not the
valid denominator. `TotlBusy%` sums valid selected CPU `Busy%`; `AnyBusyMin%` is
the maximum and `AnyBusyMax%` is `min(100, TotlBusy%)`. In procstat mode these
are guaranteed lower/upper bounds (possibly loose) on at-least-one-busy time,
not temporal min/max or hardware Any; they do not apply as time bounds in
schedstat mode. See [Busy/Idle and LPI](docs/REFERENCE.md#busyidle-and-lpi).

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
armstat -S -s freq                      # Summary Freq + Uncore UID fields
armstat -S -s uncore                    # Summary Uncore00..Uncore03 (alias: uncore_freq)
armstat -S -s uncore00                  # One uncore UID field
armstat -S -s summary_freq_mhz,busy_percent  # Minimal narrow summary
armstat -S -s freq,idle                 # Summary; busy bounds + LPI add columns
armstat -s freq-config                 # CPU frequency limits, governor, boost
armstat -s idle-usage                  # CPU idle-state entries per second
armstat --all                          # Full view: all 80 fields + package rows
armstat -a -H uncore                   # Full view without uncore UID fields
armstat -a -H cpu                      # Full view, summary + package rows only
armstat -a -H pkg                      # Full view without package rows/fields
armstat -s pkg_freq_mhz                 # Package frequency only
armstat -s power,temp                   # Power meters and temperature
armstat -s temp                         # Summary temperature slots
armstat -S -s power                     # Summary power meters (up to six)
armstat -S -s power00                   # One power meter field
armstat -H power                        # Hide all power meter fields
armstat -H temp                         # Hide temperature
armstat -H ipc                          # Hide IPC fields, keep raw PMU if requested
armstat -H pmu                          # Hide raw PMU, keep IPC fields if selected
armstat -P                             # Disable perf-backed PMU collection
armstat -s ipc                          # SUM and CPU IPC, no raw PMU columns
armstat -s pmu                          # Raw PMU (cycles,instructions by default)
armstat -p cycles,instructions          # Raw counts + IPC where IPC fields are selected
armstat -p cycles                       # Raw cycles only (no IPC)
armstat -I                             # Add IPC + raw cycles/instructions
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
`freq` selects current frequency and all `Uncore00`–`Uncore03` UID fields; the
summary-only `uncore` group (alias `uncore_freq`) selects the four UID fields,
and `-s uncore00` selects one; `freq-config` selects Min/Max/Governor/Boost;
`idle` selects LPI residency, Busy/Idle/IOWait, and the summary Totl/Any busy
bounds; `idle-usage` selects per-CPU state-entry rates; `sysstat` selects
summary CtxSw/IRQs/SoftIRQs plus per-CPU `IRQ` rows; `power`, `temp`, and
`uncore` are summary-only groups. `-s all` includes every registered field plus
package rows and CPU rows; `--with-cpu` adds only the common CPU fields/rows.
`-H` always subtracts, so `-a -H uncore` and `-H uncore -a` are equivalent;
`-a -H freq` and `-H freq -a` both hide Freq and the uncore UID fields.
Slow configuration refreshes share cpufreq reads under a time budget, with
failed/expired values unavailable and `-d` reporting refresh time, sweep
duration, and data age.

Use `armstat --list` for field IDs, scopes, units, text labels, JSON keys,
column groups, common flags, group metadata, and PMU names. Text field rows use
a leading `*` for common fields (`* marks default/common fields (same as JSON
"common": true).`), include `groups=`, and the footer states that `-a`/`--all`
and `-s all` select all registered fields and package rows, that raw PMU stays
explicit (`-p`/`-I` or `-s pmu`), and that `--cpu` accepts
IDs/ranges or `core`/`package`. `--list -f json` emits `list_schema_version: 2`
with group objects (`name`, `aliases`, `description`, `field_group`,
`row_group`, `enables_cpu_rows`, `included_in_all`, `opt_in`), field metadata
(`id`, `scope`, `type`, `unit`, `label`, `json_key`, `json_path`,
`description`, `availability`, `common`, `groups`), PMU event metadata, and
nine notes. The registry currently has 80 fields (55 common): package 6 (all
uncommon), summary 45 (37 common, 8 uncommon), and CPU 29 (18 common, 11
uncommon); there are 15 column groups, 17 PMU events, and 9 notes. The `uncore` group is
summary-only (`enables_cpu_rows: false`, `included_in_all: true`,
`opt_in: false`) with aliases `uncore` and `uncore_freq`; `uncore00`–`uncore03`
carry `groups=freq,uncore`. The `power` group is summary-only
(`enables_cpu_rows: false`, `included_in_all: true`, `opt_in: false`) with
alias `power`; `power00`–`power05` carry `groups=power`. The `temp` group is
summary-only (`enables_cpu_rows: false`, `included_in_all: true`,
`opt_in: false`) with alias `temp`; `temp0`–`temp15` carry `groups=temp`. `pmu`
has `included_in_all: false` and `opt_in: true`; `all` has
`included_in_all: false` and `enables_cpu_rows: false`. Note 2 covers
declarative/union selection, `-a`/`--all`/`-s all`, `--with-cpu`, `-S`, `-H`
(including `-H all`), and CPU-row groups; note 5 covers raw PMU selection via
`-p`/`-I`/`-s pmu`; note 7 covers `included_in_all`/`opt_in` and that `pmu`
stays opt-in; note 8 covers the common default, `-S`, `--with-cpu`, and
`-a`/`--all`/`-s all` with raw PMU explicit. Fields are ordered package,
summary, then CPU, with common fields
before uncommon fields in each scope. `armstat --help` has been rewritten around
a short purpose line, `Common tasks` examples, a declarative selection
paragraph, grouped `Sampling`/`Views`/`Metrics`/`Output`/`Automation`/`Discovery and help`
sections, notes (including `--all` vs `--with-cpu`, `-H all`, narrow-terminal
guidance, `-s uncore`/`-s uncore_freq`/`-s uncore00`, `-s power`/`-s power00`,
command/probe/list/bundle/diagnostics rules), and the column-group list
(including `uncore` and its `uncore_freq` alias, `power`, and `temp`); it also documents
short-option case sensitivity and long-option spelling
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
column selection. Its sensor section prints `power_meter_00_label`,
`power_meter_00_source`, and `power_meter_00[mW]` rows through slot 5 (absent
labels/sources and unreadable values print `-`), the hwmon-to-mW normalization
note, uncore UID sources/frequencies, and then the temperature section:
`temperature_policy`, then a
`Slot Label Temperature[mC] Source` table when sensors exist; labels use the
discovered sensor labels (`thermal_zoneN/temp` `type` or `thermal_zoneN`
fallback, then hwmon `tempM_label` or `tempM` fallback, with `#2` duplicate
suffixes) and the table spans slots 0 through the slot count minus one. It cannot be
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
`-S`/`--summary`, `-o`/`--out`/`--output`, and `-D`/`--dump`.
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
registered field plus package and CPU rows; raw PMU remains explicit via
`-p`/`-I` or `-s pmu`. `--with-cpu` adds only the common CPU fields and rows.
Groups `freq`, `idle`, `pmu`, `sysstat`, and `ipc` select CPU rows
unless `-S` is used; use `-S -s freq` for a narrow summary table and
`-p cycles,instructions` when raw cycles/instructions should also compute IPC
in a view where IPC fields are selected (`-p cycles` alone does not).
Read familiar-looking fields as follows:

| turbostat concept | armstat meaning |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` is a current sysfs sample, not an interval or busy frequency |
| Hardware C0 `Busy%` | Default `Busy%` uses the software `/proc/stat` non-idle complement (`idle+iowait` excluded; steal and guest time included); it is not hardware C0 |
| `Totl%C0` | `TotlBusy%` sums valid selected CPU `Busy%`; a software approximation, not a package MSR |
| `Any%C0` | No generic ARM64 equivalent of Intel's package `MSR_PKG_ANY_CORE_C0_RES`; armstat reports guaranteed, possibly loose `AnyBusyMin%`/`AnyBusyMax%` bounds (procstat mode only), not temporal min/max or an exact hardware Any |
| `IRQ` | Summary `IRQs` is the global `/proc/stat` `intr` delta; per-CPU `IRQ` (`cpu_irq`) sums `/proc/interrupts` per-CPU columns and is a different measurement |
| Idle residency | `LPI-N` is a separate cpuidle interval statistic; its sum need not equal `Idle%` |
| Power in W | `power00`–`power05` report per-meter hwmon power in mW; text headers use `power1_label` or `power1`...`power6`; energy in joules is not provided |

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
when combined with `-a`, `-s`, `-I`, or `-p`. If PMU initialization fails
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

The unified entry point is `armstat-plot` with `summary`, `cpu`, and `report`
subcommands.

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat -S -f ndjson -o summary.ndjson -i 1
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat --all -f json -o full.json -i 1 -n 60
armstat-plot summary summary.json
armstat-plot summary summary.json --preset freq
armstat-plot summary summary.json --preset busy
armstat-plot summary summary.json --preset temp
armstat-plot summary summary.json --preset power
armstat-plot summary summary.json --preset ipc
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot summary summary.json --y1 freq --y2 power00 --y3 temp0 \
  --y4 ipc --y5 busy_percent
armstat-plot cpu cpus.csv
armstat-plot cpu cpus.csv --preset busy --top 8
armstat-plot cpu cpus.csv --preset freq -c 0-3
armstat-plot cpu cpus.csv --preset ipc --top 8
armstat-plot cpu cpus.csv --group-by node --y busy --top 8
armstat-plot summary summary.json --preset throttle
armstat-plot cpu cpus.csv --preset hotspot
armstat-plot summary summary.json --stats
armstat-plot summary before.json after.json --preset freq \
  --label before --label after
armstat-plot cpu before.csv after.csv --y busy -c 0-3 \
  --label before --label after
```

`-o`/`--out`/`--output` writes statistics to a file. JSON is an interval-object array;
NDJSON writes and flushes one complete object per line for long captures/live
consumers; CSV uses summary, package, CPU, or mixed rows by scope. All carry
`schema_version=9`, interval number, measured duration, and timestamps; loaders
accept version 9 only. `-o -` writes to stdout; command mode rejects it and
stdout aliases. Default JSON has only `summary`, with common SUM fields in
registry order (`freq`, `uncore00`...`uncore03`, `busy_percent`, `ipc`,
`power00`...`power05`, `temp0`...`temp15`, `lpi0`...`lpi7`, as available); each
`uncoreNN` appears only when its UID source is discovered and each `powerNN`
only when its power meter is discovered; each `tempNN` appears only when its
sensor slot is discovered; unreadable samples are null. Temperature JSON/CSV
values are numeric only; slot, label, source, and path come from `--probe`/`-D`.
Default CSV has
`Scope=SUM` and the same fields. `--with-cpu` adds `cpus` with the 18 common CPU
fields and no packages. `-a`/`--all`/`-s all` add `packages` and `cpus` with every
registered field and package rows; raw PMU columns still require `-p`/`-I` or
`-s pmu`. Default JSON/CSV omit `idle_percent`,
`iowait_percent`, `total_busy_percent`, `any_busy_min_percent`,
`any_busy_max_percent`, `ctx_switches`, `interrupts`,
`soft_interrupts`, CPU `lpi*_usage`, CPU `idle_percent`/`iowait_percent`,
and CPU `irq`; select them explicitly (`-s idle` adds busy bounds,
`-s sysstat` adds summary counters and CPU IRQ, `-a`/`--all`/`-s all` adds
everything). Power meter fields are common and appear by default
when discovered; `-s power` selects all of them and `-H power` hides them.

CSV requires a fixed layout: a capability change altering columns stops capture
before the affected interval with a nonzero exit; restart CSV or use JSON/NDJSON.
Existing outputs open only after initialization and baseline collection; later
failures retain the written prefix; a new capture overwrites the target.

Plotting helpers are offline viewers for saved exports; they do not collect data or
replace the text report. JSON arrays, NDJSON, and current CSV are detected by
content; `--recover-tail` discards one truncated final NDJSON record and reports it
on stderr.

Base layer: one input, summary or CPU time-series.
- With no `--preset`/`--y`, summary plots the available default overview fields
  `freq`/available `uncore00`–`uncore03`, available numeric `power00`–`power05`,
  available numeric `temp0`–`temp15`, `ipc`, and `busy_percent` as separate
  panels (`Summary Overview`; uncore
  UID fields share the Freq panel in UID order, and available numeric power slots
  share the Power panel in slot order, and available numeric temperature slots
  share the Temp panel in slot order); CPU plots available `freq`,
  `busy_percent`, and `ipc` (`CPU Overview`). Missing fields are skipped with a
  warning; if none are numeric, the error points to `--preset`/`--y`.
- Summary presets: `freq`, `power`, `temp`, `busy` (Busy%), `ipc`, and `throttle`
  (same fields as the summary overview; single input). CPU presets: `freq`,
  `busy`, `ipc`, and `hotspot` (Busy%+Freq; top 8 by max Busy%; single input).
  The summary `freq` preset plots `freq` plus available numeric
  `uncore00`–`uncore03` in UID order; the summary overview and `throttle` group
  those same UID fields into the Freq panel (missing uncore fields do not warn).
  The summary `power` preset plots every available numeric `power00`–`power05` in
  slot order (missing slots are skipped, and the preset errors with a capture
  hint when no power slot is numeric), keeps the title `Power`, and the summary
  overview and `throttle` group those slots into the Power panel (missing power
  fields are skipped with a `Power` warning). `power`/`power_mw`/`power(mw)` are
  legacy plot aliases that resolve to `power00` when present; explicit
  multi-meter plots use
  `--y power00 --y2 power01`. Plot labels are `Power1`...`Power6` for the six
  power slots and `Power` for a literal legacy `power` field; `energy`/`joules`
  are not recognized. Old JSON/NDJSON exports with a literal `power` field
  remain selectable with `--y power`, but presets and the overview do not add
  that field and `power_mw`/`power(mw)` do not fall back to it. Old CSV `power`
  columns canonicalize to `power00`.
  The summary `temp` preset plots every available numeric `temp0`–`temp15` in
  slot order (missing or non-numeric slots are skipped), keeps the title
  `Temp`, and errors with a capture hint when no temperature slot is numeric.
  Plot labels are `Temp1`–`Temp16` for `temp0`–`temp15` (`--y temp0` displays
  `Temp1`), while a literal legacy `temp` field is labeled `Temp`; the `temp`
  preset, summary overview, and `throttle` use all available numeric
  `temp0`–`temp15` in slot order. Loaders retain the legacy `vdie0`–`vdie3`,
  `vdie0(c)`–`vdie3(c)`, and `temp_vdie0`–`temp_vdie3` aliases resolving to
  `temp0`–`temp3`; old CSV temperature headers canonicalize to `temp0`–`temp3`.
  `uncore`/`uncorefreq`/`uncoremhz`/`uncore_freq` are legacy
  plot aliases for `uncore00`; explicit multi-UID plots use `--y uncore00 --y2
  uncore01`, and `--y uncore_freq` still selects a literal legacy field in old
  JSON exports. The `freq` preset keeps the title `Freq` even when it adds
  uncore UID panels.
  Memory bandwidth is not a plot field: the former `MemBW` field, MiB/s unit,
  and `mem_bw` label/alias were removed, so `--y mem_bw` reports an unknown
  field and legacy CSV `mem_bw` columns are not supported.
  `--y`/`--y1` selects the first panel and `--y2`..`--y10` add up to nine more
  panels (ten total); each field is its own panel sharing the x axis, never a
  second y-axis. 1-5 panels are single-column; 6-10 use two columns (left y1-y5,
  right y6-y10). `--preset` cannot be combined with `--y*`.
- CPU selection: `-c/--cpu` uses the same grammar as `armstat -c` (IDs/ranges
  such as `0-3`, `0..3`, `0,1,4-7`; for one input, standalone `core`/`package`
  selects the first CPU in each group, not aggregation). Requested IDs absent
  from the export are skipped with a warning. Without `-c/--cpu`, `--top`, or
  `--group-by`, CPU plots with more than 8 CPUs automatically select the top 8:
  the default overview and hotspot rank by max of the primary field (Busy% when
  available for the overview), other plots by avg (or `--rank-by`). The title
  records the rule. Use `-c/--cpu`, `--top N`, or `--group-by` to override;
  explicit selections and groups may exceed 8, and >24 estimated lines warn.
- `--sample-range` and closed `--start-time`/`--end-time` windows filter samples;
  whole-second end bounds include the entire second, date-only ends cover the
  local calendar day (including DST), fractional bounds are exact. `--last N`
  then keeps only the last N samples (applied per input in comparisons). Details are in
  [the plotting reference](docs/REFERENCE.md#plotting-exports).
- Legends/axis labels use human-readable names (`Freq`, `Busy%`, `CPU 0 · Busy%`);
  single-series panels omit the legend; multi-series panels share one legend, and
  CPU/group multi-panel plots list each CPU or group once (panel y-axis labels
  distinguish fields). Sparse series get circle markers and gaps stay broken.
  `--smooth`, `--title`, `-f/--format png|svg|pdf`, `-o/--out/--output`,
  `--output-dir`, `-l/--list` (alias of `--list-fields`), and `--list-cpus` are
  available. As in the armstat CLI, long options ignore case and treat `-`/`_` as
  equivalent; short options are case-sensitive, `-?` prints help, and preset
  names/choice values are case-insensitive.

Extensions (optional, explicit):
- Multiple INPUTs overlay captures. Fields/CPUs must match strictly; the x axis
  defaults to elapsed time since each input's start (`--align wall` uses absolute
  time); `--label` sets one legend label per input; at most 4 inputs and 8 CPUs.
  Comparisons require `--preset` or `--y/--y1..--y10`; the default overview is
  single-input only.
- CPU grouping/ranking: `--top N` (visible in the main options) with
  `--rank-by avg|max|last` (default avg; max for hotspot and default overview;
  also tunes an automatic top-8 selection), and `--group-by node|core` with
  `--aggregate avg|max|min` (aggregates all CPUs in each group; single-input).
- `--stats` prints min/avg/max/p95 and peak time for every plotted field; CPU
  plots rank the plotted CPUs or groups (default overview: max Busy%; otherwise
  the first field) and list omitted entities plus secondary tables for the other
  fields.
- Summary `--preset throttle` uses the summary overview fields/order (`freq`,
  available numeric `power00`–`power05`, available numeric `temp0`–`temp15`,
  `ipc`, `busy_percent`), skips
  unavailable fields with a warning, and is titled `Throttle`; CPU `--preset
  hotspot` remains Busy%+Freq panels for
  the top 8 CPUs by max (override with `--top` or `-c/--cpu`). Both are
  single-input.
- `--raw-labels` restores raw machine field IDs (advanced).
- Removed presets have direct recipes: `power-temp` -> `--y power00 --y2 temp0`;
  `idle-lpi` -> `--y busy_percent --y2 idle_percent` or explicit LPI fields;
  `busy-bounds`/`sysstat` and CPU `idle`/`iowait`/`irq` -> explicit `--y`/`--y2`
  (for example `--y idle_percent`, `--y irq`, `--y ctx_switches --y2 interrupts`).
  Package rows and new chart types (heatmap/delta/box) are future research, not
  current base features.

See [plotting exports](docs/REFERENCE.md#plotting-exports) for full semantics.

### HTML Reports

`armstat-plot report` builds a static, self-contained HTML report from saved exports
or an evidence bundle:

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f json -o cpus.json -i 1 -n 60
armstat-plot report summary.json cpus.json -o report.html

armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
armstat-plot report evidence/ -o report.html
```

The report embeds Summary Overview and CPU Overview SVG charts, key metric
cards, statistics tables, per-CPU statistics, warnings, and provenance
(including probe/manifest metadata from a bundle). The HTML is self-contained:
no server, no external scripts or stylesheets, and no network access. Pass one
summary export and one CPU export, or one combined export; comparison reports
are not supported yet. `--last`, `--sample-range`, `--start-time`/`--end-time`,
`-c/--cpu`, `--probe-json`, and `--smooth` filter or annotate the report. See
[HTML reports](docs/REFERENCE.md#html-reports) for the full contract.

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
groups/fields; `-a`/`--all`/`-s all` capture all 80 registered fields plus
package and CPU rows. `fields.json` includes each field's `common` flag and all
80 registry entries. `-a`/`--all`/`-s all` bundles include the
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
full view, which includes package rows), `hide`, `pmu_events`, or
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

Power discovery maps up to six `power_meter` hwmon devices to summary slots
`power00`–`power05`: candidates are `/sys/class/hwmon/hwmon*` devices named
`power_meter` exposing `power1_average` directly or under `device/`, ordered by
numeric hwmon index; labels prefer `power1_label` and otherwise fall back to
`power1`...`power6`. Additional matching devices are reported as `--probe`
candidates but do not create fields. Memory bandwidth is not reported: the
former non-mainline `mem_bytes_read` source was removed (`-s membw`/`-s mem`/
`-s mem_bw` and `-H membw` are unknown items), and mainline DDRC/CMN PMU
alternatives are not implemented. Uncore frequency maps up to four devfreq devices to UID
slots: `HISI04F1:00`–`:03` by ACPI UID, with legacy keyword-matched devices
filling any remaining slots; additional matching devices are reported as
`--probe` candidates but do not create fields.

Temperature discovery always uses labeled sensors, independent of NUMA. It
scans `/sys/class/thermal/thermal_zoneN/temp` in numeric zone order, using the
trimmed `type` file as the label (fallback `thermal_zoneN`), then
`/sys/class/hwmon/hwmonN/tempM_input` in numeric hwmon and channel order, using
`tempM_label` as the label (fallback `tempM`; no `<chip>/` prefix). Up to 16
present sensors fill summary slots 0–15 in that order; duplicate labels receive
`#2`, `#3`, and so on. The `#2` suffix only deduplicates identical labels: there
is no cross-source deduplication, so the same physical sensor exposed by both
`thermal_zone` and hwmon (for example SCMI sensors) may occupy two slots under
different labels. Slots 0–15 back summary fields `temp0`–`temp15` (JSON/CSV
`temp0`–`temp15`); text headers use the discovered label (sanitized, truncated
to 31 bytes, fallback `temp1`–`temp16`, collision suffixes). Absent slots are
hidden; CPU rows never carry temperature; negative temperatures are preserved;
per-core power/temperature are unavailable. The former `ARMSTAT_TEMP_POLICY`
override and legacy modes/policies were removed; setting it no longer changes
discovery. See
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
uncore, power, temperature, and PMU objects. Probe schema 2 no longer contains a
`memory_bandwidth` section; see the [schema guide](schemas/README.md#probe) for
migration. `busy_source.effective` is the selected policy name, not proof that
the source was readable or that per-CPU fallback occurred; `nohz_full_cpus` is
a count only and does not change source selection. The
`uncore_frequency` object lists up to four UID slots in `devices[]`
(`{uid, device, mhz}` in ascending UID order), with `supported` true when at
least one UID source is discovered, while retaining `device`/`mhz` for the first
available UID (lowest UID), `candidate_count`, and `candidates`. Text adds
`uncore_device_<i>_uid`, `_device`, and `_mhz` lines for discovered UIDs (`i` is
the array index, not the UID; `mhz` prints `unavailable` when unreadable, while
JSON uses `null`). The `package_power` object lists up to six `meters[]`
(`{index, label, source, mw}`, index 0–5 in slot order; `label` is the hwmon
`power1_label` or fallback `power1`...`power6`, and `mw` is nullable), retains
`available` (true when at least one meter `mw` is readable), `mw`/`source` for
the first readable meter (lowest index, not a sum), `candidate_count`, and
`candidates`, and no longer emits an ambiguity note. Text adds
`power_meter_<i>_index`, `power_meter_<i>_label`, `power_meter_<i>_source`, and
`power_meter_<i>_mw` lines for each discovered meter (`i` is the array/slot
index 0–5; `_mw` prints `unavailable` when unreadable). The `temperature` object reports
`policy` (`sensors`), `sensor_count`, `per_core_power`, and up to 16 `sensors[]`
entries `{slot, label, source, path, value_mc}` in slot order; labels follow the
discovery rules above (thermal `type` or `thermal_zoneN` fallback; hwmon
`tempM_label` or `tempM` fallback, without a `<chip>/` prefix) with `#2`
duplicate suffixes, and are the discovered labels before summary-header
sanitization. Text prints `temperature_policy`, `temp_sensors`,
`per_core_power`, and `temp_sensor_<i>_slot`/`_label`/`_source`/`_path`/`_value_mc`
lines. It
checks `cycles` and requested event groups on the first
selected CPU only, not scheduling or per-CPU availability; current `Freq` reads
only `cpuinfo_cur_freq` and
`scaling_cur_freq` is availability-only. `--list` reports the static registry in
text (leading `*` marks common fields, with a legend and footer explaining
`-a`/`--all`/`-s all` including package rows and raw PMU remaining explicit) or list v2
JSON (`list_schema_version: 2`). Discovery is independent of `-s`/`-H` (explicit
PMU/IPC requests may add requested-event probing).

`--probe` cannot be combined with `-i`, `-n`, `-N`, `-l`, `-D`, command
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
`-s all` full views plus package rows, the removed `membw` group/`mem_bw`
field/probe `memory_bandwidth` section/`ARMSTAT_REQUIRE_MEMBW` flag and raw-dump
`memory_read[bytes]` row, `--with-cpu` common CPU
behavior, `-H all` empty-selection failure, long-option case/`-`/`_` variants,
short-option case sensitivity, concise unknown-option errors and suggestions,
`-c` range spellings (`0-3`/`0..3`) plus `core`/`package` keywords and their
errors, group-row selections such as `-s ipc` CPU IPC rows without raw PMU
columns and `-s sysstat` summary counters plus CPU IRQ, the 80-field registry
and busy-bound/CPU-IRQ semantics, uncore UID fields, the `uncore` group
metadata and `-s uncore`/`-s uncore_freq`/`-s uncore00`/`-H uncore`/`-H freq` behavior,
power meter fields, the `power` group metadata and
`-s power`/`-s power00`/`-H power` behavior, the `temp` group metadata and
`-s temp`/`-s temp0`/`-H temp` behavior, probe `devices` (including
`ARMSTAT_REQUIRE_UNCORE` requiring at least one readable UID frequency) and
probe `package_power.meters` (including `ARMSTAT_REQUIRE_POWER` requiring at
least one positive meter `mw`), temperature sensors and `temp0`–`temp15` slots,
raw-dump power meter and temperature rows, requested-event
probes, absent `cpu.temp`/`cpu_temp_c`, `-o -`, signals, partial captures,
signal-ignore handling, structured diagnostics and results, `--require-complete`,
a complete evidence bundle with manifest, and resources.
The summary soak uses `-S -a`, which now selects all summary fields (including
sysstat, power meters, and busy bounds), equivalent to `-S -s all`;
`target_resources` also budgets `/proc/interrupts` (proc count 3); the automatic
FD ceiling formula itself includes exposed uncore UID `cur_freq` paths and
exposed power meter `power1_average` paths (at most six). See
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
