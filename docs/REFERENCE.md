<!-- SPDX-License-Identifier: GPL-2.0 -->
# armstat Reference

<p align="center">
  <a href="../README.md">README</a> | <a href="REFERENCE.zh-CN.md">简体中文</a>
</p>

This reference covers implementation, metric formulas, integration, and
validation. The [README](../README.md) covers normal use;
`man armstat` lists command-line options after installation.

## Repository layout and architecture

| Directory | Responsibility |
|---|---|
| `src/app/` | CLI, startup, sampling loop, signals, output lifecycle, command groups |
| `src/core/` | Collector snapshots, sample caches, aggregation, CPU inventory, deadlines |
| `src/platform/` | Linux/ARM procfs, sysfs, hwmon, cpufreq/cpuidle, power, PMU backends |
| `src/output/` | Field registry, owned interval records, text/JSON/CSV/NDJSON serializers |
| `scripts/` | Export loaders and plotting helpers |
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
| Startup, sampling loop, signals | `src/app/armstat.c` (phased init helpers and `run_loop` helpers); shared interval timing in the same file |
| CLI options, help, column groups | `src/app/armstat_cli.c` (`long_options`, `column_groups[]`, parser/validators, help); option summary in `man/armstat.8` |
| Field registry and values | `src/output/columns.c` (`all_fields[]`), `src/output/formatter_values.c` (getters), `src/output/formatter_record.c` (record assembly) |
| Probe report | `src/app/probe.h` (report struct), `src/app/probe.c` (collectors and `probe_fields[]`); text and JSON share the field table |
| Serializers and schemas | `src/output/formatter_{text,json,csv,raw}.c`, `formatter_machine.c`, `formatter_section.c`; schema version in `scripts/plot_core.py` and loaders in `scripts/armstat_loader.py` |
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
| `LPI-N`, `LPI-N_usage` | CPU `cpuidle/stateN/time`, `usage` | `Δtime_us / T_us * 100`; `Δusage / T_s` |
| `Power` | Unique `power_meter/power1_average` sensor | Mean of endpoint power samples in mW; summary scope |
| `Energy` | Derived from power | `Power_mW * T_s / 1000` → interval J |
| `temp_vdie0` ... `temp_vdie3` | Temperature policy below | Summary slots 0–3; m°C / 1000 → °C |
| `MemBW` | Unique `/sys/class/memory/mem*/mem_bytes_read` | `Δbytes / T_s / 1024²` → MiB/s |
| `CtxSw`, `IRQs`, `SoftIRQs` | `/proc/stat` ctxt, intr, softirq | `Δ` → count/interval |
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

### PMU

PMU collection is independent of raw counter display. Default, `-S`, `-a`,
`-s all`, and the `-s cpu` shortcut attempt IPC using `cycles,instructions`
without adding raw counter columns or CPU rows. This needs 2N perf descriptors
for N selected CPUs. If any CPU group fails startup, all automatic counters
are closed and IPC is hidden; only `-d` reports the failure. `-H ipc` suppresses
automatic collection. Other whitelists collect IPC only when selected.
`-P`/`--no-perf` prevents PMU initialization and skips perf probing in
`--probe`. Explicit PMU/IPC requests conflict with it regardless of option order;
Busy/Idle source rules remain unchanged.

Explicit `-I`, `-p`, or IPC field/group requests retain diagnostics and
unavailable columns. `-I` displays raw counts and IPC; an IPC selection alone
does not display raw counts. Custom `-p` lists suppress automatic IPC unless
it is explicitly requested, in which case cycles/instructions are added.
After automatic startup succeeds, subsequent invalid reads leave IPC visible
as unavailable, so PMU validity changes alone do not alter CSV columns.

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

Event lists allow at most 16 unique names. Raw configs require `0x`/`0X` plus
hexadecimal digits within 64 bits, without signs or whitespace. `mem-read` and
`mem-write` are retired load/store counts, not bytes; optional cache events
depend on the CPU. See `--list` for the catalog. Explicitly requested events
denied by perf remain visible as unavailable. FD use grows with CPUs/events;
initialization attempts to raise soft `RLIMIT_NOFILE` within the hard limit.
Explicit requests warn if the budget remains insufficient; automatic IPC falls
back silently except in debug mode.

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

JSON/NDJSON/CSV and bundled plot loaders use **schema version 9**. Version 8's LPI
fields were residual-adjusted; do not interpret them as independent state
statistics or mix those captures with version 9. `--list` is generated from
the serializer's field registry; `--list -f json` emits
`list_schema_version: 1`. The separate probe contract is
`probe_schema_version: 2`; `--probe` emits text by default and a JSON object
with `-f json`. Probe PMU checks are open-only; see the probe and list
contracts below.

