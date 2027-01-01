# armstat JSON Schemas

These Draft 2020-12 schemas describe the machine-readable JSON documents and JSON
Lines records produced by `armstat` and its evidence mode. They validate structural
contracts: field names, selected-field subsets, nullability, identities, and
version constants. CSV and text output are separate formats and are not covered
here. Field semantics, selection rules, and probe/list contracts are in
[the reference](../docs/REFERENCE.md).

## Files and versions

| Schema file | Validates | Version constraint | Shape |
|---|---|---|---|
| `armstat-list-v2.schema.json` | `armstat --list -f json` | `list_schema_version: 2` | One JSON document |
| `armstat-interval-v9.schema.json` | One interval export object | `schema_version: 9` | Single object; see below |
| `armstat-probe-v2.schema.json` | `armstat --probe -f json` | `probe_schema_version: 2` | One JSON document |
| `armstat-diagnostics-v1.schema.json` | One diagnostic line from `--diagnostics=json` on stderr | `diagnostic_schema_version: 1` | One JSON object per line |
| `armstat-manifest-v1.schema.json` | `manifest.json` from `--bundle DIR` | `manifest_schema_version: 1` | One JSON document |

Filenames carry the major contract version; each schema also enforces its version
constant, so a document from a different version is rejected rather than silently
accepted.

## Interval JSON: arrays, NDJSON, and the single-object schema

`armstat-interval-v9.schema.json` intentionally describes **one interval object**,
not the enclosing array:

- `armstat -f json` writes a JSON array of interval objects; an empty capture is
  `[]`.
- `armstat -f ndjson` writes one interval object per line, with no enclosing array.
  Each non-empty line is a complete interval object; an empty capture writes no
  lines.
- Command-mode JSON uses the same object and is not special-cased by this schema.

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

The object requires metadata keys `schema_version`, `interval`, `duration_us`,
`timestamp`, `timestamp_ns`, and `timestamp_iso`. Sections are optional and may
contain any selected subset:

- `summary`: selected summary-scope fields. Numeric, string, and boolean fields may
  be `null` when unavailable. `pmu` is optional and is either `null` or a dynamic
  object mapping runtime PMU event names to non-negative integers; an empty object
  is valid.
- `packages[]`: each row requires integer `package` identity and may contain selected
  package fields; selected values may be `null`.
- `cpus[]`: each row requires real Linux CPU integer `cpu` identity and may contain
  selected CPU fields plus optional `pmu` (same dynamic rules as summary).

`packages[].package` and `cpus[].cpu` are identities and are not nullable.
`timestamp_iso` must carry nine fractional digits and an RFC 3339 offset (or `Z`).
JSON paths and types for selected fields come from the registry emitted by
`armstat --list -f json`; the interval schema is generated from that registry.
Summary temperature slots are `temp0`–`temp15` (each number or `null`); interval
JSON/CSV carry only numeric values, while slot, label, source, and path are probe
metadata (`--probe`, `-D`).

For example, a selected summary section may include any subset of temperature slots;
discovered but unreadable slots are `null`, and absent slots are omitted:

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

The schema defines all 16 optional properties `summary.temp0`–`summary.temp15`; it
does not encode runtime sensor labels or discovery order.

## Validation examples

Examples assume the Python `jsonschema` package (4.x with Draft 2020-12 support) is
importable. If installed privately, put that directory on `PYTHONPATH` first.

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

