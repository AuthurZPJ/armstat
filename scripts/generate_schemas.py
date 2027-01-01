#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Generate the armstat JSON Schemas from the live --list metadata.

The list and interval schemas are derived from ``armstat --list -f json`` so the
field registry, JSON paths, scopes, and types have one source.  The probe,
diagnostics, and evidence-manifest schemas describe fixed JSON Line/document
shapes and are defined in this script.

Only the Python standard library is required.  Existing schema files can be
checked for reproducibility with ``--check``.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCHEMA_URI = "https://json-schema.org/draft/2020-12/schema"
LIST_SCHEMA = "armstat-list-v2.schema.json"
INTERVAL_SCHEMA = "armstat-interval-v9.schema.json"
PROBE_SCHEMA = "armstat-probe-v2.schema.json"
DIAGNOSTICS_SCHEMA = "armstat-diagnostics-v1.schema.json"
MANIFEST_SCHEMA = "armstat-manifest-v1.schema.json"
SCHEMA_FILES = (
    LIST_SCHEMA,
    INTERVAL_SCHEMA,
    PROBE_SCHEMA,
    DIAGNOSTICS_SCHEMA,
    MANIFEST_SCHEMA,
)

LIST_KEYS = {
    "list_schema_version",
    "groups",
    "fields",
    "pmu_events",
    "notes",
}
GROUP_KEYS = {
    "name",
    "aliases",
    "description",
    "field_group",
    "row_group",
    "enables_cpu_rows",
    "included_in_all",
    "opt_in",
}
FIELD_KEYS = {
    "id",
    "scope",
    "type",
    "unit",
    "label",
    "json_key",
    "json_path",
    "description",
    "availability",
    "common",
    "groups",
}
PMU_KEYS = {"name", "description", "unit", "json_paths"}
SCOPE_PREFIX = {
    "summary": "summary.",
    "package": "packages[].",
    "cpu": "cpus[].",
}
KNOWN_SCOPES = set(SCOPE_PREFIX)
KNOWN_TYPES = {"int", "number", "string", "boolean"}
KNOWN_ROW_GROUPS = {"cpu", "package", "none"}

DIAGNOSTIC_MODES = [
    "cli",
    "help",
    "version",
    "list",
    "probe",
    "dump-raw",
    "interval",
    "command",
    "bundle",
]


class SchemaError(ValueError):
    """Raised when the --list metadata cannot define a valid schema."""


def _nullable(type_name: str) -> Dict[str, Any]:
    return {"type": [type_name, "null"]}