### Column selection

Default output is SUM; `-a` adds CPU live metrics and Pkg/Core/Node topology,
without package aggregate rows, frequency configuration, or LPI usage.
`-s all` adds those omitted groups. Built-in views include available IPC; raw PMU
counts always require explicit requests. `MemBW` requires explicit `-s membw`
(or `mem`) or `-s mem_bw`, alone or combined with other selections; default,
`-S`, `-a`, and `-s all` do not enable it.

`freq` selects current frequency/UncoreFreq, `freq-config` selects
Min/Max/Governor/Boost, `idle` selects residency and Busy/Idle/IOWait, and
`idle-usage` selects per-CPU state-entry rates. `temp` selects summary
temperature slots; stable IDs `temp_vdie0`–`temp_vdie3` (JSON aliases
`temp0`–`temp3`) are the reliable selectors. Runtime text headers use discovered
sensor labels while JSON/CSV keys stay `temp0`–`temp3`; `--list` is static
metadata and reports the default `TempN` labels. Temperatures are summary-only;
there is no per-CPU or per-core temperature field in the registry or exports.

Groups match without case and take precedence over exact stable IDs, which take
precedence over text/JSON aliases. Shared aliases select fields without expanding
row scopes. Stable CPU field IDs and the `cpu`, `core`, `numa`, `freq-config`,
and `idle-usage` groups enable CPU rows. Package field IDs and `pkg`/`package`
enable package rows. CPU-only aliases such as `Min`, `Governor`, and `lpi0_usage`
also enable CPU rows.

`-s cpu` alone supplies common CPU live metrics without SUM and preserves
explicit hide exclusions; combined selections use the requested fields and
scopes. Independent PMU/IPC/energy requests retain their required SUM output.
CPU filtering retains the selected-CPU SUM alongside expanded CPU rows; the
`-s cpu` shortcut stays CPU-only, and package rows follow selection. Global
counters and platform sensors keep their own scope. The first `-s` replaces
earlier views: `-a -s cpu` selects the CPU shortcut; `-s cpu -a` selects the
expanded live view. Repeated `-s` extends the whitelist, including the full
`-s all` selection, without restoring unrelated groups hidden by `-H`, including
explicitly requested PMU, IPC, or energy fields; explicitly selecting a hidden
group or field restores it. Unknown tokens fail at startup and point to
`armstat --list`. If discovery leaves only CPU row IDs and no data columns,
startup fails and prints Next hints for `--list`, `--probe`, and `-S`/summary
fields. Visible columns with unavailable sample values remain valid selections.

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

`-D`/`--Dump` is a separate diagnostic text format. It collects the backend's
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
quiet options; `-N` has no effect. Dump conflicts with explicit `-i`/`-n`,
a command, `--probe`, `-l`, non-text formats, and explicit PMU/IPC requests.
Use `-n 1` for a single measured interval.

### JSON

The top-level array contains one object per interval, with metadata and selected
`summary`, `packages`, and `cpus` sections. Packages use `package` identity;
CPUs use real Linux `cpu` IDs. Default mode and `-S` emit only summary; `-a`
adds CPU output, and `-s all` also adds packages. Explicit selection controls
the scopes: `-s pkg` (or `package`) and exact fields such as `pkg_freq_mhz`
request package rows.
CPU package topology remains available for identification and plotting.
Summary temperature fields use keys `temp0`–`temp3` regardless of runtime
text labels; CPU rows never include a temperature field.

Missing numbers/strings and non-finite values are `null`; available Boost is
boolean. Strings are JSON-escaped. The array is finalized on orderly exit;
abrupt termination can leave an incomplete document.

### NDJSON

`-f ndjson` uses the same interval objects and schema as JSON, with one complete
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

### Probe and list contracts

`--probe` and `--list` are discovery commands. Both write text by default,
accept `-f json` for a single JSON document, and honor `-o`/`--out`. `--list`
is static metadata; `--probe` reads the current platform. Neither changes the
interval export schema.
Both honor `-o -` to write to stdout. Text `--list` field rows end with a
`groups=` column containing comma-separated group names (or `-`); JSON fields
carry the same names in a `groups` array.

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
selected CPUs, `-B` sets the Busy/Idle hint, `-d` is accepted, and `-o` writes
the report. `-s`/`-H` do not restrict discovery (explicit PMU/IPC requests may
still add requested-event probing). `--probe` cannot be combined with `-i`,
`-n`, `-N`, `-J`, `-l`/`--list`, `-D`, command mode, or non-text/json formats;
`-P` conflicts with explicit PMU/IPC requests. Output is written only after
platform discovery succeeds.

