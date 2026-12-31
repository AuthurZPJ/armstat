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
./armstat -S -a -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` shows which sources are available; `--probe -f json` writes the
schema-2 report as a JSON object. `--list -f json` writes list v2 metadata
(groups, fields, JSON paths, availability, PMU events, notes); `--bundle DIR`
writes a complete evidence directory. PMU/IPC usually requires root or a
permissive `/proc/sys/kernel/perf_event_paranoid`. Optional telemetry depends on the
server's interfaces and discovered sensor labels.

An installed build provides `armstat`, `armstat-plot-summary`,
`armstat-plot-cpu`, `armstat-mcp`, JSON Schemas under
`PREFIX/share/armstat/schemas`, and `man armstat`; plotting needs Python 3 and
matplotlib, while the collector and MCP adapter have no third-party Python
dependency. See the [reference](docs/REFERENCE.md) for builds, installation, and
full contracts.

## Reading the Output

| Mode | Rows per interval |
|---|---|
| Default | One `SUM` row |
| `-a` | `SUM` and per-CPU live metrics, including CPU topology |
| `-S` | One `SUM` row |
| `-s cpu` | Per-CPU frequency, Busy/Idle/IOWait, LPI residency, and available IPC |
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
timestamps, and interval markers. In an interactive terminal with a reported
height and width, headers repeat automatically according to the screen height.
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
physical package ID. CPU rows use real Linux CPU IDs and are sorted by ID;
package topology remains available for CPU identification and plotting.

### Important measurements

| Field | Unit | Interpretation |
|---|---|---|
| `Freq`, `Min`, `Max` | MHz | Current frequency sample and configured limits |
| `Idle%`, `Busy%`, `IOWait%` | % | Interval utilization and I/O-wait accounting |
| `LPI-N` | % | State N's cpuidle time increment divided by the interval |
| `LPI-N_usage` | /s | Per-CPU state entry-count increment per second |
| `Power`, `Energy` | mW, J | Package sensor power and estimated interval energy |
| `Temp0` ... `Temp3` | °C | Summary sensor slots 0–3 |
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
`temp0`–`temp3`. Temperatures are reported only in summary sensor slots; armstat
does not report per-CPU or per-core temperature. See
[sensor discovery and missing data](docs/REFERENCE.md#sensor-mapping-and-missing-data).

### Busy/Idle and LPI

The default `--busy-source auto` uses `/proc/stat` on every CPU, including
`nohz_full` CPUs. Idle% includes iowait, so `Busy% = 100 - Idle%` and `IOWait%`
is an explanatory subset rather than a third bucket; short intervals can show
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
armstat -H temp                         # Hide temperature
armstat -H ipc                          # Skip automatic IPC collection
armstat -P                             # Disable perf-backed PMU collection
armstat -s ipc                          # IPC summary, with explicit diagnostics
armstat -I                             # Cycles, instructions, and IPC
armstat -J                             # Interval energy
```

