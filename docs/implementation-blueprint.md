# CktIR Implementation Blueprint & Benchmark Verification Plan (`v1.4.1` – `v2.0`)

> **Status:** Completed in `v1.4.1 – v2.0` (followed by `v2.1 – v2.3`). For the active next-phase development plan, see [`docs/roadmap-v2.4-v3.0.md`](roadmap-v2.4-v3.0.md).
>
> **Purpose:** The authoritative engineering specification and phased execution plan for evolving CktIR from its `v1.5` clean-routing baseline (~7.3k LOC) into a production-grade, AI-native open-source analog EDA workbench (~12.8k LOC) verified against real open PDKs and a full hierarchical SAR ADC benchmark.

---

## Architectural Guardrails & Engineering Baseline

Every milestone below must strictly obey four non-negotiable boundaries:

1. **Zero Third-Party Runtime Dependencies in Core**: `src/cktir/` uses Python 3.11+ standard library only. Heavy optional solvers (e.g., `highspy` MILP) or YAML frontends live strictly behind `optional-dependencies` with deterministic stdlib fallbacks.
2. **Lean LOC Budget (10k–15k LOC)**: Current core is ~7.3k LOC across 24 modules. Planned additions through `v2.0` are budgeted at **~5.5k LOC** (target steady state: **~12.8k LOC**).
3. **Three-Tier Anti-Bloat Context Isolation**:
   - **Index Layer** (`cktir.index.txt`): 1 line/module topological map + Merkle hash + motif summary.
   - **Source Layer** (`*.ckt.json` / `.ckt.jsonc` / `.ckt.yaml`): coordinate-free pure topology, expressions, and `constraints.match`.
   - **Materialization Layer** (`.svg`, `.kicad_sch`, `.sch`, `.asc`, `SPICE+RNL`, simulation reports): write-only cold path; MCP returns file paths + compact summaries (`< 1.5k tokens`/call).
4. **Zero Proprietary Coupling & No Layout Reinvention**: Commercial PDKs, vendor callbacks, and proprietary GUI IPC stay in external `cktir.backends` entry-point plugins. Physical mask layout, DRC, and LVS remain delegated to KLayout, Magic, and Netgen.

---

## Part 1 — Core Subsystem Implementation Details

### 1.1 Auto Schematic Compiler: Box IR & P1–P7 Pipeline
**Target modules:** `src/cktir/motifs.py`, `src/cktir/symbols.py`, `src/cktir/render_svg.py`

To scale reliably from 5–20 transistor examples to 30–150+ device analog pages without losing textbook readability, the compiler adopts a **Box IR** abstraction and a deterministic **P1–P7 pipeline**:

- **Box IR (`SchematicBox`)**:
  - Fold recognized analog motifs (`diff_pair`, `current_mirror_bank`, `cascode`, `folded_cascode`, `tail_source`, `source_follower`, `resistor_ladder`, `transmission_gate`, `cross_coupled_pair`) into semantic boxes with fixed internal geometry, bounding boxes, and orthogonal external port assignments (`N`/`S`/`E`/`W`).
  - **45° Cross-Coupled Primitive Isolation**: StrongARM / Double-Tail comparator cross-coupled latches render their signature 45° X-crossings strictly *inside* a dedicated `cross_coupled_pair` Box primitive, exposing standard orthogonal ports externally so the global router stays 100% orthogonal.
- **P1–P7 Compilation Pipeline**:
  - `P1` **Rail & High-Fanout Identification**: Classify `VDD`/`VSS`/`GND`, bias rails, and global clock nets.
  - `P2` **Motif Folding & Box IR Construction**: Build hierarchical `SchematicBox` graph preserving `constraints.match` pairing.
  - `P3` **Three-Lane Flow Partitioning**: Separate main signal flow (left $\rightarrow$ right), vertical DC current stacks (top rail $\rightarrow$ bottom rail), and side bias/control wings.
  - `P4` **2D Slot Placement & Optional MILP**:
    - Default zero-dependency path: deterministic 2D grid slot search + local symmetry refinement.
    - Optional `PlacementSolver` Protocol (`pip install cktir[milp]`, e.g., `highspy`) for 15–60 box pages with a strict `<= 2s` timeout and automatic stdlib fallback.
  - `P5` **Pin Ordering & Distant Net Demotion**: Minimize local crossings; auto-convert cross-block routes exceeding `4 pitches` into directional labeled local stubs.
  - `P6` **State-Aware Orthogonal A\* Routing**: Route over `(x, y, dir)` states with bend penalties and negotiated congestion costs (up to 2 rip-up-and-reroute passes).
  - `P7` **Label Collision Avoidance & SVG Emission**: Subscript-aware label boxes, merged same-paint `<path>` conductors, and 8-dimensional metrics scoring.
