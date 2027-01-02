#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Unified entry point for armstat plotting and HTML reports.

Subcommands:
    summary    Plot summary exports.
    cpu        Plot per-CPU exports.
    report     Build a static, self-contained HTML report.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve()
_MODULE_DIRS = (
    _SCRIPT_PATH.parent,
    _SCRIPT_PATH.parent.parent / "share" / "armstat",
)
for _module_dir in reversed(_MODULE_DIRS):
    if _module_dir.is_dir() and str(_module_dir) not in sys.path:
        sys.path.insert(0, str(_module_dir))


HELP = """\
Usage: armstat-plot <command> [options] [INPUT...]

Commands:
  summary    Plot summary exports (armstat -S ...)
  cpu        Plot per-CPU exports (armstat --with-cpu ...)
  report     Build a static, self-contained HTML report from exports or an
             evidence bundle

Run 'armstat-plot <command> --help' for command-specific options.

Common tasks:
  armstat -S -f json -o summary.json -i 1 -n 60
  armstat-plot summary summary.json
  armstat-plot summary summary.json --preset throttle
  armstat-plot summary summary.json --preset temp --chart box

  armstat --with-cpu -f json -o cpus.json -i 1 -n 60
  armstat-plot cpu cpus.json
  armstat-plot cpu cpus.json --preset hotspot
  armstat-plot cpu cpus.json --preset busy --chart heatmap

  armstat-plot report summary.json cpus.json -o report.html
  armstat-plot report summary.json -o report.html
  armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
  armstat-plot report evidence/ -o report.html
"""


def _load_command(command: str):
    if command == "summary":
        import plot_sum

        return plot_sum
    if command == "cpu":
        import plot_cpu

        return plot_cpu
    if command == "report":
        import plot_report

        return plot_report
    raise SystemExit(
        f"Unknown command '{command}'. Use one of: summary, cpu, report. "
        "Run 'armstat-plot --help' for usage."
    )


def main(argv=None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] in ("-h", "--help", "-?"):
        print(HELP, end="")
        return 0
    command = arguments[0].lower()
    module = _load_command(command)
    sys.argv = [f"armstat-plot {command}", *arguments[1:]]
    return module.main()


if __name__ == "__main__":
    raise SystemExit(main())
