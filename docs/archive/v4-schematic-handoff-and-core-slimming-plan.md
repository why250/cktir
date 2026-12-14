# Schematic Rendering Handoff & Core Slimming Plan (`v3.8.0 – v4.0.1`)

> **Baseline:** `main@fe475ca` (`47` modules in `src/cktir/`, `13,431` non-blank non-comment LOC — `69` LOC below the `13,500` guardrail, `278` pytest tests collected, `37/37` benchmark tasks passing on both `builtin` and `flow` compilers, `SAR_ADC_12bit` top `0/0/0` on both compilers).
> **Objective:** Hand off heavy automatic schematic layout, routing, symbol drawing, and web viewing from `why250/cktir` to `why250/cktir-flow` while retaining the minimal plugin contract and zero-trust SVG connectivity auditor in `cktir`, reducing `src/cktir/` from `13,431` LOC to `~10,700` LOC (`-2,700` LOC).
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/sar12-verification-and-interface-plan.md`](sar12-verification-and-interface-plan.md) · Companion plugin plan `why250/cktir-flow/docs/v0.8-self-contained-renderer-plan.md` (**D1–D4**).

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Dual schematic engine redundancy & LOC ceiling pressure | `src/cktir/schematic/` (`_placement.py` 699, `_routing.py` 618, `_compiler.py` 426, `_stubs.py` 158, `_solvers.py` 96, `_audit.py` 261, `_metrics.py` 114, `_plugin.py` 62, `api.py` 54, `__init__.py` 14) + `symbols.py` (283) + `web_viewer.py` (253) + `render_svg.py` (5) total **3,043 LOC (22.7% of `src/cktir/`)**, leaving only `69` LOC headroom under `13,500`. | Remove embedded layout/routing/symbol/viewer engine (`~2,700` LOC) in `v4.0.0`, keeping `src/cktir/` at `~10,700` LOC (`<= 11,500` guardrail) and zero third-party runtime dependencies. |
| **G2** | Inverted host-plugin boundary | `src/cktir/schematic/api.py` (`API_VERSION = 1`) re-exports internal placement/routing helpers (`GridSlotPlacementSolver`, `HighsMilpPlacementSolver`, `route_net_orthogonal`, `segment_hits_box`, `stagger_y`, `render_device_symbol`, etc.), and `cktir-flow` also imports `cktir.symbols` and `cktir.motifs:build_box_ir`/`SchematicBox`. | Introduce slim `API_VERSION = 2` contract exposing only `SchematicCompilerPlugin`, `CompiledSchematic`, `LayoutMetrics`, `ConnectivityAuditReport`, `audit_svg_connectivity`, and entry-point discovery. |
| **G3** | Hardcoded `builtin` compiler default | `src/cktir/schematic/_plugin.py:get_schematic_compiler` maps `""`/`"default"` unconditionally to `"builtin"`, and `pyproject.toml` has no `[project.optional-dependencies] schematic` extra. | Prefer installed external plugin (`flow`) when `compiler in ("", "default")`; raise explicit `SchematicCompilerUnavailableError` with `pip install "cktir[schematic]"` guidance when no compiler plugin is installed in `v4.0.0`. |
| **G4** | Coupled benchmarks & test suite | `src/cktir/bench.py` and `14` test modules in `tests/` (`test_schematic_compiler.py`, `test_v12_schematic_quality.py`, `test_v15_clean_routing.py`, `test_v07_bus_and_web.py`, etc.) assume `BuiltinSchematicCompiler` and `web_viewer` are always embedded in core. | Split `cktir bench` into core IR/ERC/SVS checks (always available) vs. schematic-rendering checks (plugin-backed); keep contract & auditor tests in `cktir` and relocate layout-engine unit tests to `cktir-flow`. |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **H1** | `v3.8.0` | G2, G3 | None | Flow D1, D2 | `+45` | Low | `+2s` |
| **H2** | `v3.8.1` | G4 | H1 | Flow D2, D3 | `+35` | Medium | `+0s` |
| **H3** | `v4.0.0` | G1, G2, G3 | H1, H2, Flow D1–D4 | None (breaking major) | `-2,700` | High | `-25s` on core job |
| **H4** | `v4.0.1` | G4 | H3 | None | `-20` (net test cleanup) | Low | `-10s` |

## 3. Sequenced PR Specifications

### H1 (`v3.8.0`): Add `API_VERSION = 2` contract, plugin-first dispatch, and `cktir[schematic]` extra
- **Fixes Gap:** `G2`, `G3`
- **Target Files:**
  - `src/cktir/schematic/_plugin.py`
  - `src/cktir/schematic/api.py`
  - `src/cktir/schematic/__init__.py`
  - `pyproject.toml`
  - `tests/test_schematic_compiler.py`
- **Interface & Schema Contracts:**
  - Add `class SchematicCompilerUnavailableError(RuntimeError)` exported from `cktir.schematic` and `cktir.schematic.api`.
  - Update `get_schematic_compiler(name: str = "default") -> SchematicCompilerPlugin`: when `name in ("", "default")`, prefer `"flow"` (or the first non-builtin discovered plugin sorted by name) if installed, falling back to `"builtin"` in `v3.8.x`; if no compiler is registered, raise `SchematicCompilerUnavailableError`.
  - Add `[project.optional-dependencies] schematic = ["cktir-flow>=0.8.0"]` in `pyproject.toml` (keeping `[project] dependencies = []`).
  - Emit `DeprecationWarning` on direct import/call of v1 algorithm re-exports in `cktir.schematic.api` (`route_net_orthogonal`, `GridSlotPlacementSolver`, `HighsMilpPlacementSolver`, `SimulatedAnnealingPlacementSolver`, `render_device_symbol`), while keeping `API_VERSION = 1` intact until `v4.0.0`.
- **Concrete Implementation Steps:**
  1. Add `SchematicCompilerUnavailableError` and plugin-first default resolution in `_plugin.py`.
  2. Add `schematic` extra in `pyproject.toml`.
  3. Add unit tests verifying plugin-first selection, explicit `--compiler builtin` override, and `SchematicCompilerUnavailableError` when the registry is empty.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT delete any `builtin` compiler module or break `cktir-flow 0.7.0` in `v3.8.x`.
  - Preserve all 22 MCP tool names, `v0.1`/`v0.2` IR compatibility, and `<= 13,500` LOC guardrail (`+45` fits within the `69` LOC headroom).
- **Risk & Mitigation:**
  - **Risk:** Switching default compiler from `builtin` to `flow` when `cktir-flow` is installed could change existing host test expectations in environments with both packages installed.
  - **Mitigation:** Tests explicitly targeting `builtin` pass `compiler="builtin"`; `cktir info` reports both registered compilers and active default clearly.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  python -m pytest -q tests/test_schematic_compiler.py tests/test_v32_architecture_guardrails.py
  cktir bench --suite all --compiler builtin
  ```
  - `src/cktir/` LOC `<= 13,500`; `0` hard-gate violations; plugin-first and empty-registry error tests pass.