def _object(
    properties: Dict[str, Any],
    required: Optional[Sequence[str]] = None,
    description: Optional[str] = None,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {"type": "object"}
    if description:
        result["description"] = description
    if required:
        result["required"] = list(required)
    result["properties"] = properties
    result["additionalProperties"] = False
    return result


def _document(title: str, description: str, body: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "$schema": SCHEMA_URI,
        "title": title,
        "description": description,
    }
    result.update(body)
    return result


def _require_keys(
    value: Dict[str, Any], expected: set[str], context: str
) -> None:
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        details = []
        if missing:
            details.append(f"missing {missing}")
        if extra:
            details.append(f"unexpected {extra}")
        raise SchemaError(f"{context}: {'; '.join(details)}")


def _validate_list_metadata(data: Any) -> None:
    if not isinstance(data, dict):
        raise SchemaError("list JSON must be an object")
    _require_keys(data, LIST_KEYS, "list")
    version = data["list_schema_version"]
    if type(version) is not int or version != 2:
        raise SchemaError(
            f"list_schema_version must be 2, got {version!r}; "
            "regenerate from a matching armstat build"
        )
    for key in ("groups", "fields", "pmu_events", "notes"):
        if not isinstance(data[key], list):
            raise SchemaError(f"list.{key} must be an array")
    if not data["groups"] or not data["fields"] or not data["pmu_events"]:
        raise SchemaError("list groups/fields/pmu_events must not be empty")
    if not all(isinstance(note, str) for note in data["notes"]):
        raise SchemaError("list.notes entries must be strings")

    for index, group in enumerate(data["groups"]):
        context = f"list.groups[{index}]"
        if not isinstance(group, dict):
            raise SchemaError(f"{context} must be an object")
        _require_keys(group, GROUP_KEYS, context)
        if not isinstance(group["name"], str) or not group["name"]:
            raise SchemaError(f"{context}.name must be a non-empty string")
        aliases = group["aliases"]
        if (
            not isinstance(aliases, list)
            or not aliases
            or not all(isinstance(alias, str) and alias for alias in aliases)
        ):
            raise SchemaError(f"{context}.aliases must be a non-empty string array")
        if not isinstance(group["description"], str):
            raise SchemaError(f"{context}.description must be a string")
        if group["field_group"] is not None and not isinstance(
            group["field_group"], str
        ):
            raise SchemaError(f"{context}.field_group must be a string or null")
        if group["row_group"] not in KNOWN_ROW_GROUPS:
            raise SchemaError(f"{context}.row_group is not recognized")
        for key in ("enables_cpu_rows", "included_in_all", "opt_in"):
            if type(group[key]) is not bool:
                raise SchemaError(f"{context}.{key} must be boolean")

    for index, field in enumerate(data["fields"]):
        context = f"list.fields[{index}]"
        if not isinstance(field, dict):
            raise SchemaError(f"{context} must be an object")
        _require_keys(field, FIELD_KEYS, context)
        if not isinstance(field["id"], str) or not field["id"]:
            raise SchemaError(f"{context}.id must be a non-empty string")
        if field["scope"] not in KNOWN_SCOPES:
            raise SchemaError(f"{context}.scope is not recognized")
        if field["type"] not in KNOWN_TYPES:
            raise SchemaError(f"{context}.type is not recognized")
        for key in ("unit", "availability"):
            if field[key] is not None and not isinstance(field[key], str):
                raise SchemaError(f"{context}.{key} must be a string or null")
        for key in ("label", "json_key", "json_path", "description"):
            if not isinstance(field[key], str):
                raise SchemaError(f"{context}.{key} must be a string")
        if type(field["common"]) is not bool:
            raise SchemaError(f"{context}.common must be boolean")
        if not field["json_key"]:
            raise SchemaError(f"{context}.json_key must not be empty")
        prefix = SCOPE_PREFIX[field["scope"]]
        if not field["json_path"].startswith(prefix):
            raise SchemaError(
                f"{context}.json_path {field['json_path']!r} does not match "
                f"scope {field['scope']!r} (expected prefix {prefix!r})"
            )
        if field["json_path"][len(prefix):] != field["json_key"]:
            raise SchemaError(
                f"{context}.json_path suffix does not match json_key "
                f"{field['json_key']!r}"
            )
        groups = field["groups"]
        if (
            not isinstance(groups, list)
            or not groups
            or not all(isinstance(name, str) and name for name in groups)
        ):
            raise SchemaError(f"{context}.groups must be a non-empty string array")

    for index, event in enumerate(data["pmu_events"]):
        context = f"list.pmu_events[{index}]"
        if not isinstance(event, dict):
            raise SchemaError(f"{context} must be an object")
        _require_keys(event, PMU_KEYS, context)
        for key in ("name", "description", "unit"):
            if not isinstance(event[key], str):
                raise SchemaError(f"{context}.{key} must be a string")
        if not event["name"]:
            raise SchemaError(f"{context}.name must not be empty")
        paths = event["json_paths"]
        if (
            not isinstance(paths, list)
            or not paths
            or not all(isinstance(path, str) and path for path in paths)
        ):
            raise SchemaError(f"{context}.json_paths must be a non-empty string array")


def build_list_schema(data: Dict[str, Any]) -> Dict[str, Any]:
    _validate_list_metadata(data)
    row_groups = sorted({group["row_group"] for group in data["groups"]})
    scopes = sorted({field["scope"] for field in data["fields"]})
    types = sorted({field["type"] for field in data["fields"]})
    group_def = _object(
        {
            "name": {"type": "string", "minLength": 1},
            "aliases": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"type": "string", "minLength": 1},
            },
            "description": {"type": "string"},
            "field_group": {"type": ["string", "null"]},
            "row_group": {"enum": row_groups},
            "enables_cpu_rows": {"type": "boolean"},
            "included_in_all": {"type": "boolean"},
            "opt_in": {"type": "boolean"},
        },
        required=sorted(GROUP_KEYS),
        description="A selectable column group, its aliases, and its row-level role.",
    )
    field_def = _object(
        {
            "id": {"type": "string", "minLength": 1},
            "scope": {"enum": scopes},
            "type": {"enum": types},
            "unit": {"type": ["string", "null"]},
            "label": {"type": "string"},
            "json_key": {"type": "string", "minLength": 1},
            "json_path": {"type": "string", "minLength": 1},
            "description": {"type": "string"},
            "availability": {"type": ["string", "null"]},
            "common": {
                "type": "boolean",
                "description": (
                    "True when the field is part of the default common view: "
                    "default and -S show common SUM fields, --with-cpu adds "
                    "common CPU fields, and -a/--all and -s all include every "
                    "registered field and package rows while "
                    "raw PMU remains explicit via -p/-I."
                ),
            },
            "groups": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"type": "string", "minLength": 1},
            },
        },
        required=sorted(FIELD_KEYS),
        description="A stable field ID and its output mapping and grouping metadata.",
    )
    pmu_def = _object(
        {
            "name": {"type": "string", "minLength": 1},
            "description": {"type": "string"},
            "unit": {"type": "string"},
            "json_paths": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"type": "string", "minLength": 1},
            },
        },
        required=sorted(PMU_KEYS),
        description="A built-in PMU counter name and the interval JSON paths it can populate.",
    )
    return _document(
        "armstat --list JSON output (list_schema_version 2)",
        "Static field and group registry emitted by armstat --list -f json. "
        "This is a single JSON document; measurement options do not change it. "
        "Fields are ordered by scope in human reading order with common fields "
        "first; each field's common boolean marks the default common view.",
        {
            "type": "object",
            "required": ["list_schema_version", "groups", "fields", "pmu_events", "notes"],
            "properties": {
                "list_schema_version": {
                    "type": "integer",
                    "const": 2,
                    "description": "List metadata schema version.",
                },
                "groups": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"$ref": "#/$defs/group"},
                },
                "fields": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"$ref": "#/$defs/field"},
                },
                "pmu_events": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"$ref": "#/$defs/pmuEvent"},
                },
                "notes": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "additionalProperties": False,
            "$defs": {
                "group": group_def,
                "field": field_def,
                "pmuEvent": pmu_def,
            },
        },
    )


