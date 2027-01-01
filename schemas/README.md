# armstat JSON Schemas

These JSON Schemas (Draft 2020-12) describe the machine-readable JSON
documents and JSON Lines records produced by `armstat` and its evidence mode.
They are structural contracts: they validate field names, selected-field
subsets, nullability, identities, and version constants. CSV and text output
are separate formats and are not covered here.

## Files and versions

| Schema file | Validates | Version constraint | Shape |
|---|---|---|---|
| `armstat-list-v2.schema.json` | `armstat --list -f json` | `list_schema_version: 2` | One JSON document |
| `armstat-interval-v9.schema.json` | One interval export object | `schema_version: 9` | Single object; see below |
| `armstat-probe-v2.schema.json` | `armstat --probe -f json` | `probe_schema_version: 2` | One JSON document |
| `armstat-diagnostics-v1.schema.json` | One diagnostic line from `--diagnostics=json` on stderr | `diagnostic_schema_version: 1` | One JSON object per line |
| `armstat-manifest-v1.schema.json` | `manifest.json` from `--bundle DIR` | `manifest_schema_version: 1` | One JSON document |

Schema filenames carry the major contract version. The version constants are
also enforced inside the schemas, so a document from a different version is
rejected rather than silently accepted.

## Interval JSON: arrays, NDJSON, and the single-object schema

`armstat-interval-v9.schema.json` intentionally describes **one interval
object**, not the enclosing array:

- `armstat -f json` writes a JSON array whose elements are interval objects,
  for example `[{...}, {...}]`. An empty capture is `[]`.
- `armstat -f ndjson` writes one interval object per line, with no enclosing
  array. Each non-empty line is a complete interval object; an empty capture
  writes no lines.
- Command-mode JSON uses the same object and is not special-cased by this
  schema.

Validate each array element or NDJSON line against the single-object schema:

```python
import json
from jsonschema import Draft202012Validator

validator = Draft202012Validator(
    json.load(open("schemas/armstat-interval-v9.schema.json", encoding="utf-8"))
)

# JSON export: array of interval objects
with open("capture.json", encoding="utf-8") as stream:
    for sample in json.load(stream):
        validator.validate(sample)

# NDJSON export: one object per non-empty line
with open("capture.ndjson", encoding="utf-8") as stream:
    for line in stream:
        if line.strip():
            validator.validate(json.loads(line))
```

The object requires the metadata keys `schema_version`, `interval`,
`duration_us`, `timestamp`, `timestamp_ns`, and `timestamp_iso`. Sections are
optional and may contain any selected subset:

- `summary`: selected summary-scope fields. Individual numeric, string, and
  boolean fields may be `null` when unavailable. `pmu` is optional and is
  either `null` or a dynamic object whose keys are runtime PMU event names and
  whose values are non-negative integers; an empty object is valid.
- `packages[]`: each row requires `package` (integer identity) and may contain
  selected package fields. Selected values may be `null`.
- `cpus[]`: each row requires `cpu` (real Linux CPU integer identity) and may
  contain selected CPU fields plus optional `pmu` (same dynamic object rules as
  summary). Selected values may be `null`.

