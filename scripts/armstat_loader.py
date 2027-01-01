# SPDX-License-Identifier: GPL-2.0
"""Shared loader for armstat machine-readable exports.

Consolidates the JSON/NDJSON/CSV loaders, field-alias maps, canonicalizers, and
field resolvers that were previously duplicated between plot_sum.py and
plot_cpu.py.

Public interface:
    - FIELD_ALIASES: unified alias map (flat, scope-agnostic)
    - SeriesData / CpuSeriesData: loaded data containers
      (available_fields = numeric-capable fields present in the export;
      numeric_fields = finite fields retained after filtering)
    - field_candidates(series): export fields when known, else numeric_fields
    - load_summary_series(path, sample_range, fields=None, start_time=..., end_time=...)
        -> SeriesData
    - load_cpu_series(path, sample_range, cpu_filter=None, fields=None,
        start_time=..., end_time=...) -> CpuSeriesData
    - resolve_field_name(requested, available_fields, kind=...) -> str
    - resolve_common_field(requested, series_list, sources, kind=...) -> str
    - parse_time_bound / parse_time_window / sample_timestamp_ns
    - collect_numeric_fields (overloaded for both data shapes)
"""

from __future__ import annotations

import csv
import difflib
import json
import math
import re
import sys
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field as dataclass_field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from pathlib import Path
from typing import (
    Callable,
    Dict,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)

from plot_core import (
    FIELD_UNITS,
    POWER_FIELDS,
    UNCORE_FIELDS,
    flatten_dict,
    is_finite_number,
    normalize_field_name,
    to_float,
)
from plot_validation import (
    parse_sample_range,
    validate_schema_version,
)


# ---------------------------------------------------------------------------
# Unified field aliases — flat dict, scope-agnostic.
#
# resolve_field_name() validates against available_fields, so a CPU-only alias
# looked up in a summary context simply won't match and raises SystemExit.
# ---------------------------------------------------------------------------

FIELD_ALIASES: Dict[str, str] = {
    # --- shared (summary + CPU) ---
    "idle": "idle_percent",
    "idle%": "idle_percent",
    "idle_percent": "idle_percent",
    "iowait": "iowait_percent",
    "iowait%": "iowait_percent",
    "iowait_percent": "iowait_percent",
    "busy": "busy_percent",
    "busy%": "busy_percent",
    "busy_percent": "busy_percent",
    "totlbusy": "total_busy_percent",
    "totlbusy%": "total_busy_percent",
    "totalbusy": "total_busy_percent",
    "totalbusy%": "total_busy_percent",
    "total_busy": "total_busy_percent",
    "total_busy_percent": "total_busy_percent",
    "anybusymin": "any_busy_min_percent",
    "anybusymin%": "any_busy_min_percent",
    "anybusy_min": "any_busy_min_percent",
    "any_busy_min": "any_busy_min_percent",
    "any_busy_min_percent": "any_busy_min_percent",
    "anybusymax": "any_busy_max_percent",
    "anybusymax%": "any_busy_max_percent",
    "anybusy_max": "any_busy_max_percent",
    "any_busy_max": "any_busy_max_percent",
    "any_busy_max_percent": "any_busy_max_percent",
    "ipc": "ipc",

    # --- summary-scope ---
    "freq": "freq",
    "summary_freq_mhz": "freq",
    "uncore": "uncore00",
    "uncorefreq": "uncore00",
    "uncoremhz": "uncore00",
    "uncore_freq": "uncore00",
    "power": "power00",
    "power(mw)": "power00",
    "power_mw": "power00",
    "ctxsw": "ctx_switches",
    "ctx_switches": "ctx_switches",
    "irqs": "interrupts",
    "interrupts": "interrupts",
    "softirqs": "soft_interrupts",
    "soft_interrupts": "soft_interrupts",
    "temp0": "temp0",
    "temp1": "temp1",
    "temp2": "temp2",
    "temp3": "temp3",
    "temp4": "temp4",
    "temp5": "temp5",
    "temp6": "temp6",
    "temp7": "temp7",
    "temp8": "temp8",
    "temp9": "temp9",
    "temp10": "temp10",
    "temp11": "temp11",
    "temp12": "temp12",
    "temp13": "temp13",
    "temp14": "temp14",
    "temp15": "temp15",
    "vdie0": "temp0",
    "vdie1": "temp1",
    "vdie2": "temp2",
    "vdie3": "temp3",
    "vdie0(c)": "temp0",
    "vdie1(c)": "temp1",
    "vdie2(c)": "temp2",
    "vdie3(c)": "temp3",
    "temp_vdie0": "temp0",
    "temp_vdie1": "temp1",
    "temp_vdie2": "temp2",
    "temp_vdie3": "temp3",

    # --- CPU-scope ---
    "pkg": "package",
    "package": "package",
    "core": "core",
    "node": "node",
    "numa": "node",
    "numa_node": "node",
    "cpu_idle_percent": "idle_percent",
    "cpu_iowait_percent": "iowait_percent",
    "cpu_busy_percent": "busy_percent",
    "irq": "irq",
    "cpu_irq": "irq",
    "cpuirq": "irq",
    "freq_mhz": "freq",
    "temp(c)": "temp",
    "cpu_temp_c": "temp",
    "min_freq_mhz": "min",
    "max_freq_mhz": "max",
    "cycles": "pmu.cycles",
    "instructions": "pmu.instructions",
}

# Generate LPI aliases
for _idx in range(8):
    FIELD_ALIASES[f"lpi{_idx}"] = f"lpi{_idx}"
    FIELD_ALIASES[f"lpi-{_idx}"] = f"lpi{_idx}"
    FIELD_ALIASES[f"sum_idle_state{_idx}"] = f"lpi{_idx}"
    FIELD_ALIASES[f"idle_state{_idx}"] = f"lpi{_idx}"
    FIELD_ALIASES[f"lpi{_idx}_usage"] = f"lpi{_idx}_usage"
    FIELD_ALIASES[f"lpi-{_idx}_usage"] = f"lpi{_idx}_usage"
    FIELD_ALIASES[f"idle_state_usage{_idx}"] = f"lpi{_idx}_usage"

# Uncore UID fields are selected by canonical name; legacy names above map to
# uncore00 for compatibility with older plot invocations and CSV headers.
for _uncore_field in UNCORE_FIELDS:
    FIELD_ALIASES[_uncore_field] = _uncore_field

# Power meters use canonical power00..power05 field IDs; legacy single-meter
# names above map to power00 for compatibility with older plot invocations and
# CSV headers.
for _power_field in POWER_FIELDS:
    FIELD_ALIASES[_power_field] = _power_field


# ---------------------------------------------------------------------------
# Data containers
# ---------------------------------------------------------------------------

@dataclass
class SeriesData:
    x_values: List[object]
    x_label: str
    rows: List[Dict[str, object]]
    numeric_fields: List[str]
    available_fields: List[str] = dataclass_field(default_factory=list)


@dataclass
class CpuSeriesData:
    x_values: List[object]
    x_label: str
    samples: List[Dict[int, Dict[str, object]]]
    cpu_ids: List[int]
    numeric_fields: List[str]
    available_fields: List[str] = dataclass_field(default_factory=list)


def keep_last_samples(
    series: Union[SeriesData, CpuSeriesData],
    count: Optional[int],
) -> Union[SeriesData, CpuSeriesData]:
    """Restrict a loaded series to its last ``count`` selected samples."""
    if count is None:
        return series
    if count <= 0:
        raise ValueError("count must be a positive integer")
    total = len(series.x_values)
    if total <= count:
        return series
    start = total - count
    if isinstance(series, CpuSeriesData):
        return CpuSeriesData(
            x_values=list(series.x_values[start:]),
            x_label=series.x_label,
            samples=list(series.samples[start:]),
            cpu_ids=list(series.cpu_ids),
            numeric_fields=list(series.numeric_fields),
            available_fields=list(series.available_fields),
        )
    return SeriesData(
        x_values=list(series.x_values[start:]),
        x_label=series.x_label,
        rows=list(series.rows[start:]),
        numeric_fields=list(series.numeric_fields),
        available_fields=list(series.available_fields),
    )


def _sample_buffer(last: Optional[int]):
    if last is None:
        return []
    if last <= 0:
        raise ValueError("last must be a positive integer")
    return deque(maxlen=last)


def field_candidates(series: object) -> List[str]:
    """Return export-level fields when known, else retained numeric fields."""
    available = getattr(series, "available_fields", None)
    if available:
        return list(available)
    return list(series.numeric_fields)


