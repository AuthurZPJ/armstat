# Project Instructions

`armstat` is a C monitor for ARM64 Linux servers, in the style of `turbostat`.
It reads sysfs/procfs/hwmon/perf interfaces through a collect → aggregate → format
pipeline. PMU usually needs root or permissive `perf_event_paranoid`.
Compile-time limits: `MAX_CPUS = 1024`, `MAX_PMU_EVENTS = 16`.

## Build and Test

| Command | Purpose |
|---|---|
| `make`, `make clean` | Build with `-O2 -Wall -Wextra`; clean artifacts |
| `make debug`, `make debug-test` | ASan/UBSan build; sanitizer tests |
| `make test` | Regression, CLI, export, loader, streaming, MCP self-test, schema check, optional render, build/install checks |
| `make analyze` | GCC/Clang path-sensitive analysis |
| `make target-test` | ARM64 Linux runtime acceptance |
| `make schemas`, `make schema-check` | Regenerate checked-in JSON Schemas / verify against `--list -f json` |
| `make install`, `make uninstall` | Install/remove under `PREFIX` (default `/usr`): `armstat`, `armstat-plot`, `armstat-mcp`, shared modules, schemas, docs |

Use `CROSS_COMPILE=aarch64-linux-gnu-` for cross builds and `O=/path/to/output`
for out-of-tree builds. Tests must pass; host structural/export checks do not prove
ARM telemetry behavior. Validate runtime metrics on target hardware.

- On ARM64 Linux, run `make test` and `make target-test`; CI runs release tests,
  analyzer, sanitizer tests, plot rendering, and target acceptance.
