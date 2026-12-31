# armstat

<p align="center">
  <b>English</b> | <a href="README.zh-CN.md">简体中文</a>
</p>

`armstat` monitors ARM64 Linux servers in the style of `turbostat`: CPU
frequency, Busy/Idle, idle states, power and energy, temperature, PMU counters,
and IPC. It reads Linux `sysfs`, `procfs`, `hwmon`, and `perf_event_open()`
interfaces and exports timestamped text, JSON, NDJSON, or CSV. Plotting helpers are
included.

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
./armstat -S -a -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` shows which sources are available; `--probe -f json` writes the
schema-2 report as a JSON object. `--list -f json` writes the static field
table. PMU/IPC usually requires root or a permissive
`/proc/sys/kernel/perf_event_paranoid`. Optional telemetry depends on the
server's interfaces and discovered sensor labels.

An installed build provides `armstat`, `armstat-plot-summary`,
`armstat-plot-cpu`, and `man armstat`. Plotting requires Python 3 and matplotlib;
the collector itself has no Python dependency. See the reference for
[cross-compilation](docs/REFERENCE.md#build-and-validation) and
[staged installation](docs/REFERENCE.md#installation).

## Reading the Output

| Mode | Rows per interval |
|---|---|
| Default | One `SUM` row |
| `-a` | `SUM` and per-CPU live metrics, including CPU topology |
| `-S` | One `SUM` row |
| `-s cpu` | Per-CPU frequency, Busy/Idle/IOWait, LPI residency, and available IPC; CPU `Temp` only in legacy mapping |
| `-s all` | Full base view, including package rows, configuration, LPI usage, and summary temperature slots |
| Explicit `-s` | Scopes requested by the selected groups or fields |

The first periodic result follows one complete interval. `-n 1` measures one
interval and exits; `-n 0` runs until interrupted. The default interval is one
second; the accepted range is `0.000001`–`31536000` seconds. Rate formulas use the
measured window, which can differ from the requested interval.

When only `SUM` is emitted, text uses one timestamped data row per interval.
Other views use interval blocks with timestamps and measured duration. Text
timestamps retain the date and timezone at millisecond precision. Headers
include units; `CtxSw[/int]`, for example, means a count over the interval.
`-q` hides only the startup banner; `--quiet-all` also hides headers,
timestamps, and interval markers. In an interactive
terminal with a reported height and width, headers repeat automatically
according to the screen height.
`-N N` overrides this with a repeat every N samples; `-N 0` disables automatic
repeats. Redirected or piped output, or a terminal with no usable dimensions,
prints headers only at startup and on layout changes unless `-N N` is set.

`SUM` combines fields with different scopes:

| Field family | Meaning |
|---|---|
| Frequency, Busy/Idle | Averages across valid selected CPUs |
| LPI states | Each state's average, requiring valid data from every selected CPU |
| PMU | Sum of selected CPUs' interval counts, requiring all CPU groups to be valid |
| System counters | Global interval counts |
| Power, temperature, memory bandwidth | Platform sources with their own sensor scope; summary temperature uses slots 0–3 |

Package rows are hidden by default; request them with `-s pkg` (or `package`),
an exact field such as `pkg_freq_mhz`, or `-s all`. They group selected CPUs by
physical package ID.
CPU rows use real Linux CPU IDs and are sorted by ID; package topology remains
available for CPU identification and plotting.

### Important measurements

| Field | Unit | Interpretation |
|---|---|---|
| `Freq`, `Min`, `Max` | MHz | Current frequency sample and configured limits |
| `Idle%`, `Busy%`, `IOWait%` | % | Interval utilization and I/O-wait accounting |
| `LPI-N` | % | State N's cpuidle time increment divided by the interval |
| `LPI-N_usage` | /s | Per-CPU state entry-count increment per second |
| `Power`, `Energy` | mW, J | Package sensor power and estimated interval energy |
| `Temp0` ... `Temp3`, CPU `Temp` | °C | Slots 0–3; CPU `Temp` only in legacy mapping |
| `MemBW` | MiB/s | Rate from a platform memory-read byte counter |
| `CtxSw`, `IRQs`, `SoftIRQs`, PMU | count/interval | Interval counts, not per-second rates |
| `IPC` | instructions/cycle | Instructions divided by cycles |

`Freq` is a point sample, including at `SUM` and package scope. It is not an
interval-average or busy frequency. Display precision does not imply sensor
accuracy. Full [sources and formulas](docs/REFERENCE.md#metric-invariants-and-sources)
are maintained in the reference.

`Temp0`–`Temp3` are summary slots 0–3 (stable IDs `temp_vdie0`–`temp_vdie3`).
Runtime text headers use the discovered sensor label (sanitized and truncated
to 31 bytes, falling back to `TempN`), while JSON/CSV keys remain
`temp0`–`temp3`. Default `sensors` mode hides CPU-row `Temp`; legacy
`thermal-zone-index` restores it. See
[sensor mapping](docs/REFERENCE.md#sensor-mapping-and-missing-data).

### Busy/Idle and LPI

The default `--busy-source auto` uses `/proc/stat` on every CPU, including
`nohz_full` CPUs. This path includes iowait in `Idle%`; `Busy% = 100 - Idle%`,
so `IOWait%` is an explanatory subset rather than a third utilization bucket.
Short intervals can show `USER_HZ` tick quantization; use about one second when
interpreting utilization.

`--busy-source schedstat` is a diagnostic option with per-CPU procstat
fallback. Task runtime settles at context switches, so ongoing execution can
be missing from an interval. `task-clock` is a compatibility alias for this
path.

Each LPI state reports its own sysfs interval statistic, independent of
`Idle%` and other visible columns. For example, `Idle%=90`, `LPI-0=10`, and
`LPI-1=50` need no correction. Hiding a state does not redistribute its time.
There is no default `IdleGap` column.

cpuidle accounts time on state exit. A long idle period may therefore produce
zero in earlier windows and more than 100% on exit; these values are preserved.
Software accounting does not prove the hardware reached the requested state.
States 0–7 are exposed as columns; deeper states are not folded into another
column. `--probe` reports the kernel name for every discovered state up to 16,
so names beyond the visible columns are still available.

A missing, disabled, failed, or reset state is unavailable independently.
A recovered cumulative counter needs a new baseline before its next interval.
Unavailable values are `-` in text, `null` in JSON/NDJSON, and empty CSV cells. With
no cpuidle support, LPI columns are hidden and Busy/Idle remains usable.
If the selected view leaves only CPU row IDs without data columns after
discovery, startup fails.

## Common Commands

```bash
armstat -n 1                           # One complete interval
armstat -D                              # Immediate raw proc/sysfs snapshot
armstat -q -- sleep 2                    # One interval around a command
armstat -S -a -i 1 -n 10                # Expanded summary
armstat -a -c 0,1,4-7                   # Selected CPUs
armstat -s cpu                         # Useful CPU metrics without SUM
armstat -s cpu,freq,idle                # SUM and CPU rows for chosen metrics
armstat -s freq-config                 # CPU frequency limits, governor, boost
armstat -s idle-usage                  # CPU idle-state entries per second
armstat -s all                         # Full base view
armstat -s all,membw                   # Also request memory-read bandwidth
armstat -s pkg_freq_mhz                 # Package frequency only
armstat -s power,temp                   # Power and temperature
armstat -s temp                         # Summary temperature slots
ARMSTAT_TEMP_POLICY=thermal-zone-index armstat -s cpu,temp  # Legacy CPU Temp mapping
armstat -H temp                         # Hide temperature
armstat -H ipc                          # Skip automatic IPC collection
armstat -P                             # Disable perf-backed PMU collection
armstat -s ipc                          # IPC summary, with explicit diagnostics
armstat -I                             # Cycles, instructions, and IPC
armstat -J                             # Interval energy
```

`--cpu` filters sampling, including PMU resources and CPU-derived aggregates.
Platform sensors and global counters retain their own scope. The default
summary covers the selected CPUs and remains visible alongside expanded CPU
rows, for example `-a -c 0-3`. Package rows still follow explicit selection.
`-s cpu` remains a CPU-only view; use `-S --cpu ...` for a filtered summary alone.

`freq` selects current frequency and UncoreFreq; `idle` selects LPI residency
and Busy/Idle/IOWait. `freq-config` and `idle-usage` separately select CPU
configuration and state-entry rates. `-a` omits those two groups and package
rows; its CPU `Pkg`, `Core`, and `Node` columns support identification and grouping.
Slow configuration refreshes share reads across verified cpufreq policies and
use a time budget. Failed or expired configuration values become unavailable;
`-d` reports refresh time, sweep duration, and data age.
`MemBW` is opt-in: use `-s membw` (or `mem`) or `-s mem_bw`, alone or combined
with other selections. Default, `-S`, `-a`, and `-s all` do not enable it.

Group names are case-insensitive: `Freq` and `freq` select the same group.
Groups take precedence, then exact stable field IDs, then text/JSON aliases.
Shared aliases do not expand row scopes; request CPU rows with `cpu`, `core`,
`numa`, a stable CPU field ID, or a CPU-only alias such as `Min` or `lpi0_usage`.
`core`, `numa`, `freq-config`, and `idle-usage`
automatically enable CPU rows. `-s cpu` alone supplies the usual live metrics
without SUM; combined selections use the requested fields and scopes. Its
defaults preserve explicit `-H` exclusions. Independent `-p`, `-I`, and `-J`
requests retain their required SUM output.

The first `-s` replaces earlier view settings: `-a -s cpu` selects the CPU
shortcut, while `-s cpu -a` selects the expanded live view.

`-s` and `-H` accept groups or fields. The first `-s` starts a whitelist,
retaining explicit `-p`, `-I`, and `-J` requests. Repeated `-s` options form a
union, including the full `-s all` selection, without restoring unrelated
groups hidden by `-H`; explicitly selecting a hidden group or field restores
it. Unknown tokens fail at startup and point to `armstat --list`; malformed
CPU lists, empty CPU matches, and selections that cannot emit any row are
startup errors. A selection that cannot emit data also prints Next hints for
`--list`, `--probe`, and `-S`/summary fields.

Use `armstat --list` for field IDs, scopes, units, text labels, JSON keys,
column groups, and PMU names. Text rows include a `groups=` column for each
field; `--list -f json` emits the same registry, including each field's
`groups` array, as `list_schema_version: 1`. Stable field IDs are the clearest
script tokens.
`armstat --help` lists all options.

### Command Mode and Raw Snapshots

`armstat [options] -- command [args...]` measures one interval around the
command's execution, including small collection, launch, and wait overheads.
Statistics cover the selected CPUs and platform sources,
not only the command's process. They go to stderr by default; the command
keeps its original stdout and stderr. With `-f json`, `ndjson`, or `csv`, use
`-o FILE`; otherwise statistics and the child's stderr share the same stream.
Explicit `-i`, `-n`, `-D`, `--probe`, and `-l` cannot be combined with a
command.

Initialization failure prevents command execution; a stop request received
during initialization also prevents launch and reports the interruption. After
a successful measurement, statistics are emitted even if the command fails,
and armstat returns its exit code: 127 when not found, 126 for other exec
failures, or 128 plus the signal number if terminated by a signal. Monitoring/output
failure returns 1. INT, TERM, and QUIT are forwarded to the command's process
group. HUP is forwarded the same way unless both armstat and the command
inherited SIG_IGN (for example under `nohup`); an inherited HUP ignore is
preserved. Foreground terminal access and shell job control are preserved.
`-o -` and paths that resolve to stdout (such as `/dev/stdout`, `/dev/fd/1`, or
`/proc/self/fd/1`) are rejected in command mode because child stdout and
statistics would share one stream; omit `-o` (statistics on stderr) or use
`-o FILE`.

`-D`/`--Dump` immediately prints one diagnostic text snapshot without waiting
for an interval. It reports cumulative counters and current sensors, with
labelled units, rather than deltas or utilization percentages. `-c` limits CPU
sources; view/field selections do not restrict the dump. Its temperature
section prints `temperature_policy` and `temp_cpu_mapping`, then, when sensors
are discovered, a `Slot Label Temperature[mC] Source` table; `Source` is the
sensor path. It cannot be combined with a command, explicit `-i`/`-n`, `--probe`, `-l`,
non-text formats, or explicit PMU/IPC requests. `-q` and `-N` do not alter its
diagnostic body.

### Unattended Captures and Signals

Interval mode handles INT, TERM, HUP, and QUIT gracefully. INT, TERM, and QUIT
stop the capture even when a non-interactive shell started armstat in the
background with those signals ignored. An inherited HUP ignore is preserved, so
`nohup`-style runs keep going. A stop request interrupts an interval wait; if
collection or output is already in progress, that interval completes first.
armstat then flushes completed output and closes a JSON array; NDJSON and CSV
contain only complete flushed records (CSV may be empty if no interval
completed).

An unbounded capture (`-n 0`) exits 0 after a stop request. If a bounded
capture (`-n N`) is interrupted before N intervals, it also exits 0 after
writing the completed samples and reports on stderr:

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

The completed count can be 0; JSON is then `[]`. Automation that requires a
complete bounded capture should check this diagnostic or the sample count.
Command mode follows the same inherited-HUP rule and forwards INT, TERM, and
QUIT to the command's process group, as described above. `-o -` writes
statistics or discovery metadata to stdout; command mode rejects it and stdout
aliases such as `/dev/stdout`.

### For turbostat Users

Canonical aliases are `-n`/`--num_iterations`, `-N`/`--header_iterations`,
`-S`/`--Summary`, `-J`/`--Joules`, `-o`/`--out`, and `-D`/`--Dump`.
Long options are case-sensitive; previous spellings and `-O` are no longer
accepted. `-P`/`--no-perf` disables PMU collection and perf probing in
`--probe`; explicit PMU/IPC requests conflict with it. Probe is available only
as `--probe`. Busy/Idle source selection is unchanged.

armstat retains its own field groups, formats, and one-second default; it is
not a fully compatible replacement. Read familiar-looking fields as follows:

| turbostat concept | armstat meaning |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` is a current sysfs sample, not an interval or busy frequency |
| Hardware C0 `Busy%` | Default `Busy%` uses software `/proc/stat` accounting |
| Idle residency | `LPI-N` is a separate cpuidle interval statistic; its sum need not equal `Idle%` |
| Power in W / energy in J | `Power` uses mW; `-J` adds estimated interval `Energy[J]` alongside power |

