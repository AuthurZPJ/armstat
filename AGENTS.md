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
| Field, column group, list v2 metadata | [columns.c](src/output/columns.c) (`all_fields[]`, descriptions/availability, `common` flag, human reading order), getters in [formatter_values.c](src/output/formatter_values.c), CLI groups in [armstat_cli.c](src/app/armstat_cli.c) (`column_groups[]`, `enables_cpu_rows`, list JSON/text footer and note 2, `--help`) | `test_column_selection.c`, `test_runtime_smoke.c`, `test_cli_smoke.sh`, `--list -f json`, `make schema-check`, target tests |
| Common default view and human reading order | `field_desc.common` and `all_fields[]` order in [columns.c](src/output/columns.c); `select_common_fields()`; common-view application in [armstat_cli.c](src/app/armstat_cli.c) (`apply_common_view`, `apply_cpu_only_selection`, explicit-`-a`/`--with-cpu` live extension) | `test_common_default_view_matrix`, `test_parse_summary_all_keeps_common_summary_only`, `test_column_selection.c`, `test_cli_smoke.sh`, target tests, `make schema-check` |
| Group-to-row semantics and view option names | `column_groups[]` (`enables_cpu_rows`) and `apply_column_group()` in [armstat_cli.c](src/app/armstat_cli.c); `-a`/`--with-cpu` long option and removed `--all`; `-S` summary override; help/list footer and note 2 | `test_cpu_scope_groups_add_cpu_rows`, `test_cpu_scope_group_row_semantics`, `test_group_rows_respect_hide_and_repeated_show`, `test_cli_smoke.sh`, target tests |
| Custom `-p` list IPC pair | `find_pmu_baseline_events()` and `apply_default_pmu_events()` in [armstat_cli.c](src/app/armstat_cli.c); literal `cycles`+`instructions` pair enables IPC while raw columns remain shown | `test_custom_pmu_baseline_pair_enables_ipc`, `test_custom_pmu_pair_failure_keeps_ipc_columns`, `test_runtime_smoke.c`; help/list/docs checks |
| Narrow-terminal width hint | text layout width helper and `diag_info` hint in [formatter_text.c](src/output/formatter_text.c); help narrow-terminal recipe in [armstat_cli.c](src/app/armstat_cli.c) | `test_narrow_terminal_hint_is_emitted_once_for_wide_default_view`, `test_narrow_terminal_hint_absent_for_narrow_selection`, `test_narrow_terminal_hint_uses_json_diagnostics_when_requested`, `test_narrow_terminal_hint_suppressed_without_automatic_headers` in `test_text_terminal.py`; `test_cli_smoke.sh` help assertions |
| CLI option or validation | [armstat_cli.c](src/app/armstat_cli.c): option table (`--with-cpu`, rejected `--all`), parser/validators, help, diagnostics prescan, bundle/require-complete validation | `test_column_selection.c`, `test_cli_smoke.sh`, target tests |
| Structured diagnostics | [diagnostics.c](src/core/diagnostics.c), [diagnostics.h](src/core/diagnostics.h); result emission and mode selection in [armstat.c](src/app/armstat.c); option/prescan in [armstat_cli.c](src/app/armstat_cli.c) | `test_cli_smoke.sh`, target tests, `--diagnostics=json` examples in [schemas/README.md](schemas/README.md) |
| Evidence bundle and manifest | [evidence.c](src/app/evidence.c), [evidence.h](src/app/evidence.h); bundle orchestration and probe sidecar in [armstat.c](src/app/armstat.c); [manifest schema](schemas/armstat-manifest-v1.schema.json) | target tests, `armstat-mcp --self-test`, `make schema-check` |
| JSON Schemas and generator | [schemas/](schemas/), [schemas/README.md](schemas/README.md), [generate_schemas.py](scripts/generate_schemas.py) | `make schemas`, `make schema-check` (also part of `make test`) |
| MCP adapter | [armstat_mcp.py](scripts/armstat_mcp.py), installed as `armstat-mcp`; tool wrappers consume list/probe/capture/bundle interfaces | `python3 scripts/armstat_mcp.py --self-test` (part of `make test`); real probe/capture/bundle require ARM64 Linux |
| Probe field | [probe.h](src/app/probe.h) report struct; `probe_fields[]` and collectors in [probe.c](src/app/probe.c) | `test_probe_output.c`, [probe schema](schemas/armstat-probe-v2.schema.json), target tests |
| Export format or schema | `src/output/formatter_*`, [armstat_loader.py](scripts/armstat_loader.py), constants in [plot_core.py](scripts/plot_core.py); interval/list/probe/diagnostics/manifest schemas under [schemas/](schemas/); list `common`/order and interval property order | `test_plot_loaders.py`, `test_csv_streaming.py`, `test_ndjson_runtime.py`, `make schema-check` |
| Plot behavior | [plot_core.py](scripts/plot_core.py), [plot_validation.py](scripts/plot_validation.py), [plot_cli.py](scripts/plot_cli.py), [plot_render.py](scripts/plot_render.py); entries [plot_sum.py](scripts/plot_sum.py)/[plot_cpu.py](scripts/plot_cpu.py); preset fields follow exported common/uncommon sets | `test_plot_loaders.py`, `test_plot_render.py` |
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
  shapes change. Do not hand-edit generated schemas.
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
  (`common`, notes, and field order), default/`-S`/`-a`/`--with-cpu`/`-s cpu`/
  `-s all`/`-J`/`-p`/`-I`/`-P`/`-H all` behavior, interval schema property order,
  tests, and all user/maintainer documents. Keep the `--help` common SUM/CPU
  summaries, `--list` metadata, tests, generated schemas, and documents
  synchronized, and run `make schema-check` (and `make schemas` when generated
  schema output changes). Plot presets such as `idle-lpi`/`sysstat` and CPU
  `idle`/`iowait` depend on uncommon fields, so examples and docs must not
  imply default exports provide them.
