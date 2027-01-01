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
refactor.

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
fields (`Freq`, `UncoreFreq`, `Busy%`, `IPC`, `Power`, `Temp0-3`,
`LPI-0..7`), summary uncommon fields (`Idle%`, `IOWait%`, `TotlBusy%`,
`AnyBusyMin%`, `AnyBusyMax%`, `Energy`, `MemBW`, `CtxSw`, `IRQs`, `SoftIRQs`),
then CPU common fields (`Pkg`, `Core`, `Node`, `Freq`, `Min`, `Max`, `Governor`,
`Boost`, `Busy%`, `IPC`, `LPI-0..7`) and CPU uncommon fields (`LPI usage 0..7`,
`Idle%`, `IOWait%`, `IRQ`). Package fields are not common. The current registry
has 62 fields (35 common): package 6, summary 27 (17 common, 10 uncommon), and
CPU 29 (18 common, 11 uncommon). There are 17 PMU events, 16 groups, and 9
notes.

Each `groups[]` entry carries `name`, `aliases`, `description`,
`field_group`, `row_group`, `enables_cpu_rows`, `included_in_all`, and `opt_in`.
`enables_cpu_rows` is true for `cpu`, `core`, `numa`, `freq`, `freq-config`,
`idle`, `idle-usage`, `pmu`, `sysstat`, and `ipc`. Groups that select CPU rows
(`cpu`, `core`, `numa`, `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`,
`sysstat`, `ipc`) add CPU rows; `-S` suppresses CPU/package rows and keeps
summary-only fields. `cpu` is the CPU-only common shortcut (so `-S -s cpu` has
no summary fields and fails startup); `power`, `temp`, `membw`, and `energy`
remain summary-only. `sysstat` (alias `irq`) selects summary
CtxSw/IRQs/SoftIRQs plus per-CPU IRQ rows; `cpu_irq` selects the exact CPU IRQ
field. `cpu_irq` requires a readable `/proc/interrupts` header containing the CPU
column and at least one complete per-CPU count row; otherwise only that CPU's IRQ
is unavailable. The summary busy bounds use only valid selected CPUs; if no valid
selected CPU exists, all three fields are unavailable (`null`/empty).
`membw` has `included_in_all: true` and `opt_in: false`; `pmu` has
`included_in_all: false` and `opt_in: true`; `all` has
`included_in_all: false` and `enables_cpu_rows: false`.

`common` marks the default views and is a required boolean in the list schema;
consumers should use it instead of hard-coding the current field set. CLI
selection is declarative and order-independent: every `-s`/`--show` token joins
one union, `-H`/`--hide` always subtracts from the final selection, and there is
no first-`-s` reset, no restore by a later `-a`/`-s`, and no order-sensitive
`-H all` recovery. The relevant views and metadata are:

- default: common SUM fields only (17); `-S`/`--summary`: summary-only common SUM;
- `--with-cpu` (long-only, no short option): with no explicit `-s`, common SUM
  plus the 18 common CPU fields/rows and no package rows; with explicit `-s`,
  selected fields plus the 18 common CPU fields/rows and no common SUM added;
  package rows follow the selection; `-S --with-cpu` equals the common SUM view;
- `-s cpu`: the 18 common CPU columns only (the `-s cpu` shortcut); `-S -s cpu`
  is an empty-selection error;
- `-a`/`--all` and `-s all`: the full view of all 62 registered fields, including
  MemBW, plus package and CPU rows; raw PMU remains explicit via `-p`/`-I` or
  `-s pmu`; `-s all,membw` is redundant but accepted; `--with-cpu` is not an
  alias for `-a`, and `--all` is valid;
- groups that select CPU rows (`cpu`, `core`, `numa`, `freq`, `freq-config`,
  `idle`, `idle-usage`, `pmu`, `sysstat`, `ipc`): add CPU rows unless `-S` is
  used; `-s freq`, `-s idle`, `-s pmu`, `-s sysstat`, and `-s ipc` are
  row-enabling examples, and `-s freq,idle` is not summary-only;
- `-s idle` includes the summary `total_busy_percent`, `any_busy_min_percent`,
  and `any_busy_max_percent` fields; `-s sysstat` includes summary
  CtxSw/IRQs/SoftIRQs and CPU `irq`; `-s cpu_irq` selects only CPU `irq`;
  `-s IRQ` resolves to the `sysstat` group because group aliases precede labels;
- `-J` adds `energy_joules` to any selected view; `-p`/`-I` append raw PMU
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
  while keeping raw PMU; `-H all` clears every field and raw PMU column and
  normal sampling fails with `runtime.no_output_columns`, even with `-a`, `-s`,
  `-J`, `-I`, or `-p` (structurally empty selections fail during argument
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
`-s all` including MemBW, `--with-cpu`, `-S`, `-H` (including `-H all`), and
CPU-row groups. Note 5 covers raw PMU via `-p`/`-I`/`-s pmu`; note 7 covers
`included_in_all`/`opt_in` and MemBW in all; note 8 covers common defaults,
`--with-cpu`, and `-a`/`--all`/`-s all` including MemBW while raw PMU stays
explicit. These metadata/CLI semantics remain within list v2, so
`list_schema_version` stays 2; `armstat-list-v2.schema.json` is regenerated for
updated descriptions/notes/group metadata without a structural version bump.
The interval schema is unchanged by this CLI refactor; the P1 fields remain
additive interval v9 properties. `--list` text marks common fields with a
leading `*`, prints the legend `* marks default/common fields (same as JSON
"common": true).`, and its footer states that `-a`/`--all`/`-s all` include
MemBW and package rows while raw PMU remains explicit.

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

Probe text output is not JSON and is not validated by this schema. In probe
JSON, optional identity, source, device, sensor, PMU, and errno fields may be
`null`; candidate arrays and temperature sensor arrays contain at most 16
entries, while `candidate_count`/`sensor_count` may report a larger total.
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
  property order follows the registry's human reading order.
- The schemas validate JSON shape and version/nullability rules, not metric
  arithmetic, cross-field formulas, candidate-count consistency, timestamp
  agreement, or platform behavior. `jsonschema`'s optional `format` keyword is
  not relied on; timestamp shape is checked with patterns.
- `armstat` JSON exports may omit sections or selected fields; consumers must
  use the list metadata and handle `null` values. The interval schema allows
  subsets and nulls but still requires interval metadata and row identities.
  P1 added `summary.total_busy_percent`, `summary.any_busy_min_percent`,
  `summary.any_busy_max_percent`, and `cpus[].irq`; the later CLI refactor did
  not change interval fields. Regenerate the interval schema whenever registry
  fields or order change; regenerate the list schema when list metadata
  descriptions/notes change (as done for this CLI refactor).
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