### PMU

```bash
armstat -p cycles,instructions
armstat -p cache-misses,branches
armstat -p 0x11
```

Default, `-S`, `-a`, `-s all`, and `-s cpu` views attempt IPC using
`cycles,instructions`. This adds neither raw counters nor CPU rows. With N
selected CPUs it needs 2N perf file descriptors. If any CPU event group cannot
initialize, automatic IPC is hidden and its counters are closed, silently
unless `-d` is enabled. `-H ipc` disables this automatic collection. Other
`-s` whitelists collect IPC only when requested.

`-p` selects raw event counts and suppresses automatic IPC; add `-I` or an
explicit IPC selection to request it. `-I` shows raw `cycles,instructions`
and IPC; `-s ipc` or `-s cpu_ipc` requests IPC without raw counts. Explicit IPC
requests add the required event pair to custom lists. These explicit requests
report initialization failures and retain unavailable columns. After successful
automatic initialization, later invalid reads likewise retain IPC as `-`,
`null`, or empty cells, preserving the CSV layout.

Raw events require a `0x` or `0X` prefix and hexadecimal digits within 64 bits.
Unknown or duplicate names and lists over 16 events are rejected. Known events
that cannot be opened remain visible as unavailable values. `mem-read` and
`mem-write` count retired loads and stores, not bytes. Optional events depend
on the CPU. Reduce the CPU or event count if perf groups exceed hardware or
file-descriptor capacity.