### H2 (`v3.8.1`): Decouple `cktir bench` and CLI rendering paths from embedded `builtin`
- **Fixes Gap:** `G4`
- **Target Files:**
  - `src/cktir/bench.py`
  - `src/cktir/cli.py`
  - `src/cktir/mcp_server.py`
  - `src/cktir/workbench.py`
  - `tests/test_v30_pareto_bench_and_catalog.py`
- **Interface & Schema Contracts:**
  - `run_benchmark_suite(..., skip_render: bool = False)` and CLI `cktir bench --skip-render` (runs ERC, SVS, netlist emission, and catalog checks without requiring a schematic compiler plugin).
  - `cktir render`, `cktir bench` (without `--skip-render`), and MCP `render_schematic` catch `SchematicCompilerUnavailableError` and return a structured error message directing users to `pip install "cktir[schematic]"` (CLI exit code `2`).
- **Concrete Implementation Steps:**
  1. Route all `compile_schematic` calls in `bench.py`, `cli.py`, `workbench.py`, and `external_fetch.py` cleanly through `get_schematic_compiler`.
  2. Add `--skip-render` mode to `cktir bench` so zero-dep core CI can validate all 37 benchmarks for IR/ERC/SVS independently of schematic rendering.
  3. Add unit tests mocking an empty compiler registry to verify exit code `2` and structured MCP JSON-RPC error responses.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT remove `BuiltinSchematicCompiler` yet.
  - Preserve exact MCP tool names and JSON schema fields.
