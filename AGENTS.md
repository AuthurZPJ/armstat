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
| Plot behavior | [plot_core.py](scripts/plot_core.py), [plot_validation.py](scripts/plot_validation.py), [plot_cli.py](scripts/plot_cli.py), [plot_render.py](scripts/plot_render.py); entries [plot_sum.py](scripts/plot_sum.py)/[plot_cpu.py](scripts/plot_cpu.py); summary presets `freq`/`power`/`temp`/`power-temp`/`idle-lpi`/`busy-bounds`/`sysstat`, CPU presets `freq`/`idle`/`busy`/`iowait`/`ipc`/`irq`; CPU temp is summary-only; unified `--max-cpus` (default 8); strict `--cpu-filter` ID/range/keyword grammar; whole-second `--end-time` bounds include the whole second; sparse markers/ranges; comparison colors per metric/CPU with per-input line styles | `test_plot_loaders.py`, `test_plot_render.py` |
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
  regenerated without a structural version bump.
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
  `-a`/`--all`/`-s all`/`-J`/`-p`/`-I`/`-P`/`-H all` behavior, interval schema
  property order, tests, and all user/maintainer documents. Keep the `--help`
  summaries, `--list` metadata, tests, generated schemas, and documents
  synchronized, and run `make schema-check` (and `make schemas` when generated
  schema output changes). The current registry has 62 fields (35 common):
  package 6, summary 27 (17 common, 10 uncommon), CPU 29 (18 common, 11
  uncommon). Default, `-S`, and `--with-cpu` omit `total_busy_percent`,
  `any_busy_min_percent`, `any_busy_max_percent`, CPU `irq`, and MemBW;
  `-a`/`--all`/`-s all` include all 62 fields (including MemBW, busy bounds,
  and CPU IRQ) plus package/CPU rows. Plot presets depend on exported fields:
  summary `idle-lpi`, `busy-bounds`, and `sysstat` and CPU `idle`, `iowait`, and
  `irq` require uncommon fields, so examples and docs must not imply default
  exports provide them. `busy-bounds` uses `total_busy_percent`,
  `any_busy_min_percent`, and `any_busy_max_percent`; CPU `irq` uses the per-CPU
  `irq` field. CPU temperature is summary-only: plot it with
  `armstat-plot-summary --preset temp`; CPU rows never carry temperature, there
  is no CPU `temp` preset, and generic CPU `temp` fields never resolve. CPU LPI
  states remain explicit (`--y lpi0`...`lpi7`); no multi-state CPU LPI preset or
  package-scope plotting was added. Prefer `--with-cpu` in CPU plot examples and
  keep examples within the default limit of 8 CPUs or groups (`--top 8`,
  `--cpu-filter 0-3`, or explicit `--max-cpus N`).
- Plotting contracts are shared by [plot_sum.py](scripts/plot_sum.py),
  [plot_cpu.py](scripts/plot_cpu.py), and the modules above. Missing preset
  fields error with a capture hint; omitting `--preset` and `--y` lists the
  available presets. Loaders retain export-level `available_fields` separately
  from projected/selected `numeric_fields`; field resolution and suggestions use
  those export fields, not only retained values. Unknown names suggest close
  fields actually present (for example `frq` -> `freq` and missing CPU `idle` ->
  `idle_percent`; aliases may name their canonical target), known fields absent
  from the export get capture hints instead of a different metric (busy bounds
  and `idle_percent` -> `-S -s idle`, sysstat counters -> `-S -s sysstat`, CPU
  residency `lpi*` -> `-s cpu,idle`, CPU `lpi*_usage` -> `-s idle-usage`
  (summary `lpi*_usage` is CPU-only), CPU `irq` -> `-s sysstat`), and fields
  present in the export but with no numeric values in the selected samples/CPUs
  report that gap rather than `Unknown field`. Unknown `irq` points to
  `interrupts` and per-CPU
  IRQ to `-s sysstat`; `temp` points to summary temperature or available
  `temp0`-`temp3` slots. `--cpu-filter` accepts ascending CPU IDs/ranges (`0-3` or
  `0..3`), rejects reversed ranges, empty items, mixed separators within a
  range, and IDs above 1023, warns and skips requested IDs absent from an
  export, and accepts standalone case-insensitive `core`/`package` only for a
  single input from exported topology (first CPU per group); comparisons reject
  keywords, apply the filter per input, and overlay the intersection.
  Summary comparisons warn and skip per-input lines when a requested field has
  no numeric values in the selected samples, error if no input has data for a
  requested field, and align inputs with no selected optional temp/LPI/uncore/
  MemBW values to peer inputs' optional slots when those slots exist in the
  export (different nonempty optional slot sets still error).
  `--max-cpus N` (default 8) is the unified hard limit on CPUs or groups for
  single, grouped, and comparison CPU plots (each entity can draw up to two lines
  with `--y2`), and `--top` output must also fit; exceeding it errors instead of
  warning. `--group-by`/`--top` are single-input only, `--rank-by` other than
  `avg` requires `--top` and is rejected for comparisons, and non-default
  `--aggregate` requires `--group-by`. `--end-time` whole-second bounds (integer
  Unix seconds or ISO without fractional seconds) include the entire second, ISO
  date-only bounds cover the whole local calendar day (including DST transitions),
  fractional bounds remain exact instants, and `--start-time` remains exact;
  `--sample-range` is applied first. Series with at most 20 finite points get
  circle markers, and single/zero-span axes get an explicit range (time +/-1 s,
  sample +/-0.5) across summary, CPU, grouped, and comparison plots;
  comparisons derive the range from every input so a one-sample input cannot clip
  the others. Comparison colors identify the metric (summary) or CPU (CPU) across
  inputs while both axes cycle per-input line styles `-`, `--`, `:`, `-.`;
  secondary right-axis lines keep the input style but are thinner (1.6) and
  lighter (alpha 0.65). Styles repeat after four inputs, CPU colors after 20
  CPUs, and summary colors after 10 fields; single-input styling and legend
  labels are unchanged. Keep the `--help` epilogs (Common tasks, Preset captures,
  CPU Selection and limits, Time window), tests, and all plotting docs
  synchronized.
