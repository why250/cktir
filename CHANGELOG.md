# Changelog

All notable changes to **CktIR** are documented in this file.

## [Unreleased]

### Added & Improved
- **CMOS Schematic Host Contracts & Audit Hardening (`#145`, `#156`, `#157`):** Added host contracts S1–S4, `<tspan>` recursive text parsing, anti-spoofing `_vis_label`, theme-neutral SVG wire/device classes, and single-ground unmarked `ground-flag`/`rail ground` binding in `audit_svg_connectivity`.
- **Subspace Semantic Diff, SerDes Triage & PR Review Action (`#148`, `#149`, `#151`, `#153`, `#154`):** Added `cktir diff` subspace stratification (`ΔE`/`ΔM`/`ΔT`), `run_serdes_level1_triage.py`, and `.github/workflows/cktir-pr-review.yml` (with opt-in Channel 2 visual diff and Channel 3 `@spec` delta).
- **Workflow & Cross-Repo CI/Docs Alignment (`#155`, `#158`, `#159`):** Stratified serial vs. Wave-DAG milestone rules in `docs/development-workflow.md`, updated `plugin-matrix-cktir-flow` and `nightly-external-pdk-signoff` tests for `cktir-flow`'s pure $10\mathbb{Z}^2$ single kernel (mV DC OP badges, theme-neutral `.wire` paths, compact sketch utilization), and synced cross-repo ecosystem docs, Touchstone 1–4 status, and Ring-1 LOC figures.

## [6.0.0] - 2026-12-22

### Breaking Changes
- **Removed `cktir bench` and `cktir catalog` CLI subcommands** (`32 -> 30` commands) and **`cktir_bench` / `cktir_catalog` MCP tools** (`23 -> 21` full tools; `11` `CORE_MCP_TOOL_NAMES` unchanged), along with `WorkbenchKernel.bench()` / `WorkbenchKernel.catalog()` and top-level `cktir` bench/catalog re-exports (`PR #135`).
  - **Migration:** Run `python benchmarks/run_bench.py --suite all --skip-render --benchmarks-root benchmarks` and `python benchmarks/run_bench.py catalog --benchmarks-root benchmarks` (exact same flags, exit codes, and `$schema: "cktir/bench_report/v2"` / `"cktir/catalog/v1"` outputs).
- **Externalized VLSIR & Layout Constraints to `cktir-eda>=0.5.0` (`PR #134`, `why250/cktir-eda#19`):**
  - `src/cktir/interop_vlsir.py` and `src/cktir/layout_constraints.py` moved into `why250/cktir-eda` (`v0.5.0`).
  - Top-level `cktir` re-exports remain lazy-forwarded when `cktir[eda]` is installed; without it, accessing them raises `EdaPluginUnavailableError(ImportError)`, `cktir export-constraints` exits with code `2`, and MCP `cktir_export_constraints` returns JSON-RPC `-32002` with `pip install "cktir[eda]"` instructions.
  - `pyproject.toml` extras updated: `eda = ["cktir-eda>=0.5.0"]`, `vlsir = ["cktir-eda[vlsir]>=0.5.0", "vlsir>=6.0"]`.

### Changed & Architecture Guardrails
- **Two-Ring Slimmed Core (`48` modules, `~10,455` non-blank LOC, `0` runtime dependencies):**
  - Replaced the flat LOC cap with per-ring budgets in `tests/test_v32_architecture_guardrails.py`: `Ring-1 <= 9,240` LOC (`> 1,000` LOC dedicated language-core headroom), scope-frozen `Ring-2 <= 2,260` LOC, package total `<= 11,500` LOC; bumped CI and nightly `cktir-eda` pin to `fc62a1d` (`why250/cktir-eda#21`, absorbing `flow-rnl` and `flow-canvas` exporters).
  - Converted bottom-of-file Ring-2 re-exports in `src/cktir/sim.py` and `src/cktir/measure.py` to lazy `__getattr__` + `__dir__` dispatchers (zero top-level Ring-2 imports while preserving symbol identity).
  - Added CI-enforced AST guardrail `test_three_ring_boundary_and_zero_reverse_imports()` verifying zero Ring-3 modules in `src/cktir/`, zero `benchmarks` imports in `src/cktir/`, and zero Ring-1 -> Ring-2 imports across all `27` pure Ring-1 modules.
- Archived `docs/archive/core-boundary-slimming-and-ring3-extraction-plan.md` (`Status: Completed`).

## [5.6.0] - 2026-12-21

### Added
- **Language-Core Focus, Three-Ring Boundary & Unified Target Lowering (`PR #128`, `PR #129`):**
  - Codified the Three-Ring in-repo boundary and vertical domain-expansion freeze in `docs/architecture.md` (Section `1.4`) and archived the completed plan at `docs/archive/language-core-focus-and-mcp-tiering-plan.md`.
  - Bridged `TargetProfile` (`src/cktir/profiles.py`) and `DomainManifest` (`src/cktir/sdk.py`) with `TargetProfile.pdk_manifest`, `resolve_manifest()`, `validate_target_profile()`, and `apply_target_profile(..., fold_geometry=True)` (non-destructive `w`/`nf`/`m`/default-bulk folding), while preserving distinct GF180MCU default model strings.
  - Refactored `src/cktir/interop_vlsir.py:vlsir_dict_to_design` to construct AST objects directly and compacted built-in open-PDK manifest presets in `src/cktir/sdk.py` (`-80` net LOC).
