# Core-Boundary Slimming, Ring-3 Extraction & AST Boundary Enforcement Plan (`v5.6.0` -> `v6.0.0`)

- **Status**: `Draft` (Plan Gate PR, pending maintainer approval)
- **Baseline**:
  - `why250/cktir` `main@26cfdc1` (`v5.6.0`, verified `2026-12-22`): `52` Python modules in `src/cktir/`, `11,405 / 11,500` non-blank/non-comment code LOC per `tests/test_v32_architecture_guardrails.py:_nonblank_loc` (`95` LOC hard-cap headroom); `src/cktir/bench.py` (`331` LOC), `src/cktir/external_fetch.py` (`218` LOC), `src/cktir/interop_vlsir.py` (`210` LOC), `src/cktir/layout_constraints.py` (`181` LOC), `src/cktir/sim.py` (`537 / 600` LOC), `src/cktir/measure.py` (`384 / 600` LOC), `src/cktir/cli/_eda.py` (`201 / 250` LOC); `32` CLI commands (`30` top-level + `2` `edit`); `23` total MCP tools (`11` `CORE_MCP_TOOL_NAMES`); `dependencies = []`; `API_VERSION == 2`.
  - `why250/cktir-eda` `main@8ef62d5` (`v0.4.0`, pinned at `aaa98a2` in `why250/cktir/.github/workflows/ci.yml:L117,L171` and `.github/workflows/nightly-signoff.yml:L26,L200`): `12` modules in `src/cktir_eda/`, `dependencies = ["cktir>=5.2.0"]`.
- **Workflow revision**: `why250/cktir@26cfdc1` (`docs/development-workflow.md`)
- **Target repositories and versions**: `why250/cktir-eda` (`v0.5.0`) and `why250/cktir` (`v6.0.0`); `why250/cktir-flow` is unaffected (`API_VERSION == 2` unchanged; strictly 3 repositories in the ecosystem — zero 4th repository created).
- **Objective**: Reclaim `~980` non-blank LOC in `src/cktir/` (`11,405 -> ~10,420` LOC, `52 -> 48` modules), remove all former Ring-3 modules from the shipped `cktir` core wheel by migrating physical layout and VLSIR bridges (`interop_vlsir.py`, `layout_constraints.py`) into `why250/cktir-eda` (`v0.5.0`) and relocating the repository evaluation harness (`bench.py`, `external_fetch.py`) into `benchmarks/` scripts, and enforce the Ring-1 / Ring-2 architectural boundary in executable CI tests (`total_nb <= 10,600` hard cap plus an AST zero-reverse-import guardrail).
- **Related Docs**: [`docs/architecture.md`](../architecture.md), [`docs/development-workflow.md`](../development-workflow.md), [`docs/spec-v0.2.md`](../spec-v0.2.md), [`docs/archive/language-core-focus-and-mcp-tiering-plan.md`](../archive/language-core-focus-and-mcp-tiering-plan.md), [`docs/archive/eda-backends-routing-unification-and-plugin-plan.md`](../archive/eda-backends-routing-unification-and-plugin-plan.md).

---

## 0. Target Architectural End-State (Two-Ring Core, Zero Ring-3 in `src/cktir/`)

`src/cktir/` transitions from a 3-ring package sitting `95` LOC below its `11,500` ceiling to a slim 2-ring zero-dependency package with `~1,080` LOC of headroom vs. today's ceiling (and a ratcheted steady-state cap of `<= 10,600` LOC):