A perf group can open successfully yet never be scheduled when it requests
more events than the PMU implements or another perf user blocks it. An
interval is unscheduled when enabled time advanced while running time did not.
Armstat warns only after two consecutive unscheduled intervals for the same
condition, then once per episode. The all-CPU and partial diagnostics are
independent: each is reset and re-armed by any interval that is not of its
kind, and a fully scheduled interval re-arms both. If every measured CPU (one
with a nonzero enabled-time delta) is unscheduled, the warning is strong; if
only some are, a lighter warning names the unscheduled and measured CPU counts,
marks per-CPU counters unavailable there, and notes that summary PMU/IPC
requires all selected CPUs. Affected PMU columns are unavailable for those
intervals; reduce the event list. Explicit `-p`, `-I`, or explicit PMU/IPC
selection warns even without `-d`; automatic IPC warns only with `-d`. The
baseline read is not classified; evaluation starts with the next read.

Explicit request failures name the likely cause: perf permissions, a file
descriptor limit, an unavailable CPU or event, or an event this PMU does not
support. Automatic IPC reports failures only with `-d`.

## Export and Plot

```bash
armstat -S -a -f json -o summary.json -i 1 -n 60
armstat -S -a -f ndjson -o summary.ndjson -i 1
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

`-o`/`--out` writes statistics to a file. JSON is an array of interval objects;
NDJSON writes and flushes one complete interval object per line, suitable for
long captures and live consumers. CSV uses summary, package, CPU, or mixed rows
according to the selected scopes. All three
carry `schema_version=9`, interval number, measured duration, and timestamps.
The bundled plot loaders accept version 9 only.
`-o -` writes statistics or discovery metadata to stdout; command mode rejects
it (and stdout aliases such as `/dev/stdout`) because child stdout would share
the stream.
Default JSON includes only `summary`; default CSV uses the summary layout with
`Scope=SUM`. Package rows remain available through explicit selection or `-s all`.

CSV requires a fixed column layout. A capability change that alters columns
stops capture before the affected interval with a nonzero exit. Restart CSV
or use JSON/NDJSON for changing field sets. Existing output files are opened only
after initialization and baseline collection succeed; later failures retain
the already written prefix. Starting a new capture overwrites the chosen file.

Plot loaders detect JSON arrays and NDJSON by content. If a capture stops
mid-record, `armstat-plot-summary summary.ndjson --preset freq --recover-tail`
can discard the final unterminated, incomplete record and report it on stderr.
Complete malformed records and corruption earlier in the file remain errors;
JSON arrays and CSV do not support this recovery option. Flushing each sample
does not guarantee persistence through a power failure.

Plotting preserves timestamps and unavailable-data gaps. Use `--list-fields`
on an input to find usable series. `--sample-range START:END` limits retained
samples for JSON, NDJSON, and CSV; `--cpu-filter` also limits retained CPU series.
Pass multiple inputs to overlay captures for comparison and repeat `--label`
once per input; omitted labels default to file stems, with duplicates numbered.
`--start-time` and `--end-time` select a closed wall-clock window (ISO 8601 with
offset or naive local time, or Unix seconds) after `--sample-range` is applied
to each input. Bounds compare exact sample timestamps; use fractional seconds
if an end must include samples later within that second. Summary comparisons
need identical resolved fields or presets; CPU comparisons overlay the
intersection of selected CPUs, with `--cpu-filter` applied to every input.
`--group-by` and `--top` are single-input options. Automatic comparison output
names start with `compare__`, and a single input keeps its existing output name
and legend unless `--label` is supplied. See
[plotting options and behavior](docs/REFERENCE.md#plotting-exports) for details.
Large plots reduce rendering points while preserving bucket extrema and gap
boundaries; ranking and smoothing use the full selected samples. From the source tree, use
`scripts/plot_sum.py` and `scripts/plot_cpu.py` in place of the installed
commands; see the [export contract](docs/REFERENCE.md#output-contract).

For sampling overhead, `-d` reports collection, aggregation, output time, and
skipped deadlines on stderr. A slow terminal or pipe can delay sampling;
`duration_us` always records the measured interval.

### Evidence Bundles and Automation

Save discovery metadata beside a capture, using the same permissions:

```bash
armstat --probe -f json -o probe.json      # probe_schema_version 2
armstat --list -f json -o fields.json      # list_schema_version 1
armstat -v > armstat-version.txt
armstat -a -f ndjson -o capture.ndjson -i 1 -n 300
```

`probe.json` and `fields.json` are sidecars; the interval capture keeps
`schema_version=9`. `probe.json` records identity, topology, candidate
sources, temperature policy and sensor list, and open-only PMU results.
`--probe` is open-only: it checks `cycles` and any
explicitly requested event group on the first selected CPU and does not verify
scheduling or every-CPU availability, so confirm those in the capture. Use the
same explicit PMU/IPC selection (`-p`, `-I`, or `-s ipc`) with `--probe` when
the capture requests events so the sidecar records the requested-group open
result.
`--list` is static metadata and does not probe the platform. For automation,
prefer bounded `-n N`, `-o FILE`, and JSON or NDJSON; `-n 0` (the default) runs
until interrupted. In command mode, use `-o` with machine formats so the
child's stderr cannot mix with statistics.

`probe.json` and `fields.json` are point-in-time sidecars; captures do not embed
them. Keep them beside the capture, and do not treat an open-only probe result as
proof that PMU events were scheduled or available on every CPU. Confirm that in
the capture itself. For unattended runs, bounded `-n N` plus JSON/NDJSON is the
simplest evidence trail; see [Unattended Captures and Signals](#unattended-captures-and-signals).
To compare captures offline, pass the files to the plotting helpers with
`--label` and an optional `--start-time`/`--end-time` window.

## Platform Limits and Troubleshooting

### Scope and Boundaries

armstat is an interval sampler for ARM64 Linux servers. It reports Linux
sysfs/procfs/hwmon/perf sources and does not replace cpupower (frequency and
governor policy management), lm-sensors (full sensor discovery and
configuration), or perf (arbitrary event tracing and call stacks). It is not a
daemon, remote collector, time-series database, or web dashboard, and it does
not provide per-core power or temperature. Evidence bundles are ordinary files
kept beside captures; `--probe` and `--list` are discovery sidecars, not embedded
capture metadata, and neither proves PMU scheduling or hardware behavior.
VM/container runs and host structural tests validate contracts and portability
only; confirm telemetry on each target model.

Power requires exactly one `power_meter/power1_average` source; memory bandwidth
requires exactly one `mem_bytes_read` source. Ambiguous discovery leaves the
metric unavailable and is reported by `--probe`.

Temperature discovery defaults to `ARMSTAT_TEMP_POLICY=sensors` (or `auto`),
independent of NUMA topology. It scans `thermal_zoneN/temp` in numeric order
(label from `type`, falling back to `thermal_zoneN`), then
`hwmonN/tempM_input` in numeric order (label `<chip>/<sensor>` from the hwmon
name and `tempM_label`, falling back to `hwmonN` and `tempM`), filling slots
0–15. Duplicate labels get `#2`, `#3`, and so on. Slots 0–3 back summary
`temp_vdie0`–`temp_vdie3` / JSON `temp0`–`temp3`; text headers use the
discovered sensor label (spaces, tabs, and control characters become `_`,
truncated to 31 bytes, falling back to `TempN`; headers that still collide get
`#2`, `#3` suffixes). Summary fields for absent
slots are hidden. CPU-row `Temp` is hidden because generic sensors are not
assigned to CPUs.