- Selection is declarative and order-independent: every `-s`/`--show` token
  forms one union, and `-H`/`--hide` always subtracts from the final selection.
  There is no first-`-s` reset, no restore by a later `-a`/`-s`, and no
  order-sensitive `-H all` recovery. `-a`/`--all` and `-s all` are the full view
  of all 62 registered fields (including MemBW) plus package and CPU rows; raw
  PMU stays explicit via `-p`/`-I` or `-s pmu`; `-s all,membw` is redundant but
  accepted. `--with-cpu` is a long-only common-CPU view (no short option): with
  no explicit `-s` it adds the 18 common CPU fields/rows to common SUM; with an
  explicit `-s` it adds only those common CPU fields/rows and no common SUM;
  `-S --with-cpu` is common SUM. `-a` is not an alias for `--with-cpu`, and
  `--all` is valid; `--export` and `-O` are rejected. `-H cpu` removes CPU rows
  and all CPU fields; `-H pkg` removes package rows, all package fields, and CPU
  `Pkg`; `-H pmu`/`-H ipc` separate raw PMU from IPC fields; `-H all` clears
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
  its footer states that `-a`/`--all` and `-s all` include MemBW and package rows
  while raw PMU stays explicit, and documents `--cpu` keywords. JSON group
  metadata carries `enables_cpu_rows`, `included_in_all`, and `opt_in`
  (`membw` included in all and not opt-in; `pmu` opt-in and not included in all;
  `all` neither). Notes 2/5/7/8 cover these rules. Keep help/list/schema/docs
  aligned.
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
  selected CPUs; no valid CPU leaves all three unavailable. They are not hardware
  C0, and ARM64 has no generic equivalent of Intel's package
  `MSR_PKG_ANY_CORE_C0_RES` for an exact turbostat `Any%C0`; never document or
  implement a single fabricated exact Any value. Keep the formulas, ordering
  after `iowait_percent` and before `energy_joules`, help/list descriptions,
  tests, and docs synchronized.
- Per-CPU `IRQ` (`cpu_irq`, JSON `cpus[].irq`) sums a CPU's per-CPU column in
  `/proc/interrupts` across complete per-CPU count rows and reports the interval
  delta; the header must list the CPU column and at least one complete per-CPU
  count row must exist. Rows without complete per-CPU counts (including
  `ERR:`/`MIS:`) are skipped. It is independent of summary `IRQs` (`/proc/stat`
  `intr` global delta), which must remain unchanged; the two are not guaranteed
  to match. Read `/proc/interrupts` only when sysstat is enabled, tolerate
  unreadable/missing CPU columns or counter resets by making only the affected
  CPU IRQ unavailable, and rebuild the baseline on hotplug. Keep the parser
  helpers, snapshot/delta paths, field metadata, group-row behavior, tests, and
  docs synchronized.
- Narrow-terminal hints are emitted once via `diag_info` from text width helpers
  only for interactive TTY automatic headers; pipes/redirection, explicit `-N`,
  and `--quiet-all` stay silent. Do not reduce the default columns; keep the
  reliable `-S -s freq` (or `-S -s summary_freq_mhz,busy_percent`) recipe in
  `--help`, README/man/reference, and the PTY width tests synchronized.
  `-S -s freq,idle` is only a few-LPI-states option: fixture width details
  belong in AGENTS/tests, not user docs; with busy bounds and discovered LPI
  states it is far wider than 80 columns.
- Keep shared metadata single-sourced (field/group tables, probe report fields,
  plot helpers) and split long dispatch/parsing functions before extending
  them; do not add parallel lists that can drift.