def collect_field_names(prefix: str, value: object,
                        out: Set[str]) -> None:
    """Collect numeric-capable leaf field paths without retaining values."""
    if isinstance(value, dict):
        for key, nested in value.items():
            name = f"{prefix}.{key}" if prefix else key
            collect_field_names(name, nested, out)
        return
    if prefix and (value is None or is_finite_number(value)):
        out.add(prefix)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

class DuplicateJsonKeyError(ValueError):
    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


class InvalidJsonConstantError(ValueError):
    def __init__(self, value: str):
        super().__init__(value)
        self.value = value


def reject_duplicate_json_keys(
    pairs: Iterable[Tuple[str, object]],
) -> Dict[str, object]:
    result: Dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJsonKeyError(key)
        result[key] = value
    return result


def reject_nonstandard_json_constant(value: str):
    raise InvalidJsonConstantError(value)


class _IncompleteJsonPrefix(Exception):
    """Internal marker: input ended inside a valid JSON object prefix."""


class _JsonPrefixValidator:
    """Validate an incomplete JSON object prefix without accepting damage."""

    def __init__(self, text: str):
        self.text = text
        self.position = 0
        self.length = len(text)
        self.decoder = json.JSONDecoder()

    def _peek(self) -> str:
        while self.position < self.length and self.text[self.position] in " \t\r\n":
            self.position += 1
        if self.position == self.length:
            raise _IncompleteJsonPrefix
        return self.text[self.position]

    def _string(self) -> str:
        start = self.position
        self.position += 1
        while self.position < self.length:
            char = self.text[self.position]
            self.position += 1
            if char == '"':
                return self.decoder.decode(self.text[start:self.position])
            if ord(char) < 0x20:
                raise ValueError("Invalid string control character")
            if char == "\\":
                if self.position == self.length:
                    raise _IncompleteJsonPrefix
                escape = self.text[self.position]
                self.position += 1
                if escape == "u":
                    for _ in range(4):
                        if self.position == self.length:
                            raise _IncompleteJsonPrefix
                        if self.text[self.position] not in "0123456789abcdefABCDEF":
                            raise ValueError("Invalid unicode escape")
                        self.position += 1
                elif escape not in '\\"/bfnrt':
                    raise ValueError("Invalid string escape")
        raise _IncompleteJsonPrefix

    def _number(self) -> None:
        start = self.position
        while self.position < self.length and self.text[self.position] not in " \t\r\n,]}":
            self.position += 1
        token = self.text[start:self.position]
        if re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", token):
            self.decoder.decode(token)
        elif self.position == self.length and (
            token == "-" or
            re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.|(?:\.[0-9]+)?[eE][+-]?)", token)
        ):
            raise _IncompleteJsonPrefix
        else:
            raise ValueError("Invalid JSON number")

    def _literal(self) -> None:
        literal = {"t": "true", "f": "false", "n": "null"}[self._peek()]
        for expected in literal:
            if self.position == self.length:
                raise _IncompleteJsonPrefix
            if self.text[self.position] != expected:
                raise ValueError("Invalid JSON literal")
            self.position += 1

    def _object(self) -> None:
        keys: Set[str] = set()
        self.position += 1
        if self._peek() == "}":
            self.position += 1
            return
        while True:
            if self._peek() != '"':
                raise ValueError("Expected object key")
            key = self._string()
            if key in keys:
                raise DuplicateJsonKeyError(key)
            keys.add(key)
            if self._peek() != ":":
                raise ValueError("Expected colon")
            self.position += 1
            self._value()
            separator = self._peek()
            self.position += 1
            if separator == "}":
                return
            if separator != ",":
                raise ValueError("Expected separator")
            if self._peek() == "}":
                raise ValueError("Trailing comma")

    def _array(self) -> None:
        self.position += 1
        if self._peek() == "]":
            self.position += 1
            return
        while True:
            self._value()
            separator = self._peek()
            self.position += 1
            if separator == "]":
                return
            if separator != ",":
                raise ValueError("Expected separator")
            if self._peek() == "]":
                raise ValueError("Trailing comma")

    def _value(self) -> None:
        char = self._peek()
        if char == '"':
            self._string()
        elif char == "{":
            self._object()
        elif char == "[":
            self._array()
        elif char in "tfn":
            self._literal()
        elif char in "-0123456789":
            self._number()
        else:
            raise ValueError("Invalid JSON value")

    def is_incomplete(self) -> bool:
        try:
            if self._peek() != "{":
                return False
            self._object()
        except _IncompleteJsonPrefix:
            return True
        except (ValueError, RecursionError):
            return False
        return False


def is_incomplete_json_object(text: str) -> bool:
    """Recognize a valid object prefix, without accepting earlier damage.

    Used only for explicit EOF recovery. The standard decoder's error position
    alone cannot distinguish a truncated number from an invalid token, or find
    duplicate keys in an object whose closing brace was never written.
    """
    return _JsonPrefixValidator(text).is_incomplete()


def iter_ndjson_samples(path: Path, recover_tail: bool = False) -> Iterator[object]:
    """Read one strictly validated JSON object per physical line."""
    with path.open("rb") as handle:
        for line_number, raw in enumerate(handle, start=1):
            terminated = raw.endswith(b"\n")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                if (recover_tail and not terminated and
                        exc.reason == "unexpected end of data" and
                        is_incomplete_json_object(raw[:exc.start].decode("utf-8"))):
                    print(f"{path}: discarded 1 incomplete NDJSON tail record "
                          f"at line {line_number}.", file=sys.stderr)
                    return
                raise
            try:
                item = json.loads(
                    text, object_pairs_hook=reject_duplicate_json_keys,
                    parse_constant=reject_nonstandard_json_constant,
                )
            except DuplicateJsonKeyError as exc:
                raise SystemExit(f"{path} line {line_number} contains duplicate JSON key {exc.key!r}.") from exc
            except InvalidJsonConstantError as exc:
                raise SystemExit(f"{path} line {line_number} contains non-standard JSON constant {exc.value!r}.") from exc
            except json.JSONDecodeError as exc:
                if recover_tail and not terminated and is_incomplete_json_object(text):
                    print(f"{path}: discarded 1 incomplete NDJSON tail record "
                          f"at line {line_number}.", file=sys.stderr)
                    return
                raise SystemExit(f"{path} line {line_number} contains invalid NDJSON: "
                                 f"{exc.msg} (column {exc.colno}).") from exc
            if not isinstance(item, dict):
                raise SystemExit(f"{path} line {line_number} is not a JSON object.")
            yield item


def detect_export_format(path: Path) -> str:
    """Prefer file contents; extensions also identify damaged/empty inputs."""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(64 * 1024)
            if not chunk:
                break
            prefix = chunk.lstrip(b" \t\r\n")
            if not prefix:
                continue
            if prefix[:1] == b"[":
                return "json"
            if prefix[:1] == b"{":
                return "ndjson"
            break
    suffix = path.suffix.lower()
    if suffix in {".json", ".csv", ".ndjson", ".jsonl"}:
        return "ndjson" if suffix in {".ndjson", ".jsonl"} else suffix[1:]
    raise SystemExit(f"Unsupported input format for {path}. Use armstat JSON, NDJSON, or CSV exports.")


