<!-- SPDX-License-Identifier: GPL-2.0 -->
# armstat Reference

<p align="center">
  <a href="../README.md">README</a> | <a href="REFERENCE.zh-CN.md">简体中文</a>
</p>

This reference covers implementation, metric formulas, integration, and
validation. The [README](../README.md) covers normal use;
`man armstat` lists command-line options after installation.

## Repository layout

| Directory | Responsibility |
|---|---|
| `src/app/` | CLI and process lifecycle |
| `src/core/` | Collection, aggregation, CPU inventory, sampling deadlines |
| `src/platform/` | Linux/ARM telemetry backends |
| `src/output/` | Field registry, owned records, serializers |
| `scripts/` | Export loaders and plots |
| `tests/` | Regression tests and ARM64 target acceptance |
| `man/`, `docs/` | Installed manual and reference |

Headers are private interfaces beside their implementations; there is no
public C library API.

## Runtime architecture

```text
collect sys_snapshot -> calculate interval_stats -> build interval_record -> serialize
```

| Module | Owned work |
|---|---|
| `app/armstat_cli.c`, `app/armstat.c` | Options, startup, sampling loop, signals, output finalization, cleanup |
| `app/command.c` | Command process groups, launch gate, terminal access, signal forwarding, wait status |
| `core/collector.c` | Raw snapshot orchestration and shared accessors |
| `core/sample_cache.c` | Reusable buffers, cached reads, slow refresh |
| `core/aggregator.c` | Interval deltas, validity, CPU/package aggregation, baseline commit |
| `output/columns.c` | Field descriptors and visibility |
| `output/formatter_record.c`, `formatter_values.c` | Owned record values and typed accessors |
| `output/formatter_text.c`, `formatter_json.c`, `formatter_csv.c` | Serialization; machine helpers in `formatter_machine.c` |

Collection reads raw samples; aggregation derives interval deltas, percentages,
and rates. Serializers consume one self-contained record rather than retaining
pointers into mutable snapshot data.
Raw diagnostics use `output/formatter_raw.c` directly after one snapshot,
bypassing interval aggregation and the selected display fields.

The first snapshot establishes a baseline. Later samples use monotonic deadlines
anchored to it; collection/output time reduces the next wait. Fully missed
deadlines are skipped, and formulas always use measured `interval_delta_us`.
With `-d`, each emitted interval reports collection, aggregation, output time
(including record construction and flushing), and skipped deadlines on stderr.
Output remains synchronous; backpressure increases measured intervals.

Command mode (`armstat [options] -- command [args...]`) completes initialization
before launch, then establishes a fresh baseline immediately before releasing
the child to exec. After wait/reap, one completion snapshot yields one interval.
The window includes small collection, launch, and wait overheads.
The child has its own process group; INT/TERM/QUIT are forwarded, and an
inherited SIGHUP ignore is preserved for both armstat and the command
(nohup-style runs); otherwise HUP is forwarded too. Foreground terminal access
and shell stop/continue behavior are preserved. A stop request received during
initialization prevents command launch and reports the interruption instead of
forking the command.
Initialization failure prevents execution. CPU hotplug that resets the window,
collection failure, or output failure returns 1 without claiming a valid sample.
Successful measurement/output preserves the child status, including nonzero
exits: not found 127, other exec failures 126, signal termination 128+signal.
Statistics still describe selected CPU/platform activity, not per-process work.

Interval mode handles INT, TERM, HUP, and QUIT itself. Handlers are installed
before collector setup so a stop request during baseline preparation still
finalizes output. INT, TERM, and QUIT are installed even when inherited as
SIG_IGN, such as non-interactive background jobs; an inherited HUP ignore is
preserved for nohup-style runs. Partial-capture behavior is described under
output lifecycle.

### CPU identity