| Layer | `v5.6.0` Baseline (`main@26cfdc1`) | `v6.0.0` Target End-State | Modules & Policy |
|---|---|---|---|
| **Ring 1 — Universal Circuit Language & `@spec` Kernel** | `8,235` LOC (incl. `sim.py`, `measure.py`, `cli/*`, `workbench.py`, `mcp_server.py`, `__init__.py`, `__main__.py`) | `~8,190` LOC (incl. lazy `__getattr__` shims) | Pure IR, zero-hash `semantics` + `G_sig` verification, `1-WL SVS`, target/PDK lowering, SPICE/SKY130/RNL backends, schematic plugin protocol (`API_VERSION == 2`), core `sim` + `raw_parser` + `measure`, thin CLI & MCP (`--profile core`, `11` tools). **Zero eager imports into Ring 2.** |
| **Ring 2 — Scope-Frozen Zero-Dep Analog Design Stdlib** | `2,230` LOC (`8` modules, excluding `layout_constraints.py`) | `2,230` LOC (`8` modules, unchanged) | `gmid.py`, `gmid_sizing.py`, `workbench_opt.py`, `sim_mc.py`, `sim_pex.py`, `measure_extended.py`, `measure_fft.py`, `measure_serdes.py`. Scope-frozen in `src/cktir/` and folded out of `cktir mcp --profile core`; future `numpy`/`scipy`/AI-agent workflows belong in a separate upper-layer package when external dependencies are warranted. |
| **Former Ring 3 — External Bridges & Repo Harness** | `940` LOC (`4` modules in `src/cktir/`) | **`0` LOC** in `src/cktir/` | `interop_vlsir.py` (`210` LOC) + `layout_constraints.py` (`181` LOC) -> `why250/cktir-eda` (`v0.5.0`). `bench.py` (`331` LOC) + `external_fetch.py` (`218` LOC) -> `benchmarks/run_bench.py` + `benchmarks/external_fetch.py`. |
| **Total `src/cktir/`** | **`11,405 / 11,500` LOC (`52` modules)** | **`~10,420 / 10,600` LOC (`48` modules)** | `~980` net LOC reclaimed (`~180` LOC headroom inside ratcheted `10,600` cap); `dependencies = []` unchanged. |