- **8-Dimensional Asymmetric Quality Gates (Tiered)**:
  - **Hard Gates (must be `0`, CI-blocking)**: `device_overlaps`, `wire_device_crossings`, `electrical_shorts_or_opens`, `label_collisions`.
  - **Soft Aesthetic Scores (regression-monitored)**: `area_utilization` (target `0.30–0.48`), `aspect_ratio` (`<= 3.5`), `symmetry_deviation`, `wire_bends_and_crossings`.

### 1.2 Dual-Track Fidelity Contracts & `cktir/v0.2` Schema
**Target modules:** `src/cktir/sdk.py`, `src/cktir/measure.py`, `schemas/cktir-v0.2.schema.json`

- **Backward-Compatible Schema Evolution**: Introduce `cktir/v0.2` while keeping 100% read compatibility with `cktir/v0.1` and providing `cktir migrate`.
- **Dual-Track Contracts**:
  - **`process_exact`**: Enforces 1:1 terminal conservation, real PDK model binding, physical parameter envelopes, and declarative lowering operators (`W/nf` multi-finger folding, series/parallel `m`/`s` replication, implicit bulk tie propagation, min `W`/`L` grid checks, and matched geometry ratios).
  - **`functional_equiv`**: Permits ideal/behavioral models for fast iteration only within explicitly declared applicability guards (approved analyses, temperature/bias ranges) and stamps reports with a `NON_SIGNOFF` watermark.
- **Frozen Run Snapshot (`frozen_run_snapshot.json`)**: Every verification run emits a content-hashed receipt binding `ir_merkle_hash`, `pdk_manifest_hash`, exact `simulator_version` (e.g., `ngspice-42+`), solver convergence options (`reltol`, `abstol`, `method`, `maxstep`, `uic`), and 4-state `@spec` verdicts (`pass`, `failed`, `not-evaluated`, `unconstrained`).

### 1.3 D4 Zero-Jog Symbol Alignment & Bidirectional EDA SVS
**Target modules:** `src/cktir/backends_eda.py`, `src/cktir/svs.py`

- **Symbol Calibration (`native_symbols.json`)**: Declare per-tool symbol pin offsets, bounding boxes, and native pin grids (KiCad `50 mil` / `1.27 mm`, Xschem `20 units`, LTspice `16 units`).
- **Constrained D4 Orientation & Origin Solver**: Search across the 8 dihedral transforms (4 rotations $\times$ 2 reflections) to achieve zero-jog pin alignment on the target tool's legal grid while enforcing electrical/readability locks:
  - PMOS source oriented toward supply rail, NMOS source toward ground rail, power/ground flags never inverted, and text labels kept unmirrored.
- **Native `XschemBackend` & Roundtrip SVS**: Add `.sch` emission alongside KiCad and LTspice, and gate all three EDA backends with automated **export $\rightarrow$ netlist readback $\rightarrow$ `cktir svs` 1-WL isomorphism** tests.

### 1.4 Open-PDK `gm/Id` LUT Sizing, Parallel PVT Pool & Zero-Dep Spectral Metrics
**Target modules:** `src/cktir/gmid.py`, `src/cktir/sim.py`, `src/cktir/measure.py`, `src/cktir/workbench.py`, `src/cktir/mcp_server.py`