`cpu_id` is the real Linux ID used in paths and output. `tracked_idx` is the
dense index into the selected online set. `cpu_inventory.c` owns present,
online, and selected membership; use `for_each_tracked_cpu` for traversal.
ID and tracked-index lookups and filter membership take constant time. Package
aggregation runs only when package rows can be emitted.
`--cpu` filters collection and CPU-derived aggregates, while global counters
and platform sensors keep their own scope. IDs `0..1023` are representable;
larger inventories are reported as truncated.

Hotplug checks the compact online mask, avoiding directory scans until a change
or read failure; full scans use two observations to debounce changes. A rebuild
resets CPU-dependent caches, topology, PMU, and aggregation. The rebuild sample
is a new baseline; clocks are recaptured after it so rebuild time is excluded
from the next measurement.

### Sampling layers

| Layer | Data |
|---|---|
| Startup/rebuild | CPU membership, topology, sensors, idle-state names, PMU metadata |
| Slow refresh | Frequency limits, governor, boost, cpuidle disable flags |
| Per interval | Selected frequency, Busy/Idle, LPI, power, temperature, bandwidth, PMU inputs |

Slow data starts with a full refresh, then advances a rolling CPU cursor after
the fast snapshot. Credits accumulate at `selected_cpus / 5s`, permitting zero
refreshes in a short interval. Verified shared cpufreq policy directories share
Min/Max/Governor reads and cached values; current frequency remains per CPU.
Each sweep rechecks policy identities, including replacements without CPU hotplug.
Frequency configuration and cpuidle disable refreshes share a measured time
budget: 1% of the interval, bounded to 50 us–2 ms. An estimate of unit cost
avoids starting work unlikely to fit, retaining unused credits for later samples.
A single backend read cannot be interrupted and may exceed this budget.
The five-second sweep is a target, not a guaranteed freshness bound.

Failed configuration reads invalidate the affected values. Cached values also
expire after `max(2 × target sweep, 2 × sample interval)` without a successful
refresh. Since refresh follows the fast snapshot, updated or failed reads
usually appear in the next sample; age is checked while copying each snapshot.
`-d` describes the cache after refresh and reports units, work/budget time,
the last completed sweep duration, maximum configuration age, and
stale/unavailable CPU counts. Runtime disable changes take effect as the cursor advances.

Reads follow selected fields and scopes. `/proc/stat` is parsed once when
Busy/Idle/IOWait or system counters need it; LPI-only output does not need it.
cpuidle reads only selected states and counter families: residency does not
require usage, and usage alone does not require time. With no LPI demand,
collection skips cpuidle initialization and its availability warnings;
`--probe` discovers capabilities independently of `-s`/`-H`. Cached cpufreq/cpuidle
FDs and a cached procstat stream reduce repeated opens and parsing. Frequency
reads distinguish current frequency, uncore, and each selected configuration
field. Counter FD budgets account for the open PMU/inherited descriptors and
leave 64 runtime slots; excess counters use temporary descriptors. Missing or
denied counter paths retry with a 250 ms to 5 s backoff and reset on CPU rebuild.
Schedstat is attempted once per sample even when unavailable. Output
likewise skips CPU/package record construction when those scopes cannot emit.
A best-effort nice-value reduction before sampling is nonfatal if denied.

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

Temperature discovery is controlled by `ARMSTAT_TEMP_POLICY`. The default is
`sensors` (`auto` is an alias); it is independent of NUMA topology. It scans
`/sys/class/thermal/thermal_zoneN/temp` in numeric zone order, using the
trimmed `type` file as the label and falling back to `thermal_zoneN`. It then
scans `/sys/class/hwmon/hwmonN/tempM_input` in numeric hwmon and channel order;
the label is `<chip>/<sensor>`, where `<chip>` comes from the hwmon `name` file
(fallback `hwmonN`) and `<sensor>` comes from `tempM_label` (fallback `tempM`).
Up to 16 present sensors fill slots 0 through 15 in that order. Duplicate labels receive
`#2`, `#3`, and so on. Negative temperatures are preserved. Default discovery
does not assign sensors to CPUs; temperatures are reported only in summary
sensor slots and CPU rows never carry a temperature column.

