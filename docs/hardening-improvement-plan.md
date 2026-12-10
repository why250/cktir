# CktIR Hardening & Depth-Closure Improvement Plan (`v2.4.1 – v2.4.5`)

> **Context:** Following the rapid completion of `v1.5 – v2.4.0` (`24` Python modules, `~10.1k LOC` in `src/cktir/`, `133 passed` unit tests + live `ngspice` CI, Pillar 1 Analog IP & Pillar 2 8-bit SAR ADC modules), an implementation-level code audit identified **five concrete engineering depth gaps** where interfaces and smoke tests exist but real circuit rigor lags behind production standards.
>
> **Purpose:** Execute five focused hardening PRs (`v2.4.1 → v2.4.5`, `+1.2k–1.8k LOC` total) **before or alongside** [`docs/roadmap-v2.4-v3.0.md`](roadmap-v2.4-v3.0.md), turning behavioral/single-point prototypes into transistor-accurate, self-auditing subsystems.

---

## 1. Audited Depth Gaps in `v2.4.0`

| # | Gap Area | Current Code Observation (`v2.4.0`) | Target Production Standard |
|---|---|---|---|
| **G1** | **SAR ADC Transistor-Level Simulation Loop** | `benchmarks/sar_adc/cdac_array_8b.ckt.json` uses uniform `16f` capacitors (`C_P<0:7>`) rather than binary weighting; `sar_logic_8b.ckt.json` wires all 8 bit-slices to the same `CLK_COMP` edge without a bit-sequencer strobe; `sar_adc_tb.ckt.json` has DC sources and no `.tran`/`sim.models`; `tests/test_v21_sar_tran_and_pdk_ci.py` verifies `measure_transient_adc()` using a single behavioral `B_ADC` source rather than `SAR_ADC_8B_TOP`. | Real hierarchical transistor-level `SAR_ADC_8B_TOP` executes coherent transient conversion in `ngspice` with sequential SAR bit cycling, producing verified 8-bit ENOB/SNDR/SFDR under `@spec`. |
| **G2** | **Independent Geometric Connectivity Reconstruction** | `src/cktir/render_svg.py` (`~1.2k LOC`) checks overlaps and wire-device crossings using internal router/solver coordinates, lacking an independent netlist extraction check over emitted wire geometry, explicit symmetry-safe SCC feedback cuts, and eccentric MOSFET channel-axis alignment (`axis_anchor`). | Zero-trust verifier reconstructs electrical connectivity strictly from final wire endpoints, junctions, pins, and net/port labels (`opens == 0`, `shorts == 0`) on every rendered schematic. |
| **G3** | **`Xschem` Anchor Alignment & Multi-Param Spec Optimizer** | `src/cktir/backends_eda.py` (`XschemBackend.render_xschem_sch`) calls `solve_d4_zero_jog_origin(offsets, {}, ...)` with empty `target_anchors` and overwrites `(ox, oy)` via grid snap; `src/cktir/workbench.py` (`optimize_specs()`) only performs a 1D grid sweep over a single scalar parameter without `@match`-synchronized multi-parameter search. | Real neighbor-anchor D4 origin solving with orthogonal multi-segment Xschem/KiCad wires; multi-parameter coordinated optimization via `transact_edits` preserving `constraints.match`. |
| **G4** | **Empirical Capacitance Extraction & Live Open-PDK Parity** | `src/cktir/gmid.py` (`_estimate_oxide_caps_per_w`) computes gate/drain caps from analytical `tox` approximations instead of `.ac`/`.op` extraction; real `PDK_ROOT` BSIM4 corner packs are not exercised against live `ngspice` fixtures in CI. | Small-signal cap extraction directly from `ngspice` sweeps, plus verified open-PDK corner fixture testing `LoweringRule.max_bin_w` folding across `op`, `ac`, and `tran`. |
| **G5** | **Motif-Preserving Flat SPICE Decomposition** | `src/cktir/import_spice.py` (`decompose_flat_spice_module`) partitions flat netlists via inverse-degree greedy clustering without respecting `motifs.py` boundaries, risking splitting a differential pair, current mirror, or latch across two `BLK_xx` modules. | Super-node pre-clustering keeps matched pairs, diff pairs, mirrors, and cross-coupled latches atomic inside single blocks, benchmarked on 1k–2.5k device netlists with SVS proof. |

---

