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
| Sampling and platform | `src/core/` (collector, sample cache, aggregator, CPU inventory, deadlines); `src/platform/` (PMU, cpufreq, cpuidle, power, sysstat, topology, sysfs) |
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
| Per interval | Selected frequency, Busy/Idle, LPI, power, temperature, PMU inputs |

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
reads distinguish current CPU frequency, each uncore UID, and each configuration
field. Counter FD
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
| `Uncore00`–`Uncore03` | `/sys/class/devfreq/HISI04F1:00`–`:03/cur_freq` by ACPI UID; legacy keyword devfreq fills remaining UID slots | Hz / 1000000 → MHz; summary only; current point sample; at most four UID slots |
| `Idle%` (procstat) | Per-CPU `/proc/stat` idle + iowait | Convert `Δ` from USER_HZ ticks to µs, then `/ T_us * 100`; over-interval deltas clamp to the interval; schedstat derives Idle from task runtime |
| `IOWait%` | Per-CPU `/proc/stat` iowait | Convert `Δ` to µs, then `/ T_us * 100`; over-interval deltas clamp; kernel iowait is unreliable and may decrease; valid set/denominator is independent of Idle/Busy |
| `Busy%` | Selected utilization policy | `100 - Idle%`; procstat Busy is the non-idle complement (includes steal and guest time already counted in user/nice, excludes idle/iowait); schedstat uses clamped runtime `Δ / elapsed_ns * 100` |
| `TotlBusy%` | Valid selected CPU `Busy%` values | `Σ Busy%` over valid selected CPUs → 0..N*100 (N = valid selected CPUs); summary only; software approximation of turbostat `Totl%C0`, not hardware C0 |
| `AnyBusyMin%`, `AnyBusyMax%` | Valid selected CPU `Busy%` values | Guaranteed lower/upper bounds (may be loose; procstat mode) on at-least-one-valid-selected-CPU busy: `max(valid selected CPU Busy%)` and `min(100, TotlBusy%)`; summary only; not temporal min/max and not applicable as time bounds in schedstat mode |
| `LPI-N`, `LPI-N_usage` | CPU `cpuidle/stateN/time`, `usage` | `Δtime_us / T_us * 100`; `Δusage / T_s` |
| `power00`–`power05` (`power1`–`power6` or discovered `power1_label`) | Up to six `power_meter` hwmon devices exposing `power1_average` (`hwmonX/` or `hwmonX/device/`), ordered by numeric hwmon index | Mean of endpoint power samples per meter in mW; summary only; further candidates are probe-only |
| `temp0` ... `temp15` | Temperature discovery below | Summary slots 0–15; m°C / 1000 → °C |
| `CtxSw`, `IRQs`, `SoftIRQs` | `/proc/stat` ctxt, intr, softirq (summary scope) | `Δ` → count/interval; global counters |
| `IRQ` (`cpu_irq`) | Per-CPU `/proc/interrupts` columns | Sum that CPU's per-CPU column across interrupt rows; `Δ` → count/interval; see [Per-CPU IRQ](#per-cpu-irq) |
| PMU, `IPC` | Per-CPU perf groups | Scaled interval counts; `instructions / cycles` |

Frequency at SUM/package scope averages valid current samples; it is not an
interval-average or busy frequency. Each power meter reports its own
endpoint-average power in mW; it is a sampled hardware average, not a cumulative
energy counter, and armstat does not derive interval joules. System and PMU
counts are not per-second rates. Display precision is not a sensor-accuracy
guarantee.

MemBW is not reported. The former `mem_bw` field used a non-mainline,
vendor-BSP-specific `/sys/class/memory/mem*/mem_bytes_read` interface that is
read-only and unsuitable for multi-instance `unique`; mainline DDRC/CMN PMU
alternatives are not implemented. `-s membw`, `-s mem`, `-s mem_bw`, `-H membw`,
and `-s all,membw` are unknown items, and interval, probe, raw-dump, and plot
output no longer expose memory bandwidth.