class _JsonArrayReader:
    """Incrementally decode a JSON array without retaining the whole file."""

    chunk_size = 64 * 1024
    whitespace = re.compile(r"[ \t\r\n]*")

    def __init__(self, path: Path, handle):
        self.path = path
        self.handle = handle
        self.decoder = json.JSONDecoder(
            object_pairs_hook=reject_duplicate_json_keys,
            parse_constant=reject_nonstandard_json_constant,
        )
        self.buffer = ""
        self.position = 0
        self.eof = False

    def _read_more(self, grow: bool = False) -> None:
        remaining = self.buffer[self.position:]
        amount = max(self.chunk_size, len(remaining)) if grow else self.chunk_size
        text = self.handle.read(amount)
        self.buffer = remaining + text
        self.position = 0
        self.eof = not text

    def _skip_whitespace(self) -> None:
        while True:
            self.position = self.whitespace.match(
                self.buffer, self.position
            ).end()
            if self.position < len(self.buffer) or self.eof:
                return
            self._read_more()

    def _incomplete(self, exc: json.JSONDecodeError) -> bool:
        if exc.pos >= len(self.buffer) - 1 or exc.msg.startswith("Unterminated string"):
            return True
        tail = self.buffer[exc.pos:]
        if tail in {"t", "tr", "tru", "f", "fa", "fal", "fals", "n", "nu", "nul"}:
            return True
        if re.fullmatch(r"[eE][+-]?", tail):
            return True
        if exc.msg == "Invalid \\uXXXX escape" and re.fullmatch(r"u[0-9a-fA-F]{0,4}", tail):
            return True
        return False

    def samples(self) -> Iterator[object]:
        self._skip_whitespace()
        if self.position == len(self.buffer) or self.buffer[self.position] != "[":
            raise SystemExit(f"{self.path} does not contain a JSON array.")
        self.position += 1
        self._skip_whitespace()
        if self.position < len(self.buffer) and self.buffer[self.position] == "]":
            self.position += 1
        else:
            while True:
                self._skip_whitespace()
                while True:
                    try:
                        item, end = self.decoder.raw_decode(
                            self.buffer, self.position
                        )
                        break
                    except DuplicateJsonKeyError as exc:
                        raise SystemExit(
                            f"{self.path} contains duplicate JSON key {exc.key!r}."
                        ) from exc
                    except InvalidJsonConstantError as exc:
                        raise SystemExit(
                            f"{self.path} contains non-standard JSON constant {exc.value!r}."
                        ) from exc
                    except json.JSONDecodeError as exc:
                        if self.eof or not self._incomplete(exc):
                            raise
                        self._read_more(grow=True)
                self.position = end
                yield item
                self._skip_whitespace()
                if self.position == len(self.buffer):
                    raise json.JSONDecodeError(
                        "Unterminated JSON array", self.buffer, self.position
                    )
                separator = self.buffer[self.position]
                self.position += 1
                if separator == "]":
                    break
                if separator != ",":
                    raise json.JSONDecodeError(
                        "Expected ',' or ']'", self.buffer, self.position - 1
                    )
                self._skip_whitespace()
                if self.position < len(self.buffer) and self.buffer[self.position] == "]":
                    raise json.JSONDecodeError(
                        "Expected a JSON sample", self.buffer, self.position
                    )
        self._skip_whitespace()
        if self.position != len(self.buffer):
            raise json.JSONDecodeError(
                "Extra data after JSON array", self.buffer, self.position
            )


def iter_json_samples(path: Path) -> Iterator[object]:
    """Decode a JSON array one sample at a time, without retaining it.

    Each unfinished sample doubles the buffered text before another decode,
    bounding repeated work by its size. Consumed prefixes are discarded when
    reading more; ordinary complete samples use the standard C decoder once.
    """
    with path.open("r", encoding="utf-8") as handle:
        yield from _JsonArrayReader(path, handle).samples()


def sample_is_selected(index: int, bounds: Tuple[int, Optional[int]]) -> bool:
    start, end = bounds
    return index >= start and (end is None or index <= end)


class FieldProjection:
    """Retain the candidates used by resolve_field_name, without all values."""

    def __init__(self, fields: Optional[Iterable[str]]):
        self.targets = None if fields is None else {
            normalize_field_name(field) for field in fields
        }
        if self.targets is not None:
            self.targets.update(FIELD_ALIASES.get(field, field)
                                for field in tuple(self.targets))

    def includes(self, field: str) -> bool:
        if self.targets is None:
            return True
        normalized = normalize_field_name(field)
        return (normalized in self.targets or
                normalized.rsplit(".", 1)[-1] in self.targets)

    def flatten(self, prefix: str, value: object,
                out: Dict[str, object]) -> None:
        flatten_dict(prefix, value, out,
                     None if self.targets is None else self.includes)

NS_PER_SECOND = 1_000_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ISO_FRACTION_RE = re.compile(r"[.,](\d+)(?=[+-]\d{2}:\d{2}$|$)")
_ISO_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _time_bound_is_whole_second(value: object) -> bool:
    """Return whether a bound names a whole second rather than an instant."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value) and value.is_integer()
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    if _finite_decimal(text) is not None:
        return "." not in text and "e" not in text.lower()
    # ISO offsets may use "Z" or compact "+HHMM", and ISO 8601 permits a comma
    # decimal separator; detect a fractional second lexically instead.
    return re.search(r"[.,]\d+", text) is None


def _is_iso_date_only(value: object) -> bool:
    return (
        isinstance(value, str)
        and _ISO_DATE_ONLY_RE.fullmatch(value.strip()) is not None
    )


def _finite_decimal(value: object) -> Optional[Decimal]:
    """Read a finite numeric JSON/CSV value without losing integer precision."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return Decimal(str(value))
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        numeric = Decimal(text)
    except InvalidOperation:
        return None
    return numeric if numeric.is_finite() else None


def _normalize_iso_timestamp(value: str) -> Tuple[str, int]:
    """Normalize ISO syntax for Python 3.10 and retain nanoseconds beyond us."""
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    # Normalize compact ISO offsets accepted by the loaders on newer Python.
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
    extra_ns = 0

    def normalize_fraction(match: re.Match) -> str:
        nonlocal extra_ns
        digits = match.group(1)
        if len(digits) > 6:
            extra_ns = int(digits[6:9].ljust(3, "0"))
        # Python 3.10 only accepts 3 or 6 fractional digits. The exporter emits
        # nanoseconds; normalize this parsing copy and keep the extra digits.
        return "." + digits[:6].ljust(6, "0")

    return _ISO_FRACTION_RE.sub(normalize_fraction, text), extra_ns


def _parse_iso_timestamp(value: str) -> Optional[Tuple[datetime, int]]:
    text, extra_ns = _normalize_iso_timestamp(value)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            return None
    return parsed, extra_ns


def _datetime_to_epoch_ns(parsed: datetime, extra_ns: int = 0) -> int:
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.astimezone()
    delta = parsed.astimezone(timezone.utc) - _EPOCH
    return (
        (delta.days * 86400 + delta.seconds) * NS_PER_SECOND +
        delta.microseconds * 1000 + extra_ns
    )


def _decimal_to_epoch_ns(seconds: Decimal) -> int:
    value = (seconds * NS_PER_SECOND).to_integral_value(rounding=ROUND_FLOOR)
    return int(value)


def parse_time_bound(value: object, option: str = "--start-time") -> int:
    """Parse a wall-clock bound to nanoseconds since the Unix epoch.

    ISO 8601 values may carry an offset or be naive local times; bare numbers
    are Unix seconds. The bound is parsed exactly enough to compare against
    exported nanosecond timestamps at closed-interval endpoints. parse_time_window
    extends a whole-second --end-time bound to cover that whole second.
    """
    invalid = SystemExit(
        f"Invalid {option} value {value!r}. Use ISO 8601 such as "
        "2026-03-28T10:40:00+08:00 (or a naive local time such as "
        "2026-03-28T10:40:00), or Unix seconds such as 1774665600."
    )
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise invalid
        seconds = _finite_decimal(text)
        if seconds is not None:
            return _decimal_to_epoch_ns(seconds)
        parsed = _parse_iso_timestamp(text)
        if parsed is None:
            raise invalid
        return _datetime_to_epoch_ns(*parsed)

    seconds = _finite_decimal(value)
    if seconds is None:
        raise invalid
    return _decimal_to_epoch_ns(seconds)


def parse_time_window(
    start_time: Optional[object],
    end_time: Optional[object],
) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Validate an optional closed wall-clock window in epoch nanoseconds.

    A whole-second --end-time bound covers that entire second, including
    sub-second samples; a bound with fractional seconds is an exact instant.
    An ISO date-only end bound covers that whole calendar day.
    """
    if start_time is None and end_time is None:
        return None
    start = (
        parse_time_bound(start_time, "--start-time")
        if start_time is not None else None
    )
    end = (
        parse_time_bound(end_time, "--end-time")
        if end_time is not None else None
    )
    if end is not None and _time_bound_is_whole_second(end_time):
        if _is_iso_date_only(end_time):
            parsed = _parse_iso_timestamp(str(end_time).strip())
            if parsed is None:
                end += 24 * 60 * 60 * NS_PER_SECOND - 1
            else:
                # Advance by local calendar day so DST transitions produce
                # 23/25-hour days instead of a fixed 24-hour shift.
                try:
                    next_midnight = parsed[0] + timedelta(days=1)
                    end = _datetime_to_epoch_ns(next_midnight) - 1
                except OverflowError:
                    end += 24 * 60 * 60 * NS_PER_SECOND - 1
        else:
            end += NS_PER_SECOND - 1
    if start is not None and end is not None and start > end:
        raise SystemExit(
            "--start-time must not be later than --end-time "
            f"({start_time!r} > {end_time!r})."
        )
    return start, end


def sample_timestamp_ns(timestamp: object = None,
                        timestamp_ns: object = None,
                        timestamp_iso: object = None) -> Optional[int]:
    """Return a sample's real timestamp in epoch nanoseconds, if available."""
    ns_value = _finite_decimal(timestamp_ns)
    if ns_value is not None:
        return int(ns_value.to_integral_value(rounding=ROUND_FLOOR))
    seconds = _finite_decimal(timestamp)
    if seconds is not None:
        return _decimal_to_epoch_ns(seconds)
    if isinstance(timestamp_iso, str) and timestamp_iso.strip():
        parsed = _parse_iso_timestamp(timestamp_iso)
        if parsed is not None:
            return _datetime_to_epoch_ns(*parsed)
    return None