- Group-to-row semantics are driven by `column_groups[].enables_cpu_rows` and
  `apply_column_group()`: groups that select CPU rows (`cpu`, `core`, `numa`,
  `freq`, `freq-config`, `idle`, `idle-usage`, `pmu`, `ipc`) add CPU rows, while
  `-S` suppresses CPU/package rows and keeps summary-only fields. `cpu` is the
  CPU-only shortcut, so `-S -s cpu` remains an empty-selection error. Keep the
  `--help` wording, list text footer, JSON note 2, `--list` group metadata, and
  selection tests synchronized; `-a`'s long option is `--with-cpu` and `--all`
  must remain rejected. `-s all` is retained as the full base view with MemBW/raw
  PMU opt-in.
- Custom `-p` lists must not silently append events or start automatic PMU
  discovery; a list containing both literal `cycles` and `instructions`
  (whitespace-tolerant) enables IPC while raw cycles/instructions columns remain
  shown, and single-event or nonliteral lists do not. Keep
  `find_pmu_baseline_events()`, help/list wording, tests, and docs aligned.
- Narrow-terminal hints are emitted once via `diag_info` from text width helpers
  only for interactive TTY automatic headers; pipes/redirection, explicit `-N`,
  and `--quiet-all` stay silent. Do not reduce the default columns; keep the
  reliable `-S -s freq` (or `-S -s summary_freq_mhz,busy_percent`) recipe in
  `--help`, README/man/reference, and the PTY width tests synchronized.
  `-S -s freq,idle` is only a few-LPI-states option: the fixture's 77-column
  result excluded LPI, and eight discovered states make it much wider (~150+
  columns).
- Keep shared metadata single-sourced (field/group tables, probe report fields,
  plot helpers) and split long dispatch/parsing functions before extending
  them; do not add parallel lists that can drift.