---

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | External EDA/VLSIR format bridges (`391` LOC) still live in core `src/cktir/` | `src/cktir/interop_vlsir.py` (`210` LOC: `VlsirUnavailableError@L40`, `design_to_vlsir_dict@L104`, `vlsir_dict_to_design@L124`, `design_to_vlsir_package@L166`, `vlsir_package_to_design@L209`, `export_vlsir_proto@L236`, `import_vlsir_proto@L245`), `src/cktir/layout_constraints.py` (`181` LOC: `ALIGN_VALID_CONSTRAINTS@L13`, `export_align_constraints@L89`, `validate_align_constraints@L120`, `export_klayout_constraints@L158`, `export_netgen_lvs_bundle@L176`), `src/cktir/__init__.py:L253–267`, and `src/cktir/workbench.py:WorkbenchKernel.export_constraints` (`L265–318`). | Follow the `v5.0.0` `fe546c5` extraction precedent (`XschemBackend`/`KiCadBackend`/`LTspiceBackend`): move both modules into `why250/cktir-eda` (`v0.5.0`), remove them from `src/cktir/`, and delegate cleanly with exit code `2` / `EdaPluginUnavailableError` / MCP `-32002` + `'pip install "cktir[eda]"'` when `cktir-eda` is absent. |
| **G2** | Repository-coupled benchmark harness & catalog (`549` LOC) shipped inside PyPI wheel | `src/cktir/bench.py` (`331` LOC: `_default_benchmarks_root@L21` reaches outside `src/` via `Path(__file__).resolve().parents[2] / "benchmarks"`, `build_subcircuit_catalog@L29`, `query_subcircuit_catalog@L72`, `_run_external_pdk_tasks@L148`, `run_benchmark_suite@L225`, `format_bench_markdown@L336`), `src/cktir/external_fetch.py` (`218` LOC: `resolve_external_file@L55`, `run_external_rf_tasks@L96`), `src/cktir/cli/_eda.py:_cmd_bench@L169` & `_cmd_catalog@L191`, `src/cktir/workbench.py:bench@L481` & `catalog@L486`, and `src/cktir/mcp_server.py:MCP_TOOLS` (`L52–53`, `L191–200`). | Relocate both modules out of `src/cktir/` into repository scripts (`benchmarks/run_bench.py`, `benchmarks/external_fetch.py`, `benchmarks/__init__.py`), drop `bench`/`catalog` CLI subcommands (`32 -> 30`) and `cktir_bench`/`cktir_catalog` MCP tools (`23 -> 21` full tools; `11` `core` tools unchanged), and execute CI/nightly/RF benchmarks directly through `python benchmarks/run_bench.py`. |
| **G3** | Prose-only ring boundaries & eager Ring-2 imports in `sim.py` / `measure.py` | `docs/architecture.md` Section `1.4` defines Ring 1 vs. Ring 2/3 in prose only. `tests/test_v32_architecture_guardrails.py:test_core_loc_budget_and_all_module_caps` (`L45`) still allows `total_nb <= 11500` and has zero AST import-direction checks. `src/cktir/sim.py:L616–628` eagerly imports `sim_mc` and `sim_pex`, and `src/cktir/measure.py:L414–443` eagerly imports `measure_extended`, `measure_fft`, and `measure_serdes` at module load time. | Convert bottom-of-file Ring-2 re-exports in `sim.py` and `measure.py` to lazy module `__getattr__` dispatchers (preserving `from cktir.sim import ...` and `test_v44_extracted_submodules_reexport_identity`), ratchet `total_nb <= 10600`, and add `test_three_ring_boundary_and_zero_reverse_imports()` inspecting AST imports across all pure Ring-1 modules. |
| **G4** | Cross-repo CI pinning, optional-extra metadata & stale docs LOC note | `.github/workflows/ci.yml:L117,L171` and `.github/workflows/nightly-signoff.yml:L26,L200` pin `cktir-eda@aaa98a2` (`v0.4.0`). `pyproject.toml:L38–46` lists `eda = ["cktir-eda>=0.1.0"]` and standalone `vlsir = ["vlsir>=6.0"]` (which would stop pulling `interop_vlsir` once moved). `docs/architecture.md:L136` still cites stale `interop_vlsir.py (291 LOC)`. | Bump `eda = ["cktir-eda>=0.5.0"]` and `vlsir = ["cktir-eda[vlsir]>=0.5.0", "vlsir>=6.0"]` in `pyproject.toml`, update CI/nightly pins to the merged `cktir-eda` `v0.5.0` SHA, and sync `docs/architecture.md`, `docs/spec-v0.2.md`, `README.md`, and `scripts/build_pages.py`. |

---

## 2. Goals, Non-Goals, and Hard Invariants

### Goals
1. Reclaim `~980` non-blank LOC from `src/cktir/` (`11,405 -> ~10,420` LOC, `52 -> 48` modules) and ratchet the hard ceiling from `11,500` to `10,600` LOC.
2. Migrate `interop_vlsir.py` (`210` LOC) and `layout_constraints.py` (`181` LOC) cleanly into `why250/cktir-eda` (`v0.5.0`) with lazy forwarding shims and explicit `pip install "cktir[eda]"` errors in `why250/cktir`.
3. Relocate `bench.py` (`331` LOC) and `external_fetch.py` (`218` LOC) to `benchmarks/run_bench.py` and `benchmarks/external_fetch.py`, preserving exact `$schema: "cktir/bench_report/v2"` and `$schema: "cktir/catalog/v1"` contracts for CI and RF regression baselines.
4. Enforce Ring-1 -> Ring-2 isolation via lazy `__getattr__` re-exports in `sim.py` / `measure.py` and an automated AST import guardrail test in `tests/test_v32_architecture_guardrails.py`.

### Non-Goals
- Do **NOT** create a 4th GitHub repository (`cktir-vlsir`, `cktir-bench`, `cktir-design`, etc.); the ecosystem stays strictly 3 repositories (`why250/cktir`, `why250/cktir-flow`, `why250/cktir-eda`).
- Do **NOT** relocate Ring-2 optional analog-design stdlib modules (`gmid*`, `workbench_opt`, `sim_mc`, `sim_pex`, `measure_extended`, `measure_fft`, `measure_serdes`) during `v6.0.0`; they remain scope-frozen in `src/cktir/` and folded out of `cktir mcp --profile core`.
- Do **NOT** modify `cktir/v0.1` or `cktir/v0.2` IR schemas, `API_VERSION == 2`, `1-WL SVS` semantics, or `why250/cktir-flow`.
- Do **NOT** change the `11` tools in `CORE_MCP_TOOL_NAMES` or add third-party runtime dependencies (`dependencies = []`).

