#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Generate a static, self-contained HTML report from armstat exports.

The report combines summary and per-CPU overview charts, statistics tables,
metadata, warnings, and provenance.  It reads saved JSON/NDJSON/CSV exports or
an evidence bundle directory; it does not sample live data or start a server.
"""

from __future__ import annotations

import argparse
import base64
import csv
import html
import json
import os
import shlex
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

_SCRIPT_PATH = Path(__file__).resolve()
_MODULE_DIRS = (
    _SCRIPT_PATH.parent,
    _SCRIPT_PATH.parent.parent / "share" / "armstat",
)
for _module_dir in reversed(_MODULE_DIRS):
    if _module_dir.is_dir() and str(_module_dir) not in sys.path:
        sys.path.insert(0, str(_module_dir))

import plot_cpu  # noqa: E402
import plot_sum  # noqa: E402
from armstat_loader import (  # noqa: E402
    CpuSeriesData,
    SeriesData,
    detect_export_format,
    iter_json_samples,
    load_combined_series,
)
from plot_cli import (  # noqa: E402
    add_help_alias,
    parse_plot_args,
    positive_int,
)
from plot_core import (  # noqa: E402
    POWER_FIELDS,
    SUPPORTED_SCHEMA_VERSION,
    TEMP_FIELDS,
    UNCORE_FIELDS,
    field_axis_label,
    field_display_label,
    field_unit,
    format_stat_number,
    format_stat_x,
    is_finite_number,
    series_statistics,
)


SUMMARY_TITLE = "Summary Overview"
CPU_TITLE = "CPU Overview"
CPU_TABLE_FIELDS = ("busy_percent", "freq", "ipc")
CPU_TOPOLOGY_FIELDS = ("package", "core", "node")


REPORT_CSS = """\
:root {
  color-scheme: light dark;
  --bg: #f6f7f9;
  --panel: #ffffff;
  --text: #1f2328;
  --muted: #5c6670;
  --border: #d8dee4;
  --accent: #2563eb;
  --accent-soft: #eff6ff;
  --warn: #9a6700;
  --warn-bg: #fff8c5;
  --shadow: 0 1px 2px rgba(31, 35, 40, 0.06);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --panel: #161b22;
    --text: #e6edf3;
    --muted: #8b949e;
    --border: #30363d;
    --accent: #58a6ff;
    --accent-soft: #12233d;
    --warn: #d29922;
    --warn-bg: #3b2e0a;
    --shadow: none;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
    Helvetica, Arial, sans-serif;
}
header, main, footer { max-width: 1220px; margin: 0 auto; }
header { padding: 32px 24px 8px; }
main { padding: 8px 24px 8px; }
footer { padding: 0 24px 32px; color: var(--muted); font-size: 12px; }
.eyebrow {
  margin: 0 0 6px;
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
h1 { margin: 0 0 8px; font-size: 30px; line-height: 1.2; }
h2 { margin: 0 0 14px; font-size: 20px; }
h3 {
  margin: 20px 0 8px;
  color: var(--muted);
  font-size: 12px;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.subtitle { margin: 0 0 18px; color: var(--muted); }
.meta-grid, .cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 10px;
  margin: 0 0 22px;
}
.meta-item, .card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  background: var(--panel);
  box-shadow: var(--shadow);
}
.meta-label, .card-label {
  display: block;
  color: var(--muted);
  font-size: 11px;
  letter-spacing: 0.05em;
  text-transform: uppercase;
}
.meta-value { display: block; margin-top: 2px; font-size: 14px; word-break: break-word; }
.card { background: var(--accent-soft); }
.card-value { display: block; margin: 4px 0 2px; font-size: 22px; font-weight: 700; }
.card-detail { display: block; color: var(--muted); font-size: 12px; }
.section {
  margin: 0 0 20px;
  padding: 20px;
  border: 1px solid var(--border);
  border-radius: 14px;
  background: var(--panel);
  box-shadow: var(--shadow);
}
.chart {
  display: block;
  width: 100%;
  height: auto;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: #ffffff;
}
figure { margin: 0; }
.chart-note { margin: 8px 0 0; color: var(--muted); font-size: 13px; }
.table-wrap {
  max-height: 70vh;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 10px;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
th, td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  white-space: nowrap;
}
th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--panel);
  color: var(--muted);
  font-size: 11px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
