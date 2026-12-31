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
| `make install`, `make uninstall` | Install/remove under `PREFIX` (default `/usr`) |

Use `CROSS_COMPILE=aarch64-linux-gnu-` for cross builds and `O=/path/to/output`
for out-of-tree builds. Tests must pass; host structural/export checks do not
prove ARM telemetry behavior. Validate runtime metrics on the target hardware.

- On ARM64 Linux, run `make test` and `make target-test`; CI runs the release
  suite, analyzer, sanitizer tests, rendering, and target acceptance.
- On a non-ARM host, run host checks with an isolated build
  (`make O=/tmp/armstat-build test`). Target acceptance and NDJSON runtime are
  skipped or unavailable, rendering skips without matplotlib, and terminal
  tests need a working PTY. See the
  [build and validation matrix](docs/REFERENCE.md#build-and-validation).
- Root `armstat`, compiled `tests/test_*` binaries, and `.armstat-*` are ignored
  build outputs. Build with `O=...` or run `make clean`; do not run or link
  stale binaries from the checkout.

## Change Map

Start from the owning file and its metadata table. Full file-level ownership is
in [repository layout and architecture](docs/REFERENCE.md#repository-layout-and-architecture).

| Change | Owning code | Main checks |
|---|---|---|
| Field or column group | [columns.c](src/output/columns.c) (`all_fields[]`), getters in [formatter_values.c](src/output/formatter_values.c), CLI groups in [armstat_cli.c](src/app/armstat_cli.c) (`column_groups[]`) | `test_column_selection.c`, `test_runtime_smoke.c`, `--list -f json` |
| CLI option or validation | [armstat_cli.c](src/app/armstat_cli.c): option table, parser/validators, help | `test_column_selection.c`, `test_cli_smoke.sh`, target tests |
| Probe field | [probe.h](src/app/probe.h) report struct; `probe_fields[]` and collectors in [probe.c](src/app/probe.c) | `test_probe_output.c`, target tests |
| Export format or schema | `src/output/formatter_*`, [armstat_loader.py](scripts/armstat_loader.py), schema in [plot_core.py](scripts/plot_core.py) | `test_plot_loaders.py`, `test_csv_streaming.py`, `test_ndjson_runtime.py` |
| Plot behavior | [plot_core.py](scripts/plot_core.py), [plot_validation.py](scripts/plot_validation.py), [plot_cli.py](scripts/plot_cli.py), [plot_render.py](scripts/plot_render.py); entries [plot_sum.py](scripts/plot_sum.py)/[plot_cpu.py](scripts/plot_cpu.py) | `test_plot_loaders.py`, `test_plot_render.py` |
| Startup or sampling loop | [armstat.c](src/app/armstat.c): phased init helpers and `run_loop` helpers | `test_runtime_smoke.c`, `test_command.c`, `test_target_arm64.sh` |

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
- Extend existing documents before adding Markdown files. README covers usage
  and examples; the reference pair is the single source for architecture,
  formulas, full schemas, exports, plotting, and release validation;
  `man/armstat.8` is the installed CLI manual. Do not copy complete contracts
  into README or man.
- Keep shared metadata single-sourced (field/group tables, probe report fields,
  plot helpers) and split long dispatch/parsing functions before extending
  them; do not add parallel lists that can drift.