def sample_in_time_window(
    sample_ns: int,
    window: Tuple[Optional[int], Optional[int]],
) -> bool:
    start, end = window
    return (
        (start is None or sample_ns >= start) and
        (end is None or sample_ns <= end)
    )


def _missing_timestamp_error(path: Path, sample_index: int) -> SystemExit:
    return SystemExit(
        f"{path} sample {sample_index} has no comparable timestamp; "
        "cannot apply --start-time/--end-time. Use an export carrying "
        "timestamp, timestamp_ns, or timestamp_iso data, or drop the time window."
    )


def _sample_in_window(path: Path, sample_index: int, timestamp: object,
                      timestamp_ns: object, timestamp_iso: object,
                      window: Optional[Tuple[Optional[int], Optional[int]]]
                      ) -> bool:
    if window is None:
        return True
    sample_ns = sample_timestamp_ns(timestamp, timestamp_ns, timestamp_iso)
    if sample_ns is None:
        raise _missing_timestamp_error(path, sample_index)
    return sample_in_time_window(sample_ns, window)


def parse_timestamp_timezone(timestamp_iso: object):
    if not isinstance(timestamp_iso, str) or not timestamp_iso.strip():
        return timezone.utc
    parsed = _parse_iso_timestamp(timestamp_iso)
    if parsed is None:
        return timezone.utc
    timestamp, _extra_ns = parsed
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        return timezone.utc
    return timestamp.tzinfo


def sample_x_value(timestamp: object, sample_index: int,
                   timestamp_ns: object = None,
                   timestamp_iso: object = None) -> object:
    sample_timezone = parse_timestamp_timezone(timestamp_iso)
    try:
        if timestamp_ns not in (None, "") and is_finite_number(timestamp_ns):
            return datetime.fromtimestamp(
                to_float(timestamp_ns) / 1_000_000_000.0,
                tz=sample_timezone,
            )
        if is_finite_number(timestamp):
            return datetime.fromtimestamp(to_float(timestamp), tz=sample_timezone)
    except (OverflowError, OSError, ValueError):
        pass
    if isinstance(timestamp_iso, str) and timestamp_iso.strip():
        parsed = _parse_iso_timestamp(timestamp_iso)
        if parsed is not None:
            iso_time = parsed[0]
            if iso_time.tzinfo is None or iso_time.utcoffset() is None:
                iso_time = iso_time.astimezone()
            return iso_time
    return sample_index


def finalize_x_axis(x_values: List[object],
                    sample_values: List[int]) -> Tuple[List[object], str]:
    if x_values and all(isinstance(value, datetime) for value in x_values):
        if all(left < right for left, right in zip(x_values, x_values[1:])):
            offsets = {value.utcoffset() for value in x_values}
            if len(offsets) == 1:
                offset = next(iter(offsets)) or timedelta(0)
                total_minutes = int(offset.total_seconds() // 60)
                if total_minutes == 0:
                    zone_label = "UTC"
                else:
                    sign = "+" if total_minutes >= 0 else "-"
                    absolute_minutes = abs(total_minutes)
                    zone_label = (
                        f"UTC{sign}{absolute_minutes // 60:02d}:"
                        f"{absolute_minutes % 60:02d}"
                    )
                return x_values, f"time ({zone_label})"

            utc_values = [value.astimezone(timezone.utc) for value in x_values]
            return utc_values, "time (UTC)"

    return list(sample_values), "sample"


def canonicalize_csv_key(key: str) -> str:
    normalized = normalize_field_name(key)
    if normalized.startswith("summary."):
        normalized = normalized.split(".", 1)[1]
    elif normalized.startswith("cpu."):
        normalized = normalized.split(".", 1)[1]
    alias_target = FIELD_ALIASES.get(normalized)
    if alias_target:
        return alias_target
    return normalized


_FIELD_DIGITS_RE = re.compile(r"(\d+)")


def _field_sort_key(field: str) -> Tuple[Tuple[int, object], ...]:
    """Sort field IDs naturally so temp2 precedes temp10."""
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in _FIELD_DIGITS_RE.split(field)
        if part
    )


def collect_numeric_fields(rows_or_samples: Iterable) -> List[str]:
    seen: Dict[str, None] = {}
    for item in rows_or_samples:
        if isinstance(item, dict) and all(isinstance(k, int) for k in item):
            for row in item.values():
                for key, value in row.items():
                    if key.startswith("__"):
                        continue
                    if is_finite_number(value):
                        seen.setdefault(key, None)
        else:
            for key, value in item.items():
                if key.startswith("__"):
                    continue
                if is_finite_number(value):
                    seen.setdefault(key, None)
    return sorted(seen.keys(), key=_field_sort_key)


def parse_cpu_id(value: object, source: Path) -> int:
    if not is_finite_number(value):
        raise SystemExit(f"{source} contains an invalid CPU ID: {value!r}.")

    numeric = to_float(value)
    if not numeric.is_integer() or numeric < 0:
        raise SystemExit(f"{source} contains an invalid CPU ID: {value!r}.")
    return int(numeric)


def validate_interval_number(value: object, expected: int, source: Path) -> None:
    if not is_finite_number(value):
        raise SystemExit(f"{source} contains an invalid interval: {value!r}.")

    numeric = to_float(value)
    if not numeric.is_integer() or int(numeric) != expected:
        raise SystemExit(
            f"{source} contains interval {value!r}; expected {expected}."
        )


def _field_capture_hint(normalized: str, kind: Optional[str]) -> str:
    if kind == "summary":
        if normalized in {
            "package", "core", "node", "min", "max",
        }:
            return (
                "CPU-only field; plot it with 'armstat-plot cpu' and capture "
                "with '--with-cpu', '-s cpu,idle', or '-s sysstat' as needed."
            )
        if normalized.startswith("lpi") and normalized.endswith("_usage"):
            return (
                "CPU-only idle-usage field; plot it with 'armstat-plot cpu' "
                "and capture with 'armstat -s idle-usage -f json -o cpus.json' "
                "(or -a/--all)."
            )
        if (
            normalized in {
                "idle_percent", "iowait_percent", "total_busy_percent",
                "any_busy_min_percent", "any_busy_max_percent",
            }
            or normalized.startswith("lpi")
        ):
            return (
                "Capture with 'armstat -S -s idle -f json -o summary.json' "
                "(or -a/--all)."
            )
        if normalized in {
            "ctx_switches", "interrupts", "soft_interrupts",
        }:
            return (
                "Capture with 'armstat -S -s sysstat -f json -o summary.json' "
                "(or -a/--all)."
            )
        if normalized == "ipc":
            return (
                "Capture PMU events with "
                "'armstat -S -p cycles,instructions -f json -o summary.json' "
                "(PMU access required)."
            )
        if normalized.startswith("pmu."):
            return (
                "Capture raw PMU fields with "
                "'armstat -S -s pmu -f json -o summary.json' "
                "(PMU access required)."
            )
        if normalized in {
            "freq", "busy_percent", *POWER_FIELDS, *UNCORE_FIELDS,
        }:
            return "Capture with 'armstat -S -f json -o summary.json'."
        return ""
    if kind == "cpu":
        if normalized in {
            *POWER_FIELDS, "ctx_switches", "interrupts",
            "soft_interrupts", *UNCORE_FIELDS, "total_busy_percent",
            "any_busy_min_percent", "any_busy_max_percent",
        }:
            extra = (
                " For per-CPU IRQ use 'irq' with '-s sysstat'."
                if normalized == "interrupts" else ""
            )
            return (
                "Summary-only field; plot it with 'armstat-plot summary' and "
                "a summary export." + extra
            )
        if normalized.startswith("lpi") and normalized.endswith("_usage"):
            return (
                "Capture with 'armstat -s idle-usage -f json -o cpus.json' "
                "(or -a/--all)."
            )
        if (
            normalized in {"idle_percent", "iowait_percent"}
            or normalized.startswith("lpi")
        ):
            return (
                "Capture with 'armstat -s cpu,idle -f json -o cpus.json' "
                "(or -a/--all)."
            )
        if normalized == "irq":
            return (
                "Capture with 'armstat -s sysstat -f json -o cpus.json' "
                "(or -a/--all)."
            )
        if normalized == "ipc":
            return (
                "Capture PMU events with 'armstat -p cycles,instructions "
                "--with-cpu -f json -o cpus.json' (PMU access required)."
            )
        if normalized.startswith("pmu."):
            return (
                "Capture PMU events with '-p' or '-s pmu' (PMU access "
                "required)."
            )
        if normalized in {
            "freq", "busy_percent", "package", "core", "node", "min", "max",
        }:
            return (
                "Capture with 'armstat --with-cpu -f json -o cpus.json'."
            )
    return ""


