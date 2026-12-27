# Gauge-Invariant Textualization of Open-Source CMOS Analog IC Schematics: Goals, First Principles, and Tri-Repository Architecture

> **Status:** Foundational Position Paper & Architectural Charter (companion to [`docs/architecture.md`](../architecture.md))
> **Baseline Revision:** `why250/cktir` `v6.0.0` (`origin/main@c1d79da`, `dependencies = []`, `Ring-1 <= 9,240` LOC, frozen `Ring-2 <= 2,260` LOC, `API_VERSION = 2`), paired with `why250/cktir-flow` and `why250/cktir-eda` (`v0.5.0+`).
> **Scope Note:** In accordance with [`docs/development-workflow.md`](../development-workflow.md#10-documentation-lifecycle), every section explicitly distinguishes **implemented `v6.0.0` baseline capabilities** (cited via exact `file:symbol` references) from **target architectural contracts** guiding subsequent milestones.

---

## Abstract

Digital integrated circuit design achieved software-grade version control, diffing, code review, and continuous integration decades ago through Hardware Description Languages (HDLs). Analog, RF, and mixed-signal CMOS IC design remains structurally excluded from those practices because of a fundamental representation mismatch: coordinate-bound schematic files (such as Xschem `.sch`) couple electrical connectivity with brittle pixel geometry, destroying Git diff readability and cross-tool portability, whereas bare SPICE netlists discard the two-dimensional spatial-physical organization through which human engineers reason about voltage headroom, current branches, signal causality, and matching symmetry.

This paper argues that **in analog/RF IC engineering, the schematic—not the one-dimensional netlist—is the primary cognitive, verification, and educational artifact**. Textualization must therefore never aim to replace schematics with text; rather, it must make schematics versionable, formally verifiable, and amenable to AI-assisted analysis while preserving deterministic recompilation back into human-readable drawings. We formalize **cognition-lossless bidirectional schematic-to-text conversion** via a four-subspace orthogonal decomposition:

$$\mathcal{I}(\mathcal{S}) = \mathcal{E} \oplus \mathcal{M} \oplus \mathcal{T} \oplus \mathcal{G}_{\text{gauge}}$$

By quotienting out tool-specific pixel gauge freedom ($\mathcal{G}_{\text{gauge}}$), adopting **Pure Decoupling (Scheme A)** across `<module>.ckt.json` ($\mathcal{E} \oplus \mathcal{M}$) and optional `<module>.plan.json` ($\mathcal{T}$), and recognizing the information-theoretic decompilation boundary separating schematic-bearing projects from bare SPICE netlists, we establish a principled tri-repository architecture tailored specifically to the **open-source CMOS analog IC stack** (`SKY130`, `GF180MCU`, `IHP SG13G2` + `Xschem` + `ngspice`/`Xyce`).

---

## 1. Motivation & Domain Scope: Open-Source CMOS Analog/RF IC

### 1.1 Explicit First-Priority Domain Boundary

Rather than attempting premature universality across printed circuit boards (PCBs), multi-unit packaged ICs, and proprietary corporate CAD flows, CktIR anchors its first-priority domain on the **open-source CMOS and BiCMOS analog/RF IC ecosystem**:

- **Open PDKs:** `sky130`, `gf180mcu`, and `ihp_sg13g2` (`src/cktir/import_spice_pdk.py:_VALID_PDK_PROFILES`, `_PDK_PRIMITIVE_RULES`).
- **Open Native Schematic GUI:** `Xschem` (`.sch`, `.sym`, `xschemrc`) bridged bidirectionally via `why250/cktir-eda`.
- **Open Batch Simulators:** `ngspice` and `Xyce` via the `cktir.simulators` entry-point protocol (`src/cktir/sim.py`, `docs/spec-v0.2.md`).

This domain exhibits concrete physical modeling requirements already captured in the `v6.0.0` IR core (`src/cktir/model.py:DEVICE_SPECS`):

- 4-terminal MOSFETs (`D`, `G`, `S` plus optional `B`, `SUB`, `DNW`, `ISO` well/substrate ties) and BJTs (`C`, `B`, `E` + `SUB`).
- 3- and 4-terminal PDK passives (`res`, `cap`, `ind`, `diode` with `SUB`/`CTRL` pins for shielded MIM capacitors, varactors, and substrate-aware resistors).
- High-speed/RF and mixed-signal primitives: mutual inductors (`mutual` / `K`), voltage-controlled switches (`vswitch` / `S`), and behavioral sources (`bsrc` / `B`).
- Bused ports, device arrays, and arrayed hierarchical instances (`<start:end>` expansion in `src/cktir/parser.py:_parse_module_object`, `_expand_bus_token`).
- External standard-cell or macro stubs modeled as first-class `"kind": "blackbox"` modules.

### 1.2 Cognitive Asymmetry: Software Engineering vs. Analog/RF IC Engineering

A common misstep in AI-for-EDA efforts is treating SPICE netlists as the direct analogue of software source code. That analogy breaks down at the cognitive layer:

| Dimension | Software Engineering | Analog / RF IC Engineering |
|---|---|---|
| **Primary execution model** | 1D sequential control flow, call trees, discrete state transitions | Simultaneous 2D KCL/KVL conservation, bias currents, coupled feedback, parasitic & matching fields |
| **Native human inspection medium** | Source code text | **2D annotated schematic** (plus waveforms and DC operating-point overlays) |
| **Failure consequence of opaque text** | Unit tests catch most functional regressions | A netlist that passes numeric `@spec` targets without an inspectable schematic cannot earn tape-out trust or catch latent robustness flaws (e.g., marginal headroom, wrong bulk ties, accidental positive feedback) |
| **Role of intermediate artifacts** | Build artifacts are opaque binaries | Intermediate design steps must remain **glass-box schematics** so engineers can audit causality and novices can learn circuit topology |

Consequently, **CktIR treats textual IR as the durable Git-tracked substrate that serves the schematic—not as a replacement for it**.

---

## 2. Spatial-Physical Homomorphism: Four Visual Grammar Axioms of Analog Schematics

A well-drawn analog schematic is not merely a planar graph embedding that avoids crossings. It encodes a **spatial-physical homomorphism** allowing an experienced designer to read electrical physics directly from geometry. Every layout objective, scoring rule, and human spot-check (`docs/development-workflow.md#73-human-circuit-spot-check`) derives from four visual grammar axioms:

1. **Axiom 1 — Vertical Potential Monotonicity ($Y$-Axis):**
   DC supply rails stratify monotonically from highest potential at the top (`VDD`, `AVDD`, `VPWR`) through intermediate reference/common-mode rails (`VCM`, `VMID`) to lowest potential at the bottom (`VSS`, `GND`, `0`). Active branches conduct downward, preventing visually inverted stacks. In `v6.0.0`, this axiom is guarded as a hard gate by `src/cktir/schematic/_metrics.py:LayoutMetrics.inverted_above_vdd`.
2. **Axiom 2 — Vertical DC Current-Branch Collinearity (Columns):**
   Series devices sharing a DC bias or amplifying current branch (for example, PMOS active load $\rightarrow$ cascode device $\rightarrow$ input transistor $\rightarrow$ tail current source) align along a common vertical column (or a symmetric dual-column fork). Vertical collinearity makes voltage headroom ($V_{DD} - V_{GS} - \sum V_{DS,\text{sat}}$) and node impedance stacking inspectable in a single vertical scan.
3. **Axiom 3 — Horizontal Small-Signal Causality & Explicit Feedback Channels ($X$-Axis):**
   Forward small-signal paths progress strictly left to right (input ports $\rightarrow$ gain stages $\rightarrow$ buffer/output stage $\rightarrow$ output ports). Non-forward loops—Miller compensation ($C_c$, $R_z$), common-mode feedback (CMFB), and LDO/PLL regulation paths—route through dedicated upper or lower return channels so forward gain and feedback stabilization remain visually separable.
4. **Axiom 4 — Geometric Reflection Symmetry for Electrical Matching:**
   Matched device tuples (`constraints.match`), differential pairs, current mirrors, and cross-coupled regenerative latches map to strict dihedral reflection (`MY`) and equal vertical elevation (`align_y`). Geometric asymmetry immediately exposes unintended electrical mismatch, offset, CMRR/PSRR degradation, or missing dummy/load elements.

---

## 3. Formal Theory: Four-Subspace Orthogonal Decomposition & Pure Decoupling (Scheme A)

To define "lossless bidirectional schematic-to-text conversion" rigorously, we must reject two degenerate extremes:

- **Trap A — Pixel-Exact Persistence (Re-inventing `.sch`):** Storing raw `(x, y)` coordinates and wire vertices inside Git-tracked circuit source files preserves visual appearance on one fixed library grid, yet destroys clean Git diffs, triggers merge conflicts on trivial drag adjustments, and breaks pin alignment whenever PDK symbol bounding boxes change.
- **Trap B — Bare Netlist Equivalence (`1-WL SVS` Only):** Translating a schematic into plain SPICE preserves electrical behavior exactly, yet irreversibly discards functional block grouping, signal-flow causality, symmetry skeletons, and designer intent notes.

Instead, we define **losslessness modulo tool pixel gauge freedom**: the total engineering information $\mathcal{I}(\mathcal{S})$ of a human-drawn analog schematic $\mathcal{S}$ decomposes orthogonally into four subspaces:

$$\mathcal{I}(\mathcal{S}) = \underbrace{\mathcal{E}}_{\text{Electrical Ontology}} \oplus \underbrace{\mathcal{M}}_{\text{Circuit Mechanism Semantics}} \oplus \underbrace{\mathcal{T}}_{\text{Relative Topological Layout Intent}} \oplus \underbrace{\mathcal{G}_{\text{gauge}}}_{\text{Compiled Tool Gauge Freedom}}$$

### 3.1 Subspace Definitions, Storage Boundaries, and Invariants

| Subspace | Engineering Meaning | Source / Build Artifact & Owner | Verification Invariant | `v6.0.0` Status |
|---|---|---|---|---|
| **$\mathcal{E}$ — Electrical & Physical Ontology** | *What circuit it is:* `ports`, `params`, `{EXPR}`, `devices`, `instances`, binding `constraints.match`, `@spec` gates, `sim` directives | `<module>.ckt.json` (`why250/cktir`, Git-tracked) | `1-WL SVS` graph isomorphism (`src/cktir/svs.py:check_svs`), electrical Merkle hash (`src/cktir/index.py:_module_canonical_payload`), and optional `ngspice` L2 parity (`src/cktir/interop_matrix.py:evaluate_interop_pair`) | **Implemented** |
| **$\mathcal{M}$ — Circuit Mechanism Semantics** | *Why the circuit works* (layout-independent): supplemental `rails`, functional `blocks`, `signal_paths`, `feedback_nets`, `intent_notes`, plus live motifs | `<module>.ckt.json` optional zero-hash `semantics` + live `src/cktir/motifs.py:detect_motifs` (`why250/cktir`, Git-tracked) | Two-tier compile-time audit over rail/substrate-stripped signal graph `G_sig` (`src/cktir/semantics.py:build_signal_graph`, `audit_semantics`); strict SVS/Merkle transparency (`strip_semantics`) | **Implemented** (`cktir-semantics/v0.2`) |
| **$\mathcal{T}$ — Relative Topological Layout Intent** | *How the drawing skeleton is organized* (pixel-free): current columns, left-to-right stage partial order, mirror symmetry pairs, routing corridors | Coordinate-free `cktir-degauge-hints-v1` (`.plan.json`) & `Module.semantics.blocks` (`why250/cktir-eda`), plus relational `<module>.sketch.json` / `<module>.geom.json` sidecars (`why250/cktir-flow` $10\mathbb{Z}^2$ kernel; legacy `semantic-layout-plan-v1..v3` retired in M14) | Partial-order and symmetry-group invariants preserving human spatial memory across incremental edits | **Implemented** (`cktir-flow` M1–M17 & `cktir-eda` T1 de-gauging) |
| **$\mathcal{G}_{\text{gauge}}$ — Compiled Tool Gauge Freedom** | *Concrete pixel rendering:* `(x, y)` coordinates, D4 symbol orientation, orthogonal wire segments, label placement, DC OP badge overlays | Derived build output: `ModuleGeometryPlan` (`src/cktir/schematic/api.py`), SVG (`cktir-flow`), native `.sch`/`.sym` (`cktir-eda`) | Zero-trust geometric connectivity audit (`src/cktir/schematic/_audit.py:audit_svg_connectivity`; `cktir_eda:verify_xschem_extraction`: 0 overlaps, 0 wire-device crossings, 0 opens, 0 shorts) | **Implemented** (array-anchor & 3-tier updates are **Target**) |

### 3.2 Pure Decoupling (Scheme A)

When preserving layout intent alongside circuit source, an architecture faces a choice between embedding lightweight layout ordering inside `.ckt.json` (single-file self-containment) versus strictly separating layout intent into a sidecar file (**Pure Decoupling, Scheme A**). CktIR explicitly adopts **Scheme A**:

1. `<module>.ckt.json` stores **strictly $\mathcal{E} \oplus \mathcal{M}$** — zero grid indices, zero column assignments, zero corridor preferences, and zero pixel coordinates. Pure electrical and semantic reasoning (simulation, sizing, `1-WL SVS`, Merkle caching, LLM context projection) remains completely free of drawing noise.
2. `<module>.plan.json` stores **strictly $\mathcal{T}$** — relative topological organization without absolute pixel coordinates.
3. **Materialize-on-Demand Rule:** Newly authored modules and bare SPICE imports remain single-file (`.ckt.json` only), with `.plan.json` synthesized ephemerally in memory or under gitignored `./.cktir/build/` from $\mathcal{M}$. A Git-tracked `<module>.plan.json` is written only when (a) de-gauging an existing human-drawn Xschem `.sch` to preserve its author's spatial organization, or (b) intentionally pinning the skeleton of a complex multi-block top-level schematic.

Under Scheme A, two schematics $\mathcal{S}_1, \mathcal{S}_2$ are considered **cognitively equivalent** whenever $(\mathcal{E}_1, \mathcal{M}_1, \mathcal{T}_1) \equiv (\mathcal{E}_2, \mathcal{M}_2, \mathcal{T}_2)$, regardless of incidental grid spacing or wire-jog choices in $\mathcal{G}_{\text{gauge}}$.

4. **Local Perturbation Stability Invariant:** Ephemeral synthesis of $\mathcal{T}$ from $\mathcal{M}$ must remain **locally stable under incremental design edits**. Small $\mathcal{E}$ or $\mathcal{M}$ mutations (for example, resizing a transistor, adding a nulling resistor $R_z$ in series with $C_c$, or appending an `intent_note`) must preserve the relative column and stage partial order of unaffected functional blocks rather than triggering global canvas reorganization. Whenever a multi-block topology requires guaranteed long-term coordinate memory across major structural refactors, the designer pins `<module>.plan.json` under Git.

---

## 4. Information-Theoretic Boundary & Dual Convergence Pipelines

Open-source CMOS IC repositories on GitHub enter this architecture through two fundamentally asymmetric pathways that must not be conflated.

### 4.1 Pipeline A — Schematic-Bearing Projects (`Xschem .sch` $\leftrightarrow$ Text): Visual De-gauging

A human-drawn Xschem project already contains all four subspaces ($\mathcal{E} \oplus \mathcal{M} \oplus \mathcal{T} \oplus \mathcal{G}_{\text{gauge}}$). Conversion is therefore **entropy-conserving**: the importer's task is **visual de-gauging**—stripping brittle tool coordinates while capturing the engineer's spatial intent in canonical form.

- **`v6.0.0` Baseline:** `XschemFrontend` (`why250/cktir-eda`) extracts $\mathcal{E}$ cleanly and verifies `1-WL SVS` parity, while discarding spatial organization and canvas annotations.
- **Target De-gauging Pipeline:**
  1. Extract $\mathcal{E}$ into `<module>.ckt.json` and confirm `1-WL SVS` equivalence.
  2. Lift human canvas text notes and explicit mid-rail markers into `<module>.ckt.json` `semantics` ($\mathcal{M}$: `intent_notes`, `rails.mid`).
  3. Discretize raw `(x, y, orient)` anchors into relative invariants emitted to sidecar `<module>.plan.json` ($\mathcal{T}$): devices sharing an $x$-tolerance band along a series stack become `columns`; same-kind pairs at equal $y$ with complementary dihedral orientations (`R0` vs. `MY`) become `symmetry_pairs`; quantized horizontal ordering becomes `stage_order`. Raw pixel coordinates and manual wire vertices are discarded.
  4. Deterministically recompile $\mathcal{G}_{\text{gauge}}$ via `cktir-flow` (`SVG` + `ModuleGeometryPlan`) and re-anchor onto native Xschem symbols in `cktir-eda`.

### 4.2 Pipeline B — Pure Netlist Projects (`SPICE` $\rightarrow$ Schematic): Decompilation Boundary & Three-Stage Enrichment

A bare SPICE netlist contains **only $\mathcal{E}$**. Recovering human-readable analog schematics from a bare flat netlist is **information-theoretically analogous to decompiling stripped binary machine code back into readable C source**: original hierarchy boundaries, signal-versus-bias intent, port causality, and functional block names have been irreversibly erased.

Accordingly, **no purely deterministic graph algorithm can guarantee senior-engineer-quality hand-drawn schematics across arbitrary large flat netlists**. Instead, CktIR embraces a **three-stage progressive enrichment ladder**:

| Stage | Inputs & Actors | Mechanisms & `v6.0.0` / Target Notes | Resulting Schematic Quality |
|---|---|---|---|
| **Level 0 — Deterministic Structural Triage** | Bare multi-file SPICE netlist (`0` AI, `0` manual edits) | Recursive sandboxed PDK SPICE ingestion; *target:* topological port-direction inference (gate-only = `in`, low-impedance drain driver = `out`, bias gates = `bias`, replacing `src/cktir/import_spice.py:import_spice_with_ledger`'s current `inout` default); live motif recognition (`src/cktir/motifs.py:detect_motifs`) and DC current-branch grouping; *target:* isomorphic array folding | Hard-gate-clean baseline schematic (correct polarity, vertical rails, 0 opens/shorts/overlaps) |
| **Level 1 — Guarded Semantic Enrichment ($\mathcal{M}$)** | Level 0 IR + draft SVG + **AI Agent or human engineer** | Populate zero-hash `semantics` (`blocks` replacing generic `*_BLK_00` partitions from `src/cktir/spice_partition.py:decompose_flat_spice_module`, `signal_paths`, `feedback_nets`, `intent_notes`). **Anti-hallucination gate:** `cktir validate --strict` runs Tier-W `G_sig` checks (`src/cktir/semantics.py:audit_semantics`), rejecting fabricated refs or disconnected signal-path hops before `cktir-flow` seeds `.plan.json` | High-readability, intent-aware schematic (main signal flow separated from bias, startup, and CMFB) |
| **Level 2 — Skeleton Pinning ($\mathcal{T}$) & Operating-Point Overlay** | Level 1 `.ckt.json` + pinned `.plan.json` + `ngspice` DC OP | Pin `<module>.plan.json` for complex multi-block tops (e.g., SAR top, PLL/RX lanes); overlay simulated node voltages $V$, branch currents $I_D$, $g_m/I_D$, and MOSFET operating-region flags (`saturation`, `triode`, `cutoff`) onto every intermediate schematic | Signoff-inspectable, textbook-grade glass-box schematic suitable for design review and teaching |

Notice the crucial role of `G_sig` verification at Level 1: an LLM may freely hypothesize circuit intent (`blocks`, `signal_paths`, `intent_notes`), yet cannot silently inject structurally false claims into the design representation because deterministic graph checking enforces electrical grounding.

---

## 5. Cross-Repository Contracts for CMOS Analog Readability

Translating the axioms above into executable contracts across `why250/cktir`, `why250/cktir-flow`, and `why250/cktir-eda` requires three targeted extensions beyond the `v6.0.0` baseline.

### 5.1 Dual-View Vector & Bus Preservation (Electrical Expansion vs. Visual Folding)

- **`v6.0.0` Baseline Gap:** Although `cktir/v0.2` provides concise bus and array syntax (`D<0:7>`, `C<0:7>`, `X<0:3>` — see [`docs/spec-v0.2.md`](../spec-v0.2.md#3-core-statements-bus-expansion)), `src/cktir/parser.py:_parse_module_object` eagerly expands every array into flat scalar entries inside `Module.ports`, `Module.devices`, and `Module.instances`. Downstream visual compilers (`cktir-flow`, `XschemBackend`) therefore receive dozens of individual capacitors or switches instead of one compact arrayed symbol, losing the exact visual abstraction analog engineers rely on in CDACs, switch arrays, and current-steering DACs.
- **Target Contract (Additive, Zero-Breakage):**
  1. **Scalar Truth Preserved:** `Module.ports`, `Module.devices`, and `Module.instances` remain flat scalar dictionaries so `src/cktir/svs.py:flatten_design`, `src/cktir/erc.py`, `src/cktir/index.py:_module_canonical_payload`, and `SpiceBackend` stay 100% unchanged.
  2. **Folded Vector-Group Metadata:** Record pre-expansion vector descriptors on `Module` capturing bus name, ordered scalar member references, pin-bus bindings, and weighting classification (**uniform arrays** vs. **binary-weighted arrays** such as `m = 1, 2, 4, ...` SAR CDAC banks). Support corresponding isomorphic branch folding during SPICE import.
  3. **Array-Anchor Equivalence:** Extend `src/cktir/schematic/api.py:validate_geometry_plan` and `src/cktir/schematic/_audit.py:audit_svg_connectivity` so placing a single folded array symbol `C<0:7>` connected to bus net `B<0:7>` satisfies anchor coverage and connectivity equivalence for all expanded scalar members `C0..C7`.

### 5.2 Three-Tier Visual Net Stratification for 4-Terminal CMOS PDKs

In real `SKY130`, `GF180MCU`, and `IHP SG13G2` schematics, drawing every electrical net—including every MOSFET bulk pin `B`, MIM shield `SUB`, supply rail, and digital control bit—as a continuous orthogonal wire across the sheet produces unreadable routing congestion. CktIR formalizes the implicit convention of analog IC drafters as a deterministic three-tier visual net classification:

| Tier | Net Classification Rule (Derived from Topology + `ports` + `semantics.rails`) | Rendering Rule | `distant_net_stubs` Gate Policy |
|---|---|---|---|
| **Tier 1 — Continuous Solid Wires** | Analog small-signal nets and intra-stage branch connections in `G_sig` (excluding rails/substrates/control buses) | **Must** be routed as continuous orthogonal solid wires (no stub breaking across main stage paths) | **Penalized** when forced into stubs |
| **Tier 2 — Local Pin Micro-Ties** | Same-device or adjacent-terminal self-ties: `B == S` (source-tied bulk eliminating body effect), `D == G` (diode-connected transistor), `SUB == P/N` (local passive shield tie) | Short local wire hook directly inside the symbol footprint without consuming inter-column routing tracks | Not penalized |
| **Tier 3 — Local Net Badges / Rail Stubs** | `power`/`ground` rails, rail-tied `B`/`SUB`/`DNW`/`ISO` substrate pins, `category in ("clock", "digital")` port nets, and high-fanout global bias/enable lines (measured by **folded visual pin count** and never downgrading nets declared in `semantics.signal_paths` or `semantics.feedback_nets`, such as a SAR CDAC `VTOP` summing node) | Rendered cleanly as local supply/ground symbols or labeled net stubs adjacent to the pin; forbidden from crossing analog signal columns | **Exempt** (intentional readability rule, not a routing defect) |

Updating `LayoutMetrics.distant_net_stubs` (`src/cktir/schematic/_metrics.py`) to penalize only broken **Tier-1** nets prevents the optimizer from fighting readability and dragging global `VSS` bulk wires back across signal stages.

### 5.3 GitHub Collaboration & PR Semantic/Visual Diff Contract

Even when a circuit is stored in gauge-invariant `.ckt.json` text, raw line-level `git diff` alone is insufficient for analog/RF engineering review: inspecting a JSON diff that inserts a Miller compensation branch ($C_c, R_z$) or resizes a current mirror still forces reviewers to reconstruct 2D headroom, current paths, and feedback topology mentally. To fulfill the software-engineering collaboration goal on GitHub, pull-request review is formalized as a **three-channel deterministic diff contract** across $\mathcal{E}$, $\mathcal{M}$, $\mathcal{T}$, and $\mathcal{G}_{\text{gauge}}$:

| PR Review Channel | Subspace Scope | Required Artifact in GitHub PR Thread | Engineering Guarantee |
|---|---|---|---|
| **1. Subspace-Stratified Semantic Diff** | $\Delta\mathcal{E}$, $\Delta\mathcal{M}$, $\Delta\mathcal{T}$ | Structured summary separating **electrical mutations** (added/removed/resized devices, net rewiring, `constraints.match` deltas) from **non-electrical edits** (`semantics` intent notes, `.plan.json` skeleton tweaks) | Reviewers know immediately whether $\Delta\mathcal{E} = \emptyset$ (proven by identical electrical Merkle hash and `1-WL SVS`) before inspecting schematics |
| **2. Perturbation-Stable Visual Schematic Diff** | $\Delta\mathcal{G}_{\text{gauge}}$ anchored on `base` $\mathcal{T}$ | Side-by-side or color-coded overlay SVG compiled by `cktir-flow` (unchanged context muted; added devices/wires highlighted; parameter-edited devices annotated with `old -> new` values) | **Local Perturbation Stability:** local $\mathcal{E}$ edits (sizing or adding a compensation RC) preserve the relative column/stage placement of unaffected functional blocks rather than triggering global canvas churn |
| **3. Electrical Signoff & DC OP Delta Gate** | `@spec` & `ngspice` DC OP | Compact Pass/Fail regression table (gain, UGBW, phase margin, power, and MOSFET operating-region transitions such as `saturation -> triode`) paired with `audit_svg_connectivity` (`0/0/0`) | Connects visual topology inspection directly to quantitative electrical verification inside CI |

- **`v6.0.0` Baseline vs. Target:** Electrical Merkle hashes (`src/cktir/index.py:_module_canonical_payload`), `1-WL SVS` equivalence (`src/cktir/svs.py:check_svs`), `@spec` simulation signoff, and deterministic `cktir-flow` SVG compilation already exist as local CLI primitives. Subspace-stratified PR diff synthesis, `base`-anchored perturbation-stable visual diff overlays, and a turnkey GitHub Action PR review workflow are **Target** contracts.

### 5.4 Tri-Repository Ecosystem Governance

All capabilities stay cleanly partitioned within the existing three repositories (`tests/test_v32_architecture_guardrails.py`):

| Repository | Owned Subspaces | Responsibility & Hard Guardrails |
|---|---|---|
| **`why250/cktir`** | $\mathcal{E} \oplus \mathcal{M}$ + contracts for $\mathcal{G}_{\text{gauge}}$ | Zero-dependency Python stdlib kernel (`dependencies = []`, `Ring-1 <= 9,240` LOC, frozen `Ring-2 <= 2,260` LOC, `<= 600` LOC/module); owns IR grammar, folded vector metadata contract, `G_sig` semantic audit, `1-WL SVS`, `@spec` simulation kernel, and zero-trust SVG connectivity audit |
| **`why250/cktir-flow`** | $\mathcal{T} \rightarrow \mathcal{G}_{\text{gauge}}$ | Pure-Python $\Lambda = 10\mathbb{Z}^2$ single-kernel schematic compiler (`auto_sketch`, `*.sketch.json` / `*.geom.json` lockfiles, 3-tier continuous routing, virtual CMOS folding, stateful MCP & `--llm` synthesis, Union-Find SVS referee, SVG + DC OP interactive viewer) |
| **`why250/cktir-eda`** | `Xschem` $\leftrightarrow$ $(\mathcal{E}, \mathcal{M}, \mathcal{T})$ & $\mathcal{G}_{\text{gauge}}$ $\rightarrow$ `.sch` | Bidirectional native EDA bridges (`Xschem` first-priority, plus `KiCad`/`LTspice`/`VLSIR`/layout constraints); target `.sch` de-gauging into `.ckt.json` + `.plan.json`, `ModuleGeometryPlan` D4 pin re-anchoring, drillable `.sch`/`.sym`/`xschemrc` materialization, and `verify_xschem_extraction()` `1-WL SVS` proof |

---

## 6. Falsifiable Research & Engineering Touchstones

Even as an exploratory research effort, the validity of this architecture is tested by four concrete, falsifiable touchstones on real open-source CMOS analog IC designs:

1. **Touchstone 1 — Open-PDK Xschem De-gauging Roundtrip (Single-Page Classic Analog IP):**
   Import real human-drawn open-PDK Xschem modules (e.g., `SKY130` / `IHP SG13G2` folded-cascode OTA, bandgap reference with startup, StrongARM comparator) through `.sch` $\rightarrow$ `.ckt.json` + `.plan.json` $\rightarrow$ `cktir-flow` SVG / recompiled `.sch`. *Acceptance:* `1-WL SVS` equivalence (strict port identity) **plus** human schematic spot-check (`docs/development-workflow.md#73-human-circuit-spot-check`) confirming preserved current columns, reflection symmetry, and clean rail/bulk stubs.
2. **Touchstone 2 — Bused Mixed-Signal CMOS Subsystem Reconstruction (`SAR_ADC_12bit`):**
   Reconstruct the 12-bit SAR ADC CDAC, switch array, and 11-instance top-level hierarchy from netlist using dual-view vector folding and three-tier visual net stratification. *Acceptance:* `0` overlaps, `0` wire-device crossings, `0` opens, `0` shorts, and `0` floating ports under array-anchor-aware `audit_svg_connectivity`.
3. **Touchstone 3 — Progressive Compilation of Real Multi-Block RF/High-Speed CMOS Netlists (`why250/serdes_sky130`):**
   Select representative real 5 Gb/s SKY130 SerDes blocks currently marked `skip_schematic: true` in `benchmarks/external_rf/sources.json` (e.g., `ctle_5g` with `K` mutual inductor, `lc_vco_5g`, `cp_v5`, `slicer_5g`), execute **Level 0 triage $\rightarrow$ Level 1 guarded `semantics` enrichment $\rightarrow$ `cktir-flow` `ModuleGeometryPlan` $\rightarrow$ `XschemBackend`**, and compare readability and hard-gate scores quantitatively before and after semantic enrichment.
4. **Touchstone 4 — GitHub PR Semantic, Visual & Electrical Regression Review:**
   On an open-PDK analog block with an executable `@spec` testbench (e.g., a `SKY130` two-stage Miller OTA or LDO), execute two contrasting pull requests through CI: **(a) a pure semantic/layout PR** ($\Delta\mathcal{E} = \emptyset, \Delta\mathcal{M} \neq \emptyset$) and **(b) a circuit-mutation PR** ($\Delta\mathcal{E} \neq \emptyset$, e.g., inserting a nulling resistor $R_z$ or resizing the tail current source). *Acceptance:* PR (a) automatically proves electrical invariance (`1-WL SVS` + identical Merkle hash) while improving schematic readability; PR (b) automatically posts a subspace-stratified diff, a perturbation-stable visual schematic diff whose unaffected functional blocks remain anchored, and an `ngspice` `@spec` + DC OP operating-region delta table—enabling a human reviewer to audit both circuit intent and electrical signoff directly in the GitHub PR thread without launching a local EDA GUI.

---

## References & Companion Repository Specifications

- [`docs/architecture.md`](../architecture.md) — Concise living architecture charter and three-ring core boundaries.
- [`docs/spec-v0.2.md`](../spec-v0.2.md) — Formal `cktir/v0.2` IR grammar, bus expansion, `@spec` 4-state algebra, and simulator protocol.
- [`docs/cross-eda-pdk-pitfalls-guide.md`](../cross-eda-pdk-pitfalls-guide.md) — Engineering checklist of PDK pin arity, unit scaling (`m` vs. `meg`), D4 grid calibration, and silent netlist drift pitfalls.
- [`docs/development-workflow.md`](../development-workflow.md) — Canonical tri-repository workflow, verification layers (`L1`–`L5`), and human schematic spot-check checklist.
- [`examples/cross_eda_migration_showcase/README.md`](../../examples/cross_eda_migration_showcase/README.md) — `12/12` `why250/serdes_sky130` `SPICE -> CktIR -> Xschem` `1-WL SVS` scoreboard and 4-EDA migration matrix.
