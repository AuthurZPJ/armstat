<!-- SPDX-License-Identifier: GPL-2.0 -->
# armstat Reference

<p align="center">
  <a href="../README.md">README</a> | <a href="REFERENCE.zh-CN.md">简体中文</a>
</p>

This reference covers implementation, metric formulas, integration, and
validation. The [README](../README.md) covers normal use;
`man armstat` lists command-line options after installation. Machine-readable
contracts include list metadata v2, diagnostic JSON Lines v1, evidence bundles
with manifest v1, and JSON Schemas in [schemas/](../schemas/README.md); the
optional stdio adapter is `armstat-mcp`.

## Repository layout and architecture

| Directory | Responsibility |
|---|---|
| `src/app/` | CLI, startup, sampling loop, signals, output lifecycle, command groups |
| `src/core/` | Collector snapshots, sample caches, aggregation, CPU inventory, deadlines |
| `src/platform/` | Linux/ARM procfs, sysfs, hwmon, cpufreq/cpuidle, power, PMU backends |
| `src/output/` | Field registry, owned interval records, text/JSON/CSV/NDJSON serializers |
| `scripts/` | Export loaders, plotting helpers, MCP adapter (`armstat_mcp.py`), schema generator (`generate_schemas.py`) |
| `schemas/` | JSON Schemas and validation guide for machine-readable outputs |
| `tests/` | Regression tests and ARM64 target acceptance |

Headers are private interfaces beside their implementations; there is no public C
library API. The pipeline is `collect sys_snapshot -> calculate interval_stats ->
build interval_record -> serialize`. Collection reads raw samples, aggregation
derives deltas/percentages/rates, and serializers consume one self-contained
record rather than pointers into mutable snapshot data. Raw diagnostics use
`output/formatter_raw.c` directly after one snapshot, bypassing aggregation and
display selection.

The first snapshot is the baseline. Later samples use monotonic deadlines anchored
to it; collection/output time reduces the next wait, fully missed deadlines are
skipped, and formulas always use measured `interval_delta_us`. With `-d`, each
emitted interval reports collection, aggregation, output time (including record
building and flushing), and skipped deadlines on stderr. Output is synchronous;
backpressure increases measured intervals.

Command mode completes initialization, establishes a fresh baseline immediately
before releasing the child to exec, then emits one interval from a completion
snapshot after wait/reap; the window includes collection, launch, and wait
overheads. The child has its own process group; INT/TERM/QUIT are forwarded, and
an inherited SIGHUP ignore is preserved on both sides (nohup-style), otherwise HUP
is forwarded too. Foreground terminal access and shell stop/continue behavior are
preserved. A stop request during initialization prevents launch and reports the
interruption. Initialization failure prevents execution; hotplug resetting the
window, collection failure, or output failure returns 1 without claiming a valid
sample. Successful measurement/output preserves child status: not found 127,
other exec failures 126, signal termination 128+signal. Statistics describe
selected CPU/platform activity, not per-process work. Interval mode handles INT,
TERM, HUP, and QUIT itself; handlers are installed before collector setup so a
stop during baseline preparation still finalizes output. INT/TERM/QUIT override
inherited SIG_IGN for background jobs; an inherited HUP ignore is preserved.

### Ownership and change map

Use the owning metadata table for extensions; help, list, selectors, and probe
output derive from those tables instead of parallel name lists.

| Surface | Owning files |
|---|---|
| Startup, sampling loop, result and bundle lifecycle | `src/app/armstat.c` (phased init and `run_loop` helpers, diagnostics mode/result emission, evidence-bundle orchestration and probe sidecar); shared interval timing in the same file |
| CLI options, help, column groups, list metadata | `src/app/armstat_cli.c` (`long_options`, `column_groups[]`, parser/validators, help, diagnostics prescan, list v2 JSON/text); option summary in `man/armstat.8` |
| Field registry and values | `src/output/columns.c` (`all_fields[]`, descriptions, availability, JSON paths), `src/output/formatter_values.c` (getters), `src/output/formatter_record.c` (record assembly) |
| Structured diagnostics | `src/core/diagnostics.c`, `src/core/diagnostics.h` (text/JSON Lines events and result); option/prescan in `armstat_cli.c`, result in `armstat.c` |
| Evidence bundles and manifest | `src/app/evidence.c`, `src/app/evidence.h` (directory/sidecars/manifest); bundle flow and probe fork in `armstat.c`; manifest schema under `schemas/` |
| Probe report | `src/app/probe.h` (report struct), `src/app/probe.c` (collectors and `probe_fields[]`); text and JSON share the field table; probe schema under `schemas/` |
| JSON Schemas and generator | `schemas/` (five schemas and `README.md`), `scripts/generate_schemas.py`; `make schemas` / `make schema-check` |
| MCP adapter | `scripts/armstat_mcp.py`, installed as `armstat-mcp`; stdio JSON-RPC tools over list/probe/capture/bundle |
| Serializers and schemas | `src/output/formatter_{text,json,csv,raw}.c`, `formatter_machine.c`, `formatter_section.c`; contract constants in `scripts/plot_core.py` and loaders in `scripts/armstat_loader.py`; schemas under `schemas/` |
| Sampling and platform | `src/core/` (collector, sample cache, aggregator, CPU inventory, deadlines); `src/platform/` (PMU, cpufreq, cpuidle, power, memory bandwidth, sysstat, topology, sysfs) |
| Export loaders and plots | `scripts/armstat_loader.py`, `plot_core.py`, `plot_validation.py`, `plot_cli.py`, `plot_render.py`; entries `plot_sum.py`/`plot_cpu.py`; `plot_utils.py` is the compatibility facade |
| Validation | `tests/`, `Makefile`, `.github/workflows/ci.yml` |

The source-tree `AGENTS.md` maps common change types to their owning table and
main checks.

### CPU identity

`cpu_id` is the real Linux ID used in paths/output; `tracked_idx` is the dense
index into the selected online set. `cpu_inventory.c` owns present, online, and
selected membership; `for_each_tracked_cpu` traverses it. Lookups are constant
time, and package aggregation runs only when package rows can emit. `--cpu`
filters collection and CPU-derived aggregates; global counters and platform
sensors keep their own scope. IDs `0..1023` are representable; larger inventories
are reported as truncated. Hotplug checks the compact online mask and scans only
after a change/failure, using two observations to debounce. A rebuild resets
CPU-dependent caches, topology, PMU, and aggregation; the rebuild sample is a new
baseline and clocks are recaptured after it.

### Sampling layers

| Layer | Data |
|---|---|
| Startup/rebuild | CPU membership, topology, sensors, idle-state names, PMU metadata |
| Slow refresh | Frequency limits, governor, boost, cpuidle disable flags |
| Per interval | Selected frequency, Busy/Idle, LPI, power, temperature, bandwidth, PMU inputs |

Slow data starts with a full refresh, then advances a rolling CPU cursor after the
fast snapshot. Credits accumulate at `selected_cpus / 5s`, allowing zero
refreshes in short intervals. Verified shared cpufreq policy directories share
Min/Max/Governor reads and cache; current frequency stays per CPU. Each sweep
rechecks policy identities, including replacements without CPU hotplug.
Frequency-config and cpuidle-disable refreshes share a budget of 1% of the
interval, bounded to 50 us–2 ms; a unit-cost estimate retains unused credits, and
a single backend read cannot be interrupted. The five-second sweep is a target,
not a guaranteed freshness bound. Failed reads invalidate affected values; cached
values expire after `max(2 × target sweep, 2 × sample interval)`. Refresh follows
the fast snapshot, so updates/failures usually appear next sample; age is checked
while copying. `-d` reports units, work/budget time, last sweep duration, maximum
age, and stale/unavailable CPU counts; runtime disable changes follow the cursor.

Reads follow selected fields/scopes. `/proc/stat` is parsed once when
Busy/Idle/IOWait or system counters need it; LPI-only output does not need it.
cpuidle reads only selected states/families (residency does not require usage,
and vice versa); with no LPI demand, cpuidle initialization and availability
warnings are skipped, while `--probe` discovers independently of `-s`/`-H`.
Cached cpufreq/cpuidle FDs and procstat stream reduce opens/parsing. Frequency
reads distinguish current, uncore, and each configuration field. Counter FD
budgets cover open PMU/inherited descriptors and leave 64 runtime slots; excess
counters use temporary descriptors. Missing/denied counter paths retry with
250 ms–5 s backoff and reset on CPU rebuild; schedstat is attempted once per
sample. Output skips unselected CPU/package records. Best-effort nice reduction
is nonfatal.

## Metric invariants and sources

Run `armstat --list` for exact field IDs, scopes, types, units, labels, and JSON
keys. Below, `Δ` means the difference between valid consecutive samples,
`T_us` is measured duration in microseconds, and `T_s = T_us / 1000000`.

| Fields | Source | Calculation / unit |
|---|---|---|
| `CPU`, `Pkg`, `Core`, `Node` | CPU inventory and Linux topology | Real IDs; CPU rows sorted by CPU ID |
| `Freq` | CPU `cpufreq/cpuinfo_cur_freq` | kHz / 1000 → MHz; current point sample |
| `Min`, `Max` | `scaling_min_freq`, `scaling_max_freq` | kHz / 1000 → MHz; configured limits |
| `Governor`, `Boost` | `scaling_governor`, per-CPU or global `cpufreq/boost` | Cached string / boolean |
| `UncoreFreq` | Unique matching `/sys/class/devfreq/<device>/cur_freq` | Hz / 1000000 → MHz; summary only |
| `Idle%` (procstat) | Per-CPU `/proc/stat` idle + iowait | Convert `Δ` from USER_HZ ticks to µs, then `/ T_us * 100` |
| `IOWait%` | Per-CPU `/proc/stat` iowait | Convert `Δ` to µs, then `/ T_us * 100` |
| `Busy%` | Selected utilization policy | `100 - Idle%`; schedstat uses runtime `Δ / elapsed_ns * 100` |
| `TotlBusy%` | Valid selected CPU `Busy%` values | `Σ Busy%` over valid selected CPUs → 0..N*100 (N = valid selected CPUs); summary only; software approximation of turbostat `Totl%C0` |
| `AnyBusyMin%`, `AnyBusyMax%` | Valid selected CPU `Busy%` values | Strict bounds on at-least-one-valid-selected-CPU busy: `max(valid selected CPU Busy%)` and `min(100, TotlBusy%)`; summary only |
| `LPI-N`, `LPI-N_usage` | CPU `cpuidle/stateN/time`, `usage` | `Δtime_us / T_us * 100`; `Δusage / T_s` |
| `Power` | Unique `power_meter/power1_average` sensor | Mean of endpoint power samples in mW; summary scope |
| `Energy` | Derived from power | `Power_mW * T_s / 1000` → interval J |
| `temp_vdie0` ... `temp_vdie3` | Temperature policy below | Summary slots 0–3; m°C / 1000 → °C |
| `MemBW` | Unique `/sys/class/memory/mem*/mem_bytes_read` | `Δbytes / T_s / 1024²` → MiB/s |
| `CtxSw`, `IRQs`, `SoftIRQs` | `/proc/stat` ctxt, intr, softirq (summary scope) | `Δ` → count/interval; global counters |
| `IRQ` (`cpu_irq`) | Per-CPU `/proc/interrupts` columns | Sum that CPU's per-CPU column across interrupt rows; `Δ` → count/interval; see [Per-CPU IRQ](#per-cpu-irq) |
| PMU, `IPC` | Per-CPU perf groups | Scaled interval counts; `instructions / cycles` |

Frequency at SUM/package scope averages valid current samples; it is not an
interval-average or busy frequency. Energy estimates a sampled signal using
endpoint averaging; it is neither a hardware energy counter nor a cumulative
value. System and PMU counts are not per-second rates. Display precision is
not a sensor-accuracy guarantee.

Summary temperature fields use stable IDs `temp_vdie0`–`temp_vdie3` and JSON/CSV
keys `temp0`–`temp3`; runtime text headers use the discovered sensor labels
described below. The stable IDs and machine keys do not change with sensor
labels.

### Busy/Idle and LPI

Auto/procstat uses `/proc/stat` on all selected CPUs, including `nohz_full`.
Valid utilization is bounded to 0–100 and satisfies `Idle% + Busy% = 100`.
Procstat Idle includes iowait, so IOWait is already excluded from Busy.
Schedstat instead derives Idle from task runtime; IOWait remains a separate
procstat observation and is not guaranteed to be its subset in that mode.

`TotlBusy%`, `AnyBusyMin%`, and `AnyBusyMax%` are summary-scope software
statistics derived from the same per-CPU `Busy%` values. `TotlBusy%` sums valid
selected CPUs (range `0..N*100`, where N is the number of valid selected CPUs);
`AnyBusyMin%` is the maximum `Busy%` over valid selected CPUs; and
`AnyBusyMax%` is `min(100, TotlBusy%)`. The true fraction of time with at least
one valid selected CPU busy lies between those strict bounds. Only CPUs with
valid `Busy%` contribute; when no selected CPU has a valid value, all three fields
are unavailable (`-`, `null`, or empty). They approximate turbostat `Totl%C0` in software. turbostat
`Any%C0` instead reads the Intel package MSR `MSR_PKG_ANY_CORE_C0_RES`; ARM64
has no generic equivalent, so armstat does not fabricate a single exact Any
value and reports lower/upper bounds instead. The fields are uncommon and
summary-only: default, `-S`, and `--with-cpu` omit them, while `-s idle`,
`-a`/`--all`/`-s all`, and `-S -s idle` include them as selected.

