# CktIR Hardening & Depth-Closure Improvement Plan (`v2.4.1 – v2.4.5`)

> **Baseline:** `main@709ba93` (`24` Python modules in `src/cktir/`, `11,308 LOC`, `146 passed` unit + live `ngspice` tests, `26/26` `benchmarks/` + `examples/` circuits passing all schematic hard gates with `0` overlaps, `0` wire-device crossings, and `0` label collisions).
>
> **Purpose:** Execute five focused hardening PRs (`v2.4.1 → v2.4.5`, `+1.2k–1.8k LOC` total) **before or alongside** [`docs/roadmap-v2.4-v3.0.md`](roadmap-v2.4-v3.0.md), turning behavioral/single-point prototypes into transistor-accurate, self-auditing subsystems. Authored per [`docs/improvement-plan-template.md`](improvement-plan-template.md).

---

## 1. Code-Audited Depth Gaps (`main@709ba93`)

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | **SAR ADC Transistor-Level Simulation Loop** | `benchmarks/sar_adc/cdac_array_8b.ckt.json` uses uniform `16f` capacitors (`C_P<0:7>`, `C_N<0:7>`) instead of binary weighting; `benchmarks/sar_adc/sar_logic_8b.ckt.json` wires all 8 bit-slices (`XBIT0..7`) to the same `CLK_COMP` edge without a bit-sequencer strobe; `benchmarks/sar_adc/sar_adc_tb.ckt.json` lacks `.tran` / `sim.models`; `tests/test_v21_sar_tran_and_pdk_ci.py` exercises `measure_transient_adc()` only on a behavioral `B_ADC` source rather than `SAR_ADC_8B_TOP`. | Real hierarchical transistor-level `SAR_ADC_8B_TOP` executes coherent transient conversion in `ngspice` with sequential MSB-to-LSB cycling, producing verified 8-bit ENOB/SNDR/SFDR under `@spec`. |
| **G2** | **Independent Geometric Connectivity Reconstruction** | `src/cktir/render_svg.py:compile_schematic` checks overlaps and wire-device crossings using internal router/solver coordinates rather than reconstructing electrical connectivity from emitted SVG geometry. PR #33 (`709ba93`) aligned StrongARM vertical columns and multi-stage complementary CS drains, but general cascode/folded-cascode/bias `axis_anchor` alignment, symmetry-safe SCC feedback cuts, and perpendicular wire pass-through enforcement remain unimplemented. | Zero-trust verifier reconstructs electrical connectivity strictly from final wire polylines, junctions, pin world coordinates, and net/port labels (`opens == 0`, `shorts == 0`) on every rendered schematic; generalized `axis_anchor` + SCC feedback lane routing + strict crossing invariant. |
| **G3** | **`Xschem` Anchor Alignment & Multi-Param Spec Optimizer** | `src/cktir/backends_eda.py:XschemBackend.render_xschem_sch` calls `solve_d4_zero_jog_origin(offsets, {}, ...)` with empty `target_anchors` and overwrites `(ox, oy)` via grid snap; `src/cktir/workbench.py:WorkbenchKernel.optimize_specs` only sweeps a single scalar parameter without `@match`-synchronized multi-parameter search. | Real neighbor-anchor D4 origin solving with orthogonal multi-segment Xschem/KiCad wires (`err == 0` on direct 2-pin pairs); deterministic multi-parameter coordinated optimization via `transact_edits` preserving `constraints.match`. |
| **G4** | **Empirical Capacitance Extraction & Live Open-PDK Parity** | `src/cktir/gmid.py:_estimate_oxide_caps_per_w` estimates gate/drain caps from analytical `tox` approximations instead of `.ac`/`.op` extraction inside `characterize_pdk_gmid_lut()`; multi-corner `PDK_ROOT` BSIM4 packs + `LoweringRule.max_bin_w` folding are not exercised together in live `ngspice` CI fixtures. | Small-signal AC cap extraction directly from `ngspice` sweeps (with analytical fallback), plus verified open-PDK multi-corner (`tt`/`ss`/`ff`) fixture testing `max_bin_w` folding across `op`, `ac`, and `tran`. |
| **G5** | **Motif-Preserving Flat SPICE Decomposition** | `src/cktir/import_spice.py:decompose_flat_spice_module` partitions flat netlists via inverse-degree greedy clustering without calling `motifs.py:detect_motifs`, risking splitting a differential pair, current mirror, or latch across two `BLK_xx` modules. | Super-node pre-clustering keeps matched pairs, diff pairs, mirrors, cascodes, and cross-coupled latches atomic inside single blocks, benchmarked on 1k–2.5k device netlists with SVS proof. |