Summary temperature fields are 16 summary-only common degC slots `temp0`–`temp15`
whose field IDs, JSON keys, and CSV keys are all `temp0`–`temp15`; static labels
are `temp1`–`temp16`, and runtime text headers use the discovered sensor labels
described below (falling back to `temp1`–`temp16`). The stable IDs and machine
keys do not change with sensor labels. Interval JSON/CSV carry only numeric
temperature values; slot, label, source, and path are discovery metadata
reported by `--probe` (and shown in `-D`'s sensor table).

Uncore UID fields are independent per-device point samples (`uncore00`–`uncore03`);
they are not averaged across UIDs, not derived from CPU frequency, and not
filtered by `-c`.

Power fields are independent per-meter summary slots (`power00`–`power05`).
Text headers use the discovered hwmon `power1_label` when present, otherwise
`power1`–`power6` by slot (sanitized and truncated to 31 bytes, with `#2`-style
suffixes for duplicate labels); JSON/CSV keys are fixed at `power00`–`power05`.
They are not averaged across meters and are not filtered by `-c`. There is no
Energy field, `energy` group, or `-J`/`--joules` option.

### Busy/Idle and LPI

**Procstat accounting.** `--busy-source auto` and `procstat` read per-CPU
`/proc/stat` `cpuN` fields `user nice system idle iowait` (the remaining fields
are not read). armstat uses `idle = idle + iowait`, so
`Idle% = Δ(idle+iowait) / Δt * 100` and `Busy% = 100 - Idle%`. `Busy%` is
therefore the non-idle complement: it includes `user`, `nice`, `system`, `irq`,
`softirq`, `steal`, and `guest`/`guest_nice` time (guest time is already
accounted in `user`/`nice`, so it is not added again), while `idle` and
`iowait` are excluded. On a VM, `steal` appears in `Busy%`: Busy% means "not
idle", not "executing", and is not comparable to turbostat's hardware C0
`Busy%`. `auto` currently always selects procstat, including on `nohz_full`
CPUs; the nohz_full mask is only counted for `--probe` (`nohz_full_cpus`) and
does not change source selection.

**Validity, clamping, and short intervals.** A per-CPU idle, iowait, or
runtime delta is used only when consecutive readings are monotonic and valid;
otherwise that component is unavailable for the interval and the next sample
re-baselines it. `USER_HZ` comes from `sysconf(_SC_CLK_TCK)` (normally 100, so
one tick is 10 ms). If a converted delta exceeds the measured interval it is
clamped to the interval: an over-interval idle delta can produce
`Idle% = 100`/`Busy% = 0`, an over-interval iowait delta can produce
`IOWait% = 100`, and an over-interval schedstat runtime delta produces
`Busy% = 100`/`Idle% = 0`. Only conversion overflow or invalid `USER_HZ` makes
the conversion unavailable. `delta_us` is the interval between snapshot start
times while procfs is read later in the collection path, so short intervals
combine quantization and read-offset effects; use about one second for stable
values. Under NO_HZ/dyntick accounting, `/proc/stat` idle/iowait can deviate
from wall time (for example idle can be over-counted), and the clamp can turn
that into an apparently fully idle interval.

**IOWait%.** `IOWait%` is the separate per-CPU `/proc/stat` `iowait` delta. The
kernel documents iowait as unreliable and it can decrease; armstat checks
iowait monotonicity independently of idle, and summary/package IOWait uses its
own valid-CPU set and denominator. Consequently IOWait can be available when
Idle/Busy is not, and summary/package IOWait is not guaranteed to be a subset
of Idle (it can exceed Idle). In procstat mode, when both are valid for the
same CPU, iowait is part of that CPU's idle accounting; schedstat mode keeps
IOWait as an independent procstat observation and does not guarantee the
subset relation. `IOWait%` is explanatory, not a third time bucket.

**Valid CPU denominators.** Summary and package means average only CPUs with a
valid value for that metric; invalid CPUs are excluded, not counted as 0 or
100, so the denominator can change between intervals and may be smaller than
the tracked CPU count. Package `CPUs` (`pkg_cpu_count`) is the tracked CPU
count, not the valid denominator; IOWait can use a different valid set from
Idle/Busy.

**Busy bounds.** `TotlBusy%`, `AnyBusyMin%`, and `AnyBusyMax%` are
summary-scope software statistics derived from valid selected per-CPU `Busy%`
values. `TotlBusy%` sums valid selected CPUs (range `0..N*100`, where N is the
number of valid selected CPUs); `AnyBusyMin%` is the maximum `Busy%` over valid
selected CPUs; and `AnyBusyMax%` is `min(100, TotlBusy%)`. For procstat time
fractions, the fraction of time with at least one valid selected CPU busy lies
between `AnyBusyMin%` and `AnyBusyMax%`: these are guaranteed lower/upper
bounds, may be loose, and are not temporal minima/maxima. They do not apply as
time bounds in schedstat mode, where `Busy%` is a clamped task-runtime ratio.
Only CPUs with valid `Busy%` contribute; when no selected CPU has a valid
value, all three fields are unavailable (`-`, `null`, or empty). They
approximate turbostat `Totl%C0` in software. turbostat `Any%C0` instead reads
the Intel package MSR `MSR_PKG_ANY_CORE_C0_RES`; ARM64 has no generic
equivalent, so armstat does not fabricate a single exact Any value and reports
lower/upper bounds instead. The fields are uncommon and summary-only: default,
`-S`, and `--with-cpu` omit them, while `-s idle`, `-a`/`--all`/`-s all`, and
`-S -s idle` include them as selected.

**Schedstat (diagnostic).** `--busy-source schedstat` (and its `task-clock`
alias) derives per-CPU `Busy%` from task runtime in `/proc/schedstat` field 7
and `Idle%` as its complement; `IOWait%` remains a separate procstat
observation. Runtime settles at task switches, so ongoing execution can be
missing; IRQ and softirq time while idle is not included, and long-running or
`nohz_full` tasks are especially likely to be under-reported. A runtime delta
larger than the measured interval is clamped to the interval (100% Busy). The
reader accepts version numbers 10–17 only when a CPU row has nine numeric
fields; the v15–v17 layout is verified, while older layouts with a different
field count (for example v14's 12-field CPU row) are rejected and fall back to
procstat per CPU. `/proc/schedstat` requires `CONFIG_SCHEDSTATS`; missing,
unsupported, or invalid records fall back to procstat per CPU, so one interval
can mix schedstat and procstat CPUs. `--probe`'s `busy_source.effective`
reports the selected policy name (`schedstat` for schedstat/task-clock), not
proof that `/proc/schedstat` was readable or that fallback occurred. The
kernel accounting path is in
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
interrupt rows. Global error/missed-counter rows are skipped case-insensitively:
ARM64 prints `Err:` (even with a single CPU column), while x86 prints `ERR:` and
`MIS:`. Complete per-CPU rows such as ARM64 IPI rows are counted; rows without
complete per-CPU count columns are skipped. The per-CPU header columns are
matched to real CPU IDs;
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
`runtime.no_output_columns`, even when combined with `-a`, `-s`, `-I`, or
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

Power discovery maps up to six `power_meter` hwmon devices to summary slots
`power00`–`power05`. It scans `/sys/class/hwmon/hwmon*` in numeric hwmon order,
requires the hwmon `name` to be `power_meter`, and checks `power1_average` under
`hwmonX/` or `hwmonX/device/` (the latter is the pre-v6.15 layout). The first six candidates
fill slots 0–5; further candidates are reported by `--probe` but create no
fields. Labels prefer `power1_label` (new or legacy path), otherwise `power1`–
`power6` by slot, with duplicate labels suffixed `#2`, `#3`, and so on. Each
discovered slot is a summary-only `powerNN` field, present while its meter is
discovered; transient read failures leave the value unavailable. Memory
bandwidth is not discovered or exposed; the former
`/sys/class/memory/mem*/mem_bytes_read` source was removed. Uncore frequency
uses up to four UID slots instead:
`/sys/class/devfreq/HISI04F1:00`–`:03` are matched by ACPI UID 00–03
(`HISI04F1`), and devfreq devices whose names contain `uncore`,
`interconnect`, `fabric`, `noc`, `cci`, `ccn`, or `cmn` fill any remaining UID
slots in sorted name order. Each discovered UID becomes a summary-only
`uncoreNN` field, present while its UID source is discovered; transient read
failures leave the value unavailable. `--probe`
lists every matching device as a candidate, including `HISI04F1` UIDs above
03 and keyword matches beyond the four fields; those extra candidates do not
create fields. UID reads are platform-source reads and are not filtered by
`-c`.

Temperature discovery always uses labeled sensors, independent of NUMA
topology. It scans
`/sys/class/thermal/thermal_zoneN/temp` in numeric zone order, using the
trimmed `type` file as the label and falling back to `thermal_zoneN`. It then
scans `/sys/class/hwmon/hwmonN/tempM_input` in numeric hwmon and channel order,
using `tempM_label` as the label and falling back to `tempM` (no `<chip>/`
prefix). Up to 16 present sensors fill slots 0 through 15 in that order.
Duplicate labels receive `#2`, `#3`, and so on. The `#2` suffix only deduplicates
identical labels; there is no cross-source deduplication. The same physical
sensor may be exposed by both `thermal_zone` and hwmon (for example SCMI
sensors) under different labels, in which case it occupies two slots. Negative
temperatures are preserved. Default discovery does not assign sensors to CPUs;
temperatures are reported only in summary sensor slots and CPU rows never carry
a temperature column.

There is no temperature policy override or disable switch: the former
`ARMSTAT_TEMP_POLICY` setting, `thermal-zone-index` mode, `auto` alias, and
`none`/`disabled` values were removed. The summary fields `temp0`–`temp15`
(field IDs, JSON, and CSV keys) map to slots 0–15. The summary-only `temp` group
selects all 16 slots, `-s temp0` selects one, and `-H temp` hides all temperature
fields; the former `temp_vdie0`–`temp_vdie3` field IDs are removed, so
`-s temp_vdie0` is an unknown item. Text headers use the discovered sensor label
for the slot, with ASCII control characters, spaces, and tabs replaced by `_`,
the label truncated to 31 bytes, and `temp1`–`temp16` (by slot) as the fallback;
headers that still collide after sanitization/truncation receive `#2`, `#3`
suffixes. Machine keys remain stable. Summary availability follows the slot
mask, so an absent slot is hidden and a failed reading is unavailable
independently. Per-core power/temperature and dedicated core aggregate rows are
not provided.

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

- **SUM common**: `summary_freq_mhz` (`Freq`), `uncore00`–`uncore03`
  (`Uncore00`–`Uncore03`), `busy_percent` (`Busy%`), `ipc` (`IPC`),
  `power00`–`power05` (`power1`–`power6`, or discovered `power1_label`; summary
  power meter slots), `temp0`–`temp15` (discovered sensor labels, falling back
  to `temp1`–`temp16`; summary sensor slots), and
  `sum_idle_state0`–`sum_idle_state7` (`LPI-0`–`LPI-7`; discovered cpuidle
  states, at most eight).
- **CPU common** (after the `CPU` row key): `package` (`Pkg`), `core`
  (`Core`), `numa_node` (`Node`), `freq_mhz` (`Freq`), `min_freq_mhz`
  (`Min`), `max_freq_mhz` (`Max`), `governor` (`Governor`), `boost`
  (`Boost`), `cpu_busy_percent` (`Busy%`), `cpu_ipc` (`IPC`), and
  `idle_state0`–`idle_state7` (`LPI-0`–`LPI-7`).

The registry currently has 80 fields: package 6 (all uncommon), summary 45
(37 common, 8 uncommon), and CPU 29 (18 common, 11 uncommon); 55 fields are
common. Common fields are present only when their source exists: each of
`uncore00`–`uncore03` needs a discovered, readable devfreq source for its UID,
each of `power00`–`power05` needs a discovered `power_meter` sensor, temperature
slots need discovered sensors, LPI states need discovered cpuidle states, and
IPC needs the cycles/instructions pair to succeed. An undiscovered uncore UID,
power meter slot, or temperature slot is hidden. `-P` hides IPC availability;
`-H` can hide any
selected field or group.

Selection is declarative and order-independent. Every `-s`/`--show` token
contributes to one union; repeated `-s` options may be merged in any order.
`-H`/`--hide` always subtracts from the final selection, regardless of its
position. There is no first-`-s` reset, no restore of a hidden field by a later
`-a`/`-s`, and no order-sensitive `-H all` recovery. `-a`/`--all` and `-s all`
select all registered fields plus package and CPU rows;
`--with-cpu` adds the common CPU fields/rows; `-S` keeps summary-only fields and
suppresses CPU/package rows.

| Invocation | SUM | CPU rows | Package rows | Columns |
|---|---|---|---|---|
| Default | common SUM (37 static; about 21 + discovered temperature sensors at runtime) | no | no | common SUM |
| `-S`, `--summary` | common SUM (37 static; about 21 + discovered temperature sensors at runtime) | no | no | common SUM |
| `--with-cpu` (no explicit `-s`) | common SUM | common CPU | no | 37 common SUM + 18 common CPU |
| `--with-cpu` with explicit `-s` | selected summary fields | yes | selection | selected fields + 18 common CPU; no common SUM added; package rows follow selection |
| `-s cpu` | none | common CPU | no | 18 common CPU only |
| `-a`, `--all`, `-s all` | all summary fields | yes | all 6 | all 80 registered fields; raw PMU still explicit |
| `-S -a`, `-S --all`, `-S -s all` | all summary fields | no | no | all 45 summary fields |
| Explicit `-s ...` | requested | requested groups/fields | requested | union of requested fields; common defaults not added |
| `-p` / `-I` with no explicit `-s` | common SUM + PMU/IPC | common CPU | no | common SUM/CPU + requested PMU/IPC |
| `-p` / `-I` with explicit `-s` | selected + PMU/IPC | requested/PMU rows | requested | selected fields + requested PMU/IPC |

Groups that select CPU rows are `cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, and `ipc`; selecting one enables CPU
rows unless `-S` suppresses rows or `-H` removes them. `cpu` is the CPU-only
common shortcut (18 common CPU fields, no SUM), so `-S -s cpu` has no summary
field and fails startup. `freq` selects current frequency and all
`Uncore00`–`Uncore03` UID fields; the summary-only `uncore` group (aliases
`uncore` and `uncore_freq`) selects the four UID fields, and `-s uncore00`
selects one; `freq-config` selects Min/Max/Governor/Boost; `idle` selects LPI
residency, Busy/Idle/IOWait, and the summary Totl/Any busy bounds;
`idle-usage` selects per-CPU state-entry rates; `sysstat`/`irq` selects summary
CtxSw/IRQs/SoftIRQs plus CPU IRQ rows; `ipc` selects summary and CPU IPC fields
using the cycles/instructions pair; `pmu` selects raw PMU columns (default
`cycles,instructions` unless `-p` gives a custom list); `core`/`numa` select CPU
identity fields. `power`, `temp`, and `uncore` are summary-only
groups; `power` selects all discovered `power00`–`power05` fields, and `temp`
selects all 16 `temp0`–`temp15` fields (absent slots stay hidden).
`pkg`/`package` selects package rows only; `-s pkg` without any summary field is
package-only output. `uncore_freq` is a group alias, not a field ID.

`--with-cpu` is a long-only option (no short form) and is not the full view.
With no explicit `-s`, it adds the 18 common CPU fields and CPU rows to the
common SUM view, with no package rows. With an explicit `-s`, it adds only those
common CPU fields/rows to the selected fields; it does not add the common SUM
fields, and package rows follow the selected fields. `-S --with-cpu` therefore
equals the common SUM view, `-S -s freq --with-cpu` emits summary `Freq`, and
`-s cpu --with-cpu` is the same CPU-only
shortcut as `-s cpu`.

`-a` and `--all` are the same full view as `-s all`: all 80 registered fields
plus package and CPU rows. Raw PMU counters are not part of the full view; use
`-p`/`-I` or explicit `-s pmu`. `-a`/`--all`/`-s all` can be narrowed with `-H`,
for example `-a -H cpu`, `-a -H pkg`, or `-a -H uncore`. `-a` is not an alias
for `--with-cpu`, and `--all` is valid; `--export` and `-O` are not accepted.
MemBW was removed: `-s membw`, `-s mem`, `-s mem_bw`, `-H membw`, and
`-s all,membw` are unknown items, and no memory-bandwidth field is registered.
For example, `-s membw` reports `Error: unknown column group/field 'membw'` and
points to `armstat --list`.
It used a non-mainline, vendor-BSP-specific `/sys/class/memory/mem*/mem_bytes_read`
source (read-only and unsuitable for multi-instance `unique`), and mainline
DDRC/CMN PMU alternatives are not implemented.

Package fields are `pkg_id` (`Pkg`), `pkg_freq_mhz`, `pkg_busy_percent`,
`pkg_idle_percent`, `pkg_iowait_percent`, and `pkg_cpu_count` (`CPUs`), in that
order; all are uncommon and non-default. Request package rows with `-s pkg`,
`-s package`, an exact package field, or `-a`/`--all`/`-s all`; the rows group
selected CPUs by physical package ID.

`-S` emits only summary-scope fields and suppresses CPU/package rows. With no
explicit selection, `-S` is the common SUM view. `-S -a`, `-S --all`, and
`-S -s all` emit all 45 summary fields. `-S -s freq`, `-S -s idle`,
`-S -s ipc`, `-S -s sysstat`, and `-S -s all` emit only their summary fields. A
selection with no summary field under `-S` (for example `-S -s cpu`,
`-S -s cpu_irq`, or `-S -s pkg`) fails startup validation.

`-H` always subtracts. `-H cpu` removes CPU rows and all CPU-scope fields;
summary and package rows may remain. `-H pkg` removes package rows, all
package-scope fields, and the CPU `Pkg` field. `-H pmu` hides raw PMU columns
while preserving selected IPC fields. `-H ipc` hides IPC fields while preserving
requested raw PMU columns. `-H uncore` hides
`uncore00`–`uncore03`; `-H power` hides all power meter fields; `-H freq` hides
`Freq` and all four UID fields. `-H all`
clears every field and raw PMU column. `-H` is applied after every
`-s`/`-a`/`--with-cpu`/`-I`/`-p`; `-a -H freq` and `-H freq -a` both hide
`Freq` and the uncore UID fields, `-a -H uncore` keeps `Freq` but hides all four
UID fields, `-a -H power` keeps `Freq` but hides all power meter fields, and
`-a -H cpu` keeps summary/package rows without CPU rows or CPU
fields. `-H all` combined with any
other option still selects nothing: normal sampling fails with
`runtime.no_output_columns` (structurally empty selections during argument
resolution; selections that can become empty only after platform discovery,
such as `-s temp` without sensors, `-s uncore` without an uncore source, or
`-s power`/`-s power00` without a power meter, fail the same startup check after
discovery). `--list`, `--probe`, and `-D`
ignore view selection and are not subject to this empty-selection error.

`-p` appends requested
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
`uncore` is a summary-only group whose `uncore_freq` alias selects all four UID
fields; `uncore_freq` is not a field ID, so exact-field resolution never
matches it. `power` is a summary-only group selecting all `power00`–`power05`
fields; `-s power00` selects one and `-H power` hides all. `energy` is neither a
group nor a field, so `-s energy`/`-H energy` are unknown items, and
`-J`/`--joules` are unrecognized options.

Unknown tokens fail at startup and point to `armstat --list`. If a selection
produces no data columns or PMU columns, startup fails with
`runtime.no_output_columns` and Next hints for `--list`, `--probe`, and `-S`/
summary fields; this includes CPU-row-only selections under `-S`, package-only
selections under `-S`, and all-hide views. Visible columns with unavailable
sample values remain valid selections. Empty-selection validation has two
layers: structurally empty selections (for example `-H all`, `-S -s cpu`,
`-S -s cpu_irq`, `-S -s pkg`, `-s pmu -H pmu`, `-s ipc -H ipc`) fail during
argument resolution; selections whose only fields may disappear after platform
discovery (for example `-s temp` or `-S -s temp` on a sensorless platform,
`-s uncore` without an uncore source, or `-s power`/`-s power00` without a power meter)
pass parsing and fail the same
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
equivalent. Thus `--summary`/`--Summary`, `--dump`/`--Dump`,
`--num-iterations`/`--num_iterations`,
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
`--with-cpu`, `-H all`, narrow-terminal guidance, `-s uncore`/`-s uncore_freq`/
`-s uncore00`, `-s power`/`-s power00`, command/probe/list/bundle/diagnostics
rules), and the
column-group list (including `uncore` and its `uncore_freq` alias, and `power`).
It
documents short-option case
sensitivity and long-option variants. `--list` text marks common fields with a
leading `*`, prints the legend `* marks default/common fields (same as JSON
"common": true).`, and its footer states that `-a`/`--all` and `-s all` select
all registered fields and package rows, raw PMU stays explicit (`-p`/`-I` or
`-s pmu`), and `--cpu` accepts IDs/ranges or `core`/`package`.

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
`Uncore00[MHz]`...`Uncore03[MHz]` (each when its UID is discovered), `Busy%`,
`IPC[insn/cyc]`, discovered power labels (`power1`...`power6`, or the hwmon
`power1_label` values), discovered temperature labels (falling back to
`temp1`–`temp16` by slot), and
`LPI-0`...`LPI-N`. With `--with-cpu`, text uses interval blocks: a
SUM section with that common order, then a CPU section whose `CPU` row key is
followed by `Pkg`, `Core`, `Node`, `Freq`, `Min`, `Max`, `Governor`, `Boost`,
`Busy%`, `IPC`, and discovered `LPI-0`...`LPI-N` in that order. `-a`/`--all`/
`-s all` add the Pkg section and all remaining summary/CPU fields in registry
order, including `Idle%`, `IOWait%`, `TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%`,
`CtxSw`/`IRQs`/`SoftIRQs`, CPU LPI usage/Idle%/IOWait%, and
`IRQ` at the end of the CPU columns. `-p`/`-I` append raw PMU headers after
selected base fields. Selection and width rules below apply to all of these
views.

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
states and the maximum discovered sensors, the default SUM table is very wide;
each discovered temperature sensor adds a column (up to 16), each discovered
power meter adds a column (up to six), and each exposed uncore UID adds a column
(up to four). `--with-cpu` and `-s cpu` CPU rows are also wide,
and `-a`/`--all`/`-s all` (all 80 fields plus package rows) are substantially
wider. The reliable narrow recipe is `-S -s summary_freq_mhz,busy_percent`;
`-S -s freq` stays narrow only when few or no uncore UID columns are exposed
(3–4 UIDs can exceed 80 columns). `-S -s freq,idle` is useful when the
platform exposes few LPI states; it adds the three summary busy-bound columns and
one column per discovered LPI state, so eight states make it much wider. When interactive TTY
text with automatic headers (not a pipe or redirection, not explicit `-N`, and
not `--quiet-all`) has any emitted table wider than the terminal columns, armstat
emits one stderr message
via `diag_info` recommending `-S -s summary_freq_mhz,busy_percent` (or `-S -s
freq` when few/no uncore UID columns exist) or `-s`/`-H` to choose fewer
columns; help repeats that guidance. With
`--diagnostics=json` it is a single `info` JSON line. The hint does not change
stdout or drop columns, and it is printed at most once per run. Pipes,
redirection, explicit `-N`, and `--quiet-all` do not prompt. `-S -s ...`, exact
field IDs, or `-H` can reduce width further. `-s freq,idle` is not a
summary-only recipe because those groups select CPU rows.

`-D`/`--Dump` is a separate diagnostic text format.
 It collects the backend's
available proc/sysfs sources once without sleeping, ignoring view/field
selection; `-c` still limits CPUs. It includes cumulative procstat/schedstat
and cpuidle counters, CPU configuration, and current
sensors with labelled units. Dump reads schedstat without a source override
and includes up to 16 cpuidle states, beyond the regular eight LPI columns.
Its sensor section prints one `power_meter_%02d_label`,
`power_meter_%02d_source`, and `power_meter_%02d[mW]` group for slots 0–5
(labels/sources absent from the hwmon interface and unreadable values print
`-`), followed by
`Power is normalized from the hwmon source unit to mW.`, then one
`uncore_source_%02d`/`uncore_frequency_%02d[Hz]` pair per UID 0–3, then
`temperature_policy`, and one
`Slot`/`Label`/`Temperature[mC]`/`Source` row per slot from 0 through the
slot span minus one; labels are the discovered sensor labels (`thermal_zoneN`
`type` or `thermal_zoneN` fallback, then hwmon `tempM_label` or `tempM` fallback,
with `#2` duplicate suffixes), `Source` is the sensor path, and absent or
unreadable values print `-`. With no temperature sensors it prints
`temperature[mC]: -`.
It calculates no interval delta, rate, percentage, or derived energy, and opens
no perf events. Its explanatory body remains visible with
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
packages; `-a`/`--all`/`-s all` add `packages` and `cpus` with all 80 registered
fields and package rows; raw PMU columns still require
`-p`/`-I` or `-s pmu`. Explicit selection controls the scopes: `-s pkg` (or
`package`) and exact fields such as `pkg_freq_mhz` request package rows; groups
that select CPU rows (`core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`,
`pmu`, `sysstat`, `ipc`) emit both summary and CPU sections unless `-S` is used. Thus `-s freq,idle`
includes CPU rows, while `-S -s freq,idle` is summary-only; `-s sysstat` emits
summary CtxSw/IRQs/SoftIRQs and CPU `irq`.
CPU package topology remains available for identification and plotting.
Summary temperature fields use keys `temp0`–`temp15` regardless of runtime
text labels; interval JSON/CSV carry only numeric temperature values, while
slot, label, source, and path come from `--probe`/`-D`. CPU rows never include a
temperature field. Uncore UID fields are
summary-only (`uncore00`–`uncore03`) and power meter fields are summary-only
(`power00`–`power05`); CPU rows never include them. Power keys are fixed at
`power00`–`power05` regardless of the runtime hwmon labels.

The registry orders package-scope fields first, then summary common followed by
summary uncommon, then CPU common followed by CPU uncommon. Each `summary`,
`packages[]`, or `cpus[]` object emits its selected fields in that scope's
registry order; identity keys (`package` in packages, `cpu` in CPUs) come
first. Raw PMU columns are appended after selected base
fields. Top-level section order is not a contract; consumers select sections by
key. Default summary keys are `freq`, `uncore00`–`uncore03` (each when its UID
source is available), `busy_percent`, `ipc` (when automatic IPC succeeds),
`power00`–`power05` (each when its power meter is discovered), `temp0`–`temp15`
(each when its sensor slot is discovered), and `lpi0`–`lpi7` (discovered
states), in that order.
`--with-cpu` CPU common keys are `cpu`, `package`, `core`, `node`, `freq`, `min`,
`max`, `governor`, `boost`, `busy_percent`, `ipc`, and `lpi0`–`lpi7` (when
available). Summary `idle_percent`, `iowait_percent`, `total_busy_percent`,
`any_busy_min_percent`, `any_busy_max_percent`, `ctx_switches`, `interrupts`,
`soft_interrupts`, and CPU `lpi*_usage`, `idle_percent`, `iowait_percent`, `irq`
require explicit selection (or `-a`/`--all`/`-s all` for the full fields);
raw PMU requires `-p`/`-I` or `-s pmu`. Power meter fields are common and appear when discovered;
`-s power` selects all of them and `-H power` hides them. In registry order,
`total_busy_percent`, `any_busy_min_percent`, and `any_busy_max_percent` follow
`iowait_percent` and precede `ctx_switches`; CPU `irq` follows `iowait_percent`
at the end of the CPU uncommon fields.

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
empty; Boost uses 0/1. Temperature columns use the same `temp0`–`temp15` and
`temp` keys (numeric values only). Commas, quotes, CR, and LF follow CSV quoting rules.
Use a conforming parser and select rows by identity.

After metadata and identity columns, base columns are grouped summary, package,
then CPU, with each scope's selected fields in registry order. Default CSV has
`Scope` plus common SUM keys (`freq`, `uncore00`–`uncore03` when available,
`busy_percent`, `ipc`, `power00`–`power05` when available, `temp0`–`temp15`
(each discovered slot),
`lpi0`–`lpi7`); `--with-cpu`
uses mixed layout with common summary then common CPU fields (no package fields);
`-a`/`--all`/`-s all` add summary uncommon fields (including busy bounds and
sysstat), all six package-scope fields, and CPU uncommon base columns
(including CPU IRQ). Explicit groups that select CPU rows emit mixed summary/CPU
rows unless `-S` is used; `-s freq,idle` is therefore not summary-only, while
`-s sysstat` emits summary counters and CPU IRQ rows. Raw PMU columns are appended
after selected base fields. Power meter fields use the fixed `power00`–`power05`
keys and appear when discovered; `-s power` selects all and `-H power` hides
them.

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
`nohz_full_cpus`. `busy_source.effective` is the selected policy name
(`procstat` for auto/procstat, `schedstat` for schedstat/task-clock); it is not
proof that `/proc/schedstat` was readable or that per-CPU fallback occurred.
`nohz_full_cpus` is only the count parsed from sysfs; it does not change source
selection. Names cover all discovered states up to 16, using `LPI-N`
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

- `uncore_freq_supported`, optional `uncore_freq_device` and
  `uncore_freq_mhz` (first available UID, lowest UID), `uncore_freq_candidates`,
  `uncore_freq_candidate_N`, and per-UID `uncore_device_<i>_uid`,
  `uncore_device_<i>_device`, `uncore_device_<i>_mhz` for each discovered entry
  (array index `i` 0–3; `_uid` carries the two-digit UID, so a lone UID 01 is
  `uncore_device_0_uid: 01`; `mhz` prints `unavailable` when unreadable); JSON
  `uncore_frequency` has `supported` (true when at least one exposed UID slot
  00–03 has a readable source), `device` (first available UID or null), `mhz` (first available
  UID or null), `candidate_count`, `candidates`, and `devices`, an array of up to four
  `{uid, device, mhz}` objects in ascending UID order, with two-digit `uid`
  strings and nullable `mhz`.
- `package_power_mw` (`unavailable` when no meter is readable; JSON `available`
  is true only when at least one meter `mw` is readable, with `mw: null`
  otherwise), optional `package_power_source` (the first readable meter, lowest
  index), `package_power_candidates`, `package_power_candidate_N`, and per-meter
  `power_meter_<i>_index`, `_label`, `_source`, `_mw` for each discovered meter
  (`i` is the array index 0–count-1 and equals the slot index 0–5; `_mw` prints
  `unavailable` when unreadable); JSON `package_power` has `available`, `mw`,
  `source` (first readable meter, lowest index, not a sum), `candidate_count`,
  `candidates`, and `meters`, an array of up to six `{index, label, source, mw}`
  objects in slot order (`index` 0–5, nullable `mw`). The former
  `package_power_note` ambiguity note is removed because multiple meters are
  normal.

Memory bandwidth is no longer probed: the former `memory_bandwidth` JSON object
and `mem_bw_supported`, `mem_bw_source`, `mem_bw_candidates`,
`mem_bw_candidate_N`, and `mem_bw_note` text keys were removed within probe
schema 2.

Temperature discovery reports `temperature_policy` (always `sensors`),
`temp_sensors` (present sensor count), `per_core_power` (`yes`/`no`), and one
group per present sensor in ascending slot order: `temp_sensor_<i>_slot`,
`_label`, `_source`, `_path`, `_value_mc` (integer or `unavailable`). `_label`
is the discovered label before summary-header sanitization, using the discovery
rules above: thermal `type` or `thermal_zoneN` fallback, then hwmon
`tempM_label` or `tempM` fallback (no `<chip>/` prefix), with `#2` duplicate
suffixes. Index `i` is the enumeration index; slots are dense. JSON `temperature` has `policy`,
`sensor_count`, `per_core_power` (boolean), and `sensors`, an array of
`{slot, label, source, path, value_mc}`; `value_mc` is null when unavailable.
`source` is `thermal_zone` or `hwmon`; `policy` is always `sensors`.
`temp_sensors`/`sensor_count` count present sensors, not the slot span. Probe
schema remains 2, but `temp_cpu_mapping`/`cpu_temp_mapping`, per-sensor
`numa_node`, and non-sensors policy values were removed because labeled
sensors are the only discovery mode; the `memory_bandwidth` object and its
`mem_bw_*` text keys were also removed within probe schema 2 (see
[JSON Schemas and generation](#json-schemas-and-generation) for the migration).
The uncore UID and power meter changes are
additive within probe schema 2: `uncore_frequency.devices` and
`package_power.meters` are added while `supported`, `device`, `mhz`,
`candidate_count`, `candidates`, `available`, `mw`, and `source` are retained.
Interval JSON/CSV contain only numeric temperature values under `temp0`–`temp15`;
slot, label, source, and path are probe metadata (and `-D` prints
slot/label/source rows).

Candidate arrays hold at most 16 entries; counts report the total discovered.
The `devices` array holds at most four entries (one per UID slot), while
`candidates` still holds at most 16. The `meters` array holds at most six entries
(one per power slot), and the temperature sensor list also holds at most 16
entries. Package power no longer emits an ambiguity note because multiple meters are
normal; memory bandwidth is no longer probed or reported. JSON exposes the
counts and candidates.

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
`-N`, `-l`/`--list`, `-D`, command mode, or non-text/json formats; `-P`
conflicts with explicit PMU/IPC requests. Output is written only after platform
discovery succeeds.

`--list` text prints built-in groups, exact fields (with a leading `*` on
common rows, stable ID, scope, type, unit, text label, JSON key, groups), and PMU
events. Its legend states `* marks default/common fields (same as JSON
"common": true).` Its footer states that groups that select CPU rows (`cpu`,
`core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`,
`ipc`) add CPU rows while `-S` suppresses CPU/package rows and keeps summary-only
fields; that `-a`/`--all` and `-s all` select all registered fields and package
rows while raw PMU stays explicit (`-p`/`-I` or `-s pmu`); and
that `--cpu` accepts real CPU IDs/ranges (`0,1,4-7` or `0..3`) or `core`/
`package` for one CPU per core/package. It also documents `-s irq` as the
`sysstat` alias, `-s cpu_irq` for the CPU IRQ field alone, and `pkg`/`package`
for package rows. The built-in group list includes `uncore` with aliases
`uncore` and `uncore_freq`; `uncore00`–`uncore03` rows show
`groups=freq,uncore`. JSON is the authoritative metadata view. JSON emits
`list_schema_version: 2` with:

- `groups`: objects with `name`, `aliases`, `description`, `field_group`
  (string or null), `row_group` (`cpu`, `package`, or `none`), `enables_cpu_rows`,
  `included_in_all`, and `opt_in`. `cpu` is row-only (`field_group: null`,
  `row_group: "cpu"`); `pkg`/`package` is package-scoped; `pmu` has
  `included_in_all: false` and `opt_in: true`; the `all` entry itself has
  `included_in_all: false` and `enables_cpu_rows: false`. `enables_cpu_rows` is
  true for `cpu`, `core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`,
  `pmu`, `sysstat`, and `ipc`; selecting one of those groups enables CPU rows
  unless `-S` keeps summary only. `sysstat` is the summary sysstat group and,
  with its `irq` alias, also enables CPU IRQ rows. `uncore` is a summary-only
  group (`field_group: "uncore"`, `enables_cpu_rows: false`,
  `included_in_all: true`, `opt_in: false`) with aliases `uncore` and
  `uncore_freq`; it selects all four `uncore00`–`uncore03` fields, which carry
  `groups: ["freq", "uncore"]`. `power` is a summary-only group
  (`field_group: "power"`, `enables_cpu_rows: false`, `included_in_all: true`,
  `opt_in: false`) with alias `power`; it selects all `power00`–`power05` fields,
  which carry `groups: ["power"]`. `temp` is a summary-only group
  (`field_group: "temp"`, `enables_cpu_rows: false`, `included_in_all: true`,
  `opt_in: false`) with alias `temp`; it selects all 16 `temp0`–`temp15` fields,
  which carry `groups: ["temp"]`.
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
  package rows; `--with-cpu` adds common CPU fields/rows; `-S`
  suppresses CPU/package rows and keeps summary-only fields; `-H`/`--hide` always
  subtracts (including `-H all`, which leaves no output); raw PMU remains
  explicit via `-p`/`-I` or `-s pmu`; and groups that select CPU rows (`cpu`,
  `core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`,
  `ipc`) add CPU rows. Note 5 covers raw PMU selection via `-p`/`--pmu-events`,
  `-I`/`--ipc`, or explicit `-s pmu`. Note 7 covers `included_in_all`/`opt_in`:
  `pmu` stays opt-in and raw events need `-p`/`-I` or `-s pmu`. Note 8 covers
  the common default: default/`-S` show
  common SUM fields, `--with-cpu` adds common CPU fields, and `-a`/`--all` and
  `-s all` include every registered field and package rows while raw PMU
  remains explicit via `-p`/`-I`.

Fields and notes are emitted in human reading order. There are currently 80
fields (55 common): package 6 (all uncommon; `Pkg`, `Freq`, `Busy%`, `Idle%`,
`IOWait%`, `CPUs`), summary 45 (37 common in the order Freq, Uncore00,
Uncore01, Uncore02, Uncore03, Busy%, IPC, power00–power05, temp0–temp15
(static labels temp1–temp16), LPI-0–7, then 8 uncommon: Idle%, IOWait%,
TotlBusy%, AnyBusyMin%, AnyBusyMax%, CtxSw, IRQs, SoftIRQs), and CPU 29
(18 common in the order Pkg, Core, Node, Freq, Min, Max, Governor, Boost,
Busy%, IPC, LPI-0–7, then 11 uncommon: LPI usage 0–7, Idle%, IOWait%, IRQ).
There are 15 groups, 17 built-in PMU events, and 9 notes.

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
static `temp1`–`temp16` and its power labels are the default `power1`–`power6`; runtime
text headers use discovered labels. The v2 schema is
[armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json).

### Evidence bundles and automation

`armstat --bundle DIR` writes one interval capture plus discovery, version, and
manifest sidecars into a **new** directory. `-a`/`--all`/`-s all` now capture all
80 registered fields plus package and CPU rows; `--with-cpu`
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
fields; `-a`/`--all`/`-s all` capture all 80 registered fields plus package and
CPU rows. `fields.json` records the `common` metadata for the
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
(`pmu.included_in_all=false`/`opt_in=true`), and notes 2/5/7/8 within list v2; the uncore UID change adds
the `uncore` group and replaces `uncore_freq` with `uncore00`–`uncore03`, and
the power change removes the `energy` group and `power_mw`/`energy_joules`
fields and adds the `power` group and `power00`–`power05`, all within list v2.
The temperature change replaces the former `temp_vdie0`–`temp_vdie3` field IDs
with 16 common `temp0`–`temp15` fields and adds the summary-only `temp` group,
also within list v2. The MemBW removal removes the `membw` group and `mem_bw`
field, also within list v2.
The list schema version stays 2; `armstat-list-v2.schema.json`
does not hard-code field IDs or group names, so it remains valid for the new
`uncore`, `power`, and `temp` groups and fields without a structural change or version
bump. The interval schema is regenerated for the
same registry changes (`summary.uncore_freq`, `summary.power_mw`, and
`summary.energy_joules` removed; `summary.uncore00`–`summary.uncore03` and
`summary.power00`–`summary.power05` added), is regenerated again for the
temperature change (`summary.temp0`–`summary.temp3` extended to
`summary.temp0`–`summary.temp15`, adding `summary.temp4`–`summary.temp15`), and
is regenerated for the MemBW removal (`summary.mem_bw` removed); `schema_version`
stays 9. The P1 fields remain additive interval v9 properties
(`summary.total_busy_percent`, `summary.any_busy_min_percent`,
`summary.any_busy_max_percent`, `cpus[].irq`), regenerated earlier without a
version bump. Probe schema 2 is regenerated for the additive
`uncore_frequency.devices` and `package_power.meters` arrays without a version
bump, and for the removal of the `memory_bandwidth` object (see the migration
note below). `--list -f json` reports 80 fields (55 common), 15 groups, 17 PMU
events, and 9 notes.

The MemBW removal is a contract change within the existing version constants.
List v2 no longer contains the `mem_bw` field or `membw` group; the list schema
does not hard-code names, so `list_schema_version` stays 2 and the list schema
is structurally unchanged. Interval v9 no longer defines `summary.mem_bw`; the
schema is regenerated and remains strict, so old exports containing
`summary.mem_bw` fail the updated schema while new exports (which omit it)
remain structurally valid under older v9 copies because all summary fields are
optional. Probe schema 2 no longer defines `memory_bandwidth`; because that
object was required and the schema is strict, old probe JSON containing
`memory_bandwidth` fails the updated schema and new probe JSON fails older
schema copies that require it. Consumers must stop requiring
`memory_bandwidth`, tolerate its absence, and validate against the updated
schema; probe text keys `mem_bw_supported`, `mem_bw_source`,
`mem_bw_candidates`, `mem_bw_candidate_N`, and `mem_bw_note` are removed. The
removed `membw` group and `mem_bw` field are unknown selection items
(`-s membw`, `-s mem`, `-s mem_bw`, `-H membw`, and `-s all,membw`).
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
`show: "all"` for the full view, which includes package rows), `hide`,
`pmu_events`, and `ipc` to change the selection. MCP has no `--with-cpu`
argument; combine `show` groups/fields to construct the desired view. `show`
forwards to `-s`, so groups that select CPU rows (`cpu`, `core`, `numa`, `freq`,
`freq-config`, `idle`, `idle-usage`, `pmu`, `sysstat`,
`ipc`) include CPU rows; MCP has no `-S` switch, so use exact summary
field IDs in `show` (or `hide: "cpu"`) when a summary-only capture is required.
For example, `show: "idle"` includes the summary busy bounds and CPU
Busy/Idle/IOWait/LPI rows, and `show: "sysstat"` includes summary
CtxSw/IRQs/SoftIRQs plus CPU IRQ rows. `show: "uncore"` or `show: "uncore_freq"`
selects all uncore UID fields (summary-only), `show: "uncore00"` selects one,
and `hide: "uncore"` hides all four.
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

Plotting is an optional offline analysis layer: `armstat` collects and exports
data, and the helper scripts turn one or more saved exports into time-series
charts. The helpers do not sample live data and are not a dashboard, report
platform, or field browser. They need Python 3 and matplotlib, for example in an
activated environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install matplotlib
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat-plot summary summary.json --preset freq
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot summary summary.json --y1 freq --y2 power00 --y3 temp0 --y4 ipc --y5 busy_percent
armstat-plot cpu cpus.csv --preset busy --top 8
armstat-plot cpu cpus.csv --preset freq -c 0-3
```

The unified entry point is `armstat-plot` with subcommands `summary` (SUM-scope
exports), `cpu` (CPU-scope exports), and `report` (static HTML report; see HTML
reports below). Inputs are JSON arrays,
NDJSON, or current CSV exports; content detection and projection follow the
export contracts above.
`--recover-tail` discards one truncated final NDJSON record and reports it on
stderr; JSON and CSV reject it. `-l/--list` (alias of
`--list-fields`) and `--list-cpus` (CPU plots) accept one input and print usable
numeric fields or CPUs. As in the armstat CLI, long options ignore case and treat `-` and
`_` as equivalent; short options are case-sensitive, `-o/--out/--output` writes
the image, `-f/--format` chooses `png`/`svg`/`pdf`, and `-?` prints help.
Preset names and choice values are case-insensitive.

### Base layer: one input, overview or explicit selection

The base layer is a plain time-series viewer. With no `--preset` or `--y`,
summary plots the available default overview fields `freq`, available numeric
`uncore00`–`uncore03`, available numeric `power00`–`power05`, available numeric
`temp0`–`temp15`, `ipc`, and `busy_percent` as separate panels (`Summary
Overview`); CPU plots the available
`freq`, `busy_percent`, and `ipc` (`CPU Overview`). Available uncore UID fields
are grouped into the Freq panel in UID order; if `freq` is unavailable but UID
fields are numeric, the panel contains the available UIDs. Available numeric
power slots are grouped into the Power panel in slot order, and available
numeric temperature slots are grouped into the Temp panel in slot order. Missing
overview fields are skipped with a warning on stderr; absent uncore UID fields
do not warn, while a missing Power panel warns `Power` and a missing Temp panel
warns `Temp`. If no overview field is
numeric, the error points to `--preset` or `--y`. Explicit plots do not silently
truncate a large CPU set.

Summary presets are `freq`, `power`, `temp`, `busy`, `ipc`, and `throttle`:

| Preset | Fields | Capture |
|---|---|---|
| `freq` | `freq`, plus available numeric `uncore00`–`uncore03` in UID order | default common `-S` when cpufreq exists; uncore UIDs are included when numeric |
| `power` | every available numeric `power00`–`power05` in slot order; title `Power` | default common `-S` when a power meter exists; at least one numeric power slot is required |
| `temp` | exported numeric `temp0`–`temp15` in slot order | default common `-S` when temperature sensors exist |
| `busy` | `busy_percent` | default common `-S` |
| `ipc` | `ipc` | PMU events, for example `-S -s ipc` or `-p cycles,instructions` |
| `throttle` | available `freq` + `uncore00`–`uncore03` (Freq panel), available numeric `power00`–`power05` (Power panel), available numeric `temp0`–`temp15`, `ipc`, `busy_percent` in that order | default common `-S` plus IPC; single input |

CPU presets are `freq`, `busy`, `ipc`, and `hotspot`:

| Preset | Field | Capture |
|---|---|---|
| `freq`, `busy` | `freq`, `busy_percent` | `--with-cpu` common CPU rows |
| `ipc` | `ipc` | PMU events, for example `-p cycles,instructions --with-cpu` (PMU access) |
| `hotspot` | `busy_percent`, `freq` | `--with-cpu` common CPU rows; top 8 by max Busy% (single input) |

The `freq` preset requires `freq` in the export and appends every numeric
`uncore00`–`uncore03` in UID order (missing or non-numeric UIDs are skipped);
the `Preset captures` help section notes this. It keeps the title `Freq` even
when it expands to multiple uncore UID panels; the title formulas below apply
to explicit `--y` selections. Canonical uncore field names are
`uncore00`–`uncore03` (labels `Uncore00`–`Uncore03`, MHz, case-insensitive).
The legacy names `uncore`, `uncorefreq`, `uncoremhz`, and `uncore_freq` resolve
to `uncore00` for compatibility with older invocations and CSV headers; old CSV
`uncore_freq` headers are canonicalized to `uncore00`. JSON/NDJSON records that
still contain a literal `uncore_freq` field remain selectable with
`--y uncore_freq` (label `UncoreFreq`, MHz), but the `freq` preset does not add
it and short aliases do not fall back to it on old JSON exports. `--list-fields`
lists only numeric fields present in the export. CPU plots treat `uncore*`
fields as summary-only and direct users to `armstat-plot summary` with a
summary export.

Canonical power field names are `power00`–`power05` (summary-only, mW,
case-insensitive); plot labels are `Power1`–`Power6` for the six slots, while a
literal legacy `power` field is labeled `Power`. The legacy names `power`,
`power_mw`, and `power(mw)` resolve to `power00` when present for compatibility
with older invocations, CSV headers, and JSON exports. The `power` preset requires at least
one numeric power slot and appends all available numeric `power00`–`power05` in
slot order (missing or non-numeric slots are skipped); it keeps the title
`Power`. The summary overview and `throttle` group the same slots into the Power
panel, warn `Power` and skip the panel when none are numeric, and otherwise do
not warn about individual missing slots. Comparisons require identical resolved
fields: two inputs with different available power-slot sets fail with a
`resolves to different fields` error rather than intersecting. `energy`,
`joules`, and `energy_joules` are not recognized plot names or aliases.
JSON/NDJSON records that still contain a literal `power` field remain selectable
with `--y power` (label `Power`, mW), but the `power` preset, summary overview,
and `throttle` do not add it, and `power_mw`/`power(mw)` do not fall back to it
on old JSON exports. Legacy CSV `power` columns canonicalize to `power00`, so old
CSV exports work with the new fields.

Canonical temperature field names are `temp0`–`temp15` (summary-only, °C,
case-insensitive); plot labels are `Temp1`–`Temp16`, so `--y temp0` displays
`Temp1`, while a literal legacy `temp` field is labeled `Temp`. The `temp`
preset appends every available numeric `temp0`–`temp15` in slot order (missing
or non-numeric slots are skipped) and keeps the title `Temp`; the summary
overview and `throttle` use the same available slots. Loaders retain the legacy
names `vdie0`–`vdie3`, `vdie0(c)`–`vdie3(c)`, and `temp_vdie0`–`temp_vdie3` as
aliases for `temp0`–`temp3`, and old CSV temperature headers canonicalize to
`temp0`–`temp3`. CPU plots treat temperature as summary-only and point to
`armstat-plot summary --preset temp`; a missing or unknown temperature field
reports summary temperature or the available `temp0`–`temp15` slots rather than
a CPU metric.

Memory bandwidth is not a plot field: the former `MemBW` field, MiB/s unit, and
`mem_bw` label/alias were removed. `--y mem_bw` reports an unknown field, and
legacy CSV `mem_bw` columns are not canonicalized or used by presets/overviews.

`--y FIELD`/`--y1 FIELD` selects the first panel; `--y2 FIELD` through
`--y10 FIELD` add up to nine more (ten panels total). Each field is its own
panel sharing the x axis; panels are never a second y-axis. One to five panels
use a single column; six to ten panels use a 5-row × 2-column grid with the
left column holding `--y1`–`--y5` and the right column holding `--y6`–`--y10`
(ten panels therefore fill five per side). Presets cannot be combined with
`--y`/`--y1`..`--y10`.

Summary titles are `Summary Overview` for the default overview, `Throttle` for
the throttle preset, one field label for one panel (`Freq`), `Freq vs Temp1`
for two panels, and `Summary: Freq, Power1, Temp1` for three or more panels;
comparisons append ` — comparison`. CPU titles are `CPU Overview` for the
default overview, `CPU Freq`, `CPU Busy% vs Freq`, and `CPU: Freq, Busy%, IPC`
for three or more fields; grouped titles append ` by core`/` by node`, and
comparisons append ` — comparison`. CPU titles record an active top selection,
for example `CPU Overview (top 8 of 10 CPUs by max Busy%)` or `CPU Freq (top 8
of 10 CPUs by avg Freq)`; hotspot titles record the selected count and ranking
rule. `--title` overrides them.

The former `power-temp`, `idle-lpi`, `busy-bounds`, and `sysstat` summary
presets and `idle`, `iowait`, and `irq` CPU presets were removed. Use explicit
fields instead, for example `--y power00 --y2 temp0`,
`--y busy_percent --y2 idle_percent`, `--y lpi0`, `--y idle_percent`,
`--y iowait_percent`, `--y irq`, `--y ctx_switches --y2 interrupts`, or
`--y total_busy_percent --y2 any_busy_min_percent` (extend with
`--y3`..`--y10` as needed). Capture hints for missing known fields still point
at the required `-S`/`-s`/`-p` options.

### CPU selection and limits

`-c/--cpu` accepts ascending CPU IDs/ranges (`0-3`, `0..3`, or `0,1,4-7`).
For a single input, standalone case-insensitive `core` or `package` selects the
first CPU in each group from exported topology, exactly like `armstat -c`;
this selects representatives, not aggregated groups. Reversed ranges, empty
items, mixed separators within a range, IDs above 1023, and keywords mixed with
IDs are rejected. Requested IDs absent from the export are skipped with a
warning. Comparisons reject keywords.

`--top N` is a visible main option: it selects N CPUs or groups after
`-c/--cpu` and after grouping. `--rank-by avg|max|last` chooses the ranking
value (`avg` by default, `max` for the hotspot preset and default CPU overview)
and is described under Extensions; it normally requires `--top`, but can also
tune an automatic top-8 selection. `--group-by node|core` aggregates all CPUs
in each group; `--aggregate avg|max|min` defaults to `avg` and requires
`--group-by`. `--group-by` and `--top` are single-input options.

Without `-c/--cpu`, `--top`, or `--group-by`, any CPU plot with more than 8
CPUs automatically selects the top 8: the default overview and hotspot rank by
max of the primary field (the overview prefers Busy% and falls back to the
first available overview field), while other plots rank by avg (or `--rank-by`).
The title records the rule. Use `-c/--cpu`, `--top N`, or `--group-by` to
override; explicit selections and groups are allowed above 8. CPU plots warn on
stderr when the estimated line count exceeds 24 (entities × fields, or × inputs
for comparisons); this is a warning, not a limit.

### Time windows

`--sample-range START:END` is applied first (one-based, inclusive). Then
`--start-time` and `--end-time` filter by closed wall-clock bounds, expressed as
ISO 8601 with an offset or naive local time, or Unix seconds. A whole-second end
bound (integer Unix seconds or ISO without fractional seconds) includes that
entire second; an ISO date-only end bound covers the whole local calendar day,
including DST transitions; fractional-second end bounds remain exact instants.
`--start-time` is always an exact instant. `--sample-range` and wall-clock
bounds are available in both single-input and comparison modes. `--last N`
then keeps only the last N samples of each input's selected window.

### Rendering and labels

Titles are minimal and use human-readable field labels; `--raw-labels` restores
raw machine field IDs (advanced). Axis labels include units (`Freq (MHz)`,
`Busy%`, `Temp1 (degC)`). A panel with one series omits its legend; panels with
multiple series share a combined figure legend. For CPU/group multi-panel plots
the legend lists each CPU or group once (colors identify the entity); panel
y-axis labels identify the fields. Each field family has its own y-axis label
and the panels share the x axis; there are no left/right axis hints and no
in-plot notes. Warnings and skipped-field details go to stderr.

One to five panels are arranged in a single column. Six to ten panels use a
5-row × 2-column grid: the left column holds `--y1`–`--y5`, the right column
holds `--y6`–`--y10`, and unused right-column axes are hidden. The bottom-left
panel and the last active right-column panel carry the x-axis label and tick
labels; ten panels therefore fill five rows on each side.

Series with at most 20 finite points get circle markers so short captures remain
visible. Larger series are downsampled for rendering while preserving extrema and
missing-interval boundaries. Single-sample or zero-span axes get an explicit
range (time ±1 second, sample index ±0.5); comparison ranges cover every input.
Time spans up to five seconds use full date-time labels with seconds
(`YYYY-MM-DD HH:MM:SS`); spans up to ten minutes use `HH:MM:SS`; longer spans
use the adaptive concise formatter.
`--smooth N` applies a rolling average; `-f/--format png|svg|pdf`,
`-o/--out/--output`, `--output-dir`, and `--title` control output.
`--sample-range`, `--start-time`, `--end-time`, `--last`, `-c/--cpu`, `--top`,
`--group-by`, `--aggregate`, `--rank-by`, `--y`/`--y1`..`--y10`,
`-l/--list`/`--list-fields`, and `--list-cpus` are available as described
above.

### Extensions

Extensions are explicit and do not change the base single-input path.

**Comparison.** Passing multiple inputs enables comparison mode. Resolved fields
or presets must match exactly across inputs; there is no `--common-fields`
reconciliation and no in-plot skipped-field note. Summary inputs with no numeric
data for a field are warned and their line is skipped; an error is raised when no
input has data for a requested field. CPU comparisons apply `-c/--cpu` to
each input and overlay the intersection; missing requested IDs are reported per
input, and differing inventories warn which CPUs are not present in every input.
Common CPUs with no data for a requested field in any input are reported and
skipped.
`--label` sets one legend label per input (defaults to file stems, duplicates
numbered). Comparisons require an explicit `--preset` or
`--y`/`--y1`..`--y10`; the default overview is single-input only.

Comparison defaults to elapsed alignment: timestamps become seconds since each
input's first sample (`elapsed time (s)`), and sample-index axes become offsets
(`elapsed samples`). `--align wall` uses absolute time, normalized to the first
input's timezone. Comparison supports at most 4 inputs and 8 common CPUs; larger
sets error with narrowing guidance. Estimated line counts above 24 warn.
`--group-by`, `--top`, `--rank-by` (non-default), the `hotspot` preset, and the
`throttle` preset are single-input only. `--stats` with comparisons prints
per-input statistics rather than a cross-input ranking.

**Statistics (`--stats`).** For summary plots, stdout gets a `stats:` header
with sample count and window, then one line per field: `n`, min, avg, max, p95
(nearest-rank), and the first peak time/value. For CPU plots, the selected CPUs
or groups are ranked by the primary field using `--rank-by` (or the hotspot
default `max`, and the default overview's `max` Busy%), with
min/avg/max/p95/peak per entity; omitted entities are listed as `Not shown`, and
secondary tables follow for the other plotted fields. Group ranking labels
include the aggregate basis when it is not the default (`avg of max
aggregates`). Stats are printed before `wrote <path>`.

**Problem presets.** `--preset throttle` (summary, single input) follows the
summary overview fields and order: available `freq`, available numeric
`power00`–`power05` (Power panel), available numeric `temp0`–`temp15`, `ipc`,
and `busy_percent`;
unavailable fields are skipped with a warning (a missing Power panel warns
`Power`). Its title is `Throttle`. `--preset hotspot` (CPU, single input) draws Busy%+Freq
panels and selects the top 8 CPUs by max Busy% unless `--top` or `-c/--cpu`
narrows or changes the selection; the title records the selected count and
ranking rule, for example `CPU Hotspot (top 8 of 10 CPUs by max)`. `--stats`
ranks hotspot entities by max and lists omitted CPUs.

**Advanced raw labels.** `--raw-labels` restores raw field IDs and colon-style
labels in legends, axes, and field-based titles; it is intended for
machine-oriented workflows.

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

The report is one HTML file with inline CSS and embedded SVG charts. It does
not start a server, load external scripts/stylesheets, or access the network.
`armstat-plot report` reuses the summary/CPU loaders and overview renderers from the
plotting layer; it does not collect live data.

**Inputs.** `INPUT...` may be one summary export, one CPU export, a combined
export containing both, or one evidence bundle directory. One summary export
and one CPU export may be passed together; multiple summary or multiple CPU
exports are rejected because comparison reports are not supported yet. An
evidence bundle is a directory with `manifest.json`; its capture file is read
from `manifest.capture.file` (`capture.json`, `capture.ndjson`, or
`capture.csv`; text captures are rejected). `probe.json`, `version.txt`, and
`fields.json` are read when present; a bundle without `manifest.json` falls back
to a `capture.json`/`capture.ndjson`/`capture.csv` file and reports limited
metadata. `--probe-json FILE` supplies probe metadata for standalone exports
and overrides the bundle probe.

**Options.** `-o/--out/--output FILE` sets the output path (default
`<input>__report.html`, or `<bundle>__report.html` beside the bundle);
`--title` sets the page title; `-c/--cpu` selects CPUs for the CPU section with
the same IDs/ranges and single-input `core`/`package` grammar as `armstat -c`;
`--last N`, `--sample-range`, `--start-time`, `--end-time`, and `--recover-tail`
filter or recover inputs before the report is built; `--smooth N` controls chart
smoothing. Long options ignore case and treat `-`/`_` as equivalent, and `-?`
prints help.

**Contents.** The header shows inputs, capture window, sample counts, schema,
armstat version, and (when a probe or bundle is available) hostname, CPU model,
kernel, topology, and CPU inventory. The Summary section contains key metric
cards (including an Uncore card when UID fields are numeric and one
`Power1 (mW)`...`Power6 (mW)` card per available power field), the Summary
Overview chart (available uncore UIDs share the Freq panel and available power
slots share the Power panel), and a statistics
table with sample count, min, avg, max, p95, peak time, and peak value for every
overview field including each uncore UID and each available power field. The CPU
section contains metric cards, the CPU Overview chart, and a per-CPU table with
CPU/package/core/node identity and avg/max values for the available
`busy_percent`, `freq`, and `ipc` fields plus Busy% peak time. When no `-c/--cpu`
selection is given and more than 8 CPUs have data, the CPU chart shows the top 8
by max of the primary overview field; the table lists all selected CPUs with
data for that field, sorted by max primary value. A `-c/--cpu` selection is
respected for charts and table. Warnings list skipped overview fields, skipped
CPUs, incomplete/interrupted bundle captures, and `--recover-tail` use.
Provenance lists sources, applied options, bundle manifest fields, probe
metadata, and the version report when present.

Charts are downsampled by the plotting renderer for display; statistics tables
use all samples in the selected window. The report does not include per-CPU
heatmaps, topology maps, comparison/delta sections, or interactive controls
yet.

### Out of scope

Package-scope plotting is not provided; package rows remain in exports and may
be handled by future work. New chart types (small multiples beyond stacked
panels, heatmaps, delta charts, box plots) are future research. Plotting helpers
do not add a live web dashboard, live streaming, an MCP plot tool, configurable
report templates beyond the static HTML report, or per-core temperature/power
data.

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

Target hardware remains required for real PMU, idle, power, and temperature
behavior; see [ARM64 target acceptance](#arm64-target-acceptance).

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
| `ARMSTAT_REQUIRE_POWER`, `ARMSTAT_REQUIRE_TEMP` | Power / temperature: probe `package_power.available` true and at least one `meters[].mw` positive / temperature sensors |
| `ARMSTAT_REQUIRE_UNCORE` | Uncore frequency: probe `uncore_frequency.supported` true, `devices` non-empty, and at least one device `mhz` positive |

`ARMSTAT_REQUIRE_MEMBW` was removed together with MemBW; setting it has no
effect.

The target test also checks options, output failures, probe text/JSON schema 2
(identity, topology, idle names, cpufreq, candidates, uncore devices, power
meters, sensors with the label rules above, PMU, and no `memory_bandwidth`
section), raw-dump power meter and temperature rows (no `memory_read[bytes]`),
`temp0`–`temp15` field IDs/keys and the removal of
`temp_vdie0`–`temp_vdie3` from the CLI, absent `cpu.temp`/`cpu_temp_c`,
requested-event probes for
`-p`/`-I`/`-s ipc`, no-perf JSON probe, list text `*` common markers/legend/
footer and list v2 JSON `common` metadata, group metadata
(`enables_cpu_rows`, `included_in_all`, `opt_in`, including `sysstat` and
`uncore` and `power`), field
order, the rewritten `--help`, declarative/order-independent `-s` union and `-H`
subtraction, `-a`/`--all`/`-s all` full views plus package rows,
`--with-cpu` common CPU behavior, `-H all` empty-selection failure, long-option
case/`-`/`_` variants, short-option case sensitivity, concise unknown-option
errors and suggestions, `-c` range spellings (`0-3`/`0..3`) and `core`/`package`
keywords with their errors, `-s ipc` CPU IPC rows without raw PMU columns,
`-s sysstat` summary counters plus CPU IRQ rows, uncore UID fields,
`-s uncore`/`-s uncore_freq`/`-s uncore00`/`-H uncore`/`-H freq` behavior, probe `devices`,
power meter fields and the `power` group metadata with
`-s power`/`-s power00`/`-H power` behavior, the `temp` group metadata with
`-s temp`/`-s temp0`/`-H temp` behavior, probe `meters` and
`ARMSTAT_REQUIRE_POWER` (at least one positive meter `mw`),
`ARMSTAT_REQUIRE_UNCORE` (at least one readable UID frequency), the 80-field
registry and busy-bound/CPU-IRQ semantics, the removed `membw` group/`mem_bw`
field/`memory_bandwidth` probe section and `ARMSTAT_REQUIRE_MEMBW`,
default and `--with-cpu` common field sets/order,
text `groups=`, `-o -` for interval/list/probe without a `-` file, probe under
`-H all`, text/JSON/CSV, timestamps, missing values, resources,
INT/TERM/HUP/QUIT shutdown at `-n 0`, bounded partial captures (JSON/NDJSON/CSV;
fewer than N samples, matching stderr count), preserved inherited SIGHUP ignore,
and overridden INT/TERM/QUIT ignore. It also checks structured
`--diagnostics=json` errors and final results, `--require-complete` interruption
behavior, and a complete `--bundle` directory (capture, probe, fields, version,
and manifest). A soak checks Busy/Idle and required capabilities' valid-sample
ratio (default at least 95%); the summary soak uses `-S -a`, which now selects all
summary fields (including sysstat, power meters, and busy bounds), equivalent to
`-S -s all`.
Tune `ARMSTAT_MIN_VALID_PERCENT`, `ARMSTAT_MAX_RSS_KIB`, `ARMSTAT_MAX_OPEN_FDS`,
and `ARMSTAT_MAX_DIAGNOSTIC_LINES` as needed. The summary soak computes its FD
ceiling independently of observed usage:

```text
max(256, inherited FDs + 64 + 2 * representable present CPUs
         + existing per-CPU cpuinfo_cur_freq paths
         + existing per-CPU state0..7/time paths
         + exposed uncore UID cur_freq paths
         + exposed power meter power1_average paths)
```

The event pair reserves two perf descriptors per CPU even if perf is unavailable;
shared cpufreq policies still need one current-frequency descriptor per CPU, and
summary LPI reads retain `time` descriptors without `usage`. The 64 extra slots
cover procfs, temperature sensors (up to 16), and temporary
reads; exposed uncore UID `cur_freq` paths are counted in the ceiling (one per
discovered UID, at most four), and each exposed power meter's
`power1_average` path is counted in the ceiling (one per discovered meter, at
most six). Labeled temperature discovery (`thermal_zoneN/temp`, then
`hwmon tempM_input`, up to 16) is covered by that reserve, not the ceiling.
`target_resources.py` additionally budgets `/proc/interrupts` (proc count 3);
the automatic FD ceiling formula itself is unchanged by that addition (the
uncore UID and power meter paths above are included in it).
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
physical PMU, idle, power, or temperature behavior.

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
