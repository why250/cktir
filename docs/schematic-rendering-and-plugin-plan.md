# CktIR Schematic Compiler Hardening & External Plugin Boundary Plan (`v2.6.1 – v2.7.1`)

> **Baseline:** `main@08791e9` (`27` modules in `src/cktir/`, `13,383` non-blank/non-comment LOC / `15,103` raw lines via `wc -l`, zero third-party runtime dependencies in `pyproject.toml`, `180 passed` with live `ngspice` in `pytest -q`, all `23` dual-pillar benchmark modules + `examples/` valid).
> **Objective:** Eliminate "net-stub shortcutting" and rail-inversion visual artifacts inside `cktir`'s zero-dependency built-in schematic renderer (`v2.6.1 – v2.6.3`, keeping core `<= 14.3k LOC`), and formalize an external `SchematicCompilerPlugin` (`cktir.schematic_compilers`) extension boundary so heavyweight MILP / continuous-field / ML layout engines live in an optional sibling package (`v2.7+`) without breaching the `<= 15.5k LOC` core budget.
> **Related Docs:** Aligns with Milestone `v2.7` in [`docs/roadmap-v2.4-v3.0.md`](roadmap-v2.4-v3.0.md) and follows [`docs/improvement-plan-template.md`](improvement-plan-template.md).

---

## 1. Code-Audited Schematic Rendering Gaps (`main@29fa598`)

Quantitative benchmark audit across all `23` circuits in `benchmarks/analog_ip/` + `benchmarks/sar_adc/` paired with visual SVG/PNG inspection reveals five concrete rendering flaws:

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **S1** | **Signal Net-Stub Shortcut & Score Inflation** | `src/cktir/render_svg.py:_DISTANT_SPAN_X = 360.0`, `_DISTANT_MANHATTAN = 520.0`, `_route_net_orthogonal` (L730–734), `compile_schematic` (L1707–1720): signals spanning `>= 2` grid columns skip routing and degrade immediately to `_render_distant_stubs()`; `score` applies **zero penalty** to `distant_net_stubs`. Thus `04_folded_cascode_ota` scores **`95.2`** with `stubs=7`, `08_bandgap_ref` scores `83.2` with `stubs=3`, `sar_adc_top` has **`stubs=27`**, and `sar_logic_8b` has **`stubs=56`** (`score=50.6`, `ar=6.04`). | Non-supply single-page analog nets route as continuous orthogonal conductors; `distant_net_stubs` incurs explicit `layout_score` penalty and fails strict visual regression gates above per-size thresholds (`0` stubs on `<= 25`-device analog blocks). |
| **S2** | **Rail Polarity Inversion & Mirror Stacking** | `src/cktir/render_svg.py:GridSlotPlacementSolver`: template rules work on 6-device `diff_stage` and `strongarm_comp`, but fall back on composite blocks — placing PMOS `M6`/`M7` **above** the middle `VDD` rail in `04_folded_cascode_ota` and stacking `MP1`/`MP2`/`MP3` mirrors vertically in `08_bandgap_ref` instead of unfolding parallel columns horizontally. | Universal DC-potential stratification locks `VDD` at the top rail, `VSS`/`GND` at the bottom rail, forbids active devices above `VDD`, and unfolds parallel mirror/cascode legs horizontally. |
| **S3** | **No Wire-Over-Wire Crossings & Insufficient Rip-Up Search** | `src/cktir/render_svg.py:_segment_conflicts_prior_wires` (L197–234), `_ASTAR_GRID = 10.0`, `_ASTAR_MAX_EXPANSIONS = 4500`: tight `10px` grid exhausts `4500` expansions quickly, and any blocker failure falls back to disconnected stubs rather than allowing clean perpendicular wire-over-wire crossings or multi-net rip-up/reroute negotiation. | `20px` routing grid (`~4x` larger search reach), explicit non-junction perpendicular wire crossings (optional bridge jump arcs, no T-taps on foreign wires), and bounded negotiated rip-up & reroute loop. |
| **S4** | **Unchecked `GND`/Port Obstacles & Floating Ports** | `src/cktir/render_svg.py:compile_schematic` & `audit_svg_connectivity`: ground flags (`Q1` `VSS` in `08_bandgap_ref`) overlap vertical device wires below them; floating port badges (`VBG` in `08_bandgap_ref`, `VBP1` in `04_folded_cascode_ota`) stand disconnected because port badges and power/ground flags are excluded from `all_bboxes` collision boxes and single-terminal port open checks. | All port badges and ground/power flags enter `obstacles` collision checks (`overlaps == 0`), and `audit_svg_connectivity` flags any port badge with zero incident wire segments matching its connected net. |
| **S5** | **Monolithic `1,880`-LOC Module vs. `15.5k LOC` Core Cap** | `src/cktir/render_svg.py` (`1,880` LOC, single file) & `pyproject.toml`: `src/cktir/` is already at `13,545` LOC (`<= 15.5k LOC` budget). Heavy solvers planned for `v2.7` (`highspy` MILP, continuous potential fields, C extensions, multi-feature scoring weights) cannot stay cleanly inside zero-dep core without an external compiler plugin boundary. | Sub-package refactor (`src/cktir/schematic/` or modular helpers) + `SchematicCompilerPlugin` `entry_points` (`cktir.schematic_compilers`) enabling external heavy packages (e.g. `cktir-flow`, `cktir[milp]`) to override rendering seamlessly. |