`ARMSTAT_TEMP_POLICY=thermal-zone-index` is a legacy compatibility mode: it
maps `thermal_zoneN/temp` to slot and NUMA node N only when
`/sys/devices/system/node/nodeN` exists, keeps sparse slots, ignores hwmon, and
restores CPU-row `Temp` via each CPU's NUMA node when sensors are found. `none`
and `disabled` disable temperature (the latter reports policy `none`); unknown
values fail startup with an error listing `sensors`, `auto`,
`thermal-zone-index`, `none`, and `disabled`. Negative temperatures are
preserved. This backend exposes neither per-core power nor per-core
temperature.

```bash
ARMSTAT_TEMP_POLICY=thermal-zone-index armstat -s cpu,temp
```

CPU IDs above 1023 are outside the compiled representation; armstat warns and
samples representable online IDs. There are no dedicated core aggregate rows.
Hotplug rebuilds CPU-dependent state and establishes a new baseline before
output resumes.

For missing or unexpected data, start with:

```bash
armstat --probe
armstat --list
armstat -d -i 1 -n 2
```

`--probe` reports platform identity, CPU topology, candidate sources
(`package_power_candidates`, `mem_bw_candidates`, `uncore_freq_candidates`),
temperature policy and sensors (`temperature_policy`, `temp_cpu_mapping`,
`temp_sensors`, and per-sensor `temp_sensor_<i>_slot`/`_label`/`_source`/
`_path`/`_value_mc`, plus `_numa_node` only in legacy mode), Busy/Idle policy,
cpufreq availability (`cpufreq_cpu`, `cpufreq_driver`,
`cpufreq_cpuinfo_cur_freq`,
`cpufreq_scaling_cur_freq`, and `freq_source`), and PMU open-only results. Its
text form starts with `armstat probe` and `probe_schema_version: 2`;
`-f json` emits a JSON object with top-level identity/topology scalars
(including `nohz_full_cpus`) and `cpu`, `idle`, `busy_source`, `cpufreq`,
`uncore_frequency`, `package_power`, `temperature`, `memory_bandwidth`, and
`pmu` objects; `temperature` contains `policy`, `cpu_temp_mapping`,
`sensor_count`, `per_core_power`, and `sensors` (`slot`, `label`, `source`,
`path`, `value_mc`, `numa_node`). `--list` reports the static field registry;
`-f json` emits `list_schema_version: 1` with groups, fields, and PMU events.
Probe opens `cycles` and any explicitly requested event group on the first selected CPU
only; scheduling and per-CPU availability must be confirmed in an actual
capture. Probe reports `pmu_cycles`, `pmu_probe_cpu`, `pmu_cycles_errno`, and
`pmu_requested_*` for explicit requests; `-P` skips perf probing. Current
`Freq` still reads only `cpuinfo_cur_freq`; `scaling_cur_freq` is reported as
availability only. Discovery is independent of `-s`/`-H` selection (explicit
PMU/IPC requests may still add requested-event probing).