- **Risk & Mitigation:**
  - **Risk:** Silent fallback hiding missing plugin in CI.
  - **Mitigation:** `--skip-render` must be explicitly opted into; omitting it without a compiler always fails with exit code `2`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  python -m pytest -q tests/test_v30_pareto_bench_and_catalog.py tests/test_v10_workbench_gmid_mcp.py
  cktir bench --suite all --skip-render
  ```
  - All 37 benchmarks pass `--skip-render` with `0` ERC/SVS failures; empty-registry CLI exits `2`.

### H3 (`v4.0.0`): Remove embedded schematic layout/routing engine and publish `API_VERSION = 2`
- **Fixes Gap:** `G1`, `G2`, `G3`
- **Target Files:**
  - **Delete:** `src/cktir/schematic/_placement.py`, `src/cktir/schematic/_routing.py`, `src/cktir/schematic/_stubs.py`, `src/cktir/schematic/_solvers.py`, `src/cktir/schematic/_compiler.py`, `src/cktir/symbols.py`, `src/cktir/web_viewer.py`, `src/cktir/render_svg.py`
  - **Slim/Update:** `src/cktir/schematic/api.py`, `src/cktir/schematic/__init__.py`, `src/cktir/schematic/_plugin.py`, `src/cktir/motifs.py` (remove `SchematicBox`/`build_box_ir`, keep `Motif`/`detect_motifs`/`classify_rails`), `src/cktir/__init__.py`, `pyproject.toml`, `tests/test_v32_architecture_guardrails.py`
- **Interface & Schema Contracts:**
  - `cktir.schematic.api.API_VERSION = 2`, exporting strictly:
    - `API_VERSION`, `SCHEMATIC_COMPILER_ENTRY_POINT_GROUP`, `SchematicCompilerPlugin`, `SchematicCompilerUnavailableError`, `CompiledSchematic`, `LayoutMetrics`, `ConnectivityAuditReport`, `audit_svg_connectivity`, `parse_svg_path_segments`, `compile_schematic`, `render_module_svg`, `discover_schematic_compilers`, `get_schematic_compiler`, `list_schematic_compilers`, `register_schematic_compiler`.
  - Remove `builtin = "cktir.schematic:BuiltinSchematicCompiler"` entry point from `pyproject.toml`.
  - Bump `pyproject.toml:project.version` and `src/cktir/__init__.py:__version__` to `"4.0.0"`.
  - Tighten `tests/test_v32_architecture_guardrails.py` core LOC ceiling from `13,500` to `11,500`.
- **Concrete Implementation Steps:**
  1. Confirm `why250/cktir-flow` **D1–D4** (`v0.8.0`) are merged and pass with zero imports of deleted modules.
  2. Delete the 8 embedded rendering/viewer modules and trim `SchematicBox`/`build_box_ir` from `motifs.py`.
  3. Keep `compile_schematic(module, *, compiler="default", ...)` and `render_module_svg(...)` as thin dispatchers delegating to `get_schematic_compiler(compiler)` and running `audit_svg_connectivity`.
  4. Update `.github/workflows/ci.yml`: `test-and-lint` runs zero-dep core tests + `cktir bench --suite all --skip-render`; `plugin-matrix-cktir-flow` and `wheel-install-check` install `cktir[schematic]` (`cktir-flow>=0.8.0`) and run `cktir bench --suite all --compiler flow` + `audit_sar12_top.py --compiler flow --strict`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT remove `audit_svg_connectivity` (`src/cktir/schematic/_audit.py`) — the host remains the independent zero-trust geometry auditor.
  - Do NOT add any runtime dependency to `[project] dependencies = []`.
- **Risk & Mitigation:**
  - **Risk:** Downstream users upgrading to `4.0.0` without `cktir-flow` lose `cktir render`.
  - **Mitigation:** Major semver bump (`4.0.0`), release notes with migration command (`pip install "cktir[schematic]"`), and explicit `SchematicCompilerUnavailableError` message at runtime.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  python -m pytest -q tests/test_v32_architecture_guardrails.py tests/test_flow_bridge_integration.py
  cktir bench --suite all --skip-render
  cktir bench --suite all --compiler flow
  python benchmarks/external_pdk/audit_sar12_top.py --compiler flow --strict --out "$(mktemp -d)"
  ```
  - `src/cktir/` LOC `<= 11,500` (target `~10,700`); `API_VERSION == 2`; `cktir` standalone installs with zero dependencies; paired `cktir-flow` passes `37/37` + strict SAR12 top `0/0/0`.