---

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. LOC (`src/cktir/`) | Risk | CI Runtime Impact |
|---|---|---|---|---|---|---|---|
| **PR-1** | `v2.4.1` | G1 | None | PR-2, PR-4, PR-5 | `+150` (mostly `benchmarks/` + tests) | **High** (SPICE tran convergence) | `+15–35s` (`@pytest.mark.sim`) |
| **PR-2** | `v2.4.2` | G2 | None | PR-1, PR-4, PR-5 | `+350–450` | **Medium** (router/label regressions) | `+2s` |
| **PR-3** | `v2.4.3` | G3 (EDA) | Soft: PR-2 anchor conventions | PR-1, PR-4, PR-5 | `+250–350` | **Low–Medium** (D4 orientation parity) | `+2s` |
| **PR-4** | `v2.4.4` | G3 (Opt) + G4 | None | PR-1, PR-2, PR-3, PR-5 | `+350–500` | **Medium** (AC cap / multi-param convergence) | `+8–15s` (live `ngspice`) |
| **PR-5** | `v2.4.5` | G5 | None | PR-1, PR-2, PR-3, PR-4 | `+150–250` | **Low** | `+2s` |

**Recommended Sequence:** Start with **PR-2** (fast, high leverage safety net for all schematic work) and **PR-5** (self-contained, low risk) or run **PR-1** in parallel once transient timing budget is tuned; follow with **PR-3** and **PR-4**.

---

## 3. Sequenced Hardening PR Specifications (`PR-1` → `PR-5`)

### PR-1 (`v2.4.1`): Electrical Physics & Live Transistor Simulation for Pillar 2 SAR ADC
- **Fixes Gap:** `G1` (unblocks real mixed-signal signoff ahead of `v2.7` nightly CI).
- **Target Files:**
  - `benchmarks/sar_adc/cdac_array_8b.ckt.json`
  - `benchmarks/sar_adc/sar_logic_8b.ckt.json`, `benchmarks/sar_adc/sar_clk_gen.ckt.json`, `benchmarks/sar_adc/sar_bit_slice.ckt.json` (plus optional `sar_seq_stage.ckt.json`)
  - `benchmarks/sar_adc/bootstrap_sw.ckt.json`, `benchmarks/sar_adc/strongarm_comp.ckt.json`
  - `benchmarks/sar_adc/sar_adc_tb.ckt.json`
  - `tests/test_v21_sar_tran_and_pdk_ci.py`
- **Interface & Schema Contracts:**
  - Preserve top-level port names on `SAR_ADC_8B_TOP` and `SAR_ADC_8B_TB` (`VDD`, `VSS`, `VIP`, `VIN`, `CLK`, `D<0:7>` / `D0..D7`).
  - Keep `measure_transient_adc(raw_path, ...)` signature unchanged; ensure `SAR_ADC_8B_TB` declares explicit `@spec` entries for `enob_bits`, `sndr_db`, and `sfdr_db`.
- **Concrete Implementation Steps:**
  1. **Binary-Weighted (or Split-Bridge) CDAC (`cdac_array_8b.ckt.json`)**: Replace uniform `16f` on `C_P<0:7>` / `C_N<0:7>` with explicit binary-weighted unit multiples (`16f` LSB through `2048f` MSB, or explicit `4b + 4b` bridge capacitor topology with `C_BRIDGE`) and add explicit `constraints.match` ratio groups.
  2. **Sequential SAR Strobe Ring (`sar_logic_8b.ckt.json`)**: Add a daisy-chained bit-enable/shift sequencer (`CLK_BIT7` → … → `CLK_BIT0` gated by comparator `RDY`) so MSB-to-LSB bit slices resolve sequentially rather than firing simultaneously on `CLK_COMP`.
  3. **Explicit Bulk Terminals & Live Testbench (`sar_adc_tb.ckt.json`)**: Bind `B=VSS`/`B=VDD` explicitly across all SAR MOSFETs (eliminating implicit bulk warnings under `--strict`), and configure `sar_adc_tb.ckt.json` with a coherent `vsrc.sin` differential input, `vsrc.pulse` sample/conversion clock, open BSIM4 `level=14` models, `.tran` directive, and `.ic`/`uic` convergence options.
  4. **Transistor-Level CI Gate (`tests/test_v21_sar_tran_and_pdk_ci.py`)**: Keep the fast behavioral `B_ADC` unit test and add a dedicated `@pytest.mark.sim` integration test running `SAR_ADC_8B_TB` in `ngspice` (32-point coherent FFT window for CI speed) through `measure_transient_adc()` + `evaluate_specs()`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT remove the fast behavioral `B_ADC` unit test (needed for fast non-`ngspice` environments).
  - Do NOT introduce third-party dependencies or external proprietary PDK files; keep self-contained open BSIM4 models.
  - Keep all 10 `benchmarks/sar_adc/*.ckt.json` modules passing `compile_schematic()` with `0` hard-gate violations.
