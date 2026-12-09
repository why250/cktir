# CktIR Current Capability Gaps & Long-Term Direction (v1.5 – v2.0+)

> **Status: Historical / Superseded** — Retained for design history. See [`docs/implementation-blueprint.md`](../implementation-blueprint.md) for the single active roadmap, engineering blueprint, and benchmark verification plan.

> **Purpose:** An honest engineering self-assessment of where CktIR stands after completing the `v0.1 – v1.0` core architecture, `v1.1 – v1.4` agent hardening (`transact_edits`, quantified compactness metrics, 4-state `@spec` verdicts, lossless SPICE statement ledger, cold-path `SPICE+RNL`), and early `v1.5` clean-routing work — together with concrete gaps to close on the road to industrial-grade open-source analog EDA.

> **Detailed Execution Blueprint:** For the module-level engineering specifications (Box IR + P1–P7, dual-track frozen snapshots, D4 symbol alignment, stdlib FFT/PVT pool, flat SPICE decomposition) and the Dual-Pillar open-source benchmark plan (12–15 Analog IP cells + 8/10-bit SAR ADC), see [`docs/implementation-blueprint.md`](../implementation-blueprint.md).

---

## 1. Current Maturity Snapshot

Across its core Python package (`src/cktir/`, ~6.3k LOC across 24 modules), CktIR has completed an **end-to-end functional skeleton**:

- **Pure IR & Language Frontend**: Coordinate-free `cktir/v0.1` syntax, relative zero-copy `imports`, bus/array expansion, static ERC, engineering-suffix formatting (`cktir fmt`), 1-line-per-module topological indexing with Merkle hashes (`cktir index`), optimistic-locked `transact_edits`, 1-WL + Individualization-Refinement equivalence (`cktir svs`), and lossless SPICE ingestion ledgers (`cktir import-spice`).
- **Auto Schematic Compiler**: Analog motif recognition (`diff_pair`, `current_mirror`, `tail_source`, `cascode`), IEEE/IEC SVG symbols, non-invasive `.dc_op.json` overlay annotations, and `v1.5` clean routing (`wire_device_crossings == 0`, staggered port badges, unified `VDD` rails, shunt load placement).
- **Simulation & Multi-Backend Output**: Progressive `ngspice` runner (`dry-run` / `short` / `full`), `.raw` waveform parser, 4-state `@spec` acceptance checks (`cktir measure`), entry-point `BackendPlugin` discovery, `DomainManifest` / `DeviceAlignment` SDK, and built-in `spice`, `sky130`, `kicad`, `ltspice`, and `rnl` emitters.
- **Workbench & Sizing**: Three-zone storage isolation with reversible trash, zero-dependency MCP server, local web viewer, and open-PDK `gm/Id` sizing + SOA audit.

However, moving from an **end-to-end prototype on canonical 5–20 transistor examples** to a **production-worthy open-source analog workbench handling 50–10,000+ device real-world designs** reveals four concrete capability gaps.

---

## 2. Honest Capability Gap Assessment

### Track A: Large-Scale IR Ingestion & Refactoring Robustness
| Current State | Remaining Gap |
|---|---|
| Strong on clean modular `.ckt.json` modules (< 100 devices/file) and small hierarchical testbenches (`TB_TWO_STAGE_OPAMP_AC`). | **Flat Legacy Netlist Partitioning**: `import_spice.py` parses hierarchies and tracks statement coverage accurately, yet cannot automatically partition huge flat SPICE netlists (1,000–10,000+ devices) into cohesive sub-blocks (`inputs -> stages -> loads`) or recognize standard-cell/auxiliary glue blocks. |
| Single-workspace relative `imports` work cleanly. | **Multi-Library Virtual Mapping & Device-Physics Linting**: Lacks virtual library table overrides (mapping cell libraries across PDK corners or user overlays) and deeper foundry/device-physics rule checks (finger limits, min `W`/`L` grids, matched geometry ratios beyond equality). |
| `svs.py` guards against depth-cap false positives (`max_depth=64`). | **High-Symmetry & Multi-Level Benchmark Stress**: Needs systematic regression testing on large symmetric resistor/capacitor arrays and multi-level hierarchical module extraction/merging refactors. |

### Track B: Production-Grade Schematic Compiler (`render_svg.py`)
| Current State | Remaining Gap |
|---|---|
| `motifs.py` + `render_svg.py` (`v1.2` compactness + `v1.5` clean routing) produces textbook-clean SVGs for differential pairs, simple OTAs, and small subcircuits. | **Multi-Lane Flow Partitioning**: Complex mixed analog blocks (bandgaps, LDOs, folded-cascodes, switched-capacitor filters, comparators) need deterministic partitioning into dedicated signal flow lanes (left $\rightarrow$ right), DC current columns (top rail $\rightarrow$ bottom rail), and side bias/control wings before placement. |
| Heuristic grid columns + channel routing. | **Exact Grid Solver & Congestion Negotiation**: Needs an integer-grid placement solver (e.g., optional `highspy` MILP backend) to minimize wire jogs and enforce collinear symmetry, paired with negotiated-congestion orthogonal routing (A* / PathFinder rip-up and reroute) for 30–150+ device pages. |
| Verified on current bundled examples. | **20+ Analog Topology Visual Benchmark**: Missing an automated regression suite asserting `device_overlaps == 0`, `wire_device_crossings == 0`, label clarity, and target compactness across diverse textbook analog topologies. |