`--cpu` filters sampling, including PMU resources and CPU-derived aggregates;
platform sensors and global counters retain their own scope. The default summary
covers selected CPUs and stays visible with expanded CPU rows (`-a -c 0-3`);
package rows follow explicit selection. `-s cpu` stays CPU-only; use `-S --cpu
...` for a filtered summary alone. See
[column selection](docs/REFERENCE.md#column-selection) for full rules.

`freq` selects current frequency/UncoreFreq; `idle` selects LPI residency and
Busy/Idle/IOWait; `freq-config` and `idle-usage` select configuration and
state-entry rates. `-a` omits those two groups and package rows, adding
Pkg/Core/Node identification; slow configuration refreshes share cpufreq reads
under a time budget, with failed/expired values unavailable and `-d` reporting
refresh time, sweep duration, and data age. `MemBW` is opt-in via `-s membw` (or
`mem`) or `-s mem_bw`; default, `-S`, `-a`, and `-s all` do not enable it.

Group names are case-insensitive and precede stable IDs/aliases; shared aliases
do not expand row scopes. `-s`/`-H` whitelist, union, explicit-restore, row-scope,
`-H` exclusion, and startup-error rules are specified in the
[column selection contract](docs/REFERENCE.md#column-selection). `-s cpu` alone
supplies common live metrics without SUM; independent `-p`, `-I`, `-J` retain
required SUM.

Use `armstat --list` for field IDs, scopes, units, text labels, JSON keys,
column groups, and PMU names. Text rows include a `groups=` column and a hint to
use `-f json`; `--list -f json` emits `list_schema_version: 2` with group
objects (roles and opt-in policy), field metadata (`json_path`, `description`,
`availability`, `groups`), PMU event descriptions/units/JSON paths, and notes.
Stable field IDs are the clearest script tokens. `armstat --help` lists all
options. See [probe and list contracts](docs/REFERENCE.md#probe-and-list-contracts)
for the full v2 metadata contract.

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
`cycles,instructions`, adding neither raw counters nor CPU rows; N selected CPUs
need 2N perf descriptors. If any CPU event group cannot initialize, automatic IPC
is hidden and counters closed, silently unless `-d` is enabled. `-H ipc` disables
automatic collection; other `-s` whitelists collect IPC only when requested.

`-p` selects raw event counts and suppresses automatic IPC; add `-I` or an
explicit IPC selection to request it. `-I` shows raw `cycles,instructions` and
IPC; `-s ipc`/`-s cpu_ipc` requests IPC without raw counts. Explicit IPC requests
complete custom lists with both events and report failures while retaining
unavailable columns; later invalid reads likewise keep IPC as `-`, `null`, or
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

`-o`/`--out` writes statistics to a file. JSON is an interval-object array;
NDJSON writes and flushes one complete object per line for long captures/live
consumers; CSV uses summary, package, CPU, or mixed rows by scope. All carry
`schema_version=9`, interval number, measured duration, and timestamps; loaders
accept version 9 only. `-o -` writes to stdout; command mode rejects it and
stdout aliases. Default JSON has only `summary`; default CSV has `Scope=SUM`;
package rows need explicit selection or `-s all`.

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
samples. See [plotting exports](docs/REFERENCE.md#plotting-exports) and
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
`json_key`/`json_path`/`description`/`availability`/`groups`; `pmu_events` carry
`name`/`description`/`unit`/`json_paths`; and `notes` summarize selection,
availability, PMU/CSV path, and schema conventions. `--list` is not a platform
probe; use `--probe` for live capabilities.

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
a manifest with error/interrupted status. `--require-complete` applies to
bounded bundles with `-n N`; `-n 0` remains a valid unbounded capture. See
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
directory. It is local-only, has no command-mode tool, and on non-ARM hosts
`armstat_list` still works while probe/capture return structured errors. A
client entry is for example:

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
output resumes.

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

Target acceptance covers probe/list v2 contracts, temperature sensors,
raw-dump rows, requested-event probes, absent `cpu.temp`/`cpu_temp_c`, `-o -`,
signals, partial captures, signal-ignore handling, structured diagnostics and
results, `--require-complete`, a complete evidence bundle with manifest, and
resources; see [ARM64 target acceptance](docs/REFERENCE.md#arm64-target-acceptance).

On a non-ARM host, run host checks with an isolated build
(`make O=/tmp/armstat-build test`); this also runs the MCP self-test and schema
check. Target acceptance, NDJSON runtime, and real MCP probe/capture/bundle data
require ARM64 Linux; render/terminal checks depend on matplotlib and a working
PTY. See [build and validation](docs/REFERENCE.md#build-and-validation).

- [Reference](docs/REFERENCE.md): architecture, formulas, exports, plotting,
  diagnostics, evidence bundles, JSON Schemas, MCP, builds, installation, and
  target acceptance.
- [schemas/README.md](schemas/README.md): schema validation examples and limits.
- `man armstat`; source-tree `AGENTS.md` for contribution rules.

The project is licensed under GPL-2.0; see [COPYING](COPYING).
