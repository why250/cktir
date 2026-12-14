# CLI Modularization & Core Slimming Plan (`v4.3.2 -> v4.4.0`)

> **Baseline:** `main@bea010b` (`40` Python files in `src/cktir/`, `11,447` non-blank/non-comment LOC against the `11,500` hard ceiling, `3` modules near the `750` LOC per-module cap: `src/cktir/cli.py` at `747`, `src/cktir/measure.py` at `709`, `src/cktir/import_spice.py` at `688`; `281` pytest tests collected, `ruff check src tests` clean, `cktir==4.3.2` live on PyPI).
> **Objective:** Relieve the `747 / 750` per-module ceiling and `11,447 / 11,500` total LOC pressure by modularizing `cli.py` into a `src/cktir/cli/` package, extracting clean sub-modules from `measure.py` and `import_spice.py`, deduplicating CLI boilerplate for a net LOC reduction (`<= 11,350` LOC), tightening the per-module guardrail from `750` to `<= 600` LOC (matching `cktir-flow`), and codifying a non-breaking plugin-extraction decision gate for `v5.0`.
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/architecture.md`](architecture.md) · [`docs/pypi-release-and-metadata-hygiene-plan.md`](pypi-release-and-metadata-hygiene-plan.md) · [`docs/archive/v4-schematic-handoff-and-core-slimming-plan.md`](archive/v4-schematic-handoff-and-core-slimming-plan.md).

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Monolithic `cli.py` at hard cap | `src/cktir/cli.py` is `747 / 750` non-blank/comment LOC (`3` lines left): packs `30` subcommands, `29` `_cmd_*` handlers (`L23–L594`), and a `263`-line `build_parser()` (`L597–L859`), repeating `json.dumps(` (`25x`), `file=sys.stderr` (`20x`), `load_design(` (`9x`), and `if not design.ok:` (`5x`). | Package `src/cktir/cli/` (`__init__.py`, `__main__.py`, `_common.py`, `_ir.py`, `_sim.py`, `_measure.py`, `_eda.py`) with every file `<= 250` LOC, shared JSON/error/loader helpers reducing net CLI LOC by `>= 90` lines, and full compatibility for `cktir.cli:main` and `python -m cktir.cli`. |
| **G2** | Oversized `measure.py` mixing 3 domains | `src/cktir/measure.py` is `709 / 750` LOC (`41` lines left): combines `@spec` verdict evaluation (`SpecVerdict`, `evaluate_specs`, `L47–L251`), AC/DC measurement (`L254–L411`), and extended transient/noise/PSRR/CMRR/MC-offset measurements (`TransientStepMetrics`..`compute_mc_offset_stats`, `L419–L808`), while FFT (`measure_fft.py`, `205` LOC) and SerDes (`measure_serdes.py`, `282` LOC) are already separate modules. | Extract extended analog measurements (`L419–L808`) into `src/cktir/measure_extended.py` (`<= 380` LOC) with 100% backward-compatible re-exports in `src/cktir/measure.py` (`<= 420` LOC). |
| **G3** | Oversized `import_spice.py` mixing lexing & lowering | `src/cktir/import_spice.py` is `688 / 750` LOC (`62` lines left): combines `StatementEntry`/`StatementLedger`, line preprocessing, and SPICE source-expression parsing (`L35–L329`) with element parsing and hierarchical `.subckt` lowering (`L332–L760`). | Extract lexical preprocessing, `StatementEntry`/`StatementLedger`, and `_parse_source_terms` into `src/cktir/import_spice_lex.py` (`<= 280` LOC) with 100% re-exports in `src/cktir/import_spice.py` (`<= 450` LOC). |
| **G4** | Loose per-module guardrail & tight total LOC headroom | `tests/test_v32_architecture_guardrails.py:test_core_loc_budget_and_all_module_caps` enforces `<= 750` LOC/module and `<= 11,500` total LOC (`11,447` today, only `53` lines free), and `tests/test_v32_architecture_guardrails.py` does not verify `python -m cktir.cli` or the 30-subcommand registry. | Tighten per-module cap to **`<= 600` LOC** across all `src/cktir/**/*.py` (largest remaining module `backend_xschem.py` is `562` LOC), reduce steady-state total LOC to `<= 11,350` (`>= 150` LOC headroom), add CLI package/subcommand regression test, and document the `v5.0` plugin extraction trigger (`> 11,350` LOC). |

### Current Core LOC Breakdown (`main@bea010b`, `11,447` LOC)

| Subsystem | Modules | Non-Blank/Comment LOC | Share |
|---|---|---:|---:|
| Core IR, ERC, SVS, Format, Migrate, Refactor, Index, Motifs, Schematic Contract | 14 files (`model.py`..`schematic/`) | `2,864` | `25.0%` |
| Simulation, PDK, `gm/Id`, PEX, MC, Constraints | 8 files (`sim.py`, `sdk.py`, `gmid.py`, ...) | `2,405` | `21.0%` |
| Workbench, Optimizer, MCP, CLI, Bench | 6 files (`cli.py`, `workbench.py`, `bench.py`, ...) | `2,276` | `19.9%` |
| EDA Backends & VLSIR Interop | 4 files (`backend.py`, `backends_eda.py`, `backend_xschem.py`, `interop_vlsir.py`) | `1,578` | `13.8%` |
| Measurements (AC, Extended, FFT, SerDes) | 3 files (`measure.py`, `measure_fft.py`, `measure_serdes.py`) | `1,196` | `10.4%` |
| SPICE Import & Partition | 3 files (`import_spice.py`, `import_spice_pdk.py`, `spice_partition.py`) | `1,128` | `9.9%` |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. Net LOC | Risk | CI Impact |
|---|---|---|---|---|---:|---|---|
| **S1** | `v4.4.0` prep | G1 | None | S2, S3 | `-100` to `-140` | Medium | `0s` (existing CLI suite) |
| **S2** | `v4.4.0` prep | G2 | None | S1, S3 | `-10` to `+15` | Low | `0s` |
| **S3** | `v4.4.0` prep | G3 | None | S1, S2 | `-10` to `+15` | Low | `0s` |
| **S4** | `v4.4.0` | G4 | S1, S2, S3 | None | `0` runtime (`+35` test) | Low | `< 2s` |

## 3. Sequenced PR Specifications

### S1 (`v4.4.0` prep): Modularize `src/cktir/cli.py` into `src/cktir/cli/` Package
- **Fixes Gap:** `G1`
- **Target Files:**
  - Remove `src/cktir/cli.py`
  - Create `src/cktir/cli/__init__.py` (`build_parser`, `main`)
  - Create `src/cktir/cli/__main__.py` (`raise SystemExit(main())`)
  - Create `src/cktir/cli/_common.py` (`_load_or_fail`, `_emit_json`, `_fail`, `_write_output`)
  - Create `src/cktir/cli/_ir.py` (`validate`, `netlist`, `fmt`, `index`, `svs`, `edit`, `set-device`, `rename-net`, `import-spice`, `migrate`, `info`)
  - Create `src/cktir/cli/_sim.py` (`sim`, `sim-batch`, `mc`, `pex-delta`, `char-pdk`, `size`, `simulators`, `audit`)
  - Create `src/cktir/cli/_measure.py` (`measure`, `measure-adc`, `measure-serdes`)
  - Create `src/cktir/cli/_eda.py` (`render`, `materialize`, `export-constraints`, `plugin-check`, `bench`, `catalog`, `mcp`, `serve`)
- **Interface & CLI Contracts:**
  - `cktir.cli.main(argv: list[str] | None = None) -> int` and `cktir.cli.build_parser() -> argparse.ArgumentParser` remain importable from `cktir.cli`.
  - `python -m cktir.cli <subcommand>` works identically via `src/cktir/cli/__main__.py` (required by `tests/test_import_spice_pdk.py:190` and `tests/test_serdes_primitives_and_metrics.py:218,363`).
  - `pyproject.toml:[project.scripts]` (`cktir = "cktir.cli:main"`) stays unchanged.
  - All `30` subcommands, flags, exit codes, stdout JSON payloads, and stderr diagnostics remain byte-for-byte compatible.
- **Concrete Implementation Steps:**
  1. Extract shared helpers into `_common.py`: `_fail(msg: str, code: int = 1) -> int`, `_emit_json(payload: Any, out: str | None = None) -> int`, `_load_or_fail(path: str, strict: bool = False)` to eliminate repeated `load_design` / `json.dumps` / `sys.stderr` blocks across the `29` handlers.
  2. Move each command group's handlers and `register(subparsers)` function into `_ir.py`, `_sim.py`, `_measure.py`, and `_eda.py`.
  3. Wire `build_parser()` in `src/cktir/cli/__init__.py` to invoke each group's `register(subparsers)` in deterministic order and expose `main()`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT rename, remove, or change defaults of any CLI subcommand or flag.
  - Do NOT introduce third-party CLI libraries (`click`, `typer`, etc.); stay pure stdlib `argparse`.
- **Risk & Mitigation:**
  - **Risk:** Replacing `cli.py` with package `cli/` breaks `python -m cktir.cli` if `__main__.py` is omitted, or changes subcommand registration order/help output.
  - **Mitigation:** Include `src/cktir/cli/__main__.py` and verify every test importing `from cktir.cli import main` plus subprocess `python -m cktir.cli` calls in the full `281`-test suite.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  python -m cktir.cli info
  ```
  - Every file in `src/cktir/cli/` has `<= 250` non-blank/comment LOC.
  - Net LOC across `src/cktir/cli/` is `<= 650` (saving `>= 97` LOC vs. `747`).
  - All `281` tests pass with `0` failures.

### S2 (`v4.4.0` prep): Extract Extended Analog Measurements from `src/cktir/measure.py`
- **Fixes Gap:** `G2`
- **Target Files:**
  - `src/cktir/measure.py`
  - `src/cktir/measure_extended.py` (new)
  - `tests/test_v32_architecture_guardrails.py` (add re-export assertions for moved symbols)
- **Interface & Re-Export Contracts:**
  - Move `TransientStepMetrics`, `_interp_crossing_time`, `measure_transient_step`, `measure_transient_pulse`, `NoiseMetrics`, `_integrate_noise_spectrum`, `_interp_at_freq`, `measure_noise`, `RejectionMetrics`, `measure_psrr_cmrr`, and `compute_mc_offset_stats` into `src/cktir/measure_extended.py`.
  - Re-export all moved public symbols unconditionally from `src/cktir/measure.py` (matching existing `measure_fft.py` and `measure_serdes.py` conventions).
- **Non-Goals & Compatibility Guardrails:**
  - Zero numerical or behavioral changes to any measurement formula, dataclass field, or `@spec` verdict logic.
- **Risk & Mitigation:**
  - **Risk:** Circular import between `measure.py` and `measure_extended.py` over `_find_var_series` / `_as_real_series`.
  - **Mitigation:** Keep `measure_extended.py` importing only low-level series helpers from `measure.py` (or place shared series helpers above the bottom re-export block in `measure.py`, matching how `measure_fft.py` is structured).
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v06_measure_and_import.py tests/test_v24_open_pdk_and_extended_metrics.py tests/test_v32_architecture_guardrails.py
  ```
  - `src/cktir/measure.py <= 420` LOC and `src/cktir/measure_extended.py <= 380` LOC.
  - `0` test failures and `0` broken re-exports.

### S3 (`v4.4.0` prep): Extract SPICE Lexical & Source-Expression Parser from `src/cktir/import_spice.py`
- **Fixes Gap:** `G3`
- **Target Files:**
  - `src/cktir/import_spice.py`
  - `src/cktir/import_spice_lex.py` (new)
  - `tests/test_v32_architecture_guardrails.py` (add re-export assertions for `StatementEntry`, `StatementLedger`)
- **Interface & Re-Export Contracts:**
  - Move `StatementEntry`, `StatementLedger`, `_strip_inline_spice_comment`, `_normalize_spaced_kv`, `_extract_xschem_port_dirs`, `_preprocess_spice_lines`, `_is_sandbox_safe_include`, `_split_source_parens`, and `_parse_source_terms` into `src/cktir/import_spice_lex.py`.
  - Re-export `StatementEntry` and `StatementLedger` (and any private helpers referenced by tests) from `src/cktir/import_spice.py`.
- **Non-Goals & Compatibility Guardrails:**
  - Zero changes to SPICE parsing semantics, PDK device lowering (`import_spice_pdk.py`), statement ledger schema, or `0/71` SerDes unresolved count.
- **Risk & Mitigation:**
  - **Risk:** Unit tests importing private helpers like `_strip_inline_spice_comment` or `_parse_source_terms` directly from `cktir.import_spice`.
  - **Mitigation:** Grep `tests/` for all `import_spice` imports before moving and re-export every referenced symbol in `src/cktir/import_spice.py`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v06_measure_and_import.py tests/test_import_spice_pdk.py tests/test_serdes_primitives_and_metrics.py tests/test_v32_architecture_guardrails.py
  ```
  - `src/cktir/import_spice.py <= 460` LOC and `src/cktir/import_spice_lex.py <= 280` LOC.
  - `0` test failures.

### S4 (`v4.4.0` release): Tighten Module Guardrail (`<= 600` LOC), Add CLI Registry Test & Document `v5.0` Plugin Gate
- **Fixes Gap:** `G4`
- **Target Files:**
  - `tests/test_v32_architecture_guardrails.py`
  - `docs/architecture.md`
  - `pyproject.toml`, `src/cktir/__init__.py`, `README.md`, `CHANGELOG.md` (bump `v4.4.0`)
- **Guardrail & Decision-Gate Contracts:**
  - Update `tests/test_v32_architecture_guardrails.py:test_core_loc_budget_and_all_module_caps` per-module cap from `750` -> **`600`** LOC while keeping total cap `<= 11,500` LOC.
  - Add `test_cli_package_subcommands_and_module_entrypoint()` verifying `build_parser()` registers all `30` subcommands and `python -m cktir.cli info` exits `0`.
  - Document in `docs/architecture.md` the **`v5.0` Plugin Extraction Trigger**: do NOT split additional packages while total core LOC stays `<= 11,350`; if future features push `src/cktir/` above `11,350`, extract optional domain packs in priority order via `entry_points`:
    1. `interop_vlsir.py` (`291` LOC) -> optional `cktir-vlsir` bridge
    2. `measure_serdes.py` (`282` LOC) + `external_fetch.py` (`218` LOC) -> optional `cktir-rf-bench` plugin
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT extract `interop_vlsir.py`, `measure_serdes.py`, or `external_fetch.py` in `v4.4.0` (avoids premature multi-repo CI/PyPI overhead).
  - Preserve `cktir.schematic.api.API_VERSION == 2` and full compatibility with `cktir-flow==0.8.2`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  python -m build && twine check dist/*
  ```
  - Every `src/cktir/**/*.py` file has `<= 600` LOC (largest file `backend_xschem.py = 562` LOC).
  - Total `src/cktir/` non-blank/comment LOC `<= 11,350` (`>= 150` LOC headroom under `11,500`).
  - `>= 283` pytest tests passing, `0` failures, `0` third-party runtime dependencies.

## 4. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`main@bea010b`) | Target After Plan (`v4.4.0`) |
|---|---|---|
| Total `src/cktir/` non-blank/comment LOC | `11,447 / 11,500` (`53` headroom) | `<= 11,350 / 11,500` (`>= 150` headroom) |
| Per-module hard guardrail | `<= 750` LOC | **`<= 600` LOC** (aligned with `cktir-flow`) |
| Largest module (`cli.py` -> `backend_xschem.py`) | `747` LOC (`cli.py`) | `<= 562` LOC (`backend_xschem.py`) |
| `cli` largest file | `747` LOC (monolithic `cli.py`) | `<= 250` LOC (`src/cktir/cli/*.py`) |
| `measure.py` / `import_spice.py` LOC | `709` / `688` LOC | `<= 420` / `<= 460` LOC |
| `pytest` passing (`ruff` clean) | `281` collected | `>= 283` passed (`0` failures) |
| Third-party runtime dependencies | `0` | `0` |

## 5. Roadmap Handoff & LOC Budget Check

- **Downstream Unblock:** Eliminates the `747 / 750` CLI wall and `709`/`688` module bottlenecks without breaking any user-facing command, import path, or `cktir-flow==0.8.2` contract, clearing runway for Phase 3 (AI-Native MCP end-to-end showcase and `cktir-flow` standalone SPICE-to-SVG / static HTML viewer workflow).
- **LOC Budget:** Projected steady-state `src/cktir/` LOC drops from **`11,447` -> `~11,310` (`<= 11,350 <= 11,500`)**, with every module under **`<= 600` LOC** and zero third-party runtime dependencies.
