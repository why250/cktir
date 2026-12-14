# EDA Backends Routing Unification & Plugin Split Plan (`v4.5.0 – v5.0.0`)

> **Baseline:** `main@16e510f` (`v4.4.1`, `48` Python modules in `src/cktir/`, `11,332` non-blank/comment LOC against `11,350` extraction trigger and `11,500` ceiling, largest module `src/cktir/backend_xschem.py` at `596 / 600` non-blank LOC, `285` pytest tests collected with `44` backend/guardrail/hygiene tests passing locally, `0` third-party runtime dependencies).
> **Objective:** Eliminate duplicated routing and 3-layer coupling across `XschemBackend`, `KiCadBackend`, and `LTspiceBackend` (`v4.5.0` internal deduplication + `cktir-flow` geometry adapter contract), and define the clean `v5.0.0` extraction boundary for optional `cktir-eda` / `cktir-vlsir` backend plugins so `src/cktir/` stays a slim, vendor-neutral IR/simulation kernel.
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/architecture.md`](architecture.md) · [`docs/archive/cli-modularization-and-core-slimming-plan.md`](archive/cli-modularization-and-core-slimming-plan.md) · [`docs/archive/v4-schematic-handoff-and-core-slimming-plan.md`](archive/v4-schematic-handoff-and-core-slimming-plan.md).

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Single-file 3-layer bloat in Xschem backend | `src/cktir/backend_xschem.py` is `596 / 600` non-blank LOC (`673` raw lines, `4` LOC below cap), mixing 3 concerns: (1) D4 placement + collision-aware routing (`solve_d4_zero_jog_origin`, `_place_with_d4_anchors`, `_seg_hits_other_pin`, `_route_trunk_and_drops`), (2) `.sch` emission (`XschemBackend.render_xschem_sch`, `materialize`), and (3) `.sch` geometry re-extraction + SVS auditing (`_extract_xschem_sch_design`, `verify_xschem_extraction`). | Split geometry re-extraction & native SVS verification into `src/cktir/xschem_extract.py` (`<= 240` LOC) and move shared routing out, shrinking `src/cktir/backend_xschem.py` to `<= 320` LOC while preserving 100% symbol re-exports. |
| **G2** | Duplicated wiring loops & asymmetric collision checks across EDA backends | `src/cktir/backends_eda.py:KiCadBackend.render_kicad_sch` (`L286–L314`) and `LTspiceBackend.render_ltspice_asc` (`L428–L451`) duplicate nearly identical 2-pin L-bend / multi-pin median-trunk routing with `allowed_orients=("R0",)` and zero pin-collision checks, whereas `XschemBackend.render_xschem_sch` (`L285–L400`) maintains a separate 60-track collision-avoidance router. | Extract one shared stdlib orthogonal trunk-and-drop router (`src/cktir/_eda_routing.py:route_nets_orthogonal`, `<= 220` LOC) shared by `xschem`, `kicad`, and `ltspice`, eliminating duplicated routing code and enabling zero-pin-short checks uniformly. |
| **G3** | `cktir-flow` upstream layout disconnected from EDA backends | `src/cktir/schematic/_metrics.py:CompiledSchematic` (`L65–L74`) only returns `svg`, `motifs`, `metrics`, `boxes`, and `pin_coords` (no symbol `orient` or routed `wires`); only `src/cktir/backends_eda.py:RNLBackend.emit_netlist` (`L521–L525`) accepts optional `placements`/`wires`, leaving `xschem`/`kicad`/`ltspice` locked to the basic `_compute_grid_positions` fallback. | Introduce a pure-stdlib `EdaGeometryPlan` dataclass + optional `geometry_plan` / `--layout-compiler` handoff in `materialize` so installed `cktir-flow` drives placement + routing (with per-EDA pin re-anchoring via `solve_d4_zero_jog_origin`) while zero-dep stdlib fallback stays intact. |
| **G4** | Core LOC budget exhausted (`18` LOC below `v5.0` trigger) | `src/cktir/` holds `11,332` non-blank LOC across `48` files vs. the `11,350` extraction trigger in `docs/architecture.md`; `backend_xschem.py` (`596`), `backends_eda.py` (`502`), `backend.py` (`223`), and `interop_vlsir.py` (`291`) total `1,612` LOC (`14.2%` of core), leaving zero headroom for hierarchy `.sym` generation or PDK schematic symbol packs. | Define and execute the `v5.0.0` optional plugin extraction (`cktir-eda` via `cktir.backends` entry points, alongside `cktir-vlsir`), cutting `>= 900` LOC from `src/cktir/` when PDK symbol features or `> 11,350` LOC trigger expansion. |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. Net Core LOC | Risk | CI Impact |
|---|---|---|---|---|---:|---|---|
| **E1** | `v4.5.0` prep | G1, G2 | None | Companion `cktir-flow` schema design | `-80` to `-120` | Medium | `0s` (existing unit suite) |
| **E2** | `v4.5.0` | G3 | E1 | `cktir-flow` scene adapter PR | `+70` to `+110` | Medium | `+2s` (plugin bridge check) |
| **E3** | `v5.0.0` | G4 | E1, E2 *(triggered if `> 11,350` LOC or PDK symbol packs start)* | `cktir-vlsir` extraction | `-900` to `-1,100` | Medium | `+3s` (wheel + optional extra check) |

## 3. Sequenced PR Specifications

### E1 (`v4.5.0` prep): Unify Built-in EDA Orthogonal Router & Split Xschem Extraction
- **Fixes Gaps:** `G1`, `G2`
- **Target Files:**
  - `src/cktir/_eda_routing.py` (new, `<= 220` non-blank LOC)
  - `src/cktir/xschem_extract.py` (new, `<= 240` non-blank LOC)
  - `src/cktir/backend_xschem.py` (shrinks `596 -> <= 320` LOC)
  - `src/cktir/backends_eda.py` (shrinks `502 -> <= 380` LOC)
  - `tests/test_v17_dual_track_d4_xschem.py`, `tests/test_v32_architecture_guardrails.py`
- **Interface & Schema Contracts:**
  - `src/cktir/_eda_routing.py`:
    - `RoutedWire(x1: float, y1: float, x2: float, y2: float, net: str)` (frozen dataclass)
    - `RoutingPlan(wires: tuple[RoutedWire, ...], junctions: tuple[tuple[float, float, str], ...], stub_pins: tuple[tuple[float, float, str], ...])`
    - `route_nets_orthogonal(net_pins: Mapping[str, Sequence[tuple[float, float]]], *, grid_step: float, all_pin_coords: Mapping[tuple[float, float], set[str]] | None = None, avoid_collisions: bool = True, max_tracks: int = 60) -> RoutingPlan`
  - `src/cktir/xschem_extract.py`:
    - Moves `_extract_xschem_sch_design` and `verify_xschem_extraction`; re-exports `verify_xschem_extraction` unconditionally from `cktir.backend_xschem` and `cktir.backends_eda`.
- **Concrete Implementation Steps:**
  1. Extract `_extract_xschem_sch_design`, `_norm_design_for_xschem_svs`, and `verify_xschem_extraction` from `src/cktir/backend_xschem.py` into `src/cktir/xschem_extract.py`.
  2. Extract the collision-aware L-bend + trunk-and-drop router (`_seg_hits_other_pin`, `_plan_drop_to_trunk`, `_route_trunk_and_drops`) into `src/cktir/_eda_routing.py:route_nets_orthogonal`, parameterized by `grid_step` (`20.0` for Xschem, `2.54` for KiCad, `16.0` for LTspice) and snapping coordinates cleanly.
  3. Update `XschemBackend.render_xschem_sch`, `KiCadBackend.render_kicad_sch`, and `LTspiceBackend.render_ltspice_asc` to call `route_nets_orthogonal` and translate `RoutingPlan` segments into `N ...`, `(wire ...)`, and `WIRE ...` lines.
  4. Add unit assertions verifying KiCad and LTspice wire outputs also produce zero unrelated-pin intersections and pass `verify_eda_roundtrip_svs`.
- **Non-Goals & Compatibility Guardrails:**
  - Zero third-party runtime dependencies in `src/cktir/`.
  - Preserve all public/test re-exports (`D4_ORIENTS`, `apply_d4`, `solve_d4_zero_jog_origin`, `_build_neighbor_target_anchors`, `_place_with_d4_anchors`, `XschemBackend`, `KiCadBackend`, `LTspiceBackend`, `verify_eda_roundtrip_svs`, `verify_xschem_extraction`) verified by `tests/test_v32_architecture_guardrails.py` and `tests/test_v17_dual_track_d4_xschem.py`.
  - Keep exact `.sch` / `.kicad_sch` / `.asc` syntactic compatibility with `xschem -n -q -x` and 1-WL SVS roundtrips.
- **Risk & Mitigation:**
  - **Risk:** Float vs. integer grid arithmetic (`2.54 mm` KiCad vs. `20`/`16` integer grids) causes false pin-collision mismatches or missed T-junction snaps.
  - **Mitigation:** Quantize collision checks in integer grid ticks (`round(coord / grid_step)`) inside `_eda_routing.py` rather than raw float equality, keeping `0.01 mm` tolerance for KiCad output formatting.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v17_dual_track_d4_xschem.py tests/test_v14_rnl_backend.py tests/test_v32_architecture_guardrails.py
  ```
  - `src/cktir/backend_xschem.py <= 320` non-blank LOC; `src/cktir/backends_eda.py <= 380` non-blank LOC.
  - Total `src/cktir/` non-blank LOC drops below `11,270` (`>= 230` LOC headroom under `11,500`).
  - `0` wire-to-unrelated-pin collisions across all parametrized `diff_stage`, `two_stage_opamp`, and Pillar 1 benchmarks in `test_v17_dual_track_d4_xschem.py`.