Explicit schedstat is diagnostic: runtime settles at task switches and can
omit ongoing execution. The reader accepts versions 10–17, requires nine CPU
fields, and uses field 7 for runtime. Unsupported or invalid records fall back
to procstat per CPU. `task-clock` aliases this path. Short procstat intervals
show USER_HZ quantization; a jiffy delta that cannot safely convert to µs is
unavailable. The kernel accounting path is in
[`sched_info_depart()` / `sched_info_switch()`](https://github.com/torvalds/linux/blob/bd5f485f3f026225b86573e559af0b7254ef4184/kernel/sched/stats.h).

LPI states are independent sysfs statistics, with no residual redistribution,
100% cap, or default `IdleGap` field. Their sum need not equal Idle. Only states
0–7 are exposed as columns; deeper states are not folded into another state.
`--probe` reports `idle_state_N_name` for every discovered state (up to 16), so
names beyond the visible columns are available; JSON lists them in
`idle.names`.

Time settles on state exit: a long idle period may report zero before exit and
more than 100% afterward. Software residency does not prove hardware depth.
Missing, disabled, failed, or reset state/counter values are independently
unavailable. Each SUM LPI state requires valid data from every selected CPU
before averaging; missing CPUs are not counted as zero.

### Per-CPU IRQ

`cpu_irq` (text `IRQ`, JSON/CSV `cpus[].irq`, group `sysstat`) is the interval
delta of the sum of that CPU's per-CPU column in `/proc/interrupts` across
interrupt rows. Rows without complete per-CPU count columns (including `ERR:`/
`MIS:` rows) are skipped. The per-CPU header columns are matched to real CPU IDs;
a readable `/proc/interrupts` whose header contains a selected CPU's column and
that has at least one complete per-CPU count row makes that CPU's IRQ available,
and it is non-null when available.

Per-CPU IRQ is a different measurement from summary `IRQs` (`interrupts`), which
remains the global `/proc/stat` `intr` delta and is unchanged by this feature;
the two are not guaranteed to be equal. If `/proc/interrupts` cannot be read,
lacks a selected CPU's column, or has no complete per-CPU count row, only per-CPU
IRQ for the affected CPU(s) is unavailable; startup and all other fields are
unaffected. A non-monotonic counter delta (for example after a reset) also leaves
that CPU's IRQ unavailable for the interval. Hotplug rebuilds CPU-dependent state and
establishes a new baseline before output resumes, like other per-CPU counters.
Unavailable values are `-` in text, `null` in JSON/NDJSON, and empty in CSV.

`-s cpu_irq` selects the exact CPU IRQ field and enables CPU rows. `-s IRQ`
resolves to the `sysstat` group because group aliases take precedence over
labels. `-s sysstat`/`-s irq` selects summary CtxSw/IRQs/SoftIRQs plus CPU IRQ
rows; `-S -s sysstat` keeps only the summary fields. Default, `-S`, and
`--with-cpu` exclude CPU IRQ; `-a`/`--all`/`-s all` include it.

### PMU

Per-CPU IRQ (see [Per-CPU IRQ](#per-cpu-irq)) is independent of perf and PMU
collection. PMU collection is independent of raw counter display. Common views
(default, `-S`, `--with-cpu`, `-a`/`--all`, `-s all`, and the `-s cpu` shortcut)
attempt IPC using `cycles,instructions`; automatic IPC adds neither raw counter
columns nor row scopes. This needs 2N perf descriptors for N selected CPUs. If
any CPU group fails startup, all automatic counters are closed and IPC is hidden;
only `-d` reports the failure. `-H ipc` hides IPC fields and prevents automatic
IPC collection when no raw request remains; `-H pmu` hides raw PMU columns while
preserving selected IPC fields. `-P`/`--no-perf` prevents PMU initialization and
skips perf probing in `--probe`; it conflicts with explicit PMU/IPC requests
regardless of option order, but is compatible with `-a`/`--all`/`-s all`/
`--with-cpu`, where IPC is unavailable and no raw PMU is collected. Busy/Idle
source rules remain unchanged.

Explicit `-I`, `-p`, or IPC field/group requests retain diagnostics and
unavailable columns. `-p` appends requested raw event columns after selected
base fields and suppresses the automatic PMU discovery path. A custom list whose
literal tokens include both `cycles` and `instructions` (comma-separated,
optional whitespace) also computes IPC where IPC fields are selected (for example
in the default common view); no events are appended and automatic PMU discovery
remains off. In an explicit `-s` selection that does not include IPC, the pair
adds raw columns only; `-I` or an explicit IPC selection adds IPC. `-p cycles`,
`-p instructions`, and `-p 0x11,instructions` do not compute IPC. `-I` supplies a
missing baseline event and shows raw cycles/instructions plus summary and CPU IPC.
`-s ipc` selects summary and CPU IPC without raw counts; `-s pmu` selects raw PMU
(default `cycles,instructions` unless `-p` gives a custom list) without IPC
fields. Without an explicit `-s`, `-p` and `-I` keep common SUM columns and
include common CPU rows (unless `-S`, `-H cpu`, or `-H all` suppresses rows, or
`-H pmu` removes the raw PMU trigger); with an explicit `-s`, they add the
requested PMU/IPC columns to that selection. `-H pmu` can hide raw PMU while keeping IPC fields;
`-H ipc` can hide IPC fields while keeping requested raw PMU. `-H all` clears
every field and raw PMU column and fails normal sampling startup with
`runtime.no_output_columns`, even when combined with `-a`, `-s`, `-J`, `-I`, or
`-p`. If PMU initialization fails for a custom `-p` list, explicit-`-p`
diagnostics still apply and the selected raw/IPC columns remain unavailable.
After automatic startup succeeds, subsequent invalid reads leave IPC visible as
unavailable, so PMU validity changes alone do not alter CSV columns.

Perf groups are opened per selected CPU. Each interval count is
`round(Δcount * Δtime_enabled / Δtime_running)` using exact integer arithmetic.
Each measured interval is classified from its time deltas: no enabled time is
not measured, enabled time advancing without running time is unscheduled, and
advancing running time is scheduled. The baseline read is not classified;
evaluation starts with the next read. Failed, short, reset, or unscheduled
reads are unavailable. Invalid time deltas, scaling overflow, or per-CPU
cumulative-total overflow invalidate the whole CPU group and start a new
epoch; subsequent valid intervals can recover.

A group can open successfully yet never be scheduled when it requests more
events than the PMU implements or another perf user blocks it. The all-CPU and
partial unscheduled diagnostics are independent: each requires two consecutive
intervals of its kind, warns once per episode, and is reset and re-armed by any
interval that is not of its kind; a fully scheduled interval re-arms both. The
strong warning covers every measured CPU (one with a nonzero enabled-time
delta). The lighter warning reports unscheduled and measured CPU counts, marks
per-CPU counters unavailable on those CPUs, and notes that summary PMU/IPC
requires all selected CPUs. Affected PMU columns are unavailable for those
intervals; reduce the event list. Explicit `-p`, `-I`, or explicit PMU/IPC
selection warns without `-d`; automatic IPC warns only with `-d`.

Explicit startup failures classify the last errno: `EACCES`/`EPERM` (perf
permissions), `EMFILE`/`ENFILE` (descriptor limit), `ENODEV`/`ENOENT`
(unavailable CPU or event), `EINVAL`/`EOPNOTSUPP` (unsupported event or group),
and `ENOSYS` (`perf_event_open()` unavailable). Automatic IPC reports failures
only with `-d`.

Summary counts sum per-CPU interval deltas, requiring every selected CPU to be
valid and rejecting 64-bit sum overflow. IPC requires valid named `cycles` and
`instructions` with nonzero cycles; summary IPC uses aggregate counts.

### Sensor mapping and missing data

Power and memory bandwidth require exactly one matching source. Zero or
multiple candidates leave the metric unavailable; `--probe` reports paths,
candidate counts, and ambiguity. Uncore devfreq discovery likewise requires a
unique matching source.

Temperature discovery always uses labeled sensors, independent of NUMA
topology. It scans
`/sys/class/thermal/thermal_zoneN/temp` in numeric zone order, using the
trimmed `type` file as the label and falling back to `thermal_zoneN`. It then
scans `/sys/class/hwmon/hwmonN/tempM_input` in numeric hwmon and channel order;
the label is `<chip>/<sensor>`, where `<chip>` comes from the hwmon `name` file
(fallback `hwmonN`) and `<sensor>` comes from `tempM_label` (fallback `tempM`).
Up to 16 present sensors fill slots 0 through 15 in that order. Duplicate labels receive
`#2`, `#3`, and so on. Negative temperatures are preserved. Default discovery
does not assign sensors to CPUs; temperatures are reported only in summary
sensor slots and CPU rows never carry a temperature column.

There is no temperature policy override or disable switch: the former
`ARMSTAT_TEMP_POLICY` setting, `thermal-zone-index` mode, `auto` alias, and
`none`/`disabled` values were removed. The summary fields
`temp_vdie0`–`temp_vdie3` (JSON/CSV `temp0`–`temp3`) map to slots 0–3, so at
most the first four discovered sensors appear. Text headers use the
sensor label for the slot, with ASCII control characters, spaces, and tabs
replaced by `_`, the label truncated to 31 bytes, and `TempN` as the fallback;
headers that still collide after sanitization/truncation receive `#2`, `#3`
suffixes. Machine keys remain stable. Summary availability follows the slot mask, so an
absent slot is hidden and a failed reading is unavailable independently.
Per-core power/temperature and dedicated core aggregate rows are not provided.

Unavailable interval inputs stay unavailable throughout aggregation and
serialization. Failed reads invalidate dependent fields; cumulative sources
are re-baselined on recovery to avoid bridging a gap or publishing false zero.
A valid zero remains data.

## Output contract

JSON/NDJSON/CSV interval exports and bundled plot loaders use **schema version
9**. Version 8's LPI fields were residual-adjusted; do not interpret them as
independent state statistics or mix those captures with version 9. The complete
machine-readable contract set is:

| Contract | Version | Validation |
|---|---|---|
| Interval export object | `schema_version: 9` | [armstat-interval-v9.schema.json](../schemas/armstat-interval-v9.schema.json) |
| Probe JSON report | `probe_schema_version: 2` | [armstat-probe-v2.schema.json](../schemas/armstat-probe-v2.schema.json) |
| List metadata | `list_schema_version: 2` | [armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json) |
| Structured diagnostics | `diagnostic_schema_version: 1` | [armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json) |
| Evidence manifest | `manifest_schema_version: 1` | [armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json) |

`--list` is generated from the serializer's field registry; `--list -f json`
emits list v2 metadata and `--probe` emits text by default or a JSON object with
`-f json`. Probe PMU checks are open-only; see the probe and list contracts
below. JSON Schemas and the detailed validation guide live in
[schemas/](../schemas/README.md); installed builds place them under
`PREFIX/share/armstat/schemas`.

### Column selection

Common columns are the default view; no additional flag or suffix is required.
The registry marks each field with `common`. Human reading order is fixed:

- **SUM common**: `summary_freq_mhz` (`Freq`), `uncore_freq`
  (`UncoreFreq`), `busy_percent` (`Busy%`), `ipc` (`IPC`), `power_mw`
  (`Power`), `temp_vdie0`–`temp_vdie3` (`Temp0`–`Temp3`; discovered sensor
  slots), and `sum_idle_state0`–`sum_idle_state7` (`LPI-0`–`LPI-7`;
  discovered cpuidle states, at most eight).
- **CPU common** (after the `CPU` row key): `package` (`Pkg`), `core`
  (`Core`), `numa_node` (`Node`), `freq_mhz` (`Freq`), `min_freq_mhz`
  (`Min`), `max_freq_mhz` (`Max`), `governor` (`Governor`), `boost`
  (`Boost`), `cpu_busy_percent` (`Busy%`), `cpu_ipc` (`IPC`), and
  `idle_state0`–`idle_state7` (`LPI-0`–`LPI-7`).

The registry currently has 62 fields: package 6 (all uncommon), summary 27
(17 common, 10 uncommon), and CPU 29 (18 common, 11 uncommon); 35 fields are
common. Common fields are present only when their source exists: `uncore_freq`
needs a unique devfreq source, temperature slots need discovered sensors, LPI
states need discovered cpuidle states, and IPC needs the cycles/instructions
pair to succeed. `-P` hides IPC availability; `-H` can hide any selected field
or group.

Selection is declarative and order-independent. Every `-s`/`--show` token
contributes to one union; repeated `-s` options may be merged in any order.
`-H`/`--hide` always subtracts from the final selection, regardless of its
position. There is no first-`-s` reset, no restore of a hidden field by a later
`-a`/`-s`, and no order-sensitive `-H all` recovery. `-a`/`--all` and `-s all`
select all registered fields, including MemBW, plus package and CPU rows;
`--with-cpu` adds the common CPU fields/rows; `-S` keeps summary-only fields and
suppresses CPU/package rows.

| Invocation | SUM | CPU rows | Package rows | Columns |
|---|---|---|---|---|
| Default | common SUM (17) | no | no | common SUM |
| `-S`, `--summary` | common SUM (17) | no | no | common SUM |
| `--with-cpu` (no explicit `-s`) | common SUM | common CPU | no | 17 common SUM + 18 common CPU |
| `--with-cpu` with explicit `-s` | selected summary fields | yes | selection | selected fields + 18 common CPU; no common SUM added; package rows follow selection |
| `-s cpu` | none | common CPU | no | 18 common CPU only |
| `-a`, `--all`, `-s all` | all summary fields | yes | all 6 | all 62 registered fields, including MemBW; raw PMU still explicit |
| `-S -a`, `-S --all`, `-S -s all` | all summary fields | no | no | all 27 summary fields, including MemBW |
| Explicit `-s ...` | requested | requested groups/fields | requested | union of requested fields; common defaults not added |
| `-p` / `-I` with no explicit `-s` | common SUM + PMU/IPC | common CPU | no | common SUM/CPU + requested PMU/IPC |
| `-p` / `-I` with explicit `-s` | selected + PMU/IPC | requested/PMU rows | requested | selected fields + requested PMU/IPC |

Groups that select CPU rows are `cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, and `ipc`; selecting one enables CPU
rows unless `-S` suppresses rows or `-H` removes them. `cpu` is the CPU-only
common shortcut (18 common CPU fields, no SUM), so `-S -s cpu` has no summary
field and fails startup. `freq` selects current frequency and UncoreFreq;
`freq-config` selects Min/Max/Governor/Boost; `idle` selects LPI residency,
Busy/Idle/IOWait, and the summary Totl/Any busy bounds; `idle-usage` selects
per-CPU state-entry rates; `sysstat`/`irq` selects summary CtxSw/IRQs/SoftIRQs
plus CPU IRQ rows; `ipc` selects summary and CPU IPC fields using the
cycles/instructions pair; `pmu` selects raw PMU columns (default
`cycles,instructions` unless `-p` gives a custom list); `core`/`numa` select CPU
identity fields. `power`, `temp`, `membw`, and `energy` are summary-only groups.
`pkg`/`package` selects package rows only; `-s pkg` without any summary field is
package-only output.

`--with-cpu` is a long-only option (no short form) and is not the full view.
With no explicit `-s`, it adds the 18 common CPU fields and CPU rows to the
common SUM view, with no package rows. With an explicit `-s`, it adds only those
common CPU fields/rows to the selected fields; it does not add the common SUM
fields, and package rows follow the selected fields. `-S --with-cpu` therefore
equals the common SUM view, `-S -s freq --with-cpu` emits summary `Freq`, and
`-s cpu --with-cpu` is the same CPU-only
shortcut as `-s cpu`.

`-a` and `--all` are the same full view as `-s all`: all 62 registered fields,
including MemBW, plus package and CPU rows. Raw PMU counters are not part of the
full view; use `-p`/`-I` or explicit `-s pmu`. `-a`/`--all`/`-s all` can be
narrowed with `-H`, for example `-a -H membw`, `-a -H cpu`, or `-a -H pkg`.
`-s all,membw` remains accepted for compatibility but is redundant because
`-s all` already includes MemBW. `-a` is not an alias for `--with-cpu`, and
`--all` is valid; `--export` and `-O` are not accepted.

Package fields are `pkg_id` (`Pkg`), `pkg_freq_mhz`, `pkg_busy_percent`,
`pkg_idle_percent`, `pkg_iowait_percent`, and `pkg_cpu_count` (`CPUs`), in that
order; all are uncommon and non-default. Request package rows with `-s pkg`,
`-s package`, an exact package field, or `-a`/`--all`/`-s all`; the rows group
selected CPUs by physical package ID.

`-S` emits only summary-scope fields and suppresses CPU/package rows. With no
explicit selection, `-S` is the common SUM view. `-S -a`, `-S --all`, and
`-S -s all` emit all summary fields, including MemBW. `-S -s freq`, `-S -s idle`,
`-S -s ipc`, `-S -s sysstat`, and `-S -s all` emit only their summary fields. A
selection with no summary field under `-S` (for example `-S -s cpu`,
`-S -s cpu_irq`, or `-S -s pkg`) fails startup validation.

`-H` always subtracts. `-H cpu` removes CPU rows and all CPU-scope fields;
summary and package rows may remain. `-H pkg` removes package rows, all
package-scope fields, and the CPU `Pkg` field. `-H pmu` hides raw PMU columns
while preserving selected IPC fields. `-H ipc` hides IPC fields while preserving
requested raw PMU columns. `-H membw` hides MemBW. `-H all` clears every field
and raw PMU column. `-H` is applied after every `-s`/`-a`/`--with-cpu`/`-J`/
`-I`/`-p`; `-a -H freq` and `-H freq -a` both hide Freq, and `-a -H cpu` keeps
summary/package rows without CPU rows or CPU fields. `-H all` combined with any
other option still selects nothing: normal sampling fails with
`runtime.no_output_columns` (structurally empty selections during argument
resolution; selections that can become empty only after platform discovery,
such as `-s temp` without sensors or `-s uncore_freq` without an uncore source,
fail the same startup check after discovery). `--list`, `--probe`, and `-D`
ignore view selection and are not subject to this empty-selection error.

`-J` adds `energy_joules` to any selected view (default, explicit `-s`,
`-a`/`--all`, `-s all`, or `-S`); `-H energy` removes it. `-p` appends requested
raw PMU columns after selected base fields. A custom list containing both
literal `cycles` and `instructions` (comma-separated, optional whitespace) also
computes IPC where IPC fields are selected (for example in the default common
view); no events are appended and automatic PMU discovery remains off. In an
explicit `-s` selection that does not include IPC, the pair adds raw columns only;
`-I` or explicit IPC selection adds IPC. Single-event or nonliteral lists
(`-p cycles`, `-p instructions`, `-p 0x11,instructions`) do not compute IPC.
`-I` adds summary and CPU IPC fields plus raw cycles/instructions and supplies a
missing baseline event. `-s ipc` selects summary and CPU IPC without raw counts;
`-s pmu` selects raw PMU without IPC fields (default `cycles,instructions` unless
`-p` customizes the list); `-s cpu_ipc` selects CPU IPC. Without an explicit
`-s`, `-p` and `-I` keep common SUM columns and include common CPU rows; with an
explicit `-s`, they add the requested PMU/IPC columns to that selection. `-P`
disables perf-backed collection and conflicts with explicit PMU/IPC requests
(`-I`, `-p`, `-s ipc`/`-s pmu`, or IPC fields, even when hidden), but is
compatible with `-a`/`--all`/`-s all`/`--with-cpu`; IPC is then unavailable and
no raw PMU is collected. `-D` ignores view selection, is compatible with
`-a`/`--all`/`-s all`/`-P`/`-H all`, and conflicts with explicit PMU/IPC
requests.

Group names are case-insensitive and take precedence over exact stable IDs,
which take precedence over text/JSON aliases. Shared aliases select fields
without expanding row scopes. Groups that select CPU rows (`cpu`, `core`, `numa`,
`freq`, `freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`) add CPU
rows; `-S` suppresses CPU/package rows and keeps summary-only fields. Stable CPU
field IDs and CPU-only aliases such as `Min`, `Governor`, and `lpi0_usage` also
enable CPU rows. Package field IDs and `pkg`/`package` enable package rows. The
`irq` alias selects the `sysstat` group; `-s cpu_irq` selects the exact CPU IRQ
field; `-s IRQ` resolves to `sysstat` because group aliases precede labels.

Unknown tokens fail at startup and point to `armstat --list`. If a selection
produces no data columns or PMU columns, startup fails with
`runtime.no_output_columns` and Next hints for `--list`, `--probe`, and `-S`/
summary fields; this includes CPU-row-only selections under `-S`, package-only
selections under `-S`, and all-hide views. Visible columns with unavailable
sample values remain valid selections. Empty-selection validation has two
layers: structurally empty selections (for example `-H all`, `-S -s cpu`,
`-S -s cpu_irq`, `-S -s pkg`, `-s pmu -H pmu`, `-s ipc -H ipc`) fail during
argument resolution; selections whose only fields may disappear after platform
discovery (for example `-s temp` or `-S -s temp` on a sensorless platform, or
`-s uncore_freq` without an uncore source) pass parsing and fail the same
startup check after discovery. `--list`, `--probe`, and `-D` ignore view
selection.

### CPU filtering

`-c`/`--cpu` filters sampling resources and CPU-derived `SUM` values, not merely
displayed rows; platform sensors and global counters retain their own scope. It
accepts real CPU IDs/ranges such as `0,1,4-7` or `0..3`; the dash and `..` range
spellings are equivalent, and mixed or repeated separators are rejected. It
also accepts the standalone keywords `core` and `package`, case-insensitive
with optional surrounding whitespace. A keyword must be used alone; mixing it
with other tokens reports `cpu.keyword_mixed` (`must be used alone`).

`core` selects the first online CPU per `(package, core)` and `package` selects
the first online CPU per package, in ascending CPU ID order, using
`/sys/devices/system/cpu/cpuN/topology/core_id` and `physical_package_id`.
Resolution is deferred to inventory initialization, so `-c core` is accepted
during parsing (for example `--list -c core`) but normal sampling requires
readable Linux topology and fails with `cpu.keyword_topology` otherwise. Hotplug
re-resolves the representative set. Invalid ranges or IDs produce a short error
with a `Next:` hint (for example `0..3` and `--probe`). `--probe` reports the
resulting selected/tracked CPUs and topology. The summary covers the filtered
CPUs and remains visible with expanded CPU rows; `-s cpu` stays CPU-only, and
`-S --cpu ...` gives a filtered summary alone.

### Command-line parsing and aliases

Long options are matched case-insensitively and treat `-` and `_` as
equivalent. Thus `--summary`/`--Summary`, `--joules`/`--Joules`,
`--dump`/`--Dump`, `--num-iterations`/`--num_iterations`,
`--header-iterations`/`--header_iterations`, `--busy-source`/`--busy_source`,
`--pmu-events`/`--pmu_events`, `--no-perf`/`--no_perf`,
`--with-cpu`/`--with_cpu`, `--out`/`--output`,
`--quiet-all`/`--quiet_all`/`--no-headers`, and
`--require-complete`/`--require_complete` all work. `--all` is valid.
`--export` and `-O` are not accepted. Short options are case-sensitive: `-s`
show vs `-S` summary, `-p` PMU vs `-P` no-perf, `-d` debug vs `-D` dump, and
`-a` all; there is no short option for `--with-cpu`. `-h` and `-?` print help.

Unknown options produce concise two-line errors instead of the full help:
`Error: unrecognized option '--summry'` followed by
`Next: did you mean '--summary'? Run 'armstat --help' for all options.` when a
spelling suggestion is available, or `Next: run 'armstat --help' for all
options.` otherwise. Missing option arguments and unexpected arguments to
no-argument options are also short errors. With `--diagnostics=json`, these are
`cli.unrecognized_option`, `cli.missing_option_argument`, or
`cli.unexpected_option_argument` error records followed by the final result
record.

`--help` is organized around a short purpose line, `Common tasks` examples, a
declarative selection paragraph, grouped `Sampling`, `Views`, `Metrics`,
`Output`, `Automation`, and `Discovery and help` sections, notes (including `--all` vs
`--with-cpu`, `-H all`, narrow-terminal guidance, command/probe/list/bundle/
diagnostics rules), and the column-group list. It documents short-option case
sensitivity and long-option variants. `--list` text marks common fields with a
leading `*`, prints the legend `* marks default/common fields (same as JSON
"common": true).`, and its footer states that `-a`/`--all` and `-s all` select
all registered fields and package rows including MemBW, raw PMU stays explicit
(`-p`/`-I` or `-s pmu`), and `--cpu` accepts IDs/ranges or `core`/`package`.

### Stable interval metadata

| Field | Meaning |
|---|---|
| `schema_version` | Integer compatibility gate |
| `interval` | One-based visible sample number |
| `duration_us` | Measured monotonic window in microseconds |
| `timestamp` | Unix sample-end wall time in whole seconds |
| `timestamp_ns` | Same wall time in nanoseconds; preferred programmatic axis |
| `timestamp_iso` | Local RFC 3339 sample-end time with nine fractional digits |

Duration describes the measurement window; all three timestamps describe the
same end time. Do not use the requested interval as an exported rate denominator.

### Text

When SUM is the only output scope, text uses a continuous table with one
timestamped data row per interval, including default, `-S`, and matching `-s`
selections. Other views use interval markers, measured seconds, and blank
separators. Text timestamps retain the date/timezone and three fractional
digits. Headers include units
and repeat on label, selection, or width changes. Row-key widths accommodate
sparse package IDs. `-q`/`--quiet` hides only the startup banner;
`--quiet-all` also removes markers, timestamps, and headers. Machine keys
remain unchanged.

The default common SUM table therefore has `Timestamp` and `SUM` row keys,
followed by the selected common summary headers in reading order: `Freq[MHz]`,
`UncoreFreq[MHz]`, `Busy%`, `IPC[insn/cyc]`, `Power[mW]`, discovered temperature
labels, and `LPI-0`...`LPI-N`. With `--with-cpu`, text uses interval blocks: a
SUM section with that common order, then a CPU section whose `CPU` row key is
followed by `Pkg`, `Core`, `Node`, `Freq`, `Min`, `Max`, `Governor`, `Boost`,
`Busy%`, `IPC`, and discovered `LPI-0`...`LPI-N` in that order. `-a`/`--all`/
`-s all` add the Pkg section and all remaining summary/CPU fields in registry
order, including `Idle%`, `IOWait%`, `TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%`,
`Energy`, `MemBW`, `CtxSw`/`IRQs`/`SoftIRQs`, CPU LPI usage/Idle%/IOWait%, and
`IRQ` at the end of the CPU columns. `-J` adds `Energy[J]` at its registry
position among selected summary fields (after common summary fields and after
Idle%/IOWait% and the busy-bound fields when those are also selected, but before
CtxSw/IRQs/SoftIRQs); `-p`/`-I` append raw PMU headers after selected base
fields. Selection and width rules below apply to all of these views.

By default, text sent to a terminal with a reported height and width repeats
headers automatically. SUM-only output uses a screen-line budget across
intervals; other views start each section with a header every interval and repeat it
within long CPU/package tables. Terminal dimensions are read each interval
to follow resizing. Selected field, PMU, row-key, and SUM-only timestamp
widths estimate line wrapping; two screen lines are reserved. If one header
plus a data row cannot fit, automatic rolling repeats stop; startup, layout
changes, and section starts still print headers.
This controls header placement, without dropping columns, paging, or
redrawing the screen. Explicit `-N N` replaces this policy: positive N repeats
every N samples, while `-N 0` prints only at startup and on layout changes.
Pipes, redirection, and terminals without usable dimensions use that latter
behavior by default. `--quiet-all` suppresses interval headers in all cases.

**Narrow terminals.** Default columns are unchanged. With eight discovered LPI
states, the default SUM table is about 163 columns wide; `--with-cpu` and
`-s cpu` CPU rows are about 185, and `-a`/`--all`/`-s all` (all 62 fields plus
package rows) are substantially wider. Reliable narrow recipes are `-S -s freq`
(typically under 80 columns, even with UncoreFreq) and
`-S -s summary_freq_mhz,busy_percent`. `-S -s freq,idle` is useful when the
platform exposes few LPI states; it adds the three summary busy-bound columns and
one column per discovered LPI state, so eight states make it much wider. When interactive TTY
text with automatic headers (not a pipe or redirection, not explicit `-N`, and
not `--quiet-all`) has any emitted table wider than the terminal columns, armstat
emits one stderr message
via `diag_info` recommending `-S -s freq` or `-s`/`-H` to choose fewer columns;
help also mentions `-S -s freq,idle` for few LPI states. With
`--diagnostics=json` it is a single `info` JSON line. The hint does not change
stdout or drop columns, and it is printed at most once per run. Pipes,
redirection, explicit `-N`, and `--quiet-all` do not prompt. `-S -s ...`, exact
field IDs, or `-H` can reduce width further. `-s freq,idle` is not a
summary-only recipe because those groups select CPU rows.

`-D`/`--Dump` is a separate diagnostic text format.
 It collects the backend's
available proc/sysfs sources once without sleeping, ignoring view/field
selection; `-c` still limits CPUs. It includes cumulative procstat/schedstat
and cpuidle counters, CPU configuration, memory-read bytes, and current
sensors with labelled units. Dump reads schedstat without a source override
and includes up to 16 cpuidle states, beyond the regular eight LPI columns.
Its sensor section prints `temperature_policy`, then one
`Slot`/`Label`/`Temperature[mC]`/`Source` row per slot from 0 through the
slot span minus one; `Source` is the sensor path, and absent or unreadable
values print `-`. With no temperature sensors it prints `temperature[mC]: -`.
It calculates no interval delta, rate, percentage,
or energy, and opens no perf events. Its explanatory body remains visible with
quiet options; `-N` has no effect. Dump ignores column selection and is
compatible with `-a`/`--all`/`-s all`, `-P`, and `-H all`; it conflicts with
explicit `-i`/`-n`, a command, `--probe`, `-l`, non-text formats, and explicit
PMU/IPC requests (`-p`, `-I`, `-s pmu`, `-s ipc`, or IPC fields). Use `-n 1` for
a single measured interval.

### JSON

The top-level array contains one object per interval, with metadata and selected
`summary`, `packages`, and `cpus` sections. Packages use `package` identity;
CPUs use real Linux `cpu` IDs. Default mode and `-S` emit only summary with
common SUM fields; `--with-cpu` adds `cpus` with the 18 common CPU fields and no
packages; `-a`/`--all`/`-s all` add `packages` and `cpus` with all 62 registered
fields, including MemBW and package rows; raw PMU columns still require
`-p`/`-I` or `-s pmu`. Explicit selection controls the scopes: `-s pkg` (or
`package`) and exact fields such as `pkg_freq_mhz` request package rows; groups
that select CPU rows (`core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`,
`pmu`, `sysstat`, `ipc`) emit both summary and CPU sections unless `-S` is used. Thus `-s freq,idle`
includes CPU rows, while `-S -s freq,idle` is summary-only; `-s sysstat` emits
summary CtxSw/IRQs/SoftIRQs and CPU `irq`.
CPU package topology remains available for identification and plotting.
Summary temperature fields use keys `temp0`–`temp3` regardless of runtime
text labels; CPU rows never include a temperature field.

The registry orders package-scope fields first, then summary common followed by
summary uncommon, then CPU common followed by CPU uncommon. Each `summary`,
`packages[]`, or `cpus[]` object emits its selected fields in that scope's
registry order; identity keys (`package` in packages, `cpu` in CPUs) come
first. Raw PMU columns are appended after selected base
fields. Top-level section order is not a contract; consumers select sections by
key. Default summary keys are `freq`, `uncore_freq` (when available),
`busy_percent`, `ipc` (when automatic IPC succeeds), `power`, `temp0`–`temp3`
(discovered slots), and `lpi0`–`lpi7` (discovered states), in that order.
`--with-cpu` CPU common keys are `cpu`, `package`, `core`, `node`, `freq`, `min`,
`max`, `governor`, `boost`, `busy_percent`, `ipc`, and `lpi0`–`lpi7` (when
available). Summary `idle_percent`, `iowait_percent`, `total_busy_percent`,
`any_busy_min_percent`, `any_busy_max_percent`, `ctx_switches`, `interrupts`,
`soft_interrupts`, and CPU `lpi*_usage`, `idle_percent`, `iowait_percent`, `irq`
require explicit selection (or `-a`/`--all`/`-s all` for the full fields);
`energy` is added by `-J` or `-a`/`--all`/`-s all`; `mem_bw` is included by
`-a`/`--all`/`-s all` or explicit `-s membw`/`-s mem_bw`; raw PMU requires
`-p`/`-I` or `-s pmu`. In registry order, `total_busy_percent`,
`any_busy_min_percent`, and `any_busy_max_percent` follow `iowait_percent` and
precede `energy_joules`; CPU `irq` follows `iowait_percent` at the end of the CPU
uncommon fields.

Missing numbers/strings and non-finite values are `null`; available Boost is
boolean. Strings are JSON-escaped. The array is finalized on orderly exit;
abrupt termination can leave an incomplete document.

### NDJSON

`-f ndjson` uses the same interval objects, default/common field selection, and
schema as JSON, with one complete
object per line and no enclosing array. Strings retain JSON escaping, so a
newline within a value cannot split a record. Every sample is flushed and can
be consumed before capture ends; an empty capture writes no records.

Plot loaders identify arrays and NDJSON by content, including `.ndjson` and
`.jsonl` files. Strict validation remains the default. `--recover-tail` may
discard one final record only when it has no line ending and is an incomplete
but otherwise valid JSON-object prefix; it reports the discard on stderr.
A complete final object without a newline is accepted. Complete malformed
objects, duplicate keys, invalid constants, and earlier corruption remain
errors. JSON arrays and CSV reject the recovery option. Sample flushing is
not an `fsync` guarantee; a power failure may lose already flushed data.

### CSV

One header defines the layout. Default output uses the summary-only layout:

| Selected scopes | Identity columns |
|---|---|
| Summary only | `Scope`, with value `SUM` |
| Package only | `Package` |
| CPU only | `CPU`, with real Linux IDs |
| Mixed | `Scope,CPU,Package`; rows ordered `SUM`, `PKG`, `CPU` |

Compact data columns use JSON keys; mixed columns add `summary.`, `package.`,
or `cpu.`. PMU columns are `pmu.<event>` or, in mixed output,
`summary.pmu.<event>` / `cpu.pmu.<event>`. Missing and out-of-scope cells are
empty; Boost uses 0/1. Temperature columns use the same `temp0`–`temp3` and
`temp` keys. Commas, quotes, CR, and LF follow CSV quoting rules.
Use a conforming parser and select rows by identity.

After metadata and identity columns, base columns are grouped summary, package,
then CPU, with each scope's selected fields in registry order. Default CSV has
`Scope` plus common SUM keys (`freq`, `uncore_freq` when available,
`busy_percent`, `ipc`, `power`, `temp0`–`temp3`, `lpi0`–`lpi7`); `--with-cpu`
uses mixed layout with common summary then common CPU fields (no package fields);
`-a`/`--all`/`-s all` add summary uncommon fields (including MemBW, busy bounds,
and sysstat), all six package-scope fields, and CPU uncommon base columns
(including CPU IRQ). Explicit groups that select CPU rows emit mixed summary/CPU
rows unless `-S` is used; `-s freq,idle` is therefore not summary-only, while
`-s sysstat` emits summary counters and CPU IRQ rows. Raw PMU columns are appended
after selected base fields. `-J` adds `energy` at its registry position among
selected summary fields.

Scopes and ordered columns must match the first header. A capability-induced
layout change returns an error before the affected interval; CPU membership
can change if the layout remains fixed. Restart CSV or use JSON/NDJSON when
fields can change.

### Output lifecycle

`-o`/`--out` chooses the statistics file. Periodic statistics use stdout by
default; command statistics use stderr while the child retains its original
stdout/stderr. Child stderr and statistics therefore share a stream by default;
with `-f json`, `ndjson`, or `csv`, use `-o FILE` so the child's stderr cannot
mix with statistics. Command mode requires an explicit `--` and rejects
explicit `-i`/`-n`, `-D`, `--probe`, and `-l`.
`-o -` writes statistics or discovery metadata to stdout instead of creating a
file named `-`; command mode rejects it and stdout aliases such as `/dev/stdout`,
`/dev/fd/1`, or `/proc/self/fd/1` because child stdout and statistics would
share one stream. Use `-o FILE` or omit `-o` there.

Existing targets are opened only after initialization and baseline collection
succeed, with formatter allocation also required for interval output.
After startup, output streams progressively;
later failures retain the written prefix and return nonzero. A new capture
overwrites its selected file; appending sessions is not supported. All successful
operations, including help/list/probe, require a checked stdout flush. SIGPIPE
is handled as EPIPE, allowing resource cleanup before exit.

### Signals and partial captures

Interval mode stops gracefully on INT, TERM, HUP, and QUIT. A stop request
interrupts an interval sleep; if collection or output is already in progress,
that interval completes first. armstat then closes a JSON array and flushes
completed output. NDJSON and CSV retain only complete flushed records; CSV can
be empty if no interval completed. JSON is `[]` when zero intervals completed.
The bounded and unbounded exit code is 0.

For `-n N` with N greater than zero, an interruption before N intervals also
prints a diagnostic on stderr naming the signal and completed count:

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

The completed count can be 0. Automation that requires a complete bounded
capture must check this diagnostic or the number of emitted samples; `-n 0`
never prints it because no finite count was requested. HUP honors an inherited
SIG_IGN, so nohup-style runs do not stop on terminal hangup; INT, TERM, and
QUIT override an inherited ignore so explicit stop requests from background
jobs still work. Command mode follows the same inherited-HUP rule, forwards
INT, TERM, and QUIT to the child process group, and preserves command status as
described above.

### Structured diagnostics

`--diagnostics <format>` selects the encoding of armstat's stderr diagnostics:
`text` (default; existing line-oriented `Error:`/`Warning:`/info/debug output)
or `json`. `--diagnostics=json` and `--diagnostics json` are equivalent. This
option affects stderr diagnostics only; stdout remains the normal text, JSON,
NDJSON, CSV, list, or probe output. In JSON mode every armstat diagnostic is one
JSON object per line on stderr tagged `diagnostic_schema_version: 1`:

- `level:"error"`: `code`, `message`, and `next` (remediation hint or `null`);
- `level:"warning"`: `code` and `message`;
- `level:"info"` or `"debug"`: `message` only (`debug` requires `-d`).

Each run ends with exactly one `level:"result"` object on stderr with
`diagnostic_schema_version`, `status` (`ok`, `error`, or `interrupted`),
`exit_code`, `mode` (`cli`, `help`, `version`, `list`, `probe`, `dump-raw`,
`interval`, `command`, or `bundle`), `requested_intervals`,
`emitted_intervals`, `complete`, and `interrupted_by` (signal name or `null`).
Results are emitted for errors and for help/version/list/probe/dump/command/
interval/bundle modes. `requested_intervals`, `emitted_intervals`, and
`complete` are populated for interval and bundle captures and `null` otherwise;
in the current implementation command mode also reports `null` for those fields
while preserving the child exit status in `exit_code`. `--probe` emits the
result for the probe run itself; the forked probe sidecar inside `--bundle`
shares stderr but emits no second result. The final result is not a substitute
for checking exit status and structured stdout data; the schema is
[armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json).

`--diagnostics=json` is pre-scanned from argv before normal option parsing (both
`--diagnostics=json` and `--diagnostics json`, scanning stops at `--`), so even a
CLI parse error such as an unknown field or malformed value is reported as JSON
diagnostics with `mode:"cli"`. Unknown options report
`cli.unrecognized_option` with a short message (`unrecognized option '--summry'`)
and a `next` spelling suggestion when available; missing option arguments and
unexpected arguments to no-argument options report
`cli.missing_option_argument` and `cli.unexpected_option_argument`. Text mode
prints the same as concise two-line `Error:`/`Next:` messages rather than the
full help. Empty selections report `runtime.no_output_columns`: structurally
empty selections fail during argument resolution, while selections that can
become empty only after discovery fail the main startup check after discovery.
The prescan recognizes only the literal `json` and `text` values; an invalid
format value is rejected by normal parsing. Text
diagnostics, warnings, and errors remain human-oriented line output with the
existing wording and exit semantics when JSON diagnostics are not selected;
some errors gained concise `Next:` remediation hints. Diagnostic `code` values are
namespaced by area (`cli.*`, `runtime.*`, `pmu.*`, `bundle.*`, `collector.*`,
`aggregator.*`, `command.*`, `cpu.*`, and `output.*`).

`--require-complete` strengthens bounded interval captures. It applies only to
interval mode or `--bundle` with `-n N`, `N > 0`; it is rejected with command,
probe, list, or Dump mode and with unbounded `-n 0`
(`cli.require_complete_mode` / `cli.require_complete_unbounded`). A bounded
capture interrupted before N intervals normally exits 0 and preserves flushed
samples; its result has `status:"interrupted"`, `complete:false`, and
`interrupted_by` set. With `--require-complete`, armstat instead emits an error
diagnostic with code `runtime.incomplete_capture` and exits 1; the partial data
and completed intervals remain valid, and a bundle manifest records the
incomplete status. An unbounded capture (`-n 0`) has no finite target: a stop
request exits 0 and reports `complete:true` while recording the signal in
`interrupted_by`; `--require-complete` cannot be used with it.

Diagnostics do not wrap other processes' stderr. In command mode the child's
stderr shares the same stderr stream and can interleave with JSON Lines; use
`-o FILE` so statistics are not also mixed into stderr, and treat only armstat
diagnostic objects as structured records. In a bundle, the probe sidecar is a
forked armstat probe run that inherits the same diagnostics format and stderr;
its diagnostics are emitted before the parent capture begins. Schema validation
covers each JSON Lines object independently; it cannot prove that a result line
exists or that stdout/stderr were kept separate (see
[schemas/README.md](../schemas/README.md)).

### Probe and list contracts

`--probe` and `--list` are discovery commands. Both write text by default,
accept `-f json` for a single JSON document, and honor `-o`/`--out`. `--list`
is static metadata; `--probe` reads the current platform. Neither changes the
interval export schema.
Both honor `-o -` to write to stdout. Text `--list` field rows start with `*`
for default/common fields and end with a `groups=` column containing
comma-separated group names (or `-`); JSON fields carry the same names in a
`groups` array and the authoritative `common` boolean. Text `--list` stays
compact and adds a hint to use `-f json` for field descriptions, JSON paths,
availability, group roles, and PMU event semantics.

`--probe` starts with `armstat probe` and `probe_schema_version: 2` in text;
JSON uses the same version at the top level. Text is line-oriented
`key: value`; missing optional identity and topology values print `unavailable`
and become `null` in JSON, while absent source/device keys are omitted in text
and null in JSON. Platform identity fields are `armstat_version`, `hostname`,
`arch`, `kernel_release`, `cpu_model`, `cpu_implementer`, `cpu_part`, `midr`,
`euid`, and `perf_event_paranoid`. `cpu_model` prefers `/proc/cpuinfo`
`Model name`/`Hardware` and falls back to the device-tree model; `midr` comes
from CPU0's identification sysfs node. `euid` is numeric.

Topology is reported as `online_cpus`, `tracked_cpus`, compressed
`selected_cpus` ranges, `sockets`, `cores_per_socket`, `cpus_per_core`, and
`numa_nodes` in text. JSON groups these under `cpu` as `online`, `tracked`,
`selected` (array of real CPU IDs), `sockets`, `cores_per_socket`,
`cpus_per_core`, and `numa_nodes`. `online_cpus` counts online CPUs;
`tracked_cpus` counts the selected set after `-c`, and `selected_cpus` lists
it.

Idle and Busy/Idle discovery reports `idle_backend`,
`busy_source_requested`, `busy_source_effective`, `nohz_full_cpus`,
`idle_states`, and `idle_state_N_name` entries. JSON uses `idle` (`backend`,
`states`, `names`), `busy_source` (`requested`, `effective`), and top-level
`nohz_full_cpus`. Names cover all discovered states up to 16, using `LPI-N`
when the kernel provides no name; visible LPI columns remain states 0–7.

cpufreq discovery reports `cpufreq_cpu`, `cpufreq_driver`,
`cpufreq_cpuinfo_cur_freq` (`yes`/`no`), `cpufreq_scaling_cur_freq`
(`yes`/`no`), and `freq_source`. JSON uses `cpufreq` with `available`, `cpu`,
`driver`, `cpuinfo_cur_freq`, `scaling_cur_freq`, and `source`. When no selected
CPU is available, text prints `unavailable` and JSON uses
`available: false` with null fields. Otherwise `available` is true and `cpu`
is the first selected CPU even if cpufreq files are absent; `driver` may then
be null (text prints `unavailable`). `source` is `cpuinfo_cur_freq` only when
that file exists, else `none`. Current `Freq` still reads only
`cpuinfo_cur_freq`; `scaling_cur_freq` reports file availability and is not a
fallback.

Candidate discovery reports counts and paths or device names:

- `uncore_freq_supported`, optional `uncore_freq_device`,
  `uncore_freq_mhz`, `uncore_freq_candidates`, and
  `uncore_freq_candidate_N`; JSON `uncore_frequency` has `supported`, `device`,
  `mhz`, `candidate_count`, and `candidates`.
- `package_power_mw` (`unavailable` when absent; JSON `available: false` with
  `mw: null`), optional `package_power_source`, `package_power_candidates`,
  `package_power_candidate_N`, and `package_power_note` when more than one
  candidate exists; JSON `package_power` has `available`, `mw`, `source`,
  `candidate_count`, and `candidates`.
- `mem_bw_supported`, optional `mem_bw_source`, `mem_bw_candidates`,
  `mem_bw_candidate_N`, and `mem_bw_note` when more than one candidate exists;
  JSON `memory_bandwidth` has `supported`, `source`, `candidate_count`, and
  `candidates`.

Temperature discovery reports `temperature_policy` (always `sensors`),
`temp_sensors` (present sensor count), `per_core_power` (`yes`/`no`), and one
group per present sensor in ascending slot order: `temp_sensor_<i>_slot`,
`_label`, `_source`, `_path`, `_value_mc` (integer or `unavailable`). `_label`
is the discovered label before summary-header sanitization. Index `i` is the
enumeration index; slots are dense. JSON `temperature` has `policy`,
`sensor_count`, `per_core_power` (boolean), and `sensors`, an array of
`{slot, label, source, path, value_mc}`; `value_mc` is null when unavailable.
`source` is `thermal_zone` or `hwmon`; `policy` is always `sensors`.
`temp_sensors`/`sensor_count` count present sensors, not the slot span. Probe
schema remains 2, but `temp_cpu_mapping`/`cpu_temp_mapping`, per-sensor
`numa_node`, and non-sensors policy values were removed because labeled
sensors are the only discovery mode.

Candidate arrays hold at most 16 entries; counts report the total discovered.
The temperature sensor list also holds at most 16 entries. Text ambiguity
notes appear for package power and memory bandwidth when more than one
candidate exists; JSON exposes the counts and candidates.

PMU discovery is open-only. Text reports `pmu_cycles` (`yes`/`no`),
`pmu_probe_cpu`, `pmu_cycles_errno`, `pmu_requested_events`,
`pmu_requested_open`, `pmu_requested_errno`, and `pmu_note`; JSON uses `pmu`
with `no_perf`, `cycles`, `probe_cpu`, `cycles_errno`, `cycles_error`,
`requested_events`, `requested_open`, `requested_errno`, `requested_error`, and
`note`. Text error fields print `none` or `errno (strerror)`; JSON uses a
numeric errno plus message string, or null. With no explicit request, text
prints `pmu_requested_events: none` and `pmu_requested_open: unavailable`,
while JSON uses null; a requested event list is comma-separated in text and an
array in JSON. `pmu_probe_cpu` prints `unavailable` (null in JSON) when no CPU
could be probed. The `cycles` check opens one event on the first selected CPU
and closes it. Explicit `-p`, `-I`, or explicit PMU/IPC selection opens the
requested event list as one group on the first selected CPU and reports
`pmu_requested_*`; explicit IPC merges the cycles/instructions pair into a
custom list, and `probe_cpu` is updated to that probe CPU when available. No
scheduling or per-CPU verification is performed; confirm those in a capture.
`pmu_note` reflects both the cycles and requested-group open outcomes and
stays disabled under `-P`/`--no-perf`.
`-P`/`--no-perf` skips perf probing and sets `no_perf: true` with
`cycles: false`, null probe fields, and a disabled note. `-c` limits the
selected CPUs (IDs/ranges or `core`/`package`; topology is required for the
keywords), `-B` sets the Busy/Idle hint, `-d` is accepted, and `-o` writes the
report. `-s`/`-H` do not restrict discovery (explicit PMU/IPC requests may still
add requested-event probing). `--probe` cannot be combined with `-i`, `-n`,
`-N`, `-J`, `-l`/`--list`, `-D`, command mode, or non-text/json formats; `-P`
conflicts with explicit PMU/IPC requests. Output is written only after platform
discovery succeeds.

`--list` text prints built-in groups, exact fields (with a leading `*` on
common rows, stable ID, scope, type, unit, text label, JSON key, groups), and PMU
events. Its legend states `* marks default/common fields (same as JSON
"common": true).` Its footer states that groups that select CPU rows (`cpu`,
`core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`,
`ipc`) add CPU rows while `-S` suppresses CPU/package rows and keeps summary-only
fields; that `-a`/`--all` and `-s all` select all registered fields and package
rows, including MemBW, while raw PMU stays explicit (`-p`/`-I` or `-s pmu`); and
that `--cpu` accepts real CPU IDs/ranges (`0,1,4-7` or `0..3`) or `core`/
`package` for one CPU per core/package. It also documents `-s irq` as the
`sysstat` alias, `-s cpu_irq` for the CPU IRQ field alone, and `pkg`/`package`
for package rows. JSON is the authoritative metadata view. JSON emits
`list_schema_version: 2` with:

- `groups`: objects with `name`, `aliases`, `description`, `field_group`
  (string or null), `row_group` (`cpu`, `package`, or `none`), `enables_cpu_rows`,
  `included_in_all`, and `opt_in`. `cpu` is row-only (`field_group: null`,
  `row_group: "cpu"`); `pkg`/`package` is package-scoped; `membw` has
  `included_in_all: true` and `opt_in: false`; `pmu` has
  `included_in_all: false` and `opt_in: true`; the `all` entry itself has
  `included_in_all: false` and `enables_cpu_rows: false`. `enables_cpu_rows` is
  true for `cpu`, `core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`,
  `pmu`, `sysstat`, and `ipc`; selecting one of those groups enables CPU rows
  unless `-S` keeps summary only. `sysstat` is the summary sysstat group and,
  with its `irq` alias, also enables CPU IRQ rows.
- `fields`: objects with `id`, `scope`, `type`, `unit` or null, `label`,
  `json_key`, `json_path`, `description`, `availability`, `common` (boolean),
  and `groups`. `json_path` is relative to one interval object
  (`summary.<json_key>`, `packages[].<json_key>`, `cpus[].<json_key>`;
  identities are `packages[].package` and `cpus[].cpu`). `availability` is null
  or a platform/source prerequisite string; null means no special prerequisite,
  not a guarantee that every sample is available. `description` is concise
  English semantics intended for tools and agents. `common` is true exactly for
  fields in the default common view; consumers should use it instead of
  hard-coding the current common set.
- `pmu_events`: objects with `name`, `description`, `unit`, and `json_paths`
  (`summary.pmu.<name>`, `cpus[].pmu.<name>`).
- `notes`: nine strings covering group/selection rules, availability, PMU/CSV
  paths, group roles, the common default view, and schema-version reminders.
  Note 2 covers declarative, order-independent selection: repeated `-s` tokens
  form one union; `-a`/`--all` and `-s all` select all registered fields and
  package rows (MemBW included); `--with-cpu` adds common CPU fields/rows; `-S`
  suppresses CPU/package rows and keeps summary-only fields; `-H`/`--hide` always
  subtracts (including `-H all`, which leaves no output); raw PMU remains
  explicit via `-p`/`-I` or `-s pmu`; and groups that select CPU rows (`cpu`,
  `core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`,
  `ipc`) add CPU rows. Note 5 covers raw PMU selection via `-p`/`--pmu-events`,
  `-I`/`--ipc`, or explicit `-s pmu`. Note 7 covers `included_in_all`/`opt_in`:
  `membw` is included in all, while `pmu` stays opt-in and raw events need
  `-p`/`-I` or `-s pmu`. Note 8 covers the common default: default/`-S` show
  common SUM fields, `--with-cpu` adds common CPU fields, and `-a`/`--all` and
  `-s all` include every registered field (including MemBW) and package rows
  while raw PMU remains explicit via `-p`/`-I`.

Fields and notes are emitted in human reading order. There are currently 62
fields (35 common): package 6 (all uncommon; `Pkg`, `Freq`, `Busy%`, `Idle%`,
`IOWait%`, `CPUs`), summary 27 (17 common in the order Freq, UncoreFreq, Busy%,
IPC, Power, Temp0–3, LPI-0–7, then 10 uncommon: Idle%, IOWait%, TotlBusy%,
AnyBusyMin%, AnyBusyMax%, Energy, MemBW, CtxSw, IRQs, SoftIRQs), and CPU 29
(18 common in the order Pkg, Core, Node, Freq, Min, Max, Governor, Boost, Busy%,
IPC, LPI-0–7, then 11 uncommon: LPI usage 0–7, Idle%, IOWait%, IRQ). There are
16 groups, 17 built-in PMU events, and 9 notes.

It reads the field registry and does not initialize collection or probe the
platform. Measurement/view options are accepted without changing the listing
(and without applying empty-selection errors); malformed values and invalid
combinations are still rejected. `--list` accepts only text/json formats, honors
`-o`, and conflicts with `--probe`, `-D`, command mode, and non-text/json
formats. `-c core`/`-c package` are accepted during parsing for static listing
because keyword resolution is deferred to inventory initialization.
`list_schema_version: 1` is not emitted by this CLI; the MCP `armstat_list` tool
accepts v1 or v2 so it can run against older
installed binaries. Because `--list` is static, its temperature labels are the
default `TempN`; runtime text headers use discovered labels. The v2 schema is
[armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json).

### Evidence bundles and automation

`armstat --bundle DIR` writes one interval capture plus discovery, version, and
manifest sidecars into a **new** directory. `-a`/`--all`/`-s all` now capture all
62 registered fields, including MemBW, plus package and CPU rows; `--with-cpu`
captures the common CPU view. For a smaller common-CPU bundle, use `--with-cpu`
instead of `-a`. It is interval-only: it conflicts
with `-o`, `--probe`, `--list`, `-D`, and command mode. Existing paths (including
empty directories) are rejected before capture and never overwritten. The
capture defaults to NDJSON; explicit `-f text`, `-f json`, `-f ndjson`, or
`-f csv` selects `capture.txt`, `capture.json`, `capture.ndjson`, or
`capture.csv`. Use `-n N` for a bounded capture and `--require-complete` when an
interrupted bounded capture must fail. The capture follows the same view rules
as other interval output: without a selection it contains common SUM columns
only; `--with-cpu` adds common CPU fields/rows; `-s ...` adds selected groups or
fields; `-a`/`--all`/`-s all` capture all 62 registered fields, including MemBW,
plus package and CPU rows. `fields.json` records the `common` metadata for the
same field registry.

| File | Contents |
|---|---|
| `capture.{ndjson,json,csv,txt}` | Interval export: JSON array, NDJSON lines, CSV rows, or text. JSON/NDJSON/CSV use `schema_version: 9`; text has no schema version field. |
| `probe.json` | Platform probe report (`probe_schema_version: 2`), collected before capture. |
| `fields.json` | Static list metadata (`list_schema_version: 2`) including each field's `common` flag and reading order. |
| `version.txt` | Same text as `armstat -v`. |
| `manifest.json` | `manifest_schema_version: 1`; written atomically through a `.tmp` file and rename. |

The probe sidecar is collected by a forked armstat probe child before the parent
capture is initialized. The child inherits the invoker's permissions and the
same CPU/Busy-source/PMU/IPC selection (`-c`, `-B`, `-p`, `-I`, `-P`, ...), runs
open-only probe JSON (`-f`/`-o`/`--bundle`/`--require-complete` are overridden
for the child), and writes `probe.json`; it emits no separate result event. Its
diagnostics use the selected diagnostics format on stderr and appear before the
parent capture begins. Probe remains open-only: it checks `cycles` and any
explicitly requested event group on the first selected CPU and does not prove
scheduling or per-CPU availability; confirm that in the capture.

The manifest records: `manifest_schema_version` (1), `armstat_version`, `mode`
(`"bundle"`), `status` (`ok`/`error`/`interrupted`), `exit_code`,
`created_at_unix`, `created_at_utc` (UTC with `Z`, or null), `command` (the
original argv array), `capture` (`file`, `format`, `schema_version` — 9 for
JSON/NDJSON/CSV or null for text — `requested_intervals`, `emitted_intervals`,
`complete`, `interrupted_by`), `probe` (`file: "probe.json"`, `schema_version:
2`, `status: "ok"`), `fields` (`file: "fields.json"`, `list_schema_version: 2`,
`status: "ok"`), `version_file: "version.txt"`, and `diagnostics` (`"json"` or
`"text"`). `status` is `interrupted` when a bounded capture was signaled before
its requested count (whether or not `--require-complete` is set), `error` when
the process exits nonzero for another reason, and `ok` otherwise.
`capture.complete` is true only when the writer exited 0 and the bounded target
was reached (or the capture was unbounded); with `-n 0`, a stop request exits 0
and records `complete: true` plus `interrupted_by`, and `--require-complete`
cannot be used.

Lifecycle and failure boundaries:

- The directory is created with mode 0755; its parent must exist and be writable.
  Existing directories are rejected by `bundle.exists` without touching their
  contents.
- Probe, `fields.json`, or `version.txt` failure is pre-capture failure: armstat
  removes the files it created and removes the new directory, then exits 1.
- Once sidecars exist, initialization or capture failure leaves the directory in
  place and writes a manifest with `status: "error"`, the process
  `exit_code`, and `capture.complete: false`; the capture file may be absent,
  empty, or contain a valid prefix depending on when failure occurred.
- With `--require-complete`, an interrupted bounded capture emits the
  `runtime.incomplete_capture` error, exits 1, and the manifest records
  `status: "interrupted"`, `exit_code: 1`, and `capture.complete: false`; without
  the option the same interruption exits 0 with the same interrupted/partial
  manifest fields.
- A manifest write or rename failure exits 1. A failed pre-capture or manifest
  step may leave no `manifest.json`; inspect the directory and exit status.
- Bundle capture writes to its capture file, not stdout; stdout stays empty and
  diagnostics go to stderr. The directory and its files are ordinary evidence
  files; there is no append or overwrite mode.

Manual sidecar collection remains supported for separate runs, and is not
embedded in interval exports:

```bash
armstat --probe -f json -o probe.json
armstat --list -f json -o fields.json
armstat -v > armstat-version.txt
armstat --with-cpu -f ndjson -o capture.ndjson -i 1 -n 300
```

Use the same permissions and explicit PMU/IPC selection when collecting probe
and capture separately (`-p`, `-I`, or `-s ipc`); `probe.json`
(`probe_schema_version: 2`), `fields.json` (`list_schema_version: 2`), and the
capture (`schema_version: 9`, or text without the field) are sidecars. Probe/list
describe one moment and do not prove scheduling or per-CPU availability; keep
them beside the capture and record the command line or selection used. For
automation use bounded `-n N`, `-o FILE`, and JSON/NDJSON; in command mode use
`-o` with machine formats. The manifest schema is
[armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json);
[schemas/README.md](../schemas/README.md) documents validation examples and
limits.

### JSON Schemas and generation

[schemas/](../schemas/README.md) contains Draft 2020-12 schemas for machine
outputs. Filenames carry the contract version, and each schema enforces its
version constant:

| Schema | Validates | Version |
|---|---|---|
| [armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json) | `armstat --list -f json` document | `list_schema_version: 2` |
| [armstat-interval-v9.schema.json](../schemas/armstat-interval-v9.schema.json) | One interval export object | `schema_version: 9` |
| [armstat-probe-v2.schema.json](../schemas/armstat-probe-v2.schema.json) | `armstat --probe -f json` document | `probe_schema_version: 2` |
| [armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json) | One stderr diagnostic JSON Lines object | `diagnostic_schema_version: 1` |
| [armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json) | `manifest.json` from `--bundle DIR` | `manifest_schema_version: 1` |

[schemas/README.md](../schemas/README.md) is the detailed validation guide
(examples, shape notes, and limits); do not duplicate it in user documents.
List and interval schemas are generated from the live `--list -f json` v2
metadata so the field registry, JSON paths, scopes, types, common flags, and
field order share one source.
Probe, diagnostics, and manifest schemas are static templates in
[scripts/generate_schemas.py](../scripts/generate_schemas.py). The generator is
pure Python standard library; validation examples use the optional `jsonschema`
package.

The interval schema validates **one interval object**, not the JSON array:
validate each element of a JSON export array or each non-empty NDJSON line.
Command-mode JSON uses the same object shape. CSV, text, raw snapshots, and
diagnostic text output are outside these JSON schemas. The schemas use
`additionalProperties: false`; adding a field or section requires regenerating
schemas (and bumping a contract version if incompatible). They validate
structure, versions, identities, and nullability, not metric arithmetic,
cross-field formulas, candidate-count consistency, timestamp agreement, or
platform behavior. The list schema requires a boolean `common` on each field
and does not hard-code field IDs, counts, or common values; the interval schema
must be regenerated when fields or their reading order change. `common`, field
order, and default-view semantics remain within `list_schema_version: 2`; the
CLI refactor updates list v2 metadata descriptions, group metadata
(`membw.included_in_all=true`/`opt_in=false`, `pmu.included_in_all=false`/
`opt_in=true`), and notes 2/5/7/8 within list v2, so the list schema version
stays 2 and `armstat-list-v2.schema.json` is regenerated for its description
text without a structural version bump. The interval schema is unchanged in
this refactor: the P1 fields remain additive interval v9 properties
(`summary.total_busy_percent`, `summary.any_busy_min_percent`,
`summary.any_busy_max_percent`, `cpus[].irq`), regenerated earlier without a
version bump. `--list -f json` reports 62 fields (35 common), 16 groups, 17 PMU
events, and 9 notes.
JSON object member order is not semantically significant to validators, though
the generated interval properties follow the registry's human reading order.
The diagnostics schema validates each record independently and cannot prove a
result line exists or that stdout/stderr were not mixed. A failed pre-capture
bundle may produce no manifest; when a manifest exists its `status` and
`capture.complete` are the writer's recorded result, not re-derived by the
schema.

Regenerate with `make schemas`; verify checked-in files with `make schema-check`
(also run by `make test`). In the source tree the generator accepts
`--armstat PATH`, `--list-json FILE` (mutually exclusive inputs), `--out-dir
DIR`, and `--check`; defaults are `./armstat` and `<repo>/schemas`. Installed
builds place the schemas and their README under `PREFIX/share/armstat/schemas`.

### MCP adapter

`armstat-mcp` (installed from [scripts/armstat_mcp.py](../scripts/armstat_mcp.py))
is a local, standard-library-only MCP stdio adapter. It speaks newline-delimited
JSON-RPC 2.0 on stdin/stdout; logs and `--verbose` messages go to stderr, and
stdout carries protocol messages only. It does not start a daemon or listen on a
network socket.

Invoke `armstat-mcp [--armstat PATH] [--verbose] [--version] [--self-test]`.
The armstat executable is resolved from `--armstat`, then `ARMSTAT_BIN`, then
`'armstat'` on `PATH`; missing or non-executable binaries return structured
tool errors. `--self-test` runs the hermetic mock-backed protocol/tool checks,
and also exercises a real binary when `--armstat` or `ARMSTAT_BIN` is set.
All four tools accept `timeout_seconds` from 0.1 to 90000 seconds.
The server negotiates MCP protocol versions `2025-06-18` (latest),
`2025-03-26`, or `2024-11-05`, advertises `tools.listChanged: false`, and
supports `initialize`, `ping`, `tools/list`, and `tools/call` (plus
`notifications/initialized`). JSON-RPC batches are rejected; parse, invalid
request, unknown method, invalid params, and internal errors use standard
JSON-RPC codes (`-32700`, `-32600`, `-32601`, `-32602`, `-32603`).

| Tool | Arguments | Behavior and limits |
|---|---|---|
| `armstat_list` | `timeout_seconds` (default 30, range 0.1–90000) | Runs `armstat --list -f json`; static metadata only, no platform probe. Accepts list v1 or v2; v2 fields include `common` and human-order metadata. `structuredContent` is the list document itself. |
| `armstat_probe` | Optional `cpu`, `busy_source` (`auto`/`procstat`/`schedstat`/`task-clock`), `pmu_events`, `ipc`, `no_perf`, `timeout_seconds` (default 60) | Runs `armstat --probe -f json --diagnostics=json` with selection flags. If an older armstat rejects `--diagnostics`, retries without it and reports `diagnostics_fallback: true` with text diagnostics. Open-only probe; returns kind `armstat_probe`, `probe`, `diagnostics`, `result`, command metadata, and timings. |
| `armstat_capture` | Required `iterations` 1–3600; `interval` 0.000001–86400 default 1.0; `iterations * interval <= 86400`; `format` `json` (default), `ndjson`, or `csv`; optional `show`, `hide`, `cpu`, `pmu_events`, `ipc`, `no_perf`, `busy_source`, `timeout_seconds` | Forces `--diagnostics=json`, `--require-complete`, bounded `-n`, and `-o` to a temporary file; default timeout is `min(90000, max(10, duration + 10))` seconds. Parses records and returns `records`, `raw`, `diagnostics`, `result`, interval counters, command metadata, and timings. Incomplete, timed-out, unparsable, or failed captures return `isError: true` with structured error details (`incomplete_capture`, `armstat_timeout`, `invalid_output`, `armstat_failed`, or `unsupported_option`). |
| `armstat_bundle` | Required `iterations` (1–3600) and a new `directory`; same selection/interval/format options as capture, with `format` defaulting to `ndjson`; `timeout_seconds` as above | Runs `armstat --bundle DIR ... --diagnostics=json --require-complete`. Rejects an existing path before launch. Returns kind `armstat_bundle`, parsed `manifest`, `manifest_path`, relative `files`/`file_details`, diagnostics, result, counters, and timings. Errors include `bundle_unsupported` (old armstat), `bundle_missing`, `bundle_empty`, `bundle_unreadable`, `manifest_missing`, `manifest_invalid`, `incomplete_capture`, and `armstat_timeout`. A timeout/failure can leave a partial bundle directory; remove it before retrying. |

Tool success results have `content` (one text block serializing the same object),
`structuredContent` (an object), and `isError: false`; `armstat_list` returns the
metadata document directly, while the other tools include a `kind`. Tool
failures use `isError: true` and structured `{kind, error: {code, message,
hint?, details?}, ...}` (with command, exit, diagnostics, result, and partial
output where available); semantic argument errors use `invalid_arguments`,
binary resolution failures use `armstat_not_found`, `armstat_not_executable`,
or `armstat_spawn_error`, and protocol-level problems use JSON-RPC errors.
MCP capture and bundle calls follow the CLI selection rules. With no selection
arguments, `armstat_capture` and `armstat_bundle` collect the common SUM view
only; pass `show` groups/fields (for example `show: "cpu"` for common CPU rows or
`show: "all"` for the full view, which includes MemBW and package rows), `hide`,
`pmu_events`, and `ipc` to change the selection. MCP has no `--with-cpu`
argument; combine `show` groups/fields to construct the desired view. `show`
forwards to `-s`, so groups that select CPU rows (`cpu`, `core`, `numa`, `freq`,
`freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`,
`ipc`) include CPU rows; MCP has no `-S` switch, so use exact summary
field IDs in `show` (or `hide: "cpu"`) when a summary-only capture is required.
For example, `show: "idle"` includes the summary busy bounds and CPU
Busy/Idle/IOWait/LPI rows, and `show: "sysstat"` includes summary
CtxSw/IRQs/SoftIRQs plus CPU IRQ rows.
A `pmu_events` list naming both `cycles` and `instructions` likewise returns
IPC; other lists do not imply it unless `ipc` is requested.
`armstat_list` reports group metadata including `enables_cpu_rows`,
`included_in_all`, and `opt_in`, plus the updated notes; `armstat_bundle` writes
`fields.json` with the same metadata.
MCP captures write a temporary output file that is removed after
parsing; MCP bundles write the requested evidence directory persistently. The
adapter has no command-mode tool, does not implement telemetry itself, and
requires ARM64 Linux
sources for real probe/capture data: on non-ARM hosts `armstat_list` still works
while probe/capture return structured errors. See
[schemas/README.md](../schemas/README.md) for schema validation and the
[probe/list contracts](#probe-and-list-contracts) for underlying fields.

## Scope and boundaries

armstat is an interval sampler for ARM64 Linux servers. It reports Linux
sysfs/procfs/hwmon/perf sources and does not replace cpupower (frequency/governor
policy management), lm-sensors (full sensor discovery/configuration), or perf
(arbitrary tracing/call stacks). It is not a daemon, remote collector,
time-series database, or web dashboard, and provides no per-core power or
temperature. Plotting helpers operate offline on saved captures.

Evidence bundles are ordinary files; `--probe`/`--list` remain
point-in-time discovery sidecars, not embedded capture metadata, and the interval
schema stays 9. Open-only PMU results, static list metadata, and schema
validation do not prove scheduling, per-CPU availability, or hardware behavior;
confirm those in the capture and on the target server. `armstat-mcp` is a local
stdio adapter over the same CLI contracts, not a remote collector or daemon.
VM/container runs and host structural checks validate contracts and portability
only. `-c core`/`-c package` representative selection requires readable Linux
sysfs CPU topology and is re-resolved on hotplug; `-c core` parsing alone does
not prove topology access. `TotlBusy%` and the `AnyBusyMin%`/`AnyBusyMax%` bounds
are software estimates from per-CPU `Busy%` over valid selected CPUs; ARM64 has
no generic equivalent of Intel's package `MSR_PKG_ANY_CORE_C0_RES` for an exact
`Any%C0`.
Per-CPU IRQ depends on a readable `/proc/interrupts` whose header lists the
selected CPU's column and that has at least one complete per-CPU count row; it is
distinct from the global `/proc/stat` summary counters and only per-CPU IRQ for
the affected CPU(s) is unavailable if that source is missing or malformed.


## Plotting exports

Plotting needs Python 3 and matplotlib, for example in an activated environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install matplotlib
armstat -S -f json -o summary.json -i 1 -n 60
armstat -S -f ndjson -o summary.ndjson -i 1
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat-plot-summary summary.json --y power --y2 temp0
armstat-plot-cpu cpus.csv --preset busy --top 8
armstat-plot-cpu cpus.csv --preset freq --cpu-filter 0-3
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

Default exports contain common fields only. Summary presets are `freq`, `power`,
`temp`, `power-temp`, `idle-lpi`, `busy-bounds`, and `sysstat`:

| Preset | Fields | Capture |
|---|---|---|
| `freq` | `freq` | default common `-S` when cpufreq exists |
| `power` | `power` | default common `-S` when a power source exists |
| `temp` | exported `temp0`–`temp3` | default common `-S` when temperature sensors exist |
| `power-temp` | `power` (left), exported `temp0`–`temp3` (right) | default common `-S` when both sources exist |
| `idle-lpi` | `busy_percent`, `idle_percent`, exported `lpi0`–`lpi7` | `-S -s idle` (or `-a`/`--all`) |
| `busy-bounds` | `total_busy_percent`, `any_busy_min_percent`, `any_busy_max_percent` | `-S -s idle` (or `-a`/`--all`) |
| `sysstat` | `ctx_switches`, `interrupts`, `soft_interrupts`; optional `mem_bw` right axis | `-S -s sysstat` (or `-a`/`--all`) |

CPU presets are `freq`, `idle`, `busy`, `iowait`, `ipc`, and `irq`:

| Preset | Field | Capture |
|---|---|---|
| `freq`, `busy` | `freq`, `busy_percent` | `--with-cpu` common CPU rows |
| `idle`, `iowait` | `idle_percent`, `iowait_percent` | `-s cpu,idle` (or `-a`/`--all`) |
| `ipc` | `ipc` | PMU events, for example `-p cycles,instructions --with-cpu` (PMU access) |
| `irq` | `irq` (per-CPU IRQ) | `-s sysstat` (or `-a`/`--all`) |

`-s`/`-a` captures that need CPU rows also emit summary rows unless `-S` is
given. CPU `temp` was removed: CPU rows never carry temperature, `--preset temp`
errors with guidance to use `armstat-plot-summary --preset temp` on a summary
export, and generic CPU `temp` fields never resolve. CPU LPI states remain
explicit (`--y lpi0`...`lpi7`); no multi-state CPU LPI preset exists. CPU plots
cover CPU and node/core-group series; package rows are not plotted. Presets are
field-driven: missing fields error with a capture hint, `--list-fields` shows
what an export contains, and comparison presets must resolve to identical fields
on every input.

Source-tree entry points are `python3 scripts/plot_sum.py` and
`python3 scripts/plot_cpu.py`. Both accept one or more inputs and JSON/NDJSON/CSV
mixed exports that contain their required scope. Their `--help` lists Common
tasks, Preset captures, and Time window examples (CPU plots also list Selection
and limits). Use `--help`, `--list-fields`, and (CPU plots) `--list-cpus` on a
single input.

| Options | Use |
|---|---|
| positional `INPUT...` | One capture for a normal plot; multiple captures to overlay and compare |
| `--label LABEL` | Repeat once per input; defaults to the file stem, with duplicates numbered |
| `--preset`, or `--y` / `--y2` | Choose a metric preset or fields; do not combine them; unknown fields suggest close names present in the export |
| `--sample-range START:END` | One-based sample window; retain only that window |
| `--start-time TIME`, `--end-time TIME` | Closed wall-clock window; ISO 8601 (offset or naive local time) or Unix seconds; whole-second end bounds include that entire second and date-only ends cover the whole local calendar day |
| `--recover-tail` | NDJSON only: discard and report one incomplete final record |
| `--smooth N` | Rolling mean over N samples, preserving current missing samples |
| `--cpu-filter FILTER` (CPU plots) | CPU IDs/ranges (`0,1,4-7` or `0..3`) or standalone `core`/`package` for a single input |
| `--max-cpus N` (CPU plots) | CPU or group entity limit for single, grouped, and comparison plots; each can draw up to two lines with `--y2`; default 8 |
| `--top N`, `--group-by node/core` (CPU plots) | Select top-N lines or aggregate into node/core groups; single input only |
| `--aggregate avg/max/min`, `--rank-by avg/max/last` (CPU plots) | CPU group aggregation and top-N ranking; non-default `--rank-by` requires `--top` |
| `--output`, `--output-dir`, `--format png/svg/pdf` | Output location and image format |

### CPU selection and limits

`--cpu-filter` accepts comma-separated CPU IDs and ascending ranges written
`0-3` or `0..3` (whitespace around tokens and range separators is accepted).
Reversed ranges, empty items, mixed range separators within one range, malformed
tokens, and IDs above 1023 are rejected. Requested IDs absent from an export are
skipped with a warning; if no requested ID matches, the command errors and
suggests `--list-cpus`, which prints available CPU IDs for a single input.

For a single input, the standalone keywords `core` and `package`
(case-insensitive) select the first CPU per `(package, core)` or per package from
exported CPU topology, in ascending CPU ID order. Keywords must be used alone,
cannot be mixed with IDs or each other, and fail with guidance to capture with
`--with-cpu` or `-a` when numeric topology is missing. Comparisons reject
keywords because each capture can have a different CPU inventory; pass explicit
IDs instead. Multiple inputs apply `--cpu-filter` to each capture and overlay the
intersection of selected CPU IDs; missing requested IDs are reported per input.

`--max-cpus N` (positive integer, default 8) is a hard limit on plotted CPUs or
groups for single, grouped, and comparison CPU plots; each CPU or group can draw
up to two lines with `--y2`. Exceeding it is an error rather than a warning:
narrow with `--cpu-filter` or `--top`, or raise `--max-cpus N` explicitly.
`--top N` selects N CPUs or groups after
`--cpu-filter` and after grouping, and its result must also fit `--max-cpus`.
`--group-by node|core` aggregates CPUs (with `--aggregate avg|max|min`, default
`avg`) and is single-input only; `--top` is also single-input only. A non-default
`--aggregate` requires `--group-by`. `--rank-by avg|max|last` defaults to `avg`;
a non-default `--rank-by` requires `--top` and is rejected for comparisons. A
comparison whose common CPUs with primary-field data exceed `--max-cpus` errors
with narrowing guidance.

### Presets, fields, and errors

Preset resolution checks which fields are present in the export and plots the
numeric fields available for the selected scope. Missing preset fields report
the missing names and a capture hint (for example,
`-S -s idle` for `idle-lpi`/`busy-bounds`, `-S -s sysstat` for `sysstat`,
`-s cpu,idle` for CPU `idle`/`iowait`, `-s sysstat` for CPU `irq`, and
`-p cycles,instructions --with-cpu` for CPU `ipc`). Omitting both `--preset` and
`--y` lists the available presets in the error. Field resolution and suggestions
use all fields present in the export, not only fields retained by projection,
`--sample-range`, `--cpu-filter`, or the time window. Unknown field names suggest
close names from fields present in the export (for example `frq` -> `freq`,
missing CPU `idle` -> `idle_percent`) or a unique prefix; a known alias also
names its canonical target. A known field absent from the export reports a
capture hint instead of suggesting a different metric (for example busy bounds
and `idle_percent` point to `-S -s idle`, sysstat counters to `-S -s sysstat`,
CPU residency `lpi*` to `-s cpu,idle`, CPU `lpi*_usage` to `-s idle-usage`
(summary `lpi*_usage` is CPU-only), and CPU `irq` to `-s sysstat`). A field that
exists in the export but has no numeric values in the selected samples/CPUs reports
that no numeric values are available rather than `Unknown field`. An unknown
`irq` points to `interrupts` and notes that per-CPU IRQ requires `-s sysstat`;
`temp`/`temperature` points to summary-only temperature and
`armstat-plot-summary --preset temp`, or to available `temp0`–`temp3` slots.
Generic CPU fields never include temperature.

### Rendering details

Series with at most 20 finite points receive circle markers so short captures
remain visible; series with more points keep plain lines. A single-sample or
zero-span x-axis gets an explicit range (time ±1 second, sample index ±0.5) in
summary, CPU, grouped, and comparison plots; comparison ranges consider all
inputs, so a one-sample input does not clip the others. Large plots still
preserve extrema and gaps; ranking and smoothing use all selected samples.

Single-input styling is unchanged: summary lines use one color per field
(right-axis fields continue the color sequence) and CPU/grouped lines use one
color per CPU or group with the secondary right-axis series dashed. In
comparisons, colors identify the metric consistently across inputs (one color
per summary field, continuing after left-axis fields for right-axis fields) or
the CPU consistently across inputs (one color per CPU), while line styles
identify inputs on both axes: primary and secondary lines cycle `-`, `--`, `:`,
`-.`. Secondary right-axis lines keep their input's line style but are thinner
(1.6 vs 1.8 for CPU and 2.0 for summary) and lighter (alpha 0.65). Legend labels
are unchanged (`label:field` / `label:cpuN:field` for comparisons; `field` /
`cpuN:field` / grouped labels for a single input). Input styles repeat after
four inputs, CPU colors cycle after 20 CPUs, and summary colors after 10 fields;
split very large comparisons or rely on the legend labels.

### Multiple captures and wall-clock windows

Multiple positional inputs compare captures. `--label` may be repeated once per
input; without it, labels default to file stems. Duplicate names (including
explicit duplicates) are numbered; empty labels and a label count differing from
the input count are errors.

Summary comparisons resolve the preset or `--y`/`--y2` on every input and require
the resulting fields to match. A preset such as `freq` or `sysstat` can resolve
differently when optional `uncore_freq` or `mem_bw` is present in only one
capture; `idle-lpi`, `busy-bounds`, and `sysstat` also require their uncommon
fields to have been captured. The error asks for matching exports or explicit
fields. Inputs whose selected window/CPUs have no numeric values for optional
`uncore_freq`, `mem_bw`, temp, or LPI slots are aligned to the optional slots
resolved by peer inputs when those slots exist in their exports; their missing
per-input lines are reported and skipped. Different nonempty optional slot sets
still error. Summary comparisons warn and skip any per-input line whose requested
field has no numeric values in the selected window/CPUs; if no input has data
for a requested field, the command errors. CPU comparisons apply `--cpu-filter`
to every input, then overlay the intersection of selected CPU IDs. `core`/`package`
filter keywords are rejected
for comparisons, and missing requested IDs are reported per input. An empty
intersection is an error. Common CPUs with no primary-field data in any input
are reported and skipped; missing per-input primary or secondary lines are
reported and skipped, and at least one line for each requested field must
remain. Comparisons exceeding `--max-cpus` (default 8) error instead of warning;
narrow with `--cpu-filter` or raise `--max-cpus N`. `--group-by` and `--top` are
rejected for multiple inputs because grouping and ranking are per capture;
non-default `--rank-by` is rejected too because it requires `--top`. Compare
separately or use `--cpu-filter` to narrow. `--list-fields` and `--list-cpus`
accept one input.

Comparison legends use `label:field` for summaries and `label:cpuN:field` for
CPUs. A single input keeps its existing legend (`field`, `cpuN:field`, or grouped
labels) unless `--label` is supplied, and keeps its automatic output name
(`stem__...`). Comparison names start with `compare__` and include labels, a CPU
selection for CPU plots, and the metric; they are written beside the first input
or under `--output-dir`. An explicit `-o`/`--output` overrides automatic naming.
Comparison colors identify the metric or CPU consistently across inputs while
line styles identify inputs, as described in rendering details above.

`--start-time` and `--end-time` filter retained samples by real timestamps for
JSON, NDJSON, and CSV in the loader. Either bound may be omitted; both form a
closed interval. Accepted values are ISO 8601 with an offset, naive ISO 8601 in
the plotting process's local timezone, or Unix seconds; offsets are recommended
across hosts. Bounds compare at nanosecond precision in this order:
`timestamp_ns`, `timestamp`, then `timestamp_iso`. A whole-second `--end-time`
bound (integer Unix seconds or ISO 8601 without fractional seconds) includes the
entire second, extending to the last nanosecond of that second; an ISO date-only
end bound covers that whole local calendar day (including 23- or 25-hour DST
days). End bounds with fractional seconds remain exact instants.
`--start-time` remains exact for every spelling.
`--sample-range` is applied first using each input's own one-based numbering,
then the time window. Missing or unparseable timestamps on selected samples, an
empty result, and a start later than end are errors; samples lacking timestamps
are not reconstructed from sample indices. Time-window filtering preserves
missing-value gaps and recomputes retained numeric fields from retained samples;
export-level available fields remain export-wide for resolution and hints.

For comparisons, time axes are aligned by absolute timestamp and normalized to
the first input's timezone; a mix of real-time and sample-number axes is an
error. If every input falls back to sample numbers, series are overlaid by
sample number. A single input retains the existing fallback and timezone
behavior.

## Build and validation

| Command | Purpose |
|---|---|
| `make`, `make clean` | Release build / clean selected output |
| `make test` | C/CLI/export/loader/streaming tests, MCP self-test, schema reproducibility, optional render, build/install checks |
| `make debug`, `make debug-test` | ASan/UBSan build / complete sanitizer suite |
| `make analyze` | GCC path-sensitive analysis or Clang analyzer |
| `make target-test` | ARM64 Linux runtime and capability checks |
| `make schemas`, `make schema-check` | Regenerate checked-in JSON Schemas / verify they still match `--list -f json` |

```bash
make O=/tmp/armstat-build
/tmp/armstat-build/armstat --version
make CROSS_COMPILE=aarch64-linux-gnu-
ARMSTAT_REQUIRE_PLOT_RENDER=1 make test
```

Build standalone or under Linux `tools/power/armstat`. `O` isolates binaries,
objects, dependency files, and tests. Configuration fingerprints include
compiler/target, flags, and `VERSION`, preventing stale reuse across build
changes; the selected binary is published atomically. Linux release builds
enable stack protection, PIE, RELRO, and immediate binding. Analyzer output is
separate and does not replace the release binary.

Tests suppress Python caches. `make O=... clean` preserves source caches;
in-tree clean removes them. A read-only source checkout can build/test with a
writable `O`. Verify actual artifacts as well as command exit status. `make test`
also runs `scripts/armstat_mcp.py --self-test` (hermetic mock-backed; real-binary
checks only when `--armstat`/`ARMSTAT_BIN` is set) and
`scripts/generate_schemas.py --check`. Schema validation examples need the
optional `jsonschema` package; neither collection nor the generator requires it.

The source tree may contain ignored build outputs (root `armstat`, compiled
`tests/test_*` binaries, `.armstat-*`); prefer `make O=...` or run `make clean`
before using a binary from the checkout.

### Host validation matrix

| Environment | Available checks |
|---|---|
| ARM64 Linux | `make test` and `make target-test`; CI runs warnings-as-errors release tests, analyzer, ASan/UBSan, plot rendering, and target acceptance |
| Non-ARM host | Host contract checks via `make O=/tmp/armstat-build test`; MCP self-test, schema check, list metadata, and schema validation examples are available. Target acceptance, NDJSON runtime, and real MCP probe/capture/bundle data are skipped or unavailable; render checks skip without matplotlib, and terminal tests (including narrow-terminal width-hint tests) require a working PTY |
| Restricted agent sandbox | Use a writable `O=...` and a writable temporary directory for MCP capture/bundle tests; PTY/job-control tests and narrow-terminal width-hint tests can be environment-sensitive, so confirm failures against a normal terminal or ARM64 CI/target runs |

Target hardware remains required for real PMU, idle, power, temperature, and
bandwidth behavior; see [ARM64 target acceptance](#arm64-target-acceptance).

### ARM64 target acceptance

On each Kunpeng deployment model, inspect `--probe` and run under deployment
permissions. Busy/Idle coherence is mandatory; frequency is required for every
model claimed for deployment. Enable other capability requirements only when
the platform promises them:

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
| `ARMSTAT_REQUIRE_POWER`, `ARMSTAT_REQUIRE_TEMP` | Power / temperature |
| `ARMSTAT_REQUIRE_MEMBW`, `ARMSTAT_REQUIRE_UNCORE` | Memory bandwidth / uncore frequency |

The target test also checks options, output failures, probe text/JSON schema 2
(identity, topology, idle names, cpufreq, candidates, sensors, PMU), raw-dump
temperature rows, absent `cpu.temp`/`cpu_temp_c`, requested-event probes for
`-p`/`-I`/`-s ipc`, no-perf JSON probe, list text `*` common markers/legend/
footer and list v2 JSON `common` metadata, group metadata
(`enables_cpu_rows`, `included_in_all`, `opt_in`, including `sysstat`), field
order, the rewritten `--help`, declarative/order-independent `-s` union and `-H`
subtraction, `-a`/`--all`/`-s all` full views including MemBW and package rows,
`--with-cpu` common CPU behavior, `-H all` empty-selection failure, long-option
case/`-`/`_` variants, short-option case sensitivity, concise unknown-option
errors and suggestions, `-c` range spellings (`0-3`/`0..3`) and `core`/`package`
keywords with their errors, `-s ipc` CPU IPC rows without raw PMU columns,
`-s sysstat` summary counters plus CPU IRQ rows, the 62-field registry and
busy-bound/CPU-IRQ semantics, default and `--with-cpu` common field sets/order,
text `groups=`, `-o -` for interval/list/probe without a `-` file, probe under
`-H all`, text/JSON/CSV, timestamps, missing values, resources,
INT/TERM/HUP/QUIT shutdown at `-n 0`, bounded partial captures (JSON/NDJSON/CSV;
fewer than N samples, matching stderr count), preserved inherited SIGHUP ignore,
and overridden INT/TERM/QUIT ignore. It also checks structured
`--diagnostics=json` errors and final results, `--require-complete` interruption
behavior, and a complete `--bundle` directory (capture, probe, fields, version,
and manifest). A soak checks Busy/Idle and required capabilities' valid-sample
ratio (default at least 95%); the summary soak uses `-S -a`, which now selects all
summary fields (including sysstat, MemBW, Energy, and busy bounds), equivalent to
`-S -s all`.
Tune `ARMSTAT_MIN_VALID_PERCENT`, `ARMSTAT_MAX_RSS_KIB`, `ARMSTAT_MAX_OPEN_FDS`,
and `ARMSTAT_MAX_DIAGNOSTIC_LINES` as needed. The summary soak computes its FD
ceiling independently of observed usage:

```text
max(256, inherited FDs + 64 + 2 * representable present CPUs
         + existing per-CPU cpuinfo_cur_freq paths
         + existing per-CPU state0..7/time paths)
```

The event pair reserves two perf descriptors per CPU even if perf is unavailable;
shared cpufreq policies still need one current-frequency descriptor per CPU, and
summary LPI reads retain `time` descriptors without `usage`. The 64 extra slots
cover procfs, temperature sensors (up to 16), power, uncore, bandwidth, and
temporary reads; labeled temperature discovery (`thermal_zoneN/temp`, then
`hwmon tempM_input`, up to 16) is covered by that reserve, not the ceiling.
`target_resources.py` additionally budgets `/proc/interrupts` (proc count 3);
the automatic FD ceiling formula itself is unchanged.
Source discovery refreshes during the soak and before rejecting an exceeded
automatic budget to allow hotplug/recovery; explicit `ARMSTAT_MAX_OPEN_FDS`
wins. The ceiling is not clipped to launch-time soft `RLIMIT_NOFILE`, since PMU
initialization can raise it and the collector reduces sysfs caching when the
actual limit is low.

After `/proc/stat` is open and a one-second warmup completes, the monitor checks
FDs left after accounting for expected source caches, perf, stdio, and inherited
descriptors. Duplicate opens of a cached source count as extra FDs; unaccounted
descriptors may never exceed the 64-slot reserve. It uses one-second window minima
to ignore temporary reads and requires at least three complete windows to assess
growth. Source-inventory changes restart observation and allow old caches a
transition period of at least one second or two sample intervals, whichever is
longer. Short captures report growth was not checked but still check sampled peak
RSS and FD usage.

Release acceptance requires host tests, analysis, sanitizer tests, real plots,
capability-enforced target tests, inspected exported samples, and a sustained run
on the physical server. VM/container results prove portability and contracts, not
physical PMU, idle, power, temperature, or bandwidth behavior.

## Installation

```bash
sudo make install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr uninstall
```

Default `PREFIX` is `/usr`. Installation places the collector, two plot commands,
and `armstat-mcp` in `bin`; shared plot modules and `schemas/` (schemas plus
their README) in `share/armstat`; the manual in `share/man/man8`; and
README/reference pairs, `VERSION`, and unmodified `COPYING` under
`share/doc/armstat`.
