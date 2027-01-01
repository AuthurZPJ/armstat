#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""armstat-mcp - stdio MCP adapter for the armstat ARM64 monitor.

The adapter is pure Python standard library and speaks newline-delimited
JSON-RPC 2.0 on stdin/stdout (MCP stdio transport).  Logs and diagnostics are
written only to stderr; stdout carries protocol messages exclusively.

Tools:
  armstat_list     static registry metadata (armstat --list -f json)
  armstat_probe    platform discovery (armstat --probe -f json)
  armstat_capture  bounded interval capture (json/ndjson/csv)
  armstat_bundle   portable evidence bundle directory

Run ``armstat-mcp --self-test`` for a hermetic mock-backed self test.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

SERVER_NAME = "armstat-mcp"
DEFAULT_ARMSTAT_VERSION = "1.0.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]

TOOL_LIST = "armstat_list"
TOOL_PROBE = "armstat_probe"
TOOL_CAPTURE = "armstat_capture"
TOOL_BUNDLE = "armstat_bundle"
TOOL_NAMES = (TOOL_LIST, TOOL_PROBE, TOOL_CAPTURE, TOOL_BUNDLE)

MIN_ITERATIONS = 1
MAX_ITERATIONS = 3600
MIN_INTERVAL = 0.000001
MAX_INTERVAL = 86400.0
MAX_CAPTURE_DURATION = 86400.0
MIN_TIMEOUT = 0.1
MAX_TIMEOUT = 90000.0
DEFAULT_LIST_TIMEOUT = 30.0
DEFAULT_PROBE_TIMEOUT = 60.0
CAPTURE_TIMEOUT_MARGIN = 10.0

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

_VERBOSE = False


def _server_version() -> str:
    for candidate in (
        Path(__file__).resolve().parent.parent / "VERSION",
        Path(__file__).resolve().parent / "VERSION",
        Path(__file__).resolve().parent.parent / "share" / "armstat" /
        "VERSION",
        Path(__file__).resolve().parent.parent / "share" / "doc" / "armstat" /
        "VERSION",
    ):
        try:
            text = candidate.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return text
    return DEFAULT_ARMSTAT_VERSION


SERVER_VERSION = _server_version()

INSTRUCTIONS = (
    "armstat-mcp exposes the local armstat ARM64 monitor. Start with "
    "armstat_list for stable field IDs, groups, PMU events, and descriptions, "
    "then armstat_probe to inspect platform capabilities. Use armstat_capture "
    "for a bounded interval capture (iterations 1..3600; --diagnostics=json and "
    "--require-complete are always enabled and a timeout is enforced) and "
    "armstat_bundle to write a portable evidence directory containing capture, "
    "probe, fields, version, and manifest. On non-ARM hosts or when a source "
    "is unavailable, probe/capture return isError with structured diagnostics."
)


def _log(message: str) -> None:
    print(f"[{SERVER_NAME}] {message}", file=sys.stderr, flush=True)


def _debug(message: str) -> None:
    if _VERBOSE:
        _log(message)