def resolve_field_name(requested: str, available_fields: Iterable[str],
                       *, source: Optional[Path] = None,
                       kind: Optional[str] = None) -> str:
    available = list(available_fields)
    if requested in available:
        return requested

    normalized_map = {normalize_field_name(field): field for field in available}
    normalized = normalize_field_name(requested)

    if normalized in normalized_map:
        return normalized_map[normalized]

    alias_target = FIELD_ALIASES.get(normalized)
    if alias_target and alias_target in available:
        return alias_target

    match = re.fullmatch(r"lpi-(\d+)", normalized)
    if match:
        idle_field = f"lpi{match.group(1)}"
        if idle_field in available:
            return idle_field

    for field in available:
        if normalize_field_name(field.rsplit(".", 1)[-1]) == normalized:
            return field

    location = f" in {source}" if source is not None else ""
    suggestion = None
    hint_parts: List[str] = []
    available_temp = {
        normalize_field_name(field): field for field in available
        if re.fullmatch(r"temp\d+", normalize_field_name(field))
    }
    temperature_request = (
        normalized in ("temp", "temperature")
        or re.fullmatch(r"temp\d+", normalized) is not None
        or (alias_target == "temp")
        or (
            alias_target is not None
            and re.fullmatch(r"temp\d+", alias_target) is not None
        )
    )
    if normalized in ("irq", "cpu_irq"):
        if "interrupts" in normalized_map:
            suggestion = normalized_map["interrupts"]
        else:
            hint_parts.append(
                "For summary interrupts use 'interrupts'; per-CPU IRQ needs "
                "'armstat -s sysstat'."
            )
    elif temperature_request:
        if available_temp:
            temp_options = sorted(
                available_temp.values(),
                key=lambda field: _field_sort_key(
                    normalize_field_name(field)
                ),
            )
            if len(temp_options) == 1:
                suggestion = temp_options[0]
            else:
                hint_parts.append(
                    "Available temperature fields: "
                    + ", ".join(temp_options) + "."
                )
        else:
            hint_parts.append(
                "Temperature is a summary-only field; use "
                "'armstat-plot summary --preset temp' with a summary export"
                + (
                    " that captures temperature sensors."
                    if kind == "summary" else "."
                )
            )
    elif alias_target and alias_target != normalized:
        # Name the field the alias refers to even when it is absent, but do
        # not guess a different metric for an unknown alias.
        suggestion = alias_target

    if suggestion is None:
        known_fields = {
            normalize_field_name(field)
            for field in (*FIELD_UNITS.keys(), *FIELD_ALIASES.values())
        }
        if normalized in known_fields:
            # Known field absent from this export: report its capture hint
            # instead of suggesting a different metric.
            pass
        else:
            close = difflib.get_close_matches(
                normalized, normalized_map.keys(), n=2, cutoff=0.6
            )
            if close:
                top_score = difflib.SequenceMatcher(
                    None, normalized, close[0]
                ).ratio()
                tied = (
                    len(close) > 1
                    and abs(
                        difflib.SequenceMatcher(
                            None, normalized, close[1]
                        ).ratio() - top_score
                    ) < 1e-12
                )
                if not tied:
                    suggestion = normalized_map[close[0]]
            else:
                prefix_matches = sorted({
                    field for key, field in normalized_map.items()
                    if key.startswith(normalized)
                })
                if len(prefix_matches) == 1:
                    suggestion = prefix_matches[0]

    hint_field = (
        alias_target if alias_target and alias_target != normalized
        else normalized
    )
    if (
        not hint_parts
        and normalized not in ("irq", "cpu_irq")
        and not temperature_request
    ):
        capture_hint = _field_capture_hint(hint_field, kind)
        if capture_hint:
            hint_parts.append(capture_hint)

    hint = f" Did you mean '{suggestion}'?" if suggestion else ""
    if hint_parts:
        hint = (
            f"{hint} {' '.join(hint_parts)}"
            if hint else f" {' '.join(hint_parts)}"
        )
    raise SystemExit(
        f"Unknown field '{requested}'{location}.{hint} "
        "Use --list-fields to inspect fields available in this export."
    )


