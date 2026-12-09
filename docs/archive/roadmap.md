# CktIR Long-Term Technical Roadmap

> **Status: Historical / Superseded** — Retained for design history. See [`docs/implementation-blueprint.md`](../implementation-blueprint.md) for the single active roadmap, engineering blueprint, and benchmark verification plan.

> **North Star:** Build an open-source, AI-native analog/mixed-signal EDA workbench centered on **pure circuit IR** — where engineers and AI Agents manage 100k-transistor schematics like Python software, compile textbook-quality vector schematics automatically, and plug in any open or custom simulator/EDA backend.

---

## Architecture Overview Across 5 Long-Term Tracks

| Track | Focus Area | End-State Capability |
|---|---|---|
| **Track 1: Language & AI Infrastructure** | Compact IR, indexing, safe refactoring, SVS | 100:1+ context compression, AST-guarded CRUD, 1-WL bipartite graph isomorphism verification |
| **Track 2: Schematic Compiler** | DOF reduction, placement, routing, scoring | Textbook-grade SVG schematics from coordinate-free IR, zero-overlap hard gates, DC operating-point overlays |
| **Track 3: Multi-Backend Materialization** | Disambiguation, dual-track fidelity, drivers | Open PDK (`sky130`, `sg13g2`, `gf180mcu`) + `ngspice`/`Xyce` + KiCad/custom EDA native schematic export |
| **Track 4: Micro-Kernel Workbench** | Storage isolation, job scheduler, parity | `Web ≡ CLI ≡ MCP` thin-adapter parity, local parallel + remote exclusive slot scheduling, reversible project trash |
| **Track 5: Physics-Guided Sizing** | `gm/Id` lookup tables, SOA & margin audit | Closed-loop open-PDK `gm/Id` sizing and post-simulation saturation/voltage-rating verification |

---

## Phase-by-Phase Execution Plan

### v0.1 — Bootstrap & Core IR Closed Loop *(Current Baseline)*
- [x] Coordinate-free `cktir/v0.1` parentheses grammar (`res`, `cap`, `ind`, `nmos`, `pmos`, `npn`, `pnp`, `diode`, `vsrc`, `isrc`, controlled sources)
- [x] Zero-copy cross-file `imports` with cycle detection and port-binding checks
- [x] Built-in hierarchical SPICE/`ngspice` netlist backend (`SpiceBackend`)
- [x] Topological SVG preview and CLI (`validate`, `netlist`, `render`, `info`)

---

### v0.2 — Real `ngspice` Simulation Loop & Package Mode *(Near-Term)*
**Goal:** Close the loop from `.ckt.json` to real open-source SPICE waveforms and metrics.

- **Open Simulator Execution (`ngspice` / `Xyce`)**:
  - Implement batch runner for `ngspice` (`-b -r`) and raw-file parser (`op`, `dc`, `ac`, `tran` results).
  - Non-invasive DC operating-point sidecar (`<module>.dc_op.json`) keeping source `.ckt.json` 100% pure.
  - Progressive simulation strategy (`dry_run` smoke check -> `short` -> `full`) to catch convergence/syntax errors in milliseconds.
- **Language Ergonomics**:
  - Dual frontends: JSON (`.ckt.json`) + YAML/JSONC (`.ckt.yaml` with `#` comments).
  - Array/bus expansion sugar (e.g. `C<0:7>`) and `cktir fmt` engineering-suffix normalization (`1e3 -> 1k`, `2e-12 -> 2p`).
  - Dual project modes: **Script Mode** (single-file quick experiments) vs. **Package Mode** (multi-module tree with per-leaf device-count lint cap, e.g. `<= 100` devices/file).

---

### v0.3 — Textbook-Quality Auto Schematic Compiler *(Core Differentiator)*
**Goal:** Turn coordinate-free IR into publication-grade analog schematics automatically.

- **Degrees-of-Freedom (DOF) Reduction Pipeline**:
  - **Motif & Pattern Recognition**: Automatically detect differential pairs, tail current sources, current mirrors, cascode stacks, push-pull stages, and passive series/parallel ladders.
  - **Flow Partitioning**: Separate main signal flow (left $\rightarrow$ right) from DC bias current columns (top rail $\rightarrow$ bottom rail) and control/bias wings.
