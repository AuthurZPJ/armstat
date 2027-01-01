#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Validate the probe JSON emitted by the C serializer against its schema."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
BIN = os.environ.get(
    "ARMSTAT_PROBE_TEST_BIN", str(ROOT / "tests" / "test_probe_output")
)
SCHEMA = ROOT / "schemas" / "armstat-probe-v2.schema.json"


def _is_type(value: object, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return False


def _resolve(schema: Dict[str, Any], root: Dict[str, Any]) -> Dict[str, Any]:
    seen = set()
    while "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise AssertionError(f"unsupported schema reference: {ref!r}")
        if ref in seen:
            raise AssertionError(f"recursive schema reference: {ref!r}")
        seen.add(ref)
        node: Any = root
        for part in ref[2:].split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        schema = node
    return schema


def _validate(value: Any, schema: Dict[str, Any], root: Dict[str, Any],
              path: str = "$") -> List[str]:
    schema = _resolve(schema, root)
    errors: List[str] = []
    if "allOf" in schema:
        for child in schema["allOf"]:
            errors.extend(_validate(value, child, root, path))
    if "if" in schema:
        if not _validate(value, schema["if"], root, path):
            errors.extend(_validate(value, schema.get("then", {}), root, path))
    expected = schema.get("type")
    if expected is not None:
        choices = expected if isinstance(expected, list) else [expected]
        if not any(_is_type(value, choice) for choice in choices):
            errors.append(f"{path}: expected {choices}, got {type(value).__name__}")
            return errors
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {value!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: value {value!r} not in enum")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required key {key!r}")
        properties = schema.get("properties", {})
        for key, child in properties.items():
            if key in value:
                errors.extend(
                    _validate(value[key], child, root, f"{path}.{key}")
                )
        additional = schema.get("additionalProperties", True)
        if additional is False:
            for key in value:
                if key not in properties:
                    errors.append(f"{path}: unexpected key {key!r}")
        elif isinstance(additional, dict):
            for key in value:
                if key not in properties:
                    errors.extend(
                        _validate(value[key], additional, root, f"{path}.{key}")
                    )
    if isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                errors.extend(
                    _validate(item, items, root, f"{path}[{index}]")
                )
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: too many items")
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: too few items")
        if schema.get("uniqueItems"):
            rendered = [json.dumps(item, sort_keys=True) for item in value]
            if len(rendered) != len(set(rendered)):
                errors.append(f"{path}: items are not unique")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: string is shorter than minLength")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            errors.append(f"{path}: string does not match {schema['pattern']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    return errors


def main() -> int:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmpdir:
        output = Path(tmpdir) / "probe.json"
        result = subprocess.run(
            [BIN, str(output)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr, file=sys.stderr)
            raise SystemExit("probe serializer fixture failed")
        payload = json.loads(output.read_text(encoding="utf-8"))
    errors = _validate(payload, schema, schema)
    if errors:
        raise AssertionError("\n".join(errors[:20]))
    print("probe schema test: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