- **HDL-Grade `instances` Bus-Slice Bindings, Instance Arrays & First-Class `"kind": "blackbox"` (`PR #130`):**
  - Added `"blackbox"` to `schemas/cktir-v0.2.schema.json`, `parser.py`, `erc.py` (`NONEMPTY_BLACKBOX` error on non-empty bodies; skips `UNUSED_PORT`), `index.py`, and `backend.py:SpiceBackend` (`* External blackbox: <MOD>`, preserving legacy `hints.blackbox` `.subckt` stubs on `kind="module"`).
  - Upgraded `parser.py:_expand_instance_array` to expand port-slice bindings (`B_P<0:7>=B_P<0:7>`, scalar broadcast `EN<0:1>=VDD`) and arrayed instances (`X<0:N>`) with strict `BUS_WIDTH_MISMATCH` and `DUPLICATE_INSTANCE_PIN` checks while keeping flat scalar `Instance.pin_bindings` AST compatibility.
  - Upgraded `benchmarks/sar_adc/sar_adc_top.ckt.json` (`XCDAC`, `XLOGIC`) to bus-slice bindings with verified byte-identical SPICE netlist and `1-WL SVS` equivalence; synced `docs/spec-v0.2.md` Section `3.3`.
- **MCP Context Tiering (`PR #131`):**
  - Added `CORE_MCP_TOOL_NAMES` (`11` Ring-1 tools), `get_mcp_tools(profile)`, and `cktir mcp --profile {core,full}` (CLI stdio defaults to `core`, cutting `tools/list` JSON bytes by `58.1%`; `MCP_TOOLS` remains `23`, direct Python `handle_jsonrpc_request()` defaults to `CKTIR_MCP_PROFILE` / `"full"`, and `tools/call` continues dispatching all `23` tools).