`ARMSTAT_TEMP_POLICY=thermal-zone-index` is a legacy compatibility mode. It
considers only `thermal_zoneN/temp` where `/sys/devices/system/node/nodeN`
exists, assigns slot and `numa_node` N, and ignores hwmon sensors. Labels come
from `type`, falling back to `TempN`. Slots remain sparse when NUMA nodes are
sparse and each slot reports its NUMA index as `numa_node`. This policy does
not assign temperatures to CPUs.

`none` and `disabled` disable temperature discovery; `disabled` reports policy
`none`. Unknown values fail startup with an error listing `sensors`, `auto`,
`thermal-zone-index`, `none`, and `disabled`. The summary fields
`temp_vdie0`–`temp_vdie3` (JSON/CSV `temp0`–`temp3`) map to slots 0–3, so at
most the first four discovered sensors appear in default dense mode; legacy
sparse mode exposes only present slots in that range. Text headers use the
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
`-s all` adds those omitted groups. These built-in views include available IPC;
raw PMU counts always require explicit requests.
`MemBW` requires explicit `-s membw` (or `mem`) or `-s mem_bw`; these can be
combined with other selections, such as `-s all,membw`. Default, `-S`, `-a`,
and `-s all` do not enable it.
`freq` selects current frequency/UncoreFreq, `freq-config` selects
Min/Max/Governor/Boost, `idle` selects residency and Busy/Idle/IOWait, and
`idle-usage` selects per-CPU state-entry rates.
`temp` selects summary temperature slots; stable IDs `temp_vdie0`–`temp_vdie3`
(JSON aliases `temp0`–`temp3`) are the reliable selectors. Runtime text headers
use the discovered sensor labels, while JSON/CSV keys stay `temp0`–`temp3`.
`--list` is static metadata and reports the default `TempN` labels.
Temperatures are summary-only; there is no per-CPU or per-core temperature
field in the registry or exports.

Groups match without case and take precedence over exact stable IDs, which
take precedence over text/JSON aliases. Shared aliases select fields without
expanding row scopes. Stable CPU field IDs and the `cpu`, `core`, `numa`,
`freq-config`, and `idle-usage` groups enable CPU rows. Package field IDs and
`pkg`/`package` enable package rows. CPU-only aliases such as `Min`, `Governor`,
and `lpi0_usage` also enable CPU rows.
`-s cpu` alone supplies common CPU live metrics without SUM and preserves
explicit hide exclusions; combined selections use the requested fields and
scopes. Independent PMU/IPC/energy requests retain their required SUM output.
CPU filtering retains the selected-CPU SUM alongside expanded CPU rows;
the `-s cpu` shortcut stays CPU-only, and package rows follow selection.
Global counters and platform sensors keep their own scope.
The first `-s` replaces earlier views: `-a -s cpu` selects
the CPU shortcut; `-s cpu -a` selects the expanded live view.
Repeated `-s` extends the whitelist, including the full `-s all` selection,
without restoring unrelated groups hidden by `-H`, including explicitly
requested PMU, IPC, or energy fields; explicitly selecting a hidden group or
field restores it. Unknown tokens fail at startup and point to
`armstat --list`. If discovery leaves the selected view with only CPU row IDs
and no data columns, startup fails and prints Next hints for `--list`,
`--probe`, and `-S`/summary fields. Visible columns with unavailable sample
values remain valid selections.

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
text labels; CPU `temp` appears only in legacy mapping mode.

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

