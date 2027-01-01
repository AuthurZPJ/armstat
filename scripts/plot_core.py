# SPDX-License-Identifier: GPL-2.0
"""Dependency-free field, numeric, and series helpers for armstat plots.

No matplotlib, argparse, or loader imports belong here: loaders import this
module for value parsing, while the CLI and rendering modules build on it.
"""

from __future__ import annotations

import math
import re
from typing import Callable, Dict, List, Optional, Protocol, Sequence, Set, Tuple


SUPPORTED_SCHEMA_VERSION = 9
SUPPORTED_SCHEMA_VERSIONS = {SUPPORTED_SCHEMA_VERSION}
DEFAULT_PLOT_POINTS = 4000

FIELD_UNITS = {
    "freq": "MHz",
    "uncore_freq": "MHz",
    "min": "MHz",
    "max": "MHz",
    "idle_percent": "%",
    "iowait_percent": "%",
    "busy_percent": "%",
    "total_busy_percent": "%",
    "any_busy_min_percent": "%",
    "any_busy_max_percent": "%",
    "power": "mW",
    "energy": "J",
    "mem_bw": "MiB/s",
    "ctx_switches": "count/interval",
    "interrupts": "count/interval",
    "soft_interrupts": "count/interval",
    "irq": "count/interval",
    "ipc": "instructions/cycle",
    "temp": "degC",
    "temp0": "degC",
    "temp1": "degC",
    "temp2": "degC",
    "temp3": "degC",
}


def flatten_dict(prefix: str, value: object, out: Dict[str, object],
                 include: Optional[Callable[[str], bool]] = None) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            name = f"{prefix}.{key}" if prefix else key
            flatten_dict(name, nested, out, include)
        return

    if include is None or include(prefix):
        out[prefix] = value


def normalize_field_name(name: str) -> str:
    return name.strip().lower()


def is_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if not isinstance(value, str):
        return False
    try:
        float(value)
        return True
    except ValueError:
        return False


def is_finite_number(value: object) -> bool:
    return is_number(value) and math.isfinite(to_float(value))


def to_float(value: object) -> float:
    if value is None or value == "":
        return math.nan
    try:
        if isinstance(value, (int, float)):
            numeric = float(value)
        else:
            numeric = float(str(value))
    except (TypeError, ValueError, OverflowError):
        return math.nan
    return numeric if math.isfinite(numeric) else math.nan


def field_unit(field: str) -> Optional[str]:
    if field in FIELD_UNITS:
        return FIELD_UNITS[field]
    if re.fullmatch(r"lpi\d+", field):
        return "%"
    if re.fullmatch(r"lpi\d+_usage", field):
        return "/s"
    if field.startswith("pmu."):
        return "count/interval"
    return None


def field_axis_label(fields: Sequence[str]) -> str:
    resolved_units = [field_unit(field) for field in fields]
    names = ", ".join(fields)
    if resolved_units and resolved_units[0] is not None and all(
        unit == resolved_units[0] for unit in resolved_units
    ):
        # Each field is already named in the legend. A long list on the
        # rotated axis can extend outside the figure, especially for idle-lpi.
        if len(names) > 48:
            return f"Value ({resolved_units[0]})"
        return f"{names} ({resolved_units[0]})"
    if not any(resolved_units):
        return names

    labels: List[str] = []
    for field, unit in zip(fields, resolved_units):
        labels.append(f"{field} ({unit})" if unit else field)
    return ", ".join(labels)


def field_list_label(field: str) -> str:
    unit = field_unit(field)
    return f"{field} [{unit}]" if unit else field


class XSeries(Protocol):
    """Series shape shared by summary and per-CPU loader containers."""

    x_values: List[object]
    x_label: str


def smooth_series(values: Sequence[float], window: int) -> List[float]:
    finite_values = [
        value if math.isfinite(value) else math.nan
        for value in values
    ]
    if window <= 1:
        return finite_values

    smoothed: List[float] = []
    total = 0.0
    correction = 0.0
    count = 0
    exact_total = None
    # A finite input can overflow a float sum. Switch once to an exact binary
    # accumulator in that exceptional case so later windows can recover;
    # rebuilding every overflowing window would reintroduce O(samples*window).
    scale = 1 << 1074

    def binary_units(value: float) -> int:
        numerator, denominator = value.as_integer_ratio()
        return numerator << (1074 - (denominator.bit_length() - 1))

    def add(delta: float) -> None:
        nonlocal total, correction
        updated = total + delta
        if abs(total) >= abs(delta):
            correction += (total - updated) + delta
        else:
            correction += (delta - updated) + total
        total = updated

    for index, value in enumerate(finite_values):
        expired = finite_values[index - window] if index >= window else math.nan
        if math.isfinite(expired):
            count -= 1
            if exact_total is None:
                add(-expired)
            else:
                exact_total -= binary_units(expired)
        if math.isfinite(value):
            count += 1
            if exact_total is None:
                add(value)
            else:
                exact_total += binary_units(value)

        if exact_total is None:
            # Rebase once per window to bound cancellation drift. The total
            # work of these disjoint window scans is linear in sample count.
            if (index + 1) % window == 0:
                total = correction = 0.0
                for entry in finite_values[index - window + 1:index + 1]:
                    if math.isfinite(entry):
                        add(entry)
            if not math.isfinite(total + correction):
                exact_total = sum(binary_units(v)
                                  for v in finite_values[max(0, index - window + 1):index + 1]
                                  if math.isfinite(v))
            elif count == 0:
                total = correction = 0.0
        if not math.isfinite(value) or not count:
            smoothed.append(math.nan)
        elif exact_total is not None:
            # Divide before converting back to float: a window sum can
            # overflow even though its average is within the finite inputs.
            smoothed.append(exact_total / (scale * count))
        else:
            smoothed.append((total + correction) / count)
    return smoothed


def downsample_series(x_values: Sequence[object], values: Sequence[float],
                      max_points: int = DEFAULT_PLOT_POINTS
                      ) -> Tuple[Sequence[object], Sequence[float]]:
    """Bound render work while keeping each bucket's extrema and gap edges.

    Ranking and smoothing use the complete selected samples. Decimation only
    changes the points sent to the renderer. Missing-data boundaries may add
    points beyond the target so an unavailable interval never becomes a line.
    """
    if len(x_values) != len(values):
        raise ValueError("Plot x/y series have different lengths.")
    if max_points < 4:
        raise ValueError("max_points must be at least 4.")
    if len(values) <= max_points:
        return x_values, values

    buckets = max_points // 4
    width = (len(values) + buckets - 1) // buckets
    selected: Set[int] = set()
    previous_finite = None
    for start in range(0, len(values), width):
        end = min(start + width, len(values))
        selected.update((start, end - 1))
        minimum = maximum = None
        for index in range(start, end):
            finite = math.isfinite(values[index])
            if previous_finite is not None and finite != previous_finite:
                selected.update((index - 1, index))
            previous_finite = finite
            if not finite:
                continue
            if minimum is None or values[index] < values[minimum]:
                minimum = index
            if maximum is None or values[index] > values[maximum]:
                maximum = index
        if minimum is not None:
            selected.update((minimum, maximum))
    indices = sorted(selected)
    return ([x_values[index] for index in indices],
            [values[index] for index in indices])