## 2. Sequenced Hardening Execution Plan (`PR-1` $\rightarrow$ `PR-5`)

### PR-1 (`v2.4.1`): Electrical Physics & Live Transistor Simulation for Pillar 2 SAR ADC
- **Fixes Gap:** **G1** (unblocks real mixed-signal signoff ahead of `v2.7` nightly CI).
- **Target Files:**
  - `benchmarks/sar_adc/cdac_array_8b.ckt.json`
  - `benchmarks/sar_adc/sar_logic_8b.ckt.json`, `benchmarks/sar_adc/sar_clk_gen.ckt.json`, `benchmarks/sar_adc/sar_bit_slice.ckt.json` (plus optional `sar_seq_stage.ckt.json`)
  - `benchmarks/sar_adc/bootstrap_sw.ckt.json`, `benchmarks/sar_adc/strongarm_comp.ckt.json`
  - `benchmarks/sar_adc/sar_adc_tb.ckt.json`
  - `tests/test_v21_sar_tran_and_pdk_ci.py`
- **Concrete Implementation Specs:**
  1. **Binary-Weighted (or Split-Bridge) CDAC (`cdac_array_8b.ckt.json`)**: Replace uniform `16f` on `C_P<0:7>` / `C_N<0:7>` with explicit binary-weighted unit multiples (e.g., `16f` LSB through `2048f` MSB, or explicit `4b + 4b` bridge capacitor topology with `C_BRIDGE`) and add explicit `constraints.match` ratio groups.
  2. **Sequential SAR Strobe Ring (`sar_logic_8b.ckt.json`)**: Add a daisy-chained bit-enable/shift sequencer (`CLK_BIT7` $\rightarrow$ ... $\rightarrow$ `CLK_BIT0` gated by comparator `RDY`) so MSB-to-LSB bit slices resolve sequentially instead of firing simultaneously on `CLK_COMP`.
  3. **Explicit Bulk Terminals & Live Testbench (`sar_adc_tb.ckt.json`)**: Bind `B=VSS`/`B=VDD` explicitly across all SAR MOSFETs (eliminating implicit bulk warnings under `--strict`), and configure `sar_adc_tb.ckt.json` with a coherent `vsrc.sin` differential input, `vsrc.pulse` sample/conversion clock, open BSIM4 `level=14` models, `.tran` directive, and `.ic`/`uic` convergence options.
  4. **Transistor-Level CI Gate (`tests/test_v21_sar_tran_and_pdk_ci.py`)**: Keep the fast behavioral `B_ADC` sanity test and add a dedicated `@pytest.mark.sim` integration test running `SAR_ADC_8B_TB` in `ngspice` (e.g., 32- or 64-point coherent window) through `measure_transient_adc()` + `evaluate_specs()`.
- **Definition of Done:**
  - `cktir validate --strict benchmarks/sar_adc/sar_adc_tb.ckt.json` passes with `0` warnings.
  - Live `ngspice` simulation of `SAR_ADC_8B_TB` completes with `ENOB >= 6.5` bits (fast CI window) and `FrozenRunSnapshot.signoff_eligible == True`.

---

### PR-2 (`v2.4.2`): Zero-Trust Connectivity Audit & Deterministic Flow/Anchor Hardening
- **Fixes Gap:** **G2** (elevates schematic correctness from solver-assumed to independently proved).
- **Target Files:**
  - `src/cktir/render_svg.py`
  - `src/cktir/motifs.py`
  - `tests/test_schematic_compiler.py`, `tests/test_v15_pillar1_benchmarks.py`
- **Concrete Implementation Specs:**
  1. **Zero-Trust Geometric Connectivity Reconstruction (`audit_svg_connectivity`)**: Implement an independent post-render verifier accepting only emitted `CompiledSchematic` wire polylines, junction coordinates, device pin world coordinates, and visible net/port labels. Build a disjoint-set equivalence graph strictly from geometric contact (`endpoint-on-pin`, `T-junction-on-segment`, shared net-stub/power-rail labels) — ignoring router internal net metadata — and fail any layout where reconstructed connectivity mismatches `Module` topology (`opens > 0` or `shorts > 0`).
  2. **Channel Axis Anchor (`axis_anchor`) & SCC Feedback Cuts**: Add per-symbol conduction-axis offsets in `render_svg.py` so stacked cascode/StrongARM/bias transistors align drain-source axes cleanly instead of bounding-box centers. Isolate feedback loops via Tarjan SCC with symmetry-guard checks (never cut half of a `diff_pair`, `current_mirror`, or `cross_coupled_pair`) before column ranking, then route feedback along dedicated outer top/bottom lanes.
  3. **Wire Pass-Through Invariant**: Enforce straight-only continuation (`prev_dir == next_dir`) whenever `_astar_pair_orthogonal` crosses an occupied perpendicular wire cell, rejecting corners or T-taps over unrelated conductors.