def _field_value_schema(field: Dict[str, Any], *, identity: bool = False) -> Dict[str, Any]:
    value_type = field["type"]
    if identity:
        if value_type != "int":
            raise SchemaError(
                f"identity field {field['id']!r} must have type int, got {value_type!r}"
            )
        return {
            "type": "integer",
            "description": field.get("description") or field["id"],
        }
    schema: Dict[str, Any] = {
        "number": _nullable("number"),
        "int": _nullable("integer"),
        "string": _nullable("string"),
        "boolean": _nullable("boolean"),
    }[value_type]
    if field.get("description"):
        schema["description"] = field["description"]
    return schema


def build_interval_schema(data: Dict[str, Any]) -> Dict[str, Any]:
    _validate_list_metadata(data)
    properties: Dict[str, Dict[str, Any]] = {
        "summary": {},
        "package": {},
        "cpu": {},
    }
    identities = {
        "summary": None,
        "package": {"package": {"type": "integer"}},
        "cpu": {"cpu": {"type": "integer"}},
    }
    identity_description = {
        "package": None,
        "cpu": "Real Linux CPU ID.",
    }
    seen_identity = {"package": False, "cpu": False}
    for field in data["fields"]:
        scope = field["scope"]
        prefix = SCOPE_PREFIX[scope]
        name = field["json_path"][len(prefix):]
        if scope == "package" and name == "package":
            if seen_identity["package"]:
                raise SchemaError("duplicate packages[].package field mapping")
            identities["package"]["package"] = _field_value_schema(field, identity=True)
            identity_description["package"] = field.get("description")
            seen_identity["package"] = True
            continue
        if scope == "cpu" and name == "cpu":
            if seen_identity["cpu"]:
                raise SchemaError("duplicate cpus[].cpu field mapping")
            identities["cpu"]["cpu"] = _field_value_schema(field, identity=True)
            identity_description["cpu"] = field.get("description")
            seen_identity["cpu"] = True
            continue
        target = properties[scope]
        if name in target:
            raise SchemaError(
                f"duplicate {scope} JSON property {name!r} from field {field['id']!r}"
            )
        target[name] = _field_value_schema(field)

    pmu_property = {
        "description": (
            "Dynamic PMU event counts keyed by event name; values are "
            "non-negative integers. Empty objects and null (unavailable/not "
            "collected for this row) are accepted."
        ),
        "oneOf": [
            {"type": "null"},
            {"$ref": "#/$defs/pmuCounts"},
        ],
    }
    for scope in ("summary", "cpu"):
        if "pmu" in properties[scope]:
            raise SchemaError(f"field registry maps a scalar field to {scope}.pmu")
        properties[scope]["pmu"] = pmu_property

    summary_props: Dict[str, Any] = {}
    summary_props.update(properties["summary"])
    package_props: Dict[str, Any] = dict(identities["package"])
    package_props.update(properties["package"])
    cpu_props: Dict[str, Any] = dict(identities["cpu"])
    cpu_props.update(properties["cpu"])
    if identity_description["package"]:
        package_props["package"]["description"] = identity_description["package"]
    if identity_description["cpu"]:
        cpu_props["cpu"]["description"] = identity_description["cpu"]

    pmu_counts = {
        "type": "object",
        "description": (
            "PMU event counts for this scope. Keys are runtime event names, "
            "including requested custom events; values are non-negative "
            "integers. An empty object is valid."
        ),
        "propertyNames": {"minLength": 1},
        "additionalProperties": {"type": "integer", "minimum": 0},
    }
    body = {
        "type": "object",
        "description": (
            "One interval object (schema_version 9). A JSON export is an array "
            "of these objects; NDJSON exports one such object per line."
        ),
        "required": [
            "schema_version",
            "interval",
            "duration_us",
            "timestamp",
            "timestamp_ns",
            "timestamp_iso",
        ],
        "properties": {
            "schema_version": {
                "type": "integer",
                "const": 9,
                "description": "Interval export schema version.",
            },
            "interval": {
                "type": "integer",
                "minimum": 1,
                "description": "One-based interval number within the capture.",
            },
            "duration_us": {
                "type": "integer",
                "minimum": 0,
                "description": "Measured interval duration in microseconds.",
            },
            "timestamp": {
                "type": "integer",
                "description": "Sample end time as Unix seconds.",
            },
            "timestamp_ns": {
                "type": "integer",
                "description": "Sample end time as Unix nanoseconds.",
            },
            "timestamp_iso": {
                "type": "string",
                "pattern": (
                    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{9}"
                    r"(?:Z|[+-]\d{2}:\d{2})$"
                ),
                "description": (
                    "Sample end time as local RFC 3339 with nine fractional "
                    "digits and a UTC offset (or Z)."
                ),
            },
            "summary": {
                "$ref": "#/$defs/summary",
                "description": "Selected summary-scope fields plus optional PMU counts.",
            },
            "packages": {
                "type": "array",
                "description": "Selected package rows; absent when package scope is not emitted.",
                "items": {"$ref": "#/$defs/packageRow"},
            },
            "cpus": {
                "type": "array",
                "description": "Selected CPU rows; absent when CPU scope is not emitted.",
                "items": {"$ref": "#/$defs/cpuRow"},
            },
        },
        "additionalProperties": False,
        "$defs": {
            "pmuCounts": pmu_counts,
            "summary": _object(
                summary_props,
                description=(
                    "Summary section: any selected summary-scope fields, "
                    "individually nullable, plus optional pmu counts."
                ),
            ),
            "packageRow": _object(
                package_props,
                required=["package"],
                description=(
                    "Package aggregate row: package identity is required; "
                    "selected package fields are a nullable subset."
                ),
            ),
            "cpuRow": _object(
                cpu_props,
                required=["cpu"],
                description=(
                    "CPU row: real CPU identity is required; selected CPU "
                    "fields are a nullable subset and pmu is optional."
                ),
            ),
        },
    }
    return _document(
        "armstat interval JSON object (schema_version 9)",
        "Single interval object emitted by armstat JSON/NDJSON exports. "
        "JSON exports are arrays of these objects; NDJSON exports one object "
        "per line. Selected fields and sections may be omitted or null.",
        body,
    )