class JsonRpcError(Exception):
    """Protocol-level JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Optional[object] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ToolArgumentError(Exception):
    """Invalid semantic arguments for a known tool (reported as isError)."""

    def __init__(self, message: str, details: Optional[Dict[str, object]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ArmstatResolutionError(Exception):
    """The armstat executable could not be resolved or executed."""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, object]] = None,
                 hint: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.hint = hint


@dataclass
class ProcessResult:
    argv: List[str]
    returncode: Optional[int]
    stdout: str
    stderr: str
    timed_out: bool
    elapsed_seconds: float
    spawn_error: Optional[str] = None
    spawn_error_kind: Optional[str] = None


def resolve_armstat(override: Optional[str] = None,
                    env: Optional[Dict[str, str]] = None) -> str:
    """Resolve armstat from --armstat, ARMSTAT_BIN, or PATH (in that order)."""
    environment = os.environ if env is None else env
    path_env = environment.get("PATH")
    candidate = override if override else environment.get("ARMSTAT_BIN")
    source = "--armstat" if override else "ARMSTAT_BIN"
    if candidate:
        expanded = os.path.expanduser(candidate)
        has_separator = os.sep in expanded or (
            os.altsep is not None and os.altsep in expanded
        )
        if has_separator or os.path.exists(expanded):
            path = os.path.abspath(expanded)
        else:
            found = shutil.which(expanded, path=path_env)
            if not found:
                raise ArmstatResolutionError(
                    "armstat_not_found",
                    f"armstat executable '{candidate}' from {source} was not found",
                    {"armstat": candidate, "source": source},
                    "Install armstat, or pass --armstat PATH / set ARMSTAT_BIN.",
                )
            path = found
        if not os.path.isfile(path):
            raise ArmstatResolutionError(
                "armstat_not_found",
                f"armstat path from {source} is not a file: {path}",
                {"armstat": path, "source": source},
                "Pass an executable armstat binary path.",
            )
        if not os.access(path, os.X_OK):
            raise ArmstatResolutionError(
                "armstat_not_executable",
                f"armstat path from {source} is not executable: {path}",
                {"armstat": path, "source": source},
                "Make the binary executable or pass a different --armstat/ARMSTAT_BIN.",
            )
        return path
    found = shutil.which("armstat", path=path_env)
    if not found:
        raise ArmstatResolutionError(
            "armstat_not_found",
            "armstat executable was not found",
            {"source": "PATH"},
            "Install armstat, pass --armstat PATH, or set ARMSTAT_BIN.",
        )
    return found


def _partial_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _run_process(argv: Sequence[str], timeout_seconds: float) -> ProcessResult:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
        return ProcessResult(
            argv=list(argv),
            returncode=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
            timed_out=False,
            elapsed_seconds=time.monotonic() - started,
        )
    except subprocess.TimeoutExpired as exc:
        return ProcessResult(
            argv=list(argv),
            returncode=None,
            stdout=_partial_text(exc.stdout),
            stderr=_partial_text(exc.stderr),
            timed_out=True,
            elapsed_seconds=time.monotonic() - started,
        )
    except OSError as exc:
        kind = "not_found"
        if isinstance(exc, PermissionError):
            kind = "permission_denied"
        return ProcessResult(
            argv=list(argv),
            returncode=None,
            stdout="",
            stderr="",
            timed_out=False,
            elapsed_seconds=time.monotonic() - started,
            spawn_error=str(exc),
            spawn_error_kind=kind,
        )


def _parse_diagnostics(stderr: str) -> Tuple[List[Dict[str, object]],
                                             Optional[Dict[str, object]],
                                             List[str]]:
    """Split stderr into structured diagnostic events, result event, and text."""
    diagnostics: List[Dict[str, object]] = []
    result: Optional[Dict[str, object]] = None
    plain: List[str] = []
    for line in stderr.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            plain.append(line)
            continue
        if isinstance(event, dict) and (
            "diagnostic_schema_version" in event
            or event.get("level") in {"error", "warning", "info", "debug", "result"}
        ):
            if event.get("level") == "result":
                result = event
            else:
                diagnostics.append(event)
        else:
            plain.append(line)
    return diagnostics, result, plain


def _first_error_event(diagnostics: Sequence[Dict[str, object]]
                       ) -> Optional[Dict[str, object]]:
    for event in diagnostics:
        if event.get("level") == "error":
            return event
    return None


def _summarize_stderr(stderr: str, fallback: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in lines:
        lowered = line.lower()
        if any(marker in lowered for marker in (
            "unrecognized option", "unknown option", "invalid option",
            "unsupported option",
        )):
            return line
    for line in lines:
        if line.startswith("Error:") or line.startswith("error:"):
            return line
    return lines[-1] if lines else fallback


def _looks_unsupported_option(stderr: str, option: Optional[str] = None) -> bool:
    lowered = stderr.lower()
    markers = (
        "unrecognized option", "unknown option", "invalid option",
        "unsupported option", "not supported",
    )
    if not any(marker in lowered for marker in markers):
        return False
    if option is None:
        return True
    return option in stderr


def _make_error(code: str, message: str,
                details: Optional[Dict[str, object]] = None,
                hint: Optional[str] = None) -> Dict[str, object]:
    error: Dict[str, object] = {"code": code, "message": message}
    if hint:
        error["hint"] = hint
    if details:
        error["details"] = details
    return error


def _json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False)


def _tool_result(structured: Dict[str, object], *,
                 text: Optional[str] = None, is_error: bool = False
                 ) -> Dict[str, object]:
    if text is None:
        text = _json_text(structured)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
        "isError": is_error,
    }


def _error_text(error: Dict[str, object]) -> str:
    text = f"{error.get('code', 'error')}: {error.get('message', '')}"
    hint = error.get("hint")
    if hint:
        text += f"\nNext: {hint}"
    return text


def _error_result(kind: str, error: Dict[str, object],
                  **extra: object) -> Dict[str, object]:
    structured: Dict[str, object] = {"kind": kind, "error": error}
    for key, value in extra.items():
        if value is not None:
            structured[key] = value
    return _tool_result(structured, text=_error_text(error), is_error=True)


def _diagnostic_error_details(diagnostics: Sequence[Dict[str, object]],
                              result: Optional[Dict[str, object]],
                              run: ProcessResult) -> Dict[str, object]:
    details: Dict[str, object] = {
        "exit_code": run.returncode,
        "timed_out": run.timed_out,
    }
    error_event = _first_error_event(diagnostics)
    if error_event is not None:
        details["diagnostic_code"] = error_event.get("code")
        details["next"] = error_event.get("next")
    if result is not None:
        details["result"] = result
    return details


def _missing_binary_error(kind: str, exc: ArmstatResolutionError) -> Dict[str, object]:
    error = _make_error(exc.code, exc.message, exc.details, exc.hint)
    return _error_result(kind, error)


def _spawn_error_result(kind: str, run: ProcessResult) -> Dict[str, object]:
    if run.spawn_error_kind == "not_found":
        code = "armstat_not_found"
        hint = "Install armstat, pass --armstat PATH, or set ARMSTAT_BIN."
    elif run.spawn_error_kind == "permission_denied":
        code = "armstat_not_executable"
        hint = "Make the binary executable or pass a different --armstat/ARMSTAT_BIN."
    else:
        code = "armstat_spawn_error"
        hint = "Check that armstat can be executed by this user."
    error = _make_error(
        code,
        f"could not execute armstat: {run.spawn_error}",
        {"armstat": run.argv[0], "errno": run.spawn_error},
        hint,
    )
    return _error_result(kind, error)


def _timeout_result(kind: str, run: ProcessResult, timeout_seconds: float,
                    diagnostics: Sequence[Dict[str, object]],
                    result: Optional[Dict[str, object]]) -> Dict[str, object]:
    error = _make_error(
        "armstat_timeout",
        f"armstat {kind} timed out after {timeout_seconds:g} seconds",
        {
            "timeout_seconds": timeout_seconds,
            "command": run.argv,
            "partial_stdout": run.stdout,
            "partial_stderr": run.stderr,
        },
        "Reduce iterations/interval, raise timeout_seconds, or check why armstat did not finish.",
    )
    return _error_result(
        kind, error,
        command=run.argv,
        timed_out=True,
        exit_code=run.returncode,
        elapsed_seconds=round(run.elapsed_seconds, 3),
        diagnostics=list(diagnostics),
        result=result,
        stderr=run.stderr,
        **({"stdout": run.stdout} if run.stdout else {}),
    )


# ---------------------------------------------------------------------------
# Tool argument validation
# ---------------------------------------------------------------------------

def _check_allowed_arguments(tool: str, arguments: Dict[str, object],
                             allowed: Iterable[str]) -> None:
    allowed_set = set(allowed)
    unknown = sorted(set(arguments) - allowed_set)
    if unknown:
        raise ToolArgumentError(
            f"unknown argument(s) for {tool}: {', '.join(unknown)}",
            {
                "tool": tool,
                "unknown_arguments": unknown,
                "allowed_arguments": sorted(allowed_set),
            },
        )


def _require_int(arguments: Dict[str, object], name: str, *,
                 required: bool = False,
                 default: Optional[int] = None) -> Optional[int]:
    if name not in arguments:
        if required:
            raise ToolArgumentError(
                f"{name} is required",
                {"field": name, "reason": "required"},
            )
        return default
    value = arguments[name]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolArgumentError(
            f"{name} must be an integer (got {value!r})",
            {"field": name, "value": value},
        )
    return value


def _iterations_arg(arguments: Dict[str, object]) -> int:
    value = _require_int(arguments, "iterations", required=True)
    assert value is not None
    if value < MIN_ITERATIONS or value > MAX_ITERATIONS:
        raise ToolArgumentError(
            f"iterations must be between {MIN_ITERATIONS} and {MAX_ITERATIONS} "
            f"(got {value})",
            {
                "field": "iterations",
                "value": value,
                "minimum": MIN_ITERATIONS,
                "maximum": MAX_ITERATIONS,
            },
        )
    return value


def _optional_number(arguments: Dict[str, object], name: str,
                     default: float) -> float:
    if name not in arguments:
        return default
    value = arguments[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolArgumentError(
            f"{name} must be a number (got {value!r})",
            {"field": name, "value": value},
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ToolArgumentError(
            f"{name} must be a finite number",
            {"field": name, "value": value},
        )
    return numeric


def _interval_arg(arguments: Dict[str, object]) -> float:
    value = _optional_number(arguments, "interval", 1.0)
    if value < MIN_INTERVAL or value > MAX_INTERVAL:
        raise ToolArgumentError(
            f"interval must be between {MIN_INTERVAL:g} and {MAX_INTERVAL:g} "
            f"seconds (got {value:g})",
            {
                "field": "interval",
                "value": value,
                "minimum": MIN_INTERVAL,
                "maximum": MAX_INTERVAL,
            },
        )
    return value


def _timeout_arg(arguments: Dict[str, object], default: float) -> float:
    value = _optional_number(arguments, "timeout_seconds", default)
    if value < MIN_TIMEOUT or value > MAX_TIMEOUT:
        raise ToolArgumentError(
            f"timeout_seconds must be between {MIN_TIMEOUT:g} and "
            f"{MAX_TIMEOUT:g} seconds (got {value:g})",
            {
                "field": "timeout_seconds",
                "value": value,
                "minimum": MIN_TIMEOUT,
                "maximum": MAX_TIMEOUT,
            },
        )
    return value


def _optional_bool(arguments: Dict[str, object], name: str) -> bool:
    if name not in arguments:
        return False
    value = arguments[name]
    if not isinstance(value, bool):
        raise ToolArgumentError(
            f"{name} must be a boolean (got {value!r})",
            {"field": name, "value": value},
        )
    return value


def _optional_enum(arguments: Dict[str, object], name: str,
                   choices: Sequence[str], default: Optional[str]) -> Optional[str]:
    if name not in arguments:
        return default
    value = arguments[name]
    if not isinstance(value, str) or value not in choices:
        rendered = ", ".join(choices)
        raise ToolArgumentError(
            f"{name} must be one of: {rendered} (got {value!r})",
            {"field": name, "value": value, "choices": list(choices)},
        )
    return value


def _format_arg(arguments: Dict[str, object], default: str) -> str:
    value = _optional_enum(arguments, "format", ("json", "ndjson", "csv"), default)
    assert value is not None
    return value


def _normalize_string_list(arguments: Dict[str, object], name: str,
                           item_type: str = "string") -> Optional[str]:
    if name not in arguments:
        return None
    value = arguments[name]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ToolArgumentError(
                f"{name} must not be empty",
                {"field": name},
            )
        return text
    if isinstance(value, list):
        if not value:
            raise ToolArgumentError(
                f"{name} must not be an empty array",
                {"field": name},
            )
        parts: List[str] = []
        for index, item in enumerate(value):
            if item_type == "cpu":
                if isinstance(item, bool) or not isinstance(item, (int, str)):
                    raise ToolArgumentError(
                        f"{name}[{index}] must be an integer or string",
                        {"field": name, "index": index, "value": item},
                    )
                if isinstance(item, int):
                    if item < 0:
                        raise ToolArgumentError(
                            f"{name}[{index}] must not be negative",
                            {"field": name, "index": index, "value": item},
                        )
                    parts.append(str(item))
                    continue
            elif not isinstance(item, str):
                raise ToolArgumentError(
                    f"{name}[{index}] must be a string",
                    {"field": name, "index": index, "value": item},
                )
            text = item.strip()
            if not text:
                raise ToolArgumentError(
                    f"{name}[{index}] must not be empty",
                    {"field": name, "index": index},
                )
            parts.append(text)
        return ",".join(parts)
    expected = "a string or an array of CPU IDs" if item_type == "cpu" else (
        "a string or an array of strings"
    )
    raise ToolArgumentError(
        f"{name} must be {expected} (got {value!r})",
        {"field": name, "value": value},
    )


def _selection_args(arguments: Dict[str, object], include_show_hide: bool) -> Tuple[Dict[str, object], List[str]]:
    selection: Dict[str, object] = {}
    if include_show_hide:
        selection["show"] = _normalize_string_list(arguments, "show")
        selection["hide"] = _normalize_string_list(arguments, "hide")
    selection["cpu"] = _normalize_string_list(arguments, "cpu", item_type="cpu")
    selection["pmu_events"] = _normalize_string_list(arguments, "pmu_events")
    selection["ipc"] = _optional_bool(arguments, "ipc")
    selection["no_perf"] = _optional_bool(arguments, "no_perf")
    selection["busy_source"] = _optional_enum(
        arguments, "busy_source",
        ("auto", "procstat", "schedstat", "task-clock"), None,
    )
    args: List[str] = []
    if selection.get("show") is not None:
        args += ["-s", str(selection["show"])]
    if selection.get("hide") is not None:
        args += ["-H", str(selection["hide"])]
    if selection.get("cpu") is not None:
        args += ["-c", str(selection["cpu"])]
    if selection.get("pmu_events") is not None:
        args += ["-p", str(selection["pmu_events"])]
    if selection.get("busy_source") is not None:
        args += ["-B", str(selection["busy_source"])]
    if selection.get("ipc"):
        args.append("-I")
    if selection.get("no_perf"):
        args.append("-P")
    return selection, args


def _validate_capture_args(arguments: Dict[str, object], *,
                           default_format: str,
                           require_directory: bool = False
                           ) -> Dict[str, object]:
    allowed = {
        "iterations", "interval", "format", "show", "hide", "cpu",
        "pmu_events", "ipc", "no_perf", "busy_source", "timeout_seconds",
    }
    if require_directory:
        allowed.add("directory")
    _check_allowed_arguments(
        TOOL_BUNDLE if require_directory else TOOL_CAPTURE, arguments, allowed
    )
    iterations = _iterations_arg(arguments)
    interval = _interval_arg(arguments)
    duration = iterations * interval
    if duration > MAX_CAPTURE_DURATION:
        raise ToolArgumentError(
            f"iterations*interval ({duration:g} seconds) exceeds the maximum "
            f"bounded capture duration of {MAX_CAPTURE_DURATION:g} seconds; "
            "reduce iterations or interval",
            {
                "field": "iterations/interval",
                "duration_seconds": duration,
                "maximum_duration_seconds": MAX_CAPTURE_DURATION,
            },
        )
    default_timeout = min(
        MAX_TIMEOUT, max(CAPTURE_TIMEOUT_MARGIN, duration + CAPTURE_TIMEOUT_MARGIN)
    )
    timeout_seconds = _timeout_arg(arguments, default_timeout)
    fmt = _format_arg(arguments, default_format)
    selection, selection_cli = _selection_args(arguments, include_show_hide=True)
    directory: Optional[str] = None
    if require_directory:
        raw_directory = arguments.get("directory")
        if raw_directory is None:
            raise ToolArgumentError(
                "directory is required",
                {"field": "directory", "reason": "required"},
            )
        if not isinstance(raw_directory, str) or not raw_directory.strip():
            raise ToolArgumentError(
                "directory must be a non-empty path string",
                {"field": "directory", "value": raw_directory},
            )
        if "\x00" in raw_directory:
            raise ToolArgumentError(
                "directory must not contain NUL bytes",
                {"field": "directory"},
            )
        directory = os.path.abspath(os.path.expanduser(raw_directory))
        if os.path.exists(directory):
            if not os.path.isdir(directory):
                raise ToolArgumentError(
                    f"directory exists and is not a directory: {directory}",
                    {"field": "directory", "directory": directory},
                )
            raise ToolArgumentError(
                f"bundle directory already exists; choose a new directory "
                f"path: {directory}",
                {
                    "field": "directory",
                    "directory": directory,
                    "reason": "exists",
                },
            )
    return {
        "iterations": iterations,
        "interval": interval,
        "format": fmt,
        "selection": selection,
        "selection_cli": selection_cli,
        "timeout_seconds": timeout_seconds,
        "duration_seconds": duration,
        "directory": directory,
    }


# ---------------------------------------------------------------------------
# Output parsing
# ---------------------------------------------------------------------------

def _parse_capture_output(raw: str, fmt: str) -> List[object]:
    if fmt == "json":
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"capture output is not valid JSON: {exc}") from exc
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            return [parsed]
        raise ValueError("capture JSON output must be an array of interval objects")
    if fmt == "ndjson":
        records: List[object] = []
        for line_number, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"capture NDJSON line {line_number} is not valid JSON: {exc}"
                ) from exc
            records.append(record)
        return records
    if fmt == "csv":
        reader = csv.DictReader(io.StringIO(raw))
        if reader.fieldnames is None:
            raise ValueError("capture CSV output has no header row")
        return list(reader)
    raise ValueError(f"unsupported capture format: {fmt}")


def _check_complete(iterations: int, records: Optional[Sequence[object]],
                    result: Optional[Dict[str, object]]) -> Dict[str, object]:
    """Return completeness details; raise ValueError when incomplete."""
    emitted: Optional[int] = None
    result_complete: Optional[bool] = None
    status: Optional[object] = None
    if result is not None:
        status = result.get("status")
        complete_value = result.get("complete")
        if isinstance(complete_value, bool):
            result_complete = complete_value
        emitted_value = result.get("emitted_intervals")
        if isinstance(emitted_value, int) and not isinstance(emitted_value, bool):
            emitted = emitted_value
        if result_complete is False or (
            status is not None and status not in ("ok",)
        ):
            raise ValueError(
                f"armstat reported an incomplete or failed result "
                f"(status={status!r}, complete={result_complete!r})"
            )
        requested_value = result.get("requested_intervals")
        if (isinstance(requested_value, int)
                and not isinstance(requested_value, bool)
                and requested_value != iterations):
            raise ValueError(
                f"armstat result requested {requested_value} intervals, "
                f"but the tool requested {iterations}"
            )
        if emitted is not None and emitted < iterations:
            raise ValueError(
                f"armstat emitted {emitted} of {iterations} requested intervals"
            )
    if records is not None and len(records) < iterations:
        raise ValueError(
            f"capture produced {len(records)} records but {iterations} were requested"
        )
    return {
        "complete": True,
        "requested_intervals": iterations,
        "emitted_intervals": (
            emitted if emitted is not None
            else (len(records) if records is not None else None)
        ),
        "result_complete": result_complete,
    }


# ---------------------------------------------------------------------------
# MCP tool schemas
# ---------------------------------------------------------------------------

_ITERATIONS_SCHEMA = {
    "type": "integer",
    "minimum": MIN_ITERATIONS,
    "maximum": MAX_ITERATIONS,
    "description": (
        "Required bounded number of intervals/samples (1..3600). The tool "
        "always passes --num_iterations N with --require-complete."
    ),
}
_INTERVAL_SCHEMA = {
    "type": "number",
    "minimum": MIN_INTERVAL,
    "maximum": MAX_INTERVAL,
    "default": 1.0,
    "description": "Seconds between samples (default 1.0; CLI --interval).",
}
_FORMAT_SCHEMA_JSON = {
    "type": "string",
    "enum": ["json", "ndjson", "csv"],
    "default": "json",
    "description": (
        "Interval export format. json is one JSON array of interval objects; "
        "ndjson is one object per line; csv is a header plus rows."
    ),
}
_FORMAT_SCHEMA_NDJSON = dict(_FORMAT_SCHEMA_JSON, default="ndjson")
_SHOW_SCHEMA = {
    "type": ["string", "array"],
    "items": {"type": "string"},
    "minItems": 1,
    "description": (
        "Show only these column groups or stable field IDs, for example "
        "\"cpu,freq\" or [\"cpu\", \"freq\"] (CLI --show; repeated/tokens form "
        "one union, and -H/--hide always subtracts last)."
    ),
}
_HIDE_SCHEMA = {
    "type": ["string", "array"],
    "items": {"type": "string"},
    "minItems": 1,
    "description": (
        "Hide these column groups or stable field IDs, for example "
        "\"idle\" or [\"idle\", \"pmu\"] (CLI --hide; always wins regardless "
        "of option order, and hiding all fields leaves no output)."
    ),
}
_CPU_SCHEMA = {
    "type": ["string", "array"],
    "items": {"type": ["integer", "string"]},
    "minItems": 1,
    "description": (
        "Restrict to real CPU IDs/ranges (for example \"0,1,4-7\" or "
        "\"0..3\"), or use \"core\"/\"package\" for one representative CPU "
        "per core/package; arrays such as [0, 1, 4] also work. This filters "
        "sampling and CPU-derived SUM (CLI --cpu)."
    ),
}
_PMU_EVENTS_SCHEMA = {
    "type": ["string", "array"],
    "items": {"type": "string"},
    "minItems": 1,
    "description": (
        "Raw PMU event names, for example \"cycles,instructions\" or "
        "[\"cycles\", \"instructions\"] (CLI --pmu-events)."
    ),
}
_IPC_SCHEMA = {
    "type": "boolean",
    "default": False,
    "description": "Enable cycles/instructions PMU and IPC columns (CLI --ipc).",
}
_NO_PERF_SCHEMA = {
    "type": "boolean",
    "default": False,
    "description": (
        "Disable perf-backed PMU collection (CLI --no-perf). Conflicts with "
        "explicit ipc/pmu_events requests; armstat reports the conflict."
    ),
}
_BUSY_SOURCE_SCHEMA = {
    "type": "string",
    "enum": ["auto", "procstat", "schedstat", "task-clock"],
    "description": "Busy/Idle source hint (CLI --busy-source).",
}
_TIMEOUT_SCHEMA = {
    "type": "number",
    "minimum": MIN_TIMEOUT,
    "maximum": MAX_TIMEOUT,
    "description": (
        "Maximum seconds to wait for armstat. Defaults: list 30 s, probe "
        "60 s, capture/bundle = iterations*interval + 10 s (minimum 10 s, "
        "bounded)."
    ),
}
_DIRECTORY_SCHEMA = {
    "type": "string",
    "minLength": 1,
    "description": (
        "New directory for the evidence bundle. armstat --bundle creates the "
        "directory; an existing path is rejected so evidence is never "
        "overwritten."
    ),
}


def _selection_properties() -> Dict[str, object]:
    return {
        "show": _SHOW_SCHEMA,
        "hide": _HIDE_SCHEMA,
        "cpu": _CPU_SCHEMA,
        "pmu_events": _PMU_EVENTS_SCHEMA,
        "ipc": _IPC_SCHEMA,
        "no_perf": _NO_PERF_SCHEMA,
        "busy_source": _BUSY_SOURCE_SCHEMA,
    }


def _capture_properties(format_schema: Dict[str, object]) -> Dict[str, object]:
    properties: Dict[str, object] = {
        "iterations": _ITERATIONS_SCHEMA,
        "interval": _INTERVAL_SCHEMA,
        "format": format_schema,
    }
    properties.update(_selection_properties())
    properties["timeout_seconds"] = _TIMEOUT_SCHEMA
    return properties


TOOLS: List[Dict[str, object]] = [
    {
        "name": TOOL_LIST,
        "description": (
            "Read armstat static metadata via 'armstat --list -f json': "
            "column groups, stable field IDs, scopes, types, units, labels, "
            "JSON keys/paths, descriptions, availability, PMU events, and "
            "notes. Accepts list_schema_version 1 or 2. This reads the field "
            "registry only; it does not probe hardware or start a capture."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "timeout_seconds": _TIMEOUT_SCHEMA,
            },
            "additionalProperties": False,
        },
    },
    {
        "name": TOOL_PROBE,
        "description": (
            "Probe platform identity and capabilities via "
            "'armstat --probe -f json': CPU identity/topology, idle and "
            "Busy/Idle sources, temperature policy/sensors, cpufreq/uncore, "
            "and open-only PMU results. Supports cpu, busy_source, "
            "pmu_events, ipc, and no_perf selection. Returns the structured "
            "probe plus JSON diagnostics (text diagnostics fallback on older "
            "armstat builds). On non-ARM hosts or unavailable sources the "
            "tool returns isError with structured diagnostics."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "cpu": _CPU_SCHEMA,
                "busy_source": _BUSY_SOURCE_SCHEMA,
                "pmu_events": _PMU_EVENTS_SCHEMA,
                "ipc": _IPC_SCHEMA,
                "no_perf": _NO_PERF_SCHEMA,
                "timeout_seconds": _TIMEOUT_SCHEMA,
            },
            "additionalProperties": False,
        },
    },
    {
        "name": TOOL_CAPTURE,
        "description": (
            "Run a bounded interval capture via 'armstat -f <format> -n N "
            "-i <interval> -o FILE --diagnostics=json --require-complete'. "
            "iterations is required (1..3600); interval defaults to 1.0 s; "
            "format is json, ndjson, or csv. Optional show/hide/cpu/"
            "pmu_events/ipc/no_perf/busy_source select columns and CPUs. A "
            "timeout is enforced and incomplete captures return isError. "
            "Returns parsed records, raw output, diagnostics, and the final "
            "result event."
        ),
        "inputSchema": {
            "type": "object",
            "properties": _capture_properties(_FORMAT_SCHEMA_JSON),
            "required": ["iterations"],
            "additionalProperties": False,
        },
    },
    {
        "name": TOOL_BUNDLE,
        "description": (
            "Create a portable evidence bundle directory via "
            "'armstat --bundle DIR': interval capture, probe, fields, version, "
            "and manifest. Accepts the same bounded/selection parameters as "
            "armstat_capture plus a required new directory. "
            "--diagnostics=json and --require-complete are forced and a "
            "timeout is enforced. Returns the parsed manifest, relative file "
            "list, file details, diagnostics, and result. If the installed "
            "armstat does not support --bundle, returns a clear "
            "bundle_unsupported isError."
        ),
        "inputSchema": {
            "type": "object",
            "properties": dict(
                _capture_properties(_FORMAT_SCHEMA_NDJSON),
                directory=_DIRECTORY_SCHEMA,
            ),
            "required": ["iterations", "directory"],
            "additionalProperties": False,
        },
    },
]


# ---------------------------------------------------------------------------
# MCP / JSON-RPC server
# ---------------------------------------------------------------------------

def _ok_response(request_id: object, result: object) -> Dict[str, object]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error_response(request_id: object, code: int, message: str,
                    data: Optional[object] = None) -> Dict[str, object]:
    error: Dict[str, object] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r}")


def _write_message(stream, payload: Dict[str, object]) -> None:
    encoded = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    stream.write(encoded + b"\n")
    stream.flush()


class ArmstatMcpServer:
    """Line-delimited JSON-RPC handler for the armstat MCP tools."""

    def __init__(self, armstat: Optional[str] = None, verbose: bool = False):
        self.armstat_override = armstat
        self.verbose = verbose
        self.protocol_version: Optional[str] = None

    def _debug(self, message: str) -> None:
        if self.verbose:
            _log(message)

    def _resolve(self) -> str:
        return resolve_armstat(self.armstat_override)

    # -- JSON-RPC dispatch -------------------------------------------------

    def handle_message(self, message: object) -> Optional[Dict[str, object]]:
        if isinstance(message, list):
            return _error_response(
                None, INVALID_REQUEST,
                "Batch JSON-RPC requests are not supported",
            )
        if not isinstance(message, dict):
            return _error_response(
                None, INVALID_REQUEST, "JSON-RPC message must be an object"
            )
        has_id = "id" in message
        request_id = message.get("id")
        if message.get("jsonrpc") != "2.0":
            return _error_response(
                request_id if has_id else None,
                INVALID_REQUEST,
                "JSON-RPC message must use jsonrpc '2.0'",
            )
        method = message.get("method")
        if not isinstance(method, str):
            return _error_response(
                request_id if has_id else None,
                INVALID_REQUEST,
                "JSON-RPC method must be a string",
            )
        if not has_id:
            self._handle_notification(method, message.get("params"))
            return None
        try:
            result = self._dispatch(method, message.get("params"))
        except JsonRpcError as exc:
            return _error_response(request_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # pragma: no cover - defensive protocol guard
            _log(f"internal protocol error in {method}: {exc!r}")
            return _error_response(
                request_id, INTERNAL_ERROR, "Internal error",
                {"detail": str(exc)},
            )
        return _ok_response(request_id, result)

    def _handle_notification(self, method: str, params: object) -> None:
        if method == "notifications/initialized":
            self._debug("client initialized")
            return
        if method.startswith("notifications/"):
            self._debug(f"ignored notification {method}")
            return
        self._debug(f"ignored notification-like message {method}")

    def _dispatch(self, method: str, params: object) -> object:
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        if method == "tools/list":
            if params is not None and not isinstance(params, dict):
                raise JsonRpcError(
                    INVALID_PARAMS, "tools/list params must be an object"
                )
            return {"tools": TOOLS}
        if method == "tools/call":
            return self._tools_call(params)
        if method == "notifications/initialized":
            return {}
        if method.startswith("notifications/"):
            return {}
        raise JsonRpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def _initialize(self, params: object) -> Dict[str, object]:
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise JsonRpcError(
                INVALID_PARAMS, "initialize params must be an object"
            )
        requested = params.get("protocolVersion")
        negotiated = LATEST_PROTOCOL_VERSION
        if isinstance(requested, str):
            if requested in SUPPORTED_PROTOCOL_VERSIONS:
                negotiated = requested
            else:
                _log(
                    f"unsupported client protocolVersion {requested!r}; "
                    f"offering {negotiated}"
                )
        elif requested is not None:
            raise JsonRpcError(
                INVALID_PARAMS, "protocolVersion must be a string"
            )
        self.protocol_version = negotiated
        self._debug(f"initialize: negotiated protocol {negotiated}")
        return {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        }

    def _tools_call(self, params: object) -> Dict[str, object]:
        if not isinstance(params, dict):
            raise JsonRpcError(
                INVALID_PARAMS, "tools/call params must be an object"
            )
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise JsonRpcError(
                INVALID_PARAMS, "tools/call requires a non-empty string 'name'"
            )
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise JsonRpcError(
                INVALID_PARAMS, "tools/call 'arguments' must be an object"
            )
        if name not in TOOL_NAMES:
            raise JsonRpcError(
                INVALID_PARAMS,
                f"Unknown tool: {name}",
                {"tool": name, "availableTools": list(TOOL_NAMES)},
            )
        self._debug(f"tools/call {name}")
        started = time.monotonic()
        try:
            if name == TOOL_LIST:
                result = self._tool_list(arguments)
            elif name == TOOL_PROBE:
                result = self._tool_probe(arguments)
            elif name == TOOL_CAPTURE:
                result = self._tool_capture(arguments)
            else:
                result = self._tool_bundle(arguments)
        except ToolArgumentError as exc:
            error = _make_error("invalid_arguments", exc.message, exc.details)
            result = _error_result(name, error)
        except ArmstatResolutionError as exc:
            result = _missing_binary_error(name, exc)
        except Exception as exc:  # pragma: no cover - defensive tool guard
            _log(f"internal error in tool {name}: {exc!r}")
            error = _make_error(
                "internal_error",
                f"internal error in {name}: {exc}",
                {"exception": type(exc).__name__},
            )
            result = _error_result(name, error)
        outcome = "error" if result.get("isError") else "ok"
        _log(
            f"tools/call {name} -> {outcome} "
            f"({time.monotonic() - started:.2f}s)"
        )
        return result

    # -- Tool implementations ---------------------------------------------

    def _tool_list(self, arguments: Dict[str, object]) -> Dict[str, object]:
        _check_allowed_arguments(TOOL_LIST, arguments, {"timeout_seconds"})
        timeout_seconds = _timeout_arg(arguments, DEFAULT_LIST_TIMEOUT)
        armstat = self._resolve()
        argv = [armstat, "--list", "-f", "json"]
        run = _run_process(argv, timeout_seconds)
        if run.spawn_error:
            return _spawn_error_result(TOOL_LIST, run)
        diagnostics, result, _plain = _parse_diagnostics(run.stderr)
        if run.timed_out:
            return _timeout_result(
                TOOL_LIST, run, timeout_seconds, diagnostics, result
            )
        if run.returncode != 0:
            message = _summarize_stderr(
                run.stderr,
                f"armstat --list failed with exit code {run.returncode}",
            )
            error = _make_error(
                "armstat_failed", message,
                _diagnostic_error_details(diagnostics, result, run),
                "Run 'armstat --list -f json' manually to inspect the failure.",
            )
            return _error_result(
                TOOL_LIST, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                stdout=run.stdout or None,
            )
        try:
            metadata = json.loads(run.stdout)
        except json.JSONDecodeError as exc:
            error = _make_error(
                "invalid_output",
                f"armstat --list did not return valid JSON: {exc}",
                {"stdout": run.stdout, "stderr": run.stderr},
                "Check that the installed armstat supports '--list -f json'.",
            )
            return _error_result(
                TOOL_LIST, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                stderr=run.stderr,
            )
        if not isinstance(metadata, dict):
            error = _make_error(
                "invalid_output",
                "armstat --list JSON must be an object",
                {"stdout": run.stdout, "stderr": run.stderr},
            )
            return _error_result(
                TOOL_LIST, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                stderr=run.stderr,
            )
        return _tool_result(metadata)

    def _tool_probe(self, arguments: Dict[str, object]) -> Dict[str, object]:
        allowed = {"cpu", "busy_source", "pmu_events", "ipc", "no_perf",
                   "timeout_seconds"}
        _check_allowed_arguments(TOOL_PROBE, arguments, allowed)
        timeout_seconds = _timeout_arg(arguments, DEFAULT_PROBE_TIMEOUT)
        _selection, selection_cli = _selection_args(
            arguments, include_show_hide=False
        )
        armstat = self._resolve()
        argv = [armstat, "--probe", "-f", "json",
                "--diagnostics=json", *selection_cli]
        run = _run_process(argv, timeout_seconds)
        if run.spawn_error:
            return _spawn_error_result(TOOL_PROBE, run)
        diagnostics, result, plain = _parse_diagnostics(run.stderr)
        diagnostics_fallback = False
        if (run.returncode != 0 and not run.timed_out
                and (not diagnostics and result is None
                     or _looks_unsupported_option(run.stderr, "--diagnostics"))):
            # Older armstat builds lack --diagnostics=json.  Probe is not a
            # capture, so retry without the flag and return text diagnostics.
            diagnostics_fallback = True
            argv = [armstat, "--probe", "-f", "json", *selection_cli]
            self._debug("retrying probe without --diagnostics=json")
            run = _run_process(argv, timeout_seconds)
            if run.spawn_error:
                return _spawn_error_result(TOOL_PROBE, run)
            diagnostics, result, plain = _parse_diagnostics(run.stderr)
        if run.timed_out:
            return _timeout_result(
                TOOL_PROBE, run, timeout_seconds, diagnostics, result
            )
        if run.returncode != 0:
            error_event = _first_error_event(diagnostics)
            if error_event is not None:
                message = str(error_event.get("message") or
                              _summarize_stderr(run.stderr, "probe failed"))
            else:
                message = _summarize_stderr(
                    run.stderr,
                    f"armstat --probe failed with exit code {run.returncode}",
                )
            details = _diagnostic_error_details(diagnostics, result, run)
            if error_event is not None:
                details["message"] = error_event.get("message")
                details["code"] = error_event.get("code")
            hint = (
                error_event.get("next") if error_event is not None else None
            ) or (
                "Run 'armstat --probe -f json' directly to inspect platform "
                "requirements; probe/capture require ARM64 Linux sources."
            )
            code = "armstat_failed"
            if _looks_unsupported_option(run.stderr):
                code = "unsupported_option"
                message = (
                    "installed armstat does not support an option required by "
                    "armstat_probe: " + message
                )
                hint = "Upgrade armstat to a build with --diagnostics=json support."
            error = _make_error(code, message, details, hint)
            return _error_result(
                TOOL_PROBE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                stdout=run.stdout or None,
                diagnostics_fallback=True if diagnostics_fallback else None,
            )
        try:
            probe = json.loads(run.stdout)
        except json.JSONDecodeError as exc:
            error = _make_error(
                "invalid_output",
                f"armstat --probe did not return valid JSON: {exc}",
                {"stdout": run.stdout, "stderr": run.stderr},
                "Check that the installed armstat supports '--probe -f json'.",
            )
            return _error_result(
                TOOL_PROBE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                stdout=run.stdout,
            )
        if not isinstance(probe, dict):
            error = _make_error(
                "invalid_output",
                "armstat --probe JSON must be an object",
                {"stdout": run.stdout, "stderr": run.stderr},
            )
            return _error_result(
                TOOL_PROBE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                stdout=run.stdout,
            )
        if result is not None and result.get("status") not in (None, "ok"):
            error = _make_error(
                "armstat_failed",
                "armstat probe reported a non-ok result status",
                _diagnostic_error_details(diagnostics, result, run),
            )
            return _error_result(
                TOOL_PROBE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                probe=probe,
                stderr=run.stderr,
            )
        structured: Dict[str, object] = {
            "kind": TOOL_PROBE,
            "probe": probe,
            "diagnostics": diagnostics,
            "result": result,
            "command": argv,
            "exit_code": run.returncode,
            "elapsed_seconds": round(run.elapsed_seconds, 3),
            "armstat": armstat,
        }
        if plain:
            structured["unparsed_stderr"] = plain
        if diagnostics_fallback:
            structured["diagnostics_fallback"] = True
        return _tool_result(structured)

    def _capture_argv(self, armstat: str, cfg: Dict[str, object],
                      output_path: Path) -> List[str]:
        return [
            armstat,
            "-f", str(cfg["format"]),
            "-n", str(cfg["iterations"]),
            "-i", str(cfg["interval"]),
            *list(cfg["selection_cli"]),  # type: ignore[arg-type]
            "--diagnostics=json",
            "--require-complete",
            "-o", str(output_path),
        ]

    def _tool_capture(self, arguments: Dict[str, object]) -> Dict[str, object]:
        cfg = _validate_capture_args(arguments, default_format="json")
        armstat = self._resolve()
        iterations = int(cfg["iterations"])
        interval = float(cfg["interval"])
        fmt = str(cfg["format"])
        timeout_seconds = float(cfg["timeout_seconds"])
        with tempfile.TemporaryDirectory(prefix="armstat-mcp-capture-") as tmpdir:
            output_path = Path(tmpdir) / f"capture.{fmt}"
            argv = self._capture_argv(armstat, cfg, output_path)
            run = _run_process(argv, timeout_seconds)
            raw = ""
            if output_path.is_file():
                try:
                    raw = output_path.read_text(
                        encoding="utf-8", errors="replace"
                    )
                except OSError:
                    raw = ""
            # Be tolerant of wrappers/mocks that ignore -o and write the
            # capture to stdout; the real CLI writes the requested file.
            if not raw and run.returncode == 0 and run.stdout:
                raw = run.stdout
            diagnostics, result, plain = _parse_diagnostics(run.stderr)
            if run.spawn_error:
                return _spawn_error_result(TOOL_CAPTURE, run)
            if run.timed_out:
                error = _make_error(
                    "armstat_timeout",
                    f"armstat capture timed out after {timeout_seconds:g} seconds",
                    {
                        "timeout_seconds": timeout_seconds,
                        "command": argv,
                        "iterations": iterations,
                        "interval": interval,
                        "format": fmt,
                        "partial_stdout": run.stdout,
                        "partial_stderr": run.stderr,
                    },
                    "Reduce iterations/interval, raise timeout_seconds, or check why armstat did not finish.",
                )
                return _error_result(
                    TOOL_CAPTURE, error,
                    command=argv,
                    timed_out=True,
                    exit_code=run.returncode,
                    elapsed_seconds=round(run.elapsed_seconds, 3),
                    diagnostics=diagnostics or None,
                    result=result,
                    stderr=run.stderr,
                    stdout=run.stdout or None,
                    raw=raw or None,
                )
            partial_records: Optional[List[object]] = None
            partial_parse_error: Optional[str] = None
            if raw:
                try:
                    partial_records = _parse_capture_output(raw, fmt)
                except ValueError as exc:
                    partial_parse_error = str(exc)
            if run.returncode != 0:
                error_event = _first_error_event(diagnostics)
                if error_event is not None:
                    message = str(error_event.get("message") or
                                  _summarize_stderr(run.stderr, "capture failed"))
                else:
                    message = _summarize_stderr(
                        run.stderr,
                        f"armstat capture failed with exit code {run.returncode}",
                    )
                details = _diagnostic_error_details(diagnostics, result, run)
                details.update({
                    "iterations": iterations,
                    "interval": interval,
                    "format": fmt,
                })
                if partial_parse_error:
                    details["parse_error"] = partial_parse_error
                if error_event is not None:
                    details["message"] = error_event.get("message")
                    details["code"] = error_event.get("code")
                code = "armstat_failed"
                hint = (
                    error_event.get("next") if error_event is not None else None
                ) or (
                    "Run the same armstat capture manually to inspect the failure; "
                    "capture requires ARM64 Linux sources and bounded iterations."
                )
                if (_looks_unsupported_option(run.stderr, "--diagnostics")
                        or _looks_unsupported_option(run.stderr, "--require-complete")):
                    code = "unsupported_option"
                    message = (
                        "installed armstat does not support the capture flags "
                        "required by armstat_capture (--diagnostics=json and "
                        "--require-complete): " + message
                    )
                    hint = (
                        "Upgrade armstat to a build with structured diagnostics "
                        "and --require-complete support."
                    )
                error = _make_error(code, message, details, hint)
                return _error_result(
                    TOOL_CAPTURE, error,
                    command=argv,
                    exit_code=run.returncode,
                    elapsed_seconds=round(run.elapsed_seconds, 3),
                    diagnostics=diagnostics or None,
                    result=result,
                    stderr=run.stderr,
                    stdout=run.stdout or None,
                    raw=raw or None,
                    records=partial_records,
                )
            if not raw:
                error = _make_error(
                    "invalid_output",
                    "armstat capture exited 0 but produced no output",
                    {"stdout": run.stdout, "stderr": run.stderr},
                    "Check armstat output redirection (-o FILE) and format support.",
                )
                return _error_result(
                    TOOL_CAPTURE, error,
                    command=argv,
                    exit_code=run.returncode,
                    elapsed_seconds=round(run.elapsed_seconds, 3),
                    diagnostics=diagnostics or None,
                    result=result,
                    stderr=run.stderr,
                )
            try:
                records = _parse_capture_output(raw, fmt)
            except ValueError as exc:
                error = _make_error(
                    "invalid_output",
                    f"could not parse armstat capture output: {exc}",
                    {"format": fmt, "raw": raw, "stderr": run.stderr},
                    "Inspect raw output and retry with a supported format.",
                )
                return _error_result(
                    TOOL_CAPTURE, error,
                    command=argv,
                    exit_code=run.returncode,
                    elapsed_seconds=round(run.elapsed_seconds, 3),
                    diagnostics=diagnostics or None,
                    result=result,
                    stderr=run.stderr,
                    raw=raw,
                )
            try:
                completeness = _check_complete(iterations, records, result)
            except ValueError as exc:
                error = _make_error(
                    "incomplete_capture", str(exc),
                    {
                        "iterations": iterations,
                        "interval": interval,
                        "format": fmt,
                        "emitted_records": len(records),
                        "emitted_intervals": (
                            result.get("emitted_intervals")
                            if result is not None else None
                        ),
                    },
                    "--require-complete was applied; inspect diagnostics/result "
                    "and consider a smaller bounded capture.",
                )
                return _error_result(
                    TOOL_CAPTURE, error,
                    command=argv,
                    exit_code=run.returncode,
                    elapsed_seconds=round(run.elapsed_seconds, 3),
                    diagnostics=diagnostics or None,
                    result=result,
                    stderr=run.stderr,
                    raw=raw,
                    records=records,
                )
            structured: Dict[str, object] = {
                "kind": TOOL_CAPTURE,
                "format": fmt,
                "iterations": iterations,
                "interval": interval,
                "records": records,
                "raw": raw,
                "diagnostics": diagnostics,
                "result": result,
                "requested_intervals": iterations,
                "emitted_intervals": completeness["emitted_intervals"],
                "complete": True,
                "command": argv,
                "exit_code": run.returncode,
                "elapsed_seconds": round(run.elapsed_seconds, 3),
                "armstat": armstat,
            }
            if plain:
                structured["unparsed_stderr"] = plain
            return _tool_result(structured)

    def _bundle_argv(self, armstat: str, cfg: Dict[str, object]) -> List[str]:
        return [
            armstat,
            "--bundle", str(cfg["directory"]),
            "-f", str(cfg["format"]),
            "-n", str(cfg["iterations"]),
            "-i", str(cfg["interval"]),
            *list(cfg["selection_cli"]),  # type: ignore[arg-type]
            "--diagnostics=json",
            "--require-complete",
        ]

    def _tool_bundle(self, arguments: Dict[str, object]) -> Dict[str, object]:
        cfg = _validate_capture_args(
            arguments, default_format="ndjson", require_directory=True
        )
        armstat = self._resolve()
        iterations = int(cfg["iterations"])
        interval = float(cfg["interval"])
        fmt = str(cfg["format"])
        timeout_seconds = float(cfg["timeout_seconds"])
        directory = str(cfg["directory"])
        argv = self._bundle_argv(armstat, cfg)
        run = _run_process(argv, timeout_seconds)
        diagnostics, result, plain = _parse_diagnostics(run.stderr)
        if run.spawn_error:
            return _spawn_error_result(TOOL_BUNDLE, run)
        if run.timed_out:
            error = _make_error(
                "armstat_timeout",
                f"armstat bundle timed out after {timeout_seconds:g} seconds",
                {
                    "timeout_seconds": timeout_seconds,
                    "command": argv,
                    "directory": directory,
                    "iterations": iterations,
                    "interval": interval,
                    "partial_stdout": run.stdout,
                    "partial_stderr": run.stderr,
                },
                "Reduce iterations/interval, raise timeout_seconds, or remove the partial bundle directory before retrying.",
            )
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                timed_out=True,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                stdout=run.stdout or None,
                directory=directory,
            )
        if run.returncode != 0:
            error_event = _first_error_event(diagnostics)
            if error_event is not None:
                message = str(error_event.get("message") or
                              _summarize_stderr(run.stderr, "bundle failed"))
            else:
                message = _summarize_stderr(
                    run.stderr,
                    f"armstat --bundle failed with exit code {run.returncode}",
                )
            details = _diagnostic_error_details(diagnostics, result, run)
            details.update({
                "directory": directory,
                "iterations": iterations,
                "interval": interval,
                "format": fmt,
            })
            if error_event is not None:
                details["message"] = error_event.get("message")
                details["code"] = error_event.get("code")
            code = "armstat_failed"
            hint = (
                error_event.get("next") if error_event is not None else None
            ) or (
                "Run armstat --bundle DIR manually to inspect the failure; "
                "the bundle directory must be a new directory (existing paths "
                "are not overwritten)."
            )
            if _looks_unsupported_option(run.stderr, "--bundle"):
                code = "bundle_unsupported"
                message = (
                    "installed armstat does not support --bundle evidence "
                    "bundles: " + message
                )
                hint = (
                    "Upgrade armstat to a build with --bundle support, or use "
                    "armstat_capture plus armstat_probe/armstat_list separately."
                )
            error = _make_error(code, message, details, hint)
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                stdout=run.stdout or None,
                directory=directory,
            )
        bundle_dir = Path(directory)
        if not bundle_dir.is_dir():
            error = _make_error(
                "bundle_missing",
                f"armstat exited 0 but did not create bundle directory: {directory}",
                {"stdout": run.stdout, "stderr": run.stderr},
                "Check the --bundle path and permissions; retry with a new directory.",
            )
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                directory=directory,
            )
        files: List[str] = []
        file_details: List[Dict[str, object]] = []
        try:
            for path in sorted(bundle_dir.rglob("*")):
                if not path.is_file():
                    continue
                relative = path.relative_to(bundle_dir).as_posix()
                files.append(relative)
                file_details.append({
                    "path": relative,
                    "size_bytes": path.stat().st_size,
                })
        except OSError as exc:
            error = _make_error(
                "bundle_unreadable",
                f"could not enumerate bundle files: {exc}",
                {"directory": directory},
            )
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                directory=directory,
            )
        if not files:
            error = _make_error(
                "bundle_empty",
                f"bundle directory is empty: {directory}",
                {"directory": directory},
                "Inspect armstat --bundle output and diagnostics.",
            )
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                directory=directory,
            )
        manifest, manifest_path, manifest_error = _load_bundle_manifest(bundle_dir)
        if manifest_error is not None:
            error = _make_error(
                "manifest_invalid", manifest_error,
                {"directory": directory, "files": files},
                "Inspect the bundle manifest or regenerate the bundle with a build that supports --bundle.",
            )
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                directory=directory,
                files=files,
                file_details=file_details,
                manifest_path=manifest_path,
            )
        if manifest is None:
            error = _make_error(
                "manifest_missing",
                "bundle directory contains no recognizable evidence manifest",
                {"directory": directory, "files": files},
                "Ensure armstat --bundle created manifest.json; upgrade armstat if needed.",
            )
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                directory=directory,
                files=files,
                file_details=file_details,
            )
        try:
            completeness = _check_complete(iterations, None, result)
        except ValueError as exc:
            error = _make_error(
                "incomplete_capture", str(exc),
                {
                    "iterations": iterations,
                    "interval": interval,
                    "format": fmt,
                    "directory": directory,
                },
                "Inspect diagnostics/result; --require-complete was applied.",
            )
            return _error_result(
                TOOL_BUNDLE, error,
                command=argv,
                exit_code=run.returncode,
                elapsed_seconds=round(run.elapsed_seconds, 3),
                diagnostics=diagnostics or None,
                result=result,
                stderr=run.stderr,
                directory=directory,
                manifest=manifest,
                manifest_path=manifest_path,
                files=files,
                file_details=file_details,
            )
        structured: Dict[str, object] = {
            "kind": TOOL_BUNDLE,
            "directory": directory,
            "format": fmt,
            "iterations": iterations,
            "interval": interval,
            "manifest": manifest,
            "manifest_path": manifest_path,
            "files": files,
            "file_details": file_details,
            "diagnostics": diagnostics,
            "result": result,
            "requested_intervals": iterations,
            "emitted_intervals": completeness["emitted_intervals"],
            "complete": True,
            "command": argv,
            "exit_code": run.returncode,
            "elapsed_seconds": round(run.elapsed_seconds, 3),
            "armstat": armstat,
        }
        if plain:
            structured["unparsed_stderr"] = plain
        return _tool_result(structured)


def _load_bundle_manifest(directory: Path
                          ) -> Tuple[Optional[Dict[str, object]],
                                     Optional[str], Optional[str]]:
    """Find and parse the evidence manifest in a bundle directory."""
    candidates: List[Path] = []
    standard = directory / "manifest.json"
    if standard.is_file():
        candidates.append(standard)
    for path in sorted(directory.glob("*.json")):
        if path != standard:
            candidates.append(path)
    for path in candidates:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            if path == standard:
                return (
                    None, "manifest.json",
                    f"manifest.json is not valid JSON: {exc}",
                )
            continue
        if not isinstance(parsed, dict):
            if path == standard:
                return (
                    None, "manifest.json",
                    "manifest.json must contain a JSON object",
                )
            continue
        is_standard = path == standard
        looks_like_manifest = any(
            "manifest" in key.lower() for key in parsed
        ) or (
            "files" in parsed
            and "list_schema_version" not in parsed
            and "probe_schema_version" not in parsed
        )
        if is_standard or looks_like_manifest:
            return parsed, path.relative_to(directory).as_posix(), None
    return None, None, None


# ---------------------------------------------------------------------------
# stdio transport
# ---------------------------------------------------------------------------

def _process_line(server: ArmstatMcpServer, raw_line: bytes
                  ) -> Optional[Dict[str, object]]:
    line = raw_line.strip()
    if not line:
        return None
    if line.startswith(b"\xef\xbb\xbf"):
        line = line[3:]
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        _debug(f"invalid UTF-8 on stdin: {exc}")
        return _error_response(
            None, PARSE_ERROR, "Parse error: stdin is not valid UTF-8",
            {"detail": str(exc)},
        )
    try:
        message = json.loads(text, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        _debug(f"parse error: {exc}")
        return _error_response(
            None, PARSE_ERROR, "Parse error",
            {"detail": str(exc)},
        )
    return server.handle_message(message)


def serve(server: ArmstatMcpServer) -> int:
    _debug("stdio server ready")
    while True:
        try:
            raw_line = sys.stdin.buffer.readline()
        except KeyboardInterrupt:
            return 130
        if not raw_line:
            return 0
        try:
            response = _process_line(server, raw_line)
        except Exception as exc:  # pragma: no cover - last-resort guard
            _log(f"unexpected stdio handling error: {exc!r}")
            response = _error_response(
                None, INTERNAL_ERROR, "Internal error", {"detail": str(exc)}
            )
        if response is None:
            continue
        try:
            _write_message(sys.stdout.buffer, response)
        except BrokenPipeError:
            return 0
        except ValueError as exc:
            # Serialization guard: never emit non-JSON-RPC text on stdout.
            _log(f"could not serialize JSON-RPC response: {exc}")
            return 1
        except (KeyboardInterrupt, OSError):
            return 0


_MOCK_ARMSTAT_SOURCE = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path

args = sys.argv[1:]
def opt(*names):
    for n in names:
        if n in args:
            i = args.index(n)
            if i + 1 < len(args):
                return args[i + 1]
    return None

def emit(level, **fields):
    event = {"diagnostic_schema_version": 1, "level": level}
    event.update(fields)
    sys.stderr.write(json.dumps(event) + "\n")
    sys.stderr.flush()

def result(mode, status, exit_code, requested=None, emitted=None, complete=None):
    emit("result", status=status, exit_code=exit_code, mode=mode,
         requested_intervals=requested, emitted_intervals=emitted,
         complete=complete, interrupted_by=None)

sleep = os.environ.get("MOCK_ARMSTAT_SLEEP")
if sleep:
    time.sleep(float(sleep))
fail = os.environ.get("MOCK_ARMSTAT_FAIL") == "1"

if "--list" in args:
    if fail:
        sys.stderr.write("Error: mock list failure\n")
        sys.exit(1)
    print(json.dumps({
        "list_schema_version": 2,
        "groups": [{"name": "cpu", "description": "CPU rows"}],
        "fields": [{"id": "summary_freq_mhz", "scope": "summary", "type": "number",
                    "unit": "MHz", "label": "Freq", "json_key": "freq",
                    "json_path": "summary.freq", "description": "mock field",
                    "availability": None, "groups": ["freq"]}],
        "pmu_events": [{"name": "cycles", "description": "mock event",
                        "unit": "count", "json_paths": ["summary.pmu.cycles",
                                                        "cpus[].pmu.cycles"]}],
        "notes": ["mock list"],
    }))
    sys.exit(0)

if "--probe" in args:
    if os.environ.get("MOCK_ARMSTAT_OLD_PROBE") == "1":
        if "--diagnostics=json" in args:
            sys.stderr.write("armstat: unrecognized option '--diagnostics=json'\n")
            sys.exit(2)
        print(json.dumps({"probe_schema_version": 2, "armstat_version": "mock-legacy",
                          "cpu": {"online": 2, "tracked": 1, "selected": [0]}}))
        sys.stderr.write("Warning: legacy mock probe without diagnostics JSON\n")
        sys.exit(0)
    if "--diagnostics=json" not in args:
        sys.stderr.write("armstat: unrecognized option '--diagnostics=json'\n")
        sys.exit(2)
    if fail:
        emit("error", code="mock.probe", message="mock probe failed", next="retry probe")
        result("probe", "error", 1)
        sys.exit(1)
    print(json.dumps({"probe_schema_version": 2, "armstat_version": "mock",
                      "cpu": {"online": 2, "tracked": 1, "selected": [0]},
                      "pmu": {"cycles": True}}))
    emit("warning", code="mock.probe_warning", message="mock probe warning")
    result("probe", "ok", 0)
    sys.exit(0)

if "--bundle" in args:
    if os.environ.get("MOCK_ARMSTAT_NO_BUNDLE") == "1":
        sys.stderr.write("armstat: unrecognized option '--bundle'\n")
        sys.exit(2)
    if "--diagnostics=json" not in args or "--require-complete" not in args:
        sys.stderr.write("Error: missing forced bundle flags\n")
        sys.exit(2)
    directory = Path(opt("--bundle"))
    if fail:
        emit("error", code="mock.bundle", message="mock bundle failed", next="retry bundle")
        result("bundle", "error", 1,
               requested=int(opt("-n") or 1), emitted=0, complete=False)
        sys.exit(1)
    if directory.exists():
        if not directory.is_dir() or any(directory.iterdir()):
            sys.stderr.write("Error: --bundle requires a new or empty directory\n")
            sys.exit(2)
    else:
        directory.mkdir(parents=True)
    n = int(opt("-n") or 1)
    fmt = opt("-f") or "ndjson"
    records = [{"schema_version": 9, "interval": i,
                "summary": {"freq": 2000 + i}} for i in range(1, n + 1)]
    if fmt == "json":
        capture = "capture.json"
        text = json.dumps(records)
    elif fmt == "ndjson":
        capture = "capture.ndjson"
        text = "".join(json.dumps(r) + "\n" for r in records)
    else:
        capture = "capture.csv"
        text = "schema_version,interval,freq\n" + "".join(
            "9,%d,%d\n" % (r["interval"], r["summary"]["freq"]) for r in records)
    (directory / capture).write_text(text)
    (directory / "probe.json").write_text(json.dumps({"probe_schema_version": 2}))
    (directory / "fields.json").write_text(json.dumps({"list_schema_version": 2}))
    (directory / "version.txt").write_text("armstat version mock\n")
    (directory / "manifest.json").write_text(json.dumps({
        "manifest_schema_version": 1,
        "armstat_version": "mock",
        "mode": "bundle",
        "status": "ok",
        "exit_code": 0,
        "capture": {
            "file": capture,
            "format": fmt,
            "schema_version": 9,
            "requested_intervals": n,
            "emitted_intervals": n,
            "complete": True,
            "interrupted_by": None,
        },
        "probe": {"file": "probe.json", "schema_version": 2, "status": "ok"},
        "fields": {"file": "fields.json", "list_schema_version": 2, "status": "ok"},
        "version_file": "version.txt",
        "diagnostics": "json",
    }))
    emit("info", code="mock.bundle", message="bundle written")
    result("bundle", "ok", 0, requested=n, emitted=n, complete=True)
    sys.exit(0)

if "--diagnostics=json" not in args or "--require-complete" not in args:
    sys.stderr.write("Error: missing forced capture flags\n")
    sys.exit(2)
n = int(opt("-n") or 1)
fmt = opt("-f") or "json"
out = opt("-o")
if fail:
    emit("error", code="mock.capture", message="mock capture failed", next="retry capture")
    result("interval", "error", 1, requested=n, emitted=0, complete=False)
    sys.exit(1)
records = [{"schema_version": 9, "interval": i,
            "summary": {"freq": 2000 + i}} for i in range(1, n + 1)]
if fmt == "json":
    text = json.dumps(records)
elif fmt == "ndjson":
    text = "".join(json.dumps(r) + "\n" for r in records)
else:
    text = "schema_version,interval,freq\n" + "".join(
        "9,%d,%d\n" % (r["interval"], r["summary"]["freq"]) for r in records)
if out:
    Path(out).write_text(text)
else:
    sys.stdout.write(text)
emit("info", code="mock.capture", message="mock capture done")
result("interval", "ok", 0, requested=n, emitted=n, complete=True)
sys.exit(0)
'''


@contextmanager
def _temporary_env(**updates: Optional[str]):
    previous = {key: os.environ.get(key) for key in updates}
    try:
        for key, value in updates.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _self_test_expect(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _self_test_ok(response: object, kind: str) -> Dict[str, object]:
    _self_test_expect(isinstance(response, dict), "response must be an object")
    assert isinstance(response, dict)
    _self_test_expect("result" in response, f"missing result: {response}")
    result = response["result"]
    _self_test_expect(isinstance(result, dict), "result must be an object")
    _self_test_expect(result.get("isError") is False,
                      f"expected isError false: {result.get('structuredContent')}")
    structured = result.get("structuredContent")
    _self_test_expect(isinstance(structured, dict), "missing structuredContent")
    if kind != TOOL_LIST:
        _self_test_expect(structured.get("kind") == kind,
                          f"kind mismatch: {structured.get('kind')} != {kind}")
    content = result.get("content")
    _self_test_expect(isinstance(content, list) and content, "missing content")
    _self_test_expect(content[0].get("type") == "text", "content[0] must be text")
    text = content[0].get("text")
    _self_test_expect(isinstance(text, str) and text, "content text must be non-empty")
    _self_test_expect(json.loads(text) == structured,
                      "content text must serialize structuredContent")
    return structured


def _self_test_error(response: object, code: Optional[str] = None
                     ) -> Dict[str, object]:
    _self_test_expect(isinstance(response, dict), "response must be an object")
    assert isinstance(response, dict)
    _self_test_expect("result" in response, f"missing result: {response}")
    result = response["result"]
    _self_test_expect(result.get("isError") is True, "expected isError true")
    structured = result.get("structuredContent")
    _self_test_expect(isinstance(structured, dict), "missing structuredContent")
    error = structured.get("error")
    _self_test_expect(isinstance(error, dict), "missing structured error object")
    _self_test_expect(isinstance(error.get("code"), str) and error["code"],
                      "error.code must be a non-empty string")
    _self_test_expect(isinstance(error.get("message"), str) and error["message"],
                      "error.message must be a non-empty string")
    if code is not None:
        _self_test_expect(error["code"] == code,
                          f"error code {error['code']!r} != {code!r}: {error}")
    content = result.get("content")
    _self_test_expect(isinstance(content, list) and content, "missing error content")
    text = content[0].get("text", "")
    _self_test_expect(text.startswith(error["code"] + ":"),
                      f"error content should start with code: {text!r}")
    return structured


def _self_test_rpc_error(response: object, code: int,
                         request_id: object = "any") -> Dict[str, object]:
    _self_test_expect(isinstance(response, dict), "response must be an object")
    assert isinstance(response, dict)
    _self_test_expect(response.get("jsonrpc") == "2.0", "jsonrpc must be 2.0")
    _self_test_expect("error" in response, f"missing JSON-RPC error: {response}")
    error = response["error"]
    _self_test_expect(error.get("code") == code,
                      f"JSON-RPC code {error.get('code')} != {code}: {error}")
    if request_id != "any":
        _self_test_expect(response.get("id") == request_id,
                          f"id {response.get('id')!r} != {request_id!r}")
    return error


def _self_test_checks(armstat_override: Optional[str]) -> List[Tuple[str, bool, str]]:
    results: List[Tuple[str, bool, str]] = []

    def run_case(label: str, function: Callable[[], None]) -> None:
        try:
            function()
        except Exception as exc:  # test harness reports all failures
            results.append((label, False, f"{type(exc).__name__}: {exc}"))
        else:
            results.append((label, True, ""))

    with tempfile.TemporaryDirectory(prefix="armstat-mcp-self-test-") as tmpdir:
        root = Path(tmpdir)
        mock = root / "mock-armstat.py"
        mock.write_text(_MOCK_ARMSTAT_SOURCE, encoding="utf-8")
        mock.chmod(0o755)
        server = ArmstatMcpServer(armstat=str(mock))

        def call(name: str, arguments: Dict[str, object]) -> Dict[str, object]:
            return server.handle_message({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            })

        def test_protocol() -> None:
            for version in ("2024-11-05", "2025-03-26", "2025-06-18"):
                response = server.handle_message({
                    "jsonrpc": "2.0", "id": version, "method": "initialize",
                    "params": {"protocolVersion": version},
                })
                result = response["result"]
                _self_test_expect(result["protocolVersion"] == version,
                                  f"protocolVersion not echoed: {version}")
                _self_test_expect(result["capabilities"]["tools"] == {"listChanged": False},
                                  "tools capability missing")
                _self_test_expect(result["serverInfo"]["name"] == SERVER_NAME,
                                  "serverInfo.name mismatch")
            response = server.handle_message({
                "jsonrpc": "2.0", "id": 9, "method": "initialize",
                "params": {"protocolVersion": "1999-01-01"},
            })
            _self_test_expect(response["result"]["protocolVersion"] == LATEST_PROTOCOL_VERSION,
                              "unsupported protocol version should fall back to latest")
            notification = server.handle_message({
                "jsonrpc": "2.0", "method": "notifications/initialized",
            })
            _self_test_expect(notification is None, "notification must not get a response")
            pong = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
            _self_test_expect(pong["result"] == {}, "ping result must be {}")
            listing = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
            tools = listing["result"]["tools"]
            _self_test_expect([tool["name"] for tool in tools] == list(TOOL_NAMES),
                              "tools/list tool names/order mismatch")
            by_name = {tool["name"]: tool for tool in tools}
            for tool in tools:
                schema = tool["inputSchema"]
                _self_test_expect(schema["type"] == "object", "inputSchema must be object")
                _self_test_expect(schema.get("additionalProperties") is False,
                                  "inputSchema should reject extra properties")
            capture = by_name[TOOL_CAPTURE]["inputSchema"]
            _self_test_expect(capture["required"] == ["iterations"], "capture required mismatch")
            _self_test_expect(capture["properties"]["iterations"]["minimum"] == MIN_ITERATIONS,
                              "iterations minimum mismatch")
            _self_test_expect(capture["properties"]["iterations"]["maximum"] == MAX_ITERATIONS,
                              "iterations maximum mismatch")
            _self_test_expect(capture["properties"]["interval"]["default"] == 1.0,
                              "interval default mismatch")
            _self_test_expect(capture["properties"]["format"]["enum"] == ["json", "ndjson", "csv"],
                              "capture format enum mismatch")
            bundle = by_name[TOOL_BUNDLE]["inputSchema"]
            _self_test_expect(bundle["required"] == ["iterations", "directory"],
                              "bundle required mismatch")
            _self_test_expect(by_name[TOOL_PROBE]["inputSchema"]["properties"]["cpu"],
                              "probe cpu property missing")

        def test_protocol_errors() -> None:
            _self_test_rpc_error(_process_line(server, b"{not json"), PARSE_ERROR, None)
            _self_test_expect(_process_line(server, b"   \n") is None, "blank line ignored")
            _self_test_rpc_error(
                _process_line(server, b'{"jsonrpc":"1.0","id":1,"method":"ping"}'),
                INVALID_REQUEST, 1,
            )
            _self_test_rpc_error(
                _process_line(server, b'{"jsonrpc":"2.0","id":2}'),
                INVALID_REQUEST, 2,
            )
            _self_test_rpc_error(_process_line(server, b"[]"), INVALID_REQUEST, None)
            _self_test_rpc_error(
                _process_line(server, b'{"jsonrpc":"2.0","id":3,"method":"bogus"}'),
                METHOD_NOT_FOUND, 3,
            )
            unknown = call("bogus_tool", {})
            error = _self_test_rpc_error(unknown, INVALID_PARAMS, 1)
            _self_test_expect(error["data"]["availableTools"] == list(TOOL_NAMES),
                              "unknown tool data mismatch")
            invalid_params = _process_line(
                server,
                b'{"jsonrpc":"2.0","id":4,"method":"tools/call",'
                b'"params":{"name":"armstat_list","arguments":[]}}',
            )
            _self_test_rpc_error(invalid_params, INVALID_PARAMS, 4)
            nan_message = _process_line(
                server, b'{"jsonrpc":"2.0","id":5,"method":"ping","params":NaN}'
            )
            _self_test_rpc_error(nan_message, PARSE_ERROR)
            non_object = _process_line(server, b'"hello"')
            _self_test_rpc_error(non_object, INVALID_REQUEST, None)

        def test_list() -> None:
            structured = _self_test_ok(call(TOOL_LIST, {}), TOOL_LIST)
            _self_test_expect(structured.get("list_schema_version") == 2,
                              "list_schema_version should be 2 from mock")
            _self_test_expect(structured["fields"][0]["id"] == "summary_freq_mhz",
                              "list fields missing")
            _self_test_expect(structured["groups"][0]["name"] == "cpu",
                              "list groups missing")
            _self_test_expect(structured["pmu_events"][0]["name"] == "cycles",
                              "list pmu_events missing")

        def test_probe() -> None:
            structured = _self_test_ok(
                call(TOOL_PROBE, {"cpu": "0", "ipc": True,
                                  "busy_source": "procstat"}),
                TOOL_PROBE,
            )
            _self_test_expect(structured["probe"]["probe_schema_version"] == 2,
                              "probe payload missing")
            _self_test_expect(structured["diagnostics"][0]["level"] == "warning",
                              "probe warning diagnostic missing")
            _self_test_expect(structured["result"]["status"] == "ok",
                              "probe result missing")
            command = structured["command"]
            for token in ("--probe", "-f", "json", "--diagnostics=json",
                          "-c", "0", "-I", "-B", "procstat"):
                _self_test_expect(token in command, f"probe command missing {token}: {command}")

        def test_probe_fallback() -> None:
            with _temporary_env(MOCK_ARMSTAT_OLD_PROBE="1"):
                structured = _self_test_ok(call(TOOL_PROBE, {}), TOOL_PROBE)
            _self_test_expect(structured.get("diagnostics_fallback") is True,
                              "legacy probe fallback flag missing")
            _self_test_expect("--diagnostics=json" not in structured["command"],
                              "fallback command should not pass --diagnostics=json")
            _self_test_expect(structured.get("unparsed_stderr"),
                              "legacy text stderr should be retained")

        def test_capture() -> None:
            for fmt in ("json", "ndjson", "csv"):
                structured = _self_test_ok(
                    call(TOOL_CAPTURE, {
                        "iterations": 3, "interval": 0.01, "format": fmt,
                        "show": "cpu", "hide": ["idle"], "cpu": [0, 1],
                        "pmu_events": ["cycles", "instructions"],
                        "busy_source": "procstat", "timeout_seconds": 10,
                    }),
                    TOOL_CAPTURE,
                )
                _self_test_expect(len(structured["records"]) == 3,
                                  f"{fmt}: expected 3 records")
                _self_test_expect(structured["complete"] is True,
                                  f"{fmt}: complete must be true")
                _self_test_expect(structured["result"]["status"] == "ok",
                                  f"{fmt}: result status must be ok")
                _self_test_expect(structured["raw"], f"{fmt}: raw output missing")
                _self_test_expect(structured["diagnostics"],
                                  f"{fmt}: diagnostics missing")
                command = structured["command"]
                for token in ("--diagnostics=json", "--require-complete",
                              "-n", "3", "-i", "0.01", "-f", fmt,
                              "-s", "cpu", "-H", "idle", "-c", "0,1",
                              "-p", "cycles,instructions", "-B", "procstat",
                              "-o"):
                    _self_test_expect(token in command,
                                      f"{fmt}: command missing {token}: {command}")
                output_path = command[command.index("-o") + 1]
                _self_test_expect(output_path.endswith("." + fmt),
                                  f"{fmt}: output extension mismatch: {output_path}")

        def test_capture_invalid() -> None:
            cases = [
                ({}, "iterations"),
                ({"iterations": 0}, "iterations"),
                ({"iterations": 3601}, "iterations"),
                ({"iterations": "2"}, "iterations"),
                ({"iterations": 1, "interval": 0}, "interval"),
                ({"iterations": 1, "interval": 86401}, "interval"),
                ({"iterations": 1, "format": "text"}, "format"),
                ({"iterations": 1, "timeout_seconds": 0.01}, "timeout_seconds"),
                ({"iterations": 1, "unknown": 1}, "unknown argument"),
                ({"iterations": 1, "show": []}, "show"),
                ({"iterations": 1, "cpu": True}, "cpu"),
                ({"iterations": 1, "interval": float("nan")}, "interval"),
                ({"iterations": 3600, "interval": 3600, "timeout_seconds": 10},
                 "exceeds"),
            ]
            for arguments, needle in cases:
                structured = _self_test_error(
                    call(TOOL_CAPTURE, arguments), code="invalid_arguments"
                )
                _self_test_expect(needle in structured["error"]["message"],
                                  f"{needle!r} not in {structured['error']['message']!r}")

        def test_capture_timeout() -> None:
            with _temporary_env(MOCK_ARMSTAT_SLEEP="5"):
                started = time.monotonic()
                response = call(TOOL_CAPTURE, {
                    "iterations": 1, "interval": 0.01, "timeout_seconds": 0.3,
                })
                elapsed = time.monotonic() - started
            _self_test_expect(elapsed < 4.0, f"timeout took too long: {elapsed:.2f}s")
            structured = _self_test_error(response, code="armstat_timeout")
            _self_test_expect(structured.get("timed_out") is True, "timed_out missing")
            _self_test_expect("--diagnostics=json" in structured["command"],
                              "timeout error must retain forced flags in command")
            _self_test_expect(structured["error"].get("hint"), "timeout hint missing")

        def test_capture_failure() -> None:
            with _temporary_env(MOCK_ARMSTAT_FAIL="1"):
                response = call(TOOL_CAPTURE, {"iterations": 1, "interval": 0.01})
            structured = _self_test_error(response, code="armstat_failed")
            _self_test_expect("mock capture failed" in structured["error"]["message"],
                              "capture failure message missing")
            _self_test_expect(structured.get("diagnostics"),
                              "capture failure diagnostics missing")
            _self_test_expect((structured.get("result") or {}).get("status") == "error",
                              "capture failure result missing")
            _self_test_expect(structured.get("stderr"), "capture failure stderr missing")
            _self_test_expect(structured["error"].get("hint"), "capture failure hint missing")

        def test_bundle() -> None:
            directory = root / "bundle-ok"
            structured = _self_test_ok(
                call(TOOL_BUNDLE, {
                    "directory": str(directory), "iterations": 2,
                    "format": "ndjson", "show": "cpu", "timeout_seconds": 10,
                }),
                TOOL_BUNDLE,
            )
            _self_test_expect(structured["manifest"]["manifest_schema_version"] == 1,
                              "manifest not parsed")
            _self_test_expect(structured["manifest_path"] == "manifest.json",
                              "manifest_path mismatch")
            for name in ("manifest.json", "capture.ndjson", "probe.json",
                         "fields.json", "version.txt"):
                _self_test_expect(name in structured["files"],
                                  f"bundle files missing {name}: {structured['files']}")
            _self_test_expect(len(structured["file_details"]) == len(structured["files"]),
                              "file_details length mismatch")
            _self_test_expect(all("size_bytes" in item for item in structured["file_details"]),
                              "file_details missing size_bytes")
            command = structured["command"]
            for token in ("--bundle", str(directory), "--diagnostics=json",
                          "--require-complete", "-n", "2", "-f", "ndjson",
                          "-s", "cpu"):
                _self_test_expect(token in command, f"bundle command missing {token}: {command}")
            default_dir = root / "bundle-default"
            default = _self_test_ok(
                call(TOOL_BUNDLE, {"directory": str(default_dir), "iterations": 1,
                                   "timeout_seconds": 10}),
                TOOL_BUNDLE,
            )
            _self_test_expect("capture.ndjson" in default["files"],
                              "bundle default format should be ndjson")
            _self_test_expect(
                default["command"][default["command"].index("-f") + 1] == "ndjson",
                "bundle default command format mismatch",
            )
            nonempty = root / "bundle-nonempty"
            nonempty.mkdir()
            (nonempty / "x").write_text("x", encoding="utf-8")
            rejected = _self_test_error(
                call(TOOL_BUNDLE, {"directory": str(nonempty), "iterations": 1}),
                code="invalid_arguments",
            )
            _self_test_expect("already exists" in rejected["error"]["message"],
                              "existing bundle directory should be rejected")
            existing_empty = root / "bundle-existing-empty"
            existing_empty.mkdir()
            rejected = _self_test_error(
                call(TOOL_BUNDLE, {"directory": str(existing_empty), "iterations": 1}),
                code="invalid_arguments",
            )
            _self_test_expect("already exists" in rejected["error"]["message"],
                              "existing empty bundle directory should be rejected")
            existing_file = root / "bundle-file"
            existing_file.write_text("x", encoding="utf-8")
            _self_test_error(
                call(TOOL_BUNDLE, {"directory": str(existing_file), "iterations": 1}),
                code="invalid_arguments",
            )

        def test_bundle_unsupported() -> None:
            with _temporary_env(MOCK_ARMSTAT_NO_BUNDLE="1"):
                structured = _self_test_error(
                    call(TOOL_BUNDLE, {
                        "directory": str(root / "bundle-unsupported"),
                        "iterations": 1,
                    }),
                    code="bundle_unsupported",
                )
            _self_test_expect("--bundle" in structured["error"]["message"],
                              "bundle unsupported message should mention --bundle")
            _self_test_expect(structured["error"].get("hint"), "bundle hint missing")

        def test_missing_binary() -> None:
            bad = ArmstatMcpServer(armstat=str(root / "missing-armstat"))
            response = bad.handle_message({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": TOOL_LIST, "arguments": {}},
            })
            structured = _self_test_error(response, code="armstat_not_found")
            _self_test_expect(structured["error"].get("hint"),
                              "missing binary hint missing")

        def test_probe_failure() -> None:
            with _temporary_env(MOCK_ARMSTAT_FAIL="1"):
                response = call(TOOL_PROBE, {})
            structured = _self_test_error(response, code="armstat_failed")
            _self_test_expect("mock probe failed" in structured["error"]["message"],
                              "probe failure message missing")
            _self_test_expect((structured.get("result") or {}).get("status") == "error",
                              "probe failure result missing")
            _self_test_expect(structured.get("diagnostics"),
                              "probe failure diagnostics missing")

        def test_resolution() -> None:
            with _temporary_env(PATH=str(root / "nowhere"), ARMSTAT_BIN=str(mock)):
                _self_test_expect(resolve_armstat() == str(mock),
                                  "ARMSTAT_BIN resolution mismatch")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            path_binary = bin_dir / "armstat"
            path_binary.write_text(_MOCK_ARMSTAT_SOURCE, encoding="utf-8")
            path_binary.chmod(0o755)
            _self_test_expect(
                resolve_armstat(None, {"PATH": str(bin_dir), "ARMSTAT_BIN": ""})
                == str(path_binary),
                "PATH resolution mismatch",
            )
            _self_test_expect(
                resolve_armstat(str(path_binary),
                                {"PATH": str(root / "nowhere"),
                                 "ARMSTAT_BIN": "/bad/armstat"})
                == str(path_binary),
                "--armstat should override ARMSTAT_BIN",
            )

        def test_stdio() -> None:
            requests = [
                "{not-json",
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-03-26"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": TOOL_LIST, "arguments": {}}}),
                json.dumps({"jsonrpc": "2.0", "id": 4, "method": "bogus/method"}),
                "",
            ]
            process = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()),
                 "--armstat", str(mock)],
                input="\n".join(requests) + "\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            _self_test_expect(process.returncode == 0,
                              f"server exit {process.returncode}: {process.stderr}")
            lines = [line for line in process.stdout.splitlines() if line.strip()]
            _self_test_expect(len(lines) == 5,
                              f"expected 5 protocol lines, got {len(lines)}: {process.stdout!r}")
            parsed = [json.loads(line) for line in lines]
            _self_test_expect(all(item.get("jsonrpc") == "2.0" for item in parsed),
                              "stdout contained non-JSON-RPC output")
            _self_test_expect(parsed[0]["error"]["code"] == PARSE_ERROR,
                              "first response should be parse error")
            _self_test_expect(parsed[1]["id"] == 1
                              and parsed[1]["result"]["protocolVersion"] == "2025-03-26",
                              "initialize response mismatch")
            _self_test_expect(parsed[2]["id"] == 2 and parsed[2]["result"] == {},
                              "ping response mismatch")
            _self_test_expect(parsed[3]["id"] == 3
                              and parsed[3]["result"]["isError"] is False,
                              "list response mismatch")
            _self_test_expect(parsed[4]["error"]["code"] == METHOD_NOT_FOUND,
                              "last response should be method-not-found")
            _self_test_expect("[armstat-mcp]" in process.stderr,
                              "expected stderr logs")

        run_case("initialize / ping / tools/list schema", test_protocol)
        run_case("JSON-RPC protocol errors", test_protocol_errors)
        run_case("armstat_list structured metadata", test_list)
        run_case("armstat_probe structured probe + diagnostics", test_probe)
        run_case("armstat_probe legacy diagnostics fallback", test_probe_fallback)
        run_case("armstat_capture json/ndjson/csv + forced flags", test_capture)
        run_case("armstat_capture argument bounds", test_capture_invalid)
        run_case("armstat_capture timeout protection", test_capture_timeout)
        run_case("armstat_capture structured failure", test_capture_failure)
        run_case("armstat_bundle manifest/files/defaults", test_bundle)
        run_case("armstat_bundle unsupported option", test_bundle_unsupported)
        run_case("missing armstat binary", test_missing_binary)
        run_case("armstat_probe structured failure", test_probe_failure)
        run_case("--armstat / ARMSTAT_BIN / PATH resolution", test_resolution)
        run_case("stdio framing and stdout purity", test_stdio)

        real_binary = armstat_override or os.environ.get("ARMSTAT_BIN")
        if real_binary:
            def test_real() -> None:
                real = ArmstatMcpServer(armstat=real_binary)
                listing = real.handle_message({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": TOOL_LIST, "arguments": {}},
                })
                result = listing["result"]
                _self_test_expect(result.get("isError") is False,
                                  f"real armstat_list failed: {result.get('structuredContent')}")
                metadata = result["structuredContent"]
                _self_test_expect(isinstance(metadata.get("fields"), list)
                                  and metadata["fields"],
                                  "real list metadata has no fields")
                _self_test_expect(metadata.get("list_schema_version") in (1, 2),
                                  "real list_schema_version unexpected")
                probe = real.handle_message({
                    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": TOOL_PROBE, "arguments": {}},
                })["result"]
                if probe.get("isError"):
                    error = probe["structuredContent"].get("error", {})
                    _self_test_expect(error.get("code") and error.get("message"),
                                      "real probe error is not structured")
                else:
                    _self_test_expect(isinstance(
                        probe["structuredContent"].get("probe"), dict),
                        "real probe payload missing")
                capture = real.handle_message({
                    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": TOOL_CAPTURE, "arguments": {
                        "iterations": 1, "interval": 0.01,
                        "timeout_seconds": 8,
                    }},
                })["result"]
                if capture.get("isError"):
                    error = capture["structuredContent"].get("error", {})
                    _self_test_expect(error.get("code") and error.get("message"),
                                      "real capture error is not structured")
                else:
                    _self_test_expect(
                        len(capture["structuredContent"].get("records", [])) == 1,
                        "real capture record count mismatch",
                    )
            run_case(f"real armstat smoke ({real_binary})", test_real)

    return results


def _self_test(armstat_override: Optional[str]) -> int:
    print(f"{SERVER_NAME} self-test ({SERVER_VERSION})")
    results = _self_test_checks(armstat_override)
    failures = 0
    for label, passed, detail in results:
        if passed:
            print(f"[PASS] {label}")
        else:
            failures += 1
            print(f"[FAIL] {label}: {detail}")
    total = len(results)
    if failures:
        print(f"{SERVER_NAME} self-test: FAIL ({total - failures}/{total} cases passed)")
        return 1
    print(f"{SERVER_NAME} self-test: PASS ({total}/{total} cases passed)")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    global _VERBOSE
    parser = argparse.ArgumentParser(
        prog=SERVER_NAME,
        description=(
            "MCP stdio adapter for armstat. Speaks newline-delimited JSON-RPC "
            "2.0 on stdin/stdout; logs go to stderr."
        ),
    )
    parser.add_argument(
        "--armstat", metavar="PATH",
        help=(
            "armstat executable to run (overrides ARMSTAT_BIN and PATH). "
            "Defaults to $ARMSTAT_BIN, then 'armstat' on PATH."
        ),
    )
    parser.add_argument(
        "--self-test", action="store_true",
        help="Run the hermetic mock-backed self-test and exit.",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Log protocol/tool activity to stderr.",
    )
    parser.add_argument(
        "--version", action="version",
        version=f"%(prog)s {SERVER_VERSION}",
    )
    args = parser.parse_args(argv)
    _VERBOSE = args.verbose
    if args.self_test:
        return _self_test(args.armstat)
    server = ArmstatMcpServer(armstat=args.armstat, verbose=args.verbose)
    try:
        resolved = resolve_armstat(args.armstat)
        _log(f"using armstat: {resolved}")
    except ArmstatResolutionError as exc:
        _log(f"warning: {exc.message} ({exc.hint})")
    try:
        return serve(server)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