### E2 (`v4.5.0`): `cktir-flow` Upstream Geometry Handoff for EDA Backends
- **Fixes Gap:** `G3`
- **Target Files:**
  - `src/cktir/_eda_routing.py` (or `src/cktir/schematic/_metrics.py` optional `EdaGeometryPlan` dataclass)
  - `src/cktir/backend_xschem.py`, `src/cktir/backends_eda.py`
  - `src/cktir/cli/_eda.py`
  - `tests/test_flow_bridge_integration.py`, `tests/test_v17_dual_track_d4_xschem.py`
- **Interface & Schema Contracts:**
  - Add stdlib data contracts (zero changes required to `API_VERSION == 2` render contract unless additive):
    - `PlacedSymbolPlan(ref: str, x: float, y: float, orient: str = "R0")`
    - `ModuleGeometryPlan(module_name: str, grid_step: float, placements: dict[str, PlacedSymbolPlan], wires: dict[str, tuple[tuple[float, float, float, float], ...]] = ...)`
  - Optional protocol hook on `SchematicCompilerPlugin` (duck-typed via `hasattr(plugin, "compile_geometry")` so `cktir-flow==0.8.x` remains unbroken):
    - `compile_geometry(module: Module, *, solver: str = "default") -> ModuleGeometryPlan` (or `cktir-flow`'s `flow-canvas` / `flow-rnl` structured scene dict adapter).
  - CLI (`src/cktir/cli/_eda.py`):
    - `cktir materialize <file> -b <backend> -o <dir> [--layout-compiler auto|builtin|flow]` (`auto` uses `flow` when installed and falls back silently to `builtin` stdlib placement when absent; explicit `flow` exits `2` with install hint if `cktir-flow` is missing).
- **Concrete Implementation Steps:**
  1. Add `PlacedSymbolPlan`, `ModuleGeometryPlan`, and a scale/re-anchor adapter `reanchor_geometry_plan(plan, module, pin_offsets, target_grid_step, allowed_orients)` that converts abstract `cktir-flow` coordinates into target EDA grid units and runs `solve_d4_zero_jog_origin` per component so pin endpoints match native symbol pin offsets with zero jogs.
  2. Wire optional `geometry_plan` injection into `XschemBackend.materialize`, `KiCadBackend.materialize`, and `LTspiceBackend.materialize` (matching `RNLBackend.emit_netlist(placements=..., wires=...)`).
  3. Add `compile_geometry` support in companion `cktir-flow` (separate PR) and verify dual-matrix roundtrip in `tests/test_flow_bridge_integration.py` (skipped cleanly when `cktir-flow` is not installed).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT break `cktir-flow==0.8.x` or bump `API_VERSION` incompatibly (`compile_schematic` contract stays unchanged).
  - Do NOT require `cktir-flow` at runtime when `--layout-compiler auto` (default) or `builtin` is used; standalone `pip install cktir` continues passing 100% of `ci.yml` `test-and-lint`.
- **Risk & Mitigation:**
  - **Risk:** Scaling `cktir-flow` abstract coordinates directly into Xschem/KiCad/LTspice causes device symbol overlaps due to differing native symbol bounding boxes.
  - **Mitigation:** Apply the SchIR OS `geometry_binding` two-stage rule: scale by each backend's calibrated minimum pitch ratio first (`min_sep_x` / `min_sep_y` clearance check), then re-solve D4 origin locally via `solve_d4_zero_jog_origin` and verify wire endpoints with `route_nets_orthogonal` for any residual pin-offset delta.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v17_dual_track_d4_xschem.py tests/test_v32_architecture_guardrails.py tests/test_flow_bridge_integration.py
  PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py
  ```
  - Standalone mode (`--layout-compiler builtin` and `auto` without `cktir-flow`): `100%` pass rate on `test_eda_roundtrip_svs_across_backends` (`7` circuits x `3` backends = `21/21` SVS pass).
  - Plugin mode (`CKTIR_REQUIRE_FLOW_BRIDGES=1` with `cktir-flow`): `test_flow_bridge_integration.py` passes SVS roundtrip on `xschem` / `kicad` / `ltspice` materialized from `cktir-flow` geometry with `0` wire collisions.
  - Total `src/cktir/` non-blank LOC remains `<= 11,420 <= 11,500` and every module `<= 600` LOC.

### E3 (`v5.0.0`, Trigger-Gated): Optional `cktir-eda` Backend Plugin Extraction
- **Fixes Gap:** `G4`
- **Trigger Condition:** Execute at `v5.0.0` when either (a) PDK-native Xschem/KiCad symbol & hierarchical `.sym` emission is scheduled, or (b) core features push `src/cktir/` above the `11,350` LOC threshold alongside the `docs/architecture.md` `v5.0` triggers (`cktir-vlsir`, `cktir-rf-bench`).
- **Target Files:**
  - External package `why250/cktir-eda` (exposes `cktir.backends` entry points: `xschem`, `kicad`, `ltspice`)
  - Core `src/cktir/`: remove `backend_xschem.py`, `xschem_extract.py`, `_eda_routing.py`, and non-SPICE classes in `backends_eda.py` (`KiCadBackend`, `LTspiceBackend`); retain `BackendPlugin`, `SpiceBackend`, `Sky130SpiceBackend`, `RNLBackend`, `check_svs`, and CLI `cktir materialize` dynamic lookup via `discover_backends()`.
  - `pyproject.toml`: add `eda = ["cktir-eda>=0.1.0"]` optional extra.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT remove `spice`, `sky130`, or `rnl` backends from `cktir` core; `ngspice` simulation, `gm/Id` sizing, `1-WL SVS`, and `cktir mcp` must remain 100% functional with `pip install cktir` alone.
  - Keep CLI subcommand `cktir materialize -b <name>` working identically via `entry_points`, returning exit code `2` with an explicit `pip install "cktir[eda]"` hint when an extracted backend plugin is absent.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v32_architecture_guardrails.py tests/test_packaging_and_docs_hygiene.py
  ```
  - `src/cktir/` non-blank LOC drops by `>= 900` LOC (`<= 10,450` LOC total) with `0` third-party runtime dependencies.
  - Dual-matrix CI passes both standalone (`cktir`) and full (`cktir[eda,schematic]`) matrices with `0` regressions.

## 4. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`main@16e510f`) | Target After E1 (`v4.5.0` prep) | Target After E2 (`v4.5.0`) | Target After E3 (`v5.0.0`) |
|---|---|---|---|---|
| Total `src/cktir/` non-blank LOC | `11,332 / 11,500` (`18` below trigger) | `<= 11,270` (`-60+` net) | `<= 11,380` (`<= 11,500`) | `<= 10,450` (`-900+`) |
| Largest EDA backend file (`backend_xschem.py`) | `596 / 600` (`4` LOC margin) | `<= 320 / 600` | `<= 360 / 600` | Extracted to `cktir-eda` |
| `backends_eda.py` non-blank LOC | `502 / 600` | `<= 380 / 600` | `<= 410 / 600` | `<= 180` (SKY130+RNL only) |
| Duplicated trunk/L-bend routers in core | `3` (`xschem`, `kicad`, `ltspice`) | `1` shared (`_eda_routing.py`) | `1` fallback + `cktir-flow` primary | Extracted to `cktir-eda` |
| EDA SVS roundtrip suite (`7` circuits x `3` backends) | `21 / 21` pass | `21 / 21` pass + KiCad/LTspice collision=0 | `21 / 21` pass in `builtin` & `flow` | `21 / 21` pass in `cktir[eda]` |
| Third-party runtime deps in `src/cktir/` | `0` | `0` | `0` | `0` |

## 5. Roadmap Handoff & LOC Budget Check

- **Downstream Unblock:** Mirrors SchIR OS's clean separation (`schir_core` semantic IR vs. `schir_dof` geometric layout vs. `eda_pipeline_assets` tool materializers): `E1` immediately relieves the `596 / 600` LOC wall on `backend_xschem.py`, `E2` bridges `cktir-flow` (`why250/cktir-flow`) as the single layout/routing authority for Xschem/KiCad/LTspice without breaking zero-dep core installs, and `E3` completes the `v5.0.0` micro-kernel split once heavy PDK symbol mapping begins.
- **LOC Budget:** Projected core LOC moves from `11,332` (`18` LOC below trigger) -> **`~11,240` (E1)** -> **`~11,340 <= 11,500` (E2)** -> **`<= 10,450` (E3)**, keeping every module `<= 600` non-blank LOC and preserving `dependencies = []` in `pyproject.toml`.