def build_probe_schema() -> Dict[str, Any]:
    def nullable_string() -> Dict[str, Any]:
        return {"type": ["string", "null"]}

    def nullable_integer() -> Dict[str, Any]:
        return {"type": ["integer", "null"]}

    def string_list(max_items: Optional[int] = None) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "type": "array",
            "items": {"type": "string"},
        }
        if max_items is not None:
            result["maxItems"] = max_items
        return result

    candidate_array = {
        "type": "array",
        "maxItems": 16,
        "items": {"type": "string"},
    }
    sensor_def = _object(
        {
            "slot": {"type": "integer"},
            "label": {"type": "string"},
            "source": {"type": "string"},
            "path": {"type": "string"},
            "value_mc": {"type": ["integer", "null"]},
        },
        required=["slot", "label", "source", "path", "value_mc"],
        description="One labeled temperature sensor; value_mc is null when unavailable.",
    )
    cpu_def = _object(
        {
            "online": {"type": "integer"},
            "tracked": {"type": "integer"},
            "selected": {
                "type": "array",
                "uniqueItems": True,
                "items": {"type": "integer", "minimum": 0},
            },
            "sockets": {"type": "integer"},
            "cores_per_socket": {"type": "integer"},
            "cpus_per_core": {"type": "integer"},
            "numa_nodes": {"type": "integer"},
        },
        required=[
            "online",
            "tracked",
            "selected",
            "sockets",
            "cores_per_socket",
            "cpus_per_core",
            "numa_nodes",
        ],
        description="CPU inventory and topology.",
    )
    idle_def = _object(
        {
            "backend": {"type": "string"},
            "states": {"type": "integer"},
            "names": {
                "type": "array",
                "maxItems": 16,
                "items": {"type": "string"},
            },
        },
        required=["backend", "states", "names"],
        description="Idle-state discovery and names (up to 16 states).",
    )
    busy_source_def = _object(
        {
            "requested": {"type": "string"},
            "effective": {"type": "string"},
        },
        required=["requested", "effective"],
        description="Requested Busy/Idle source mode and effective policy name; "
                    "effective is the selected policy, not proof that the "
                    "source was readable or that per-CPU fallback occurred.",
    )
    cpufreq_def = _object(
        {
            "available": {"type": "boolean"},
            "cpu": nullable_integer(),
            "driver": nullable_string(),
            "cpuinfo_cur_freq": {"type": ["boolean", "null"]},
            "scaling_cur_freq": {"type": ["boolean", "null"]},
            "source": nullable_string(),
        },
        required=[
            "available",
            "cpu",
            "driver",
            "cpuinfo_cur_freq",
            "scaling_cur_freq",
            "source",
        ],
        description="cpufreq discovery; fields other than available are null when unavailable.",
    )
    uncore_def = _object(
        {
            "supported": {"type": "boolean"},
            "device": nullable_string(),
            "mhz": {"type": ["number", "null"]},
            "candidate_count": {"type": "integer", "minimum": 0},
            "candidates": candidate_array,
            "devices": {
                "type": "array",
                "maxItems": 4,
                "items": {"$ref": "#/$defs/uncoreDevice"},
            },
        },
        required=["supported", "device", "mhz", "candidate_count", "candidates",
                  "devices"],
        description="Uncore/devfreq frequency discovery; devices lists the "
                    "per-UID HISI04F1 (or legacy keyword-matched) sources.",
    )
    uncore_device_def = _object(
        {
            "uid": {"type": "string", "pattern": "^[0-9a-fA-F]{2}$"},
            "device": {"type": "string", "minLength": 1},
            "mhz": {"type": ["number", "null"]},
        },
        required=["uid", "device", "mhz"],
        description="One uncore devfreq source keyed by its ACPI UID.",
    )
    package_power_def = _object(
        {
            "available": {"type": "boolean"},
            "mw": nullable_integer(),
            "source": nullable_string(),
            "candidate_count": {"type": "integer", "minimum": 0},
            "candidates": candidate_array,
            "meters": {
                "type": "array",
                "maxItems": 6,
                "items": {"$ref": "#/$defs/powerMeter"},
            },
        },
        required=["available", "mw", "source", "candidate_count", "candidates",
                  "meters"],
        description="ACPI power meter discovery; meters lists up to six "
                    "per-meter entries in field order.",
    )
    power_meter_def = _object(
        {
            "index": {"type": "integer", "minimum": 0, "maximum": 5},
            "label": {"type": "string", "minLength": 1},
            "source": {"type": "string", "minLength": 1},
            "mw": nullable_integer(),
        },
        required=["index", "label", "source", "mw"],
        description="One ACPI power_meter source and its interval power in mW.",
    )
    temperature_def = _object(
        {
            "policy": {"type": "string"},
            "sensor_count": {"type": "integer", "minimum": 0},
            "per_core_power": {"type": "boolean"},
            "sensors": {
                "type": "array",
                "maxItems": 16,
                "items": {"$ref": "#/$defs/tempSensor"},
            },
        },
        required=["policy", "sensor_count", "per_core_power", "sensors"],
        description="Labeled temperature sensor discovery (up to 16 entries).",
    )
    pmu_def = _object(
        {
            "no_perf": {"type": "boolean"},
            "cycles": {"type": "boolean"},
            "probe_cpu": nullable_integer(),
            "cycles_errno": nullable_integer(),
            "cycles_error": nullable_string(),
            "requested_events": {
                "type": ["array", "null"],
                "maxItems": 16,
                "items": {"type": "string"},
            },
            "requested_open": {"type": ["boolean", "null"]},
            "requested_errno": nullable_integer(),
            "requested_error": nullable_string(),
            "note": {"type": "string"},
        },
        required=[
            "no_perf",
            "cycles",
            "probe_cpu",
            "cycles_errno",
            "cycles_error",
            "requested_events",
            "requested_open",
            "requested_errno",
            "requested_error",
            "note",
        ],
        description=(
            "Open-only PMU probe. cycles_errno/cycles_error and "
            "requested_errno/requested_error are null together or populated "
            "together; requested_open may be null when the open result is "
            "unavailable."
        ),
    )
    pmu_def["allOf"] = [
        {
            "if": {
                "properties": {"cycles_errno": {"type": "integer"}},
                "required": ["cycles_errno"],
            },
            "then": {
                "properties": {"cycles_error": {"type": "string"}},
                "required": ["cycles_error"],
            },
        },
        {
            "if": {
                "properties": {"cycles_errno": {"type": "null"}},
                "required": ["cycles_errno"],
            },
            "then": {
                "properties": {"cycles_error": {"type": "null"}},
                "required": ["cycles_error"],
            },
        },
        {
            "if": {
                "properties": {"requested_errno": {"type": "integer"}},
                "required": ["requested_errno"],
            },
            "then": {
                "properties": {"requested_error": {"type": "string"}},
                "required": ["requested_error"],
            },
        },
        {
            "if": {
                "properties": {"requested_errno": {"type": "null"}},
                "required": ["requested_errno"],
            },
            "then": {
                "properties": {"requested_error": {"type": "null"}},
                "required": ["requested_error"],
            },
        },
        {
            "if": {
                "properties": {"requested_events": {"type": "null"}},
                "required": ["requested_events"],
            },
            "then": {
                "properties": {
                    "requested_open": {"type": "null"},
                    "requested_errno": {"type": "null"},
                    "requested_error": {"type": "null"},
                },
                "required": [
                    "requested_open",
                    "requested_errno",
                    "requested_error",
                ],
            },
        },
    ]
    body = {
        "type": "object",
        "required": [
            "probe_schema_version",
            "armstat_version",
            "hostname",
            "arch",
            "kernel_release",
            "cpu_model",
            "cpu_implementer",
            "cpu_part",
            "midr",
            "euid",
            "perf_event_paranoid",
            "cpu",
            "idle",
            "busy_source",
            "nohz_full_cpus",
            "cpufreq",
            "uncore_frequency",
            "package_power",
            "temperature",
            "pmu",
        ],
        "properties": {
            "probe_schema_version": {"type": "integer", "const": 2},
            # The JSON writer maps an empty version string to null; normal
            # builds always populate a non-empty value.
            "armstat_version": nullable_string(),
            "hostname": nullable_string(),
            "arch": nullable_string(),
            "kernel_release": nullable_string(),
            "cpu_model": nullable_string(),
            "cpu_implementer": nullable_string(),
            "cpu_part": nullable_string(),
            "midr": nullable_string(),
            "euid": {"type": "integer"},
            "perf_event_paranoid": nullable_integer(),
            "cpu": {"$ref": "#/$defs/cpu"},
            "idle": {"$ref": "#/$defs/idle"},
            "busy_source": {"$ref": "#/$defs/busy_source"},
            "nohz_full_cpus": {
                "type": "integer",
                "description": "Count of nohz_full CPUs parsed from sysfs; it "
                               "does not alter Busy/Idle source selection.",
            },
            "cpufreq": {"$ref": "#/$defs/cpufreq"},
            "uncore_frequency": {"$ref": "#/$defs/uncore_frequency"},
            "package_power": {"$ref": "#/$defs/package_power"},
            "temperature": {"$ref": "#/$defs/temperature"},
            "pmu": {"$ref": "#/$defs/pmu"},
        },
        "additionalProperties": False,
        "$defs": {
            "cpu": cpu_def,
            "idle": idle_def,
            "busy_source": busy_source_def,
            "cpufreq": cpufreq_def,
            "uncore_frequency": uncore_def,
            "uncoreDevice": uncore_device_def,
            "package_power": package_power_def,
            "powerMeter": power_meter_def,
            "tempSensor": sensor_def,
            "temperature": temperature_def,
            "pmu": pmu_def,
        },
    }
    return _document(
        "armstat --probe JSON report (probe_schema_version 2)",
        "Single JSON object emitted by armstat --probe -f json. Optional "
        "identity, source, and sensor values are null when unavailable; "
        "candidate arrays are capped at 16 entries.",
        body,
    )