---

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Target Ver. | Fixes | Depends On | Parallelizable With | Est. Net LOC in `src/cktir/` | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-S1** *(Completed)* | `v2.6.1` | S4, S3 *(core)* | None | PR-S2 | `+160` | Low (obstacles + `floating_ports` + `20px` crossing-aware A\*) | `< +1s` |
| **PR-S2** *(Completed)* | `v2.6.2` | S2 | PR-S1 | None | `+220` | Medium (re-layouts composite OTAs/Bandgap) | `< +1s` |
| **PR-S3** *(Completed)* | `v2.6.3` | S1, S3 *(rip-up)* | PR-S1, PR-S2 | None | `+240` | Medium (removes `<=25`-dev auto-stub + 2-pass rip-up + stub penalty) | `+2s` |
| **PR-S4** *(Completed)* | `v2.7.0` | S5 | PR-S3 | Web Workbench v2 (`v2.7`) | `+90` net (split/protocol) | Low (additive `entry_points` with `instance_prefix`/`options`) | `< +1s` |

*Total estimated net delta inside `src/cktir/`: **`+650 – +710 LOC`**, bringing `src/cktir/` from `13,545 LOC` to **`~14.2k LOC`**, leaving `~1.3k LOC` headroom under the `<= 15.5k LOC` cap for `v2.7`–`v3.0`.*

---

## 3. Sequenced PR Specifications

> **Re-sequencing Note (`main@08791e9`):** To avoid an intermediate regression trap where tightening `distant_net_stubs` penalties before upgrading A\* would temporarily degrade multi-column OTA scores, **PR-S1** ships the obstacle/audit foundation (`S4`) together with the `20px` off-grid-snapping crossing-aware A\* core (`S3` core); **PR-S2** ships DC-potential stratification & horizontal mirror unfolding (`S2`); **PR-S3** then lifts the `360px/520px` auto-stub cutoff for `<=25`-device analog blocks alongside 2-pass negotiated rip-up & honest stub scoring (`S1` + `S3` rip-up).

### PR-S1 (`v2.6.1`): Solid-Wire Integrity, Port/Ground Obstacles & Anti-Cheat Scoring
- **Fixes Gaps:** `S1`, `S4`
- **Target Files:**
  - `src/cktir/render_svg.py`
  - `tests/test_v15_clean_routing.py`, `tests/test_v15_pillar1_benchmarks.py`
  - `docs/assets/*.svg` (refreshed previews if needed)