- **Risk & Mitigation:**
  - **Risk:** Full-transistor 8-bit SAR transient simulation in `ngspice` can stall on timestep-too-small or exceed CI time budget (`> 60s`).
  - **Mitigation:** Use `method=gear`, `reltol=1e-3`, explicit `.ic` on `TOP_P`/`TOP_N`/`VON`/`VOP`, modest clock frequency (`1–10 MHz` with clean `100ps` rise/fall edges), and a 32-sample coherent FFT window targeting `< 30s` wall-clock runtime.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src python3 -m cktir.cli validate --strict benchmarks/sar_adc/sar_adc_tb.ckt.json
  PYTHONPATH=src pytest -q tests/test_v21_sar_tran_and_pdk_ci.py
  ```
  - `validate --strict` passes with `0` warnings and `0` errors.
  - Live `ngspice` simulation of `SAR_ADC_8B_TB` completes in `< 45s` with `enob_bits >= 6.5`, `FrozenRunSnapshot.signoff_eligible == True`, and `10/10` SAR schematics passing hard gates.

---

### PR-2 (`v2.4.2`): Zero-Trust Connectivity Audit & Deterministic Flow/Anchor Hardening
- **Fixes Gap:** `G2` (elevates schematic correctness from solver-assumed to independently proved).
- **Target Files:**
  - `src/cktir/render_svg.py`
  - `src/cktir/motifs.py`
  - `tests/test_schematic_compiler.py`, `tests/test_v15_pillar1_benchmarks.py`, `tests/test_v15_clean_routing.py`
- **Interface & Schema Contracts:**
  - New frozen dataclass in `src/cktir/render_svg.py`:
    ```python
    @dataclass(frozen=True)
    class ConnectivityAuditReport:
        opens: tuple[str, ...]
        shorts: tuple[tuple[str, str], ...]
        passed: bool
    ```
  - New public function `audit_svg_connectivity(compiled: CompiledSchematic, module: Module) -> ConnectivityAuditReport` (exported in `src/cktir/__init__.py`).
  - Extend `LayoutMetrics` with optional `connectivity_opens: int = 0` and `connectivity_shorts: int = 0` (defaulting to `0` for full backward compatibility).
- **Concrete Implementation Steps:**
  1. **Zero-Trust Geometric Connectivity Reconstruction (`audit_svg_connectivity`)**: Parse/inspect only emitted wire segments, junction dots, device/instance pin world coordinates, and visible net/port/rail labels (ignoring router internal net metadata). Build a Union-Find equivalence graph strictly from geometric contact (`endpoint-on-pin` within `1.0px`, `junction-on-segment`, shared stub/port/power-rail labels) and compare net equivalence classes against `Module` topology.
  2. **Generalized Channel Axis Anchor (`axis_anchor`) & SCC Feedback Cuts**: Generalize PR #33's column alignment via explicit per-symbol conduction-axis offsets so stacked cascode, folded-cascode, and bias transistors align drain-source axes cleanly. Isolate feedback loops via Tarjan SCC with symmetry guards (never cut half of a `diff_pair`, `current_mirror`, or `cross_coupled_pair`) before column ranking, routing feedback along dedicated outer top/bottom lanes.
  3. **Wire Pass-Through Invariant**: Enforce straight-only continuation (`prev_dir == next_dir`) whenever `_astar_pair_orthogonal` crosses an occupied perpendicular wire cell, rejecting corners or T-taps over unrelated conductors.
- **Non-Goals & Compatibility Guardrails:**
  - Preserve `stroke-linejoin="miter"` on routed wire `<path>` elements (`test_v12_schematic_quality.py` invariant).
  - Do NOT degrade PR #32/#33 scores on `diff_stage`, `two_stage_opamp`, `02_two_stage_miller_ota`, `03_three_stage_nested_miller_ota`, or `strongarm_comp`.
- **Risk & Mitigation:**
  - **Risk:** Internal 45° cross-coupled latch lines (`box_internal_svg`) or unified power rails could produce false-positive opens/shorts in geometric reconstruction.
  - **Mitigation:** Include `box_internal_svg` diagonal endpoints and `_render_unified_power_rails` bus segments in the geometry collector, and treat diagonal lines as endpoint-only connectors (never mid-segment T-junctions).
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_schematic_compiler.py tests/test_v15_clean_routing.py tests/test_v15_pillar1_benchmarks.py
  ```
  - `audit_svg_connectivity` reports `opens == ()` and `shorts == ()` across all `26/26` `examples/` + `benchmarks/` circuits under both `--solver grid` and `--solver sa`.
  - All 8-dim hard gates remain `0` across all `26` circuits.