### Hard Invariants & Guardrails
- **Zero Core Runtime Dependencies**: `pyproject.toml` `dependencies = []`, Python `>= 3.11`, Apache-2.0 clean repository.
- **Ratcheted LOC Budget** (`tests/test_v32_architecture_guardrails.py`): After PR-3, `src/cktir/**/*.py` total non-blank/comment LOC `<= 10,600`, per-module `<= 600` LOC, CLI per-module `<= 250` LOC.
- **Zero Reverse Imports**: None of the `27` pure Ring-1 language/protocol modules may import any Ring-2 module; `sim.py` and `measure.py` may have zero top-level imports targeting Ring-2; no module in `src/cktir/` may import `benchmarks`.
- **Full CI Green**: Every implementation PR must pass all required GitHub Actions jobs in its target repository (`test-and-lint` 3.11–3.13, `plugin-matrix-cktir-flow`, `wheel-install-check`) on the pushed head before review/merge.

---

## 3. Execution Matrix & Sequenced PR Specifications

| PR | Repository & Path | Fixes | Depends On | Est. Net LOC (`src/cktir/`) | Risk | CI Impact |
|---|---|---|---|---:|---|---|
| **PR-0 (this PR)** | `why250/cktir` (`Docs` Plan Gate) | Plan Gate | None | `0` | Low | `0s` |
| **PR-1** | `why250/cktir-eda` (`Milestone`, `v0.5.0`) | G1, G4 (EDA side) | PR-0 approval | `0` (`+~395` in `cktir-eda`) | Medium | `+2s` |
| **PR-2** | `why250/cktir` (`Milestone`) | G1, G4 (host side) | PR-1 merged SHA | `-~375` (`~11,030 / 11,500`) | Medium | `+1s` |
| **PR-3** | `why250/cktir` (`Milestone`) | G2, G3, G4 (docs) | PR-2 *(recommended for clean `bench.py` diff)* | `-~585` (`~10,445 / 10,600`) | Medium | `0s` |
| **PR-4** | `why250/cktir` (`Release`, `v6.0.0`) | Release close-out | PR-3 merged & green | `0` | Low | `+0s` (L5 matrix) |

---

### PR-1 (`why250/cktir-eda`, `v0.5.0`): Absorb `interop_vlsir` & `layout_constraints` into `cktir-eda`
- **Fixes Gaps:** `G1`, `G4` (plugin side)
- **Target Files (`why250/cktir-eda`):**
  - `src/cktir_eda/interop_vlsir.py` (new, `~210` LOC — uses only public `cktir.model`)
  - `src/cktir_eda/layout_constraints.py` (new, `~181` LOC — uses only public `cktir.backend:emit_netlist`, `cktir.model`, `cktir.motifs`)
  - `src/cktir_eda/__init__.py` (re-export all 13 symbols below)
  - `pyproject.toml` (bump `version = "0.5.0"`, add `vlsir = ["vlsir>=6.0"]` under `[project.optional-dependencies]`)
  - `tests/test_interop_vlsir.py`, `tests/test_layout_constraints.py` (new self-contained tests)
- **Public Re-Export Contract (`cktir_eda`):**
  - From `cktir_eda.interop_vlsir`: `VLSIR_PRIMITIVES_DOMAIN`, `VlsirUnavailableError`, `design_to_vlsir_dict`, `vlsir_dict_to_design`, `design_to_vlsir_package`, `vlsir_package_to_design`, `export_vlsir_proto`, `import_vlsir_proto`.
  - From `cktir_eda.layout_constraints`: `ALIGN_VALID_CONSTRAINTS`, `export_align_constraints`, `validate_align_constraints`, `export_klayout_constraints`, `export_netgen_lvs_bundle`.