- **Interface & Schema Contracts:**
  - `LayoutMetrics`: add optional `floating_ports: int = 0` included in `hard_gates_passed` (`self.floating_ports == 0`).
  - `_route_net_orthogonal(..., allow_distant_stubs: bool = True, min_stub_span_x: float = 900.0)`
  - `compile_schematic(..., max_stub_span_x: float | None = None)`: defaults to routing single-page analog modules (`<= 25` devices) completely as solid conductors unless hierarchical multi-pin bus stubs apply.
- **Concrete Implementation Steps:**
  1. Remove the `360px / 520px` auto-stub cutoff (`_DISTANT_SPAN_X = 360.0`, `_DISTANT_MANHATTAN = 520.0`) for intra-page analog modules (`len(devices) <= 25` and `len(instances) == 0`); escalate directly to the orthogonal A\* router instead of short-circuiting to `_render_distant_stubs()`.
  2. Penalize `distant_net_stubs` explicitly inside `compile_schematic` scoring (`- 4.0 * stub_penalized_nets`, exempting only hierarchical sub-module multi-bit buses on `instances >= 2` blocks when full wire routing fails). Ensure `04_folded_cascode_ota` cannot score `> 90` while leaving disconnected stubs.
  3. Register rendered ground-flag bounding boxes (`draw_ground_flag`), power-flag bounding boxes (`draw_power_flag`), and port-badge bounding boxes (`draw_port_badge`) in `all_bboxes` **before** `_route_net_orthogonal` runs, preventing wires from passing through ground/VDD symbols (`Q1` `VSS` in `BANDGAP_REF`) or port badges (`CLKB_S` in `SAR_ADC_8B_TOP`).
  4. Extend `audit_svg_connectivity` to verify every module port has a connected wire touching its port-badge anchor (eliminating isolated `VBG`/`VBP1` badges).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT break `PlacementSolver` Protocol or rename `CompiledSchematic` fields consumed by `web_viewer.py` (`/api/metrics`).
  - Preserve `DIFF_STAGE` and `STRONGARM_COMP` symmetry cleanliness (`score >= 88.0`, `overlaps == 0`, `wire_device_crossings == 0`).
- **Risk & Mitigation:**
  - **Risk:** Enforcing `distant_net_stubs` penalties and `Port`/`GND` obstacle checks will lower existing scores on unrefactored multi-column pages temporarily until `PR-S2` and `PR-S3` land.
  - **Mitigation:** Gate `test_v15_pillar1_benchmarks.py` during `PR-S1` on `overlaps == 0`, `wire_device_crossings == 0`, `connectivity_opens == 0`, `floating_ports == 0`, then tighten `distant_net_stubs == 0` for Pillar 1 analog blocks upon `PR-S3` completion.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v15_clean_routing.py tests/test_v15_pillar1_benchmarks.py tests/test_schematic_compiler.py
  ```
  - `floating_ports == 0` and `device_overlaps == 0` across all `23` benchmark cells.
  - `08_bandgap_ref` and `04_folded_cascode_ota` show `0` symbol-vs-ground-flag overlaps and `0` floating port badges.

---

### PR-S2 (`v2.6.2`): Universal DC-Potential Stratification & Mirror Column Unfolding
- **Fixes Gap:** `S2`
- **Target Files:**
  - `src/cktir/render_svg.py`
  - `src/cktir/motifs.py`
  - `tests/test_v15_pillar1_benchmarks.py`, `tests/test_v21_sar_tran_and_pdk_ci.py`
- **Interface & Schema Contracts:**
  - `_compute_dc_potential_rows(module: Module, motifs: list[Motif], power_rails: set[str], ground_rails: set[str]) -> dict[str, int]`
  - `GridSlotPlacementSolver`: enforce invariant `rail_y_top < min_device_y` and `max_device_y < rail_y_bottom`.
- **Concrete Implementation Steps:**
  1. **Strict Rail-Bound Polarity**: Anchor the unified `VDD` horizontal bus strictly at the top track (`y = rail_top_y`) and `VSS`/`GND` below the lowest active row; forbid placing any transistor (`nmos`, `pmos`, `npn`, `pnp`) above `VDD` or below `VSS` (eliminates `M6`/`M7` floating above `VDD` in `04_folded_cascode_ota`).
  2. **DC-Potential BFS Stratification**: Compute normalized potential rank per net (`VDD = 1.0`, `VSS/GND = 0.0`, diffused via source/drain paths and passives) so PMOS pull-ups/mirrors sit in upper rows, cascode/differential pairs sit in middle rows, and NMOS sinks/BJTs-to-ground sit in lower rows consistently across arbitrary unseen topologies.
  3. **Horizontal Mirror Branch Unfolding**: In `detect_motifs()` + `GridSlotPlacementSolver`, group all MOS devices sharing the same diode-connected mirror gate net (`current_mirror` extended beyond 2 devices, e.g., `MP1/MP2/MP3` in `08_bandgap_ref`) into parallel horizontal columns on the same PMOS row rather than stacking them vertically, and place their downstream resistive/BJT loads (`R1`/`Q1`, `R2`/`Q2`) directly beneath each branch column.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT add external dependencies (`scipy`, `highspy`); keep pure Python stdlib.
  - Preserve deterministic output across `GridSlotPlacementSolver` and `SimulatedAnnealingPlacementSolver(seed=42)`.
- **Risk & Mitigation:**
  - **Risk:** Wide parallel mirror unfolding may widen aspect ratio (`> 3.5`) on large modules.
  - **Mitigation:** Compact unused horizontal gaps to `140–160px` column pitch and allow `bias_gen` wings to sit left/right of the main differential core.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v15_pillar1_benchmarks.py tests/test_v21_sar_tran_and_pdk_ci.py
  ```
  - `0` devices placed with `bbox.y1 < vdd_rail_y` across all `23` benchmark cells.
  - `08_bandgap_ref` renders `MP1`, `MP2`, `MP3` aligned in the top PMOS mirror row with `VBG` cleanly wired.

