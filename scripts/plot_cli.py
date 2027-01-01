# SPDX-License-Identifier: GPL-2.0
"""Command-line argument, label, and output-path helpers for armstat plots."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Set


def sanitize_filename_component(value: str, fallback: str = "input") -> str:
    """Keep generated plot names readable and safe on all supported hosts."""
    cleaned = re.sub(r"[^A-Za-z0-9._+\-]+", "_", value.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("._")
    return cleaned or fallback


def comparison_label_component(labels: Sequence[str]) -> str:
    """Join input labels for a comparison filename without collisions."""
    components: List[str] = []
    used: Set[str] = set()
    for index, label in enumerate(labels, start=1):
        base = sanitize_filename_component(label, f"input{index}")
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate)
        components.append(candidate)
    return "__vs__".join(components)


def disambiguate_labels(labels: Sequence[str]) -> List[str]:
    """Number duplicate labels while leaving already-unique labels alone."""
    counts = Counter(labels)
    used: Set[str] = {
        label for label, count in counts.items() if count == 1
    }
    result: List[str] = []
    for label in labels:
        if counts[label] == 1:
            result.append(label)
            continue
        suffix = 1
        candidate = f"{label} ({suffix})"
        while candidate in used:
            suffix += 1
            candidate = f"{label} ({suffix})"
        used.add(candidate)
        result.append(candidate)
    return result


def resolve_input_labels(input_paths: Sequence[Path],
                         requested: Optional[Sequence[str]]) -> List[str]:
    """Resolve one display label per input, defaulting to the file stem."""
    if not input_paths:
        raise ValueError("At least one input path is required.")
    if requested is not None:
        if len(requested) != len(input_paths):
            raise SystemExit(
                f"Got {len(requested)} --label value(s) for "
                f"{len(input_paths)} input(s). Provide exactly one --label per "
                "input, or omit --label to use input file names."
            )
        raw_labels: List[str] = []
        for value in requested:
            if not isinstance(value, str) or not value.strip():
                raise SystemExit("--label must not be empty.")
            raw_labels.append(value.strip())
    else:
        raw_labels = [
            path.stem or path.name or "input" for path in input_paths
        ]
    return disambiguate_labels(raw_labels)


def add_label_and_recovery_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--label", action="append", metavar="LABEL",
        help=("Legend label for an input; repeat once per input. Defaults to the "
              "input file stem; duplicate labels are numbered automatically."),
    )
    parser.add_argument(
        "--recover-tail", action="store_true",
        help="Discard one truncated final NDJSON record without a newline; report it on stderr",
    )


def add_preset_argument(parser: argparse.ArgumentParser,
                        names: Sequence[str],
                        choices_text: str,
                        *,
                        value_type: Optional[Callable[[str], str]] = None) -> None:
    parser.add_argument(
        "--preset", choices=names, type=value_type,
        help=f"Convenience preset: {choices_text}. Do not combine with --y/--y2.",
    )


def add_metric_output_arguments(parser: argparse.ArgumentParser,
                                field_kind: str) -> None:
    parser.add_argument("--y", help=f"Primary {field_kind} field to plot")
    parser.add_argument("--y2",
                        help=f"Optional secondary {field_kind} field for a right-side axis")
    parser.add_argument("-o", "--output", help="Output image path")
    parser.add_argument("--output-dir", help="Directory for auto-generated output files")
    parser.add_argument("--format", choices=("png", "svg", "pdf"), default="png",
                        help="Output image format used for auto-generated files or suffix-less -o paths")
    parser.add_argument("--title", help="Custom plot title")
    parser.add_argument("--sample-range",
                        help="One-based sample range START:END to plot, for example 10:100")
    parser.add_argument("--start-time", metavar="TIME",
                        help=("Closed window start as ISO 8601 (with offset or naive local time) "
                              "or Unix seconds, for example 2026-03-28T10:40:00+08:00"))
    parser.add_argument("--end-time", metavar="TIME",
                        help=("Closed window end as ISO 8601 (with offset or naive local time) "
                              "or Unix seconds. Whole-second bounds include that entire "
                              "second (an ISO date-only bound covers that whole local "
                              "calendar day); add fractional seconds for an exact instant."))
    parser.add_argument("--smooth", type=int, default=1,
                        help="Rolling-average window in samples. Default: 1 (disabled).")
    parser.add_argument("--list-fields", action="store_true",
                        help=f"List numeric {field_kind} fields available in the single input and exit")


def validate_common_plot_options(args) -> None:
    if args.preset and (args.y or args.y2):
        raise SystemExit("Do not combine --preset with --y/--y2.")
    if args.output and args.output_dir:
        raise SystemExit("Do not combine -o/--output with --output-dir.")
    if args.smooth <= 0:
        raise SystemExit("--smooth must be a positive integer.")


def positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            f"invalid positive integer value: {value!r}"
        ) from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def require_plot_field(args, presets: Sequence[str] = ()) -> None:
    if not args.y:
        preset_hint = (
            f" Available presets: {', '.join(presets)}." if presets else ""
        )
        raise SystemExit(
            "Specify at least one field with --y, use --preset, "
            f"or use --list-fields first.{preset_hint}"
        )


def resolve_output_path(args, fallback: Callable[[Optional[Path]], Path]) -> Path:
    if args.output:
        output_path = Path(args.output)
        if output_path.suffix == "":
            output_path = output_path.with_suffix(f".{args.format}")
        return output_path
    output_dir = Path(args.output_dir) if args.output_dir else None
    return fallback(output_dir)