- **Concrete Implementation Steps:**
  1. Port `src/cktir/interop_vlsir.py` and `src/cktir/layout_constraints.py` from `why250/cktir@26cfdc1` into `src/cktir_eda/` without modifying `cktir` core APIs.
  2. Update `VlsirUnavailableError` install hint message to reference `'pip install "cktir[vlsir]"'` (or `'pip install "cktir-eda[vlsir]"'`).
  3. Export all 13 symbols from `src/cktir_eda/__init__.py` (`__all__` sorted alphabetically) and bump `__version__ = "0.5.0"`.
  4. Add `vlsir = ["vlsir>=6.0"]` extra to `pyproject.toml` while keeping `dependencies = ["cktir>=5.2.0"]` so `cktir-eda` remains installable alongside both `v5.x` and `v6.0` hosts.
  5. Port dict/duck-typed protobuf roundtrip tests and ALIGN/KLayout/Netgen LVS constraint tests into `tests/test_interop_vlsir.py` and `tests/test_layout_constraints.py`.
- **Risk & Mitigation:**
  - **Risk:** Circular CI breakage if `why250/cktir` removes the modules before `cktir-eda` publishes them.
  - **Mitigation:** Merge and verify PR-1 on `why250/cktir-eda` Python 3.11–3.13 CI first, then pin that exact merged commit SHA in `why250/cktir` PR-2.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests scripts
  pytest -q
  ```
  - All `3` Python versions (`3.11`, `3.12`, `3.13`) pass `cktir-eda` CI green with zero new third-party runtime dependencies in `[project].dependencies`.

---

### PR-2 (`why250/cktir`): Delegate VLSIR & Physical Layout Constraints to `cktir-eda>=0.5.0`
- **Fixes Gaps:** `G1`, `G4` (host side)
- **Target Files (`why250/cktir`):**
  - Delete `src/cktir/interop_vlsir.py` (`-210` LOC) and `src/cktir/layout_constraints.py` (`-181` LOC)
  - `src/cktir/__init__.py` (add `EdaPluginUnavailableError(ImportError)` and `~12`-LOC `__getattr__` lazy forwarder for the 11 exported VLSIR/constraint symbols)
  - `src/cktir/workbench.py` (`WorkbenchKernel.export_constraints` imports from `cktir_eda.layout_constraints`, raising `EdaPluginUnavailableError` when absent)
  - `src/cktir/cli/_eda.py` (`_cmd_export_constraints` catches `EdaPluginUnavailableError` and exits `2` with `'pip install "cktir[eda]"'`, matching `_cmd_materialize`)
  - `src/cktir/mcp_server.py` (`handle_jsonrpc_request` catches `EdaPluginUnavailableError` and returns JSON-RPC error `-32002` with `data: {"install_hint": 'pip install "cktir[eda]"'}`)
  - `src/cktir/bench.py`, `src/cktir/external_fetch.py` (temporary optional import of `export_align_constraints` returning `0` when `cktir_eda` is absent, until PR-3 relocates both files)
  - `pyproject.toml` (`eda = ["cktir-eda>=0.5.0"]`, `vlsir = ["cktir-eda[vlsir]>=0.5.0", "vlsir>=6.0"]`)
  - `tests/test_packaging_and_docs_hygiene.py:67` (update asserted `eda` extra bound to `["cktir-eda>=0.5.0"]`)
  - `tests/test_v25_migrate_and_vlsir.py`, `tests/test_v26_layout_constraints.py`, `tests/test_external_pdk_corpus.py`, `tests/test_import_spice_pdk.py` (`pytest.importorskip("cktir_eda")` for plugin-backed assertions, matching `fe546c5`)
  - `tests/test_v32_architecture_guardrails.py` (add `test_export_constraints_missing_eda_plugin_exits_with_install_hint`)
  - `.github/workflows/ci.yml` (`L117,L171`: pin PR-1 merged `cktir-eda` SHA; run `tests/test_v25_migrate_and_vlsir.py` and `tests/test_v26_layout_constraints.py` in `plugin-matrix-cktir-flow`), `.github/workflows/nightly-signoff.yml` (`L26,L200`: pin PR-1 merged SHA)
- **Risk & Mitigation:**
  - **Risk:** Existing scripts importing `from cktir import design_to_vlsir_dict` or calling `cktir export-constraints` without `cktir-eda` installed fail with opaque `ModuleNotFoundError`.
  - **Mitigation:** `__getattr__` forwards transparently when `cktir-eda` is installed and raises `EdaPluginUnavailableError` with an explicit `pip install "cktir[eda]"` hint when absent; CLI exits `2` and MCP returns `-32002` consistently with `cktir[schematic]` and `cktir materialize`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -v
  PYTHONPATH=src pytest -q tests/test_v25_migrate_and_vlsir.py tests/test_v26_layout_constraints.py   # in plugin-matrix with cktir-eda@<PR1_SHA>
  ```
  - `src/cktir/interop_vlsir.py` and `src/cktir/layout_constraints.py` removed; net `src/cktir/` LOC drops to `~11,030 / 11,500`.
  - All 4 CI jobs (`docs-and-changes`, `test-and-lint` 3.11–3.13, `plugin-matrix-cktir-flow`, `wheel-install-check`) pass green.