### H4 (`v4.0.1`): Rebalance test suite and benchmark docs after handoff
- **Fixes Gap:** `G4`
- **Target Files:**
  - `tests/test_schematic_compiler.py` (keep plugin contract, mock-compiler dispatch, and `_audit.py` true-short/open/floating-port mutation tests)
  - Remove or mark `@pytest.mark.skipif` / relocate `builtin`-only layout tests (`test_v12_schematic_quality.py`, `test_v15_clean_routing.py`, `test_v07_bus_and_web.py`, `test_schematic_rf_taps.py`) once mirrored in `cktir-flow` (D4)
  - `README.md`, `benchmarks/external_pdk/audit_sar12_top.py` (default `--compiler flow`)
- **Interface & Schema Contracts:**
  - Host `pytest` passes 100% in a clean zero-dep environment without `cktir-flow` installed, with zero unexpected skips on core IR/sim/ERC/SVS/audit tests.
- **Concrete Implementation Steps:**
  1. Verify every deleted layout-quality assertion has an equivalent test in `why250/cktir-flow` (D4) before removing from `cktir`.
  2. Update `README.md` architecture diagram and installation instructions (`pip install cktir` vs `pip install "cktir[schematic]"`).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT reduce test coverage on SPICE import/export, ngspice simulation, FFT/AC measurement, ERC, SVS, or `_audit.py`.
- **Risk & Mitigation:**
  - **Risk:** Accidental coverage drop during test migration.
  - **Mitigation:** Cross-check test case inventory 1-to-1 against `cktir-flow` D4 PR before deleting any host test file.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests benchmarks/external_pdk
  python -m pytest -q
  ```
  - 100% pass in standalone zero-dep host venv AND in paired `cktir[schematic]` venv.

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@fe475ca`) | Target After Plan (`v4.0.1`) |
|---|---|---|
| `src/cktir/` non-blank non-comment LOC | `13,431` (`69` below cap) | **`~10,700`** (`<= 11,500` new guardrail) |
| `src/cktir/` schematic/viewer LOC | `3,043` (`22.7%`) | **`~400`** (`_plugin.py` + `_metrics.py` + `_audit.py` + `api.py`) |
| Maintained automatic routing engines | `2` (`builtin` + `flow`) | **`1`** (`cktir-flow` only) |
| Host runtime third-party dependencies | `0` | **`0`** (`cktir[schematic]` optional) |
| `cktir.schematic.api.API_VERSION` | `1` (exports private solver/router helpers) | **`2`** (protocol + dataclasses + auditor only) |
| 37-task benchmark suite | `37/37` `builtin` + `37/37` `flow` | `37/37` core `--skip-render` + `37/37` `flow` |
| `SAR_ADC_12bit` strict top audit (`flow`) | `0/0/0`, `stubs=53`, `bends=26` | **`0/0/0`**, `stubs<=53`, `hard_gates_passed=true` |

## 5. Roadmap Handoff & LOC Budget Check
- **Cross-Repo Ordering:** Start **H1** and **H2** in parallel with `cktir-flow` **D1–D3**; merge **D4** (`cktir-flow v0.8.0`) before **H3** (`cktir v4.0.0`); finish with **H4** (`cktir v4.0.1`).
- **LOC Budget:** Steady-state `src/cktir/` drops from `13,431` LOC to `~10,700` LOC (well below both the existing `13,500` limit and the new `11,500` limit), with zero third-party runtime dependencies preserved.