Temperature discovery reports `temperature_policy`, `temp_sensors` (present
sensor count), `per_core_power`
(`yes`/`no`), and one group per present sensor in ascending slot order:
`temp_sensor_<i>_slot`, `_label`, `_source`, `_path`, `_value_mc` (integer or
`unavailable`), plus `_numa_node` only in legacy mode. `_label` is the
discovered label before summary-header sanitization. Index `i` is the
enumeration index; in legacy mode `_slot` may be sparse. JSON `temperature`
has `policy`, `sensor_count`, `per_core_power` (boolean), and `sensors`, an
array of
`{slot, label, source, path, value_mc, numa_node}`;
`value_mc` and `numa_node` are null when unavailable or not applicable.
`source` is `thermal_zone` or `hwmon`; `policy` is `sensors`,
`thermal-zone-index`, or `none` (`auto` reports `sensors`, `disabled` reports
`none`). `temp_sensors`/`sensor_count` count present sensors, not the slot
span; default slots are dense, legacy slots follow NUMA IDs. Probe schema
remains 2, but `temp_cpu_mapping`/`cpu_temp_mapping` were removed because
temperature is never mapped to CPUs.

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
results; `fields.json`
(`list_schema_version: 1`) records the static field registry. They are
sidecars: the interval capture remains `schema_version=9`, and the bundled plot
loaders read only the capture. Probe does not prove scheduling or per-CPU PMU
availability; the capture does. When the capture requests events, use the same
explicit PMU/IPC selection (`-p`, `-I`, or `-s ipc`) with `--probe` so the
sidecar records the requested-group open result. For automation, use bounded
`-n N`, `-o FILE`, and JSON/NDJSON; `-n 0` is unlimited. In command mode, use
`-o` with machine formats so child stderr cannot mix with statistics.
Probe and list files describe one moment; captures do not embed them, so keep
them with the capture and record the command line or selection used. A bounded
capture interrupted by a signal exits 0 but reports the completed count on
stderr; check that diagnostic or the sample count when completeness matters.

### CLI migration

Canonical aliases are `-n`/`--num_iterations`, `-N`/`--header_iterations`,
`-S`/`--Summary`, `-J`/`--Joules`, `-o`/`--out`, and `-D`/`--Dump`.
Long names are case-sensitive; previous spellings and `-O` are not accepted.
Probe is only `--probe`, and `-P` now disables perf. `-q` keeps the text table;
use `--quiet-all` for the former undecorated text output. `--probe` and
`--list` support text and JSON.

The CLI adopts selected turbostat conventions while retaining native views,
formats, and the one-second interval. `Freq` is a sysfs point sample, not
Avg_MHz/Bzy_MHz; default Busy is software procstat accounting, not hardware C0.
LPI columns remain independent of Idle%. Power is mW and `-J` adds estimated
interval joules alongside it. The README contains the compact migration table.

## Scope and boundaries

armstat is an interval sampler for ARM64 Linux servers. It reports Linux
sysfs/procfs/hwmon/perf sources and does not replace cpupower (frequency and
governor policy management), lm-sensors (full sensor discovery and
configuration), or perf (arbitrary event tracing and call stacks). It is not a
daemon, remote collector, time-series database, or web dashboard, and it does
not provide per-core power or temperature. Plotting helpers operate offline on
saved captures; they do not collect remotely or add interactive monitoring.

Evidence bundles are ordinary files kept beside a capture. `--probe` and
`--list` are point-in-time discovery sidecars, not embedded capture metadata;
the interval export schema stays 9. Probe PMU results are open-only, list output
is static metadata, and neither proves scheduling, per-CPU availability, or
hardware behavior. Confirm those in the capture and on the target server.
VM/container runs and host structural checks validate contracts and portability
only.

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
explicit duplicates) are numbered, empty labels and a label count that differs
from the input count are errors.

Summary comparisons resolve the requested preset or `--y`/`--y2` on every input
and require the resulting fields to match. A preset such as `freq` or `sysstat`
can resolve differently when optional `uncore_freq` or `mem_bw` is present in
only one capture; the error asks for matching exports or explicit fields.
CPU comparisons apply `--cpu-filter` to every input, then overlay the
intersection of the selected CPU IDs. An empty intersection is an error. Common
CPUs with no primary-field data in any input are reported and skipped; missing
per-input primary or secondary lines are reported and skipped, and at least one
line for each requested field must remain. `--group-by` and `--top` are rejected
for multiple inputs because grouping and ranking are per capture; compare
captures separately for those modes, or use `--cpu-filter` to narrow a
comparison. `--list-fields` and `--list-cpus` accept only a single input.