- **PDK-Extracted `gm/Id` LUTs (`cktir char-pdk`)**:
  - Generate `ngspice` characterization decks sweeping `(L, Vgs, Vds)` to extract `gm/Id`, `Id/W`, `gm/gds`, `fT`, and `Vdsat`, caching compact JSON LUTs in `~/.cktir/luts/` keyed by `(pdk, corner, temp)`.
  - `size_mosfet_gmid()` performs bilinear interpolation on cached LUTs and explicitly tags `source="empirical_fallback"` whenever falling back to empirical constants.
- **Concurrent PVT Worker Pool & Convergence Controls**:
  - Add `WorkbenchKernel.sim_batch(corners, max_workers, timeout_s)` using stdlib `concurrent.futures.ProcessPoolExecutor` with hang-watchdog termination, `.save` node allowlists (bounding `.raw` disk/memory footprint), and `.ic` / `tran ... uic` support for asynchronous circuits.
  - Enforce `Web ≡ CLI ≡ MCP` thin-adapter parity via automated AST parity tests.
- **Zero-Dependency ADC Spectral Engine (`measure.py`)**:
  - Support **event-driven digital code sampling** (reconstructing $D_{\text{out}}[n]$ on `eoc`/`clk` edges) and **uniform resampling** for adaptive-timestep SPICE `.raw` waveforms.
  - Implement Radix-2 FFT using Python stdlib `cmath` (~40 LOC, zero `numpy` dependency) with coherent-sampling checks (Blackman-Harris / Hann window fallback) to compute `ENOB`, `SNDR`, `SFDR`, `THD`, and `SNR` feeding 4-state `@spec` verdicts.

### 1.5 Thousand-Device Flat SPICE Decomposition
**Target module:** `src/cktir/import_spice.py`

Add `cktir import-spice --partition --max-devices 80` as a deterministic 4-stage pipeline:
1. **Device Folding**: Merge parallel/multi-finger/series device stacks and tag dummy devices.
2. **High-Fanout Stripping**: Temporarily detach `VDD`/`VSS`/`GND` and global clock nets before clustering.
3. **Motif-Seeded Clustering**: Partition remaining graph into cohesive `<= 80`-device hierarchical CktIR modules using motif seeds + pure-Python community detection (supporting optional `.ckt_partition.json` user/Agent hints).
4. **Equivalence Proof**: Automatically run `cktir svs` to prove electrical isomorphism between the original flat netlist and the partitioned CktIR package.

---

## Part 2 — Dual-Pillar Open-Source Benchmark Verification Plan (`benchmarks/`)

### Pillar 1: Analog Standard IP Library (`benchmarks/analog_ip/`, 12–15 Cells)
- **PDK Strategy**: Achieve full 12–15 cell coverage on one primary open PDK (`sky130`), plus a 3-cell portability suite (`MOS_GMID_CHAR`, 2-stage Miller OTA, Bandgap) on a secondary open PDK (`gf180mcu` or `ihp-sg13g2`) to validate cross-PDK manifests without doubling maintenance overhead.
- **Cell Suite (Dependency-Ordered)**:
  1. **Unit 0 — `MOS_GMID_CHAR`**: NMOS/PMOS characterization harness producing real `gm/Id` LUTs consumed by all downstream cells.
  2. **Amplifiers (6)**: `5T OTA`, `2-Stage Miller OTA`, `3-Stage Nested Miller OTA`, `Folded-Cascode OTA`, `Rail-to-Rail I/O (RRIO) Op-Amp`, `Fully-Differential OTA + CMFB`.
  3. **References & Regulators (3)**: `Beta-Multiplier Current Reference`, `Bandgap Voltage Reference`, `High-PSRR LDO`.
  4. **Dynamic & Switched-Cap Blocks (3–4)**: `StrongARM Dynamic Comparator`, `Double-Tail Dynamic Comparator`, `Bootstrap Sampling Switch`, `Switched-Cap Integrator / CMFB Stage`.

