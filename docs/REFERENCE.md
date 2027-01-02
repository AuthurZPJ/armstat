<!-- SPDX-License-Identifier: GPL-2.0 -->
# armstat Reference

<p align="center">
  <a href="../README.md">README</a> | <a href="REFERENCE.zh-CN.md">简体中文</a>
</p>

This is the single source for architecture, formulas, contracts, and validation.
The [README](../README.md) covers normal use; `man armstat` lists installed
options; [schemas/README.md](../schemas/README.md) documents schema validation.

## Repository layout and architecture

| Directory | Responsibility |
|---|---|
| `src/app/` | CLI, startup, sampling loop, signals, output lifecycle, command groups |
| `src/core/` | Collector snapshots, sample caches, aggregation, CPU inventory, deadlines |
| `src/platform/` | Linux/ARM procfs, sysfs, hwmon, cpufreq/cpuidle, power, PMU backends |
| `src/output/` | Field registry, owned interval records, text/JSON/CSV/NDJSON serializers |
| `scripts/` | Export loaders, plotting helpers, MCP adapter (`armstat_mcp.py`), schema generator |
| `schemas/` | JSON Schemas and validation guide for machine-readable outputs |
| `tests/` | Regression tests and ARM64 target acceptance |

Headers are private interfaces; there is no public C library API. The pipeline is
`collect sys_snapshot -> calculate interval_stats -> build interval_record ->
serialize`. Collection reads raw samples, aggregation derives deltas/percentages,
and serializers consume one self-contained record. Raw diagnostics use
`output/formatter_raw.c` after one snapshot, bypassing aggregation and view selection.

