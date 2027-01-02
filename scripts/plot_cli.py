# SPDX-License-Identifier: GPL-2.0
"""Command-line argument, label, and output-path helpers for armstat plots."""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set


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


def casefold_choice(value: str) -> str:
    """Accept choice values case-insensitively, like armstat group names."""
    return value.strip().lower()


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


def add_help_alias(parser: argparse.ArgumentParser) -> None:
    """Accept -? as a help alias, as the armstat CLI does."""
    parser.add_argument("-?", action="help", help=argparse.SUPPRESS)


def normalize_plot_argv(argv: Sequence[str],
                        parser: argparse.ArgumentParser) -> List[str]:
    """Mirror armstat CLI long-option spelling: case and '-'/'_' ignored."""
    option_map: Dict[str, str] = {}
    for action in parser._actions:
        for option in action.option_strings:
            if option.startswith("--") and len(option) > 2:
                key = option[2:].lower().replace("_", "-")
                option_map.setdefault(key, option)

    normalized: List[str] = []
    passthrough = False
    for token in argv:
        if passthrough:
            normalized.append(token)
            continue
        if token == "--":
            passthrough = True
            normalized.append(token)
            continue
        if token.startswith("--") and len(token) > 2:
            name, separator, value = token[2:].partition("=")
            canonical = option_map.get(name.lower().replace("_", "-"))
            if canonical is not None:
                token = canonical + (
                    f"{separator}{value}" if separator else ""
                )
        normalized.append(token)
    return normalized


def parse_plot_args(parser: argparse.ArgumentParser,
                    argv: Optional[Sequence[str]] = None
                    ) -> argparse.Namespace:
    """Parse plot arguments with armstat-compatible long-option spelling."""
    arguments = sys.argv[1:] if argv is None else list(argv)
    return parser.parse_args(normalize_plot_argv(arguments, parser))


def add_label_and_recovery_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--label", action="append", metavar="LABEL",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--recover-tail", action="store_true",
        help="Discard one truncated final NDJSON record without a newline; report it on stderr",
    )
    parser.add_argument(
        "--align", choices=("elapsed", "wall"), default="elapsed",
        type=casefold_choice,
        help=argparse.SUPPRESS,
    )


def add_preset_argument(parser: argparse.ArgumentParser,
                        names: Sequence[str],
                        choices_text: str,
                        *,
                        value_type: Optional[Callable[[str], str]] = None) -> None:
    parser.add_argument(
        "--preset", choices=names, type=value_type,
        help=f"Convenience preset: {choices_text}. Do not combine with "
             "--y/--y1..--y10.",
    )


def requested_y_fields(args) -> List[str]:
    """Return explicitly requested panel fields in y1..y10 order."""
    fields: List[str] = []
    for name in (
        "y", "y2", "y3", "y4", "y5",
        "y6", "y7", "y8", "y9", "y10",
    ):
        value = getattr(args, name, None)
        if value:
            fields.append(value)
    return fields


def add_metric_output_arguments(parser: argparse.ArgumentParser,
                                field_kind: str) -> None:
    parser.add_argument(
        "--y", "--y1", dest="y", metavar="FIELD",
        help=(f"First {field_kind} field / first panel (alias: --y1). "
              "Up to ten panels are supported with --y2..--y10."),
    )
    parser.add_argument(
        "--y2", metavar="Y2",
        help=f"Second {field_kind} field / second panel",
    )
    parser.add_argument(
        "--y3", metavar="Y3",
        help=f"Third {field_kind} field / third panel",
    )
    parser.add_argument(
        "--y4", metavar="Y4",
        help=f"Fourth {field_kind} field / fourth panel",
    )
    parser.add_argument(
        "--y5", metavar="Y5",
        help=f"Fifth {field_kind} field / fifth panel",
    )
    parser.add_argument(
        "--y6", metavar="Y6",
        help=f"Sixth {field_kind} field / sixth panel",
    )
    parser.add_argument(
        "--y7", metavar="Y7",
        help=f"Seventh {field_kind} field / seventh panel",
    )
    parser.add_argument(
        "--y8", metavar="Y8",
        help=f"Eighth {field_kind} field / eighth panel",
    )
    parser.add_argument(
        "--y9", metavar="Y9",
        help=f"Ninth {field_kind} field / ninth panel",
    )
    parser.add_argument(
        "--y10", metavar="Y10",
        help=f"Tenth {field_kind} field / tenth panel",
    )
    parser.add_argument(
        "-o", "--out", "--output", dest="output",
        help="Output image path",
    )
    parser.add_argument("--output-dir", help="Directory for auto-generated output files")
    parser.add_argument("-f", "--format", choices=("png", "svg", "pdf"),
                        type=casefold_choice, default="png",
                        help="Output image format used for auto-generated files or suffix-less -o paths")
    parser.add_argument(
        "--raw-labels", action="store_true",
        help=argparse.SUPPRESS,
    )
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
    parser.add_argument(
        "--last", type=positive_int, metavar="N",
        help=("Keep only the last N samples after --sample-range and "
              "time-window filtering"),
    )
    parser.add_argument("--smooth", type=int, default=1,
                        help="Rolling-average window in samples. Default: 1 (disabled).")
    parser.add_argument(
        "--stats", action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("-l", "--list", "--list-fields", dest="list_fields",
                        action="store_true",
                        help=f"List numeric {field_kind} fields available in the single input and exit")


def add_chart_argument(parser: argparse.ArgumentParser,
                       choices: Sequence[str],
                       description: str) -> None:
    parser.add_argument(
        "--chart", choices=tuple(choices), type=casefold_choice,
        default="line",
        help=f"Chart type: {description}. Default: line.",
    )


def validate_common_plot_options(args) -> None:
    if args.preset and requested_y_fields(args):
        raise SystemExit(
            "Do not combine --preset with --y/--y1..--y10."
        )
    if args.output and args.output_dir:
        raise SystemExit(
            "Do not combine -o/--out/--output with --output-dir."
        )
    if args.smooth <= 0:
        raise SystemExit("--smooth must be a positive integer.")
    chart = getattr(args, "chart", "line")
    if chart != "line" and args.smooth != 1:
        raise SystemExit(
            f"--smooth is only supported with --chart line "
            f"(got --chart {chart})."
        )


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
