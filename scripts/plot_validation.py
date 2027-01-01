# SPDX-License-Identifier: GPL-2.0
"""Schema, range, and comparison validation helpers for armstat plots."""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from plot_core import (
    SUPPORTED_SCHEMA_VERSIONS,
    XSeries,
    is_number,
    to_float,
)


def validate_schema_version(value: object, source: Path) -> None:
    if value in (None, ""):
        raise SystemExit(f"{source} is missing the required schema_version field.")

    if not is_number(value):
        raise SystemExit(f"{source} has a non-numeric schema_version field.")

    numeric_version = to_float(value)
    if not math.isfinite(numeric_version) or not numeric_version.is_integer():
        raise SystemExit(
            f"{source} has an invalid schema_version={value!r}; "
            "expected an integer."
        )

    version = int(numeric_version)
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise SystemExit(
            f"{source} uses schema_version={version}, "
            f"but this script supports {sorted(SUPPORTED_SCHEMA_VERSIONS)}."
        )


def parse_sample_range(expr: Optional[str], total: Optional[int] = None
                       ) -> Optional[Tuple[int, Optional[int]]]:
    """Parse a one-based range, validating against *total* when supplied."""
    if not expr:
        return None if total is not None else (1, None)

    sep = ":" if ":" in expr else "-"
    if sep not in expr:
        raise SystemExit("Use --sample-range START:END, for example 10:100.")

    start_str, end_str = expr.split(sep, 1)
    try:
        start = int(start_str) if start_str else 1
        if end_str:
            end = int(end_str)
        elif total is not None:
            end = total
        else:
            end = None
    except ValueError as exc:
        raise SystemExit(
            "Invalid --sample-range. Expected one-based START:END."
        ) from exc

    if start < 1 or (end is not None and end < start):
        raise SystemExit("Invalid --sample-range. Expected one-based START:END.")
    if total is None:
        return start, end
    if total <= 0:
        raise SystemExit("No samples available in the selected input.")
    if start > total:
        raise SystemExit(
            f"--sample-range starts at {start}, but the input contains only "
            f"{total} samples."
        )

    return start, min(end if end is not None else total, total)


def x_axis_kind(series: XSeries) -> str:
    if series.x_values and all(
        isinstance(value, datetime) for value in series.x_values
    ):
        return "time"
    return "sample"


def _comparison_source_names(sources: Optional[Sequence[Path]],
                             count: int) -> List[str]:
    if sources is None:
        return [f"input {index}" for index in range(1, count + 1)]
    if len(sources) != count:
        raise ValueError("sources must match series_list.")
    return [str(source) for source in sources]


def require_comparable_x_axes(series_list: Sequence[XSeries],
                              sources: Optional[Sequence[Path]] = None) -> str:
    """Reject overlays that mix real timestamps with sample indices."""
    if not series_list:
        raise ValueError("At least one series is required.")
    names = _comparison_source_names(sources, len(series_list))
    kinds = [x_axis_kind(series) for series in series_list]
    if len(set(kinds)) > 1:
        details = ", ".join(
            f"{name} ({kind})" for name, kind in zip(names, kinds)
        )
        raise SystemExit(
            "Cannot overlay inputs with different x-axis types: "
            f"{details}. Use inputs that all carry timestamps, or inputs that "
            "all fall back to sample indices."
        )
    return kinds[0]


def align_comparison_x_axes(
    series_list: Sequence[XSeries],
    sources: Optional[Sequence[Path]] = None,
    align: str = "elapsed",
) -> Tuple[List[List[object]], str]:
    """Return plot-ready x values aligned by elapsed time or wall clock."""
    if align not in ("elapsed", "wall"):
        raise ValueError(f"Unsupported comparison alignment '{align}'.")
    kind = require_comparable_x_axes(series_list, sources)
    if kind == "time":
        if align == "elapsed":
            aligned = []
            for series in series_list:
                origin = series.x_values[0]
                aligned.append([
                    (value - origin).total_seconds()
                    for value in series.x_values
                ])
            return aligned, "elapsed time (s)"
        target_timezone = series_list[0].x_values[0].tzinfo
        aligned = [
            [
                value.astimezone(target_timezone)
                for value in series.x_values
            ]
            for series in series_list
        ]
        return aligned, series_list[0].x_label
    if align == "elapsed":
        aligned = [
            [value - series.x_values[0] for value in series.x_values]
            for series in series_list
        ]
        return aligned, "elapsed samples"
    return [list(series.x_values) for series in series_list], series_list[0].x_label


def resolve_common_preset(
    series_list: Sequence[object],
    sources: Sequence[Path],
    preset: str,
    resolver: Callable[..., Tuple[object, object, str]],
) -> Tuple[object, object, str]:
    """Require a preset to resolve to identical fields for every input."""
    if len(series_list) != len(sources):
        raise ValueError("sources must match series_list.")
    resolved = [
        resolver(series, preset, source=source)
        for series, source in zip(series_list, sources)
    ]
    first_left, first_right, title = resolved[0]
    for source, (left, right, _title) in zip(sources[1:], resolved[1:]):
        if (left, right) != (first_left, first_right):
            raise SystemExit(
                f"The '{preset}' preset resolves to different fields across "
                f"inputs: {sources[0]} -> left {first_left}, right {first_right}; "
                f"{source} -> left {left}, right {right}. Use matching exports "
                "or explicit --y/--y2 fields."
            )
    return first_left, first_right, title