---

### PR-S3 (`v2.6.3`): `20px` Channel Grid, Orthogonal Wire Pass-Through & Negotiated Rip-Up Router
- **Fixes Gap:** `S3`
- **Target Files:**
  - `src/cktir/render_svg.py`
  - `tests/test_v15_clean_routing.py`, `tests/test_v15_pillar1_benchmarks.py`
- **Interface & Schema Contracts:**
  - `_ASTAR_GRID = 20.0`, `_ASTAR_MAX_EXPANSIONS = 25000` (with straight-through crossing cost `STEP=1, BEND=3, WIRE_CROSS=5`).
  - `_render_wire_jump_arcs(segments: list[...], ...)` (optional SVG jumper arc or clean non-junction crossing + explicit junction dot only on confirmed same-net T/4-way joins).
  - `audit_svg_connectivity`: recognize clean perpendicular crossings (without junction dots or jumper arcs) as **non-connecting** across distinct nets!
- **Concrete Implementation Steps:**
  1. **Coarsen A\* Grid to `20.0` Units & Raise Budget**: Cuts search states per unit area by `4x`, letting A\* find complete Manhattan paths across `800–1,400px` schematics cleanly within `< 15ms`.
  2. **Legal Perpendicular Wire Crossings**: Update `_segment_conflicts_prior_wires()` and `_astar_pair_orthogonal()` so **perpendicular non-coincident crossings are legal at `WIRE_CROSS` penalty**, while enforcing:
     - Zero collinear overlap with foreign nets;
     - Zero T-junction / corner (`nd != prev_dir`) on top of any foreign-net cell;
     - Update `audit_svg_connectivity()` so two perpendicular segments without a rendered junction circle (`<circle .../>`) at their intersection are treated as non-shorted crossing wires (matching standard IEEE schematic conventions).
  3. **2-Pass Negotiated Rip-Up & Reroute**: Sort nets shortest-HPWL first; if any net fails A\* or lands in stubs while single-page analog, increment congestion history cost on shared channels, rip up conflicting longer nets, and reroute in pass 2.
  4. **Eliminate Multi-Tag `CLK` Splitting in Symmetric Cells**: Route shared clock nets (`CLK` in `STRONGARM_COMP`) along outer left/right vertical trunk corridors with unified `VDD` taps (zero redundant mid-canvas `VDD` flags when top rail is reachable cleanly).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT draw diagonal 45° segments outside explicitly detected `cross_coupled_pair` motifs.
  - Zero regression in `audit_svg_connectivity` short/open detection: T-joins without junction dots or unintended collinear overlaps must still raise `connectivity_shorts > 0` / `connectivity_opens > 0`.