---

### PR-3 (`v2.4.3`): Neighbor-Anchor D4 Origin Solving & Orthogonal EDA Wire Routing
- **Fixes Gap:** `G3` (EDA geometry calibration across `Xschem`, `KiCad`, and `LTspice`).
- **Target Files:**
  - `src/cktir/backends_eda.py`
  - `tests/test_v05_sdk_and_backends.py`, `tests/test_v17_dual_track_d4_xschem.py`
- **Interface & Schema Contracts:**
  - Internal helper `_build_neighbor_target_anchors(dev, placed_pins, net_to_pins) -> dict[str, tuple[float, float]]` shared across `XschemBackend`, `KiCadBackend`, and `LTspiceBackend`.
  - Keep `solve_d4_zero_jog_origin(...)` and `verify_eda_roundtrip_svs(...)` public signatures unchanged.
- **Concrete Implementation Steps:**
  1. **Actual Neighbor Anchor Construction**: Replace `solve_d4_zero_jog_origin(offsets, {}, ...)` in `XschemBackend.render_xschem_sch` with real `target_anchors` derived from connected neighboring pin/port/column positions; remove the subsequent fixed grid overwrite (`ox = _snap_grid(target_x, 20.0)`), snapping directly through the D4 solver's optimal origin so pin exit axes line up with zero added bends.
  2. **Multi-Pin Orthogonal Trunk Wires in `XschemBackend`**: Upgrade the `len(uniq) == 2` restriction in `backends_eda.py` to emit Manhattan trunk + drop `N x1 y1 x2 y2` wires (with collision-checked junction coordinates) for multi-fanout internal nets, reserving `lab_pin.sym` for IO ports, supplies, and distant stubs.
  3. **Roundtrip Reconciliation**: Verify D4 orientation invariants (`R0`/`MY`/`R90`/`R180`/`R270`) preserve 1-WL equivalence via `verify_eda_roundtrip_svs()`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT alter `.ckt.json` schema or SVG renderer behavior.
  - Keep all EDA backend outputs strictly valid ASCII `.sch` / `.kicad_sch` / `.asc` syntax with zero external parser dependencies.