- **Grid-Locked Placement & Orthogonal Routing**:
  - Integer-grid coordinate solver (e.g., via open-source `highspy` MILP) minimizing wire jogs, aligning matched devices symmetrically, and centering passives.
  - Negotiated congestion orthogonal routing (A* / PathFinder) + Steiner tree simplification.
- **Quality Gates & Visual Polish**:
  - Zero-tolerance hard gates: zero device overlap, zero short/open mismatch, zero text-on-wire or label-on-label collisions.
  - Multi-dimensional quantitative aesthetics score (`layout_score`) + automatic callout boxes for dense DC operating-point annotations (`Id`, `gm`, `Vdsat`, region).
  - *(Longer-term)* Lightweight 2D heterogeneous GNN slot refiner on top of the deterministic skeleton for multi-hop cross-column coupling minimization.

---

### v0.4 — AI-Native Indexing, Guarded CRUD & 1-WL SVS Gate
**Goal:** Make 100k-transistor hierarchical schematics safely editable by Coding Agents.

- **Repository-Wide Topological Index (`cktir.index.txt`)**:
  - Deterministically compiled via `TopologicalSorter` from AST: **1 line per module** summarizing function, upstream/downstream relations, ports/rails, device counts, and a Merkle hash receipt.
  - Enables Agents to read a compact chip map first, then read only the target leaf module (`< 150` lines).
- **Guarded AST Refactoring & MCP Server**:
  - Single-command structural edits (`set-device`, `rename-net`, `rename-port`, `split-package`, `extract-module`) with automatic `constraints.match` synchronization (e.g., updating `M1` automatically updates matched `M2`).
  - Native MCP server exposing read-only inspection + guarded write transactions.
- **1-WL Bipartite Graph Isomorphism SVS (`cktir svs`)**:
  - Prove electrical topology and device-parameter equivalence across hierarchical refactoring, module splitting, and full net/port/refdes renaming using multi-hop Weisfeiler-Lehman color refinement + symmetry breaking + root-port bijection.

---

### v0.5 — Pluggable EDA Backend SDK & Dual-Track Materialization
**Goal:** Let users connect any open or custom EDA software cleanly without touching CktIR core.

- **Declarative Plugin SDK**:
  - Standardize `domain_manifest.json`, device alignment table (`align_parts.json` for deterministic 1-to-N disambiguation), symbol calibration (`native_symbols.json`), and CLI driver descriptors (`~/.cktir/drivers/*.json`).
- **Dual-Track Verification Contract**:
  - **`process_exact`**: 1:1 port conservation against real open PDKs (`sky130`, `sg13g2`, `gf180mcu`) or custom PDK plugins, with parameter-envelope checks.
  - **`functional_equiv`**: Approved simplified/ideal models for fast local iteration, guarded by explicit applicability contracts (approved analyses, temperature/bias ranges) and content-hashed run snapshots so approximate checks are never mistaken for full signoff.
- **Native Schematic Materializers (Zero-Jog Geometry Binding)**:
  - Reference open-source plugins (e.g. **KiCad `.kicad_sch`**, **LTspice `.asc`**) using D4 orientation matching and optimal origin solving to preserve CktIR's visual layout even when target EDA symbol aspect ratios differ.

---

### v1.0 — Workbench Micro-Kernel & Open-PDK `gm/Id` Design Loop
**Goal:** Complete an end-to-end, user-friendly open-source analog EDA workbench.

- **Workbench Micro-Kernel**:
  - **Three-Zone Storage Isolation**: Pure user design files in project repo; runtime cache, reversible domain-aware trash, and process ledgers isolated in `~/.cktir/`.
  - **Resource-Slot Process Manager**: True parallel local execution for `ngspice`/`Xyce` jobs + exclusive single-session queues for stateful external EDA workers.
  - **`Web ≡ CLI ≡ MCP` Parity**: Lightweight local web viewer (FastAPI + vanilla SVG/HTML + SSE live progress stream) sharing the exact same Python kernel as CLI and MCP.
- **Physics-Guided Design Assistance**:
  - Built-in open-PDK `gm/Id` lookup-table (LUT) generator and sizing helper (`sky130` / `sg13g2` / `gf180mcu`).
  - Automated post-simulation SOA and saturation margin (`|Vds| - Vdsat`) audit.