List v2 carries generated `groups`, `fields`, `pmu_events`, and nine notes. The list
schema validates structure, not hard-coded field IDs, counts, common values, or group
roles. The current registry has 80 fields (55 common), 15 groups, 17 PMU events, and
9 notes; field order, common defaults, and selection rules are in
[column selection](../docs/REFERENCE.md#column-selection). Consumers should use
`common` and `groups` from emitted metadata rather than hard-coding.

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

Probe text is not JSON and is not validated here. Probe JSON top-level objects are
`cpu`, `idle`, `busy_source`, `cpufreq`, `uncore_frequency`, `package_power`,
`temperature`, and `pmu`, plus scalars such as `probe_schema_version`, identity
fields, `euid`, `perf_event_paranoid`, and `nohz_full_cpus`. The schema is strict
(`additionalProperties: false`). `uncore_frequency.devices` is at most four
`{uid, device, mhz}` objects in ascending UID order; `package_power.meters` is at
most six `{index, label, source, mw}` objects in slot order; `temperature` has
`policy` (`sensors`), `sensor_count`, `per_core_power`, and up to 16
`{slot, label, source, path, value_mc}` sensors. `pmu.cycles_errno`/`cycles_error`
and `pmu.requested_errno`/`requested_error` are populated together or both `null`;
`requested_open` may be `null` when unavailable. Text field names, candidate rules,
and removed fields are in
[probe and list contracts](../docs/REFERENCE.md#probe-and-list-contracts).

### Diagnostics (`--diagnostics=json`)

With `--diagnostics=json`, armstat emits one JSON object per line on stderr and ends
with a `"level": "result"` record. Stdout remains normal command output, so separate
the streams when validating. In command mode child stderr shares stderr unless
statistics are redirected with `-o FILE`; child output is not a diagnostic record.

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

Diagnostic shapes: `error` (`code`, `message`, `next` string or null), `warning`
(`code`, `message`), `info`/`debug` (`message`; debug requires `-d`), and `result`
(`status` `ok`/`error`/`interrupted`, `exit_code`, `mode`,
`requested_intervals`, `emitted_intervals`, `complete`, `interrupted_by`). Result
fields use `null` for not-applicable values and for no interruption. Interval
capture modes (`interval`, `bundle`) populate counters; other modes keep them
`null`. CLI parse errors are emitted as structured records (`cli.unrecognized_option`,
`cli.missing_option_argument`, `cli.unexpected_option_argument`) followed by the
result; empty selections report `runtime.no_output_columns`. See
[structured diagnostics](../docs/REFERENCE.md#structured-diagnostics).

### Evidence manifest

`armstat --bundle DIR` writes `manifest.json` only after bundle initialization and
sidecar creation succeed. The manifest records the capture, probe/fields sidecars,
original command line, and final status:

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

`capture.schema_version` is `9` for JSON/NDJSON/CSV captures and `null` for text.
`status` is `ok`, `error`, or `interrupted`. `probe` and `fields` sidecars are only
declared after they succeed, so they have `"status": "ok"` when a manifest exists.
Full manifest fields and failure lifecycle are in
[evidence bundles](../docs/REFERENCE.md#evidence-bundles-and-automation).

## Schema design and limits

- Fixed-shape objects use `additionalProperties: false`, so misspelled or unknown
  fields fail validation. Dynamic PMU maps intentionally allow any event name with
  non-negative integer values. Adding a field or section is a schema contract
  change: regenerate schemas and bump the relevant contract version if incompatible.
- List and interval schemas are generated from the live `--list -f json` registry.
  The list schema validates registry structure (group metadata, field/PMU metadata,
  notes, `common` boolean) but does not hard-code field IDs, counts, common values,
  or group roles. The interval schema must be regenerated for new fields or reading
  order changes; field order is metadata, not a schema constraint, though generated
  interval properties follow registry order.
- Schemas validate JSON shape and version/nullability rules, not metric arithmetic,
  cross-field formulas, candidate-count consistency, timestamp agreement, or
  platform behavior; timestamp shape uses patterns.
- Exports may omit sections or selected fields; consumers must use list metadata and
  handle `null`. The interval schema allows subsets and nulls but still requires
  interval metadata and row identities.
- Probe, diagnostics, and manifest schemas are static templates in the generator,
  not derived from `--list`. Probe text, diagnostics text, CSV, and raw snapshots
  are outside these JSON schemas.
- The diagnostics schema validates each JSON Lines record independently; it cannot
  require a result line or prove stdout/stderr separation. A failed `--bundle` may
  clean up the directory and produce no manifest; when a manifest exists, its
  `status` and `capture.complete` are the writer's recorded result, not re-derived
  by the schema.
- `jsonschema` validation is optional; collection, MCP, and generation use only the
  Python standard library.

## Versioning and compatibility

Current contracts are interval v9, list v2, probe v2, diagnostics v1, and manifest
v1. Uncore/power/temperature/MemBW changes regenerated interval v9 and probe v2
within existing versions; list v2 stayed structurally valid because it does not
hard-code names. Interval v9 has `summary.uncore00`–`03`, `summary.power00`–`05`,
and `summary.temp0`–`15`, with no `summary.mem_bw`, `summary.uncore_freq`,
`summary.power_mw`, or `summary.energy_joules`; probe v2 has
`uncore_frequency.devices` and `package_power.meters`, with no `memory_bandwidth`
or `mem_bw_*`. Strict shapes mean old exports with removed properties fail updated
schemas, and new probe JSON fails older copies requiring `memory_bandwidth`;
consumers must validate against current schemas and tolerate absent removed fields.
Regenerate with `make schemas`; verify with `make schema-check`.

## Generator

`scripts/generate_schemas.py` is pure standard-library Python. It reads list
metadata from an armstat binary or captured list JSON and writes all five schemas
deterministically. Probe, diagnostics, and manifest schemas are static templates in
the script.

```sh
# from the repository root; binary may be an isolated build
python3 scripts/generate_schemas.py --armstat /tmp/armstat-build/armstat

# or use previously captured `armstat --list -f json` output
python3 scripts/generate_schemas.py --list-json /tmp/armstat-list.json

# write to another directory
python3 scripts/generate_schemas.py --list-json /tmp/armstat-list.json \
  --out-dir /tmp/generated-schemas

# verify checked-in schemas match the generator without writing
python3 scripts/generate_schemas.py --list-json /tmp/armstat-list.json --check
```

Defaults: `--armstat ./armstat` and `--out-dir schemas/` (resolved relative to the
repository root when omitted). `--armstat` and `--list-json` are mutually exclusive;
if neither is supplied, `./armstat --list -f json` is used. The generator requires
`list_schema_version: 2`, validates list metadata (including the required boolean
`common` flag), refuses mismatched versions or inconsistent `scope`/`json_path`
mappings, exits nonzero on errors, and with `--check` exits nonzero if any generated
schema differs from disk. It does not write or update this README.