---

### PR-3 (`why250/cktir`): Relocate Benchmark Harness to `benchmarks/`, Enforce AST Ring Guardrails & Ratchet LOC Cap
- **Fixes Gaps:** `G2`, `G3`, `G4` (docs/workflows)
- **Target Files (`why250/cktir`):**
  - Move `src/cktir/bench.py` (`-331` LOC) -> `benchmarks/run_bench.py` and `src/cktir/external_fetch.py` (`-218` LOC) -> `benchmarks/external_fetch.py`, plus empty `benchmarks/__init__.py`
  - `benchmarks/external_rf/check_bindings.py`, `benchmarks/external_rf/check_regression.py`, `benchmarks/external_rf/run_sky130_lf.py` (update imports to `benchmarks.external_fetch` / `benchmarks.run_bench`)
  - `src/cktir/__init__.py` (remove `build_subcircuit_catalog`, `format_bench_markdown`, `query_subcircuit_catalog`, `run_benchmark_suite`)
  - `src/cktir/cli/_eda.py` (remove `_cmd_bench`, `_cmd_catalog`, `bench` and `catalog` parsers; `cli/_eda.py` drops `201 -> ~163 / 250` LOC; total CLI commands `32 -> 30`)
  - `src/cktir/workbench.py` (remove `bench()` and `catalog()` methods)
  - `src/cktir/mcp_server.py` (remove `cktir_bench` and `cktir_catalog` entries and dispatch branches; `MCP_TOOLS` `23 -> 21` full tools; `CORE_MCP_TOOL_NAMES` stays `11` Ring-1 tools)
  - `src/cktir/sim.py` (`L616–628`) and `src/cktir/measure.py` (`L414–443`) — replace eager bottom-of-file Ring-2 imports with lazy module `__getattr__` dispatchers (`sim.py` `537 -> ~518 / 600` LOC; preserves `from cktir.sim import ...` and `test_v44_extracted_submodules_reexport_identity`)
  - `.github/workflows/ci.yml` (`L99,L125,L132,L161,L183`), `.github/workflows/external-rf-bench.yml` (`L215`), `.github/workflows/nightly-signoff.yml` (`L157`) — invoke `python benchmarks/run_bench.py ...` (and `"$tmp/env_host/bin/python" "$root/benchmarks/run_bench.py" ...` inside `wheel-install-check`)
  - Tests: `tests/test_v30_pareto_bench_and_catalog.py`, `tests/test_v31_external_pdk_bench.py`, `tests/test_external_rf_runner.py`, `tests/test_serdes_primitives_and_metrics.py`, `tests/test_ai_infra.py:211` (`len(MCP_TOOLS) == 21`), `examples/mcp_5t_ota_walkthrough/run_walkthrough.py:212` (`tool_count >= 21`)
  - Guardrails: `tests/test_v32_architecture_guardrails.py`
  - Docs & portal: `scripts/build_pages.py:269` (`21`-tool full / `11`-tool core), `benchmarks/README.md`, `README.md`, `docs/architecture.md` (Section `1.4` & Section `5`), `docs/spec-v0.2.md` (VLSIR section noting `cktir[vlsir]` installs `cktir-eda[vlsir]`)