def build_diagnostics_schema() -> Dict[str, Any]:
    error_def = _object(
        {
            "diagnostic_schema_version": {"type": "integer", "const": 1},
            "level": {"const": "error"},
            "code": {"type": "string", "minLength": 1},
            "message": {"type": "string"},
            "next": {"type": ["string", "null"]},
        },
        required=["diagnostic_schema_version", "level", "code", "message", "next"],
        description="Error diagnostic; next is a remediation hint or null.",
    )
    warning_def = _object(
        {
            "diagnostic_schema_version": {"type": "integer", "const": 1},
            "level": {"const": "warning"},
            "code": {"type": "string", "minLength": 1},
            "message": {"type": "string"},
        },
        required=["diagnostic_schema_version", "level", "code", "message"],
        description="Warning diagnostic.",
    )
    message_def = _object(
        {
            "diagnostic_schema_version": {"type": "integer", "const": 1},
            "level": {"enum": ["info", "debug"]},
            "message": {"type": "string"},
        },
        required=["diagnostic_schema_version", "level", "message"],
        description="Informational or debug diagnostic.",
    )
    result_def = _object(
        {
            "diagnostic_schema_version": {"type": "integer", "const": 1},
            "level": {"const": "result"},
            "status": {"enum": ["ok", "error", "interrupted"]},
            "exit_code": {"type": "integer"},
            "mode": {"enum": DIAGNOSTIC_MODES},
            "requested_intervals": {"type": ["integer", "null"]},
            "emitted_intervals": {"type": ["integer", "null"]},
            "complete": {"type": ["boolean", "null"]},
            "interrupted_by": {"type": ["string", "null"]},
        },
        required=[
            "diagnostic_schema_version",
            "level",
            "status",
            "exit_code",
            "mode",
            "requested_intervals",
            "emitted_intervals",
            "complete",
            "interrupted_by",
        ],
        description=(
            "Final result record. requested/emitted/complete are null when "
            "not applicable to the mode; interrupted_by is a signal name or null."
        ),
    )
    body = {
        "type": "object",
        "description": (
            "One JSON Lines diagnostic object emitted on stderr with "
            "--diagnostics=json. A run ends with one level=result object."
        ),
        "oneOf": [
            {"$ref": "#/$defs/error"},
            {"$ref": "#/$defs/warning"},
            {"$ref": "#/$defs/message"},
            {"$ref": "#/$defs/result"},
        ],
        "$defs": {
            "error": error_def,
            "warning": warning_def,
            "message": message_def,
            "result": result_def,
        },
    }
    return _document(
        "armstat diagnostic JSON Lines object (diagnostic_schema_version 1)",
        "Single line from stderr in --diagnostics=json mode: error, warning, "
        "info/debug, or the final result record.",
        body,
    )