`--list` text prints built-in groups, exact fields (stable ID, scope, type,
unit, text label, JSON key), and PMU events. JSON emits
`list_schema_version: 1`, `groups` (names and aliases), `fields` (each with
`id`, `scope`, `type`, `unit` or null, `label`, `json_key`, and `groups`), and
`pmu_events`. It reads the field registry and does not initialize collection or
probe the platform. Measurement/view options are accepted without changing the
listing; malformed values and invalid combinations are still rejected. `--list`
accepts only text/json formats and honors `-o`; it conflicts with `--probe`,
`-D`, command mode, and non-text/json formats.
Because `--list` is static, its temperature labels are the default `TempN`
labels; runtime text headers use discovered sensor labels.

### Evidence bundles and automation

A portable evidence bundle keeps discovery metadata beside the capture:

```bash
armstat --probe -f json -o probe.json
armstat --list -f json -o fields.json
armstat -v > armstat-version.txt
armstat -a -f ndjson -o capture.ndjson -i 1 -n 300
```

Run discovery and capture with the same permissions. `probe.json`
(`probe_schema_version: 2`) records identity, topology, candidate sources,
cpufreq availability, temperature policy and sensor list, and open-only PMU
results; `fields.json` (`list_schema_version: 1`) records the static registry.
They are sidecars: the capture remains `schema_version=9`, and plot loaders read
only the capture. Probe does not prove scheduling or per-CPU availability; the
capture does. When the capture requests events, use the same explicit PMU/IPC
selection (`-p`, `-I`, or `-s ipc`) with `--probe` so the sidecar records the
requested-group open result. For automation, use bounded `-n N`, `-o FILE`, and
JSON/NDJSON; `-n 0` is unlimited. In command mode use `-o` with machine formats.
Probe/list files describe one moment and are not embedded; keep them beside the
capture and record the command line or selection used. A bounded capture
interrupted by a signal exits 0 but reports the completed count on stderr.


## Scope and boundaries

armstat is an interval sampler for ARM64 Linux servers. It reports Linux
sysfs/procfs/hwmon/perf sources and does not replace cpupower (frequency/governor
policy management), lm-sensors (full sensor discovery/configuration), or perf
(arbitrary tracing/call stacks). It is not a daemon, remote collector,
time-series database, or web dashboard, and provides no per-core power or
temperature. Plotting helpers operate offline on saved captures.

Evidence bundles are ordinary files beside a capture. `--probe`/`--list` are
point-in-time discovery sidecars, not embedded capture metadata; the interval
schema stays 9. Open-only PMU results and static list output do not prove
scheduling, per-CPU availability, or hardware behavior; confirm those in the
capture and on the target server. VM/container runs and host structural checks
validate contracts and portability only.


## Plotting exports

Plotting needs Python 3 and matplotlib, for example in an activated environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install matplotlib
armstat -S -a -f json -o summary.json -i 1 -n 60
armstat -S -a -f ndjson -o summary.ndjson -i 1
armstat -a -f csv -o cpus.csv -i 1 -n 60
armstat-plot-summary summary.json --y power --y2 temp0
armstat-plot-cpu cpus.csv --preset busy --top 8
armstat-plot-summary before.json after.json --preset freq \
  --label before --label after
armstat-plot-cpu before.csv after.csv --y busy --cpu-filter 0-3 \
  --start-time 2026-03-28T10:40:00+08:00 \
  --end-time 2026-03-28T10:45:00+08:00