- **CLI Contract (`benchmarks/run_bench.py`):**
  - Default mode: `python benchmarks/run_bench.py --suite {analog_ip,sar_adc,external_pdk,external_rf,all} [--external-dir DIR] [--external-source ID] [--external-cache DIR] [--fetch-external] [--k INT] [--solver {grid,sa,milp}] [--compiler NAME] [--skip-render] [--format {json,markdown}] [--benchmarks-root DIR] [-o PATH]` — identical flags, exit codes (`0`/`1`/`2`), and `$schema: "cktir/bench_report/v2"` output.
  - Subcommand mode: `python benchmarks/run_bench.py catalog [--query STR] [--motif STR] [--suite STR] [--limit INT] [--benchmarks-root DIR]` — identical `$schema: "cktir/catalog/v1"` output.
- **Executable Guardrails (`tests/test_v32_architecture_guardrails.py`):**
  1. Ratchet `assert total_nb <= 10600` (down `-900` LOC from `11,500`).
  2. Update `expected_top` (`28` top-level + `2` `edit` = `30` CLI commands).
  3. Add `test_three_ring_boundary_and_zero_reverse_imports()`:
     - Assert `interop_vlsir.py`, `layout_constraints.py`, `bench.py`, and `external_fetch.py` do **not** exist under `src/cktir/`.
     - Assert **zero** modules in `src/cktir/` import `benchmarks`.
     - Assert none of the `27` pure Ring-1 modules (`model`, `parser`, `fmt`, `expr`, `erc`, `semantics`, `motifs`, `svs`, `index`, `refactor`, `migrate`, `backend`, `backends_eda`, `frontend`, `profiles`, `sdk`, `import_spice`, `import_spice_lex`, `import_spice_pdk`, `spice_partition`, `interop_matrix`, `raw_parser`, `schematic/__init__`, `schematic/api`, `schematic/_audit`, `schematic/_metrics`, `schematic/_plugin`) contain any `ast.Import` or `ast.ImportFrom` targeting the `8` Ring-2 modules (`gmid`, `gmid_sizing`, `workbench_opt`, `sim_mc`, `sim_pex`, `measure_extended`, `measure_fft`, `measure_serdes`).
     - Assert `src/cktir/sim.py` and `src/cktir/measure.py` have zero top-level imports targeting Ring-2 modules.