### Track C: Dual-Track Materialization & True Open-PDK Simulation
| Current State | Remaining Gap |
|---|---|
| `sdk.py` validates parameter envelopes (`sky130`); `backends_eda.py` emits `.kicad_sch`, `.asc`, and cold `SPICE+RNL`; CI verifies `ngspice` using open BSIM4 minimal model cards (`level=14`). | **True Open-PDK End-to-End Loops**: Core CI and examples do not yet run full real open PDKs (`sky130`, `ihp-sg13g2`, `gf180mcu`) across DC, AC, transient, noise, and PVT corners with real foundry BSIM4 libraries and PDK-derived sizing operators (series/parallel multiplier lowering, implicit bulk propagation). |
| Declarative `DeviceAlignment` prototypes exist. | **Strict Dual-Track Contracts**: Needs formal separation between **`process_exact`** (strict 1:1 terminal conservation + physical dimensions) and **`functional_equiv`** (explicitly scoped behavioral/ideal projections guarded by approved analysis types, temperature ranges, and content-hashed run snapshots). |
| Single-direction KiCad / LTspice emission (`(sheet)`, `SYMBOL`, grid wires). | **Bidirectional Geometry Calibration & Native Readback**: External EDA symbols have differing pin spacing and aspect ratios. CktIR needs D4 orientation + optimal origin solving (zero extra bends along pin axes) and real tool readback SVS verification (e.g., KiCad/Xschem/EDIF roundtrip netlist reconciliation). |

### Track D: Workbench Execution Parity & Autonomous Sizing Loops
| Current State | Remaining Gap |
|---|---|
| Three-zone workbench isolation, native MCP server, local web UI, lookup-table `gm/Id` calculator (`gmid.py`). | **PDK-Extracted Lookup Tables & Closed-Loop Optimization**: `gmid.py` uses first-order empirical constants rather than characterization LUTs swept from `ngspice` on real open PDKs, and lacks a closed-loop optimizer (`gm/Id` seed $\rightarrow$ `ngspice` run $\rightarrow$ 4-state `@spec` deficit $\rightarrow$ transactional parameter update). |
| Single-command `sim` runs and lightweight web viewer. | **Multi-Job Pool & Parity Enforcement**: Needs AST parity checks guaranteeing `Web ≡ CLI ≡ MCP` thin adapters, plus concurrent local worker pools (e.g., sweeping corners in parallel) with hang watchdogs and structured verification reports. |

---

## 3. Architectural Non-Goals (Anti-Bloat Guardrails)

As CktIR grows, keeping the open-source core fast, auditable, and AI-friendly requires explicit boundaries:

1. **Lean High-Signal Core**: Target **10k–15k LOC** total for `src/cktir/`. Every new module must strengthen IR precision, compilation determinism, simulation truth, or plugin extensibility.
2. **Zero Proprietary or NDA Coupling**: Foundry BSIM decks, vendor CDF callbacks, commercial GUI IPC bridges, and corporate cluster schedulers **never** enter `cktir` core. They belong exclusively in standalone external plugins loaded via `cktir.backends` entry points or `~/.cktir/drivers/`.
3. **Do Not Reinvent Layout/LVS/DRC**: CktIR owns **coordinate-free schematic IR, automatic schematic synthesis, and netlist/EDA compilation**. Physical mask layout, DRC, and LVS stay delegated to dedicated open tools (KLayout, Magic, Netgen).

---

## 4. Long-Term Milestones (`v1.5` $\rightarrow$ `v2.0+`)

### `v1.5` — Clean Routing & Multi-Lane Schematic Compiler *(In Progress)*
- Finish generalizing `feat/v1.5-schematic-clean-routing` invariants (`wire_device_crossings == 0`, unified power rails, non-overlapping staggered badges).
- Introduce three-lane topological flow partitioning (main signal / DC mirror stacks / bias wings) plus negotiated orthogonal routing fallback.
- Add a 15–20 circuit analog visual benchmark (`bandgap`, `ldo`, `folded_cascode`, `comparator`, `rc_ladder`, `diff_amp`, `two_stage_opamp`) gated in CI.

### `v1.6` — Real Open-PDK Simulation & `gm/Id` LUT Characterization
- Ship automated open-PDK LUT extraction scripts (`ngspice` sweep $\rightarrow$ `sky130` / `ihp-sg13g2` JSON LUTs) feeding `cktir size`.
- Add declarative PDK lowering operators (multi-finger `W/nf` folding, series/parallel unit replication, bulk tie propagation) isolated inside declarative plugin manifests.
- Validate end-to-end closed-loop `op + ac + tran + @spec` CI tests against an actual installed open PDK subset.

### `v1.7` — Dual-Track Contracts & Bidirectional EDA Roundtrip
- Enforce signed `process_exact` vs. `functional_equiv` plans with analysis/temperature guardrails (`frozen_run_snapshot`).
- Add D4 symbol orientation + zero-jog origin alignment (`native_symbols.json`) for KiCad/Xschem schematic generation and roundtrip netlist-vs-IR SVS reconciliation.
- Expand `cktir.backends` plugin template repo/documentation so third parties can write a new simulator or EDA backend in `< 200` lines.

### `v2.0` — Large-Scale Ingestion & Autonomous Design Loop
- Add motif-guided netlist partitioning to `import_spice.py` (`spice2cktir` decomposition for 1,000+ device flat netlists into clean `<= 100`-device CktIR packages).
- Close the AI engineering loop: `index` $\rightarrow$ `gm/Id` seed $\rightarrow$ multi-corner `ngspice` batch sweep pool $\rightarrow$ `@spec` diagnosis $\rightarrow$ `transact_edits` sizing refinement $\rightarrow$ reproducible verification report + annotated SVG schematic.