- **Risk & Mitigation:**
  - **Risk:** Adding multi-pin `N` trunk wires in Xschem could accidentally short an intermediate pin if a trunk passes through an unrelated symbol pin.
  - **Mitigation:** Reuse obstacle-aware trunk Y selection (shifted clear of symbol pin bounding boxes) and validate every generated netlist with `verify_eda_roundtrip_svs()`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v05_sdk_and_backends.py tests/test_v17_dual_track_d4_xschem.py
  ```
  - `verify_eda_roundtrip_svs()` passes for `kicad`, `xschem`, and `ltspice` across `diff_stage`, `two_stage_opamp`, `04_folded_cascode_ota`, and `10_strongarm_comparator`.
  - Direct 2-pin neighbor pairs report `err == 0` in `solve_d4_zero_jog_origin`.

---

### PR-4 (`v2.4.4`): Multi-Parameter Spec Optimizer & Live Cap-Extracted Open-PDK LUT
- **Fixes Gap:** `G3` (Optimizer) & `G4` (`gmid.py` capacitance accuracy & open-PDK verification).
- **Target Files:**
  - `src/cktir/workbench.py`, `src/cktir/mcp_server.py`, `src/cktir/cli.py`
  - `src/cktir/gmid.py`, `src/cktir/sdk.py`
  - `tests/test_v16_gmid_pvt_and_parity.py`, `tests/test_v23_monte_carlo_and_optimizer.py`, `tests/test_v24_open_pdk_and_extended_metrics.py`
- **Interface & Schema Contracts:**
  - Extend `WorkbenchKernel.optimize_specs(...)` (keeping existing single-`param` kwargs 100% backward-compatible) with:
    - `param_specs: list[dict[str, Any]] | None = None` where each entry has `{"name": str, "lo": float, "hi": float, "log_space": bool = True, "rel_step": float = 0.25}`
    - `method: str = "coordinate"` (`"grid"` | `"coordinate"` | `"nelder_mead"`)
    - `max_evals: int = 24`
  - Expose `param_specs` in `cktir_optimize_specs` MCP tool with compact JSON receipt (`< 1.5k` tokens: `best_params`, `iterations`, `spec_summary`, `converged`).
  - Add `_extract_ac_caps_from_ngspice(models_text, dev_kind, l_val, vgs_grid, vds, vbs) -> dict[str, list[float]] | None` in `src/cktir/gmid.py`, wired into `characterize_pdk_gmid_lut(..., extract_ac_caps: bool = True)`.
- **Concrete Implementation Steps:**
  1. **Multi-Parameter Coordinated `optimize_specs()`**:
     - Implement deterministic coordinate-descent and Nelder-Mead simplex (pure stdlib) minimizing normalized `@spec` deficit + optional power tie-breaker.
     - Route every candidate update through `transact_edits` so `constraints.match` and static ERC invariants hold at every iteration.
  2. **Small-Signal Capacitance Extraction (`gmid.py`)**:
     - Measure gate/drain AC currents via `ngspice` `.ac` (`1 MHz`) across `l_grid` inside `characterize_pdk_gmid_lut()` to populate real `cgg_per_w`, `cgs_per_w`, `cgd_per_w`, `cdd_per_w` in `GmidLut` v2 (`schema_version == 2`), falling back to `_estimate_oxide_caps_per_w()` only if AC extraction is disabled or fails.
  3. **Open-PDK Corner Smoke Fixture**:
     - Add an isolated `@pytest.mark.pdk` test suite creating a self-contained multi-corner (`.lib` / `.include` with `tt`/`ss`/`ff`) BSIM4 fixture tree and exercising `resolve_pdk_model_pack()` + `LoweringRule.max_bin_w` folding + live `ngspice` `op`/`ac`/`tran`.
- **Non-Goals & Compatibility Guardrails:**
  - Zero third-party optimization dependencies (`scipy`/`numpy` NOT added to core).
  - Preserve full backward compatibility for existing single-parameter `optimize_specs(param=..., lo=..., hi=...)` callers and `GmidLut` v1 readers.
- **Risk & Mitigation:**
  - **Risk:** Multi-parameter simplex evaluations in `ngspice` could blow up CI runtime if `max_evals` is unbounded or non-convergent.
  - **Mitigation:** Hard-cap `max_evals` (`default=24`, test fixture `max_evals=12`), cache identical rounded parameter tuples, and early-stop immediately once all `@spec` targets pass with margin.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v16_gmid_pvt_and_parity.py tests/test_v23_monte_carlo_and_optimizer.py tests/test_v24_open_pdk_and_extended_metrics.py
  ```
  - Multi-parameter `optimize_specs()` converges on a 2-stage Miller OTA (`W_IN`, `W_OUT`, `C_COMP`) meeting simultaneous gain/UGBW/PM `@spec` targets in live `ngspice`.
  - `characterize_pdk_gmid_lut()` populates AC-extracted capacitances that vary physically across `L` grid points and pass `schema_version == 2` validation.
  - `@pytest.mark.pdk` passes `tt`/`ss`/`ff` + `max_bin_w` folding across `op`, `ac`, and `tran`.

---

### PR-5 (`v2.4.5`): Motif-Aware Hierarchical Partitioning for Thousand-Device SPICE
- **Fixes Gap:** `G5` (prevents functional motifs from being torn across block boundaries during `import-spice --decompose`).
- **Target Files:**
  - `src/cktir/import_spice.py`
  - `src/cktir/motifs.py`
  - `tests/test_v20_fft_partition_sar_adc.py`
- **Interface & Schema Contracts:**
  - Extend `decompose_flat_spice_module(..., preserve_motifs: bool = True)` (backward-compatible default) and expose `split_motif_count` / `super_node_count` in the decomposition report dictionary.