- **Risk & Mitigation:**
  - **Risk:** `benchmarks/` is not a site-packages module when running `wheel-install-check` from `$tmp`, causing `ModuleNotFoundError` for `benchmarks.external_fetch`.
  - **Mitigation:** `benchmarks/run_bench.py` adds its parent directory (`Path(__file__).resolve().parent.parent`) to `sys.path` or imports siblings relative to `__file__`, and `ci.yml` invokes `"$tmp/env_host/bin/python" "$root/benchmarks/run_bench.py" ...` against the installed wheel without `PYTHONPATH=src`.
  - **Risk:** Lazy `__getattr__` in `sim.py` / `measure.py` breaks identity checks or `dir()` introspection.
  - **Mitigation:** Cache/return the imported module attribute directly from the Ring-2 submodule so `measure.measure_transient_step is measure_extended.measure_transient_step` stays `True` (verified by `test_v44_extracted_submodules_reexport_identity`) and define `__dir__` alongside `__getattr__`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -v
  python benchmarks/run_bench.py --suite all --skip-render --benchmarks-root benchmarks
  python benchmarks/run_bench.py catalog --benchmarks-root benchmarks
  python scripts/build_pages.py
  ```
  - `src/cktir/` holds `48` modules and `<= 10,600` non-blank LOC (expected `~10,445` LOC).
  - `test_three_ring_boundary_and_zero_reverse_imports` passes with zero violations.
  - `external-rf-bench.yml` syntax and `benchmarks/external_rf/check_regression.py` contract pass against `run_bench.py` JSON output.

---

### PR-4 (`why250/cktir`, `v6.0.0` Release Close-Out)
- **Classification:** `Release` (`docs/development-workflow.md` Section 9).
- **Steps:**
  1. Bump `pyproject.toml`, `src/cktir/__init__.py:__version__`, `CHANGELOG.md`, and `README.md` version badge to `6.0.0` (documenting the breaking removal of `cktir bench` / `cktir catalog` CLI subcommands and `cktir_bench` / `cktir_catalog` MCP tools, plus the `cktir[eda]` requirement for `export-constraints` and VLSIR helpers).
  2. Archive this plan from `docs/plans/core-boundary-slimming-and-ring3-extraction-plan.md` to `docs/archive/` (`Status: Completed`).
  3. Record L1–L5 clean wheel verification (`cktir` wheel alone, `cktir` + `cktir-flow@main` + `cktir-eda@v0.5.0`) and await explicit maintainer release authorization before tagging `v6.0.0`.

---

## 4. Quantitative Acceptance Dashboard

| Metric | Baseline (`v5.6.0`, `main@26cfdc1`) | Target (`v6.0.0`) |
|---|---:|---:|
| `src/cktir/` Python modules | `52` | `48` (`-4`) |
| `src/cktir/` non-blank/comment LOC | `11,405` | `~10,420–10,450` (`-955` to `-985`) |
| Guardrail total LOC hard cap | `11,500` | `10,600` (`-900`) |
| Former Ring-3 LOC in `src/cktir/` | `940` | `0` (`-940`) |
| `src/cktir/sim.py` non-blank LOC | `537 / 600` | `~518 / 600` (zero top-level Ring-2 imports) |
| `src/cktir/cli/_eda.py` non-blank LOC | `201 / 250` | `~163 / 250` |
| CLI subcommands (`top + edit`) | `32` (`30 + 2`) | `30` (`28 + 2`) |
| MCP tools (`core` / `full`) | `11 / 23` | `11 / 21` |
| Pure Ring-1 -> Ring-2 AST imports | Unenforced (prose only) | **`0`** (CI-enforced) |
| Core runtime dependencies | `0` (`dependencies = []`) | `0` (`dependencies = []`) |
| GitHub repositories in ecosystem | `3` | `3` |

---

## 5. Risks, Pitfalls & Rollback Order

- **Primary failure mode 1 — Broken external `cktir bench` / `cktir catalog` callers:** Because removing CLI subcommands and MCP tools is a breaking API change, batch it under the `v6.0.0` major release boundary and document the one-line replacement (`python benchmarks/run_bench.py ...`) in `CHANGELOG.md` and `benchmarks/README.md`.
- **Primary failure mode 2 — Missing `cktir-eda` extra during `vlsir` install:** Updating `pyproject.toml` so `vlsir = ["cktir-eda[vlsir]>=0.5.0", "vlsir>=6.0"]` guarantees `pip install "cktir[vlsir]"` still provides all VLSIR helpers out of the box.
- **Primary failure mode 3 — Cross-repo version skew between `cktir` and `cktir-eda`:** `cktir-eda` `v0.5.0` keeps `dependencies = ["cktir>=5.2.0"]` and only depends on public `cktir.model`, `cktir.motifs`, and `cktir.backend:emit_netlist`, so `v0.5.0` works cleanly on both `cktir v5.6.0` and `cktir v6.0.0`.
- **Rollback order:** Revert in strict reverse order if needed (`PR-4` -> `PR-3` -> `PR-2`); `PR-1` in `why250/cktir-eda` is purely additive and safe to leave in place even if `PR-2` is reverted.