- **Risk & Mitigation:**
  - **Risk:** Permitting perpendicular crossings in `audit_svg_connectivity` could mask real accidental shorts if two crossing nets happen to end/bend at the crossing point.
  - **Mitigation:** Only treat crossings as isolated when **both** segments extend strictly past `(cx, cy)` (`t in (eps, 1-eps)`) with **no** endpoint, corner vertex, pin, or `<circle>` junction within `tol` of `(cx, cy)`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  ```
  - All `12` `benchmarks/analog_ip/*.ckt.json` modules pass with **`distant_net_stubs == 0`**, `wire_device_crossings == 0`, `device_overlaps == 0`, `connectivity_opens == 0`, `connectivity_shorts == 0`.
  - `sar_adc_top.ckt.json` reduces `distant_net_stubs` from `27` to `<= 8` (buses routed into clean trunk bundles rather than isolated pills).

---

### PR-S4 (`v2.7.0`): `SchematicCompilerPlugin` Entry-Point Boundary & Sub-Package Refactor
- **Fixes Gap:** `S5` (unblocks external standalone renderer project / `cktir[milp]` cleanly per `v2.7` roadmap).
- **Target Files:**
  - `src/cktir/render_svg.py` (or `src/cktir/schematic/` sub-package preserving `from cktir.render_svg import ...` 100% re-exports)
  - `src/cktir/cli.py`, `src/cktir/web_viewer.py`, `src/cktir/mcp_server.py`, `src/cktir/__init__.py`
  - `pyproject.toml` (`[project.entry-points."cktir.schematic_compilers"]`)
  - `docs/architecture.md`, `tests/test_schematic_compiler.py`
- **Interface & Schema Contracts:**
  ```python
  @runtime_checkable
  class SchematicCompilerPlugin(Protocol):
      name: str
      def compile(
          self,
          module: Module,
          *,
          dc_op: Mapping[str, float] | None = None,
          solver: str = "default",
      ) -> CompiledSchematic: ...
  ```
  - Registry helpers (`cktir/render_svg.py` or `cktir/schematic/`):
    - `register_schematic_compiler(plugin: SchematicCompilerPlugin) -> None`
    - `discover_schematic_compilers(*, force: bool = False) -> list[str]`
    - `get_schematic_compiler(name: str) -> SchematicCompilerPlugin`
    - `list_schematic_compilers() -> list[str]`
  - CLI & Web parity: `cktir render --compiler default|<plugin_name>` and `/api/metrics?compiler=...`.
- **Concrete Implementation Steps:**
  1. Register `BuiltinSchematicCompiler` (`name = "builtin"`) under `[project.entry-points."cktir.schematic_compilers"]` in `pyproject.toml` mirroring `cktir.backends` and `cktir.simulators`.
  2. Wire `--compiler` across `compile_schematic` / `render_module_svg` / `cli.py` / `web_viewer.py` / `mcp_server.py`, wrapping any external compiler plugin output automatically with `audit_svg_connectivity()` hard-gate verification so third-party renderers cannot silently emit broken connectivity!
  3. Split internal `render_svg.py` (`~2k+ LOC`) cleanly into `src/cktir/schematic/` (`_metrics.py`, `_routing.py`, `_placement.py`, `_audit.py`, `_compiler.py`) while keeping `cktir/render_svg.py` as a 100% backward-compatible shim re-exporting all public & tested symbols.
  4. Document external renderer packaging template in `docs/architecture.md` (how a standalone package such as `cktir-flow` with `highspy` MILP, `scipy` continuous fields, or native C A\* acceleration registers itself with `pip install cktir-flow` without touching `cktir` core).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT bundle `highspy`, `numpy`, or `scipy` into `dependencies` in `pyproject.toml`.
  - Preserve every existing import (`from cktir.render_svg import ...` and `from cktir import ...`).
- **Risk & Mitigation:**
  - **Risk:** Splitting `render_svg.py` could break existing test imports of private helpers (`_compute_compactness_metrics`, etc.).
  - **Mitigation:** Re-export all module symbols cleanly in `src/cktir/render_svg.py` and verify the full `180`-test suite passes unchanged.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  PYTHONPATH=src python -m cktir.cli info
  ```
  - `cktir info` lists registered schematic compilers (`builtin`).
  - Unit test dynamically registers a mock `entry_points`-style `SchematicCompilerPlugin`, verifies `cktir render --compiler <custom>` delegates to it, and confirms `audit_svg_connectivity` runs on the returned `CompiledSchematic`.

---

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@29fa598`) | Target After `PR-S1 – PR-S4` |
|---|---|---|
| **`04_folded_cascode_ota` stubs / score / devices-above-VDD** | `stubs=7`, `score=95.2` *(inflated)*, `M6/M7` above `VDD` | **`stubs=0`**, `score >= 82.0` *(honest)*, **`0` devices above `VDD`**, `0` floating ports |
| **`08_bandgap_ref` stubs / floating `VBG` / `Q1` `VSS` overlap** | `stubs=3`, floating `VBG`, `Q1` `VSS` hits wires | **`stubs=0`**, **`0` floating ports**, **`0` rail-flag collisions**, horizontal `MP1/2/3` mirror |
| **`10_strongarm_comparator` stubs / extra mid `VDD` flags** | `stubs=1` (`CLK` x4 tags), 2 extra `VDD` flags | **`stubs=0`**, unified top `VDD` rail, `score >= 88.0` |
| **`02_two_stage_miller_ota` stubs** | `stubs=2` (`S1_OUT`, `VBIAS`) | **`stubs=0`**, direct orthogonal `S1_OUT -> RZ -> CC -> OUT` |
| **All `12` Pillar 1 `analog_ip/` net stubs** | `30` total `distant_net_stubs` across `12` cells (`02:2, 03:2, 04:7, 05:4, 06:6, 07:2, 08:3, 09:1, 10:1, 11:2`) | **`0` `distant_net_stubs` across all `12` Pillar 1 cells** |
| **`sar_adc_top` (`SAR_ADC_8B_TOP`) stubs** | `stubs=27`, `score=78.6` | **`stubs <= 8`**, clean bus bundles, `floating_ports == 0` |
| **Core Package Size (`src/cktir/`)** | `27` files, `13,383` non-blank/non-comment LOC (`15,103` raw lines), `0` runtime deps | **`<= 15.5k` non-blank/non-comment LOC cap intact**, `0` runtime deps, plugin hook ready |

---

## 5. Roadmap Handoff & LOC Budget Check

- **Within Core (`<= 14.2k LOC`)**: `PR-S1` through `PR-S3` make CktIR's zero-dependency built-in schematic renderer produce honest, full-solid-wire, polarity-correct schematics across unseen multi-stage analog topologies (replacing label-stub shortcuts with clean `20px` orthogonal A\* + rip-up routing).
- **Clean Handoff to Standalone Heavy Renderer (`v2.7+`)**: Once `PR-S4` ships `[project.entry-points."cktir.schematic_compilers"]`, heavyweight industrial aesthetic engines (`highspy` MILP solver `cktir[milp]`, continuous `L-BFGS-B` fields, multi-lane flow partitioning, 34-feature scorers, or C-accelerated routing) can evolve in an **independent repository/package** (`pip install cktir-flow`) while leaving `cktir` core lean, auditable, and strictly under `15.5k LOC` through `v3.0`.