def build_manifest_schema() -> Dict[str, Any]:
    capture_def = {
        "type": "object",
        "description": (
            "Capture sidecar summary. schema_version is 9 for JSON/NDJSON/CSV "
            "captures and null for text; requested/emitted are interval counts."
        ),
        "required": [
            "file",
            "format",
            "schema_version",
            "requested_intervals",
            "emitted_intervals",
            "complete",
            "interrupted_by",
        ],
        "properties": {
            "file": {"enum": ["capture.json", "capture.ndjson", "capture.csv", "capture.txt"]},
            "format": {"enum": ["json", "ndjson", "csv", "text"]},
            "schema_version": {
                "oneOf": [
                    {"type": "integer", "const": 9},
                    {"type": "null"},
                ]
            },
            "requested_intervals": {"type": "integer", "minimum": 0},
            "emitted_intervals": {"type": "integer", "minimum": 0},
            "complete": {"type": "boolean"},
            "interrupted_by": {"type": ["string", "null"]},
        },
        "additionalProperties": False,
        "allOf": [
            {
                "if": {
                    "properties": {"format": {"const": "text"}},
                    "required": ["format"],
                },
                "then": {
                    "properties": {"schema_version": {"type": "null"}},
                },
                "else": {
                    "properties": {"schema_version": {"type": "integer", "const": 9}},
                },
            }
        ],
    }
    probe_sidecar = _object(
        {
            "file": {"const": "probe.json"},
            "schema_version": {"type": "integer", "const": 2},
            "status": {"const": "ok"},
        },
        required=["file", "schema_version", "status"],
    )
    fields_sidecar = _object(
        {
            "file": {"const": "fields.json"},
            "list_schema_version": {"type": "integer", "const": 2},
            "status": {"const": "ok"},
        },
        required=["file", "list_schema_version", "status"],
    )
    body = {
        "type": "object",
        "description": (
            "Evidence bundle manifest written as manifest.json by --bundle DIR. "
            "The bundle is only completed after probe, fields, and version "
            "sidecars succeed."
        ),
        "required": [
            "manifest_schema_version",
            "armstat_version",
            "mode",
            "status",
            "exit_code",
            "created_at_unix",
            "created_at_utc",
            "command",
            "capture",
            "probe",
            "fields",
            "version_file",
            "diagnostics",
        ],
        "properties": {
            "manifest_schema_version": {"type": "integer", "const": 1},
            "armstat_version": {"type": "string"},
            "mode": {"const": "bundle"},
            "status": {"enum": ["ok", "error", "interrupted"]},
            "exit_code": {"type": "integer"},
            "created_at_unix": {"type": "integer"},
            "created_at_utc": {
                "type": ["string", "null"],
                "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$",
            },
            "command": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string"},
            },
            "capture": {"$ref": "#/$defs/capture"},
            "probe": {"$ref": "#/$defs/probeSidecar"},
            "fields": {"$ref": "#/$defs/fieldsSidecar"},
            "version_file": {"const": "version.txt"},
            "diagnostics": {"enum": ["json", "text"]},
        },
        "additionalProperties": False,
        "$defs": {
            "capture": capture_def,
            "probeSidecar": probe_sidecar,
            "fieldsSidecar": fields_sidecar,
        },
    }
    return _document(
        "armstat evidence bundle manifest (manifest_schema_version 1)",
        "Manifest written by armstat --bundle DIR. Describes the capture, "
        "probe/fields sidecars, command line, and final status.",
        body,
    )