```

Source-tree entry points are `python3 scripts/plot_sum.py` and
`python3 scripts/plot_cpu.py`. Both accept one or more inputs and JSON/NDJSON/CSV
mixed exports that contain their required scope. Use their `--help` and input
`--list-fields`.

| Options | Use |
|---|---|
| positional `INPUT...` | One capture for a normal plot; multiple captures to overlay and compare |
| `--label LABEL` | Repeat once per input; defaults to the file stem, with duplicates numbered |
| `--preset`, or `--y` / `--y2` | Choose a metric preset or fields; do not combine them |
| `--sample-range START:END` | One-based sample window; retain only that window |
| `--start-time TIME`, `--end-time TIME` | Closed wall-clock window; ISO 8601 (offset or naive local time) or Unix seconds |
| `--recover-tail` | NDJSON only: discard and report one incomplete final record |
| `--smooth N` | Rolling mean over N samples, preserving current missing samples |
| `--cpu-filter`, `--top`, `--group-by node/core` | Limit CPU lines or group them |
| `--aggregate avg/max/min`, `--rank-by avg/max/last` | CPU group aggregation and top-N ranking |
| `--output`, `--output-dir`, `--format png/svg/pdf` | Output location and image format |

### Multiple captures and wall-clock windows

Multiple positional inputs compare captures. `--label` may be repeated once per
input; without it, labels default to file stems. Duplicate names (including
explicit duplicates) are numbered; empty labels and a label count differing from
the input count are errors.

Summary comparisons resolve the preset or `--y`/`--y2` on every input and require
the resulting fields to match. A preset such as `freq` or `sysstat` can resolve
differently when optional `uncore_freq` or `mem_bw` is present in only one
capture; the error asks for matching exports or explicit fields. CPU comparisons
apply `--cpu-filter` to every input, then overlay the intersection of selected
CPU IDs. An empty intersection is an error. Common CPUs with no primary-field
data in any input are reported and skipped; missing per-input primary or
secondary lines are reported and skipped, and at least one line for each
requested field must remain. `--group-by` and `--top` are rejected for multiple
inputs because grouping and ranking are per capture; compare separately or use
`--cpu-filter` to narrow. `--list-fields` and `--list-cpus` accept one input.

Comparison legends use `label:field` for summaries and `label:cpuN:field` for
CPUs. A single input keeps its existing legend (`field`, `cpuN:field`, or grouped
labels) unless `--label` is supplied, and keeps its automatic output name
(`stem__...`). Comparison names start with `compare__` and include labels, a CPU
selection for CPU plots, and the metric; they are written beside the first input
or under `--output-dir`. An explicit `-o`/`--output` overrides automatic naming.

`--start-time` and `--end-time` filter retained samples by real timestamps for
JSON, NDJSON, and CSV in the loader. Either bound may be omitted; both form a
closed interval. Accepted values are ISO 8601 with an offset, naive ISO 8601 in
the plotting process's local timezone, or Unix seconds; offsets are recommended
across hosts. Bounds compare at nanosecond precision in this order:
`timestamp_ns`, `timestamp`, then `timestamp_iso`. They are exact instants, so a
whole-second end bound excludes a sample later within that second; provide
fractional seconds when intended. `--sample-range` is applied first using each
input's own one-based numbering, then the time window. Missing or unparseable
timestamps on selected samples, an empty result, and a start later than end are
errors; samples lacking timestamps are not reconstructed from sample indices.
Time-window filtering preserves missing-value gaps and recomputes available
numeric fields from retained samples.

For comparisons, time axes are aligned by absolute timestamp and normalized to
the first input's timezone; a mix of real-time and sample-number axes is an
error. If every input falls back to sample numbers, series are overlaid by
sample number. A single input retains the existing fallback and timezone
behavior.

## Build and validation

| Command | Purpose |
|---|---|
| `make`, `make clean` | Release build / clean selected output |
| `make test` | C/CLI/export/loader/streaming tests, optional render, build/install checks |
| `make debug`, `make debug-test` | ASan/UBSan build / complete sanitizer suite |
| `make analyze` | GCC path-sensitive analysis or Clang analyzer |
| `make target-test` | ARM64 Linux runtime and capability checks |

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
writable `O`. Verify actual artifacts as well as command exit status.

The source tree may contain ignored build outputs (root `armstat`, compiled
`tests/test_*` binaries, `.armstat-*`); prefer `make O=...` or run `make clean`
before using a binary from the checkout.

### Host validation matrix

| Environment | Available checks |
|---|---|
| ARM64 Linux | `make test` and `make target-test`; CI runs warnings-as-errors release tests, analyzer, ASan/UBSan, plot rendering, and target acceptance |
| Non-ARM host | Host contract checks via `make O=/tmp/armstat-build test`; target acceptance and NDJSON runtime are skipped or unavailable, render checks skip without matplotlib, and terminal tests require a working PTY |
| Restricted agent sandbox | Use a writable `O=...`; PTY/job-control tests can be environment-sensitive, so confirm failures against a normal terminal or ARM64 CI/target runs |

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
`-p`/`-I`/`-s ipc`, no-perf JSON probe, list JSON/text `groups=`, `-o -` for
interval/list/probe without a `-` file, probe under `-H all`, text/JSON/CSV,
timestamps, missing values, resources, INT/TERM/HUP/QUIT shutdown at `-n 0`,
bounded partial captures (JSON/NDJSON/CSV; fewer than N samples, matching stderr
count), preserved inherited SIGHUP ignore, and overridden INT/TERM/QUIT ignore.
A soak checks Busy/Idle and required capabilities' valid-sample ratio (default
at least 95%).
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

Default `PREFIX` is `/usr`. Installation places the collector and two plot
commands in `bin`, shared plot modules in `share/armstat`, the manual in
`share/man/man8`, and README/reference pairs, `VERSION`, and unmodified `COPYING`
under `share/doc/armstat`.