- **GitHub Pages Ecosystem Portal (`PR #125`, `PR #127`):** Added CI-driven `scripts/build_pages.py` and `.github/workflows/pages.yml` deploying `https://why250.github.io/cktir/` with 0 core LOC impact.
- **Zero-Hash Semantic Layer & Compile-Time Graph Verification (`cktir-semantics/v0.2`, PR #122, PR #123, PR #124):**
  - Unified the `cktir/v0.2` IR ontology (`constraints.match` as sole canonical matching source; `hints.flow` and `semantics.matching` preserved as read-compatible aliases folded during normalization; `ports` categories merged with supplemental `semantics.rails`).
  - Added compact zero-hash `v0.2` surface syntax (map `blocks`, list `signal_paths`, string `feedback_nets`, `<start:end>` / `[start:end]` bus slices) with `normalize_semantics()` lowering to canonical `Mapping`-based Semantic HIR and `synthesize_semantics()` fusing live `motifs.py` + `constraints.match` + legacy `hints.flow`, paired with `why250/cktir-flow` `PR #124` auto-synthesis.
  - Replaced hash-based stale detection with two-tier universal signal-graph verification (`build_signal_graph()`, stripping rails and uppercase `B`/`SUB`/`DNW`/`ISO` pins while handling `mutual` `K` coupling, hierarchical `instances`, and directed SCC feedback witnesses): Tier-W `warning` diagnostics wired into `erc.py:lint_design` (`cktir validate --strict`) and Tier-I `info` advisories kept non-blocking in `audit_semantics()`.
  - Synchronized `semantics` net references atomically in `refactor.py:_apply_rename_net_in_dict` (`cktir edit rename-net` / `transact_edits`).
  - Added 3-tier progressive context projection in `cktir index` / `cktir_index` (Tier-1A `--view summary` 1-line tags `<= 220` chars/line; Tier-1B `--view semantic` focal module card `<= 600` chars).
- **Optional Semantic Layer (`cktir-semantics/v0.1`, PR #119, PR #120):**
  - Added optional top-level `semantics` slot to `schemas/cktir-v0.2.schema.json`, `Module.semantics`, `parser.py`, and canonical `fmt.py` ordering (`specs`, `sim`, `semantics`, `extensions`) while keeping `cktir/v0.1`, existing `cktir/v0.2` files, `1-WL SVS`, and SPICE emission 100% backward-compatible.
  - Added `src/cktir/semantics.py` with local topology fingerprinting (`compute_local_topo_hash`), stale/dangling-reference auditing (`audit_semantics`, `filter_fresh_semantics`), lossless SPICE fallback (`strip_semantics`), deterministic motif seeding (`seed_semantics_from_motifs`), and compact LLM text projection (`render_semantics_summary`).
  - Added `cktir semantics {seed,audit,summary,strip}` CLI subcommands, `WorkbenchKernel.semantics`, and the `cktir_semantics` MCP tool (bringing the zero-dependency MCP server to 23 tools), paired with `why250/cktir-flow` `--use-cktir-semantics` (`PR #122`, `PR #123`).
- **Canonical Ecosystem Development Workflow (`PR #117`):** Added `docs/development-workflow.md`, `AGENTS.md`, and `.github/PULL_REQUEST_TEMPLATE.md`.

### Changed
- **Showcase Links (`PR #118`):** Pointed SerDes Xschem and Cross-EDA showcase links in `README.md` and `examples/cross_eda_migration_showcase/README.md` to `https://why250.github.io/cktir-eda/`.

### Fixed
- **Real-Machine Verification & CI Hardening (`PR #116`):** Resolved real-machine SKY130 LF, native Xschem nightly CI, flow CLI, SerDes showcase, and interop matrix issues.

## [5.4.1] - 2026-12-15

### Added
- **SKY130 SerDes 5G Full 4-EDA Bidirectional Showcase (`M2`, `examples/cross_eda_migration_showcase/`)**:
  - Upgraded `run_showcase.py` with `PYTHONPATH` fallback registration for `cktir_eda`, `--design serdes|ota` (defaulting to `serdes`), and `--serdes-repo <path>` batch 4-EDA SVS verification.
  - Added offline `ngspice`-simulatable `fixtures/tb_serdes_tcoil_ctle_ac.ckt.json` and pure-stdlib overlaid `assets/serdes_migration_bode_parity.svg` demonstrating `SERDES_TCOIL_CTLE_TOP` (`K`/`S`/SKY130/hierarchy, 14 devices) across `Xschem -> KiCad -> LTspice -> SPICE` with `1-WL SVS` pass at every hop and `ngspice` CTLE + T-Coil peaking (`+3.74 dB @ 1.97 GHz`, `max |ΔV_DC| = 0.000 mV`, `max |ΔGain| = 0.000 dB`).
  - Pinned CI plugin matrix to `cktir-eda@d9f55c8` (`v0.4.0`) with zero core LOC added to `src/cktir/`.

## [5.4.0] - 2026-12-15

### Added
- **Cross-EDA One-Click Migration Showcase (`S1`, `examples/cross_eda_migration_showcase/`)**: Added `run_showcase.py`, walkthrough `README.md`, pure-stdlib overlaid `assets/migration_bode_parity.svg`, and `tests/test_cross_eda_showcase.py` demonstrating `CktIR -> Xschem (.sch) -> CktIR -> KiCad (.kicad_sch) -> CktIR -> LTspice (.asc) -> CktIR -> SPICE` with `1-WL SVS` pass at every hop and live `ngspice` DC OP + AC Bode parity (`max |ΔV_DC| = 0.000 mV`, `max |ΔGain| = 0.000 dB`).
- **One-Command SKY130 SerDes 5G Xschem Materialization Showcase (`S2`, `examples/cross_eda_migration_showcase/materialize_serdes_xschem.py`)**: Added offline SKY130 SerDes T-Coil + CTLE hierarchical fixture (`fixtures/serdes_tcoil_ctle_slice.ckt.json`, `fixtures/ctle_stage.ckt.json`) exercising `K` mutual inductor, `S` voltage switch, and `sky130_fd_pr` symbols with `xschemrc`, `.sym`/`.sch`, primitive stubs, `serdes_xschem_manifest.json`, and `verify_xschem_extraction()` SVS verification (plus `--serdes-repo` for all 12 `why250/serdes_sky130` tasks).

## [5.3.1] - 2026-12-15

### Fixed
- `cktir.interop_matrix.evaluate_interop_pair` (and `cktir plugin-check --matrix`) now prefers a registered native `FrontendPlugin` (e.g., `xschem`, `kicad`, `ltspice` reading `.sch`, `.kicad_sch`, `.asc`) before falling back to sidecar SPICE re-import or `.net` checks.
- Synced `tests/test_schematic_compiler.py` API v2 `__all__` export check with `ModuleGeometryPlan`, `PlacedSymbolPlan`, and `validate_geometry_plan`.

## [5.3.0] - 2026-12-14

### Added
- **Versioned Geometry Handoff Contract (`R2`, `src/cktir/schematic/api.py`)**: Added `PlacedSymbolPlan`, `ModuleGeometryPlan` (`geometry_plan_version = 1`), and structural `validate_geometry_plan(plan, module)` checking complete device + hierarchical instance coverage, finite coordinates, and `grid_step > 0`.
- **Honest `plugin-check` Reporting & Strict `--layout-compiler` Semantics (`R1–R2`, `src/cktir/cli/_eda.py`)**:
  - `cktir plugin-check <backend>` exits `2` with an install hint and no traceback when an optional or unknown backend is missing; `plugin-check all --matrix` reports all 4 canonical targets with explicit `SKIP` rows (`l1_topology_svs: null`, `tier: "SKIP"`) for uninstalled plugins while keeping v5.2.0 default JSON keys unchanged.
  - `cktir materialize --layout-compiler flow` fails loudly (exit `2`, zero files written) if the Flow plugin, `compile_geometry`, backend `geometry_plan` parameter, or plan validation fails; `--layout-compiler auto` emits an explicit `layout: flow` or `layout: builtin (flow unavailable: <reason>)` line.

### Fixed
- **Core vs. Plugin CI & Nightly Signoff Split (`R1`, `.github/workflows/ci.yml`, `.github/workflows/nightly-signoff.yml`)**: Moved optional `cktir-eda` materialize/plugin-check commands out of the zero-dependency core smoke job into the plugin/nightly jobs with pinned `cktir-eda`, and updated `tests/test_flow_bridge_integration.py` so `CKTIR_REQUIRE_FLOW_BRIDGES=1` fails instead of skipping when `cktir_eda` is absent.

## [5.2.0] - 2026-12-14

### Added
- **Complete, Finite DC Operating-Point Coverage (`E1`, `src/cktir/interop_matrix.py`)**: Added internal `_compare_dc(reference, candidate) -> tuple[bool, str]` rejecting empty maps (`empty_dc`), missing reference keys (`missing_node`), nonfinite compared values (`nonfinite`, checked before arithmetic), and relative error `>= 1%` (`mismatch`, with `max(abs(a), 1e-6)` floor) in strict order while allowing extra candidate nodes; wired `_eval_l2_spice_parity` to live `run_simulation(..., mode="short")` DC operating-point nodes.
- **L2 Evidence Reason Codes & Markdown DC Column (`E2`, `src/cktir/interop_matrix.py`)**: Appended `l2_reason: str = "unknown"` to `FidelityReport` with backward-compatible default `to_dict()` (omits `l2_reason` unless `to_dict(include_evidence=True)` is passed; direct `dataclasses.asdict()` includes it). Assigned ordered skip/outcome reasons (`not_requested`, `topology_failed`, `no_reimport`, `not_testbench`, `ngspice_unavailable`, `simulation_failed`, or E1's DC code), renamed the Markdown matrix column to `DC` with inline reasons (e.g., `N/A (not_requested)`, `PASS (match)`), and noted that `L3` checks project artifacts and can coexist with skipped DC.
- **Package Entry Point (`src/cktir/__main__.py`)**: Enabled `python -m cktir` CLI invocation alongside the `cktir` console script.

## [5.1.0] - 2026-12-14

### Added
- **Symmetric `cktir.frontends` Plugin Protocol (`U1`, `src/cktir/frontend.py`)**: Added `FrontendPlugin`, `register_frontend`, `discover_frontends` (defensive entry-point loading), `get_frontend`, `list_frontends`, `detect_frontend`, built-in `SpiceFrontend`, `cktir import-project`, and `Registered frontends:` in `cktir info`.
- **3-Tier Interoperability Fidelity Contract (`U2`, `src/cktir/interop_matrix.py`)**: Added `FidelityReport`, `evaluate_interop_pair`, `run_interop_matrix`, `format_matrix_markdown`, and `cktir plugin-check --matrix` for automated `L1` (1-WL SVS) / `L2` (`< 1%` electrical parity) / `L3` (native project readiness) reporting.
- **Lossless `extensions` Passthrough & Declarative `TargetProfile` (`U3`, `src/cktir/profiles.py`)**: Added backward-compatible namespaced `extensions` on `Module`/`Device`/`Instance` (preserved through `parser.py` & `fmt.py`, ignored by `1-WL SVS`, allowed in `schemas/cktir-v0.2.schema.json`) and swappable `TargetProfile` / `apply_target_profile()` (`sky130`, `gf180mcu`, `ihp_sg13g2`, `ltspice`).

## [5.0.0] - 2026-12-14

### Changed
- **E3 Optional `cktir-eda` Plugin Extraction (`docs/eda-backends-routing-unification-and-plugin-plan.md`)**: Extracted `XschemBackend`, `KiCadBackend`, `LTspiceBackend`, `_eda_routing.py`, and `xschem_extract.py` from `cktir` core into the optional `cktir-eda` plugin package (`pip install "cktir[eda]"` via `cktir.backends` entry points), reducing `src/cktir/` by `> 1,000` non-blank LOC while keeping `spice`, `sky130`, `rnl`, `ngspice`, `gm/Id`, `1-WL SVS`, and `cktir mcp` 100% functional in zero-dependency core installs.
- **CLI Missing-Plugin Hint**: `cktir materialize -b xschem|kicad|ltspice` now exits with code `2` and an explicit `pip install "cktir[eda]"` hint when `cktir-eda` is not installed.

### Added
- **`eda` Optional Extra (`pyproject.toml`)**: Added `eda = ["cktir-eda>=0.1.0"]` to `[project.optional-dependencies]`.

## [4.5.0] - 2026-12-14

### Added
- **Unified EDA Orthogonal Router (`src/cktir/_eda_routing.py`)**: Extracted shared stdlib collision-aware trunk-and-drop router (`route_nets_orthogonal`, `RoutedWire`, `RoutingPlan`) used uniformly across `XschemBackend`, `KiCadBackend`, and `LTspiceBackend` with zero unrelated-pin intersections.
- **Upstream `cktir-flow` Geometry Handoff (`E2`)**: Added `PlacedSymbolPlan`, `ModuleGeometryPlan`, `reanchor_geometry_plan`, and `resolve_upstream_geometry` plus `cktir materialize --layout-compiler auto|builtin|flow` (`exit 2` when `flow` is explicitly requested but missing) and optional `geometry_plan` parameter on `XschemBackend`, `KiCadBackend`, and `LTspiceBackend`.

### Changed
- **Xschem Extraction Split (`src/cktir/xschem_extract.py`)**: Separated `.sch` re-extraction and 1-WL SVS verification (`_extract_xschem_sch_design`, `verify_xschem_extraction`) from `src/cktir/backend_xschem.py` (`596 -> 302` non-blank LOC), while keeping all public/test re-exports intact.

## [4.4.1] - 2026-12-13
- **Executable 5T OTA MCP Walkthrough (`examples/mcp_5t_ota_walkthrough/`, `tests/test_mcp_walkthrough.py`)**: Added a deterministic, zero-API-key JSON-RPC 2.0 walkthrough driving `cktir.mcp_server:handle_jsonrpc_request` end-to-end (`initialize` -> `tools/list` -> `cktir_index` -> `cktir_validate` -> `cktir_size_loop` -> `cktir_netlist` -> `cktir_sim` -> `cktir_measure` -> optional `cktir_render_svg`), plus CI unit and `@pytest.mark.sim` regression tests.
- **README AI Agent / MCP Quickstart (`README.md`, `tests/test_packaging_and_docs_hygiene.py`)**: Added copy-pasteable `mcpServers` JSON configuration for Claude Desktop, Cursor, and Gemini CLI (`"command": "cktir", "args": ["mcp"]`) with CI-verified internal links and zero runtime LOC added to `src/cktir/`.

## [4.4.0] - 2026-12-13
- **CLI Package Modularization (`src/cktir/cli/`)**: Replaced monolithic `cli.py` (`747` LOC) with a modular `src/cktir/cli/` package (`__init__.py`, `__main__.py`, `_common.py`, `_ir.py`, `_sim.py`, `_measure.py`, `_eda.py`), cutting `190` LOC while preserving `cktir.cli:main`, `python -m cktir.cli`, and all `30` subcommands.
- **Measurement & SPICE Lexer Decomposition (`src/cktir/measure_extended.py`, `src/cktir/import_spice_lex.py`)**: Extracted extended analog measurements (`measure_transient_step`, `measure_transient_pulse`, `measure_noise`, `measure_psrr_cmrr`, `compute_mc_offset_stats`) and SPICE lexical preprocessing / `StatementLedger` / `_parse_source_terms` with 100% backward-compatible re-exports.
- **Stricter Architecture Guardrails & `v5.0` Plugin Gate (`tests/test_v32_architecture_guardrails.py`, `docs/architecture.md`)**: Tightened the per-module cap from `750` to `<= 600` LOC across all `src/cktir/**/*.py` (aligned with `cktir-flow`), added 30-subcommand & `python -m cktir.cli` regression verification, and codified the `> 11,350` LOC `v5.0` plugin extraction trigger.

## [4.3.2] - 2026-12-13
- **PyPI Release Pipeline (`.github/workflows/publish.yml`)**: Added automated sdist/wheel build, `twine check`, isolated clean-venv wheel smoke test (`cktir info` + version verification), and PyPI OIDC Trusted Publishing workflow.
- **Packaging Metadata Hygiene (`pyproject.toml`, `README.md`, `CHANGELOG.md`, `tests/test_packaging_and_docs_hygiene.py`)**: Updated package description for v4.x core scope, removed unused `milp`/`highspy` optional extra, synchronized README version badge and install instructions, and backfilled `CHANGELOG.md` through `v4.3.2`.
- **Docs Archive & Link Integrity (`docs/archive/`, `tests/test_packaging_and_docs_hygiene.py`)**: Archived 14 completed historical plans under `docs/archive/`, updated all internal relative links and anchors, and added CI-enforced markdown link/anchor verification.

## [4.3.1] - 2026-12-13
- **2-Terminal Modeled Passive `X`-Subckt Preservation (`src/cktir/backend.py`)**: Preserved `X`-prefixed subcircuit calls in `_format_spice_device` when a `res`/`cap`/`ind` device has a model name and no scalar value (such as `sky130_fd_pr__cap_mim_m3_1`), while keeping ideal and primitive `C`/`R`/`L` emission unchanged.
- **SKY130 Loop-Filter Pre/Post PEX Validator (`benchmarks/external_rf/run_sky130_lf.py`, `tests/test_sky130_lf.py`)**: Added `cktir/sky130_lf/v1` loaded AC pre/post PEX comparison runner (`--dry-run` / `--strict-live`, MIM subcircuit call counter, log-frequency gain and `-3 dB` corner extraction) with synthetic offline unit tests.

## [4.3.0] - 2026-12-13
- **Dual Schematic/Extracted PEX Subcircuit Binding (`src/cktir/sim_pex.py`, `sim.py`, `workbench.py`, `cli.py`, `mcp_server.py`)**: Threaded `pex_source_subckt` (`--pex-source-subckt`) alongside `pex_subckt` across simulation, PEX delta, Workbench, CLI, and MCP interfaces, and added `benchmarks/external_rf/check_bindings.py`.
- **PLL Lock Observation Window (`src/cktir/cli.py`, `measure_serdes.py`)**: Passed `--start`/`--stop` observation bounds from `cktir measure-serdes` into `measure_pll_lock`, defaulting PLL windows to `[t[0], t[-1]]` (preserving `0.0` default for tone) and rejecting non-finite, reversed, or out-of-record bounds with exit code `2`.
- **External RF Named Regression Gate (`src/cktir/external_fetch.py`, `benchmarks/external_rf/regression-baseline.json`, `check_regression.py`, `.github/workflows/external-rf-bench.yml`)**: Added structured `pex_reason` reporting, pinned 22-task regression baseline, and CI per-case failure gating rendered from the single JSON benchmark output.

## [4.2.0] - 2026-12-13
- **PEX Subcircuit Interface Validation (`src/cktir/sim_pex.py`, `external_fetch.py`)**: Added `PexInterfaceError`, strict `.subckt` header/bijection `port_map` validation, and `pex_status` reporting across external RF/SerDes PEX bindings.
- **SerDes CLI Transient Reader & Eye Coverage (`src/cktir/measure_serdes.py`, `cli.py`)**: Added `read_transient_series` fixing installed `cktir measure-serdes` invocation across all three modes, and enforced exact `n_bits` and full waveform coverage in `measure_nrz_eye`.
- **Measured vs. Skipped Benchmark Reporting (`src/cktir/bench.py`, `cli.py`)**: Versioned `cktir/bench_report/v2` separating `render_status`, `render_measured`, and `render_skipped` from skipped schematic gates with `N/A (0/0)` Markdown formatting.

## [4.1.0] - 2026-12-13
- **SPICE Primitive Hardening (`K`/`S`/`B`) (`src/cktir/model.py`, `import_spice_pdk.py`, `import_spice.py`, `backend.py`, `erc.py`)**: Added `mutual` (`K` mutual inductor), `vswitch` (`S` voltage-controlled switch), and `bsrc` (`B` behavioral V/I source) with lossless SPICE roundtrip, ERC validation, and 1-WL SVS equivalence (`0/71` unresolved statements on `why250/serdes_sky130`).
- **SKY130 5G SerDes On-Demand Benchmark Suite (`src/cktir/external_fetch.py`, `bench.py`, `cli.py`, `benchmarks/external_rf/sources.json`)**: Added multi-file `lib_paths` prepending, `--external-source` filtering, and 12 curated `sky130_serdes_5g` tasks (`why250/serdes_sky130@6b55602d6bdc`, MIT, 10 paired Magic PEX bindings) verified at `12/12` Pass@1.
- **Zero-Dependency High-Speed SerDes & PLL Metrics (`src/cktir/measure_serdes.py`, `measure.py`, `cli.py`)**: Ported pure-stdlib `measure_nrz_eye`, `measure_pll_lock`, `measure_tone_nonuniform`, `extract_rising_edges`, and `prbs7` plus `cktir measure-serdes` CLI subcommand while keeping `src/cktir/` within the `<= 11,500` LOC guardrail.

## [2.6.0] - 2026-12-10
- **Layout Constraint & LVS Export (`src/cktir/layout_constraints.py`, `cli.py`, `workbench.py`, `mcp_server.py`)**: Added `export_align_constraints()` + `validate_align_constraints()` (`PowerPorts`, `GroundPorts`, `ClockPorts`, `SymmetricBlocks`, `SymmetricNets`, `GroupBlocks` verified on 12/12 Pillar 1 analog IP benchmarks), `export_klayout_constraints()`, `export_netgen_lvs_bundle()`, `cktir export-constraints`, and `cktir_export_constraints` MCP tool.
- **Post-Layout PEX Back-Annotation & Delta Verification Loop (`src/cktir/sim.py`, `sdk.py`, `cli.py`, `workbench.py`, `mcp_server.py`)**: Added non-invasive `bind_pex_netlist()`, `cktir sim --pex <extracted.pex.spice>`, `run_pex_delta()` / `cktir pex-delta` / `cktir_sim_pex` computing pre- vs. post-layout deltas (`delta_gain_db`, `delta_ugbw_pct`, `delta_pm_deg`, `delta_bw_pct`, `delta_enob_bits`, `@spec` regression status) and emitting `FrozenRunSnapshot(track="process_exact_pex")`.

## [2.5.0] - 2026-12-10
- **Pluggable Multi-Simulator Abstraction (`src/cktir/sim.py`, `cli.py`, `workbench.py`, `mcp_server.py`)**: Added `@runtime_checkable SimRunner` Protocol, `cktir.simulators` `entry_points` registry (`register_simulator`, `discover_simulators`, `get_simulator`, `list_simulators`, `detect_simulators`), built-in `NgspiceRunner` & `XyceRunner` (`.cir`, Xyce dialect translation, optional `mpirun -np <ranks>`), `--sim` alias across CLI/Workbench/MCP, and `cktir simulators`.
- **Deterministic `v0.1 -> v0.2` Migration & Formal Spec (`src/cktir/migrate.py`, `docs/spec-v0.2.md`)**: Added `cktir migrate <file_or_dir> [--check]` with automatic 1-WL SVS equivalence verification and lossless `.ckt.jsonc` comment preservation, plus formal `docs/spec-v0.2.md` (including external `SpectreRunner` plugin template).
- **Optional VLSIR Ecosystem Bridge (`src/cktir/interop_vlsir.py`, `pyproject.toml`)**: Added zero-dependency canonical VLSIR dict roundtrip (`design_to_vlsir_dict` / `vlsir_dict_to_design`) and optional `cktir[vlsir]` Protobuf bridge (`design_to_vlsir_package` / `vlsir_package_to_design`, `export_vlsir_proto` / `import_vlsir_proto`) verified with 1-WL SVS equivalence.
- **Full Transistor-Level SAR ADC & Schematic Showcase Polish (`v2.4.1–v2.4.5`, PRs #35–#41)**: Verified 8-bit BSIM4 differential monotonic SAR ADC (`ENOB=7.92 bits`, `SNDR=49.44 dB`, `SFDR=54.46 dB`), zero-trust SVG connectivity audit (`opens=0, shorts=0` across all 27 benchmarks), and textbook mirror-symmetric StrongARM & hierarchical SAR ADC SVG rendering.

## [2.4.0] - 2026-12-09
- **Open-PDK Model-Pack Adapter & Bin-Limit `nf`/`m` Folding (`src/cktir/sdk.py`, `src/cktir/gmid.py`)**: Added `LoweringRule.max_bin_w` automatic `(w_finger, nf, m)` folding for wide MOSFETs (`sky130`, `gf180mcu`, `ihp_sg13g2`), `resolve_pdk_model_pack()` (`--pdk-root` / `$PDK_ROOT`), `get_builtin_manifest()`, and `GmidLut` schema v2 with body-bias `vbs_v`, parasitic `cap_tables`, and backward-compatible v1 loading.
- **Extended Analog Measurement Engine (`src/cktir/measure.py`, `sim.py`, `workbench.py`, `cli.py`, `mcp_server.py`)**: Added `measure_transient_step()` (slew rate, settling time, overshoot), `measure_noise()` (integrated RMS & spot noise), `measure_psrr_cmrr()` (DC & in-band rejection), `compute_mc_offset_stats()` (`offset_nodes` in `run_monte_carlo()`), `cktir measure --kind ac|tran|noise|psrr|cmrr`, and `cktir_measure` MCP tool.

## [2.3.0] - 2026-12-09
- **Parallel Monte Carlo & Yield Analysis (`src/cktir/sim.py`, `workbench.py`, `mcp_server.py`, `cli.py`)**: Added seeded `run_monte_carlo()` with Gaussian `ParamSpread` perturbation, `MetricStats` (`mean`, `std`, `p05`, `p50`, `p95`), `@spec` yield percentage, `cktir mc` CLI subcommand, and `cktir_monte_carlo` MCP tool.
- **Closed-Loop Multi-Iteration Spec Optimizer (`src/cktir/workbench.py`, `mcp_server.py`)**: Added `optimize_specs()` and `cktir_optimize_specs` MCP tool automating iterative `(patch -> ngspice -> measure -> @spec)` convergence.

## [2.2.0] - 2026-12-09
- **Formal v0.2 JSON Schemas (`schemas/`)**: Added Draft 2020-12 `schemas/cktir-v0.2.schema.json` (with `@spec` gates and bus slices) and `schemas/frozen-run-snapshot-v0.2.schema.json`.
- **Full CLI Parity (`src/cktir/cli.py`)**: Added `cktir measure-adc` (Radix-2 FFT + clock-edge sampling + optional `--spec-file` gates) and `cktir import-spice --decompose --max-block-devices` for thousand-device flat SPICE partitioning.
- **Web Workbench Metrics API (`src/cktir/web_viewer.py`)**: Added `/api/metrics` endpoint with `?solver=sa` toggle returning live `LayoutMetrics` and `hard_gates_passed`.

## [2.1.0] - 2026-12-09
- **Live `ngspice` Transient SAR ADC FFT Signoff (`tests/test_v21_sar_tran_and_pdk_ci.py`)**: Verified end-to-end live `ngspice` transient `.raw` -> clock-edge sampling -> pure-stdlib Radix-2 FFT -> Pillar 2 `@spec` gates -> `FrozenRunSnapshot`.
- **GF180MCU Open-PDK Support (`src/cktir/sdk.py`, `src/cktir/gmid.py`)**: Added `gf180mcu_manifest()` and `gf180mcu` BSIM4 `gm/Id` preset alongside `sky130` and `ihp_sg13g2`.
- **Deterministic SA Placement Solver (`src/cktir/render_svg.py`, `src/cktir/cli.py`)**: Added zero-dependency `SimulatedAnnealingPlacementSolver` exposed via `cktir render --solver sa`.

## [2.0.0] - 2026-12-09
- **Pure-stdlib Radix-2 FFT & Dynamic ADC Metrics (`src/cktir/measure.py`)**: Added iterative Cooley-Tukey `radix2_fft()`, clock-edge `sample_at_clock_edges()`, `compute_adc_fft_metrics()` (Hann, Blackman-Harris, rectangular windows; ENOB, SNDR, SFDR, SNR, THD), and `measure_transient_adc()` wired directly into `@spec` verdicts.
- **Thousand-Device Flat SPICE Decomposition (`src/cktir/import_spice.py`)**: Added `decompose_flat_spice_module()` and `PartitionReport` to partition 1,000+ device flat SPICE netlists into bounded hierarchical sub-blocks with automatic boundary ports and provable SVS equivalence.
- **Pillar 2 Hierarchical 8-Bit Monotonic SAR ADC Benchmark (`benchmarks/sar_adc/`)**: Added 10-module hierarchical SAR ADC benchmark suite exercising `<0:7>` bus expansion, bootstrapped sampling switches, 45-degree cross-coupled StrongARM comparator, asynchronous SAR logic, dynamic `@spec` gates, and multi-column sub-circuit schematic placement (`10/10` Hard Gates passing).
- **MCP Closed-Loop Sizing & ADC Measurement (`src/cktir/workbench.py`, `src/cktir/mcp_server.py`)**: Added `cktir_measure_adc` and `cktir_size_loop` MCP tools.

## [1.7.0] - 2026-12-08
- **Dual-Track Frozen Snapshots & Schema v0.2 (`src/cktir/parser.py`, `src/cktir/sdk.py`)**: Accepted `cktir/v0.2`; added `FrozenRunSnapshot`, `create_frozen_run_snapshot()` (`process_exact` vs `functional_equiv` with `NON_SIGNOFF` watermark), `verify_contract_analysis()`, and `check_plugin_compliance()` (`cktir plugin-check`).
- **D4 Zero-Jog Alignment & `XschemBackend` (`src/cktir/backends_eda.py`)**: Added `apply_d4()`, `solve_d4_zero_jog_origin()`, registered `XschemBackend` (`xschem`), and added `verify_eda_roundtrip_svs()` across KiCad, Xschem, and LTspice.

## [1.6.0] - 2026-12-08
- **Open-PDK `gm/Id` LUT & PVT Simulation Pool (`src/cktir/gmid.py`, `src/cktir/sim.py`, `src/cktir/sdk.py`)**: Added live `ngspice` BSIM4 `characterize_pdk_gmid_lut()`, 2D log-linear interpolation, `ihp_sg13g2` manifest + `LoweringRule` lowering engine, parallel `run_pvt_batch()` corner pool with watchdog/convergence options, and `cktir_sim` / `cktir_sim_batch` / `cktir_char_pdk` MCP/CLI parity.

## [1.4.1] - 2026-12-08
- Aligned package version metadata (`pyproject.toml` and `cktir.__version__`) to `1.4.1` following `v1.1–v1.4` agent hardening (`transact_edits`, quantified layout metrics, 4-state `@spec` verdicts, lossless SPICE statement ledger, and cold-path `RNLBackend`).
- Registered `rnl = "cktir.backends_eda:RNLBackend"` under `[project.entry-points."cktir.backends"]` and configured `pytest` markers (`unit`, `sim`, `pdk`).
- Consolidated roadmap documentation onto `docs/implementation-blueprint.md` as the single active source of truth and archived historical plans under `docs/archive/`.

## [0.7.0b1] - 2026-12-08
- Added array/bus expansion syntax (`C<0:3>`, `BIT<3:0>`, `R<0:2> (N<0:2> N<1:3>)`) with `BUS_WIDTH_MISMATCH` validation in `src/cktir/parser.py`.
- Added package-mode leaf device-count lint warning (`MODULE_TOO_LARGE`) in `src/cktir/erc.py`.
- Upgraded `src/cktir/web_viewer.py` into an interactive local Web Workbench with device click-to-inspect, zoom controls, tabbed panels, and `/api/netlist` & `/api/index` endpoints.
- Added real `ngspice`-annotated SVG schematic preview (`docs/assets/diff_stage_preview.svg`) embedded in `README.md`.

## [0.6.0b1] - 2026-12-08
- Added `cktir measure` (`src/cktir/measure.py`) for automated AC gain ($A_0$), $-3\text{ dB}$ bandwidth, UGBW, phase margin, and DC supply power extraction from SPICE `.raw` files.
- Added `cktir import-spice` (`src/cktir/import_spice.py`) for bidirectional SPICE-to-CktIR conversion verified via 1-WL SVS roundtrip.

## [0.5.0b1] - 2026-12-08
- Added real `ngspice` closed-loop CI verification (`sim --mode full` -> `.dc_op.json` -> `audit --instance` -> `render --dc-op`).
- Added pin-aligned orthogonal wire export for both **LTspice** (`.asc` `WIRE` + `FLAG`) and **KiCad** (`.kicad_sch` `(wire ...)` + `(junction ...)`).
- Upgraded SVS with Individualization-Refinement symmetry breaking and `--ignore-port-names` root-port bijection discovery.
- Added declarative Backend Plugin SDK (`src/cktir/sdk.py`), SKY130 alignment preset, `WorkbenchKernel`, zero-dependency MCP server (`cktir mcp`), and open-PDK `gm/Id` + SOA margin audit (`cktir size`, `cktir audit`).

## [0.1.0 – 0.4.0] - 2026-12-08
- Established `cktir/v0.1` coordinate-free IR, brace-aware parser, static ERC (`--strict`), `cktir fmt`, Draft 2020-12 JSON Schema, progressive `ngspice` runner + `.raw` parser, JSONC/YAML loaders, topology-aware SVG schematic compiler, `cktir index`, `cktir svs`, and `cktir edit`.