`--probe` cannot be combined with `-i`, `-n`, `-N`, `-J`, `-l`, `-D`, command
mode, or non-text/json formats; `-P` skips perf probing but conflicts with
explicit PMU/IPC requests. `-c`, `-B`, `-d`, and `-o` remain available with
`--probe`. `--list` accepts text/json and `-o`, ignores
measurement/view options, and conflicts with `--probe` and non-text/json
formats. See [probe and list contracts](docs/REFERENCE.md#probe-and-list-contracts).

## Development and Documentation

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux runtime checks
```

Target acceptance checks probe schema 2, JSON probe structure, temperature
policy/sensor list (including `cpu_temp_mapping: false`), requested-event
probes, list JSON, the raw-dump temperature table, and omission of `cpu.temp`
from default `-a` CSV in addition to runtime behavior. It also checks text
`--list` group metadata, `-o -` output for interval/list/probe without creating
a `-` file, graceful INT/TERM/HUP/QUIT shutdown, bounded partial-capture
diagnostics for JSON/NDJSON/CSV, preserved inherited SIGHUP ignore, and
overridden inherited INT/TERM/QUIT ignore.
Target soak tests budget file descriptors for the CPU count and available
frequency/idle sources; temperature sensors (up to 16) are covered by the
64-slot reserve, and growth is checked after warmup.

- [Reference](docs/REFERENCE.md): architecture, formulas, exports, plotting,
  builds, installation, and target acceptance.
- `man armstat`: installed command-line manual.
- Source-tree `AGENTS.md`: contribution and documentation rules.

The project is licensed under GPL-2.0; see [COPYING](COPYING).