`packages[].package` and `cpus[].cpu` are identities and are not nullable.
`timestamp_iso` must carry nine fractional digits and an RFC 3339 offset (or
`Z`). The JSON paths and types for selected fields come from the field registry
emitted by `armstat --list -f json`; the interval schema is generated from that
registry. The P1 interval v9 schema was regenerated additively: it added
`summary.total_busy_percent`, `summary.any_busy_min_percent`,
`summary.any_busy_max_percent`, and `cpus[].irq` properties while retaining
`schema_version: 9`. These fields remain optional selected fields like other
uncommon fields. The later CLI refactor did not change interval fields or
property order, so `armstat-interval-v9.schema.json` is unchanged by that
refactor. The uncore UID change replaces the `summary.uncore_freq` property
with `summary.uncore00`–`summary.uncore03`, and the power change removes
`summary.power_mw`/`summary.energy_joules` and adds
`summary.power00`–`summary.power05`, so the interval schema is regenerated for
those property changes while `schema_version` stays 9. The temperature change
extends the four `summary.temp0`–`summary.temp3` properties to the 16
`summary.temp0`–`summary.temp15` properties (adding `summary.temp4`–`summary.temp15`,
each a number or `null`), so the interval schema is regenerated again without
a `schema_version` bump. The MemBW removal deletes `summary.mem_bw` (so
`any_busy_max_percent` is followed directly by `ctx_switches`) and regenerates
the interval schema again without a `schema_version` bump; strict
`additionalProperties: false` means old exports carrying `summary.mem_bw` fail
the updated schema, while new exports omit it.
Interval JSON/CSV carry only numeric temperature values under `temp0`–`temp15`;
slot, label, source, and path are discovery metadata available from `--probe`
(and shown in `-D`'s sensor table).

For example, a selected summary section may include any subset of the
temperature slots; discovered but unreadable slots are `null`, and absent slots
are omitted:

```json
{
  "schema_version": 9,
  "interval": 1,
  "duration_us": 1000000,
  "timestamp": 1774665600,
  "timestamp_ns": 1774665600000000000,
  "timestamp_iso": "2026-03-28T00:00:00.000000000+00:00",
  "summary": {
    "freq": 2200.0,
    "temp0": 45.0,
    "temp15": null
  }
}
```

The schema defines all 16 optional properties `summary.temp0`–`summary.temp15`;
it does not encode runtime sensor labels or discovery order.

## Validation examples

The examples assume the Python `jsonschema` package (4.x, with Draft 2020-12
support) is importable. If it is installed in a private directory, put that
directory on `PYTHONPATH` first.

### List metadata

```python
import json, subprocess
from jsonschema import Draft202012Validator

schema = json.load(open("schemas/armstat-list-v2.schema.json", encoding="utf-8"))
data = json.loads(
    subprocess.check_output(["armstat", "--list", "-f", "json"], text=True)
)
Draft202012Validator(schema).validate(data)
```

### List v2 fields, groups, and common columns

`armstat --list -f json` is the generated field registry used to interpret
interval exports. Each `fields[]` entry contains:

| Key | Type | Meaning |
|---|---|---|
| `id` | string | Stable CLI field ID (`-s`/`-H`). |
| `scope` | `summary`, `package`, or `cpu` | Output section and row scope. |
| `type` | `int`, `number`, `string`, or `boolean` | JSON scalar type. |
| `unit` | string or null | Display unit; null when dimensionless. |
| `label` | string | Text column header. |
| `json_key` | string | Interval JSON key within the field's scope. |
| `json_path` | string | Full path in one interval object (`summary.<key>`, `packages[].<key>`, or `cpus[].<key>`). |
| `description` | string | English semantics for tools and AI. |
| `availability` | string or null | Special platform/source prerequisite; null means no special source requirement. Transient read failures can still yield null values. |
| `common` | boolean | True when the field belongs to the default common view. |
| `groups` | string[] | `-s`/`-H` logical column groups that include the field. |

Fields are emitted in human reading order, scope by scope: package fields
first (`Pkg`, `Freq`, `Busy%`, `Idle%`, `IOWait%`, `CPUs`), then summary common
fields (`Freq`, `Uncore00`, `Uncore01`, `Uncore02`, `Uncore03`, `Busy%`, `IPC`,
`power00`–`power05`, `temp0`–`temp15` (static labels `temp1`–`temp16`),
`LPI-0..7`), summary uncommon fields (`Idle%`, `IOWait%`, `TotlBusy%`,
`AnyBusyMin%`, `AnyBusyMax%`, `CtxSw`, `IRQs`, `SoftIRQs`),
then CPU common fields (`Pkg`, `Core`, `Node`, `Freq`, `Min`, `Max`, `Governor`,
`Boost`, `Busy%`, `IPC`, `LPI-0..7`) and CPU uncommon fields (`LPI usage 0..7`,
`Idle%`, `IOWait%`, `IRQ`). Package fields are not common. The current registry
has 80 fields (55 common): package 6, summary 45 (37 common, 8 uncommon), and
CPU 29 (18 common, 11 uncommon). There are 17 PMU events, 15 groups, and 9
notes. In field order, `any_busy_max_percent` is followed directly by
`ctx_switches` (the removed `mem_bw` no longer sits between them).

Each `groups[]` entry carries `name`, `aliases`, `description`,
`field_group`, `row_group`, `enables_cpu_rows`, `included_in_all`, and `opt_in`.
`enables_cpu_rows` is true for `cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, and `ipc`. Groups that select CPU rows
(`cpu`, `core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`,
`sysstat`, `ipc`) add CPU rows; `-S` suppresses CPU/package rows and keeps
summary-only fields. `cpu` is the CPU-only common shortcut (so `-S -s cpu` has
no summary fields and fails startup); `power`, `temp`, and `uncore` remain
summary-only: `power` selects all `power00`–`power05` fields, and
`uncore` (aliases `uncore` and `uncore_freq`) selects all four
`uncore00`–`uncore03` summary-only UID fields
(`groups: ["freq", "uncore"]`). `sysstat` (alias `irq`) selects summary
CtxSw/IRQs/SoftIRQs plus per-CPU IRQ rows; `cpu_irq` selects the exact CPU IRQ
field. `cpu_irq` requires a readable `/proc/interrupts` header containing the CPU
column and at least one complete per-CPU count row; otherwise only that CPU's IRQ
is unavailable. The summary busy bounds use only valid selected CPUs; if no valid
selected CPU exists, all three fields are unavailable (`null`/empty).
There is no `membw` group and no `membw`/`mem` alias: `-s membw`, `-s mem`,
`-s mem_bw`, `-H membw`, and `-s all,membw` are unknown column group/field
items. `uncore`, `power`, `temp`, and `sysstat` have `included_in_all: true`
and `opt_in: false`; `pmu` has `included_in_all: false` and `opt_in: true`;
`all` has
`included_in_all: false` and `enables_cpu_rows: false`. `uncore` has
`field_group: "uncore"`, `enables_cpu_rows: false`, `included_in_all: true`,
and `opt_in: false`; `power` has `field_group: "power"`,
`enables_cpu_rows: false`, `included_in_all: true`, and `opt_in: false`, with
alias `power` and fields `power00`–`power05` (`groups: ["power"]`). `temp` has
`field_group: "temp"`, `enables_cpu_rows: false`, `included_in_all: true`, and
`opt_in: false`, with alias `temp` and fields `temp0`–`temp15`
(`groups: ["temp"]`).

`common` marks the default views and is a required boolean in the list schema;
consumers should use it instead of hard-coding the current field set. CLI
selection is declarative and order-independent: every `-s`/`--show` token joins
one union, `-H`/`--hide` always subtracts from the final selection, and there is
no first-`-s` reset, no restore by a later `-a`/`-s`, and no order-sensitive
`-H all` recovery. The relevant views and metadata are:

- default: common SUM fields only (37 static; at runtime about 21 + discovered
  temperature sensors, or 21 base columns with no temperature sensors);
  `-S`/`--summary`: summary-only common SUM;
- `-S -a`/`-S --all`/`-S -s all`: all 45 summary fields (37 common and 8
  uncommon) with no CPU/package rows;
- `--with-cpu` (long-only, no short option): with no explicit `-s`, common SUM
  plus the 18 common CPU fields/rows and no package rows; with explicit `-s`,
  selected fields plus the 18 common CPU fields/rows and no common SUM added;
  package rows follow the selection; `-S --with-cpu` equals the common SUM view;
- `-s cpu`: the 18 common CPU columns only (the `-s cpu` shortcut); `-S -s cpu`
  is an empty-selection error;
- `-a`/`--all` and `-s all`: the full view of all 80 registered fields plus
  package and CPU rows; raw PMU remains explicit via `-p`/`-I` or `-s pmu`;
  `--with-cpu` is not an alias for `-a`, and `--all` is valid; there is no
  `membw` group or `mem` alias, and `-s membw`/`-s mem`/`-s mem_bw`/`-H membw`/
  `-s all,membw` are unknown items;
- groups that select CPU rows (`cpu`, `core`, `numa`, `freq`, `freq-config`,
  `idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`): add CPU rows unless `-S` is
  used; `-s freq`, `-s idle`, `-s pmu`, `-s sysstat`, and `-s ipc` are
  row-enabling examples, and `-s freq,idle` is not summary-only;
- `-s idle` includes the summary `total_busy_percent`, `any_busy_min_percent`,
  and `any_busy_max_percent` fields; `-s sysstat` includes summary
  CtxSw/IRQs/SoftIRQs and CPU `irq`; `-s cpu_irq` selects only CPU `irq`;
  `-s IRQ` resolves to the `sysstat` group because group aliases precede labels;
- `-s freq` includes all four uncore UID fields; `-s uncore` and `-s uncore_freq`
  select all four summary-only UID fields, `-s uncore00` selects one, and
  `-H uncore` hides all four while leaving summary/CPU `Freq` untouched;
  `-H freq` hides `Freq` and all four UID fields; `uncore_freq` is a group
  alias, not a field ID;
- `-s power` and `-s power00` select all or one power meter field; `-H power`
  hides all power meter fields while leaving other summary columns untouched;
  `energy` is not a group or field, so `-s energy`/`-H energy` are unknown
  items and `-J`/`--joules` are unrecognized options;
- `-s temp` selects all 16 summary-only `temp0`–`temp15` fields (absent slots
  stay hidden), `-s temp0` selects one, and `-H temp` hides all temperature
  fields; the former `temp_vdie0`–`temp_vdie3` field IDs are removed, so
  `-s temp_vdie0` is an unknown item; `-H temp` leaves other summary columns
  untouched;
- `-p`/`-I` append raw PMU
  columns and, without an explicit `-s`, include common CPU rows. A custom `-p`
  list naming both literal `cycles` and `instructions` (optional spaces around
  commas) also enables IPC where IPC fields are selected (for example in the
  default common view), while raw columns remain shown and no extra events are
  added; `-p cycles`, `-p instructions`, and `-p 0x11,instructions` do not
  enable IPC. `-I` or explicit IPC selection completes the baseline pair;
  `-s pmu` selects raw PMU (default `cycles,instructions` unless `-p` is custom);
- `-H` always subtracts, regardless of order. `-H cpu` removes CPU rows and all
  CPU fields; `-H pkg` removes package rows, all package fields, and CPU `Pkg`;
  `-H pmu` hides raw PMU while keeping IPC fields; `-H ipc` hides IPC fields
  while keeping raw PMU; `-H uncore` hides the four uncore UID fields while
  keeping `Freq`; `-H power` hides the power meter fields while keeping `Freq`;
  `-H all` clears every field and raw PMU column and
  normal sampling fails with `runtime.no_output_columns`, even with `-a`, `-s`,
  `-I`, or `-p` (structurally empty selections fail during argument
  resolution; selections that can become empty only after discovery fail the
  startup check after discovery). `--list`, `--probe`, and `-D` ignore view
  selection;
- `-c`/`--cpu` filters sampling resources and CPU-derived SUM values. It accepts
  real IDs/ranges (`0,1,4-7` or `0..3`) or standalone `core`/`package` keywords
  selecting the first online CPU per core/package in ascending CPU ID order from Linux
  sysfs topology; keyword resolution is deferred to inventory initialization,
  re-resolved on hotplug, and `-c core` is accepted during parsing for `--list`
  but sampling fails with `cpu.keyword_topology` when topology is unreadable.

Note 2 of the list metadata covers declarative/union selection, `-a`/`--all`/
`-s all` selecting all registered fields and package rows, `--with-cpu`, `-S`,
`-H` (including `-H all`), and CPU-row groups. Note 5 covers raw PMU via
`-p`/`-I`/`-s pmu`; note 7 covers `included_in_all`/`opt_in` and that `pmu` stays
opt-in; note 8 covers common defaults, `--with-cpu`, and `-a`/`--all`/`-s all`
including every registered field and package rows while raw PMU stays explicit.
These metadata/CLI semantics remain within list v2, so
`list_schema_version` stays 2; `armstat-list-v2.schema.json` does not hard-code
field IDs or group names, so it remains valid for the `uncore`, `power`, and
`temp` groups and the `uncore00`–`uncore03`/`power00`–`power05`/`temp0`–`temp15`
fields without a structural version bump. There is no `membw` group or `mem_bw`
field in list v2. The interval
schema is regenerated for the same registry changes (`summary.uncore_freq`,
`summary.power_mw`, and `summary.energy_joules` removed; `summary.uncore00`–
`summary.uncore03` and `summary.power00`–`summary.power05` added), again for
the temperature change (`summary.temp0`–`summary.temp3` extended to
`summary.temp0`–`summary.temp15`, adding `summary.temp4`–`summary.temp15`), and
again for the MemBW removal (`summary.mem_bw` removed, with
`any_busy_max_percent` followed directly by `ctx_switches`) while
`schema_version` stays 9; the P1 fields remain additive interval v9 properties.
Probe schema 2 is regenerated for the additive `uncore_frequency.devices` and
`package_power.meters` arrays without a version bump, and again with
`memory_bandwidth` removed from `required` and `properties` while
`probe_schema_version` stays 2. `--list` text marks common fields with a
leading `*`, prints the legend `* marks default/common fields (same as JSON
"common": true).`, and its footer states that `-a`/`--all`/`-s all` select all
registered fields and package rows while raw PMU remains explicit.

`list_schema_version` remains 2: `common`, the human-readable field order, and
the default-view semantics are metadata within the v2 list contract. The
interval schema follows the registry's field order for its property definitions,
but JSON object member order is not semantically significant to validators.

### Probe

```python
import json, subprocess
from jsonschema import Draft202012Validator

schema = json.load(open("schemas/armstat-probe-v2.schema.json", encoding="utf-8"))
data = json.loads(
    subprocess.check_output(["armstat", "--probe", "-f", "json"], text=True)
)
Draft202012Validator(schema).validate(data)
```

Probe text output is not JSON and is not validated by this schema. Probe JSON
top-level objects are `cpu`, `idle`, `busy_source`, `cpufreq`,
`uncore_frequency`, `package_power`, `temperature`, and `pmu`, alongside
top-level scalars such as `probe_schema_version`, identity fields, `euid`,
`perf_event_paranoid`, and `nohz_full_cpus`. Probe schema version stays 2, but
the `memory_bandwidth` object/section and the `mem_bw_supported`,
`mem_bw_source`, `mem_bw_candidates`, `mem_bw_candidate_N`, and `mem_bw_note`
text keys are removed, and probe text has no memory-bandwidth section. The
updated schema is strict
(`additionalProperties: false`): old probe JSON that still contains
`memory_bandwidth` fails validation against it, and new probe JSON fails older
schema copies that require `memory_bandwidth`. Consumers must stop requiring
`memory_bandwidth` and validate against the updated schema. In probe JSON,
nullable identity, source, device, sensor, PMU, and errno fields may be
`null`; `uncore_frequency.device` and `mhz` are always present: `device` is
`null` when no UID source is discovered, and `mhz` is `null` when the first
available UID's `cur_freq` is unreadable. Candidate arrays and temperature sensor arrays contain at most 16
entries, while `candidate_count`/`sensor_count` may report a larger total.
`uncore_frequency.devices` is an array of at most four `{uid, device, mhz}`
objects in ascending UID order: `uid` is a two-digit string, `device` is non-empty,
and `mhz` is a number or `null`. It is additive within probe schema 2 alongside
the retained `supported`, `device`, `mhz`, `candidate_count`, and `candidates`.
Text probe prints `uncore_device_<i>_uid`, `uncore_device_<i>_device`, and
`uncore_device_<i>_mhz` for each discovered entry (`i` is the array index, not
the UID; `mhz` prints `unavailable` when unreadable).
`package_power.meters` is an array of at most six `{index, label, source, mw}`
objects in slot order: `index` is 0–5, `label` and `source` are non-empty
strings, and `mw` is a number or `null`. It is additive within probe schema 2
alongside the retained `available` (true when at least one meter `mw` is
readable), `mw`/`source` (first readable meter, lowest index, not a sum),
`candidate_count`, and `candidates`; the former
`package_power_note` ambiguity note is removed because multiple meters are
normal. Text probe prints `power_meter_<i>_index`, `power_meter_<i>_label`,
`power_meter_<i>_source`, and `power_meter_<i>_mw` for each discovered meter
(`i` is the array/slot index 0–5; `_mw` prints `unavailable` when unreadable).
`temperature` has `policy` (always `sensors`), `sensor_count`, `per_core_power`
(boolean), and `sensors`, an array of at most 16 `{slot, label, source, path,
value_mc}` objects in ascending slot order (`value_mc` is an integer or `null`).
`source` is `thermal_zone` or `hwmon`. `label` follows the discovery rules:
thermal `type` (fallback `thermal_zoneN`) first, then hwmon `tempM_label`
(fallback `tempM`, no `<chip>/` prefix), with `#2`-style suffixes for duplicate
labels; it is the discovered label before summary-header sanitization.
`sensor_count` counts present sensors, not the slot span. Text probe prints
`temperature_policy`, `temp_sensors`, `per_core_power`, and
`temp_sensor_<i>_slot`/`_label`/`_source`/`_path`/`_value_mc` for each sensor.
`pmu.cycles_errno`/`cycles_error` and `pmu.requested_errno`/`requested_error`
are populated together or are both `null`; `pmu.requested_open` may be `null`
when the open result is unavailable. When `pmu.requested_events` is `null`,
the requested-open, errno, and error fields are also `null`.

### Diagnostics (`--diagnostics=json`)

With `--diagnostics=json`, armstat emits one JSON object per line on stderr
and the run ends with a `"level": "result"` record. Stdout remains the normal
command output, so separate the streams when validating. In command mode the
child's stderr shares stderr unless statistics are redirected with `-o FILE`;
child output is not a diagnostic record and can interleave with these lines.

```python
import json, subprocess
from jsonschema import Draft202012Validator

schema = json.load(
    open("schemas/armstat-diagnostics-v1.schema.json", encoding="utf-8")
)
validator = Draft202012Validator(schema)
result = subprocess.run(
    ["armstat", "--diagnostics=json", "--list", "-f", "json"],
    capture_output=True, text=True,
)
for line in result.stderr.splitlines():
    if line.strip():
        validator.validate(json.loads(line))
```

CLI parse errors are emitted as structured records in JSON mode, for example
`cli.unrecognized_option` (with a `next` spelling suggestion when available),
`cli.missing_option_argument`, and `cli.unexpected_option_argument`, followed by
the result record. Empty selections report `runtime.no_output_columns` (during
argument resolution for structurally empty selections, or after discovery for
selections that can become empty only then). Text mode prints concise two-line
Error/Next messages for unknown options instead of the full help.

Diagnostic shapes are:

- `error`: `code`, `message`, and `next` (string or null);
- `warning`: `code` and `message`;
- `info`/`debug`: `message`;
- `result`: `status` (`ok`, `error`, `interrupted`), `exit_code`, `mode`,
  `requested_intervals`, `emitted_intervals`, `complete`, and `interrupted_by`.

The result fields use `null` for not-applicable values (`requested_intervals`,
`emitted_intervals`, `complete`) and for no interruption
(`interrupted_by`). Interval capture modes (`interval` and `bundle`) populate
the interval counters; other modes (`command`, `list`, `probe`, `dump-raw`,
`help`, `version`, and CLI errors) keep them `null`.

### Evidence manifest

`armstat --bundle DIR` writes `manifest.json` only after bundle initialization
and sidecar creation succeed. The manifest records `capture`, probe/fields
sidecar metadata, the original command line, and final status:

```python
import json
from jsonschema import Draft202012Validator

schema = json.load(
    open("schemas/armstat-manifest-v1.schema.json", encoding="utf-8")
)
Draft202012Validator(schema).validate(
    json.load(open("evidence/manifest.json", encoding="utf-8"))
)
```

`capture.schema_version` is `9` for JSON/NDJSON/CSV captures and `null` for
text captures. `status` is `ok`, `error`, or `interrupted`. `probe` and
`fields` sidecars are only declared after they succeed and therefore have
`"status": "ok"` when a manifest exists.

## Schema design and limits

- Fixed-shape objects use `additionalProperties: false` so misspelled or
  unknown fields fail validation. Dynamic PMU maps intentionally allow any
  event name, with non-negative integer values. Adding a field or section is a
  schema contract change: regenerate the schemas (and bump the relevant
  contract version if the change is incompatible).
- List v2 and interval v9 are generated from the live `--list -f json` field
  registry. The list schema validates the registry structure (group metadata
  including `enables_cpu_rows`, field and PMU metadata, notes, and each field's
  `common` boolean); it does not hard-code the current field IDs, counts,
  `common` values, or `enables_cpu_rows` values, so a v2-compatible metadata
  addition can validate, but the interval schema must be regenerated for new
  fields to be accepted in interval exports (as done for the P1 additions).
  Field order is metadata, not a schema constraint; the generated interval
  property order follows the registry's human reading order. Removing a
  property or section is also a contract change: the MemBW removal regenerated
  interval v9 and probe v2 within their existing version numbers, and the strict
  schemas reject older documents that still carry the removed properties.
- The schemas validate JSON shape and version/nullability rules, not metric
  arithmetic, cross-field formulas, candidate-count consistency, timestamp
  agreement, or platform behavior. `jsonschema`'s optional `format` keyword is
  not relied on; timestamp shape is checked with patterns.
- `armstat` JSON exports may omit sections or selected fields; consumers must
  use the list metadata and handle `null` values. The interval schema allows
  subsets and nulls but still requires interval metadata and row identities.
  P1 added `summary.total_busy_percent`, `summary.any_busy_min_percent`,
  `summary.any_busy_max_percent`, and `cpus[].irq`; the later CLI refactor did
  not change interval fields. The uncore UID change replaces
  `summary.uncore_freq` with `summary.uncore00`–`summary.uncore03`, the
  power change removes `summary.power_mw`/`summary.energy_joules` and adds
  `summary.power00`–`summary.power05`, the temperature change extends
  `summary.temp0`–`summary.temp3` to `summary.temp0`–`summary.temp15` (adding
  `summary.temp4`–`summary.temp15`), and the MemBW removal deletes
  `summary.mem_bw` (so `any_busy_max_percent` is followed directly by
  `ctx_switches`), so the interval schema is regenerated while `schema_version`
  stays 9. Because the interval schema is strict
  (`additionalProperties: false`), old exports that still carry
  `summary.mem_bw` fail validation against the updated schema; new exports omit
  it. The list schema is structurally unchanged (it does not hard-code field IDs
  or group names), so list v2 remains valid for the `uncore`, `power`, and
  `temp` groups and their field metadata, and list metadata has no `membw`
  group or `mem_bw` field; `list_schema_version` stays 2. Probe schema 2 is
  regenerated for the additive `uncore_frequency.devices` and
  `package_power.meters` arrays, and then with `memory_bandwidth` removed from
  `required` and `properties` while `probe_schema_version` stays 2: old probe
  JSON containing `memory_bandwidth` fails the updated strict schema, and new
  probe JSON fails older schema copies that require `memory_bandwidth`, so
  consumers must stop requiring it and validate against the updated schema.
  MemBW was removed because it depended on a non-mainline, vendor-BSP-specific
  `/sys/class/memory/mem*/mem_bytes_read` interface (read-only and unsuitable
  for multi-instance `unique`), and mainline DDRC/CMN PMU alternatives are not
  implemented.
  Regenerate the interval schema whenever registry fields or order change;
  regenerate the list schema when list metadata descriptions/notes change.
- Probe, diagnostics, and manifest schemas are defined in the generator rather
  than derived from `--list`. Update the generator's static templates if those
  contracts change. Probe text, diagnostics text, CSV, and raw snapshots are
  outside these JSON schemas.
- The diagnostics schema validates each JSON Lines record independently; it
  cannot require that stderr contains a result line, nor can it validate that
  stdout/stderr were not mixed by the caller.
- A failed `--bundle` run (for example a host where probe cannot initialize)
  may clean up the partial directory and therefore produce no `manifest.json`;
  the manifest schema validates the document only when one is written.
- Manifest `capture.complete` and `status` reflect the writer's final result;
  the schema checks their types and allowed values rather than re-deriving
  capture completeness from `requested_intervals` and `emitted_intervals`.

## Generator

`scripts/generate_schemas.py` is pure standard-library Python. It reads list
metadata from an armstat binary or a captured list JSON and writes all five
schemas deterministically. Probe, diagnostics, and manifest schemas are static
templates in the script.

```sh
# from the repository root; binary may be an isolated build
python3 scripts/generate_schemas.py --armstat /tmp/armstat-build/armstat

# or use previously captured `armstat --list -f json` output
python3 scripts/generate_schemas.py --list-json /tmp/armstat-list.json

# write to another directory
python3 scripts/generate_schemas.py --list-json /tmp/armstat-list.json \
  --out-dir /tmp/generated-schemas

# verify the checked-in schemas match the generator without writing
python3 scripts/generate_schemas.py --list-json /tmp/armstat-list.json --check
```

Defaults: `--armstat ./armstat` and `--out-dir schemas/` (resolved relative to
the repository root when `--out-dir` is omitted). `--armstat` and `--list-json`
are mutually exclusive; if neither is supplied the default `./armstat` binary
is run with `--list -f json`. The generator requires `list_schema_version: 2`
and validates the list metadata before writing, including the required boolean
`common` flag on every field; it refuses mismatched versions or inconsistent
`scope`/`json_path` mappings. It exits nonzero on errors and `--check` exits
nonzero if any generated schema differs from disk. The generator does not write
or update this README.