tbody tr:hover { background: var(--accent-soft); }
tbody tr:last-child td { border-bottom: 0; }
.warning-box {
  padding: 12px 14px;
  border-left: 4px solid var(--warn);
  border-radius: 8px;
  background: var(--warn-bg);
}
.warning-box ul { margin: 0; padding-left: 20px; }
.muted { color: var(--muted); }
.nav { display: flex; flex-wrap: wrap; gap: 12px; margin: 0 0 16px; font-size: 13px; }
.nav a { color: var(--accent); text-decoration: none; }
.nav a:hover { text-decoration: underline; }
.kv {
  display: grid;
  grid-template-columns: minmax(140px, 220px) 1fr;
  gap: 6px 14px;
  margin: 0;
  font-size: 13px;
}
.kv dt { color: var(--muted); }
.kv dd { margin: 0; word-break: break-word; }
code {
  padding: 1px 4px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.12);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.92em;
}
@media print {
  body { background: #ffffff; }
  .section { break-inside: avoid; box-shadow: none; }
  .table-wrap { max-height: none; overflow: visible; }
}
"""


@dataclass
class LoadedInputs:
    summary_series: Optional[SeriesData] = None
    cpu_series: Optional[CpuSeriesData] = None
    manifest: Optional[Dict[str, object]] = None
    probe: Optional[Dict[str, object]] = None
    version_text: Optional[str] = None
    bundle_dir: Optional[Path] = None
    warnings: List[str] = field(default_factory=list)
    sources: List[Tuple[str, Path]] = field(default_factory=list)


@dataclass
class ReportSection:
    html: str
    cards: List[Tuple[str, str, str]]
    warnings: List[str]


def _escape(value: object) -> str:
    if value is None:
        return "—"
    return html.escape(str(value), quote=True)


def _format_number(value: object) -> str:
    return format_stat_number(value)


def _format_x(value: object) -> str:
    return format_stat_x(value)


def _field_label(field: str) -> str:
    return field_axis_label([field], raw_labels=False)


def _table_html(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    head = "".join(f"<th>{_escape(header)}</th>" for header in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{_escape(cell)}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return (
        '<div class="table-wrap"><table>'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody>"
        "</table></div>"
    )


def _kv_html(items: Sequence[Tuple[str, object]]) -> str:
    rows = "".join(
        f"<dt>{_escape(label)}</dt><dd>{_escape(value)}</dd>"
        for label, value in items
        if value is not None and value != ""
    )
    if not rows:
        return '<p class="muted">No metadata available.</p>'
    return f'<dl class="kv">{rows}</dl>'


def _cards_html(cards: Sequence[Tuple[str, str, str]]) -> str:
    if not cards:
        return ""
    items = "".join(
        '<div class="card">'
        f'<span class="card-label">{_escape(label)}</span>'
        f'<span class="card-value">{_escape(value)}</span>'
        f'<span class="card-detail">{_escape(detail)}</span>'
        "</div>"
        for label, value, detail in cards
    )
    return f'<div class="cards">{items}</div>'


def _meta_html(items: Sequence[Tuple[str, object]]) -> str:
    cells = "".join(
        '<div class="meta-item">'
        f'<span class="meta-label">{_escape(label)}</span>'
        f'<span class="meta-value">{_escape(value)}</span>'
        "</div>"
        for label, value in items
        if value is not None and value != ""
    )
    return f'<div class="meta-grid">{cells}</div>'


def _svg_data_uri(render) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        output_path = Path(tmpdir) / "chart.svg"
        render(output_path)
        payload = output_path.read_bytes()
    return "data:image/svg+xml;base64," + base64.b64encode(payload).decode("ascii")


def _figure_html(data_uri: str, alt: str) -> str:
    return (
        f'<figure><img class="chart" src="{data_uri}" '
        f'alt="{_escape(alt)}"></figure>'
    )


def _load_json_file(path: Path, kind: str) -> Dict[str, object]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, UnicodeError) as exc:
        raise SystemExit(f"Could not read {kind} '{path}': {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(
            f"{kind.capitalize()} '{path}' is not valid JSON: {exc}"
        ) from exc
    except RecursionError as exc:
        raise SystemExit(
            f"{kind.capitalize()} '{path}' is too deeply nested to parse."
        ) from exc
    if not isinstance(payload, dict):
        raise SystemExit(f"{kind.capitalize()} '{path}' must be a JSON object.")
    return payload


def _missing_scope(message: str, kind: str) -> bool:
    """Match only whole-export scope errors, not per-sample structure errors."""
    if kind == "summary":
        needles = (
            "does not contain summary records",
            "does not contain summary rows",
        )
    else:
        needles = (
            "does not contain per-CPU JSON records",
            "does not contain per-CPU rows",
        )
    return any(needle in message for needle in needles)


def _load_summary(path: Path, args) -> Optional[SeriesData]:
    try:
        series = plot_sum.load_summary_series(
            path,
            args.sample_range,
            start_time=args.start_time,
            end_time=args.end_time,
            recover_tail=args.recover_tail,
            last=args.last,
        )
    except SystemExit as exc:
        if _missing_scope(str(exc), "summary"):
            return None
        raise
    return series


def _load_cpu(path: Path, args) -> Optional[CpuSeriesData]:
    try:
        series = plot_cpu.load_cpu_series(
            path,
            args.sample_range,
            start_time=args.start_time,
            end_time=args.end_time,
            recover_tail=args.recover_tail,
            last=args.last,
        )
    except SystemExit as exc:
        if _missing_scope(str(exc), "cpu"):
            return None
        raise
    return series


def _load_combined(path: Path, args
                   ) -> Tuple[SeriesData, CpuSeriesData]:
    summary, cpu = load_combined_series(
        path,
        args.sample_range,
        start_time=args.start_time,
        end_time=args.end_time,
        recover_tail=args.recover_tail,
        last=args.last,
    )
    return summary, cpu


def _detect_scope(path: Path) -> Tuple[bool, bool]:
    try:
        export_format = detect_export_format(path)
    except SystemExit:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise SystemExit(f"Could not read {path}: {exc}") from exc
    if export_format == "csv":
        try:
            with path.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                header = reader.fieldnames or []
        except (OSError, UnicodeError, csv.Error) as exc:
            raise SystemExit(f"Could not read {path}: {exc}") from exc
        cpu_present = "CPU" in header
        summary_present = "Scope" in header or not cpu_present
        return summary_present, cpu_present

    summary_present = False
    cpu_present = False
    found = False
    try:
        if export_format == "ndjson":
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise SystemExit(
                            f"{path}: invalid NDJSON record: {exc}"
                        ) from exc
                    found = True
                    if not isinstance(item, dict):
                        raise SystemExit(
                            f"{path} sample is not a JSON object."
                        )
                    summary_present = summary_present or isinstance(
                        item.get("summary"), dict
                    )
                    cpu_present = cpu_present or isinstance(
                        item.get("cpus"), list
                    )
                    if summary_present and cpu_present:
                        break
        else:
            for item in iter_json_samples(path):
                found = True
                if not isinstance(item, dict):
                    raise SystemExit(
                        f"{path} sample is not a JSON object."
                    )
                summary_present = summary_present or isinstance(
                    item.get("summary"), dict
                )
                cpu_present = cpu_present or isinstance(
                    item.get("cpus"), list
                )
                if summary_present and cpu_present:
                    break
    except SystemExit:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, csv.Error,
            RecursionError) as exc:
        raise SystemExit(f"Could not read {path}: {exc}") from exc
    if not found:
        raise SystemExit(f"{path} contains no samples.")
    return summary_present, cpu_present


_BUNDLE_CAPTURE_SUFFIXES = (".json", ".ndjson", ".csv")


def _bundle_capture_candidate(bundle: Path, name: str) -> Optional[Path]:
    """Resolve a manifest capture name while keeping it inside the bundle."""
    if Path(name).is_absolute():
        raise SystemExit(
            f"{bundle / 'manifest.json'} capture.file must be relative to "
            "the bundle directory."
        )
    try:
        root = bundle.resolve()
        candidate = (bundle / name).resolve()
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"Invalid bundle capture path {name!r}: {exc}"
        ) from exc
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise SystemExit(
            f"{bundle / 'manifest.json'} capture.file escapes the bundle "
            f"directory: {name!r}."
        ) from exc
    if not candidate.exists():
        return None
    if not candidate.is_file():
        raise SystemExit(
            f"Bundle capture path is not a regular file: {name!r}."
        )
    if candidate.suffix.lower() not in _BUNDLE_CAPTURE_SUFFIXES:
        raise SystemExit(
            f"Bundle capture path must be JSON, NDJSON, or CSV: {name!r}."
        )
    return candidate


def _load_bundle(
    bundle: Path,
) -> Tuple[Path, Optional[Dict[str, object]], Optional[Dict[str, object]],
           Optional[str], List[str]]:
    warnings: List[str] = []
    manifest: Optional[Dict[str, object]] = None
    manifest_path = bundle / "manifest.json"
    if manifest_path.exists():
        manifest = _load_json_file(manifest_path, "bundle manifest")
        manifest_version = manifest.get("manifest_schema_version")
        if manifest_version is not None and manifest_version != 1:
            raise SystemExit(
                f"{manifest_path} uses unsupported manifest_schema_version="
                f"{manifest_version!r}."
            )
        status = manifest.get("status")
        if status not in (None, "ok"):
            warnings.append(
                f"Bundle status is {status!r} "
                f"(exit code {manifest.get('exit_code')})."
            )
        capture = manifest.get("capture")
        if isinstance(capture, dict):
            if capture.get("format") == "text" or capture.get("file") == "capture.txt":
                raise SystemExit(
                    f"{bundle} contains a text capture; armstat-plot report requires "
                    "JSON, NDJSON, or CSV."
                )
            if capture.get("complete") is False:
                warnings.append("Bundle capture is marked incomplete.")
            interrupted = capture.get("interrupted_by")
            if interrupted:
                warnings.append(f"Bundle capture was interrupted by {interrupted}.")

    capture_path: Optional[Path] = None
    if manifest is not None:
        capture = manifest.get("capture")
        name = capture.get("file") if isinstance(capture, dict) else None
        if isinstance(name, str) and name:
            capture_path = _bundle_capture_candidate(bundle, name)
    if capture_path is None:
        for name in ("capture.json", "capture.ndjson", "capture.csv"):
            candidate = bundle / name
            if candidate.exists():
                if not candidate.is_file():
                    raise SystemExit(
                        f"Bundle capture path is not a regular file: {name!r}."
                    )
                capture_path = candidate
                break
    if capture_path is None:
        if (bundle / "capture.txt").exists():
            raise SystemExit(
                f"{bundle} contains only a text capture; armstat-plot report requires "
                "JSON, NDJSON, or CSV."
            )
        raise SystemExit(
            f"{bundle} does not contain manifest.json or a capture.json, "
            "capture.ndjson, or capture.csv file."
        )
    if manifest is None:
        warnings.append("Bundle has no manifest.json; metadata is limited.")

    probe: Optional[Dict[str, object]] = None
    probe_path = bundle / "probe.json"
    if probe_path.exists():
        probe = _load_json_file(probe_path, "probe")

    version_text: Optional[str] = None
    version_path = bundle / "version.txt"
    if version_path.exists():
        try:
            version_text = version_path.read_text(
                encoding="utf-8", errors="replace"
            ).strip()
        except OSError:
            version_text = None
    return capture_path, manifest, probe, version_text, warnings


def _validate_probe_payload(probe: Dict[str, object], source: Path) -> None:
    version = probe.get("probe_schema_version")
    if version is not None and version != 2:
        raise SystemExit(
            f"{source} uses unsupported probe_schema_version={version!r}; "
            "this report expects probe schema 2."
        )


def _load_inputs(args) -> LoadedInputs:
    loaded = LoadedInputs()
    input_paths = [Path(value) for value in args.inputs]
    directories = [path for path in input_paths if path.is_dir()]
    if directories:
        if len(input_paths) != 1:
            raise SystemExit(
                "A bundle directory must be the only INPUT; pass export files "
                "instead of combining a bundle with other inputs."
            )
        bundle = directories[0]
        loaded.bundle_dir = bundle
        capture_path, manifest, probe, version_text, warnings = _load_bundle(
            bundle
        )
        loaded.manifest = manifest
        loaded.probe = probe
        loaded.version_text = version_text
        loaded.warnings.extend(warnings)
        loaded.sources.append(("bundle", bundle))
        loaded.sources.append(("capture", capture_path))
        for scope, name in (
            ("manifest", "manifest.json"),
            ("bundle probe", "probe.json"),
            ("bundle version", "version.txt"),
        ):
            sidecar = bundle / name
            if sidecar.is_file():
                loaded.sources.append((scope, sidecar))
        if loaded.probe is not None:
            _validate_probe_payload(loaded.probe, bundle / "probe.json")
        summary_present, cpu_present = _detect_scope(capture_path)
        if summary_present and cpu_present:
            loaded.summary_series, loaded.cpu_series = _load_combined(
                capture_path, args
            )
            loaded.sources.append(("summary", capture_path))
            loaded.sources.append(("CPU", capture_path))
        elif summary_present:
            loaded.summary_series = _load_summary(capture_path, args)
        elif cpu_present:
            loaded.cpu_series = _load_cpu(capture_path, args)
    else:
        for path in input_paths:
            if not path.exists():
                raise SystemExit(f"Input not found: {path}")
            summary_present, cpu_present = _detect_scope(path)
            if not summary_present and not cpu_present:
                raise SystemExit(
                    f"{path} does not contain summary or CPU data."
                )
            if summary_present and cpu_present:
                if (loaded.summary_series is not None or
                        loaded.cpu_series is not None):
                    raise SystemExit(
                        "armstat-plot report currently supports one summary "
                        "export and one CPU export; comparison reports "
                        "are not supported yet."
                    )
                loaded.summary_series, loaded.cpu_series = _load_combined(
                    path, args
                )
                loaded.sources.append(("summary", path))
                loaded.sources.append(("CPU", path))
            elif summary_present:
                series = _load_summary(path, args)
                if series is not None:
                    if loaded.summary_series is not None:
                        raise SystemExit(
                            "armstat-plot report currently supports one summary "
                            "export and one CPU export; comparison reports "
                            "are not supported yet."
                        )
                    loaded.summary_series = series
                    loaded.sources.append(("summary", path))
            elif cpu_present:
                series = _load_cpu(path, args)
                if series is not None:
                    if loaded.cpu_series is not None:
                        raise SystemExit(
                            "armstat-plot report currently supports one summary "
                            "export and one CPU export; comparison reports "
                            "are not supported yet."
                        )
                    loaded.cpu_series = series
                    loaded.sources.append(("CPU", path))

    if args.probe_json:
        probe_path = Path(args.probe_json)
        if not probe_path.exists():
            raise SystemExit(f"Probe JSON not found: {probe_path}")
        loaded.probe = _load_json_file(probe_path, "probe")
        _validate_probe_payload(loaded.probe, probe_path)
        loaded.sources.append(("probe", probe_path))

    if loaded.summary_series is None and loaded.cpu_series is None:
        raise SystemExit(
            "No summary or CPU data was found in the selected input(s)."
        )
    if args.cpu and loaded.cpu_series is None:
        raise SystemExit(
            "-c/--cpu selection requires a CPU export in the report inputs."
        )
    return loaded


def _series_window(series: object) -> str:
    x_values = getattr(series, "x_values", [])
    if not x_values:
        return "n/a"
    first, last = x_values[0], x_values[-1]
    if isinstance(first, datetime):
        if first == last:
            return _format_x(first)
        return f"{_format_x(first)} .. {_format_x(last)}"
    if first == last:
        return f"sample {_format_x(first)}"
    return f"sample {_format_x(first)} .. {_format_x(last)}"


def _samples_text(loaded: LoadedInputs) -> str:
    parts: List[str] = []
    if loaded.summary_series is not None:
        parts.append(f"summary {len(loaded.summary_series.x_values)}")
    if loaded.cpu_series is not None:
        parts.append(f"CPU {len(loaded.cpu_series.x_values)}")
    return " · ".join(parts) if parts else "n/a"


def _inputs_text(loaded: LoadedInputs) -> str:
    if loaded.bundle_dir is not None:
        name = loaded.bundle_dir.resolve().name or "."
        return f"bundle {name}/"
    grouped: List[str] = []
    seen: List[Path] = []
    for path in [path for _scope, path in loaded.sources]:
        if path in seen or path.is_dir():
            continue
        seen.append(path)
        scopes = [
            scope for scope, source in loaded.sources
            if source == path and scope in ("summary", "CPU")
        ]
        if not scopes:
            continue
        grouped.append(f"{path.name} ({'/'.join(scopes)})")
    return ", ".join(grouped) if grouped else "n/a"


def _window_text(loaded: LoadedInputs) -> str:
    if loaded.summary_series is not None and loaded.cpu_series is not None:
        summary_window = _series_window(loaded.summary_series)
        cpu_window = _series_window(loaded.cpu_series)
        if summary_window == cpu_window:
            return summary_window
        return f"summary: {summary_window}; CPU: {cpu_window}"
    if loaded.summary_series is not None:
        return _series_window(loaded.summary_series)
    if loaded.cpu_series is not None:
        return _series_window(loaded.cpu_series)
    return "n/a"


def _armstat_version(loaded: LoadedInputs) -> str:
    if loaded.manifest is not None:
        version = loaded.manifest.get("armstat_version")
        if version:
            return str(version)
    if loaded.probe is not None:
        version = loaded.probe.get("armstat_version")
        if version:
            return str(version)
    if loaded.version_text:
        first_line = loaded.version_text.splitlines()[0].strip()
        if first_line:
            return first_line
    return "n/a"


def _schema_version(loaded: LoadedInputs) -> str:
    if loaded.manifest is not None and isinstance(
        loaded.manifest.get("capture"), dict
    ):
        version = loaded.manifest["capture"].get("schema_version")
        if version is not None:
            return str(version)
    return str(SUPPORTED_SCHEMA_VERSION)


def _cpu_topology_text(probe: Optional[Dict[str, object]]) -> str:
    if not probe or not isinstance(probe.get("cpu"), dict):
        return ""
    cpu = probe["cpu"]
    parts: List[str] = []
    if cpu.get("sockets") is not None:
        parts.append(f"{cpu['sockets']} socket(s)")
    if cpu.get("cores_per_socket") is not None:
        parts.append(f"{cpu['cores_per_socket']} core(s)/socket")
    if cpu.get("cpus_per_core") is not None:
        parts.append(f"{cpu['cpus_per_core']} CPU(s)/core")
    if cpu.get("numa_nodes") is not None:
        parts.append(f"{cpu['numa_nodes']} NUMA node(s)")
    return " · ".join(parts)


def _cpu_inventory_text(probe: Optional[Dict[str, object]]) -> str:
    if not probe or not isinstance(probe.get("cpu"), dict):
        return ""
    cpu = probe["cpu"]
    parts: List[str] = []
    if cpu.get("online") is not None:
        parts.append(f"{cpu['online']} online")
    if cpu.get("tracked") is not None:
        parts.append(f"{cpu['tracked']} tracked")
    selected = cpu.get("selected")
    if isinstance(selected, list):
        parts.append(f"{len(selected)} selected")
    return " · ".join(parts)


def _summary_cards(
    series: SeriesData,
    fields: Sequence[str],
    stats: Dict[str, Dict[str, object]],
) -> List[Tuple[str, str, str]]:
    cards: List[Tuple[str, str, str]] = []
    if "freq" in stats:
        value = stats["freq"]
        cards.append((
            _field_label("freq"),
            _format_number(value["avg"]),
            f"max {_format_number(value['max'])}",
        ))
    uncore_fields = [
        field for field in fields if field in UNCORE_FIELDS
    ]
    if uncore_fields:
        uncore_values = [
            value
            for field in uncore_fields
            for value in plot_sum.extract_series(series.rows, field)
            if is_finite_number(value)
        ]
        if uncore_values:
            unit = field_unit(uncore_fields[0])
            label = "Uncore" + (
                f" ({unit})" if unit and unit != "%" else ""
            )
            cards.append((
                label,
                _format_number(sum(uncore_values) / len(uncore_values)),
                f"max {_format_number(max(uncore_values))} · "
                f"{len(uncore_fields)} UID(s)",
            ))
    for field in fields:
        if field not in POWER_FIELDS:
            continue
        value = stats[field]
        cards.append((
            _field_label(field),
            _format_number(value["avg"]),
            f"max {_format_number(value['max'])}",
        ))
    temp_fields = [field for field in fields if field in TEMP_FIELDS]
    if temp_fields:
        max_values = [
            stats[field]["max"] for field in temp_fields
            if is_finite_number(stats[field]["max"])
        ]
        if max_values:
            unit = field_unit(temp_fields[0])
            label = "Temp" + (
                f" ({unit})" if unit and unit != "%" else ""
            )
            cards.append((
                label,
                _format_number(max(max_values)),
                f"max across {len(temp_fields)} sensor(s)",
            ))
    if "ipc" in stats:
        value = stats["ipc"]
        cards.append((
            _field_label("ipc"),
            _format_number(value["avg"]),
            f"max {_format_number(value['max'])}",
        ))
    if "busy_percent" in stats:
        value = stats["busy_percent"]
        cards.append((
            _field_label("busy_percent"),
            _format_number(value["avg"]),
            f"max {_format_number(value['max'])}",
        ))
    return cards


def _summary_table(
    fields: Sequence[str],
    stats: Dict[str, Dict[str, object]],
) -> str:
    rows: List[List[object]] = []
    for field in fields:
        value = stats[field]
        rows.append([
            _field_label(field),
            value["count"],
            _format_number(value["min"]),
            _format_number(value["avg"]),
            _format_number(value["max"]),
            _format_number(value["p95"]),
            _format_x(value["peak_x"]),
            _format_number(value["peak_value"]),
        ])
    return _table_html(
        ("Field", "Samples", "Min", "Avg", "Max", "P95",
         "Peak time", "Peak value"),
        rows,
    )


def _build_summary_section(
    series: SeriesData,
    smooth: int,
) -> ReportSection:
    panels, skipped = plot_sum.build_summary_overview(series)
    warnings: List[str] = []
    if skipped:
        warnings.append(
            "Summary overview skipped unavailable field(s): "
            + ", ".join(skipped) + "."
        )
    fields: List[str] = []
    for panel in panels:
        for field in panel:
            if field not in fields:
                fields.append(field)
    stats = {
        field: series_statistics(
            series.x_values, plot_sum.extract_series(series.rows, field)
        )
        for field in fields
    }
    data_uri = _svg_data_uri(
        lambda output_path: plot_sum.plot_summary_panels(
            series, panels, output_path, SUMMARY_TITLE, smooth
        )
    )
    distribution_uri = _svg_data_uri(
        lambda output_path: plot_sum.plot_summary_box_panels(
            series, panels, output_path,
            f"{SUMMARY_TITLE} — distributions",
        )
    )
    html_text = (
        '<section class="section" id="summary">'
        "<h2>Summary overview</h2>"
        + _cards_html(_summary_cards(series, fields, stats))
        + _figure_html(data_uri, "Summary overview chart")
        + "<h3>Distributions</h3>"
        + _figure_html(distribution_uri, "Summary distributions chart")
        + '<p class="chart-note">Box plots show the median, interquartile '
        "range, and 1.5×IQR whiskers for each overview field over the "
        "selected samples; dots are outliers.</p>"
        + "<h3>Statistics</h3>"
        + _summary_table(fields, stats)
        + "</section>"
    )
    return ReportSection(
        html=html_text,
        cards=_summary_cards(series, fields, stats),
        warnings=warnings,
    )


def _cpu_field_stats(
    series: CpuSeriesData,
    cpu_ids: Sequence[int],
    fields: Sequence[str],
) -> Dict[int, Dict[str, Dict[str, object]]]:
    result: Dict[int, Dict[str, Dict[str, object]]] = {}
    for cpu_id in cpu_ids:
        per_field: Dict[str, Dict[str, object]] = {}
        for field in fields:
            per_field[field] = series_statistics(
                series.x_values,
                plot_cpu.extract_series(series.samples, cpu_id, field),
            )
        result[cpu_id] = per_field
    return result


def _cpu_topology_values(
    series: CpuSeriesData,
    cpu_ids: Sequence[int],
) -> Tuple[List[str], Dict[int, Dict[str, str]]]:
    fields = [
        field for field in CPU_TOPOLOGY_FIELDS
        if any(
            plot_cpu.get_cpu_group_value(series, cpu_id, field) is not None
            for cpu_id in cpu_ids
        )
    ]
    values: Dict[int, Dict[str, str]] = {}
    for cpu_id in cpu_ids:
        values[cpu_id] = {
            field: (
                "—" if plot_cpu.get_cpu_group_value(
                    series, cpu_id, field
                ) is None
                else _format_x(plot_cpu.get_cpu_group_value(
                    series, cpu_id, field
                ))
            )
            for field in fields
        }
    return fields, values


def _cpu_cards(
    series: CpuSeriesData,
    cpu_ids: Sequence[int],
    table_fields: Sequence[str],
    primary_field: str,
    stats_by_cpu: Dict[int, Dict[str, Dict[str, object]]],
    *,
    metric_cpu_ids: Optional[Sequence[int]] = None,
) -> List[Tuple[str, str, str]]:
    metric_ids = list(cpu_ids if metric_cpu_ids is None else metric_cpu_ids)
    cards: List[Tuple[str, str, str]] = [
        (
            "CPUs",
            str(len(cpu_ids)),
            f"of {len(series.cpu_ids)} exported",
        )
    ]
    top_cpu = max(
        cpu_ids,
        key=lambda cpu_id: (
            stats_by_cpu[cpu_id][primary_field]["max"],
            stats_by_cpu[cpu_id][primary_field]["avg"],
            -cpu_id,
        ),
    )
    top_stats = stats_by_cpu[top_cpu][primary_field]
    cards.append((
        f"Top {field_display_label(primary_field)}",
        f"CPU {top_cpu}",
        f"max {_format_number(top_stats['max'])} · "
        f"avg {_format_number(top_stats['avg'])}",
    ))
    for field in table_fields:
        if field == primary_field:
            continue
        finite_values = [
            value
            for cpu_id in metric_ids
            for value in plot_cpu.extract_series(
                series.samples, cpu_id, field
            )
            if is_finite_number(value)
        ]
        if not finite_values:
            continue
        cards.append((
            f"{_field_label(field)} avg",
            _format_number(sum(finite_values) / len(finite_values)),
            f"max {_format_number(max(finite_values))}",
        ))
    return cards


def _cpu_table(
    series: CpuSeriesData,
    cpu_ids: Sequence[int],
    table_fields: Sequence[str],
    primary_field: str,
    stats_by_cpu: Dict[int, Dict[str, Dict[str, object]]],
) -> str:
    topology_fields, topology_values = _cpu_topology_values(series, cpu_ids)
    headers: List[str] = ["CPU"]
    headers.extend(
        field_display_label(field) for field in topology_fields
    )
    for field in table_fields:
        label = field_display_label(field)
        if field == "freq":
            label += " (MHz)"
        headers.extend((f"{label} avg", f"{label} max"))
    if "busy_percent" in table_fields:
        headers.append("Peak Busy% time")

    ordered = sorted(
        cpu_ids,
        key=lambda cpu_id: (
            -stats_by_cpu[cpu_id][primary_field]["max"]
            if is_finite_number(stats_by_cpu[cpu_id][primary_field]["max"])
            else float("inf"),
            -stats_by_cpu[cpu_id][primary_field]["avg"]
            if is_finite_number(stats_by_cpu[cpu_id][primary_field]["avg"])
            else float("inf"),
            cpu_id,
        ),
    )
    rows: List[List[object]] = []
    for cpu_id in ordered:
        row: List[object] = [f"CPU {cpu_id}"]
        row.extend(
            topology_values[cpu_id][field] for field in topology_fields
        )
        for field in table_fields:
            value = stats_by_cpu[cpu_id][field]
            row.extend((
                _format_number(value["avg"]),
                _format_number(value["max"]),
            ))
        if "busy_percent" in table_fields:
            row.append(_format_x(
                stats_by_cpu[cpu_id]["busy_percent"]["peak_x"]
            ))
        rows.append(row)
    return _table_html(headers, rows)


def _cpu_units_note(chart_fields: Sequence[str],
                    table_fields: Sequence[str]) -> str:
    shown = set(chart_fields) | set(table_fields)
    parts: List[str] = []
    if "freq" in shown:
        parts.append("Freq in MHz")
    if "ipc" in shown:
        parts.append("IPC in instructions/cycle")
    if not parts:
        return ""
    return f'<p class="chart-note">{_escape("; ".join(parts) + ".")}</p>'


def _build_cpu_section(
    series: CpuSeriesData,
    cpu_filter: Optional[str],
    smooth: int,
) -> ReportSection:
    warnings: List[str] = []
    selected_cpu_ids = plot_cpu.select_cpu_ids(series, cpu_filter)
    fields, skipped = plot_cpu.build_cpu_overview(series, selected_cpu_ids)
    if skipped:
        warnings.append(
            "CPU overview skipped unavailable field(s): "
            + ", ".join(skipped) + "."
        )
    primary_field = plot_cpu.choose_cpu_overview_primary(
        series, selected_cpu_ids, fields
    )
    data_cpu_ids, skipped_cpu_ids = plot_cpu.filter_cpu_ids_with_data(
        series, selected_cpu_ids, primary_field
    )
    if skipped_cpu_ids:
        warnings.append(
            f"Skipping CPUs with no numeric '{primary_field}' data: "
            + ", ".join(f"CPU {cpu_id}" for cpu_id in skipped_cpu_ids)
            + "."
        )
    if not data_cpu_ids:
        raise SystemExit(
            f"No CPU has numeric data for the CPU overview "
            f"(primary field '{primary_field}')."
        )

    chart_cpu_ids = list(data_cpu_ids)
    top_note = ""
    if (
        cpu_filter is None
        and len(data_cpu_ids) > plot_cpu.DEFAULT_CPU_PLOT_LIMIT
    ):
        chart_cpu_ids = plot_cpu.apply_top_selection(
            series,
            data_cpu_ids,
            primary_field,
            plot_cpu.DEFAULT_CPU_PLOT_LIMIT,
            "max",
        )
        top_note = (
            f" (top {len(chart_cpu_ids)} of {len(data_cpu_ids)} CPUs "
            f"by max {field_display_label(primary_field)})"
        )
    chart_fields = [
        field for field in fields
        if plot_cpu.entity_has_field_data(series, chart_cpu_ids, field)
    ]
    dropped_chart_fields = [
        field for field in fields if field not in chart_fields
    ]
    if dropped_chart_fields:
        warnings.append(
            "CPU chart skipped field(s) with no numeric data for the chart "
            "CPUs: "
            + ", ".join(field_display_label(field)
                        for field in dropped_chart_fields)
            + "."
        )
    if not chart_fields:
        raise SystemExit(
            "No CPU overview field has numeric data for the chart CPUs."
        )
    chart_title = f"{CPU_TITLE}{top_note}"
    data_uri = _svg_data_uri(
        lambda output_path: plot_cpu.plot_cpu_series(
            series,
            chart_cpu_ids,
            chart_fields[0],
            chart_fields[1] if len(chart_fields) > 1 else None,
            output_path,
            chart_title,
            smooth,
            extra_fields=chart_fields[2:],
        )
    )
    heatmap_uri = _svg_data_uri(
        lambda output_path: plot_cpu.plot_cpu_heatmap(
            series, data_cpu_ids, {}, None, primary_field, output_path,
            f"CPU heatmap — {field_display_label(primary_field)}",
        )
    )

    table_fields = [
        field for field in CPU_TABLE_FIELDS
        if field in fields and plot_cpu.entity_has_field_data(
            series, data_cpu_ids, field
        )
    ]
    stats_by_cpu = _cpu_field_stats(
        series, data_cpu_ids, table_fields
    )
    cards = _cpu_cards(
        series, data_cpu_ids, table_fields, primary_field, stats_by_cpu,
        metric_cpu_ids=chart_cpu_ids,
    )
    if cpu_filter is not None:
        note = (
            f"Charts and table use the {len(data_cpu_ids)} selected CPU(s)"
            + (
                f"; {len(series.cpu_ids)} CPUs are in the export."
                if len(data_cpu_ids) != len(series.cpu_ids) else "."
            )
        )
    elif top_note:
        note = (
            f"The line chart shows the top {len(chart_cpu_ids)} of "
            f"{len(data_cpu_ids)} CPUs by max "
            f"{field_display_label(primary_field)}; the heatmap and table "
            f"list all {len(data_cpu_ids)} CPUs with data for that field."
        )
    else:
        note = (
            f"Charts and table use {len(data_cpu_ids)} CPU(s)."
        )
    heatmap_note = (
        f"Heatmap shows {len(data_cpu_ids)} CPU(s) with data for "
        f"{field_display_label(primary_field)}; time buckets are averaged "
        "for display."
    )
    html_text = (
        '<section class="section" id="cpu">'
        "<h2>CPU overview</h2>"
        + _cards_html(cards)
        + _figure_html(data_uri, "CPU overview chart")
        + f'<p class="chart-note">{_escape(note)}</p>'
        + "<h3>CPU heatmap</h3>"
        + _figure_html(heatmap_uri, "CPU heatmap")
        + f'<p class="chart-note">{_escape(heatmap_note)}</p>'
        + "<h3>Per-CPU statistics</h3>"
        + _cpu_table(
            series, data_cpu_ids, table_fields, primary_field, stats_by_cpu
        )
        + _cpu_units_note(chart_fields, table_fields)
        + "</section>"
    )
    return ReportSection(html=html_text, cards=cards, warnings=warnings)


def _probe_items(probe: Dict[str, object]) -> List[Tuple[str, object]]:
    items: List[Tuple[str, object]] = []
    for label, key in (
        ("Hostname", "hostname"),
        ("Architecture", "arch"),
        ("Kernel", "kernel_release"),
        ("CPU model", "cpu_model"),
        ("CPU implementer", "cpu_implementer"),
        ("CPU part", "cpu_part"),
        ("MIDR", "midr"),
        ("armstat version", "armstat_version"),
        ("euid", "euid"),
        ("perf_event_paranoid", "perf_event_paranoid"),
    ):
        value = probe.get(key)
        if value is not None:
            items.append((label, value))
    cpu = probe.get("cpu")
    if isinstance(cpu, dict):
        for label, key in (
            ("CPU online", "online"),
            ("CPU tracked", "tracked"),
            ("CPU selected", "selected"),
            ("Sockets", "sockets"),
            ("Cores/socket", "cores_per_socket"),
            ("CPUs/core", "cpus_per_core"),
            ("NUMA nodes", "numa_nodes"),
        ):
            value = cpu.get(key)
            if value is not None:
                if key == "selected" and isinstance(value, list):
                    value = len(value)
                items.append((label, value))
    idle = probe.get("idle")
    if isinstance(idle, dict):
        for label, key in (
            ("Idle backend", "backend"),
            ("Idle states", "states"),
        ):
            value = idle.get(key)
            if value is not None:
                items.append((label, value))
        names = idle.get("names")
        if isinstance(names, list) and names:
            items.append((
                "Idle state names", ", ".join(str(name) for name in names)
            ))
    cpufreq = probe.get("cpufreq")
    if isinstance(cpufreq, dict):
        if cpufreq.get("available") is not None:
            items.append(("cpufreq available", cpufreq.get("available")))
        if cpufreq.get("driver"):
            items.append(("cpufreq driver", cpufreq.get("driver")))
    busy_source = probe.get("busy_source")
    if isinstance(busy_source, dict):
        for label, key in (
            ("Busy source requested", "requested"),
            ("Busy source effective", "effective"),
        ):
            value = busy_source.get(key)
            if value is not None:
                items.append((label, value))
    if probe.get("nohz_full_cpus") is not None:
        items.append(("nohz_full CPUs", probe.get("nohz_full_cpus")))
    uncore = probe.get("uncore_frequency")
    if isinstance(uncore, dict):
        for label, key in (
            ("Uncore supported", "supported"),
            ("Uncore candidates", "candidate_count"),
            ("Uncore device", "device"),
            ("Uncore MHz", "mhz"),
        ):
            value = uncore.get(key)
            if value is not None:
                items.append((label, value))
        devices = uncore.get("devices")
        if isinstance(devices, list) and devices:
            parts = []
            for device in devices:
                if not isinstance(device, dict):
                    continue
                uid = device.get("uid")
                name = device.get("device")
                mhz = device.get("mhz")
                if uid is None or name is None:
                    continue
                parts.append(
                    f"{uid}:{name}"
                    + (f" ({mhz} MHz)" if mhz is not None else "")
                )
            if parts:
                items.append(("Uncore devices", ", ".join(parts)))
    power = probe.get("package_power")
    if isinstance(power, dict):
        for label, key in (
            ("Power available", "available"),
            ("Power candidates", "candidate_count"),
            ("Power mW", "mw"),
            ("Power source", "source"),
        ):
            value = power.get(key)
            if value is not None:
                items.append((label, value))
        meters = power.get("meters")
        if isinstance(meters, list) and meters:
            parts = []
            for meter in meters:
                if not isinstance(meter, dict):
                    continue
                index = meter.get("index")
                label = meter.get("label")
                mw = meter.get("mw")
                if index is None or label is None:
                    continue
                parts.append(
                    f"{index}:{label}"
                    + (f" ({mw} mW)" if mw is not None else "")
                )
            if parts:
                items.append(("Power meters", ", ".join(parts)))
    temperature = probe.get("temperature")
    if isinstance(temperature, dict):
        for label, key in (
            ("Temperature policy", "policy"),
            ("Temperature sensors", "sensor_count"),
            ("Per-core power", "per_core_power"),
        ):
            value = temperature.get(key)
            if value is not None:
                items.append((label, value))
        sensors = temperature.get("sensors")
        if isinstance(sensors, list) and sensors:
            parts = []
            for sensor in sensors:
                if not isinstance(sensor, dict):
                    continue
                slot = sensor.get("slot")
                label = sensor.get("label")
                if slot is None or label is None:
                    continue
                parts.append(f"{slot}:{label}")
            if parts:
                items.append(("Temperature labels", ", ".join(parts)))
    pmu = probe.get("pmu")
    if isinstance(pmu, dict):
        for label, key in (
            ("PMU no-perf", "no_perf"),
            ("PMU cycles", "cycles"),
        ):
            value = pmu.get(key)
            if value is not None:
                items.append((label, value))
    return items


def _manifest_items(manifest: Dict[str, object]) -> List[Tuple[str, object]]:
    items: List[Tuple[str, object]] = []
    for label, key in (
        ("armstat version", "armstat_version"),
        ("Mode", "mode"),
        ("Status", "status"),
        ("Exit code", "exit_code"),
        ("Created (UTC)", "created_at_utc"),
        ("Diagnostics", "diagnostics"),
    ):
        value = manifest.get(key)
        if value is not None:
            items.append((label, value))
    command = manifest.get("command")
    if isinstance(command, list) and command:
        try:
            command_text = shlex.join(str(part) for part in command)
        except (TypeError, ValueError):
            command_text = " ".join(str(part) for part in command)
        items.append(("Command", command_text))
    capture = manifest.get("capture")
    if isinstance(capture, dict):
        for label, key in (
            ("Capture file", "file"),
            ("Capture format", "format"),
            ("Capture schema", "schema_version"),
            ("Requested intervals", "requested_intervals"),
            ("Emitted intervals", "emitted_intervals"),
            ("Complete", "complete"),
            ("Interrupted by", "interrupted_by"),
        ):
            value = capture.get(key)
            if value is not None:
                items.append((label, value))
    version_file = manifest.get("version_file")
    if version_file:
        items.append(("Version file", version_file))
    return items


def _provenance_html(loaded: LoadedInputs, args) -> str:
    source_rows = [
        (
            scope,
            path.name if scope != "bundle"
            else f"{path.resolve().name or '.'}/",
        )
        for scope, path in loaded.sources
    ]
    applied: List[Tuple[str, object]] = [
        ("Sample range", args.sample_range or "—"),
        ("Start time", args.start_time or "—"),
        ("End time", args.end_time or "—"),
        ("Last samples", args.last if args.last is not None else "—"),
        ("CPU selection", args.cpu or "—"),
        ("Smoothing", args.smooth),
        ("Recover tail", "yes" if args.recover_tail else "no"),
        ("Probe JSON", args.probe_json or "—"),
        ("Title override", args.title or "—"),
    ]
    parts: List[str] = [
        '<section class="section" id="provenance">',
        "<h2>Provenance</h2>",
        "<h3>Sources</h3>",
        _table_html(("Scope", "File"), source_rows),
        "<h3>Applied options</h3>",
        _kv_html(applied),
    ]
    if loaded.manifest is not None:
        parts.append("<h3>Bundle manifest</h3>")
        parts.append(_kv_html(_manifest_items(loaded.manifest)))
    if loaded.probe is not None:
        parts.append("<h3>Probe</h3>")
        parts.append(_kv_html(_probe_items(loaded.probe)))
    if loaded.version_text:
        parts.append("<h3>Version report</h3>")
        parts.append(
            '<div class="table-wrap"><pre style="margin:0;padding:12px;">'
            f"{_escape(loaded.version_text)}</pre></div>"
        )
    parts.append("</section>")
    return "".join(parts)


def _build_report_html(loaded: LoadedInputs, args) -> str:
    title = args.title or "armstat-plot report"
    section_warnings: List[str] = []
    summary_section: Optional[ReportSection] = None
    cpu_section: Optional[ReportSection] = None
    if loaded.summary_series is not None:
        try:
            summary_section = _build_summary_section(
                loaded.summary_series, args.smooth
            )
        except SystemExit as exc:
            message = str(exc)
            if "does not contain any numeric data for the summary overview" \
                    not in message:
                raise
            section_warnings.append(
                "Summary section skipped: the export has no numeric data "
                "for the default summary overview fields (Freq/Uncore, "
                "Power, Temp, IPC, Busy%)."
            )
    if loaded.cpu_series is not None:
        try:
            cpu_section = _build_cpu_section(
                loaded.cpu_series, args.cpu, args.smooth
            )
        except SystemExit as exc:
            message = str(exc)
            if "does not contain any numeric data for the CPU overview" \
                    not in message:
                raise
            section_warnings.append(
                "CPU section skipped: the export has no numeric data for "
                "the default CPU overview fields (Freq, Busy%, IPC)."
            )
    if summary_section is None and cpu_section is None:
        raise SystemExit(
            "The report has no numeric data for its default overview "
            "fields. Summary needs one of Freq/Uncore, Power, Temp, IPC, "
            "or Busy%; CPU needs one of Freq, Busy%, or IPC. Use an export "
            "containing those fields; report has no field-selection option."
        )
    warnings = list(loaded.warnings) + section_warnings
    for section in (summary_section, cpu_section):
        if section is not None:
            warnings.extend(section.warnings)
    if args.recover_tail:
        warnings.append(
            "--recover-tail was requested; a truncated final NDJSON record "
            "may have been discarded."
        )

    meta: List[Tuple[str, object]] = [
        ("Inputs", _inputs_text(loaded)),
        ("Window", _window_text(loaded)),
        ("Samples", _samples_text(loaded)),
        ("Schema", _schema_version(loaded)),
        ("Armstat version", _armstat_version(loaded)),
    ]
    if loaded.probe is not None:
        for label, key in (
            ("Host", "hostname"),
            ("CPU model", "cpu_model"),
            ("Kernel", "kernel_release"),
        ):
            value = loaded.probe.get(key)
            if value:
                meta.append((label, value))
        topology = _cpu_topology_text(loaded.probe)
        if topology:
            meta.append(("Topology", topology))
        inventory = _cpu_inventory_text(loaded.probe)
        if inventory:
            meta.append(("CPU inventory", inventory))
    elif loaded.cpu_series is not None:
        meta.append((
            "CPUs", f"{len(loaded.cpu_series.cpu_ids)} exported"
        ))

    nav_parts: List[str] = []
    if summary_section is not None:
        nav_parts.append('<a href="#summary">Summary</a>')
    if cpu_section is not None:
        nav_parts.append('<a href="#cpu">CPU</a>')
    if warnings:
        nav_parts.append('<a href="#warnings">Warnings</a>')
    nav_parts.append('<a href="#provenance">Provenance</a>')

    body_parts: List[str] = []
    if summary_section is not None:
        body_parts.append(summary_section.html)
    if cpu_section is not None:
        body_parts.append(cpu_section.html)
    if warnings:
        items = "".join(
            f"<li>{_escape(warning)}</li>" for warning in warnings
        )
        body_parts.append(
            '<section class="section" id="warnings">'
            "<h2>Warnings</h2>"
            f'<div class="warning-box"><ul>{items}</ul></div>'
            "</section>"
        )
    body_parts.append(_provenance_html(loaded, args))

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_escape(title)}</title>\n"
        f"<style>\n{REPORT_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<header>\n"
        '<p class="eyebrow">armstat-plot report</p>\n'
        f"<h1>{_escape(title)}</h1>\n"
        f'<p class="subtitle">{_escape(_inputs_text(loaded))} · '
        f"{_escape(_window_text(loaded))}</p>\n"
        + _meta_html(meta)
        + "</header>\n"
        "<main>\n"
        + f'<nav class="nav">{" ".join(nav_parts)}</nav>\n'
        + "\n".join(body_parts)
        + "\n</main>\n"
        "<footer>\n"
        f"Generated by armstat-plot report at {_escape(generated_at)}. "
        "This report is static and self-contained: charts are embedded SVG "
        "and no external scripts, stylesheets, or network resources are used. "
        "Charts are downsampled for display; tables use all selected samples. "
        "Unavailable fields and skipped entities are listed under Warnings.\n"
        "</footer>\n"
        "</body>\n"
        "</html>\n"
    )


def _default_output_path(args, loaded: LoadedInputs) -> Path:
    if loaded.bundle_dir is not None:
        resolved = loaded.bundle_dir.resolve()
        return resolved.parent / f"{resolved.name or 'bundle'}__report.html"
    first = Path(args.inputs[0])
    stem = first.stem or "armstat-plot-report"
    return first.parent / f"{stem}__report.html"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Generate a static, self-contained HTML report from saved armstat "
            "exports or an evidence bundle. No server or network resources "
            "are used."
        ),
        epilog=(
            "Common tasks:\n"
            "  armstat -S -f json -o summary.json -i 1 -n 60\n"
            "  armstat --with-cpu -f json -o cpus.json -i 1 -n 60\n"
            "  armstat-plot report summary.json cpus.json -o report.html\n"
            "  armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300\n"
            "  armstat-plot report evidence/ -o report.html\n"
            "  armstat --probe -f json -o probe.json\n"
            "  armstat-plot report summary.json --probe-json probe.json -o report.html\n"
            "\n"
            "Inputs:\n"
            "  INPUT may be a summary export, a CPU export, a combined export\n"
            "  containing both, or one evidence bundle directory. One summary\n"
            "  and one CPU export may be passed together. Comparison reports\n"
            "  are not supported yet.\n"
            "\n"
            "Report contents:\n"
            "  Header metadata, key metric cards, Summary Overview chart and\n"
            "  distributions box plots, and statistics (including available\n"
            "  uncore UID fields, power fields, and temperature slots), CPU\n"
            "  Overview chart, CPU heatmap, and per-CPU table, warnings, and\n"
            "  provenance. CPU charts\n"
            "  show the top 8 CPUs by max of the primary\n"
            "  overview field when no -c/--cpu selection is given and more than\n"
            "  8 CPUs are available; the table lists all selected CPUs. A\n"
            "  summary or CPU section without any default overview field is\n"
            "  skipped with a warning.\n"
            "\n"
            "Option conventions:\n"
            "  Long options ignore case and treat '-' and '_' as equivalent.\n"
            "  -o/--out/--output writes the report; -c/--cpu selects CPUs like\n"
            "  armstat -c; -? prints help.\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "inputs", nargs="+", metavar="INPUT",
        help="Summary/CPU export file(s) or one evidence bundle directory.",
    )
    parser.add_argument(
        "-o", "--out", "--output", dest="output", metavar="FILE",
        help="Output HTML path (default: <input>__report.html)",
    )
    parser.add_argument("--title", help="Custom report title")
    parser.add_argument(
        "-c", "--cpu", dest="cpu", metavar="CPU",
        help=(
            "Select CPUs for the CPU section like armstat -c: IDs/ranges "
            "such as 0,1,4-7 or 0..3, or standalone core/package."
        ),
    )
    parser.add_argument(
        "--last", type=positive_int, metavar="N",
        help="Keep only the last N samples after sample-range/time-window filtering",
    )
    parser.add_argument(
        "--sample-range", metavar="START:END",
        help="One-based sample range to report, for example 10:100",
    )
    parser.add_argument(
        "--start-time", metavar="TIME",
        help="Closed window start as ISO 8601 or Unix seconds",
    )
    parser.add_argument(
        "--end-time", metavar="TIME",
        help="Closed window end as ISO 8601 or Unix seconds",
    )
    parser.add_argument(
        "--smooth", type=positive_int, default=1, metavar="N",
        help="Rolling-average window for charts in samples. Default: 1",
    )
    parser.add_argument(
        "--probe-json", metavar="FILE",
        help="Optional armstat --probe JSON for host/CPU metadata",
    )
    parser.add_argument(
        "--recover-tail", action="store_true",
        help="Discard one truncated final NDJSON record before reporting",
    )
    add_help_alias(parser)
    return parse_plot_args(parser)


def _report_source_paths(loaded: LoadedInputs, args) -> List[Path]:
    paths = [Path(value) for value in args.inputs]
    paths.extend(path for _scope, path in loaded.sources)
    if loaded.bundle_dir is not None:
        for name in ("manifest.json", "probe.json", "version.txt",
                     "fields.json"):
            candidate = loaded.bundle_dir / name
            if candidate.exists():
                paths.append(candidate)
    if args.probe_json:
        paths.append(Path(args.probe_json))
    return paths


def _validate_report_output(output_path: Path, loaded: LoadedInputs,
                            args) -> None:
    try:
        resolved_output = output_path.resolve()
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"Invalid report output path '{output_path}': {exc}"
        ) from exc
    if output_path.is_dir():
        raise SystemExit(
            f"Report output path is a directory: '{output_path}'."
        )
    for source in _report_source_paths(loaded, args):
        try:
            resolved_source = source.resolve()
        except (OSError, ValueError):
            continue
        if resolved_output == resolved_source:
            raise SystemExit(
                f"Refusing to overwrite report input/source '{source}' "
                "with the HTML report; choose a different -o path."
            )
    if loaded.bundle_dir is not None:
        for name in (
            "manifest.json", "probe.json", "version.txt", "fields.json",
            "capture.json", "capture.ndjson", "capture.csv",
        ):
            reserved = (loaded.bundle_dir / name).resolve()
            if resolved_output == reserved:
                raise SystemExit(
                    f"Refusing to write the report over bundle metadata "
                    f"path '{loaded.bundle_dir / name}'."
                )


def _write_report_atomic(output_path: Path, text: str) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        output_mode = stat.S_IMODE(output_path.stat().st_mode)
    except FileNotFoundError:
        current_umask = os.umask(0)
        os.umask(current_umask)
        output_mode = 0o666 & ~current_umask

    temporary_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            delete=False,
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(text)
        os.chmod(temporary_name, output_mode)
        os.replace(temporary_name, output_path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass


def main() -> int:
    args = parse_args()
    loaded = _load_inputs(args)
    report = _build_report_html(loaded, args)
    output_path = (
        Path(args.output)
        if args.output
        else _default_output_path(args, loaded)
    )
    if output_path.suffix == "":
        output_path = output_path.with_suffix(".html")
    _validate_report_output(output_path, loaded, args)
    try:
        _write_report_atomic(output_path, report)
    except OSError as exc:
        raise SystemExit(f"Could not write report '{output_path}': {exc}") from exc
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
