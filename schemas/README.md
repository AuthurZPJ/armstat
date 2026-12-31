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
registry.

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
  registry. The list schema validates the registry structure (group, field, PMU
  metadata, notes); it does not hard-code the current field IDs or counts, so a
  v2-compatible metadata addition can validate, but the interval schema must be
  regenerated for new fields to be accepted in interval exports.
- The schemas validate JSON shape and version/nullability rules, not metric
  arithmetic, cross-field formulas, candidate-count consistency, timestamp
  agreement, or platform behavior. `jsonschema`'s optional `format` keyword is
  not relied on; timestamp shape is checked with patterns.
- `armstat` JSON exports may omit sections or selected fields; consumers must
  use the list metadata and handle `null` values. The interval schema allows
  subsets and nulls but still requires interval metadata and row identities.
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
and validates the list metadata before writing; it refuses mismatched versions
or inconsistent `scope`/`json_path` mappings. It exits nonzero on errors and
`--check` exits nonzero if any generated schema differs from disk. The
generator does not write or update this README.