def resolve_common_field(requested: str, series_list: Sequence[object],
                         sources: Sequence[Path],
                         *, kind: Optional[str] = None) -> str:
    """Resolve one field name identically across every comparison input."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
    resolved = [
        resolve_field_name(
            requested, field_candidates(series), source=source, kind=kind
        )
        for series, source in zip(series_list, sources)
    ]
    first = resolved[0]
    for source, field in zip(sources[1:], resolved[1:]):
        if field != first:
            raise SystemExit(
                f"Field '{requested}' resolves differently across inputs: "
                f"'{first}' in {sources[0]} but '{field}' in {source}. "
                "Use inputs with matching field names."
            )
    return first


def validate_csv_structure(reader: csv.DictReader,
                           path: Path,
                           export_name: str) -> List[str]:
    fieldnames = reader.fieldnames
    if not fieldnames:
        raise SystemExit(f"{path} does not contain a CSV header.")

    seen: Set[str] = set()
    duplicates: Set[str] = set()
    for field in fieldnames:
        if field in seen:
            duplicates.add(field)
        seen.add(field)
    if duplicates:
        names = ", ".join(sorted(duplicates))
        raise SystemExit(
            f"{path} contains duplicate {export_name} CSV columns: {names}."
        )

    return fieldnames


def require_csv_columns(fieldnames: Iterable[str], required: Set[str],
                        path: Path, export_name: str, example: str) -> None:
    missing_columns = required.difference(fieldnames)
    if missing_columns:
        raise SystemExit(
            f"{path} is missing required {export_name} CSV columns: "
            f"{', '.join(sorted(missing_columns))}. "
            f"Use {export_name} CSV export, for example: {example}"
        )


def validate_csv_row_shape(item: Dict[Optional[str], object],
                           path: Path,
                           line_number: int) -> None:
    if None in item:
        raise SystemExit(
            f"{path} line {line_number} contains more cells than its CSV header."
        )
    missing = [key for key, value in item.items() if value is None]
    if missing:
        raise SystemExit(
            f"{path} line {line_number} contains fewer cells than its CSV header "
            f"(missing: {', '.join(str(key) for key in missing)})."
        )


# ---------------------------------------------------------------------------
# Shared JSON sample selection and projection
# ---------------------------------------------------------------------------

def _summary_section(path: Path, item: Dict[str, object],
                     sample_index: int) -> Dict[str, object]:
    summary = item.get("summary")
    if not isinstance(summary, dict):
        raise SystemExit(
            f"{path} sample {sample_index} does not contain a summary object."
        )
    return summary


def _cpus_section(path: Path, item: Dict[str, object],
                  sample_index: int) -> List[object]:
    cpus = item.get("cpus")
    if not isinstance(cpus, list):
        raise SystemExit(
            f"{path} sample {sample_index} does not contain a cpus array."
        )
    return cpus


def _iter_json_selected_samples(
    path: Path, source: Iterator[object], sample_range: Optional[str],
    bounds: Tuple[int, Optional[int]],
    window: Optional[Tuple[Optional[int], Optional[int]]],
    extract_section: Callable[[Path, Dict[str, object], int], object],
) -> Iterator[Tuple[int, Dict[str, object], object, bool]]:
    total_samples = 0
    for sample_index, item in enumerate(source, start=1):
        total_samples = sample_index
        if not isinstance(item, dict):
            raise SystemExit(
                f"{path} sample {sample_index} is not a JSON object."
            )
        validate_schema_version(item.get("schema_version"), path)
        section = extract_section(path, item, sample_index)
        validate_interval_number(item.get("interval"), sample_index, path)
        keep_sample = sample_is_selected(sample_index, bounds) and (
            _sample_in_window(
                path, sample_index, item.get("timestamp"),
                item.get("timestamp_ns"), item.get("timestamp_iso"), window,
            )
        )
        yield sample_index, item, section, keep_sample
    parse_sample_range(sample_range, total_samples)


def _project_json_cpu_sample(
    path: Path, sample_index: int, cpus: Sequence[object],
    keep_sample: bool, selected_cpus: Optional[Set[int]],
    projection: FieldProjection, cpu_ids: Set[int],
    available_fields: Optional[Set[str]] = None,
) -> Dict[int, Dict[str, object]]:
    sample: Dict[int, Dict[str, object]] = {}
    seen_cpu_ids: Set[int] = set()
    for entry_index, cpu_entry in enumerate(cpus, start=1):
        if not isinstance(cpu_entry, dict):
            raise SystemExit(
                f"{path} sample {sample_index} CPU entry {entry_index} "
                "is not a JSON object."
            )
        cpu_id = parse_cpu_id(cpu_entry.get("cpu"), path)
        if cpu_id in seen_cpu_ids:
            raise SystemExit(
                f"{path} sample {sample_index} contains duplicate CPU ID "
                f"{cpu_id}."
            )
        seen_cpu_ids.add(cpu_id)
        if available_fields is not None:
            for key, value in cpu_entry.items():
                if key != "cpu":
                    collect_field_names(key, value, available_fields)
        if not keep_sample or (selected_cpus is not None and cpu_id not in selected_cpus):
            continue
        row: Dict[str, object] = {}
        for key, value in cpu_entry.items():
            if key == "cpu":
                continue
            projection.flatten(key, value, row)
        sample[cpu_id] = row
        cpu_ids.add(cpu_id)
    if not cpus:
        raise SystemExit(
            f"{path} sample {sample_index} does not contain any CPU rows."
        )
    return sample


# ---------------------------------------------------------------------------
# Shared series finalization
# ---------------------------------------------------------------------------

def _finish_summary_series(rows: List[Dict[str, object]],
                           x_values: List[object],
                           sample_values: List[int],
                           available_fields: Optional[Iterable[str]] = None
                           ) -> SeriesData:
    x_values, x_label = finalize_x_axis(x_values, sample_values)
    return SeriesData(
        x_values=x_values,
        x_label=x_label,
        rows=rows,
        numeric_fields=collect_numeric_fields(rows),
        available_fields=(
            sorted(available_fields, key=_field_sort_key)
            if available_fields is not None else []
        ),
    )


def _finish_cpu_series(samples: List[Dict[int, Dict[str, object]]],
                       x_values: List[object], sample_values: List[int],
                       cpu_ids: Optional[Set[int]] = None,
                       available_fields: Optional[Iterable[str]] = None
                       ) -> CpuSeriesData:
    if cpu_ids is None:
        cpu_ids = {cpu for sample in samples for cpu in sample}
    x_values, x_label = finalize_x_axis(x_values, sample_values)
    return CpuSeriesData(
        x_values=x_values,
        x_label=x_label,
        samples=samples,
        cpu_ids=sorted(cpu_ids),
        numeric_fields=collect_numeric_fields(samples),
        available_fields=(
            sorted(available_fields, key=_field_sort_key)
            if available_fields is not None else []
        ),
    )


# ---------------------------------------------------------------------------
# Summary loaders
# ---------------------------------------------------------------------------

def load_json_summary(path: Path, sample_range: Optional[str] = None,
                      fields: Optional[Iterable[str]] = None,
                      *, start_time: Optional[object] = None,
                      end_time: Optional[object] = None,
                      ndjson: bool = False, recover_tail: bool = False,
                      last: Optional[int] = None) -> SeriesData:
    bounds = parse_sample_range(sample_range)
    window = parse_time_window(start_time, end_time)
    projection = FieldProjection(fields)
    rows = _sample_buffer(last)
    x_values = _sample_buffer(last)
    sample_values = _sample_buffer(last)
    available_fields: Set[str] = set()
    total_samples = 0

    source = iter_ndjson_samples(path, recover_tail) if ndjson else iter_json_samples(path)
    for sample_index, item, summary, keep_sample in _iter_json_selected_samples(
        path, source, sample_range, bounds, window, _summary_section
    ):
        total_samples = sample_index
        collect_field_names("", summary, available_fields)
        if not keep_sample:
            continue

        row: Dict[str, object] = {}
        projection.flatten("", summary, row)
        _record_summary_sample(
            rows, x_values, sample_values, row, item, sample_index
        )

    if not rows:
        if window is not None and total_samples > 0:
            raise SystemExit(
                f"{path} has no summary samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(
            f"{path} does not contain summary records. "
            "Use summary JSON export, for example: armstat -S -f json -o summary.json"
        )

    return _finish_summary_series(
        list(rows), list(x_values), list(sample_values), available_fields
    )


CSV_METADATA_COLUMNS = {
    "Scope", "CPU", "Package", "schema_version", "interval", "duration_us",
    "timestamp", "timestamp_ns", "timestamp_iso",
}


def csv_metric_columns(fieldnames: Iterable[str], mixed: bool, scope: str,
                       projection: FieldProjection) -> List[Tuple[str, str]]:
    """Discard other scopes and resolve column names once, before row loading."""
    columns: List[Tuple[str, str]] = []
    excluded = ("cpu.", "package.") if scope == "summary" else ("summary.", "package.")
    for key in fieldnames:
        if key in CSV_METADATA_COLUMNS:
            continue
        if mixed and normalize_field_name(key).startswith(excluded):
            continue
        canonical = canonicalize_csv_key(key)
        if projection.includes(canonical):
            columns.append((key, canonical))
    return columns


@contextmanager
def _open_csv_export(path: Path, export_name: str, required: Set[str],
                     example: str) -> Iterator[Tuple[csv.DictReader, List[str]]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = validate_csv_structure(reader, path, export_name)
        require_csv_columns(fieldnames, required, path, export_name, example)
        yield reader, fieldnames


def _record_summary_sample(rows: List[Dict[str, object]],
                           x_values: List[object],
                           sample_values: List[int],
                           row: Dict[str, object],
                           item: Mapping[Optional[str], object],
                           sample_index: int) -> None:
    row["__interval_index"] = sample_index
    row["__timestamp"] = item.get("timestamp")
    rows.append(row)
    x_values.append(sample_x_value(
        item.get("timestamp"), sample_index, item.get("timestamp_ns"),
        item.get("timestamp_iso")
    ))
    sample_values.append(sample_index)


class _CsvCpuSampleCollector:
    """Group per-CPU CSV rows into samples keyed by their interval metadata."""

    def __init__(self, path: Path, bounds: Tuple[int, Optional[int]],
                 window: Optional[Tuple[Optional[int], Optional[int]]],
                 selected_cpus: Optional[Set[int]],
                 samples: List[Dict[int, Dict[str, object]]],
                 x_values: List[object], sample_values: List[int]) -> None:
        self.path = path
        self.bounds = bounds
        self.window = window
        self.selected_cpus = selected_cpus
        self.samples = samples
        self.x_values = x_values
        self.sample_values = sample_values
        self.current_key: Optional[Tuple[object, object, object, object]] = None
        self.current_sample: Dict[int, Dict[str, object]] = {}
        self.seen_cpu_ids: Set[int] = set()
        self.sample_index = 0

    def flush(self) -> None:
        if self.current_key is None:
            return
        self.sample_index += 1
        keep_sample = sample_is_selected(self.sample_index, self.bounds) and (
            _sample_in_window(
                self.path, self.sample_index, self.current_key[1],
                self.current_key[2], self.current_key[3], self.window,
            )
        )
        if keep_sample:
            self.samples.append(self.current_sample)
            self.x_values.append(sample_x_value(
                self.current_key[1], self.sample_index,
                self.current_key[2], self.current_key[3]
            ))
            self.sample_values.append(self.sample_index)
        self.current_sample = {}
        self.seen_cpu_ids = set()

    def process_row(self, item: Dict[Optional[str], object], line_number: int,
                    is_mixed_scope: bool,
                    metric_columns: Sequence[Tuple[str, str]]) -> None:
        validate_csv_row_shape(item, self.path, line_number)
        if is_mixed_scope and item.get("Scope") != "CPU":
            return
        cpu_value = item.get("CPU")
        if cpu_value in (None, ""):
            raise SystemExit(
                f"{self.path} contains a per-CPU row without a CPU ID."
            )
        validate_schema_version(item.get("schema_version"), self.path)
        key = (
            item.get("interval"), item.get("timestamp"),
            item.get("timestamp_ns"), item.get("timestamp_iso"),
        )
        if self.current_key is None:
            validate_interval_number(item.get("interval"), 1, self.path)
            self.current_key = key
        elif key != self.current_key:
            self.flush()
            validate_interval_number(
                item.get("interval"), self.sample_index + 1, self.path
            )
            self.current_key = key
        cpu_id = parse_cpu_id(cpu_value, self.path)
        if cpu_id in self.seen_cpu_ids:
            raise SystemExit(
                f"{self.path} sample {self.sample_index + 1} contains duplicate "
                f"CPU ID {cpu_id}."
            )
        self.seen_cpu_ids.add(cpu_id)
        if (not sample_is_selected(self.sample_index + 1, self.bounds) or
                (self.selected_cpus is not None and
                 cpu_id not in self.selected_cpus)):
            return
        self.current_sample[cpu_id] = {
            canonical: item[key] for key, canonical in metric_columns
        }


def load_csv_summary(path: Path, sample_range: Optional[str] = None,
                     fields: Optional[Iterable[str]] = None,
                     *, start_time: Optional[object] = None,
                     end_time: Optional[object] = None,
                     last: Optional[int] = None) -> SeriesData:
    bounds = parse_sample_range(sample_range)
    window = parse_time_window(start_time, end_time)
    projection = FieldProjection(fields)
    rows = _sample_buffer(last)
    x_values = _sample_buffer(last)
    sample_values = _sample_buffer(last)

    with _open_csv_export(
        path, "summary", {"schema_version", "interval", "Scope"},
        "armstat -S -f csv -o summary.csv",
    ) as (reader, fieldnames):
        is_mixed_scope = {"CPU", "Package"}.issubset(fieldnames)
        metric_columns = csv_metric_columns(
            fieldnames, is_mixed_scope, "summary", projection
        )
        available_fields = {
            canonical for _key, canonical in csv_metric_columns(
                fieldnames, is_mixed_scope, "summary", FieldProjection(None)
            )
        }

        sample_index = 0
        for item in reader:
            validate_csv_row_shape(item, path, reader.line_num)
            if item.get("Scope") != "SUM":
                continue
            sample_index += 1
            validate_interval_number(item.get("interval"), sample_index, path)
            validate_schema_version(item.get("schema_version"), path)
            if not sample_is_selected(sample_index, bounds):
                continue
            if not _sample_in_window(
                path, sample_index, item.get("timestamp"),
                item.get("timestamp_ns"), item.get("timestamp_iso"), window,
            ):
                continue

            row = {canonical: item[key] for key, canonical in metric_columns}
            _record_summary_sample(
                rows, x_values, sample_values, row, item, sample_index
            )

    parse_sample_range(sample_range, sample_index)
    if not rows:
        if window is not None and sample_index > 0:
            raise SystemExit(
                f"{path} has no summary samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(f"{path} does not contain summary rows.")

    return _finish_summary_series(
        list(rows), list(x_values), list(sample_values), available_fields
    )


def _dispatch_export(path: Path, kind: str, recover_tail: bool,
                     load_json: Callable[[bool, bool], object],
                     load_csv: Callable[[], object]) -> object:
    try:
        export_format = detect_export_format(path)
        if recover_tail and export_format != "ndjson":
            raise SystemExit("--recover-tail is only supported for NDJSON input.")
        if export_format in {"json", "ndjson"}:
            return load_json(export_format == "ndjson", recover_tail)
        if export_format == "csv":
            return load_csv()
        raise SystemExit(
            f"Unsupported input format for {path}. "
            f"Use {kind} JSON, NDJSON, or CSV exported by armstat."
        )
    except (OSError, UnicodeError, json.JSONDecodeError, csv.Error) as exc:
        raise SystemExit(f"Could not read {path}: {exc}") from exc


def load_summary_series(path: Path, sample_range: Optional[str] = None,
                        fields: Optional[Iterable[str]] = None,
                        *, start_time: Optional[object] = None,
                        end_time: Optional[object] = None,
                        recover_tail: bool = False,
                        last: Optional[int] = None) -> SeriesData:
    return _dispatch_export(
        path,
        "summary",
        recover_tail,
        lambda ndjson, recover: load_json_summary(
            path, sample_range, fields,
            start_time=start_time, end_time=end_time,
            ndjson=ndjson, recover_tail=recover, last=last,
        ),
        lambda: load_csv_summary(
            path, sample_range, fields,
            start_time=start_time, end_time=end_time, last=last,
        ),
    )


# ---------------------------------------------------------------------------
# CPU loaders
# ---------------------------------------------------------------------------

def load_json_cpu_series(path: Path, sample_range: Optional[str] = None,
                         cpu_filter: Optional[Iterable[int]] = None,
                         fields: Optional[Iterable[str]] = None,
                         *, start_time: Optional[object] = None,
                         end_time: Optional[object] = None,
                         ndjson: bool = False, recover_tail: bool = False,
                         last: Optional[int] = None) -> CpuSeriesData:
    bounds = parse_sample_range(sample_range)
    window = parse_time_window(start_time, end_time)
    selected_cpus = None if cpu_filter is None else set(cpu_filter)
    projection = FieldProjection(fields)
    samples = _sample_buffer(last)
    x_values = _sample_buffer(last)
    sample_values = _sample_buffer(last)
    cpu_ids: Set[int] = set()
    available_fields: Set[str] = set()
    total_samples = 0

    source = iter_ndjson_samples(path, recover_tail) if ndjson else iter_json_samples(path)
    for sample_index, item, cpus, keep_sample in _iter_json_selected_samples(
        path, source, sample_range, bounds, window, _cpus_section
    ):
        total_samples = sample_index
        sample = _project_json_cpu_sample(
            path, sample_index, cpus, keep_sample, selected_cpus,
            projection, cpu_ids, available_fields,
        )
        if not keep_sample:
            continue

        samples.append(sample)
        x_values.append(sample_x_value(
            item.get("timestamp"), sample_index, item.get("timestamp_ns"),
            item.get("timestamp_iso")
        ))
        sample_values.append(sample_index)

    if not samples:
        if window is not None and total_samples > 0:
            raise SystemExit(
                f"{path} has no per-CPU samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(
            f"{path} does not contain per-CPU JSON records. "
            "Use CPU JSON export, for example: armstat --with-cpu -f json -o cpus.json"
        )

    return _finish_cpu_series(
        list(samples), list(x_values), list(sample_values),
        cpu_ids, available_fields
    )


def load_json_combined(path: Path, sample_range: Optional[str] = None,
                       *, start_time: Optional[object] = None,
                       end_time: Optional[object] = None,
                       ndjson: bool = False,
                       recover_tail: bool = False,
                       last: Optional[int] = None
                       ) -> Tuple[SeriesData, CpuSeriesData]:
    """Load summary and CPU sections from one JSON/NDJSON pass."""
    bounds = parse_sample_range(sample_range)
    window = parse_time_window(start_time, end_time)
    summary_projection = FieldProjection(None)
    cpu_projection = FieldProjection(None)
    rows = _sample_buffer(last)
    summary_x = _sample_buffer(last)
    summary_samples = _sample_buffer(last)
    summary_fields: Set[str] = set()
    samples = _sample_buffer(last)
    cpu_x = _sample_buffer(last)
    cpu_samples = _sample_buffer(last)
    cpu_ids: Set[int] = set()
    cpu_fields: Set[str] = set()
    total_samples = 0

    source = (iter_ndjson_samples(path, recover_tail)
              if ndjson else iter_json_samples(path))
    for sample_index, item in enumerate(source, start=1):
        total_samples = sample_index
        if not isinstance(item, dict):
            raise SystemExit(
                f"{path} sample {sample_index} is not a JSON object."
            )
        validate_schema_version(item.get("schema_version"), path)
        summary = _summary_section(path, item, sample_index)
        cpus = _cpus_section(path, item, sample_index)
        validate_interval_number(item.get("interval"), sample_index, path)
        keep_sample = sample_is_selected(sample_index, bounds) and (
            _sample_in_window(
                path, sample_index, item.get("timestamp"),
                item.get("timestamp_ns"), item.get("timestamp_iso"), window,
            )
        )
        collect_field_names("", summary, summary_fields)
        sample = _project_json_cpu_sample(
            path, sample_index, cpus, keep_sample, None,
            cpu_projection, cpu_ids, cpu_fields,
        )
        if not keep_sample:
            continue

        row: Dict[str, object] = {}
        summary_projection.flatten("", summary, row)
        _record_summary_sample(
            rows, summary_x, summary_samples, row, item, sample_index
        )
        samples.append(sample)
        cpu_x.append(sample_x_value(
            item.get("timestamp"), sample_index, item.get("timestamp_ns"),
            item.get("timestamp_iso")
        ))
        cpu_samples.append(sample_index)

    parse_sample_range(sample_range, total_samples)
    if not rows:
        if window is not None and total_samples > 0:
            raise SystemExit(
                f"{path} has no summary samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(
            f"{path} does not contain summary records. "
            "Use summary JSON export, for example: armstat -S -f json -o summary.json"
        )
    if not samples:
        if window is not None and total_samples > 0:
            raise SystemExit(
                f"{path} has no per-CPU samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(
            f"{path} does not contain per-CPU JSON records. "
            "Use CPU JSON export, for example: armstat --with-cpu -f json -o cpus.json"
        )
    return (
        _finish_summary_series(
            list(rows), list(summary_x), list(summary_samples),
            summary_fields
        ),
        _finish_cpu_series(
            list(samples), list(cpu_x), list(cpu_samples),
            cpu_ids, cpu_fields
        ),
    )


def load_csv_cpu_series(path: Path, sample_range: Optional[str] = None,
                        cpu_filter: Optional[Iterable[int]] = None,
                        fields: Optional[Iterable[str]] = None,
                        *, start_time: Optional[object] = None,
                        end_time: Optional[object] = None,
                        last: Optional[int] = None) -> CpuSeriesData:
    bounds = parse_sample_range(sample_range)
    window = parse_time_window(start_time, end_time)
    selected_cpus = None if cpu_filter is None else set(cpu_filter)
    projection = FieldProjection(fields)
    samples = _sample_buffer(last)
    x_values = _sample_buffer(last)
    sample_values = _sample_buffer(last)
    cpu_ids: Set[int] = set()

    with _open_csv_export(
        path, "per-CPU", {"schema_version", "interval", "CPU"},
        "armstat --with-cpu -f csv -o cpus.csv",
    ) as (reader, fieldnames):
        is_mixed_scope = "Scope" in fieldnames
        metric_columns = csv_metric_columns(
            fieldnames, is_mixed_scope, "cpu", projection
        )
        available_fields = {
            canonical for _key, canonical in csv_metric_columns(
                fieldnames, is_mixed_scope, "cpu", FieldProjection(None)
            )
        }
        collector = _CsvCpuSampleCollector(
            path, bounds, window, selected_cpus,
            samples, x_values, sample_values,
        )
        for item in reader:
            collector.process_row(
                item, reader.line_num, is_mixed_scope, metric_columns
            )
        collector.flush()

    sample_index = collector.sample_index
    parse_sample_range(sample_range, sample_index)
    if not samples:
        if window is not None and sample_index > 0:
            raise SystemExit(
                f"{path} has no per-CPU samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(f"{path} does not contain per-CPU rows.")

    return _finish_cpu_series(
        list(samples), list(x_values), list(sample_values),
        available_fields=available_fields
    )


def load_csv_combined(path: Path, sample_range: Optional[str] = None,
                      *, start_time: Optional[object] = None,
                      end_time: Optional[object] = None,
                      last: Optional[int] = None
                      ) -> Tuple[SeriesData, CpuSeriesData]:
    """Load summary and CPU sections from one mixed CSV pass."""
    bounds = parse_sample_range(sample_range)
    window = parse_time_window(start_time, end_time)
    summary_projection = FieldProjection(None)
    cpu_projection = FieldProjection(None)
    rows = _sample_buffer(last)
    summary_x = _sample_buffer(last)
    summary_samples = _sample_buffer(last)
    samples = _sample_buffer(last)
    cpu_x = _sample_buffer(last)
    cpu_samples = _sample_buffer(last)

    with _open_csv_export(
        path, "combined",
        {"schema_version", "interval", "Scope", "CPU"},
        "armstat -f csv -o export.csv",
    ) as (reader, fieldnames):
        is_mixed_scope = "Scope" in fieldnames and "CPU" in fieldnames
        summary_columns = csv_metric_columns(
            fieldnames, is_mixed_scope, "summary", summary_projection
        )
        cpu_columns = csv_metric_columns(
            fieldnames, is_mixed_scope, "cpu", cpu_projection
        )
        summary_fields = {
            canonical for _key, canonical in csv_metric_columns(
                fieldnames, is_mixed_scope, "summary", FieldProjection(None)
            )
        }
        cpu_fields = {
            canonical for _key, canonical in csv_metric_columns(
                fieldnames, is_mixed_scope, "cpu", FieldProjection(None)
            )
        }
        collector = _CsvCpuSampleCollector(
            path, bounds, window, None,
            samples, cpu_x, cpu_samples,
        )
        summary_index = 0
        for item in reader:
            validate_csv_row_shape(item, path, reader.line_num)
            if item.get("Scope") == "SUM":
                summary_index += 1
                validate_interval_number(
                    item.get("interval"), summary_index, path
                )
                validate_schema_version(item.get("schema_version"), path)
                if not sample_is_selected(summary_index, bounds):
                    continue
                if not _sample_in_window(
                    path, summary_index, item.get("timestamp"),
                    item.get("timestamp_ns"), item.get("timestamp_iso"),
                    window,
                ):
                    continue
                row = {
                    canonical: item[key]
                    for key, canonical in summary_columns
                }
                _record_summary_sample(
                    rows, summary_x, summary_samples, row, item,
                    summary_index,
                )
            elif item.get("Scope") == "CPU":
                collector.process_row(
                    item, reader.line_num, is_mixed_scope, cpu_columns
                )
        collector.flush()

    parse_sample_range(sample_range, summary_index)
    parse_sample_range(sample_range, collector.sample_index)
    if not rows:
        if window is not None and summary_index > 0:
            raise SystemExit(
                f"{path} has no summary samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(f"{path} does not contain summary rows.")
    if not samples:
        if window is not None and collector.sample_index > 0:
            raise SystemExit(
                f"{path} has no per-CPU samples in the requested time window "
                "(--start-time/--end-time)."
            )
        raise SystemExit(f"{path} does not contain per-CPU rows.")
    return (
        _finish_summary_series(
            list(rows), list(summary_x), list(summary_samples),
            summary_fields
        ),
        _finish_cpu_series(
            list(samples), list(cpu_x), list(cpu_samples),
            available_fields=cpu_fields
        ),
    )


def load_cpu_series(path: Path, sample_range: Optional[str] = None,
                    cpu_filter: Optional[Iterable[int]] = None,
                    fields: Optional[Iterable[str]] = None,
                    *, start_time: Optional[object] = None,
                    end_time: Optional[object] = None,
                    recover_tail: bool = False,
                    last: Optional[int] = None) -> CpuSeriesData:
    return _dispatch_export(
        path,
        "CPU",
        recover_tail,
        lambda ndjson, recover: load_json_cpu_series(
            path, sample_range, cpu_filter, fields,
            start_time=start_time, end_time=end_time,
            ndjson=ndjson, recover_tail=recover, last=last,
        ),
        lambda: load_csv_cpu_series(
            path, sample_range, cpu_filter, fields,
            start_time=start_time, end_time=end_time, last=last,
        ),
    )


def load_combined_series(path: Path, sample_range: Optional[str] = None,
                         *, start_time: Optional[object] = None,
                         end_time: Optional[object] = None,
                         recover_tail: bool = False,
                         last: Optional[int] = None
                         ) -> Tuple[SeriesData, CpuSeriesData]:
    """Load both scopes from one export, sharing a JSON/NDJSON parse."""
    return _dispatch_export(
        path,
        "combined",
        recover_tail,
        lambda ndjson, recover: load_json_combined(
            path, sample_range,
            start_time=start_time, end_time=end_time,
            ndjson=ndjson, recover_tail=recover, last=last,
        ),
        lambda: load_csv_combined(
            path, sample_range,
            start_time=start_time, end_time=end_time, last=last,
        ),
    )