Comparison legend labels use `label:field` for summaries and
`label:cpuN:field` for CPUs. A single input keeps its existing legend
(`field`, `cpuN:field`, or grouped labels) unless `--label` is supplied, and
always keeps its existing automatic output name (`stem__...`). Comparison
output names start with `compare__` and include the labels, a CPU selection for
CPU plots, and the metric; they are written beside the first input or under
`--output-dir`. An explicit `-o`/`--output` overrides automatic naming.

`--start-time` and `--end-time` filter retained samples by their real sample
timestamps for JSON, NDJSON, and CSV in the loader. Either bound may be omitted;
both form a closed interval. Accepted values are ISO 8601 with an offset, naive
ISO 8601 interpreted in the local timezone of the plotting process, or Unix
seconds. Offsets are recommended for comparable captures across hosts. Bounds
are compared at nanosecond precision in this order: `timestamp_ns`, `timestamp`,
then `timestamp_iso`. They are exact instants, so a whole-second end bound does
not include a sample later within that second; provide fractional seconds when
that is intended. `--sample-range` is applied first using each input's own
one-based sample numbering, then the time window. Missing or unparseable
timestamps on selected samples, an empty result, and a start later than end are
errors; samples lacking timestamps are not silently reconstructed from sample
indices. Time-window filtering preserves missing-value gaps and recomputes
available numeric fields from the retained samples.

For comparisons, time axes are aligned by absolute timestamp and normalized to
the first input's timezone; a mix of real-time and sample-number axes is an
error. If every input falls back to sample numbers, series are overlaid by
sample number. A single input retains the existing fallback and timezone
behavior.

Core grouping uses `(package, core)` identity. Average ranking is the arithmetic
mean of visible samples, not duration weighted. Entities with no primary data
are reported and skipped; a missing secondary field skips only that line.
All formats are scanned completely for validation, decoding JSON/NDJSON one sample
at a time. Loaders retain only the selected window, CPU filter, and requested
fields; `--top` ranks the retained CPU series rather than limiting loading.
Rolling smoothing takes linear work in the sample count. After smoothing,
large series target about 4000 rendered points per line, retaining first/last
points and extrema of each bucket plus every gap boundary. Numerous gaps can
exceed that target. Ranking and aggregation still use all selected samples.

Loaders reject unsupported/fractional schema versions, duplicate JSON keys or
CPU IDs, malformed sections, nonstandard numeric constants, noncontiguous
intervals, duplicate CSV columns, and row-width mismatches. Oversized numbers
outside floating-point range become gaps. Missing data and smoothing never
substitute stale samples.

Real time is used only when all selected timestamps are valid and increasing;
otherwise the whole axis uses sample numbers. Export timezone offsets are
preserved; changing offsets normalize to UTC. Parsing supports nine-digit
fractions and compact offsets such as `+0800` on Python 3.10 while retaining
original timestamp metadata.

Fields/axes show canonical units; long same-unit labels use `Value (unit)` with
field names in the legend. Legend space is measured after rendering, and the
summary palette covers all ten idle/LPI lines. Headless rendering writes a
temporary file beside the destination and replaces it atomically on success.
Existing permissions are preserved; new files use `0666 & ~umask`. Directory
or rendering failures report a clean error and preserve existing output.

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