### Pillar 2: Hierarchical 8/10-bit Differential Monotonic SAR ADC (`benchmarks/sar_adc/`, 30–45 Modules)
A single system-level stress benchmark exercising every major CktIR subsystem simultaneously:
- **Hierarchy**: Differential bootstrap sampling switches (2 modules) + binary-weighted `C<0:9>` differential monotonic CDAC & switch array (10–14 modules) + 45° cross-coupled dynamic comparator (2–3 modules) + asynchronous SAR timing/control chain (`DFF`, `NAND`, `NOR`, delay line, bit slices; 15–22 modules) + top-level coherent-sine testbench.
- **Capabilities Verified**: `C<0:9>` bus expansion, bootstrap switch transient linearity, 45° cross-coupled comparator layout, asynchronous digital convergence (`.ic`/`uic`), `svs.py` high-symmetry bit-slice performance, `cktir measure` FFT/ENOB/SNDR/SFDR `@spec` gates, and KiCad/Xschem bidirectional SVS reconciliation.
- **Two-Tier CI Execution (Avoiding `ngspice` Bottlenecks)**:
  - **PR Fast Gate (`< 2 min`)**: 8-bit configuration + 64-point coherent sampling (`process_exact` analog front-end + `functional_equiv` accelerated digital SAR logic) + full hierarchy `validate`, `render`, and `svs`.
  - **Nightly / Local Signoff**: 8/10-bit full-transistor `process_exact` 256/512-point transient simulation (with `.save` allowlist and `uic`) $\rightarrow$ `ENOB`/`SNDR`/`SFDR` `@spec` verdict $\rightarrow$ KiCad & Xschem roundtrip SVS.

---

## Part 3 — Phased Execution Roadmap & Acceptance Gates (`v1.4.1` $\rightarrow$ `v2.0`)

| Milestone | Core Objective | Target Modules / Files | Budgeted Delta | Acceptance Gate (Definition of Done) |
|---|---|---|---|---|
| **`v1.4.1`** Baseline Convergence | Align package metadata & docs, register `rnl` entry point, add `pytest` markers & benchmark skeleton | `pyproject.toml`, `README.md`, `docs/`, `benchmarks/` | ~300 LOC | `entry_points` discovers `rnl`; `pytest -m "not sim and not pdk"` passes in `< 1s`; 6+ seed benchmarks checked in |
| **`v1.5`** Box IR Schematic Compiler | Box IR + P1–P7 pipeline, 45° cross-coupled Box primitive, state-aware orthogonal A\*, tiered 8-dim gates | `motifs.py`, `symbols.py`, `render_svg.py`, `tests/` | ~1,200 LOC | All 12–15 Pillar 1 cells pass Hard Gates (`== 0`) in `< 150ms`/page; optional `PlacementSolver` Protocol tested |
| **`v1.6`** Real Open-PDK & PVT Pool | `cktir char-pdk` LUTs, parallel `sim_batch` + watchdog, PDK lowering operators, `Web≡CLI≡MCP` AST parity | `gmid.py`, `sim.py`, `sdk.py`, `workbench.py`, `mcp_server.py` | ~1,500 LOC | `ngspice>=42` closes `sky130` `MOS_GMID_CHAR` $\rightarrow$ LUT sizing $\rightarrow$ 5-corner PVT $\rightarrow$ `@spec`; AST parity test passes |
| **`v1.7`** Dual-Track & EDA Roundtrip | `cktir/v0.2` schema, `frozen_run_snapshot`, D4 zero-jog alignment, `XschemBackend`, plugin compliance CLI | `sdk.py`, `backends_eda.py`, `svs.py`, `schemas/` | ~1,200 LOC | `cktir plugin-check` passes; KiCad + Xschem + LTspice achieve export $\rightarrow$ readback $\rightarrow$ `svs` PASS on 5+ hierarchical designs |
| **`v2.0`** SAR ADC & Autonomous Loop | Event-sampled stdlib FFT, `.ic`/`uic`, 1,000-device flat SPICE partitioning, SAR ADC benchmark & MCP sizing loop | `measure.py`, `import_spice.py`, `workbench.py`, `benchmarks/sar_adc/` | ~1,300 LOC | Pillar 2 SAR ADC passes two-tier FFT/ENOB `@spec` + EDA SVS; 1,000+ device flat netlist partitions with SVS PASS; MCP agent converges in $\ge 3$ iterations |