- **Concrete Implementation Steps:**
  1. **Motif & Match Super-Node Coarsening**: Before running inverse-degree greedy clustering in `decompose_flat_spice_module()`, invoke `detect_motifs()` (plus any parsed match annotations) on the flat module to contract each `diff_pair`, `current_mirror`, `cascode`, `tail_source`, `cross_coupled_pair`, and `transmission_gate` into an atomic super-node.
  2. **Scale & Boundary Guardrails**: Keep total device count per leaf block strictly `<= max_devices_per_block` (if a single super-node exceeds the cap, emit a structured diagnostic instead of silently tearing a matched pair), minimize inter-block `cut_nets`, and verify flattened equivalence via `check_svs()`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT degrade decomposition speed on 2,500-device flat netlists (target `< 2.0s` pure Python).
  - Do NOT alter lossless SPICE import ledger format (`raw_spice_ledger`).
- **Risk & Mitigation:**
  - **Risk:** Overlapping motifs (e.g., a device appearing in both a `cascode` and a `current_mirror`) could cause ambiguous super-node ownership.
  - **Mitigation:** Merge overlapping motif device sets via Union-Find before clustering, with deterministic priority ordering and size cap check.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v20_fft_partition_sar_adc.py
  ```
  - On a synthetic 1,000–2,500 device mixed-signal netlist containing embedded OTAs, comparators, and CDAC arrays: `split_motif_count == 0`, every leaf passes `MODULE_TOO_LARGE` (`<= 100` devices), runtime `< 2.0s`, and `check_svs()` proves structural equivalence against the unpartitioned input.

---

## 4. Quantitative Acceptance Dashboard

| Metric / Verification Gate | Current Baseline (`main@709ba93`) | Target After `v2.4.5` |
|---|---|---|
| `SAR_ADC_8B_TB` live `ngspice` tran ENOB | Behavioral `B_ADC` only (no transistor tran) | `>= 6.5` bits (`signoff_eligible == True`, `< 45s`) |
| Zero-trust SVG connectivity audit (`26` circuits) | Not implemented (router-internal only) | `opens == 0`, `shorts == 0` (`grid` & `sa`) |
| Xschem D4 2-pin neighbor alignment error | Empty `target_anchors` (`{}`) | `err == 0` + 1-WL SVS roundtrip pass |
| `optimize_specs()` parameter dimensionality | 1D scalar grid sweep only | Multi-param coordinated (`transact_edits` + `@match`) |
| `GmidLut` v2 capacitance source | Analytical `tox` approximation | Live `ngspice` `.ac` extraction + `tt`/`ss`/`ff` PDK CI |
| 1k–2.5k device SPICE decomposition split motifs | Unchecked (can split diff pairs/mirrors) | `split_motif_count == 0` + SVS equivalence |

---

## 5. Handoff into `v2.5 – v3.0` (`docs/roadmap-v2.4-v3.0.md`)

Completing `PR-1` through `PR-5` establishes the hard electrical and geometric guarantees required by [`docs/roadmap-v2.4-v3.0.md`](roadmap-v2.4-v3.0.md):

| Hardening PR | Version | Direct Dependency Unblocked in `v2.5 – v3.0` |
|---|---|---|
| **PR-1 (`SAR_ADC_8B_TOP` Live Tran)** | `v2.4.1` | Directly powers **`v2.7` Full-Transistor SAR Nightly Signoff** & **`v3.0` Mixed-Signal Agent Eval**. |
| **PR-2 (Zero-Trust SVG Audit + Anchors)** | `v2.4.2` | Prerequisite safety net before **`v2.7` Optional `highspy` MILP Placement Solver**. |
| **PR-3 (True D4 Neighbor Anchors + Wires)** | `v2.4.3` | Enables trustworthy **`v2.6` ALIGN / KLayout / Netgen LVS Export** & clean Xschem roundtrips. |
| **PR-4 (Multi-Param Optimizer + AC Caps)** | `v2.4.4` | Foundation for **`v3.0` Multi-Objective PVT + Monte Carlo Pareto Sizing**. |
| **PR-5 (Motif-Aware Decomposition)** | `v2.4.5` | Supports **`v2.5` VLSIR Import** & **`v2.6` Post-Layout PEX Subcircuit Alignment**. |

- **LOC Budget Check:** `PR-1` through `PR-5` add an estimated **`~1,250 – 1,700 LOC`** to `src/cktir/` (bringing total core size from `11,308 LOC` to `~12.6k – 13.0k LOC`), staying comfortably inside the `<= 15.5k LOC` steady-state guardrail through `v3.0` while preserving zero third-party runtime dependencies.