The first snapshot is the baseline. Later samples use monotonic deadlines anchored
to it; collection/output time reduces the next wait, missed deadlines are skipped,
and formulas use measured `interval_delta_us`. `-d` reports collection,
aggregation, output time, and skipped deadlines. Output is synchronous, so
backpressure increases measured intervals. Interval mode handles INT/TERM/HUP/QUIT
itself, closes a JSON array, and flushes completed output; command mode and child
status are specified under [output lifecycle](#output-lifecycle) and
[signals](#signals-and-partial-captures).

Ownership and change map: see `AGENTS.md`.

## Metric invariants and sources

`armstat --list` is the authoritative field registry. `Δ` is the difference between
valid consecutive samples, `T_us` the measured duration, and `T_s = T_us / 1e6`.

| Fields | Source | Calculation / unit |
|---|---|---|
| `CPU`, `Pkg`, `Core`, `Node` | CPU inventory and Linux topology | Real IDs; CPU rows sorted by CPU ID |
| `Freq` | CPU `cpufreq/cpuinfo_cur_freq` | kHz / 1000 → MHz; current point sample |
| `Min`, `Max` | `scaling_min_freq`, `scaling_max_freq` | kHz / 1000 → MHz; configured limits |
| `Governor`, `Boost` | `scaling_governor`, per-CPU or global `cpufreq/boost` | Cached string / boolean |
| `Uncore00`–`Uncore03` | `/sys/class/devfreq/HISI04F1:00`–`:03/cur_freq` by ACPI UID; legacy keyword devfreq fills remaining UID slots | Hz / 1e6 → MHz; summary-only current point sample; at most four UID slots |
| `Idle%` | Per-CPU `/proc/stat` idle + iowait (or schedstat runtime complement) | `Δ` ticks → µs, then `/ T_us * 100`; over-interval deltas clamp |
| `IOWait%` | Per-CPU `/proc/stat` iowait | Convert `Δ` to µs, then `/ T_us * 100`; over-interval deltas clamp; independent valid set |
| `Busy%` | Selected utilization policy | `100 - Idle%`; procstat includes steal and guest time already counted in user/nice; schedstat uses clamped runtime `Δ / elapsed_ns * 100` |
| `TotlBusy%` | Valid selected CPU `Busy%` | `Σ Busy%` over valid selected CPUs → 0..N*100; summary-only; software approximation of turbostat `Totl%C0` |
| `AnyBusyMin%`, `AnyBusyMax%` | Valid selected CPU `Busy%` | `max(valid selected CPU Busy%)` and `min(100, TotlBusy%)`; guaranteed, possibly loose procstat bounds, not temporal min/max or schedstat bounds |
| `LPI-N`, `LPI-N_usage` | CPU `cpuidle/stateN/time`, `usage` | `Δtime_us / T_us * 100`; `Δusage / T_s` |
| `power00`–`power05` (`power1`–`power6` or discovered `power1_label`) | Up to six `power_meter` hwmon devices exposing `power1_average` (`hwmonX/` or `hwmonX/device/`), ordered by numeric hwmon index | Mean of endpoint samples per meter in mW; summary-only; further candidates are probe-only |
| `temp0`–`temp15` | Temperature discovery below | Summary slots 0–15; m°C / 1000 → °C |
| `CtxSw`, `IRQs`, `SoftIRQs` | `/proc/stat` ctxt, intr, softirq (summary scope) | `Δ` → count/interval; global counters |
| `IRQ` (`cpu_irq`) | Per-CPU `/proc/interrupts` columns | Sum that CPU's column across interrupt rows; `Δ` → count/interval |
| PMU, `IPC` | Per-CPU perf groups | Scaled interval counts; `instructions / cycles` |

Frequency at SUM/package scope averages valid current samples; it is not an
interval-average or busy frequency. Each power meter reports its own endpoint-average
power, not cumulative energy; armstat does not derive interval joules. System and
PMU counts are not per-second rates. Display precision is not a sensor-accuracy
guarantee. Uncore UID fields are independent per-device point samples, not averaged
across UIDs, not derived from CPU frequency, and not filtered by `-c`. Power fields
are independent per-meter summary slots; text headers use `power1_label` when
present, else `power1`–`power6` by slot (sanitized/truncated to 31 bytes, `#2`
collision suffixes); JSON/CSV keys are fixed at `power00`–`power05`. There is no
Energy field, `energy` group, or `-J`/`--joules` option.

MemBW is not reported: the former `mem_bw` used non-mainline, vendor-BSP-specific
`/sys/class/memory/mem*/mem_bytes_read` (read-only, unsuitable for multi-instance
`unique`); mainline DDRC/CMN PMU alternatives are not implemented. `-s membw`,
`-s mem`, `-s mem_bw`, `-H membw`, and `-s all,membw` are unknown items; interval,
probe, raw-dump, and plot output no longer expose memory bandwidth.

Summary temperature fields are 16 summary-only common degC slots `temp0`–`temp15`
(field IDs, JSON, and CSV keys identical); static labels are `Temp1`–`Temp16`, and
runtime text headers use discovered sensor labels. Sensors whose hwmon label is
absent display the slot label `TempN`; labels colliding with stable IDs or other
static labels receive `#N` suffixes.
Interval JSON/CSV carry only numeric values; slot, label, source, and path are
discovery metadata reported by `--probe` and `-D`.

### Busy/Idle and LPI

**Procstat accounting.** `--busy-source auto` and `procstat` read per-CPU
`/proc/stat` fields `user nice system idle iowait` (other fields are not read).
`idle = idle + iowait`, so `Idle% = Δ(idle+iowait) / Δt * 100` and
`Busy% = 100 - Idle%`. Busy% is the non-idle complement: it includes `user`,
`nice`, `system`, `irq`, `softirq`, `steal`, and `guest`/`guest_nice` time (guest
time is already in `user`/`nice`), while idle and iowait are excluded. On a VM,
`steal` appears in Busy%: Busy% means "not idle", not "executing", and is not
hardware C0. `auto` currently always selects procstat, including on `nohz_full`
CPUs; the nohz_full mask is only counted for `--probe`.

**Validity, clamping, and short intervals.** Per-CPU idle, iowait, or runtime
deltas require monotonic valid consecutive readings; otherwise that component is
unavailable and re-baselines next sample. `USER_HZ` comes from
`sysconf(_SC_CLK_TCK)` (normally 100). Over-interval deltas clamp: idle can produce
`Idle% = 100`/`Busy% = 0`, iowait `IOWait% = 100`, schedstat runtime `Busy% = 100`;
only conversion overflow or invalid `USER_HZ` makes conversion unavailable. procfs
is read after snapshot start, so short intervals combine quantization and
read-offset effects; use about one second. Under NO_HZ, `/proc/stat` idle/iowait
can deviate from wall time, and clamping can make an apparently fully idle interval.

**IOWait and denominators.** `IOWait%` is a separate per-CPU `iowait` delta. The
kernel documents iowait as unreliable and it can decrease; monotonicity is checked
independently of idle, and summary/package IOWait uses its own valid-CPU set and
denominator, so it can be available when Idle/Busy is not and is not guaranteed to
be an Idle subset. In procstat mode iowait is part of idle accounting when both are
valid; schedstat keeps IOWait as an independent procstat observation. Summary and
package means average only valid CPUs; invalid CPUs are excluded, so denominators
can change and may be smaller than tracked count. Package `CPUs` is tracked count,
not the valid denominator.

**Busy bounds.** `TotlBusy%`, `AnyBusyMin%`, and `AnyBusyMax%` are summary-only
software statistics from valid selected per-CPU `Busy%`. `TotlBusy%` sums valid
selected CPUs (`0..N*100`); `AnyBusyMin%` is the maximum valid selected CPU
`Busy%`; `AnyBusyMax%` is `min(100, TotlBusy%)`. For procstat time fractions, the
fraction of time with at least one valid selected CPU busy lies between
`AnyBusyMin%` and `AnyBusyMax%`: guaranteed, possibly loose lower/upper bounds, not
temporal minima/maxima, and not applicable as time bounds in schedstat mode. No
valid CPU makes all three unavailable. They approximate turbostat `Totl%C0`; ARM64
has no generic equivalent of Intel's `MSR_PKG_ANY_CORE_C0_RES`, so armstat does not
fabricate exact `Any%C0`. They are uncommon and summary-only: default, `-S`, and
`--with-cpu` omit them; `-s idle`, `-a`/`--all`/`-s all`, and `-S -s idle` include
them.

**Schedstat and LPI.** `--busy-source schedstat` (alias `task-clock`) derives
`Busy%` from `/proc/schedstat` field 7 runtime and `Idle%` as its complement;
`IOWait%` remains a procstat observation. Runtime settles at task switches, so
ongoing execution, idle IRQ/softirq time, and long-running/nohz_full tasks can be
missing; runtime deltas clamp. The reader accepts version numbers 10–17 with nine
numeric CPU fields; older layouts (for example v14's 12-field row) fall back per
CPU to procstat, as do missing/unsupported/invalid records, so one interval can mix
sources. `--probe`'s `busy_source.effective` is the selected policy name, not proof
of readability or fallback.

LPI states are independent sysfs statistics: no residual redistribution, 100% cap,
or default `IdleGap`; their sum need not equal Idle. Only states 0–7 are exposed as
columns; `--probe` reports names for up to 16 discovered states. Time settles on
state exit, so long idle may report zero earlier and over 100% afterward; software
residency does not prove hardware depth. Missing/disabled/failed/reset values are
independently unavailable; each SUM LPI state requires valid data from every
selected CPU before averaging.

### Per-CPU IRQ

`cpu_irq` (text `IRQ`, JSON/CSV `cpus[].irq`, group `sysstat`) is the interval
delta of the sum of that CPU's per-CPU column in `/proc/interrupts` across interrupt
rows. Global error/missed-counter rows are skipped case-insensitively (ARM64
`Err:`, even with one CPU column; x86 `ERR:`/`MIS:`); complete per-CPU rows such as
ARM64 IPI rows are counted; rows without complete per-CPU columns are skipped.
A readable `/proc/interrupts` with the selected CPU's column and at least one
complete per-CPU count row makes that CPU's IRQ available; non-monotonic deltas
leave it unavailable for the interval. Per-CPU IRQ is distinct from summary `IRQs`
(global `/proc/stat` `intr` delta); they need not match. Missing/unreadable files,
absent columns, or no complete row affect only the affected CPU's IRQ. Hotplug
rebuilds state and baseline. Unavailable values are `-`/`null`/empty.

`-s cpu_irq` selects the exact field and enables CPU rows; `-s IRQ` resolves to the
`sysstat` group because group aliases precede labels. `-s sysstat`/`-s irq` selects
summary CtxSw/IRQs/SoftIRQs plus CPU IRQ rows; `-S -s sysstat` keeps only summary
fields. Default, `-S`, and `--with-cpu` exclude CPU IRQ; `-a`/`--all`/`-s all`
include it.

### PMU

Per-CPU IRQ is independent of perf. Common views (default, `-S`, `--with-cpu`,
`-a`/`--all`, `-s all`, `-s cpu`) attempt IPC using `cycles,instructions`;
automatic IPC adds no raw columns or row scopes and needs 2N perf descriptors for N
selected CPUs. If any CPU group fails startup, automatic counters close and IPC is
hidden; only `-d` reports it. `-H ipc` hides IPC and prevents automatic collection
when no raw request remains; `-H pmu` hides raw PMU while preserving IPC.
`-P`/`--no-perf` prevents PMU initialization and skips perf probing; it conflicts
with explicit PMU/IPC requests regardless of order, but is compatible with
`-a`/`--all`/`-s all`/`--with-cpu` (IPC unavailable, no raw PMU). Busy/Idle source
rules are unchanged.

Explicit `-I`, `-p`, or IPC field/group requests retain diagnostics and unavailable
columns. `-p` appends requested raw event columns after selected base fields and
suppresses automatic PMU discovery. A custom list whose literal tokens include both
`cycles` and `instructions` (comma-separated, optional whitespace) also computes IPC
where IPC fields are selected; no events are appended and automatic discovery stays
off. In an explicit `-s` selection without IPC, the pair adds raw columns only;
`-I` or explicit IPC adds IPC. Single-event/nonliteral lists (`-p cycles`,
`-p instructions`, `-p 0x11,instructions`) do not compute IPC. `-I` supplies a
missing baseline event and shows raw cycles/instructions plus summary/CPU IPC;
`-s ipc` selects summary/CPU IPC without raw counts; `-s pmu` selects raw PMU
(default `cycles,instructions` unless `-p` customizes) without IPC. Without explicit
`-s`, `-p`/`-I` keep common SUM and include common CPU rows (unless `-S`, `-H cpu`,
or `-H all` suppresses rows, or `-H pmu` removes the trigger); with explicit `-s`,
they add requested columns to that selection. `-H all` clears everything and fails
normal startup with `runtime.no_output_columns`, even with `-a`, `-s`, `-I`, or
`-p`. If PMU initialization fails for a custom `-p` list, explicit diagnostics still
apply and columns remain unavailable; after automatic startup succeeds, later
invalid reads leave IPC visible as unavailable, preserving CSV layout.

Perf groups open per selected CPU. Each interval count is
`round(Δcount * Δtime_enabled / Δtime_running)` with exact integer arithmetic.
Intervals are classified from time deltas: no enabled time is not measured, enabled
without running time is unscheduled, advancing running time is scheduled; baseline
reads are not classified. Failed, short, reset, or unscheduled reads are unavailable;
invalid time deltas, scaling overflow, or per-CPU cumulative overflow invalidate the
whole CPU group and start a new epoch. A group can open but never schedule when it
requests more events than the PMU implements or another perf user blocks it. All-CPU
and partial unscheduled diagnostics are independent, require two consecutive
intervals of their kind, warn once per episode, and re-arm on a non-matching or
fully scheduled interval; affected columns are unavailable. Explicit requests warn
without `-d`; automatic IPC warns only with `-d`. Explicit startup failures classify
the last errno: `EACCES`/`EPERM` (permissions), `EMFILE`/`ENFILE` (descriptor
limit), `ENODEV`/`ENOENT` (unavailable CPU/event), `EINVAL`/`EOPNOTSUPP`
(unsupported event/group), `ENOSYS` (`perf_event_open()` unavailable). Summary
counts sum per-CPU deltas, requiring every selected CPU and rejecting 64-bit sum
overflow. IPC requires valid named `cycles` and `instructions` with nonzero cycles.

### Sensor mapping and missing data

Power discovery scans `/sys/class/hwmon/hwmon*` in numeric order for `name =
power_meter` with `power1_average` under `hwmonX/` or `hwmonX/device/` (pre-v6.15).
The first six candidates fill slots 0–5; further candidates are probe-only. Labels
prefer `power1_label`, else `power1`–`power6` by slot, with `#2`/`#3` suffixes for
duplicates. Each discovered slot is summary-only `powerNN`, present while its meter
is discovered; transient read failures leave values unavailable.

Uncore uses up to four UID slots: `/sys/class/devfreq/HISI04F1:00`–`:03` by ACPI
UID 00–03, with devfreq names containing `uncore`, `interconnect`, `fabric`, or
`ccix`, or token-bounded `noc`/`cci`/`ccn`/`cmn`, filling remaining UID slots in
sorted name order. Each
discovered UID becomes summary-only `uncoreNN`; further candidates (including
`HISI04F1` UIDs above 03 and keyword matches beyond four) appear only in `--probe`.
UID reads are not filtered by `-c`.

Temperature discovery is independent of NUMA. It scans
`/sys/class/thermal/thermal_zoneN/temp` in numeric zone order using trimmed `type`
as label (fallback `thermal_zoneN`), then `/sys/class/hwmon/hwmonN/tempM_input` in
numeric hwmon/channel order using `tempM_label` (fallback `tempM`, no `<chip>/`
prefix). Up to 16 present sensors fill slots 0–15 in that order. Duplicate labels
receive `#2`, `#3`, and so on; there is no cross-source deduplication, so one
physical sensor exposed by both `thermal_zone` and hwmon (for example SCMI) may
occupy two slots under different labels. Negative temperatures are preserved.
CPU rows never carry temperature. There is no temperature policy override or
disable switch: former `ARMSTAT_TEMP_POLICY`, `thermal-zone-index`, `auto`, and
`none`/`disabled` modes were removed. The former `temp_vdie0`–`temp_vdie3` field
IDs are removed (`-s temp_vdie0` is unknown). Text headers sanitize the discovered
label (ASCII control chars, spaces, tabs → `_`, truncate to 31 bytes). A hwmon
sensor using the synthetic `tempM` fallback displays the slot label `TempN`;
labels colliding with a stable ID or another slot's static label receive `#2`/
`#3` suffixes. Machine keys remain stable. Summary availability follows the slot
mask: absent slots are hidden, and
failed readings are independently unavailable. Per-core power/temperature and
dedicated core aggregate rows are not provided.

Unavailable inputs stay unavailable through aggregation/serialization. Failed reads
invalidate dependent fields; cumulative sources re-baseline on recovery; a valid
zero remains data.

## Output contract

JSON/NDJSON/CSV interval exports and plot loaders use **schema version 9**.
Version 8 LPI fields were residual-adjusted and must not be mixed with v9. The
machine-readable contracts are:

| Contract | Version | Schema |
|---|---|---|
| Interval export object | `schema_version: 9` | [armstat-interval-v9.schema.json](../schemas/armstat-interval-v9.schema.json) |
| Probe JSON report | `probe_schema_version: 2` | [armstat-probe-v2.schema.json](../schemas/armstat-probe-v2.schema.json) |
| List metadata | `list_schema_version: 2` | [armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json) |
| Structured diagnostics | `diagnostic_schema_version: 1` | [armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json) |
| Evidence manifest | `manifest_schema_version: 1` | [armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json) |

`--list` is generated from the serializer's field registry; `--probe` emits text
by default or one JSON object with `-f json`. Probe PMU checks are open-only.
Detailed schema validation lives in [schemas/README.md](../schemas/README.md);
installed builds place schemas under `PREFIX/share/armstat/schemas`.

### Column selection

Common columns are the default; the registry marks each field `common`. Human
reading order:

- **SUM common**: `summary_freq_mhz` (`Freq`), `uncore00`–`uncore03`
  (`Uncore00`–`Uncore03`), `busy_percent` (`Busy%`), `ipc` (`IPC`),
  `power00`–`power05` (`power1`–`power6` or discovered `power1_label`),
  `temp0`–`temp15` (discovered labels, static labels `Temp1`–`Temp16`), and
  `sum_idle_state0`–`sum_idle_state7` (`LPI-0`–`LPI-7`, discovered cpuidle states).
- **CPU common**: `package` (`Pkg`), `core` (`Core`), `numa_node` (`Node`),
  `freq_mhz` (`Freq`), `min_freq_mhz` (`Min`), `max_freq_mhz` (`Max`),
  `governor` (`Governor`), `boost` (`Boost`), `cpu_busy_percent` (`Busy%`),
  `cpu_ipc` (`IPC`), and `idle_state0`–`idle_state7` (`LPI-0`–`LPI-7`).

The registry has 80 fields (55 common): package 6 (all uncommon), summary 45
(37 common, 8 uncommon), CPU 29 (18 common, 11 uncommon); 15 groups, 17 built-in
PMU events, and 9 notes. Common fields appear only when their source exists:
uncore/power/temperature/LPI slots are discovered, and IPC needs the
cycles/instructions pair. `-P` hides IPC availability; `-H` can hide any field or
group.

Selection is declarative and order-independent. Every `-s`/`--show` token joins
one union; `-H`/`--hide` always subtracts regardless of position. There is no
first-`-s` reset, no restore by a later `-a`/`-s`, and no order-sensitive `-H all`
recovery. `-a`/`--all` and `-s all` select all registered fields plus package and
CPU rows; `--with-cpu` adds common CPU fields/rows; `-S` keeps summary-only fields
and suppresses CPU/package rows.

| Invocation | SUM | CPU rows | Package rows | Columns |
|---|---|---|---|---|
| Default / `-S` | common SUM (37 static; about 21 + discovered temperature sensors at runtime) | no | no | common SUM |
| `--with-cpu` (no `-s`) | common SUM | common CPU | no | 37 common SUM + 18 common CPU |
| `--with-cpu` with `-s` | selected summary | yes | selection | selected + 18 common CPU; no common SUM added; package rows follow selection |
| `-s cpu` | none | common CPU | no | 18 common CPU |
| `-a`, `--all`, `-s all` | all summary | yes | all 6 | all 80 registered fields; raw PMU still explicit |
| `-S -a`, `-S --all`, `-S -s all` | all summary | no | no | all 45 summary fields |
| Explicit `-s ...` | requested | requested groups/fields | requested | union; common defaults not added |
| `-p` / `-I` with no `-s` | common SUM + PMU/IPC | common CPU | no | common SUM/CPU + requested PMU/IPC |
| `-p` / `-I` with `-s` | selected + PMU/IPC | requested/PMU rows | requested | selected + requested PMU/IPC |

Groups that select CPU rows are `cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, and `ipc`; they add CPU rows unless `-S`
suppresses rows or `-H` removes them. `cpu` is the CPU-only common shortcut;
`-S -s cpu` has no summary field and fails startup. `freq` selects current
frequency and all `Uncore00`–`Uncore03` UID fields; the summary-only `uncore`
group (aliases `uncore`, `uncore_freq`) selects the four UID fields, and
`-s uncore00` selects one; `freq-config` selects Min/Max/Governor/Boost; `idle`
selects LPI residency, Busy/Idle/IOWait, and summary Totl/Any bounds; `idle-usage`
selects per-CPU state-entry rates; `sysstat`/`irq` selects summary
CtxSw/IRQs/SoftIRQs plus CPU IRQ; `ipc` selects summary/CPU IPC using the
cycles/instructions pair; `pmu` selects raw PMU (default `cycles,instructions`
unless `-p` customizes); `core`/`numa` select CPU identity fields. `power`, `temp`,
and `uncore` are summary-only; `power` selects all `power00`–`power05`, `temp`
selects all 16 `temp0`–`temp15` (absent slots hidden), and `pkg`/`package` selects
package rows only. `uncore_freq` is a group alias, not a field ID.

`--with-cpu` is long-only and not the full view; its behavior is in the table
above (`-S -s freq --with-cpu` emits summary `Freq`; `-s cpu --with-cpu` is the
CPU-only shortcut). `-a` can be narrowed with `-H`, for example `-a -H cpu`,
`-a -H pkg`, or `-a -H uncore`; `-a` is not an alias for `--with-cpu`; `--export`
and `-O` are rejected. Package fields are `pkg_id`, `pkg_freq_mhz`,
`pkg_busy_percent`, `pkg_idle_percent`, `pkg_iowait_percent`, and `pkg_cpu_count`,
all uncommon; request them with `-s pkg`/`-s package`, an exact package field, or
`-a`/`--all`/`-s all`.

`-S` emits only summary-scope fields and suppresses CPU/package rows. With no
explicit selection it is common SUM; `-S -a`/`-S --all`/`-S -s all` emit all 45
summary fields. A selection with no summary field under `-S` (for example
`-S -s cpu`, `-S -s cpu_irq`, `-S -s pkg`) fails startup.

`-H` always subtracts: `-H cpu` removes CPU rows and CPU fields; `-H pkg` removes
package rows, package fields, and CPU `Pkg`; `-H pmu` hides raw PMU while
preserving IPC; `-H ipc` hides IPC while preserving raw PMU; `-H uncore` hides
`uncore00`–`uncore03`; `-H power` hides power fields; `-H temp` hides temperature;
`-H freq` hides `Freq` and all four UID fields. `-H all` clears every field and
raw PMU column; with any other option it still selects nothing. Structurally empty selections
(for example `-H all`, `-S -s cpu`, `-S -s cpu_irq`, `-S -s pkg`, `-s pmu -H pmu`,
`-s ipc -H ipc`) fail during argument resolution; selections that can become empty
only after discovery (`-s temp` without sensors, `-s uncore` without an uncore
source, `-s power`/`-s power00` without a meter) fail the startup check after
discovery. `--list`, `--probe`, and `-D` ignore view selection and are not subject
to this error. Visible columns with unavailable values remain valid selections.

`-p`, `-I`, and `-P` raw PMU/IPC semantics are specified under [PMU](#pmu).
`-D` ignores view selection, is compatible with `-a`/`--all`/`-s all`/`-P`/`-H
all`, and conflicts with explicit PMU/IPC requests.

Group names are case-insensitive and precede exact stable IDs, which precede
text/JSON aliases. Shared aliases select fields without expanding row scopes.
Stable CPU field IDs and CPU-only aliases such as `Min`, `Governor`, and
`lpi0_usage` enable CPU rows; package field IDs and `pkg`/`package` enable package
rows. `irq` selects `sysstat`; `-s cpu_irq` selects exact CPU IRQ; `-s IRQ`
resolves to `sysstat` because group aliases precede labels. `uncore_freq` is a
group alias, not a field ID. Unknown tokens fail at startup and point to `--list`.

### CPU filtering

`-c`/`--cpu` filters sampling resources and CPU-derived SUM values, not only
displayed rows; platform sensors and global counters keep their scope. It accepts
real CPU IDs/ranges such as `0,1,4-7` or `0..3` (dash and `..` are equivalent;
mixed/repeated separators are rejected), or standalone case-insensitive keywords
`core` and `package` with optional surrounding whitespace. A keyword must be used
alone; mixing it with other tokens reports `cpu.keyword_mixed` (`must be used
alone`). `core` selects the first online CPU per `(package, core)` and `package`
the first online CPU per package, ascending by CPU ID, using
`/sys/devices/system/cpu/cpuN/topology/{core_id,physical_package_id}`. Resolution
is deferred to inventory initialization, so `-c core` is accepted during parsing
(for example `--list -c core`) but sampling requires readable topology and fails
with `cpu.keyword_topology` otherwise; hotplug re-resolves the representative set.
Invalid ranges/IDs produce a short error with a `Next:` hint. `--probe` reports the
resulting selected/tracked CPUs and topology. The summary covers filtered CPUs and
remains visible with expanded CPU rows; `-s cpu` stays CPU-only, and
`-S --cpu ...` gives a filtered summary alone.

### Command-line parsing and aliases

Long options ignore case and treat `-` and `_` as equivalent: `--summary`/
`--Summary`, `--dump`/`--Dump`, `--num-iterations`/`--num_iterations`,
`--header-iterations`/`--header_iterations`, `--busy-source`/`--busy_source`,
`--pmu-events`/`--pmu_events`, `--no-perf`/`--no_perf`, `--with-cpu`/`--with_cpu`,
`--out`/`--output`, `--quiet-all`/`--quiet_all`/`--no-headers`, and
`--require-complete`/`--require_complete` all work. `--all` is valid; `--export`
and `-O` are rejected. Short options are case-sensitive: `-s` show vs `-S` summary,
`-p` PMU vs `-P` no-perf, `-d` debug vs `-D` dump, `-a` all; `--with-cpu` has no
short form. `-h` and `-?` print help.

Unknown options produce concise two-line errors instead of full help: `Error:
unrecognized option '--summry'` plus `Next: did you mean '--summary'? Run 'armstat
--help' for all options.` when a suggestion exists, else a generic `Next: run
'armstat --help'...`. Missing arguments and unexpected arguments to no-argument
options are short errors too. With `--diagnostics=json`, these are
`cli.unrecognized_option`, `cli.missing_option_argument`, or
`cli.unexpected_option_argument` error records followed by the final result.

`--help` has a purpose line, `Common tasks` examples, a declarative selection
paragraph, grouped `Sampling`/`Views`/`Metrics`/`Output`/`Automation`/`Discovery
and help` sections, notes (including `--all` vs `--with-cpu`, `-H all`,
narrow-terminal guidance, uncore/power selection, and command/probe/list/bundle/
diagnostics rules), and the column-group list. `--list` text marks common fields
with `*`, prints the legend `* marks default/common fields (same as JSON "common":
true).`, and its footer states that `-a`/`--all` and `-s all` select all registered
fields and package rows, raw PMU stays explicit (`-p`/`-I` or `-s pmu`), and
`--cpu` accepts IDs/ranges or `core`/`package`.

### Text

SUM-only output uses a continuous table with one timestamped row per interval
(default, `-S`, matching `-s`); other views use interval markers, measured seconds,
and blank separators. Text timestamps keep date/timezone and three fractional
digits. Headers include units and repeat on label/selection/width changes; row-key
widths accommodate sparse package IDs. `-q`/`--quiet` hides only the startup banner;
`--quiet-all` also removes markers, timestamps, and headers. Machine keys are unchanged.

Default common SUM has `Timestamp` and `SUM` row keys, then `Freq[MHz]`,
`Uncore00[MHz]`...`Uncore03[MHz]`, `Busy%`, `IPC[insn/cyc]`, discovered power
labels, discovered temperature labels, and `LPI-0`...`LPI-N`. `--with-cpu` uses
interval blocks: SUM, then CPU rows with `CPU`, `Pkg`, `Core`, `Node`, `Freq`,
`Min`, `Max`, `Governor`, `Boost`, `Busy%`, `IPC`, and LPI. `-a`/`--all`/`-s all`
add the Pkg section and remaining fields in registry order (`IRQ` last in CPU
columns); `-p`/`-I` append raw PMU headers.

On a terminal with reported size, headers repeat automatically: SUM-only uses a
screen-line budget; other views start each section per interval and repeat within
long tables. `-N N` overrides (positive repeats every N; zero prints at startup and
layout changes); pipes/redirection/no-size terminals default to `-N 0`.
`--quiet-all` suppresses interval headers. Narrow terminals are not reduced: with
8 LPI states and maximum sensors the SUM table is wide. The reliable narrow recipe
is `-S -s summary_freq_mhz,busy_percent`; `-S -s freq` stays narrow only with
few/no uncore UIDs; `-S -s freq,idle` adds bounds and per-LPI columns. Interactive
TTY text with automatic headers emits one stderr hint (`diag_info`; one `info` JSON
line with `--diagnostics=json`) when a table exceeds terminal width; pipes,
redirection, explicit `-N`, and `--quiet-all` do not prompt. The hint does not
change stdout.

`-D`/`--Dump` collects available proc/sysfs sources once without sleeping, ignoring
view selection (`-c` still limits CPUs): cumulative procstat/schedstat and cpuidle
counters, CPU configuration, and current sensors with units; it reads schedstat
without a source override and up to 16 cpuidle states. Sensor output prints
`power_meter_%02d_label`/`_source`/`[mW]` for slots 0–5, the hwmon-to-mW note,
`uncore_source_%02d`/`uncore_frequency_%02d[Hz]` for UIDs 0–3,
`temperature_policy`, and `Slot`/`Label`/`Temperature[mC]`/`Source` rows (discovered
labels, `#2` suffixes, unavailable `-`, no sensors `temperature[mC]: -`). It
calculates no delta/rate/percentage/energy and opens no perf events; quiet options
do not alter the body and `-N` has no effect. `-D` conflicts with `-i`/`-n`, a
command, `--probe`, `-l`, non-text formats, and explicit PMU/IPC requests; it is
compatible with `-a`/`--all`/`-s all`, `-P`, and `-H all`.

### JSON

The top-level array contains one object per interval. Required metadata:
`schema_version`, one-based `interval`, measured `duration_us`, `timestamp`
(sample-end Unix seconds), `timestamp_ns` (same wall time, preferred for
programmatic axes), and `timestamp_iso` (local RFC 3339 with nine fractional
digits); duration describes the measured window, not the requested interval. Each
object has selected `summary`, `packages`, and `cpus` sections. Packages use `package` identity; CPUs
use real Linux `cpu` IDs. Default and `-S` emit only summary with common SUM
fields; `--with-cpu` adds `cpus` with 18 common CPU fields and no packages;
`-a`/`--all`/`-s all` add `packages` and `cpus` with all 80 registered fields and
package rows; raw PMU still requires `-p`/`-I` or `-s pmu`. Explicit groups that
select CPU rows emit summary and CPU sections unless `-S` is used. Summary
`total_busy_percent`, `any_busy_min_percent`, and `any_busy_max_percent` follow
`iowait_percent`; `any_busy_max_percent` is followed directly by `ctx_switches`.
CPU `irq` is the last CPU uncommon field. Per-CPU IRQ is selected by
`-s sysstat`/`-s irq`, `-s cpu_irq`, or `-a`/`--all`/`-s all`; default, `-S`, and
`--with-cpu` exclude it.

Registry order is package, summary common then uncommon, CPU common then uncommon;
each object emits selected fields in scope order with identity keys first. Raw PMU
columns follow selected base fields. Top-level section order is not a contract.
Default summary keys are `freq`, `uncore00`–`uncore03` (each when discovered),
`busy_percent`, `ipc` (when automatic IPC succeeds), `power00`–`power05` (each when
discovered), `temp0`–`temp15` (each when discovered), and `lpi0`–`lpi7` (discovered
states). `--with-cpu` CPU common keys are `cpu`, `package`, `core`, `node`, `freq`,
`min`, `max`, `governor`, `boost`, `busy_percent`, `ipc`, and `lpi0`–`lpi7`.
Summary `idle_percent`, `iowait_percent`, `total_busy_percent`,
`any_busy_min_percent`, `any_busy_max_percent`, `ctx_switches`, `interrupts`,
`soft_interrupts`, and CPU `lpi*_usage`, `idle_percent`, `iowait_percent`, `irq`
require explicit selection (or `-a`/`--all`/`-s all`); raw PMU requires `-p`/`-I`
or `-s pmu`. Power/temperature/uncore keys are fixed regardless of runtime labels;
CPU rows never include temperature, power, or uncore fields. Missing/non-finite
numbers and missing strings are `null`; available Boost is boolean; strings are
JSON-escaped. The array is finalized on orderly exit; abrupt termination can leave
an incomplete document.

### NDJSON

`-f ndjson` uses the same interval objects, selection, and schema, one complete
object per line with no enclosing array. Strings retain JSON escaping, so a newline
inside a value cannot split a record. Every sample is flushed; an empty capture
writes no records. Plot loaders identify arrays and NDJSON by content, including
`.ndjson`/`.jsonl`; strict validation is the default. `--recover-tail` may discard
one final record only when it has no line ending and is an incomplete but otherwise
valid JSON-object prefix; it reports the discard on stderr. A complete final object
without a newline is accepted. Complete malformed objects, duplicate keys, invalid
constants, and earlier corruption remain errors; JSON arrays and CSV reject the
option. Flushing is not an `fsync` guarantee.

### CSV

One header defines the layout. Default output is summary-only:

| Selected scopes | Identity columns |
|---|---|
| Summary only | `Scope`, value `SUM` |
| Package only | `Package` |
| CPU only | `CPU`, real Linux IDs |
| Mixed | `Scope,CPU,Package`; rows ordered `SUM`, `PKG`, `CPU` |

Compact data columns use JSON keys; mixed columns add `summary.`, `package.`, or
`cpu.` prefixes. PMU columns are `pmu.<event>` or `summary.pmu.<event>`/
`cpu.pmu.<event>` in mixed output. Missing/out-of-scope cells are empty; Boost uses
0/1. Temperature columns use `temp0`–`temp15` (numeric only). Commas, quotes, CR,
and LF follow CSV quoting rules. After metadata/identity columns, base columns are
grouped summary, package, then CPU in registry order. Default CSV has `Scope` plus
common SUM keys; `--with-cpu` uses mixed layout with common summary then common CPU
fields (no package fields); `-a`/`--all`/`-s all` add summary uncommon fields
(including busy bounds and sysstat), all six package fields, and CPU uncommon base
columns (including CPU IRQ). Explicit groups that select CPU rows emit mixed
summary/CPU rows only when summary fields are also selected; CPU-only groups and
fields (for example `cpu`, `core`, `numa`, `cpu_irq`, `cpu_ipc`) omit the summary
section unless a summary field is explicitly included. Raw PMU columns follow selected base fields.
Power/temperature/uncore keys are fixed regardless of runtime labels. Scopes and
ordered columns must match the first header; a capability-induced layout change
errors before the affected interval, while CPU membership may change if the layout
stays fixed. Restart CSV or use JSON/NDJSON when fields can change.

### Output lifecycle

`-o`/`--out` selects the statistics file. Periodic statistics use stdout by default;
command statistics use stderr while the child keeps its original stdout/stderr.
Child stderr and statistics therefore share a stream by default; with JSON/NDJSON/
CSV in command mode, use `-o FILE`. Command mode requires `--` and rejects explicit
`-i`/`-n`, `-D`, `--probe`, and `-l`. `-o -` writes statistics or discovery output
to stdout instead of a file named `-`; command mode rejects it and stdout aliases
such as `/dev/stdout`, `/dev/fd/1`, or `/proc/self/fd/1` because child stdout and
statistics would share one stream. Use `-o FILE` or omit `-o` there. Existing
targets open only after initialization, baseline collection, and formatter
allocation succeed. Output streams progressively; later failures retain the written
prefix and return nonzero. A new capture overwrites its file; appending is not
supported. All successful operations require a checked stdout flush. SIGPIPE is
handled as EPIPE so resources clean up before exit.

### Signals and partial captures

Interval mode stops gracefully on INT, TERM, HUP, and QUIT. A stop request
interrupts an interval sleep; if collection/output is already in progress, that
interval completes first. armstat then closes a JSON array and flushes completed
output. NDJSON and CSV retain only complete flushed records; CSV may be empty. JSON
is `[]` when zero intervals completed. Bounded and unbounded captures exit 0.

For `-n N`, N > 0, an interruption before N intervals prints a diagnostic naming
the signal and completed count:

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

The count can be 0. Automation requiring a complete bounded capture must check this
diagnostic or the sample count; `-n 0` never prints it because no finite count was
requested. HUP honors an inherited SIG_IGN; INT/TERM/QUIT override an inherited
ignore. Command mode follows the same inherited-HUP rule, forwards INT/TERM/QUIT to
the child process group, and preserves child status as described above.

### Structured diagnostics

`--diagnostics <format>` selects `text` (default; existing `Error:`/`Warning:`/
info/debug lines) or `json`; `--diagnostics=json` and `--diagnostics json` are
equivalent. The option affects stderr only; stdout remains normal output. In JSON
mode every diagnostic is one object per line tagged
`diagnostic_schema_version: 1`: `error` (`code`, `message`, `next`), `warning`
(`code`, `message`), `info`/`debug` (`message`; debug requires `-d`). Each run ends
with exactly one `result` object: `diagnostic_schema_version`, `status`
(`ok`/`error`/`interrupted`), `exit_code`, `mode` (`cli`, `help`, `version`,
`list`, `probe`, `dump-raw`, `interval`, `command`, `bundle`),
`requested_intervals`, `emitted_intervals`, `complete`, and `interrupted_by`
(signal name or `null`). Interval counters are populated for interval/bundle
captures and `null` otherwise (including command mode, which still preserves child
exit status in `exit_code`). `--probe` emits the result for the probe run; the
forked probe sidecar in `--bundle` shares stderr but emits no second result. The
result is not a substitute for checking exit status and structured stdout. Schema:
[armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json).

`--diagnostics=json` is pre-scanned from argv before normal parsing (both forms,
stopping at `--`), so CLI parse errors are JSON with `mode:"cli"`. Unknown options
report `cli.unrecognized_option` with a short message and `next` suggestion when
available; missing/unexpected arguments report `cli.missing_option_argument` and
`cli.unexpected_option_argument`. Text mode prints concise `Error:`/`Next:` lines.
Empty selections report `runtime.no_output_columns` at argument resolution or after
discovery. The prescan recognizes only literal `json`/`text`; an invalid format is
rejected by normal parsing. Text diagnostics remain human-oriented when JSON is not
selected. Codes are namespaced (`cli.*`, `runtime.*`, `pmu.*`, `bundle.*`,
`collector.*`, `aggregator.*`, `command.*`, `cpu.*`, `output.*`).

`--require-complete` applies only to interval mode or `--bundle` with `-n N`, N > 0;
it is rejected with command/probe/list/Dump and with unbounded `-n 0`
(`cli.require_complete_mode`/`cli.require_complete_unbounded`). A bounded capture
interrupted before N intervals normally exits 0 with `status:"interrupted"`,
`complete:false`, and `interrupted_by` set; with `--require-complete` armstat emits
`runtime.incomplete_capture` and exits 1, while partial data and completed intervals
remain valid and a bundle manifest records the incomplete status. An unbounded
capture has no finite target: a stop request exits 0 with `complete:true` and the
signal in `interrupted_by`; `--require-complete` cannot be used with it.

Diagnostics do not wrap other processes' stderr. In command mode child stderr can
interleave with JSON Lines; use `-o FILE` so statistics are not also on stderr and
treat only armstat diagnostic objects as structured records. In a bundle, the probe
sidecar inherits the diagnostics format and stderr; its diagnostics appear before
parent capture begins. Schema validation covers each line independently and cannot
prove a result line exists or stdout/stderr separation.

### Probe and list contracts

`--probe` and `--list` write text by default, accept `-f json` for one JSON
document, honor `-o`/`--out`, and support `-o -`. `--list` is static metadata;
`--probe` reads the current platform. Neither changes the interval schema. Text
`--list` rows start with `*` for common fields and end with `groups=`; JSON fields
carry `groups` and the authoritative `common` boolean.

**Probe.** Text begins with `armstat probe` and `probe_schema_version: 2`; JSON
uses the same version at top level. Missing optional identity/topology values print
`unavailable` and become `null`; absent source/device keys are omitted in text and
null in JSON. Identity fields: `armstat_version`, `hostname`, `arch`,
`kernel_release`, `cpu_model`, `cpu_implementer`, `cpu_part`, `midr`, `euid`,
`perf_event_paranoid`. Topology text: `online_cpus`, `tracked_cpus`, compressed
`selected_cpus`, `sockets`, `cores_per_socket`, `cpus_per_core`, `numa_nodes`;
JSON groups these under `cpu` as `online`, `tracked`, `selected` (real IDs),
`sockets`, `cores_per_socket`, `cpus_per_core`, `numa_nodes`.

Idle discovery reports `idle_backend`, `busy_source_requested`,
`busy_source_effective`, `nohz_full_cpus`, `idle_states`, and
`idle_state_N_name`; JSON uses `idle` (`backend`, `states`, `names`),
`busy_source` (`requested`, `effective`), and top-level `nohz_full_cpus`.
`busy_source.effective` is the selected policy name, not proof of readability or
fallback; `nohz_full_cpus` is only a count. Names cover up to 16 states (`LPI-N`
fallback); visible columns remain states 0–7. cpufreq reports `cpufreq_cpu`,
`cpufreq_driver`, `cpufreq_cpuinfo_cur_freq`/`cpufreq_scaling_cur_freq`
(`yes`/`no`), and `freq_source`; JSON `cpufreq` has `available`, `cpu`, `driver`,
`cpuinfo_cur_freq`, `scaling_cur_freq`, `source`. With no selected CPU, text prints
`unavailable` and JSON uses `available:false` with null fields; otherwise
`available` is true and `cpu` is the first selected CPU even if files are absent.
`source` is `cpuinfo_cur_freq` only when that file exists, else `none`. Current
`Freq` reads only `cpuinfo_cur_freq`; `scaling_cur_freq` is availability-only.

Candidate discovery (JSON shapes also in [schemas/README.md](../schemas/README.md)):

- Uncore: JSON `uncore_frequency` has `supported` (at least one exposed UID 00–03
  has a discovered source; `cur_freq` existence does not guarantee a readable
  value), `device`/`mhz` (first available UID or null),
  `candidate_count`, `candidates`, and `devices` (up to four `{uid, device, mhz}`
  in ascending UID order, two-digit `uid`, nullable `mhz`). Text adds
  `uncore_freq_supported`, optional `uncore_freq_device`/`uncore_freq_mhz`,
  `uncore_freq_candidates`, `uncore_freq_candidate_N`, and per-UID
  `uncore_device_<i>_uid`/`_device`/`_mhz` (array index 0–3; `_mhz` prints
  `unavailable` when unreadable).
- Power: JSON `package_power` has `available` (at least one meter `mw` readable),
  `mw`, `source` (first readable meter, lowest index, not a sum),
  `candidate_count`, `candidates`, and `meters` (up to six `{index, label, source,
  mw}` in slot order, nullable `mw`). Text adds `package_power_mw`,
  `package_power_source`, `package_power_candidates`,
  `package_power_candidate_N`, and per-meter `power_meter_<i>_index`/`_label`/
  `_source`/`_mw` (slot index 0–5; `_mw` prints `unavailable` when unreadable).
- Temperature: JSON `temperature` has `policy` (always `sensors`), `sensor_count`,
  `per_core_power`, and `sensors` (`{slot, label, source, path, value_mc}`;
  `source` is `thermal_zone` or `hwmon`; null when unavailable). Text adds
  `temperature_policy`, `temp_sensors`, `per_core_power`, and
  `temp_sensor_<i>_slot`/`_label`/`_source`/`_path`/`_value_mc`. `_label` is the
  discovered label before summary-header sanitization; slots are dense.
  `temp_sensors`/`sensor_count` count present sensors, not slot span.

Candidate arrays hold at most 16 entries; counts report total discovered. Exposed
uncore UID devices are always included in the uncore candidate array even when
more than 16 legacy candidates exist. `devices` holds at most four, `meters` at
most six, sensors at most 16.
`uncore_frequency.devices` and `package_power.meters` are additive within probe
schema 2 while retained fields stay. Removed fields: `memory_bandwidth` and
`mem_bw_*` text keys, `package_power_note`, `temp_cpu_mapping`/
`cpu_temp_mapping`, per-sensor `numa_node`, and non-sensors policy values.

PMU discovery is open-only. Text reports `pmu_cycles`, `pmu_probe_cpu`,
`pmu_cycles_errno`, `pmu_requested_events`, `pmu_requested_open`,
`pmu_requested_errno`, `pmu_note`; JSON uses `pmu` (`no_perf`, `cycles`,
`probe_cpu`, `cycles_errno`, `cycles_error`, `requested_events`, `requested_open`,
`requested_errno`, `requested_error`, `note`). Without an explicit request, text
uses `none`/`unavailable` and JSON null. The `cycles` check opens one event on the
first selected CPU and closes it. Explicit `-p`/`-I`/PMU-IPC selection opens the
requested list as one group on the first selected CPU; explicit IPC merges
cycles/instructions and updates `probe_cpu` when available. No scheduling or
per-CPU verification is done; confirm in a capture. `-P` skips perf probing and
sets `no_perf: true`, `cycles: false`, null probe fields, and a disabled note.
`-c` limits CPUs (topology required for keywords), `-B` sets the Busy/Idle hint,
`-d` is accepted, and `-o` writes the report; `-s`/`-H` do not restrict discovery.
`--probe` conflicts with `-i`, `-n`, `-N`, `-l`, `-D`, command mode, and
non-text/json formats; `-P` conflicts with explicit PMU/IPC requests.

**List.** Text prints groups, exact fields (leading `*` for common, stable ID,
scope, type, unit, label, JSON key, groups), and PMU events. Its legend states
`* marks default/common fields (same as JSON "common": true).`; its footer
documents CPU-row groups, `-S`, `-a`/`--all`/`-s all`, explicit raw PMU, `--cpu`
IDs/ranges or `core`/`package`, `-s irq` as the `sysstat` alias, `-s cpu_irq` for
CPU IRQ alone, and `pkg`/`package`. JSON emits `list_schema_version: 2` with
`groups` (`name`, `aliases`, `description`, `field_group`, `row_group`,
`enables_cpu_rows`, `included_in_all`, `opt_in`), `fields` (`id`, `scope`, `type`,
`unit`, `label`, `json_key`, `json_path`, `description`, `availability`,
`common`, `groups`), `pmu_events` (`name`, `description`, `unit`, `json_paths`),
and nine `notes`. `json_path` is relative to one interval (`summary.<json_key>`,
`packages[].<json_key>`, `cpus[].<json_key>`; identities are
`packages[].package`, `cpus[].cpu`). `availability` null means no special
prerequisite, not guaranteed availability. `common` is true exactly for default-view
fields. `pmu` has `included_in_all:false`, `opt_in:true`; `all` has
`included_in_all:false`, `enables_cpu_rows:false`; `enables_cpu_rows` is true for
`cpu`, `core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`,
`sysstat`, `ipc`. `uncore`, `power`, and `temp` are summary-only
(`enables_cpu_rows:false`, `included_in_all:true`, `opt_in:false`); `uncore`
(aliases `uncore`/`uncore_freq`) selects `uncore00`–`uncore03`
(`groups:["freq","uncore"]`), `power` (alias `power`) selects `power00`–`power05`,
and `temp` (alias `temp`) selects `temp0`–`temp15`. Notes cover selection/group
rules (note 2), raw PMU (note 5), `included_in_all`/`opt_in` (note 7), and common
defaults/full views (note 8). Fields/notes follow human reading order (80
fields/55 common, 15 groups, 17 PMU events, 9 notes; exact counts/orders in
[column selection](#column-selection)).

`--list` reads the registry without initializing collection or probing.
Measurement/view options are accepted but ignored (no empty-selection errors);
malformed values and invalid combinations still fail. `--list` accepts only
text/json, honors `-o`, and conflicts with `--probe`, `-D`, command mode, and
non-text/json formats. `-c core`/`-c package` are accepted during parsing.
`list_schema_version: 1` is not emitted by this CLI; the MCP `armstat_list` tool
accepts v1 or v2 for older binaries. Static output uses `Temp1`–`Temp16` and
`power1`–`power6` labels; runtime headers use discovered labels. Schema:
[armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json).

### Evidence bundles and automation

`armstat --bundle DIR` writes one interval capture plus discovery, version, and
manifest sidecars into a **new** directory. It is interval-only and conflicts with
`-o`, `--probe`, `--list`, `-D`, and command mode. Existing paths (including empty
directories) are rejected before capture and never overwritten. The capture
defaults to NDJSON; explicit `-f text|json|ndjson|csv` selects `capture.txt`/
`.json`/`.ndjson`/`.csv`. Without selection it captures common SUM only;
`--with-cpu` captures the common CPU view; `-a`/`--all`/`-s all` capture all 80
fields plus package and CPU rows. `fields.json` records `common` metadata.

| File | Contents |
|---|---|
| `capture.{ndjson,json,csv,txt}` | Interval export; JSON/NDJSON/CSV use `schema_version: 9`, text has no version field |
| `probe.json` | Probe report (`probe_schema_version: 2`), collected before capture |
| `fields.json` | List metadata (`list_schema_version: 2`) with `common` and reading order |
| `version.txt` | Same text as `armstat -v` |
| `manifest.json` | `manifest_schema_version: 1`; written atomically via `.tmp` and rename |

The probe sidecar is collected by a forked armstat probe child before parent capture
initialization. The child inherits permissions and CPU/Busy-source/PMU/IPC
selection, runs open-only probe JSON, writes `probe.json`, and emits no separate
result; its diagnostics use the selected format on stderr before parent capture.
Probe remains open-only; confirm scheduling and per-CPU availability in the capture.

The manifest records `manifest_schema_version` (1), `armstat_version`, `mode`
(`"bundle"`), `status` (`ok`/`error`/`interrupted`), `exit_code`,
`created_at_unix`, `created_at_utc`, `command` (original argv), `capture` (`file`,
`format`, `schema_version` — 9 for JSON/NDJSON/CSV or null for text —
`requested_intervals`, `emitted_intervals`, `complete`, `interrupted_by`), `probe`
(`file`, `schema_version`, `status`), `fields` (`file`, `list_schema_version`,
`status`), `version_file`, and `diagnostics` (`"json"`/`"text"`). `status` is
`interrupted` when a bounded capture was signaled before its requested count (with
or without `--require-complete`), `error` on other nonzero exit, and `ok` otherwise.
`capture.complete` is true only when the writer exited 0 and the bounded target was
reached (or capture was unbounded); with `-n 0`, a stop request exits 0 and records
`complete:true` plus `interrupted_by`, and `--require-complete` cannot be used.

Lifecycle: the directory is created with mode 0755; its parent must exist and be
writable. Probe/`fields.json`/`version.txt` failure is pre-capture: armstat removes
created files and the new directory and exits 1. Once sidecars exist,
initialization/capture failure leaves the directory and writes a manifest with
`status:"error"`, process `exit_code`, and `capture.complete:false`; the capture
file may be absent, empty, or a valid prefix. With `--require-complete`, an
interrupted bounded capture emits `runtime.incomplete_capture`, exits 1, and records
`status:"interrupted"`, `exit_code:1`, `capture.complete:false`; without it the same
interruption exits 0 with the same manifest fields. A manifest write/rename failure
exits 1; a failed pre-capture/manifest step may leave no `manifest.json`. Capture
writes to its file, not stdout; stdout stays empty and diagnostics go to stderr.
There is no append/overwrite mode.

Manual sidecars remain supported and are not embedded in interval exports:

```bash
armstat --probe -f json -o probe.json
armstat --list -f json -o fields.json
armstat -v > armstat-version.txt
armstat --with-cpu -f ndjson -o capture.ndjson -i 1 -n 300
```

Use the same permissions and explicit PMU/IPC selection when collecting separately;
keep sidecars beside the capture and record the command line/selection. For
automation use bounded `-n N`, `-o FILE`, and JSON/NDJSON. Manifest schema:
[armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json).

### JSON Schemas and generation

[schemas/](../schemas/README.md) contains Draft 2020-12 schemas; filenames and each
schema enforce the contract versions above. List and interval schemas are generated
from live `--list -f json` v2 metadata, so field registry, JSON paths, scopes,
types, common flags, and order share one source. Probe, diagnostics, and manifest
schemas are static templates in
[scripts/generate_schemas.py](../scripts/generate_schemas.py). The generator is pure
standard library; validation examples use optional `jsonschema`.
[schemas/README.md](../schemas/README.md) is the detailed validation guide; do not
duplicate it here.

The interval schema validates one interval object, not the array: validate each JSON
array element or each non-empty NDJSON line. CSV, text, raw snapshots, and diagnostic
text are outside these schemas. Schemas use `additionalProperties: false`; adding a
field or section requires regenerating (and bumping a contract version if
incompatible). They validate structure, versions, identities, and nullability, not
metric arithmetic, cross-field formulas, candidate counts, timestamp agreement, or
platform behavior. The list schema requires a boolean `common` per field and does
not hard-code field IDs, counts, or common values; interval must be regenerated when
fields or reading order change. Current contracts: interval v9, list v2, probe v2,
diagnostics v1, manifest v1. MemBW removal deleted `summary.mem_bw` from interval v9
and `memory_bandwidth` from probe v2; uncore/power/temperature changes regenerated
interval v9 and probe v2 within existing versions. Strict schemas reject old exports
carrying removed properties, and new probe JSON fails older copies requiring
`memory_bandwidth`. JSON object member order is not semantically significant, though
generated interval properties follow registry order. Diagnostics validate each line
independently; a failed pre-capture bundle may produce no manifest, and an existing
manifest records the writer's `status`/`capture.complete`. Regenerate with `make
schemas`; verify with `make schema-check` (also in `make test`). The generator
accepts `--armstat PATH`, `--list-json FILE` (mutually exclusive), `--out-dir DIR`,
and `--check`; defaults are `./armstat` and `<repo>/schemas`. Installed builds place
schemas and README under `PREFIX/share/armstat/schemas`.

### MCP adapter

`armstat-mcp` (from [scripts/armstat_mcp.py](../scripts/armstat_mcp.py)) is a local,
standard-library-only MCP stdio adapter using newline-delimited JSON-RPC 2.0 on
stdin/stdout; logs go to stderr, and stdout carries protocol messages only. It
starts no daemon and listens on no network socket.

Invoke `armstat-mcp [--armstat PATH] [--verbose] [--version] [--self-test]`. The
armstat binary resolves from `--armstat`, then `ARMSTAT_BIN`, then `armstat` on
`PATH`; missing/non-executable binaries return structured errors. `--self-test`
runs hermetic mock checks and also exercises a real binary when configured. All
tools accept `timeout_seconds` 0.1–90000. The server negotiates MCP protocol
versions `2025-06-18` (latest), `2025-03-26`, or `2024-11-05`, advertises
`tools.listChanged:false`, and supports `initialize`, `ping`, `tools/list`,
`tools/call` (plus `notifications/initialized`). JSON-RPC batches are rejected;
standard codes apply (`-32700`, `-32600`, `-32601`, `-32602`, `-32603`).

| Tool | Arguments | Behavior and limits |
|---|---|---|
| `armstat_list` | `timeout_seconds` (default 30) | Runs `armstat --list -f json`; static metadata only. Accepts list v1 or v2; `structuredContent` is the list document. |
| `armstat_probe` | Optional `cpu`, `busy_source`, `pmu_events`, `ipc`, `no_perf`, `timeout_seconds` (default 60) | Runs `armstat --probe -f json --diagnostics=json`; older armstat falls back without `--diagnostics` and reports `diagnostics_fallback:true`. Open-only; returns `kind`, `probe`, `diagnostics`, `result`, command metadata, timings. |
| `armstat_capture` | Required `iterations` 1–3600; `interval` 0.000001–86400 (default 1.0); `iterations * interval <= 86400`; `format` `json`/`ndjson`/`csv`; optional `show`, `hide`, `cpu`, `pmu_events`, `ipc`, `no_perf`, `busy_source`, `timeout_seconds` | Forces JSON diagnostics, `--require-complete`, bounded `-n`, and `-o` to a temporary file; default timeout `min(90000, max(10, duration + 10))`. Returns `records`, `raw`, `diagnostics`, `result`, counters, command metadata, timings. Failures return `isError:true` with structured details (`incomplete_capture`, `armstat_timeout`, `invalid_output`, `armstat_failed`, `unsupported_option`). |
| `armstat_bundle` | Required `iterations` 1–3600 and new `directory`; same options as capture, `format` default `ndjson` | Runs `armstat --bundle DIR ... --diagnostics=json --require-complete`. Rejects existing paths. Returns `kind`, `manifest`, `manifest_path`, relative `files`/`file_details`, diagnostics, result, counters, timings. Errors include `bundle_unsupported`, `bundle_missing`, `bundle_empty`, `bundle_unreadable`, `manifest_missing`, `manifest_invalid`, `incomplete_capture`, `armstat_timeout`; a timeout can leave a partial directory to remove. |

Success results have `content`, `structuredContent`, and `isError:false`;
`armstat_list` returns the metadata document directly, other tools include `kind`.
Failures use `isError:true` and structured `{kind, error:{code, message, hint?,
details?}, ...}`; semantic argument errors use `invalid_arguments`, binary failures
use `armstat_not_found`/`armstat_not_executable`/`armstat_spawn_error`, and protocol
problems use JSON-RPC errors. MCP capture/bundle follow CLI selection rules; with no
selection arguments they collect common SUM only. Use `show` groups/fields (for
example `show:"cpu"` or `show:"all"`), `hide`, `pmu_events`, and `ipc`. MCP has no
`--with-cpu` or `-S`; combine `show` groups/fields or exact summary field IDs /
`hide:"cpu"` for summary-only captures. `show` forwards to `-s`, so CPU-row groups
include CPU rows. `pmu_events` naming both `cycles` and `instructions` likewise
returns IPC where IPC fields are selected. There is no command-mode tool; on non-ARM
hosts `armstat_list` works while probe/capture return structured errors.

## Scope and boundaries

armstat is an interval sampler for ARM64 Linux servers. It reports Linux
sysfs/procfs/hwmon/perf sources and does not replace cpupower, lm-sensors, or perf;
it is not a daemon, remote collector, time-series database, or web dashboard, and
provides no per-core power or temperature. Plotting helpers operate offline on saved
captures. Evidence bundles are ordinary files; `--probe`/`--list` are point-in-time
discovery sidecars, not embedded capture metadata. Open-only PMU results, static list
metadata, and schema validation do not prove scheduling, per-CPU availability, or
hardware behavior; confirm those in the capture and on the target server. `armstat-mcp`
is a local stdio adapter over the same CLI contracts. VM/container runs and host
structural checks validate contracts and portability only. `-c core`/`-c package`
require readable Linux sysfs CPU topology; parsing alone does not prove access.
`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` are software estimates over valid selected
CPUs; ARM64 has no generic equivalent of Intel's `MSR_PKG_ANY_CORE_C0_RES` for exact
`Any%C0`. Per-CPU IRQ requires a readable `/proc/interrupts` header with the selected
CPU's column and at least one complete per-CPU count row; it is distinct from global
`/proc/stat` counters.

## Plotting exports

Plotting is an optional offline analysis layer: `armstat` collects/exports data,
and `armstat-plot` turns one or more saved exports into time-series,
distribution, heatmap, or ranking charts, or a static HTML report. It does not
sample live data and is not a dashboard, report platform, or field browser. It
needs Python 3 and matplotlib, for example:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install matplotlib
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat-plot summary summary.json --preset freq
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot cpu cpus.csv --preset busy --top 8
```

The unified entry point is `armstat-plot` with subcommands `summary` (SUM-scope
exports), `cpu` (CPU-scope exports), and `report` (static HTML report). Inputs are
JSON arrays, NDJSON, or current CSV; content detection and projection follow the
export contracts above. `--recover-tail` discards one truncated final NDJSON record
and reports it on stderr; JSON and CSV reject it. `-l/--list` (alias of
`--list-fields`) and `--list-cpus` accept one input and print usable numeric fields
or CPUs. Long options ignore case and treat `-`/`_` as equivalent; short options are
case-sensitive; `-o/--out/--output` writes the image, `-f/--format` chooses
`png`/`svg`/`pdf`, and `-?` prints help. Preset names and choice values are
case-insensitive.

### Base layer: one input, overview or explicit selection

With no `--preset` or `--y`, summary plots available default overview fields
`freq`, available numeric `uncore00`–`uncore03`, available numeric `power00`–
`power05`, available numeric `temp0`–`temp15`, `ipc`, and `busy_percent` as panels
(`Summary Overview`); CPU plots available `freq`, `busy_percent`, and `ipc` (`CPU
Overview`). Available uncore UID fields share the Freq panel in UID order; if `freq`
is unavailable but UID fields are numeric, the panel contains the UIDs. Available
power slots share the Power panel in slot order, and temperature slots share the
Temp panel in slot order. Missing overview fields are skipped with a stderr warning;
absent uncore UIDs do not warn, while a missing Power panel warns `Power` and a
missing Temp panel warns `Temp`. If no overview field is numeric, the error points
to `--preset` or `--y`. Explicit summary plots do not silently truncate large
series; CPU plots follow the auto-top rule below.

Summary presets:

| Preset | Fields | Capture |
|---|---|---|
| `freq` | `freq` plus available numeric `uncore00`–`uncore03` in UID order | default common `-S` when cpufreq exists; UIDs included when numeric |
| `power` | every available numeric `power00`–`power05` in slot order; title `Power` | default common `-S` when a power meter exists; at least one numeric slot required |
| `temp` | exported numeric `temp0`–`temp15` in slot order | default common `-S` when temperature sensors exist |
| `busy` | `busy_percent` | default common `-S` |
| `ipc` | `ipc` | PMU events, for example `-S -s ipc` or `-p cycles,instructions` |
| `throttle` | available `freq` + `uncore00`–`uncore03` (Freq panel), available numeric `power00`–`power05` (Power panel), available numeric `temp0`–`temp15` (Temp panel), `ipc`, `busy_percent` in that order | default common `-S` plus IPC; single input |

CPU presets: `freq`, `busy` (common CPU rows), `ipc` (PMU events), and `hotspot`
(`busy_percent`, `freq`; default top 8 by max Busy% unless `-c`/`--top`/`--group-by`
is given; single input).

The `freq` preset requires `freq` and appends numeric `uncore00`–`uncore03` in UID
order; it keeps title `Freq` even when expanded. Canonical uncore fields are
`uncore00`–`uncore03` (labels `Uncore00`–`Uncore03`, MHz, case-insensitive). Legacy
names `uncore`, `uncorefreq`, `uncoremhz`, and `uncore_freq` resolve to `uncore00`
for older invocations and CSV headers; literal `uncore_freq` JSON remains
selectable with `--y uncore_freq` (label `UncoreFreq`), but the `freq` preset does
not add it. CPU plots treat uncore as summary-only.

Canonical power fields are `power00`–`power05` (summary-only, mW,
case-insensitive; labels `Power1`–`Power6`; literal legacy `power` is `Power`).
Legacy names `power`, `power_mw`, and `power(mw)` resolve to `power00` when
present. The `power` preset requires at least one numeric slot and appends all
available numeric slots; overview/throttle group them into the Power panel, warn
`Power` when none are numeric, and do not warn about individual missing slots.
Comparisons require identical resolved fields; differing power-slot sets fail with
`resolves to different fields`. `energy`/`joules` are not recognized; literal
legacy JSON `power` remains selectable with `--y power`, but presets/overview/
throttle do not add it and `power_mw`/`power(mw)` do not fall back to it. Old CSV
`power` columns canonicalize to `power00`.

Canonical temperature fields are `temp0`–`temp15` (summary-only, °C,
case-insensitive; labels `Temp1`–`Temp16`, literal legacy `temp` is `Temp`). The
`temp` preset appends every available numeric slot and keeps title `Temp`;
overview/throttle use the same slots. Loaders retain `vdie0`–`vdie3`,
`vdie0(c)`–`vdie3(c)`, and `temp_vdie0`–`temp_vdie3` aliases for `temp0`–`temp3`;
old CSV temperature headers canonicalize to `temp0`–`temp3`. CPU plots treat
temperature as summary-only and point to `armstat-plot summary --preset temp`.
Memory bandwidth is not a canonical plot field and has no preset or alias:
`MemBW`/`MiB/s` labels and `membw`/`mem` aliases are removed, and presets/overview/
throttle ignore legacy `mem_bw`. An old export that still contains a `mem_bw`
column may select it explicitly with `--y mem_bw`; new exports do not carry it.

`--y FIELD`/`--y1 FIELD` selects the first panel; `--y2` through `--y10` add up to
nine more (ten total). Each field is its own x-sharing panel, never a second y-axis.
One to five panels use one column; six to ten use a 5×2 grid with y1–y5 left and
y6–y10 right (ten panels fill five per side). Presets cannot be combined with
`--y`/`--y1`..`--y10`.

Titles: `Summary Overview` (default), `Throttle` (throttle), one field label
(`Freq`), `Freq vs Temp1` (two), `Summary: Freq, Power1, Temp1` (three or more);
comparisons append ` — comparison`. CPU titles: `CPU Overview`, `CPU Freq`, `CPU
Busy% vs Freq`, `CPU: Freq, Busy%, IPC`; grouped titles append ` by core`/` by
node`; comparisons append ` — comparison`. CPU titles record active top selection
(for example `CPU Overview (top 8 of 10 CPUs by max Busy%)` or `CPU Freq (top 8 of
10 CPUs by avg Freq)`); hotspot titles record selected count and rule. `--title`
overrides.

Former summary presets `power-temp`, `idle-lpi`, `busy-bounds`, `sysstat` and CPU
presets `idle`, `iowait`, `irq` were removed; use explicit fields (for example
`--y power00 --y2 temp0`, `--y busy_percent --y2 idle_percent`, `--y lpi0`,
`--y irq`, `--y ctx_switches --y2 interrupts`). Capture hints for missing known
fields still point to required `-S`/`-s`/`-p` options.

### Chart types

`--chart` selects the rendering. `line` (default) draws the stacked time-series
panels described above. Non-line charts support a single input only, reject
`--smooth` values other than 1, and append `__<chart>` to auto-generated file
names; explicit `-o` paths are used unchanged. `--stats`, `--last`,
`--sample-range`, `--start-time`/`--end-time`, `-c/--cpu`, `--top`,
`--group-by`/`--aggregate`, `--raw-labels`, and `-f png|svg|pdf` continue to
apply as described below.

Summary charts:

- `box` draws one box-and-whisker distribution per field in each resolved panel
  (median, interquartile range, 1.5×IQR whiskers, outliers as dots). Panels use
  the same field grouping and one-to-five / six-to-ten layout as line plots, so
  fields sharing a unit (for example temperature or power slots) share one
  panel. Titles append `— distribution` or `— distributions`.
- `hist` overlays the fields of each panel as histograms with common bin edges,
  using 8–60 bins based on the largest field sample count. Titles append
  `— histogram` or `— histograms`. Overlapped histograms are clearest for one
  field per panel; for many slots (for example all temperature sensors), `box`
  is usually easier to read.

CPU charts:

- `heatmap` draws CPU (or group) rows against time for one field. The default
  overview and `--preset hotspot` use Busy%, or the widest-coverage overview
  field when Busy% is unavailable; explicit presets must resolve to one field,
  and `--y`/`--y2` may name only one. Unlike line/bar/box charts, a heatmap does
  not apply the automatic top-8 rule: all selected CPUs/groups are shown unless
  `-c`/`--top`/`--group-by` narrows the selection. Captures wider than 720
  samples are averaged into at most 720 time buckets per row; missing data is
  drawn gray. A colorbar identifies the field and unit. Titles append `— heatmap`.
- `bar` draws a horizontal ranking of selected CPUs/groups for one field: bar
  length is the average, the whisker spans min–max across selected samples, and
  rows are ordered by average descending. The active ranking value still
  selects the top N (max by default for hotspot and default overview). The
  automatic top-8 rule still applies, and the title records top selection and
  `— ranking` (or `— average ranking` when top selection used max/last).
  `--group-by` aggregates groups into one bar each. `heatmap` and `bar` choose
  Busy% (or the primary overview field) when no preset/field is given, and
  accept `--preset hotspot` as Busy%.
- `box` draws per-CPU/group distributions for each resolved field panel; it
  accepts multiple fields (for example `--preset hotspot` gives Busy% and Freq
  panels), follows the automatic top-8 rule, supports `--group-by`, and titles
  append `— distribution` or `— distributions`. Boxes are ordered by descending
  average of the primary field.

`--rank-by avg|max|last` selects the top-N ranking value as documented below;
it does not change the bar/box display order.

### CPU selection and limits

`-c/--cpu` accepts ascending IDs/ranges (`0-3`, `0..3`, or `0,1,4-7`). For one
input, standalone case-insensitive `core`/`package` selects the first CPU in each
group from exported topology, like `armstat -c`; this selects representatives, not
aggregated groups. Reversed ranges, empty items, mixed separators within a range,
IDs above 1023, and keywords mixed with IDs are rejected. Requested IDs absent from
the export are skipped with a warning; comparisons reject keywords.

`--top N` is a visible main option: it selects N CPUs/groups after `-c` and
grouping. `--rank-by avg|max|last` chooses the ranking value (`avg` default, `max`
for hotspot and default CPU overview) and normally requires `--top`, but can tune
automatic top-8 selection. `--group-by node|core` aggregates all CPUs in each group;
`--aggregate avg|max|min` defaults to `avg` and requires `--group-by`. `--group-by`
and `--top` are single-input.

Without `-c`, `--top`, or `--group-by`, any line/bar/box CPU plot with more than
8 CPUs auto-selects the top 8: default overview and hotspot rank by max of the
primary field (overview prefers Busy% when it covers the selected CPUs,
otherwise the available overview field with the widest CPU coverage; ties
follow overview field order);
other plots rank by avg (or `--rank-by`). The title records the rule. `-c`, `--top`,
or `--group-by` overrides; explicit selections/groups may exceed 8. Heatmaps are
the exception: they show all selected CPUs/groups unless `--top` or `-c`
narrows them. Line plots warn when estimated line count exceeds 24 (entities ×
fields, or × inputs for comparisons); this is a warning, not a limit.

### Time windows

`--sample-range START:END` is applied first (one-based, inclusive). Then
`--start-time`/`--end-time` filter by closed wall-clock bounds (ISO 8601 with offset
or naive local time, or Unix seconds). A whole-second end bound (integer Unix
seconds or ISO without fractional seconds) includes the entire second; an ISO
date-only end covers the whole local calendar day (including DST); fractional end
bounds are exact; `--start-time` is always exact. `--last N` keeps the last N
samples of each input's selected window; loaders retain only those N samples
while streaming.

### Rendering and labels

Titles use human-readable labels; `--raw-labels` restores raw IDs (advanced). Axis
labels include units (`Freq (MHz)`, `Busy%`, `Temp1 (degC)`). Single-series panels
omit the legend. Summary line charts with 1–5 panels place a compact legend beside
each multi-series panel (outside its right edge; one column up to six labels, two
columns above), widening the figure so the plot area keeps its size; single-series
panels in the same figure leave that gutter empty. A 6–10 panel grid, a panel with
more than 16 series, and CPU/group multi-panel charts keep one shared legend.
CPU/group shared legends list each entity once; panel ylabels identify fields.
Each field family has its own
y-axis label; panels share x; there are no left/right axis hints or in-plot notes.
Summary panels keep the ten dark hues first and lighter hues for fields 11–20, so all
16 temperature slots get distinct colors. Warnings go to stderr.

One to five panels are single-column; six to ten use a 5-row × 2-column grid (y1–y5
left, y6–y10 right), unused right axes hidden. Series with at most 20 finite points
get circle markers; larger series are downsampled preserving extrema and missing
boundaries. Single/zero-span axes get an explicit range (time ±1 s, sample ±0.5);
comparison ranges cover every input. Spans up to 5 s use full date-time labels with
seconds; up to 10 min use `HH:MM:SS`; longer spans use the adaptive formatter.
`--smooth N` applies a rolling average; `-f/--format png|svg|pdf`,
`-o/--out/--output`, `--output-dir`, and `--title` control output.

### Extensions

**Comparison.** Multiple inputs enable comparison mode. Resolved fields or presets
must match exactly; there is no `--common-fields` reconciliation and no in-plot
skipped-field note. Summary inputs with no numeric data for a field are warned and
their line skipped; an error is raised when no input has data for a requested field.
CPU comparisons apply `-c` to each input and overlay the intersection; missing
requested IDs are reported per input, and differing inventories warn which CPUs are
absent from some input. Common CPUs with no data for a requested field in any input
are reported and skipped. `--label` sets one legend label per input (defaults to
file stems, duplicates numbered). Comparisons require an explicit `--preset` or
`--y`/`--y1`..`--y10`; the default overview is single-input only.

Comparison defaults to elapsed alignment (seconds since each input's first sample,
`elapsed time (s)`; sample-index axes use `elapsed samples`). `--align wall` uses
absolute time normalized to the first input's timezone. Comparisons support at most
4 inputs and 8 common CPUs; larger sets error with narrowing guidance. Estimated
line counts above 24 warn. `--group-by`, `--top`, non-default `--rank-by`, `hotspot`,
and `throttle` are single-input. `--stats` with comparisons prints per-input
statistics, not a cross-input ranking.

**Statistics (`--stats`).** For summary plots, stdout gets a `stats:` header with
sample count and window, then one line per field: `n`, min, avg, max, p95
(nearest-rank), and first peak time/value. For CPU plots, selected CPUs/groups are
ranked by the primary field using `--rank-by` (or hotspot's `max` and the default
overview's `max` Busy%), with min/avg/max/p95/peak per entity; omitted entities are
listed as `Not shown`, and secondary tables follow for other plotted fields. Group
ranking labels include the aggregate basis when not default (`avg of max
aggregates`). Stats print before `wrote <path>`.

**Problem presets.** `--preset throttle` (summary, single input) follows the summary
overview fields/order: available `freq` plus `uncore00`–`uncore03` (Freq panel),
available numeric `power00`–`power05` (Power panel), available numeric `temp0`–
`temp15` (Temp panel), `ipc`, and `busy_percent`; unavailable fields are skipped
with a warning (missing Power panel warns `Power`). Title `Throttle`. `--preset
hotspot` (CPU, single input) draws Busy%+Freq panels and selects the top 8 CPUs by
max Busy% when no `-c`/`--top`/`--group-by` is given; title records count/rule (for example
`CPU Hotspot (top 8 of 10 CPUs by max)`). `--stats` ranks hotspot by max and lists
omitted CPUs.

**Advanced raw labels.** `--raw-labels` restores raw field IDs and colon-style
labels in legends, axes, and field-based titles for machine-oriented workflows.

### HTML reports

`armstat-plot report` generates a static, self-contained HTML report from saved
exports or an evidence bundle:

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f json -o cpus.json -i 1 -n 60
armstat-plot report summary.json cpus.json -o report.html

armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
armstat-plot report evidence/ -o report.html
```

The report is one HTML file with inline CSS and embedded SVG charts; it starts no
server, loads no external scripts/stylesheets, and accesses no network. It reuses
summary/CPU loaders and chart renderers and does not collect live data.

**Inputs and options.** `INPUT...` may be one summary export, one CPU export, a
combined export, or one evidence bundle directory. One summary plus one CPU export
may be passed together; multiple summary/CPU exports are rejected (comparison
reports are unsupported). A bundle is a directory with `manifest.json`; its capture
file comes from `manifest.capture.file` (a relative regular `.json`, `.ndjson`, or
`.csv` path inside the bundle; absolute paths, `..` escapes, escaping symlinks,
directories/devices, and text captures are rejected). `probe.json` and
`version.txt` are read when present (`fields.json` is not used by the report); a
bundle without `manifest.json` falls back to a capture file and reports limited
metadata. Probe payloads with a `probe_schema_version` other than 2 are rejected.
`--probe-json FILE` supplies probe metadata for standalone exports and overrides
bundle probe. `-o/--out/--output FILE` sets output (default
`<input>__report.html` or `<bundle>__report.html`, resolved next to the bundle even
for `.`); the output may not overwrite any input, capture, manifest, probe, or
version source and is written atomically; `--title` sets the page title (default
`armstat-plot report`);
`-c/--cpu` selects CPUs with the same grammar as `armstat -c`; `--last N`,
`--sample-range`, `--start-time`, `--end-time`, and `--recover-tail` filter/recover
inputs; `--smooth N` controls smoothing. Long options ignore case and treat
`-`/`_` as equivalent; `-?` prints help.

All samples in an input must carry a consistent summary/CPU scope; mixed per-sample
scope is rejected rather than silently dropping a section. A section whose export
has no default overview field is skipped with a warning; if neither section has
overview data, the report fails with a report-specific message (report has no
`--preset`/`--y` field-selection option).

Combined JSON/NDJSON/CSV inputs are parsed once for both summary and CPU sections.

**Contents.** The header shows inputs, capture window, sample counts, schema,
armstat version, and (with probe/bundle) hostname, CPU model, kernel, topology, and
CPU inventory. The Summary section contains key metric cards (an Uncore card when UID
fields are numeric, one `Power1 (mW)`...`Power6 (mW)` card per available power field,
and a `Temp (degC)` card when temperature slots are numeric, summarizing the maximum
across sensors), the Summary Overview chart (uncore UIDs share Freq, power slots
share Power, temperature slots share Temp), and a statistics table with sample
count, min, avg, max, p95, peak time, and peak value for every overview field
including each uncore UID, power field, and temperature slot. It also embeds
Summary distribution box plots for the same overview panels. The CPU section
contains metric cards, the CPU Overview chart, a CPU heatmap of the primary
overview field (Busy% when available), and a per-CPU table with
CPU/package/core/node identity and avg/max for available `busy_percent`, `freq`,
and `ipc` plus Busy% peak time. Without `-c` and with more than 8 CPUs, the CPU
line chart shows the top 8 by max of the primary overview field, while the
heatmap and table use all selected CPUs with data for that field; the table is
sorted by max primary value. `-c` applies to charts and table; chart fields are
limited to fields with data on the chart CPUs. The heatmap averages time buckets
for display when the selected capture is wide.
Warnings list skipped overview fields, skipped CPUs, chart-field skips, skipped
sections, incomplete/interrupted bundle captures, and `--recover-tail` use.
Provenance lists sources (including bundle manifest/probe/version sidecars), applied
options, manifest fields, probe metadata (including uncore devices, power meters,
temperature labels, and busy-source data), and the version report.

Charts are downsampled by the plotting renderer; statistics tables use all samples
in the selected window. The report does not include per-CPU heatmaps, topology maps,
comparison/delta sections, or interactive controls.

## Build and validation

The C build requires a compiler with 128-bit integer support
(`__SIZEOF_INT128__`; GCC/Clang on 64-bit targets) for the 128-bit field mask.

| Command | Purpose |
|---|---|
| `make`, `make clean` | Release build / clean selected output |
| `make test` | Regression, CLI, export, loader, streaming, MCP self-test, schema check, optional render, build/install checks |
| `make debug`, `make debug-test` | ASan/UBSan build / complete sanitizer suite |
| `make analyze` | GCC path-sensitive analysis or Clang analyzer |
| `make target-test` | ARM64 Linux runtime and capability checks |
| `make schemas`, `make schema-check` | Regenerate checked-in schemas / verify against `--list -f json` |

```bash
make O=/tmp/armstat-build
/tmp/armstat-build/armstat --version
make CROSS_COMPILE=aarch64-linux-gnu-
ARMSTAT_REQUIRE_PLOT_RENDER=1 make test
```

Build standalone or under Linux `tools/power/armstat`; `O` isolates outputs and
configuration fingerprints include compiler/target, flags, and `VERSION`. Release
builds enable stack protection, PIE, RELRO, and immediate binding. `make test` also
runs `scripts/armstat_mcp.py --self-test` and `scripts/generate_schemas.py --check`;
schema validation examples need optional `jsonschema`. The source tree may contain
ignored build outputs (root `armstat`, compiled `tests/test_*`, `.armstat-*`); prefer
`make O=...` or `make clean`.

### Host validation matrix

On ARM64 Linux run `make test` and `make target-test`; on a non-ARM host use
`make O=/tmp/armstat-build test` (target acceptance, NDJSON runtime, and real MCP data
are skipped/unavailable; rendering needs matplotlib; terminal tests need a PTY).
Restricted sandboxes need writable `O=...` and temp directories. Target hardware is
required for real PMU, idle, power, and temperature behavior.

### ARM64 target acceptance

On each Kunpeng deployment model, inspect `--probe` and run under deployment
permissions. Busy/Idle coherence is mandatory; frequency is required for every model
claimed for deployment. Enable other capability requirements only when promised:

```bash
./armstat --probe
ARMSTAT_REQUIRE_FREQ=1 make target-test
ARMSTAT_REQUIRE_FREQ=1 ARMSTAT_REQUIRE_PMU=1 \
ARMSTAT_SOAK_ITERATIONS=1000 ARMSTAT_SOAK_INTERVAL=1 make target-test
```

| Requirement flag | Checked capability |
|---|---|
| `ARMSTAT_REQUIRE_FREQ` | Positive summary frequency and at least one positive sample per selected CPU |
| `ARMSTAT_REQUIRE_PMU` | Cycles, instructions, and IPC |
| `ARMSTAT_REQUIRE_CPUIDLE` | Visible state-name mappings, summary residency, at least one valid CPU-scope `lpi0_usage` sample, plot ingestion |
| `ARMSTAT_REQUIRE_POWER`, `ARMSTAT_REQUIRE_TEMP` | Probe `package_power.available` true and at least one `meters[].mw` positive / temperature sensors |
| `ARMSTAT_REQUIRE_UNCORE` | Probe `uncore_frequency.supported` true, `devices` non-empty, and at least one device `mhz` positive |

`ARMSTAT_REQUIRE_MEMBW` was removed with MemBW; setting it has no effect.

The target test also checks options/output failures, probe text/JSON schema 2
(identity, topology, idle names, cpufreq, candidates, uncore devices, power meters,
sensors, PMU, no `memory_bandwidth`), raw-dump rows, `temp0`–`temp15` IDs/keys and
removed `temp_vdie*`, absent `cpu.temp`/`cpu_temp_c`, requested-event/no-perf probes,
list text/JSON metadata (`common`, group roles, order), `--help`, declarative
selection/`-H`, full views, `--with-cpu`, `-H all`, option aliases, `-c`
ranges/keywords, `-s ipc`/`-s sysstat`, uncore/power/temp groups, probe devices/meters
and requirement flags, 80-field registry and busy-bound/CPU-IRQ semantics, removed
MemBW items, field order, `groups=`, `-o -`, probe under `-H all`, formats/timestamps/
missing values, resources, signal shutdown/partial captures, `--diagnostics=json`,
`--require-complete`, and a complete bundle. The resource monitor and soak are
opt-in: they run only when `ARMSTAT_SOAK_ITERATIONS > 0` (default 0; CI sets
1000). A soak checks Busy/Idle and required
capabilities' valid-sample ratio (default at least 95%); the summary soak uses
`-S -a` (all summary fields). Tune `ARMSTAT_MIN_VALID_PERCENT`,
`ARMSTAT_MAX_RSS_KIB`, `ARMSTAT_MAX_OPEN_FDS`, and
`ARMSTAT_MAX_DIAGNOSTIC_LINES`. The summary soak computes its FD ceiling
independently of observed usage:

```text
max(256, inherited FDs + 64 + 2 * representable present CPUs
         + existing per-CPU cpuinfo_cur_freq paths
         + existing per-CPU state0..7/time paths
         + exposed uncore UID cur_freq paths
         + exposed power meter power1_average paths)
```

The event pair reserves two perf descriptors per CPU; shared cpufreq policies need
one current-frequency descriptor per CPU; summary LPI retains `time` descriptors
without `usage`. The 64 extra slots cover procfs, temperature sensors (up to 16), and
temporary reads; exposed uncore UID `cur_freq` paths (at most four) and power meter
`power1_average` paths (at most six) are counted in the ceiling. `target_resources.py`
additionally budgets `/proc/interrupts` and a conservative `/proc/schedstat`
allowance (proc count 3; the default procstat soak does not open schedstat). Source discovery refreshes
during the soak and before rejecting an exceeded automatic budget; explicit
`ARMSTAT_MAX_OPEN_FDS` wins, and the ceiling is not clipped to launch-time soft
`RLIMIT_NOFILE`.

After `/proc/stat` opens and a one-second warmup, the monitor checks FDs left after
expected source caches, perf, stdio, and inherited descriptors. Unaccounted
descriptors may never exceed the 64-slot reserve; one-second window minima ignore
temporary reads, and at least three complete windows assess growth. Source-inventory
changes restart observation with a transition of at least one second or two sample
intervals. Short captures that the monitor observes report growth was not checked but
still check sampled peak RSS and FD usage; a capture that exits before any
observation fails the soak. Release acceptance requires host tests, analysis, sanitizer tests,
real plots, capability-enforced target tests, inspected exports, and a sustained run
on physical hardware. VM/container results prove portability and contracts, not
physical PMU, idle, power, or temperature behavior.

## Installation

```bash
sudo make install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr uninstall
```

Default `PREFIX` is `/usr`. Installation places the collector, `armstat-plot`, and
`armstat-mcp` in `bin`; shared plot modules and `schemas/` (schemas plus their
README) in `share/armstat`; the manual in `share/man/man8`; and README/reference
pairs, `VERSION`, and unmodified `COPYING` under `share/doc/armstat`.