The target test also checks options, output failures, probe text schema 2,
JSON probe structure (identity, topology, idle names, cpufreq, candidates, and
PMU), temperature policy and sensor list (`temperature_policy: sensors`,
`temp_sensors`; JSON `temperature.policy: sensors` and `temperature.sensors`
with unique slots and null `numa_node` in default mode), raw dump temperature
section (`Slot Label` table only when sensors
exist), legacy `thermal-zone-index` probe policy/slot/numa_node consistency
(target test pins the default `sensors` mode for its runtime checks),
output and field metadata omit `cpu.temp`/`cpu_temp_c`, requested-event probes
for `-p`, `-I`, and `-s ipc`, no-perf JSON
probe (`-P`), list JSON
(`list_schema_version: 1`, groups, fields, and PMU events), text list `groups=`
rows, `-o -` for interval/list/probe without creating a `-` file, probe discovery
under `-H all`, text, JSON/CSV, timestamps, missing values, and resources. It
also checks INT/TERM/HUP/QUIT shutdown with `-n 0` and bounded `-n N` partial
captures for JSON, NDJSON, and CSV (valid output, fewer than N samples, stderr
count matching the emitted samples), plus preserved inherited SIGHUP ignore and
overridden inherited INT/TERM/QUIT ignore. A
soak checks Busy/Idle and every required capability's valid-sample ratio,
defaulting to at least 95%.
Tune `ARMSTAT_MIN_VALID_PERCENT`, `ARMSTAT_MAX_RSS_KIB`, `ARMSTAT_MAX_OPEN_FDS`,
and `ARMSTAT_MAX_DIAGNOSTIC_LINES` as needed. The summary soak computes its FD
ceiling independently of observed usage:

```text
max(256, inherited FDs + 64 + 2 * representable present CPUs
         + existing per-CPU cpuinfo_cur_freq paths
         + existing per-CPU state0..7/time paths)
```

The event pair reserves two perf descriptors per CPU even if perf is currently
unavailable. Shared cpufreq policies still need one current-frequency descriptor
per CPU; summary LPI reads retain `time` descriptors, without `usage`. The 64
extra slots cover procfs, temperature sensors (up to 16), power, uncore,
bandwidth, and temporary reads. The resource inventory counts temperature
sensors according to `ARMSTAT_TEMP_POLICY`: default `sensors` counts
`thermal_zoneN/temp` then `hwmon tempM_input` up to 16, legacy
`thermal-zone-index` counts only zones with a matching `nodeN`, and
`none`/`disabled` counts none. These descriptors are covered by the 64-slot
reserve rather than added to the automatic ceiling formula.
Source discovery refreshes during the soak and before rejecting an exceeded
automatic budget to allow hotplug and recovery; an explicit
`ARMSTAT_MAX_OPEN_FDS` always takes precedence. The ceiling is not
clipped to the launch-time soft `RLIMIT_NOFILE`: PMU initialization can raise it,
and the collector already reduces sysfs caching when the actual limit is low.

After `/proc/stat` is open and a one-second warmup completes, the monitor checks
FDs left after accounting for expected source caches, perf, stdio, and inherited
descriptors. Duplicate opens of a cached source count as extra FDs; these
unaccounted descriptors may never exceed the 64-slot runtime reserve. It uses
one-second window minima to ignore temporary reads and requires at least three
complete windows to assess sustained growth. Source-inventory changes restart
that observation and allow old caches a transition period of at least one second
or two sample intervals, whichever is longer. Short captures explicitly report
that growth was not checked; they still check sampled peak RSS and FD usage
against the ceilings.

Release acceptance requires host tests, analysis, sanitizer tests, real plots,
capability-enforced target tests, inspected text/summary/JSON/CSV samples, and a
sustained run on the physical server. VM/container results prove portability
and contracts, not physical PMU, idle, power, temperature, or bandwidth behavior.

## Installation

```bash
sudo make install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr uninstall
```

Default `PREFIX` is `/usr`. Installation places the collector and two plot
commands in `bin`, shared plot modules in `share/armstat`, the manual in
`share/man/man8`, and README/reference pairs, `VERSION`, and unmodified
`COPYING` under `share/doc/armstat`.

## Documentation maintenance

Keep behavior updates synchronized in this order:

```text
code -> README.md -> README.zh-CN.md -> man/armstat.8
     -> docs/REFERENCE.md -> docs/REFERENCE.zh-CN.md -> tests
```

Keep usage in README, full formulas/contracts here, options in the manual, and
contribution rules in AGENTS.md. Update existing documents before adding a
file; retain meaningful limits and failure behavior when shortening prose.