- On a non-ARM host, run host checks with `make O=/tmp/armstat-build test`.
  Target acceptance, NDJSON runtime, and real MCP probe/capture/bundle data are
  skipped or unavailable; rendering skips without matplotlib, and terminal tests
  need a working PTY. See the [validation matrix](docs/REFERENCE.md#host-validation-matrix).
- Root `armstat`, compiled `tests/test_*` binaries, and `.armstat-*` are ignored
  build outputs. Build with `O=...` or run `make clean`; do not use stale binaries.

## Change Map

Start from the owning file and its metadata table. Full ownership is in
[repository layout and architecture](docs/REFERENCE.md#repository-layout-and-architecture).

| Change | Owning code | Main checks |
|---|---|---|
| Field, group, list v2 metadata | `src/output/columns.c` (`all_fields[]`, `common`, order), `src/output/formatter_values.c`, `src/app/armstat_cli.c` (`column_groups[]`, help, list JSON/text) | `test_column_selection.c`, `test_runtime_smoke.c`, `test_cli_smoke.sh`, `--list -f json`, `make schema-check`, target tests |
| CLI options, aliases, validation | `src/app/armstat_cli.c` (`cli_long_options[]`, parser/validators, help, diagnostics prescan) | `test_column_selection.c`, `test_cli_smoke.sh`, `test_runtime_smoke.c`, target tests |
| CPU filter keywords/ranges | `cpu_inventory.c` (`parse_cpu_filter_list`, `resolve_cpu_filter_keyword`, `cpu_catalog_rebuild`) | `test_cpu_inventory.c`, `test_cli_smoke.sh`, target tests |
| Busy/Idle, bounds, aggregation | `aggregator.c`, `idle_backend.c`, `formatter_record.c`, `formatter_values.c`, `columns.c` | `test_core_logic.c`, `test_runtime_smoke.c`, `test_column_selection.c`, target tests |
| Per-CPU IRQ | `/proc/interrupts` parser in `sysstat.c`, delta in `aggregator.c`, field in `columns.c` | `test_core_logic.c`, `test_runtime_smoke.c`, target tests |
| Probe/list metadata | `probe.h`, `probe.c`, `armstat_cli.c`, `columns.c` | `test_probe_output.c`, `test_probe_schema.py`, schema checks, target tests |
| Diagnostics/bundles | `diagnostics.c`, `evidence.c`, `armstat.c` | `test_cli_smoke.sh`, target tests, MCP self-test |
| Export/loader/schema | `src/output/formatter_*`, `armstat_loader.py`, `plot_core.py`, `generate_schemas.py` | `test_plot_loaders.py`, `test_csv_streaming.py`, `make schema-check` |
| Plot behavior | `plot_core.py`, `plot_validation.py`, `plot_cli.py`, `plot_render.py`, `plot_sum.py`, `plot_cpu.py`, `plot_report.py`, `plot.py` | `test_plot_loaders.py`, `test_plot_render.py`, `test_plot_charts.py`, `test_plot_report.py`, `test_plot_cli.py` |
| Release packaging | `packaging/armstat.spec`, `packaging/build-release.sh`, `packaging/build-yum-repo.sh`, `packaging/verify-installed.sh`, `packaging/render_release_notes.py`, `packaging/RELEASE_NOTES.md.in`, `.github/workflows/release.yml` | `test_release_notes.py`, release workflow installed-package smoke tests and GitHub Pages yum repo, `packaging/README.md` |

## Code and Documentation

- Follow Linux kernel C style: tabs, snake_case, SPDX headers. Preserve
  `-Wall -Wextra` and default `-D_FORTIFY_SOURCE=2` checks. Keep changes focused;
  add tests for behavior changes. Split long dispatch/parsing functions before
  extending them; keep shared metadata single-sourced.
- **Documentation is single-source.** README covers usage/examples; `docs/REFERENCE.md`
  and its Chinese pair hold architecture, formulas, full contracts, exports,
  plotting, diagnostics, bundles, schemas, MCP, and validation; `schemas/README.md`
  covers schema validation examples/shapes/limits; `man/armstat.8` is the installed
  CLI manual; `AGENTS.md` holds contribution rules and the change map. Do not copy
  full contracts into README, man, or AGENTS; link instead. Keep Chinese docs
  structurally aligned with English. Update docs with behavior changes, and add
  tests for the changed behavior.
- **Registry and versions.** Current registry: 80 fields (55 common) in 15 groups:
  package 6, summary 45 (37 common, 8 uncommon), CPU 29 (18 common, 11 uncommon);
  17 built-in PMU events, 9 list notes. Summary common order is Freq,
  Uncore00–03, Busy%, IPC, power00–05, temp0–15, LPI; summary uncommon order is
  Idle%, IOWait%, TotlBusy%, AnyBusyMin%, AnyBusyMax%, CtxSw, IRQs, SoftIRQs
  (`any_busy_max_percent` directly precedes `ctx_switches`). Contract versions:
  interval `schema_version: 9`, list `list_schema_version: 2`, probe
  `probe_schema_version: 2`, diagnostics `diagnostic_schema_version: 1`, manifest
  `manifest_schema_version: 1`. Do not hand-edit generated schemas; run
  `make schemas` and `make schema-check`. Interval/list schemas derive from the
  registry; probe/diagnostics/manifest are static generator templates. Strict
  schemas reject removed properties.
- **Field semantics.** Uncore is four summary-only UID fields `uncore00`–`uncore03`
  (`Uncore00`–`Uncore03`, MHz); `freq` still selects them. Power is six
  summary-only `power00`–`power05` (`power1`–`power6` or discovered `power1_label`,
  mW); `energy`/joules are removed. Temperature is 16 summary-only `temp0`–`temp15`
  (labels `Temp1`–`Temp16` or discovered labels, °C); CPU rows never carry
  temperature. MemBW is removed: no `membw` group/`mem` alias, `mem_bw` field,
  `memory_bandwidth` probe object, `ARMSTAT_REQUIRE_MEMBW`, or plot preset/alias
  (legacy exports retaining `mem_bw` may select it explicitly). Keep
  field/group/probe metadata, target acceptance, schemas, tests, and docs aligned.
- **Selection.** Declarative and order-independent: every `-s` joins one union;
  `-H` always subtracts; no first-`-s` reset or restore. `-a`/`--all`/`-s all` = all
  80 fields plus package and CPU rows (raw PMU stays explicit); `--with-cpu` is the
  long-only common-CPU view; `-S` keeps summary-only fields. `-H all` and other
  structurally empty selections fail during argument resolution; selections that
  can empty only after discovery (for example `-s temp` without sensors) fail
  startup with `runtime.no_output_columns`. `--list`/`--probe`/`-D` ignore view
  selection. Full rules: [column selection](docs/REFERENCE.md#column-selection).
- **CLI parsing.** Long options ignore case and treat `-`/`_` as equivalent; short
  options are case-sensitive (`-s`/`-S`, `-p`/`-P`, `-d`/`-D`, `-a`). Unknown options
  give concise `Error:`/`Next:` messages with suggestions, not full help; JSON
  diagnostics use `cli.unrecognized_option`, `cli.missing_option_argument`, and
  `cli.unexpected_option_argument`. Keep option table, help, errors, tests, and
  docs aligned.
- **Busy/Idle.** Procstat Busy% = `100 - Idle%`, with `Idle = idle + iowait`; it is
  the non-idle complement (includes steal and guest time already in user/nice; not
  hardware C0). Iowait is unreliable, validated independently, and may not be an
  Idle subset. Over-interval deltas clamp; only conversion overflow/invalid
  `USER_HZ` makes conversion unavailable. Summary/package means average only valid
  CPUs; package `CPUs` is tracked count. `TotlBusy% = Σ valid selected CPU Busy%`;
  `AnyBusyMin% = max(valid selected CPU Busy%)`; `AnyBusyMax% = min(100, TotlBusy%)`.
  These are guaranteed, possibly loose procstat bounds on at-least-one-busy time,
  not temporal min/max or schedstat bounds; ARM64 has no exact hardware Any.
  Schedstat is diagnostic with per-CPU procstat fallback. LPI states are
  independent sysfs statistics with no residual redistribution. See
  [Busy/Idle and LPI](docs/REFERENCE.md#busyidle-and-lpi).
- **Per-CPU IRQ and PMU.** `cpu_irq` sums a CPU's `/proc/interrupts` column across
  complete per-CPU rows, skipping global error rows (ARM64 `Err:`, x86 `ERR:`/`MIS:`),
  and reports the interval delta; it is distinct from summary `IRQs`
  (`/proc/stat`). PMU collection is independent of raw display: common views attempt
  automatic IPC with `cycles,instructions`; `-p` appends raw events and a custom
  list with both literal names also computes IPC where IPC fields are selected;
  `-I` supplies the baseline; `-H pmu`/`-H ipc` separate raw PMU and IPC; `-P`
  disables perf and conflicts with explicit PMU/IPC requests. Preserve unscheduled
  diagnostics, scaling, fallback, and CSV layout stability. See
  [Per-CPU IRQ](docs/REFERENCE.md#per-cpu-irq) and [PMU](docs/REFERENCE.md#pmu).
- **Plotting.** `armstat-plot summary|cpu|report` is the only installed entry point
  (no legacy wrappers). Offline viewers; Python 3 + matplotlib. Overviews use all
  available numeric slots: uncore UIDs share Freq, power slots share Power,
  temperature slots share Temp; presets are `freq`, `power`, `temp`, `busy`, `ipc`,
  `throttle` (summary) and `freq`, `busy`, `ipc`, `hotspot` (CPU). Missing overview
  fields warn (uncore UIDs do not); all-missing errors point to `--preset`/`--y`.
  Keep legacy plot aliases (`power`/`power_mw`/`power(mw)`→`power00`, `temp` literal
  selectable, old CSV normalization) and strict comparisons (identical resolved
  fields). Summary multi-series panels use tab10 colors first, then lighter tab20
  variants (16 temperature slots stay distinct). Single-column summary line
  charts put legends beside each multi-series panel; 6-10 panel grids, panels
  over 16 series, and CPU/group panels share one legend. `--chart` defaults to `line`;
  summary adds `box`/`hist`, CPU adds `heatmap`/`bar`/`box`; non-line charts are
  single-input and reject `--smooth`; heatmaps keep all selected CPUs unless
  `--top`/`-c` narrows them. HTML reports are static, self-contained, reuse
  loaders/renderers, embed summary distribution box plots and a CPU heatmap, and
  support `-c`, `--last`, time windows, `--probe-json`, `--smooth`. Full contract:
  [plotting exports](docs/REFERENCE.md#plotting-exports).
- **Probe, diagnostics, bundles, MCP.** Probe/list are discovery sidecars; probe is
  open-only and list is static. `--diagnostics=json` emits JSON Lines on stderr with
  one final result; `--require-complete` turns interrupted bounded captures into
  exit 1 with `runtime.incomplete_capture`. Bundles write a new directory with
  capture, probe, fields, version, and manifest; existing directories are never
  overwritten. MCP is a local stdio adapter over the same CLI contracts; keep tool
  arguments, forced flags, timeouts, and error mappings aligned with
  `scripts/armstat_mcp.py`.
- **Validation and target acceptance.** Keep `tests/test_build.sh` and target tests
  aligned with install layout and behavior. Target acceptance requires physical
  ARM64 hardware; VM/container checks prove portability only. The summary soak uses
  `-S -a` and checks FD/RSS/diagnostic ceilings; exposed uncore UID and power meter
  paths count in the FD ceiling, while up to 16 temperature sensors fit the 64-slot
  reserve. See [ARM64 target acceptance](docs/REFERENCE.md#arm64-target-acceptance).