- **Definition of Done:**
  - `audit_svg_connectivity` passes with `opens == 0` and `shorts == 0` across all `examples/` and all 22 `benchmarks/` circuits under both `--solver grid` and `--solver sa`.

---

### PR-3 (`v2.4.3`): Neighbor-Anchor D4 Origin Solving & Orthogonal EDA Wire Routing
- **Fixes Gap:** **G3 (EDA Geometry Calibration)** (aligns `Xschem`/`KiCad`/`LTspice` output with native symbol pin geometry).
- **Target Files:**
  - `src/cktir/backends_eda.py`
  - `tests/test_v05_sdk_and_backends.py`, `tests/test_v17_dual_track_d4_xschem.py`
- **Concrete Implementation Specs:**
  1. **Actual Neighbor Anchor Construction**: Replace `solve_d4_zero_jog_origin(offsets, {}, ...)` in `XschemBackend.render_xschem_sch` (and unify helper across `KiCadBackend`/`LTspiceBackend`) with real `target_anchors` derived from connected neighboring pin/port/column positions; remove the subsequent fixed grid overwrite (`ox = _snap_grid(target_x, 20.0)`), snapping directly through the D4 solver's optimal origin so pin exit axes line up with zero added bends.
  2. **Multi-Pin Orthogonal Trunk Wires in `XschemBackend`**: Upgrade the `len(uniq) == 2` check in `backends_eda.py` to emit Manhattan trunk + drop `N x1 y1 x2 y2` wires (plus collision-checked junctions) for multi-fanout internal nets, reserving `lab_pin.sym` for IO ports, supplies, and distant stubs.
  3. **Roundtrip Reconciliation**: Verify D4 orientation invariants (`R0`/`MY`/`R90`/`R180`/`R270`) preserve 1-WL equivalence via `verify_eda_roundtrip_svs()`.
- **Definition of Done:**
  - `verify_eda_roundtrip_svs()` passes for `kicad`, `xschem`, and `ltspice` across Pillar 1 (`diff_stage`, `two_stage_opamp`, `04_folded_cascode_ota`, `10_strongarm_comparator`) with measurable reduction in pin alignment error (`err == 0` on direct 2-pin pairs).

---

### PR-4 (`v2.4.4`): Multi-Parameter Spec Optimizer & Live Cap-Extracted Open-PDK LUT
- **Fixes Gap:** **G3 (Optimizer)** & **G4** (`gmid.py` capacitance accuracy & open-PDK verification).
- **Target Files:**
  - `src/cktir/workbench.py`, `src/cktir/mcp_server.py`, `src/cktir/cli.py`
  - `src/cktir/gmid.py`, `src/cktir/sdk.py`
  - `tests/test_v16_gmid_pvt_and_parity.py`, `tests/test_v23_monte_carlo_and_optimizer.py`, `tests/test_v24_open_pdk_and_extended_metrics.py`
- **Concrete Implementation Specs:**
  1. **Multi-Parameter Coordinated `optimize_specs()`**:
     - Extend `optimize_specs()` (keeping single-param signature backward-compatible) to accept `param_specs: list[dict]` (`name`, `lo`, `hi`, `log_space`, optional `rel_step`) and optimize via deterministic coordinate-descent / Nelder-Mead simplex driven by normalized `@spec` deficit + power penalty.
     - Route all intermediate parameter updates through `transact_edits` (enforcing `constraints.match` and static ERC invariants at every step) and cap MCP JSON receipts at `< 1.5k` tokens (`best_params`, `iterations`, `spec_summary`).
  2. **Small-Signal Capacitance Extraction (`gmid.py`)**:
     - Add `_extract_ac_caps_from_ngspice()` inside `characterize_pdk_gmid_lut()` (measuring gate/drain AC currents at e.g. `1 MHz` across `l_grid`, falling back to `_estimate_oxide_caps_per_w()` only if AC extraction is skipped or fails), populating real PDK-accurate `cgg_per_w`, `cgs_per_w`, `cgd_per_w`, `cdd_per_w` in `GmidLut` v2.
  3. **Open-PDK Corner Smoke Fixture**:
     - Add an isolated test suite (`@pytest.mark.pdk`) testing `resolve_pdk_model_pack()` + `LoweringRule.max_bin_w` folding + live `ngspice` `op/ac/tran` on a minimal valid `.lib`/`.include` multi-corner model tree (`tt`/`ss`/`ff`).
