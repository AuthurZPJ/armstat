# Project Instructions

`armstat` is a C monitor for ARM64 Linux servers, in the style of `turbostat`.
It reads sysfs/procfs/hwmon/perf interfaces through a collect → aggregate →
format pipeline. PMU usually needs root or permissive `perf_event_paranoid`.
Compile-time limits: `MAX_CPUS = 1024`, `MAX_PMU_EVENTS = 16`.

## Build and Test

| Command | Purpose |
|---|---|
| `make`, `make clean` | Build with `-O2 -Wall -Wextra`; clean artifacts |
| `make debug`, `make debug-test` | ASan/UBSan build; sanitizer tests |
| `make test` | All regression and smoke tests |
| `make analyze` | GCC/Clang path-sensitive analysis |
| `make target-test` | ARM64 Linux runtime acceptance |
| `make schemas`, `make schema-check` | Regenerate checked-in JSON Schemas / verify they match `--list -f json` |
| `make install`, `make uninstall` | Install/remove under `PREFIX` (default `/usr`), including `armstat-mcp` and `schemas/` |

Use `CROSS_COMPILE=aarch64-linux-gnu-` for cross builds and `O=/path/to/output`
for out-of-tree builds. Tests must pass; host structural/export checks do not
prove ARM telemetry behavior. Validate runtime metrics on the target hardware.

- On ARM64 Linux, run `make test` and `make target-test`; CI runs the release
  suite, analyzer, sanitizer tests, rendering, and target acceptance.
