#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0
# Smoke-test installed armstat and armstat-plot from PATH.
set -euo pipefail

for command_name in armstat armstat-plot; do
    if ! command -v "$command_name" >/dev/null 2>&1; then
        echo "Missing installed command: $command_name" >&2
        exit 1
    fi
done

echo "armstat: $(command -v armstat)"
echo "armstat-plot: $(command -v armstat-plot)"
armstat --version
armstat-plot --help >/dev/null

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

armstat --list -f json >"$work/list.json"
grep -q '"list_schema_version": 2' "$work/list.json"

cat >"$work/summary.json" <<'JSON'
[
  {"schema_version":9,"interval":1,"duration_us":1000000,"timestamp":1774665601,"timestamp_ns":1774665601000000000,"summary":{"freq":2400.0,"busy_percent":12.5,"idle_percent":87.5}},
  {"schema_version":9,"interval":2,"duration_us":1000000,"timestamp":1774665602,"timestamp_ns":1774665602000000000,"summary":{"freq":2420.0,"busy_percent":18.0,"idle_percent":82.0}},
  {"schema_version":9,"interval":3,"duration_us":1000000,"timestamp":1774665603,"timestamp_ns":1774665603000000000,"summary":{"freq":2460.0,"busy_percent":35.5,"idle_percent":64.5}},
  {"schema_version":9,"interval":4,"duration_us":1000000,"timestamp":1774665604,"timestamp_ns":1774665604000000000,"summary":{"freq":2480.0,"busy_percent":40.0,"idle_percent":60.0}},
  {"schema_version":9,"interval":5,"duration_us":1000000,"timestamp":1774665605,"timestamp_ns":1774665605000000000,"summary":{"freq":2440.0,"busy_percent":22.0,"idle_percent":78.0}},
  {"schema_version":9,"interval":6,"duration_us":1000000,"timestamp":1774665606,"timestamp_ns":1774665606000000000,"summary":{"freq":2410.0,"busy_percent":15.0,"idle_percent":85.0}}
]
JSON

armstat-plot summary "$work/summary.json" --preset busy \
    -o "$work/summary.png"
armstat-plot summary "$work/summary.json" --preset busy --chart box \
    -o "$work/summary-box.png"
armstat-plot report "$work/summary.json" --title "package smoke test" \
    -o "$work/report.html"

for artifact in summary.png summary-box.png report.html; do
    if [ ! -s "$work/$artifact" ]; then
        echo "Plot artifact missing or empty: $work/$artifact" >&2
        exit 1
    fi
done
grep -q '<title>package smoke test</title>' "$work/report.html"
grep -q 'data:image/svg+xml;base64,' "$work/report.html"

echo "installed package smoke test: PASS"