def _read_list_metadata(args: argparse.Namespace) -> Dict[str, Any]:
    if args.list_json:
        try:
            text = Path(args.list_json).read_text(encoding="utf-8")
        except OSError as exc:
            raise SchemaError(f"cannot read --list-json {args.list_json}: {exc}") from exc
    else:
        binary = args.armstat or "./armstat"
        try:
            result = subprocess.run(
                [binary, "--list", "-f", "json"],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            raise SchemaError(f"cannot run armstat {binary!r}: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.strip() or "no stderr"
            raise SchemaError(
                f"armstat --list -f json failed with exit {result.returncode}: {detail}"
            )
        text = result.stdout
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaError(f"list JSON is not valid JSON: {exc}") from exc
    _validate_list_metadata(data)
    return data


def build_schemas(data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        LIST_SCHEMA: build_list_schema(data),
        INTERVAL_SCHEMA: build_interval_schema(data),
        PROBE_SCHEMA: build_probe_schema(),
        DIAGNOSTICS_SCHEMA: build_diagnostics_schema(),
        MANIFEST_SCHEMA: build_manifest_schema(),
    }


def dump_schema(schema: Dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate armstat list v2, interval v9, probe v2, diagnostics v1, "
            "and evidence manifest v1 JSON Schemas."
        )
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--armstat",
        metavar="PATH",
        help="armstat executable used to read --list -f json (default: ./armstat)",
    )
    source.add_argument(
        "--list-json",
        metavar="FILE",
        help="read previously captured --list -f json metadata instead of running armstat",
    )
    parser.add_argument(
        "--out-dir",
        metavar="DIR",
        default=str(Path(__file__).resolve().parent.parent / "schemas"),
        help="directory for schema files (default: <repo>/schemas)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify generated schemas match the files on disk without writing",
    )
    args = parser.parse_args(argv)
    try:
        data = _read_list_metadata(args)
        schemas = build_schemas(data)
    except SchemaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir)
    if args.check:
        stale = False
        for name in SCHEMA_FILES:
            path = out_dir / name
            expected = dump_schema(schemas[name])
            try:
                actual = path.read_text(encoding="utf-8")
            except OSError as exc:
                print(f"missing schema {path}: {exc}", file=sys.stderr)
                stale = True
                continue
            if actual != expected:
                print(f"schema differs: {path}", file=sys.stderr)
                stale = True
        if stale:
            return 1
        print(f"schemas are up to date: {out_dir}")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for name in SCHEMA_FILES:
        path = out_dir / name
        path.write_text(dump_schema(schemas[name]), encoding="utf-8")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