- On a non-ARM host, run host checks with an isolated build
  (`make O=/tmp/armstat-build test`). Target acceptance and NDJSON runtime are
  skipped or unavailable, rendering skips without matplotlib, and terminal
  tests need a working PTY. `make test` also runs the hermetic
  `armstat-mcp --self-test` and `generate_schemas.py --check`; real MCP
  probe/capture/bundle runs still require ARM64 Linux sources. See the
  [build and validation matrix](docs/REFERENCE.md#build-and-validation).
- Root `armstat`, compiled `tests/test_*` binaries, and `.armstat-*` are ignored
  build outputs. Build with `O=...` or run `make clean`; do not run or link
  stale binaries from the checkout.

## Change Map

Start from the owning file and its metadata table. Full file-level ownership is
in [repository layout and architecture](docs/REFERENCE.md#repository-layout-and-architecture).

| Change | Owning code | Main checks |
|---|---|---|
| Field, column group, list v2 metadata | [columns.c](src/output/columns.c) (`all_fields[]`, descriptions/availability, `common` flag, human reading order), getters in [formatter_values.c](src/output/formatter_values.c), CLI groups/metadata in [armstat_cli.c](src/app/armstat_cli.c) (`column_groups[]`, `enables_cpu_rows`, `included_in_all`, `opt_in`, list JSON/text footer and notes, `--help`) | `test_column_selection.c`, `test_runtime_smoke.c`, `test_cli_smoke.sh`, `--list -f json`, `make schema-check`, target tests |
| Declarative selection, aliases, and help | `cli_long_options[]`, `parse_cli_options()`, `resolve_column_selection()`, `validate_mode_conflicts()`, and `print_help()` in [armstat_cli.c](src/app/armstat_cli.c); section flags in [formatter_section.c](src/output/formatter_section.c) | `test_column_selection.c`, `test_cli_smoke.sh`, `test_runtime_smoke.c`, target tests; help/list/error checks |
| CPU filter keywords and ranges | `parse_cpu_filter_list()`, `set_cpu_inventory_filter()`, `resolve_cpu_filter_keyword()`, and `cpu_catalog_rebuild()` in [cpu_inventory.c](src/core/cpu_inventory.c) | `test_cpu_inventory.c`, `test_cli_smoke.sh`, target tests |
| Totl/Any busy bounds | `calculate_busy_idle_stats()` in [aggregator.c](src/core/aggregator.c); `summary_data`/getters in [formatter.h](src/output/formatter.h), [formatter_record.c](src/output/formatter_record.c), [formatter_values.c](src/output/formatter_values.c); fields in [columns.c](src/output/columns.c) (`total_busy_percent`, `any_busy_min_percent`, `any_busy_max_percent`, group `idle`, uncommon) | `test_total_and_any_busy_bounds` in `test_core_logic.c`; `test_new_uncommon_fields_in_default_live_and_all_views` in `test_runtime_smoke.c`; `test_column_selection.c`; `test_cli_smoke.sh`, target tests |
| Per-CPU IRQ | `/proc/interrupts` parser/reader in [sysstat.c](src/platform/sysstat.c) and [sysstat.h](src/platform/sysstat.h) (`sysstat_parse_interrupts_*`, `read_all_proc_interrupts_cpu_counts_checked`); snapshot fields in [collector.h](src/core/collector.h), [sample_cache.c](src/core/sample_cache.c); delta in `calculate_per_cpu_irq_stats()` in [aggregator.c](src/core/aggregator.c); `cpu_irq` field/getter in [columns.c](src/output/columns.c)/[formatter_values.c](src/output/formatter_values.c); group `sysstat`/`irq` rows in [armstat_cli.c](src/app/armstat_cli.c) | `test_sysstat_reader_rejects_invalid_arguments`, `test_per_cpu_irq_delta_and_rebaseline`, `test_sysstat_failure_is_unavailable_and_rebaselines` in `test_core_logic.c`; `test_sysstat_group_rows_and_cpu_irq` in `test_runtime_smoke.c`; `test_column_selection.c`, `test_cli_smoke.sh`, target `/proc/interrupts` tests |
| Common default view and human reading order | `field_desc.common` and `all_fields[]` order in [columns.c](src/output/columns.c); common field selection in [armstat_cli.c](src/app/armstat_cli.c); `select_common_fields()` | `test_common_default_view_matrix`, `test_parse_summary_all_selects_all_summary_fields`, `test_column_selection.c`, `test_cli_smoke.sh`, target tests, `make schema-check` |
| Group-to-row semantics and view options | `column_groups[]` (`enables_cpu_rows`, `included_in_all`, `opt_in`) and `resolve_column_selection()` in [armstat_cli.c](src/app/armstat_cli.c); `-a`/`--all`, `--with-cpu`, `-S`, `-s`, `-H`; help/list footer and notes | `test_column_selection.c`, `test_runtime_smoke.c`, `test_cli_smoke.sh`, target tests |
| Custom `-p` list and IPC | `find_pmu_baseline_events()` and `apply_default_pmu_events()` in [armstat_cli.c](src/app/armstat_cli.c); literal `cycles`+`instructions` pair computes IPC where IPC fields are selected while raw columns remain shown; `-I` supplies missing baseline; `-s pmu` raw default | `test_custom_pmu_baseline_pair_enables_ipc`, `test_custom_pmu_pair_failure_keeps_ipc_columns`, `test_runtime_smoke.c`; help/list/docs checks |
| Narrow-terminal width hint | text layout width helper and `diag_info` hint in [formatter_text.c](src/output/formatter_text.c); help narrow-terminal recipe in [armstat_cli.c](src/app/armstat_cli.c) | `test_narrow_terminal_hint_is_emitted_once_for_wide_default_view`, `test_narrow_terminal_hint_absent_for_narrow_selection`, `test_narrow_terminal_hint_uses_json_diagnostics_when_requested`, `test_narrow_terminal_hint_suppressed_without_automatic_headers` in `test_text_terminal.py`; `test_cli_smoke.sh` help assertions |
| CLI option or validation | [armstat_cli.c](src/app/armstat_cli.c): option table and normalization, parser/validators, concise errors/suggestions, help, diagnostics prescan, bundle/require-complete validation | `test_column_selection.c`, `test_cli_smoke.sh`, target tests |
| Structured diagnostics | [diagnostics.c](src/core/diagnostics.c), [diagnostics.h](src/core/diagnostics.h); result emission and mode selection in [armstat.c](src/app/armstat.c); option/prescan in [armstat_cli.c](src/app/armstat_cli.c) | `test_cli_smoke.sh`, target tests, `--diagnostics=json` examples in [schemas/README.md](schemas/README.md) |
| Evidence bundle and manifest | [evidence.c](src/app/evidence.c), [evidence.h](src/app/evidence.h); bundle orchestration and probe sidecar in [armstat.c](src/app/armstat.c); [manifest schema](schemas/armstat-manifest-v1.schema.json) | target tests, `armstat-mcp --self-test`, `make schema-check` |
| JSON Schemas and generator | [schemas/](schemas/), [schemas/README.md](schemas/README.md), [generate_schemas.py](scripts/generate_schemas.py) | `make schemas`, `make schema-check` (also part of `make test`) |
| MCP adapter | [armstat_mcp.py](scripts/armstat_mcp.py), installed as `armstat-mcp`; tool wrappers consume list/probe/capture/bundle interfaces | `python3 scripts/armstat_mcp.py --self-test` (part of `make test`); real probe/capture/bundle require ARM64 Linux |
| Probe field | [probe.h](src/app/probe.h) report struct; `probe_fields[]` and collectors in [probe.c](src/app/probe.c) | `test_probe_output.c`, [probe schema](schemas/armstat-probe-v2.schema.json), target tests |
| Export format or schema | `src/output/formatter_*`, [armstat_loader.py](scripts/armstat_loader.py), constants in [plot_core.py](scripts/plot_core.py); interval/list/probe/diagnostics/manifest schemas under [schemas/](schemas/); list `common`/order and interval property order | `test_plot_loaders.py`, `test_csv_streaming.py`, `test_ndjson_runtime.py`, `make schema-check` |
| Plot behavior | [plot_core.py](scripts/plot_core.py), [plot_validation.py](scripts/plot_validation.py), [plot_cli.py](scripts/plot_cli.py), [plot_render.py](scripts/plot_render.py); unified entry [plot.py](scripts/plot.py) (`armstat-plot summary|cpu|report`); entries [plot_sum.py](scripts/plot_sum.py)/[plot_cpu.py](scripts/plot_cpu.py)/[plot_report.py](scripts/plot_report.py); default overviews (summary `freq`/`power`/`temp`/`ipc`/`busy`, CPU `freq`/`busy`/`ipc`); base summary presets `freq`/`power`/`temp`/`busy`/`ipc`, CPU presets `freq`/`busy`/`ipc`; extensions `throttle` (summary overview fields/order) and `hotspot` (Busy%+Freq top 8 by max), comparison, `--stats`, `--raw-labels`; CPU temp is summary-only; `--y`/`--y1` plus `--y2`..`--y10` (up to 10 panels; 1–5 single-column, 6–10 5×2 grid left y1–y5/right y6–y10); any CPU plot with >8 CPUs and no `-c`/`--top`/`--group-by` auto-tops 8 (overview/hotspot max of primary field, other plots avg/`--rank-by`), title records rule; `--top` visible in main options; >24-line warning; strict `-c/--cpu` CLI-compatible ID/range/keyword grammar; CLI-style long-option spelling and `-o/--out/--output`, `-f/--format`, `-l/--list`, `-?` aliases; whole-second `--end-time` bounds; sparse markers/ranges and date-time short spans; comparison elapsed alignment (default) or wall, strict fields, max 4 inputs × 8 CPUs, inventory warning; no in-plot notes or common-fields; `armstat-plot report` static self-contained HTML report (summary/CPU exports or one bundle; inline CSS/SVG; metadata/warnings/provenance; no comparison or live dashboard) | `test_plot_loaders.py`, `test_plot_render.py`, `test_plot_report.py`, `test_plot_cli.py` |
| Startup, sampling loop, result and bundle lifecycle | [armstat.c](src/app/armstat.c): phased init helpers, `run_loop` helpers, mode/result emission, evidence-bundle orchestration | `test_runtime_smoke.c`, `test_command.c`, `test_cli_smoke.sh`, `test_target_arm64.sh` |

## Code and Documentation

- Follow existing Linux kernel C style: tabs, snake_case, SPDX source headers.
- Preserve `-Wall -Wextra` and default `-D_FORTIFY_SOURCE=2` checks.
- Keep changes focused and atomic; add new functionality tests to `tests/`.
- For behavior changes, implement the code first, then keep the full contract
  in `docs/REFERENCE.md` and `docs/REFERENCE.zh-CN.md`. Update the matching
  usage/example summary in `README.md`/`README.zh-CN.md` and the installed
  option/behavior summary in `man/armstat.8` only where behavior changed, and
  link to the reference instead of repeating full schemas or contracts. Update
  or add tests for the changed behavior.
- `list_schema_version: 2`, `diagnostic_schema_version: 1`, and evidence
  `manifest_schema_version: 1` are machine contracts alongside interval
  `schema_version: 9` and probe `probe_schema_version: 2`. Keep
  [schemas/README.md](schemas/README.md) as the schema guide; regenerate
  checked-in schemas with `make schemas` and verify with `make schema-check`
  whenever list metadata, interval fields, probe, diagnostics, or manifest
  shapes change. Do not hand-edit generated schemas. The P1 busy-bound fields
  and CPU `irq` are additive interval v9 properties, so regenerate
  `armstat-interval-v9.schema.json` without bumping `schema_version`; list v2
  stays version 2. The CLI refactor did not change interval fields but changed
  list v2 descriptions/group metadata/notes, so `armstat-list-v2.schema.json` was
  regenerated without a structural version bump. The MemBW removal regenerated
  interval v9 with `summary.mem_bw` removed (no `schema_version` bump; strict
  schemas make old exports carrying `summary.mem_bw` fail the updated schema)
  and probe v2 with `memory_bandwidth` removed (no probe schema bump; old probe
  JSON with `memory_bandwidth` fails the updated strict schema and new probe
  JSON fails older copies that require it). List v2 is structurally unchanged
  and has no `membw` group or `mem_bw` field.
- MCP tools are a local stdio front end over the same CLI contracts, not a
  second implementation of telemetry. Keep tool arguments, forced flags
  (`--diagnostics=json`, `--require-complete`, bounded `-n`), timeouts, and
  error mappings aligned with [armstat_mcp.py](scripts/armstat_mcp.py) and the
  reference; do not expose a daemon or remote transport through it.
- Extend existing documents before adding Markdown files. README covers usage
  and examples; the reference pair is the single source for architecture,
  formulas, full contracts, exports, plotting, diagnostics, bundles, MCP, and
  release validation; `schemas/README.md` documents schema validation examples
  and limits; `man/armstat.8` is the installed CLI manual. Do not copy complete
  contracts into README or man.
- Common defaults and human reading order are registry data: `field_desc.common`
  and `all_fields[]` order in [columns.c](src/output/columns.c), applied by
  `select_common_fields()` and the CLI common-view paths. Adding or reordering a
  field, or changing its `common` flag, affects `--help`, `--list` JSON
  (`common`, notes, and field order), default/`-S`/`--with-cpu`/`-s cpu`/
  `-a`/`--all`/`-s all`/`-p`/`-I`/`-P`/`-H all` behavior, interval schema
  property order, tests, and all user/maintainer documents. Keep the `--help`
  summaries, `--list` metadata, tests, generated schemas, and documents
  synchronized, and run `make schema-check` (and `make schemas` when generated
  schema output changes). The current registry has 80 fields (55 common) in 15
  column groups: package 6, summary 45 (37 common, 8 uncommon), CPU 29 (18
  common, 11 uncommon). Default, `-S`, and `--with-cpu` omit
  `total_busy_percent`, `any_busy_min_percent`, `any_busy_max_percent`, and CPU
  `irq`; `-a`/`--all`/`-s all` include all 80 fields (including busy bounds and
  CPU IRQ) plus package/CPU rows. Plot presets depend on exported fields:
  the base summary set is `freq`, `power`, `temp`, `busy`, and `ipc`; the base CPU set
  is `freq`, `busy`, and `ipc`.
  `throttle` (summary) and `hotspot` (CPU) are single-input extensions. Former
  summary `power-temp`/`idle-lpi`/`busy-bounds`/`sysstat` and CPU
  `idle`/`iowait`/`irq` presets were removed; docs give explicit `--y`/`--y2`
  recipes. CPU temperature is summary-only: plot it with
  `armstat-plot summary --preset temp`; CPU rows never carry temperature, there
  is no CPU `temp` preset, and generic CPU `temp` fields never resolve. CPU LPI
  states remain explicit (`--y lpi0`...`lpi7`); no multi-state CPU LPI preset or
  package-scope plotting was added. Prefer `--with-cpu` in CPU plot examples and
  keep deterministic examples within 8 CPUs or groups (`--top 8` or `-c 0-3`);
  any CPU plot with more than 8 CPUs and no `-c`/`--top`/`--group-by`
  auto-selects the top 8 (overview/hotspot by max of the primary field, other
  plots by avg or `--rank-by`), while explicit selections and groups above 8
  are allowed.
- Uncore frequency is four summary-only common UID fields `uncore00`–`uncore03`
  (`Uncore00`–`Uncore03`, JSON/CSV keys `uncore00`–`uncore03`, MHz, current
  point samples): `HISI04F1:00`–`:03` by ACPI UID, with legacy keyword-matched
  devfreq devices (`uncore`/`interconnect`/`fabric`/`noc`/`cci`/`ccn`/`cmn`)
  filling remaining UID slots in sorted name order, at most four UID fields.
  Further matching devices (including `HISI04F1` UIDs above 03) are
  `--probe` candidates only. `freq` includes all UID fields and still implies
  CPU rows; the summary-only `uncore` group (aliases `uncore`, `uncore_freq`)
  selects all four without CPU rows; `-s uncore00` selects one; `-H uncore`
  hides only the UID fields; `-H freq` hides `Freq` and the UID fields;
  `uncore_freq` is not a field ID. Probe `uncore_frequency` adds up to four
  `devices[]` entries `{uid, device, mhz}` in ascending UID order (two-digit `uid`,
  nullable `mhz`; text keys `uncore_device_<i>_uid/_device/_mhz` where `i` is
  the array index, not the UID) while retaining `supported`, first available
  UID (lowest UID) `device`/`mhz`, `candidate_count`, and `candidates`; probe schema stays 2
  (additive). `ARMSTAT_REQUIRE_UNCORE` requires at least one readable UID
  frequency (probe `supported` true, `devices` non-empty, and at least one
  device `mhz` positive). Keep
  field/group/probe metadata, target acceptance, schemas, tests, and docs
  synchronized.
- Power is six summary-only common fields `power00`–`power05` (`power1`–`power6`
  or discovered hwmon `power1_label` text labels, JSON/CSV keys `power00`–
  `power05`, mW, endpoint-average per meter): scan `/sys/class/hwmon/hwmon*`
  for `name=power_meter` exposing `power1_average` directly or under `device/`
  (the pre-v6.15 path), ordered by numeric hwmon index; at most six fields, further
  candidates are probe-only. Labels prefer `power1_label`, else `power1`–
  `power6` by slot, sanitized/truncated to 31 bytes with `#2`-style collision
  suffixes. The summary-only `power` group (alias `power`) selects all six;
  `-s power00` selects one; `-H power` hides all. `energy` is neither a field nor
  a group: `energy_joules`/`power_mw` are removed, `-J`/`--joules` are
  unrecognized options, and `-H energy` is an unknown item. Probe keeps the
  `package_power` section and adds up to six `meters[]`
  `{index, label, source, mw}` entries in slot order (`mw` nullable) while
  retaining `available` (true
  when at least one meter `mw` is readable), first readable meter `mw`/`source`
  (lowest index, not a sum), `candidate_count`, and `candidates`; the
  `package_power_note` ambiguity note is removed. Text adds
  `power_meter_<i>_index/_label/_source/_mw` for each discovered meter (`i` is
  the array/slot index 0–5; `_mw` prints `unavailable` when unreadable).
  `ARMSTAT_REQUIRE_POWER` requires at least one positive meter `mw`. Raw dump
  prints `power_meter_%02d_label`, `power_meter_%02d_source`, and
  `power_meter_%02d[mW]` for slots 0–5 plus the mW normalization note. Each
  exposed power meter's `power1_average` path is counted in the automatic target
  FD ceiling (at most six), not covered by the 64-slot reserve. Probe schema
  stays 2 (additive). Keep field/group/probe metadata, target acceptance,
  schemas, tests, and docs synchronized.
- Temperature is 16 summary-only common degC fields `temp0`–`temp15` (field IDs,
  JSON keys, and CSV keys all `temp0`–`temp15`; static labels `temp1`–`temp16`):
  runtime text headers prefer the discovered sensor label, else fall back to
  `temp1`–`temp16` by slot, sanitized/truncated to 31 bytes with `#2`-style
  collision suffixes. Discovery scans `thermal_zoneN/temp` first (`type` as
  label, fallback `thermal_zoneN`), then hwmon `tempM_input` in numeric hwmon
  and channel order (`tempM_label` as label, fallback `tempM`, no `<chip>/`
  prefix), at most 16 summary slots; duplicate labels get `#2`, `#3`, and so on;
  negative temperatures are preserved. `#2` only deduplicates identical labels:
  there is no cross-source deduplication, so one physical sensor may appear in
  both `thermal_zone` and hwmon (for example SCMI) under different labels and
  occupy two slots. The summary-only `temp` group selects all 16; `-s temp0`
  selects one; `-H temp` hides all. The former `temp_vdie0`–`temp_vdie3` field
  IDs are removed (`-s temp_vdie0` is an unknown item). Interval JSON/CSV carry
  only numeric values; slot/label/source/path are probe metadata (`-D` prints
  slot/label/source rows). Probe `temperature` keeps `temperature_policy`
  (JSON `policy`) as `sensors` and `per_core_power`, with up to 16 `sensors[]`
  entries using the label rules
  above; raw dump labels follow discovery. Default common SUM is statically 37
  fields (about 21 + discovered temperature sensors at runtime, 21 base columns
  with no temperature); `--with-cpu` is 37 common SUM + 18 common CPU; `-S -a`
  is 45 summary fields; `-a` is 80. Summary common order is Freq,
  Uncore00–03, Busy%, IPC, power00–05, temp0–15, LPI. Summary uncommon order is
  Idle%, IOWait%, TotlBusy%, AnyBusyMin%, AnyBusyMax%, CtxSw, IRQs, SoftIRQs
  (`any_busy_max_percent` is followed directly by `ctx_switches`). Keep
  field/group/probe metadata, target acceptance, schemas, tests, and docs
  synchronized.
- Plotting contracts are shared by [plot_sum.py](scripts/plot_sum.py),
  [plot_cpu.py](scripts/plot_cpu.py), [plot_report.py](scripts/plot_report.py),
  [plot.py](scripts/plot.py), and the modules above. `armstat-plot` is the
  unified entry point with `summary`, `cpu`, and `report` subcommands. The
  helpers are
  offline viewers for saved exports: the base layer is single-input,
  overview-or-explicit time-series plotting. With no `--preset`/`--y`, summary
  plots available `freq` plus numeric `uncore00`-`uncore03` (grouped in the
  Freq panel in UID order), available numeric `power00`-`power05` (grouped in
  the Power panel in slot order), available numeric `temp0`-`temp15` (grouped
  into the Temp panel in slot order), `ipc`, `busy_percent` panels
  (`Summary Overview`), and CPU plots available `freq`, `busy_percent`, `ipc`
  (`CPU Overview`); missing overview fields are skipped with a warning, and
  all-missing errors point to `--preset`/`--y`. Explicit plots do not silently
  truncate large CPU sets; automatic top-8 selections are recorded in the
  title, and `-c/--cpu`/`--top`/`--group-by` override them. `--y`/`--y1`
  selects the first panel and
  `--y2`..`--y10` add up to nine more (ten total); each field is its own
  x-sharing panel, never `twinx()`, and 1-5 panels are single-column while
  6-10 use a 5x2 grid (left y1-y5, right y6-y10). No in-plot notes or
  left/right axis hints remain. Base presets: summary `freq` (`freq`, plus
  available numeric `uncore00`-`uncore03` in UID order), `power` (every
  available numeric `power00`-`power05` in slot order; at least one required;
  title `Power`), `temp` (available numeric
  `temp0`-`temp15` in slot order), `busy` (`busy_percent`), `ipc`; CPU `freq`,
  `busy`, `ipc`.
  The summary overview and `throttle` group available numeric
  `uncore00`-`uncore03` into the Freq panel in UID order; missing uncore fields
  do not warn. They also group available numeric `power00`-`power05` into the
  Power panel in slot order and warn `Power` when none are numeric. Plot labels
  are `Power1`-`Power6` for the six slots and `Power` for a literal legacy
  `power` field; `power`/`power_mw`/`power(mw)` are legacy aliases for
  `power00`. Old CSV `power` columns canonicalize to `power00`; old JSON/NDJSON
  literal `power` fields remain selectable with `--y power`, but presets and
  overview/throttle do not add them and `power_mw`/`power(mw)` do not fall back
  to them.
  `energy`/`joules` aliases and labels are removed, and comparisons require
  identical resolved power-slot sets.
  Temperature plot labels are `Temp1`-`Temp16` for `temp0`-`temp15` (`--y
  temp0` displays `Temp1`), while a literal legacy `temp` field is labeled
  `Temp`; the `temp` preset, summary overview, and `throttle` use all available
  numeric `temp0`-`temp15` in slot order. Loaders retain the legacy
  `vdie0`-`vdie3`, `vdie0(c)`-`vdie3(c)`, and `temp_vdie0`-`temp_vdie3`
  aliases for `temp0`-`temp3`; old CSV temperature headers canonicalize to
  `temp0`-`temp3`.
  Removed presets have explicit-field recipes in README/REFERENCE. Loaders
  retain export-level `available_fields` separately from projected/selected
  `numeric_fields`; field resolution and suggestions use those export fields,
  not only retained values. Unknown names suggest close fields actually present
  (for example `frq` -> `freq` and missing CPU `idle` -> `idle_percent`; aliases
  may name their canonical target), known fields absent from the export get
  capture hints instead of a different metric (busy bounds and `idle_percent` ->
  `-S -s idle`, sysstat counters -> `-S -s sysstat`, CPU residency `lpi*` ->
  `-s cpu,idle`, CPU `lpi*_usage` -> `-s idle-usage` (summary `lpi*_usage` is
  CPU-only), CPU `irq` -> `-s sysstat`), and fields present in the export but
  with no numeric values in the selected samples/CPUs report that gap rather
  than `Unknown field`. Unknown `irq` points to `interrupts` and per-CPU IRQ to
  `-s sysstat`; `temp` points to summary temperature or available `temp0`-
  `temp15` slots. `-c/--cpu` accepts ascending CPU IDs/ranges (`0-3` or
  `0..3`), rejects reversed ranges, empty items, mixed separators within a
  range, and IDs above 1023, warns and skips requested IDs absent from an
  export, and accepts standalone case-insensitive `core`/`package` only for a
  single input from exported topology (first CPU per group); comparisons reject
  keywords, apply the filter per input, and overlay the intersection.
  `--top N` selects N CPUs or groups after filtering/grouping; `--rank-by
  avg|max|last` normally requires `--top` (default `avg`, `max` for hotspot and
  default overview, which have a default top selection) and can tune an
  automatic top-8 selection; `--top` is visible in main options; `--group-by
  node|core` with `--aggregate avg|max|min` (default `avg`, requires
  `--group-by`); `--group-by` and `--top` are single-input only. Without
  `-c/--cpu`, `--top`, or `--group-by`, any CPU plot with more than 8 CPUs
  auto-selects the top 8 (overview/hotspot rank by max of the primary field,
  overview falling back to the first available overview field; other plots by
  avg or `--rank-by`); the title records the rule. Explicit selections and
  groups may exceed 8; estimated line counts above
  24 warn on stderr (entities × fields, or × inputs for comparisons).
  Summary comparisons require identical resolved fields or presets; per-input
  lines with no numeric data are warned and skipped, and an error is raised when
  no input has data for a requested field. There is no `--common-fields`
  reconciliation or optional-slot alignment. CPU comparisons warn about missing
  requested IDs and differing inventories, skip common CPUs with no requested-field data,
  and support at most 4 inputs and 8 common CPUs. Comparison defaults to elapsed
  alignment (`elapsed time (s)` or `elapsed samples`); `--align wall` uses
  absolute time normalized to the first input's timezone. `--label` sets one
  label per input. Comparisons require an explicit `--preset` or
  `--y`/`--y1`..`--y10`; the default overview is single-input only, comparisons
  do not auto-top, and hotspot/throttle are single-input only. `--stats` prints
  min/avg/max/p95 (nearest-rank), peak time for every plotted field, and for CPU
  plots a ranking of the plotted entities (default overview: max Busy% when
  present, otherwise the first field) with omitted entities listed and secondary
  tables for the other fields; comparison stats are per input. `--end-time`
  whole-second bounds (integer Unix seconds or
  ISO without fractional seconds) include the entire second, ISO date-only
  bounds cover the whole local calendar day (including DST transitions),
  fractional bounds remain exact instants, and `--start-time` remains exact;
  `--sample-range` is applied first; `--last N` then keeps the last N samples
  (per input in comparisons). Series with at most 20 finite points get
  circle markers, and single/zero-span axes get an explicit range (time +/-1 s,
  sample +/-0.5) across summary, CPU, grouped, and comparison plots;
  comparisons derive the range from every input so a one-sample input cannot clip
  the others; time spans up to five seconds use full date-time labels with
  seconds and spans up to ten minutes use `HH:MM:SS`.
  Titles are minimal and use human-readable labels (`Freq`, `CPU Busy%`,
  `CPU Busy% vs Freq`); default titles are `Summary Overview`/`CPU Overview`,
  multi-panel titles are `Summary: ...`/`CPU: ...`, and CPU overview titles
  record an active top rule; `--raw-labels` restores raw field IDs/colon labels,
  including field-based titles (advanced). Single-series panels omit the legend;
  multi-series panels share a figure legend; CPU/group multi-panel legends list
  each CPU/group once and panel ylabels identify fields. Styles identify inputs
  while colors identify fields/CPUs. `throttle` (summary) follows the summary
  overview fields/order (`freq` + `uncore00`-`uncore03`, available numeric
  `power00`-`power05`, available
  `temp0`-`temp15`, `ipc`, `busy_percent`; missing skipped with warning);
  `hotspot` (CPU) remains
  Busy%+Freq panels for the top 8 CPUs by max unless `--top`/`-c/--cpu`
  overrides. Package plotting and new chart types (beyond stacked panels) are
  future research, not current features. Plot CLIs mirror armstat conventions:
  long options ignore case and treat `-`/`_` as equivalent; `-o/--out/--output`,
  `-f/--format`, `-l/--list` (alias of `--list-fields`), and `-?` are accepted;
  preset/choice values are case-insensitive. Keep the `--help` epilogs (Common
  tasks, Preset captures, Selection and limits, Extensions, Option conventions,
  Time window), tests, and all plotting docs synchronized. `armstat-plot report`
  generates a static, self-contained HTML report from one summary export, one
  CPU export, both, or one evidence bundle; it embeds inline CSS and base64 SVG
  charts (no server, external scripts, or network), includes overview charts,
  statistics tables (including uncore UIDs), a per-CPU table, warnings, and
  provenance
  (manifest/probe/version when available), reuses the loaders/renderers,
  rejects text captures and comparison reports, and supports `-c/--cpu`,
  `--last`, sample/time windows, `--probe-json`, `--smooth`,
  `-o/--out/--output`, `--title`, and `--recover-tail`.
- Selection is declarative and order-independent: every `-s`/`--show` token
  forms one union, and `-H`/`--hide` always subtracts from the final selection.
  There is no first-`-s` reset, no restore by a later `-a`/`-s`, and no
  order-sensitive `-H all` recovery. `-a`/`--all` and `-s all` are the full view
  of all 80 registered fields plus package and CPU rows; raw PMU stays explicit
  via `-p`/`-I` or `-s pmu`. There is no `membw` group and no `membw`/`mem`
  alias: `-s membw`, `-s mem`, `-s mem_bw`, `-H membw`, and `-s all,membw` are
  unknown column group/field items. `--with-cpu` is a long-only common-CPU view
  (no short option): with
  no explicit `-s` it adds the 18 common CPU fields/rows to common SUM; with an
  explicit `-s` it adds only those common CPU fields/rows and no common SUM;
  `-S --with-cpu` is common SUM. `-a` is not an alias for `--with-cpu`, and
  `--all` is valid; `--export` and `-O` are rejected. `-H cpu` removes CPU rows
  and all CPU fields; `-H pkg` removes package rows, all package fields, and CPU
  `Pkg`; `-H pmu`/`-H ipc` separate raw PMU from IPC fields; `-H uncore` hides
  only the four uncore UID fields while leaving summary/CPU `Freq`; `-H power`
  hides all power meter fields; `-H temp` hides all temperature fields;
  `-H freq` hides `Freq` and the four UID fields.
  The summary-only `power` group (alias `power`) selects all `power00`–`power05`
  without enabling CPU rows; `-s power00` selects one. The summary-only `temp`
  group (alias `temp`) selects all `temp0`–`temp15` without enabling CPU rows;
  `-s temp0` selects one; `-H temp` hides all temperature fields, and the former
  `temp_vdie0`–`temp_vdie3` field IDs are removed (`-s temp_vdie0` is unknown).
  The summary-only `uncore` group
  (aliases `uncore`, `uncore_freq`) selects all four `uncore00`–`uncore03`
  fields without enabling CPU rows; `freq` still enables CPU rows and includes
  all four UID fields; `-s uncore00` selects one; `uncore_freq` is a group
  alias, not a field ID. `-H all` clears
  every field and raw PMU column and normal sampling fails with
  `runtime.no_output_columns` (structurally empty selections fail during
  argument resolution; discovery-dependent empties fail the startup check after
  discovery; `--list`/`--probe`/`-D` ignore view selection). Keep `--help`,
  list text/footer/notes, selection tests, and docs synchronized.
- CLI parsing is deliberately permissive on long options and strict on short
  options: long names ignore case and treat `-` and `_` as equivalent (`--Summary`,
  `--with_cpu`, `--num_iterations`, `--out`/`--output`,
  `--quiet-all`/`--quiet_all`/`--no-headers`, `--require-complete`), while short
  options remain case-sensitive (`-s`/`-S`, `-p`/`-P`, `-d`/`-D`, `-a`); `-h` and
  `-?` print help. Unknown options produce concise two-line Error/Next messages
  with spelling suggestions where available, not the full help; JSON diagnostics
  use `cli.unrecognized_option`, `cli.missing_option_argument`, and
  `cli.unexpected_option_argument`. Keep `cli_long_options[]`, help, errors,
  tests, and docs aligned.
- `-c`/`--cpu` filters sampling resources and CPU-derived SUM values. It accepts
  real IDs/ranges (`0-3` and `0..3` are equivalent; mixed/repeated separators are
  rejected) and standalone `core`/`package` keywords (case-insensitive, optional
  whitespace, must be used alone). `core` selects the first online CPU per
  `(package, core)` and `package` the first online CPU per package, in ascending CPU ID
  order, from Linux sysfs topology. Keyword resolution is deferred to inventory
  initialization (`-c core` is accepted during parsing, e.g. `--list -c core`),
  requires readable topology for real sampling (`cpu.keyword_topology`), and is
  re-resolved on hotplug. Mixed keywords report `cpu.keyword_mixed`. Keep
  `cpu_inventory.c`, help/list `--cpu` text, tests, and docs synchronized.
- `--help` is organized as a short purpose line, `Common tasks` examples,
  declarative selection paragraph, grouped `Sampling`, `Views`, `Metrics`,
  `Output`, `Automation`, and `Discovery and help` sections, notes, and the
  column-group list. `--list` text marks common rows with leading `*` and prints
  the legend `* marks default/common fields (same as JSON "common": true).`;
  its footer states that `-a`/`--all` and `-s all` select all registered fields
  and package rows while raw PMU stays explicit, and documents `--cpu` keywords.
  JSON group metadata carries `enables_cpu_rows`, `included_in_all`, and `opt_in`
  (`uncore`, `power`, `temp`, and `sysstat` included in all and not opt-in;
  `pmu` opt-in and not included in all; `all` neither; there is no `membw`
  group). Notes 2/5/7/8 cover these rules. Keep help/list/schema/docs aligned.
- Custom `-p` lists must not silently append events or start automatic PMU
  discovery; a list containing both literal `cycles` and `instructions`
  (whitespace-tolerant) computes IPC where IPC fields are selected while raw
  cycles/instructions columns remain shown, and single-event or nonliteral lists
  do not. `-I` supplies a missing baseline pair and shows raw plus IPC; `-s pmu`
  selects raw PMU with default `cycles,instructions` unless `-p` customizes the
  list. `-H pmu` hides raw PMU while keeping IPC fields; `-H ipc` hides IPC
  fields while keeping raw PMU. `-P` is compatible with `-a`/`--all`/
  `--with-cpu` but conflicts with explicit PMU/IPC requests, even when hidden.
  Keep `find_pmu_baseline_events()`, help/list wording, tests, and docs aligned.
- P1 busy bounds are software statistics derived from the same valid per-CPU
  `Busy%` values: `TotlBusy% = Σ valid selected CPU Busy%` (range `0..N*100`, N
  valid selected CPUs), `AnyBusyMin% = max(valid selected CPU Busy%)`, and
  `AnyBusyMax% = min(100, TotlBusy%)`. Partial CPU validity uses only valid
  selected CPUs; no valid CPU leaves all three unavailable. In procstat mode
  these are guaranteed lower/upper bounds that may be loose, not temporal
  minima/maxima; they do not apply as time bounds in schedstat mode. They are not
  hardware C0, and ARM64 has no generic equivalent of Intel's package
  `MSR_PKG_ANY_CORE_C0_RES` for an exact turbostat `Any%C0`; never document or
  implement a single fabricated exact Any value. Keep the formulas, ordering
  after `iowait_percent` and before `ctx_switches` (`any_busy_max_percent`
  immediately precedes `ctx_switches`), help/list descriptions, tests, and docs
  synchronized.
- Busy/Idle semantics documentation must state that procstat `Busy%` is the
  non-idle complement (`100 - Idle%`, with `Idle = idle + iowait`): it includes
  `user`/`nice`/`system`/`irq`/`softirq`/`steal` and guest time already counted
  in `user`/`nice`, and excludes idle/iowait; on VMs it means "not idle", not
  hardware C0. Document that kernel iowait is unreliable and may decrease,
  that idle and iowait are validated independently and summary/package IOWait
  uses its own valid-CPU denominator (so it may be available without
  Idle/Busy and is not a guaranteed subset; schedstat mode also does not
  guarantee it), and that summary/package means average only valid CPUs so
  denominators can vary while package `CPUs` is the tracked count. Document
  that over-interval idle/iowait/runtime deltas are clamped to the interval
  (possibly showing 100%/0%) and only conversion overflow/invalid `USER_HZ` is
  unavailable; short intervals have USER_HZ quantization and procfs
  read-offset effects. `auto` currently equals procstat for all selected CPUs
  including `nohz_full`; the nohz_full mask is only counted for probe and does
  not change source selection, and NO_HZ idle/iowait accounting can deviate
  from wall time. Schedstat is diagnostic: runtime settles at task switches
  (ongoing execution, idle IRQ/softirq time, and long-running/nohz_full tasks
  can be missing), runtime deltas clamp to 100% Busy, `/proc/schedstat`
  requires `CONFIG_SCHEDSTATS`, only nine-field CPU rows in version numbers
  10–17 are accepted (v15–v17 verified; older layouts such as v14 12 fields
  fall back per CPU to procstat), and probe `busy_source.effective` reports
  the selected policy rather than proving source readability. Keep
  README/README.zh-CN, REFERENCE pair, man, `--list` descriptions, and probe
  schema descriptions synchronized; do not call the bounds "strict".
- Memory bandwidth (MemBW) is removed. The registry has 80 fields (55 common) in
  15 column groups; summary uncommon order is Idle%, IOWait%, TotlBusy%,
  AnyBusyMin%, AnyBusyMax%, CtxSw, IRQs, SoftIRQs (`any_busy_max_percent` is
  followed directly by `ctx_switches`). There is no `membw` group and no
  `membw`/`mem` alias: `-s membw`, `-s mem`, `-s mem_bw`, `-H membw`, and
  `-s all,membw` are unknown column group/field items. `-a`/`--all`/`-s all`
  select all 80 registered fields plus package and CPU rows; `-S -a` selects all
  45 summary fields. Probe schema stays 2, but the `memory_bandwidth` JSON
  section and text keys `mem_bw_supported`, `mem_bw_source`,
  `mem_bw_candidates`, `mem_bw_candidate_N`, and `mem_bw_note` are removed; the
  schema is strict, so old probe JSON containing `memory_bandwidth` fails the
  updated schema and new probe JSON fails older copies that require it. The raw
  dump `memory_read[bytes]` row, `ARMSTAT_REQUIRE_MEMBW`, the `mem_bytes_read`
  source, and the plot/loader `mem_bw` label, MiB/s unit, alias, and legacy CSV
  support are removed (`--y mem_bw` reports `Unknown field 'mem_bw'`). MemBW
  relied on the non-mainline, vendor-BSP-specific
  `/sys/class/memory/mem*/mem_bytes_read` interface (read-only, unsuitable for
  multi-instance `unique`); mainline DDRC/CMN PMU alternatives are not
  implemented. Target-test FD accounting has no bandwidth term: the 64-slot
  reserve covers procfs, temperature sensors (up to 16), and temporary reads,
  while `target_resources.py` separately budgets `/proc/interrupts`; the
  remaining requirement flags are FREQ, PMU, CPUIDLE, POWER, TEMP, and UNCORE.
  Keep field/group/probe metadata, target acceptance, schemas, tests, and docs
  synchronized.
- Per-CPU `IRQ` (`cpu_irq`, JSON `cpus[].irq`) sums a CPU's per-CPU column in
  `/proc/interrupts` across complete per-CPU count rows and reports the interval
  delta; the header must list the CPU column and at least one complete per-CPU
  count row must exist. Rows without complete per-CPU counts are skipped;
  global error/missed-counter rows are skipped case-insensitively (ARM64 `Err:`
  even with a single CPU column, x86 `ERR:`/`MIS:`). ARM64 IPI rows are counted.
  It is independent of summary `IRQs` (`/proc/stat`
  `intr` global delta), which must remain unchanged; the two are not guaranteed
  to match. Read `/proc/interrupts` only when sysstat is enabled, tolerate
  unreadable/missing CPU columns or counter resets by making only the affected
  CPU IRQ unavailable, and rebuild the baseline on hotplug. Keep the parser
  helpers, snapshot/delta paths, field metadata, group-row behavior, tests, and
  docs synchronized.
- Narrow-terminal hints are emitted once via `diag_info` from text width helpers
  only for interactive TTY automatic headers; pipes/redirection, explicit `-N`,
  and `--quiet-all` stay silent. Do not reduce the default columns; keep the
  reliable `-S -s summary_freq_mhz,busy_percent` recipe (or `-S -s freq` when
  few/no uncore UID columns are exposed) in `--help`, README/man/reference, and
  the PTY width tests synchronized.
  `-S -s freq,idle` is only a few-LPI-states option: fixture width details
  belong in AGENTS/tests, not user docs; with busy bounds and discovered LPI
  states it is far wider than 80 columns.
- Keep shared metadata single-sourced (field/group tables, probe report fields,
  plot helpers) and split long dispatch/parsing functions before extending
  them; do not add parallel lists that can drift.