- **Definition of Done:**
  - Multi-parameter `optimize_specs()` converges on a 2-stage Miller OTA (`W_IN`, `W_OUT`, `C_COMP`) meeting simultaneous gain/UGBW/PM `@spec` targets in live `ngspice` tests.
  - `characterize_pdk_gmid_lut()` populates AC-extracted capacitances differing realistically across `L` grid points and passes `schema_version == 2` validation.

---

### PR-5 (`v2.4.5`): Motif-Aware Hierarchical Partitioning for Thousand-Device SPICE
- **Fixes Gap:** **G5** (prevents functional motifs from being torn across block boundaries during `import-spice --decompose`).
- **Target Files:**
  - `src/cktir/import_spice.py`
  - `src/cktir/motifs.py`
  - `tests/test_v20_fft_partition_sar_adc.py`
- **Concrete Implementation Specs:**
  1. **Motif & Match Super-Node Coarsening**: Prior to building the greedy affinity graph in `decompose_flat_spice_module()`, invoke `detect_motifs()` (and parse any explicit match annotations) on the flat module to fuse each `diff_pair`, `current_mirror`, `cascode`, `tail_source`, `cross_coupled_pair`, and `transmission_gate` into an atomic super-node before clustering up to `max_devices_per_block`.
  2. **Scale & Boundary Guardrails**: Keep total device count per leaf block strictly `<= max_devices_per_block` (unless a single super-node exceeds it, emitting a diagnostic rather than splitting a matched pair), minimize inter-block `cut_nets`, and verify flattened equivalence using `check_svs()`.
- **Definition of Done:**
  - On a synthetic 1,000–2,500 device mixed-signal netlist containing embedded OTAs, comparators, and CDAC arrays: `0` matched pairs or diff pairs are split across `BLK_xx` boundaries, every leaf passes `MODULE_TOO_LARGE` (`<= 100` devices), and `cktir svs` proves equivalence against the unpartitioned input.

---

## 3. Handoff into `v2.5 – v3.0` (`docs/roadmap-v2.4-v3.0.md`)

Completing `PR-1` through `PR-5` establishes the hard electrical and geometric guarantees required by [`docs/roadmap-v2.4-v3.0.md`](roadmap-v2.4-v3.0.md):

| Hardening PR | Version | Direct Dependency Unblocked in `v2.5 – v3.0` |
|---|---|---|
| **PR-1 (`SAR_ADC_8B_TOP` Live Tran)** | `v2.4.1` | Directly powers **`v2.7` Full-Transistor SAR Nightly Signoff** & **`v3.0` Mixed-Signal Agent Eval**. |
| **PR-2 (Zero-Trust SVG Audit + Anchors)** | `v2.4.2` | Prerequisite safety net before **`v2.7` Optional `highspy` MILP Placement Solver**. |
| **PR-3 (True D4 Neighbor Anchors + Wires)** | `v2.4.3` | Enables trustworthy **`v2.6` ALIGN / KLayout / Netgen LVS Export** & clean Xschem roundtrips. |
| **PR-4 (Multi-Param Optimizer + AC Caps)** | `v2.4.4` | Foundation for **`v3.0` Multi-Objective PVT + Monte Carlo Pareto Sizing**. |
| **PR-5 (Motif-Aware Decomposition)** | `v2.4.5` | Supports **`v2.5` VLSIR Import** & **`v2.6` Post-Layout PEX Subcircuit Alignment**. |

- **LOC Budget Check:** `PR-1` through `PR-5` add an estimated **`~1,200 – 1,800 LOC`** to `src/cktir/` (bringing total core size from `~10.1k LOC` to `~11.5k – 11.9k LOC`), staying well inside the `<= 15.5k LOC` steady-state guardrail through `v3.0`.
