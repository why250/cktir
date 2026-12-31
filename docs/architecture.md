# CktIR Architecture & Backend Extensibility

CktIR is designed around strict separation of concerns so the core remains lightweight, open, and vendor-neutral. Its **first-priority domain is open-source CMOS/BiCMOS analog, RF, and mixed-signal IC design** (`SKY130`, `GF180MCU`, `IHP SG13G2` + `Xschem` + `ngspice`/`Xyce`).

For the foundational position paper detailing the formal four-subspace decomposition, analog schematic visual grammar axioms, dual Xschem/SPICE pipelines, and falsifiable benchmark touchstones, see [`docs/papers/gauge-invariant-analog-schematic-textualization.md`](papers/gauge-invariant-analog-schematic-textualization.md).

---

## 1. Layered Design

| Layer | Responsibility | Must NOT Contain |
|---|---|---|
| **IR Core** (`cktir.model`, `cktir.parser`) | Lexical parsing, schema validation, lexical parameter resolution, cross-file `imports`, structural linting | `(x, y)` coordinates, simulator binaries, vendor PDK secrets |
| **Optional Semantic Layer** (`cktir.semantics`) | Zero-hash circuit analysis overlay (`cktir-semantics/v0.2`, backward-compatible with `v0.1`; see [`docs/archive/semantic-v02-zero-hash-graph-verification-plan.md`](archive/semantic-v02-zero-hash-graph-verification-plan.md)) with canonical `Mapping`-HIR desugaring, two-tier compile-time signal-graph verification, lossless SPICE fallback, and 3-tier progressive LLM context projection | 2D schematic coordinates, `plan.json` grid/corridor directives, ML/third-party deps |
| **Schematic Plugin Contract & Auditor** (`cktir.motifs`, `cktir.schematic`) | Pure-topology motif recognition, `API_VERSION = 2` compiler/geometry plugin protocol, and zero-trust `audit_svg_connectivity` (placement, routing, SVG rendering, and Web Viewer live in optional [`why250/cktir-flow`](https://github.com/why250/cktir-flow)) | Direct coupling to proprietary GUI databases or embedded heavy layout solvers |
| **Backend Plugin Layer** (`cktir.backend`) | Translating validated `Design` objects into simulator netlists or external EDA native schematics/projects | Hardcoded corporate workflows or NDA foundry rules |
| **Thin Interfaces** (`cktir.cli`, `cktir.mcp_server`) | Stateless adapters delegating to the same Python kernel APIs | Duplicate business logic |

### 1.1 Four-Subspace Gauge-Invariant Schematic ↔ Text Decomposition

In analog/RF IC engineering, the **schematic**—not the flat 1D netlist—is the primary cognitive medium for verifying voltage headroom, DC current branches, signal causality, and matching symmetry. CktIR defines **bidirectional, cognition-lossless schematic ↔ text conversion** modulo tool-specific pixel gauge freedom ($\mathcal{G}_{\text{gauge}}$):

$$\mathcal{I}(\mathcal{S}) = \mathcal{E} \oplus \mathcal{M} \oplus \mathcal{T} \oplus \mathcal{G}_{\text{gauge}}$$

1. **Electrical & Physical Ontology ($\mathcal{E}$, `<module>.ckt.json` baseline):** Devices (including 4-terminal MOS and 3/4-terminal PDK passives/`K`/`S`/`B`), connectivity, parameters, module hierarchy, and binding `constraints.match`. Governed by `1-WL SVS` isomorphism, electrical Merkle hashes, and simulation parity.
2. **Circuit Mechanism Semantics ($\mathcal{M}$, `<module>.ckt.json` optional `semantics`):** Supplemental internal/mid rails, functional blocks, signal paths, feedback loops, and design intent notes. Captures *why* the circuit works independently of layout geometry; verified on universal signal graph `G_sig` and strictly transparent to `1-WL SVS`.
3. **Relative Topological Layout Intent ($\mathcal{T}$, optional `<module>.plan.json`):** Left-to-right stage partial order, vertical DC current columns, differential mirror symmetry pairs, and routing corridors. **Pure Decoupling (Scheme A):** `.ckt.json` holds strictly $\mathcal{E} \oplus \mathcal{M}$ and never embeds layout/grid directives; `.plan.json` is synthesized ephemerally in memory or `./.cktir/build/` from $\mathcal{M}$ by default and committed only when de-gauging an existing human-drawn schematic or pinning a complex top-level skeleton.
4. **Compiled Tool Gauge Freedom ($\mathcal{G}_{\text{gauge}}$, derived build output):** Concrete `(x, y)` coordinates, D4 symbol orientation, orthogonal wire segments, label placement, and DC operating-point overlays (`ModuleGeometryPlan`, `SVG`, native Xschem `.sch`/`.sym`). Verified via zero-trust connectivity reconstruction (`0` overlaps, `0` wire-device crossings, `0` opens, `0` shorts).

**Four Analog Schematic Visual Grammar Axioms** (`cktir-flow` layout objective & human spot-check basis):
1. **Vertical Potential Monotonicity ($Y$):** `VDD` → mid-rails → `VSS`/`GND` strictly top-to-bottom (`inverted_above_vdd == 0`).
2. **DC Current-Branch Collinearity (Columns):** Series devices on a shared DC branch align vertically to expose voltage headroom at a glance.
3. **Horizontal Small-Signal Causality ($X$):** Forward paths flow left-to-right; compensation, CMFB, and regulation loops route in dedicated return channels.
4. **Geometric Reflection Symmetry:** Matched tuples (`constraints.match`), differential pairs, mirrors, and cross-coupled latches align horizontally with `MY` reflection.

**Dual Convergence Pipelines:**
- **Pipeline A — Schematic-Bearing Projects (`Xschem .sch` ↔ Text, entropy-conserving):** *Target* visual de-gauging lifts canvas notes into `semantics.intent_notes` ($\mathcal{M}$) and clusters discretized `(x, y, orient)` anchors into columns, symmetry pairs, and stage orders in sidecar `<module>.plan.json` ($\mathcal{T}$), discarding raw pixel coordinates and manual wire vertices. *(In `v6.0.0`, `XschemFrontend` extracts $\mathcal{E}$ cleanly; automated $\mathcal{M}$/$\mathcal{T}$ de-gauging is on the roadmap.)*
- **Pipeline B — Pure Netlist Projects (`SPICE` → Schematic, decompilation boundary):** Recognizes that bare flat netlists irreversibly lose hierarchy and intent, and progresses across three stages: **Level 0** deterministic structural triage (multi-file import, target port-direction inference, motifs, vector folding) → **Level 1** AI/human `semantics` enrichment guarded by `cktir validate --strict` (`G_sig` anti-hallucination check) → **Level 2** pinned `.plan.json` skeleton and `ngspice` DC OP (`V`, `I_D`, `gm/Id`, operating-region) overlay.

### 1.2 Software-Engineering Compiler Analogy (Surface Syntax, Canonical HIR & Derived Build Cache)

Processing `.ckt.json` follows the same source-versus-build-artifact discipline as modern software compilers (e.g., TypeScript, Rust):

- **Pure Single-File Source (Zero Hashes, Zero 3-File Sprawl):** A simple circuit should never require three manually maintained source files (`ckt.json` + `sem.json` + `plan.json`), nor should human/LLM-authored `.ckt.json` files be polluted with machine hashes (`topo_hash`) or verbose audit envelopes. `.ckt.json` stays a clean declarative source containing electrical topology plus minimal high-level intent, and supports `<start:end>` / `[start:end]` bus slices inside semantic references just like device arrays.
- **Surface Syntax Desugars to Canonical Semantic HIR:** Compact author/LLM surface forms (`blocks` map, `signal_paths` lists, `feedback_nets` strings) and legacy `v0.1` entries lower on load into one canonical `Mapping`-based in-memory Semantic HIR (`normalize_semantics` / `synthesize_semantics`), giving internal verifiers and external consumers (`cktir-flow`) a single stable representation.
- **Deterministic Facts Are Derived & Static Graph Checks Replace Hashes:** Structural motifs (`diff_pair`, `current_mirror`, `cascode`, `rails`) are recomputed deterministically in milliseconds by `motifs.py` and projected on demand into Tier-1 `cktir index` / focal module semantic cards rather than serialized into source files. Compile-time verification on the universal signal graph `G_sig` (stripping rails and uppercase `"B"`, `"SUB"`, `"DNW"`, `"ISO"` substrate/well pins while including hierarchical `instances` and `mutual` inductor couplings) separates definite structural errors (`warning`, enforced by `cktir validate --strict`) from heuristic topological advisories (`info`, surfaced in `cktir semantics audit` without false-failing differential loads or switched/cross-hierarchy loops).
- **Workspace Build Cache vs. User Global State:** Derived `plan.json` seeds, frozen snapshots, and incremental hash-keyed caches belong in workspace-local `./.cktir/build/` (gitignored, analogous to `target/` or `.tsbuildinfo`) and are regenerated whenever `.ckt.json` changes—only ejected as explicit override files when an engineer intentionally pins a complex top-level layout. This is cleanly separated from user-global state under `~/.cktir/{luts,trash,cache}`.

### 1.3 Canonical IR Ontology (One Concept, One Home)

To keep CktIR clean as a universal circuit language without parallel duplicate DSLs, every top-level `.ckt.json` field owns one non-overlapping concern:

| Field | Role & Authority | Key Boundary Rule |
|---|---|---|
| `ports` & `devices` | Electrical truth (`1-WL SVS` & SPICE invariant) | Port categories (`power`, `clock`, `bias`, `digital`, `signal`) are declared once in `ports`; never duplicated in `semantics` |
| `constraints` | Binding physical & sizing invariants (`constraints.match`) | Participates in electrical Merkle hashes (`index.py`), `@match` parameter sync (`refactor.py`), and physical constraint export (`cktir-eda` / `cktir[eda]`); projected automatically into Semantic HIR |
| `semantics` | Non-binding circuit-mechanism & topology intent (SVS & Merkle transparent) | Holds supplemental internal/mid `rails`, functional `blocks`, `signal_paths` (folding legacy `hints.flow` as a read-compatible alias), `feedback_nets`, and `intent_notes`; kept synchronized under AST `rename_net` refactoring |
| `extensions` | Namespaced EDA tool-specific passthrough metadata (`xschem`, `kicad`, `ltspice`) | Preserved verbatim across round-trips; orthogonal to circuit semantics and SVS |

### 1.4 Three-Ring In-Repo Boundary & Domain-Expansion Freeze

While `src/cktir/` remains a single zero-dependency package (preserving the three-repository ecosystem boundary: `why250/cktir`, `why250/cktir-flow`, `why250/cktir-eda`), internal modules are governed in three concentric rings (see [`docs/archive/language-core-focus-and-mcp-tiering-plan.md`](archive/language-core-focus-and-mcp-tiering-plan.md)):

1. **Ring 1 — Universal Language & `@spec` Verification Kernel:** `model`, `parser`, `fmt`, `expr`, `erc`, `semantics`, `motifs`, `svs`, `index`, `refactor`, `hierarchy_types`, `hierarchy_refactor` (lossless flat-to-hierarchical refactoring with `1-WL` deduplication and mandatory `check_svs` proof via `cktir refactor-hierarchy` / `cktir_refactor_hierarchy`), `migrate`, `backend`, `backends_eda`, `frontend`, target/PDK lowering (`profiles` / `sdk`), `import_spice*`, `spice_partition`, `interop_matrix`, `schematic/*`, and core `sim` + `raw_parser` + `measure` (`@spec` 4-state verdict engine).
2. **Ring 2 — Optional Analog Design Stdlib (Scope-Frozen):** `gmid*`, `workbench_opt`, `sim_mc`, `sim_pex`, `measure_fft`, `measure_extended`, and `measure_serdes` (lazy-forwarded from `sim.py` and `measure.py`; zero reverse imports from the 27 pure Ring-1 modules, enforced by AST guardrails). Existing zero-dependency stdlib implementations stay maintained in place, but `src/cktir/` accepts **no** new vertical circuit-category `measure-*` subcommands (e.g., `measure-lna`, `measure-dcdc`, `measure-pam4`) and **no** new black-box optimization algorithms. Future scientific (`numpy`/`scipy`/Bayesian) AI-agent workflows belong in a dedicated upper-layer application package once external dependencies are warranted.
3. **Ring 3 — Externalized Outside `src/cktir/` (`v6.0.0`):** `interop_vlsir` and `layout_constraints` live in `why250/cktir-eda` (`>= 0.5.0`, lazy-forwarded with `pip install "cktir[eda]"` hints), while the repository benchmark harness and external fetcher live in `benchmarks/run_bench.py` and `benchmarks/external_fetch.py`.

### 1.5 Target Schematic-Text Contracts (Vector Preservation & Three-Tier Net Stratification)

*(Target architecture extending the `v6.0.0` baseline; see the [position paper](papers/gauge-invariant-analog-schematic-textualization.md#5-cross-repository-contracts-for-cmos-analog-readability) for full rationale.)*

1. **Dual-View Vector & Bus Preservation (Electrical Expansion vs. Visual Folding):**
   - *Baseline (`v6.0.0`):* `parser._parse_module_object` eagerly expands `<start:end>` ports, devices, and instances into flat scalar dictionaries on `Module`.
   - *Target contract:* Keep `Module.ports`, `Module.devices`, and `Module.instances` scalar-expanded so `1-WL SVS`, ERC, Merkle hashes, and `SpiceBackend` remain unchanged, while attaching folded vector-group metadata (distinguishing uniform arrays from binary-weighted `m=1,2,4...` arrays such as CDAC banks), folding isomorphic branches on SPICE import, and supporting array-anchor equivalence in `validate_geometry_plan` and `audit_svg_connectivity`.
2. **Three-Tier Visual Net Stratification (4-Terminal CMOS PDKs):**
   - **Tier 1 (Continuous Solid Wires):** `G_sig` small-signal paths and local intra-stage branch nets — must remain continuously wired; `LayoutMetrics.distant_net_stubs` applies strictly here.
   - **Tier 2 (Local Pin Micro-Ties):** Same-device / adjacent self-ties (`B == S`, `D == G`, `SUB == P/N`) routed locally without consuming inter-column tracks.
   - **Tier 3 (Local Net Badges / Rail Stubs):** Power/ground rails, rail-tied `B`/`SUB`/`DNW`/`ISO` substrate pins, `clock`/`digital` ports, and high-fanout global bias/enable buses — rendered as local stubs/symbols, forbidden from crossing analog signal columns, and exempted from `distant_net_stubs` penalties.


### 1.6 Flat-Netlist Hierarchy Refactoring Boundary (`Extract Function` Discipline)

An oversized flat netlist (e.g., `> 40` devices on a single sheet) is analogous to an unsplit monolith function in software engineering. Following the compiler/IDE separation of concerns, functional module boundaries and meaningful names are **semantic design intent**, not pure topological min-cut problems:

- **Kernel Scope (`src/cktir/` — No Complex Graph Clustering):** Ring-1 (`hierarchy_types.py`, `hierarchy_refactor.py`, `cktir refactor-hierarchy`, `cktir_refactor_hierarchy`) provides deterministic `Extract Function` primitives: boundary port derivation, `1-WL` isomorphic cell deduplication, lossless multi-file `.ckt.json` emission, and mandatory `check_svs(..., allow_port_rename=False)` equivalence proof. `src/cktir/` explicitly **does not** embed complex graph-partitioning, community-detection, or min-cut solvers; `suggest_hierarchy_plan` remains strictly a lightweight coarse draft for human or AI Agent review.
- **Three-Tier Handling Policy:**
  1. **Owned / Editable Source Circuits** (e.g., internal IP or `serdes_sky130` blocks): Refactor once directly at the source via engineer or AI Agent (`cktir_refactor_hierarchy`), committing permanent hierarchical `.ckt.json` (or hierarchical `.spice`) guarded by `1-WL SVS` and Gate G4 simulation parity.
  2. **External / Read-Only Third-Party Netlists** (e.g., external PDK benchmarks whose upstream `.spice` must remain untouched): Keep the upstream flat netlist unmodified as Golden Truth and version a sidecar `<block>.hierarchy.json` (`cktir/hierarchy-plan/v1`) generated once by an AI Agent or engineer. Downstream builds execute deterministically (`import-spice` → `cktir refactor-hierarchy --plan <block>.hierarchy.json` → schematic / Xschem) with zero upstream edits and zero repeated LLM tokens.
  3. **Unplanned / No-LLM Fallback:** `cktir-flow` emits the non-fatal `OVERSIZED_FLAT_SHEET` advisory (`> 40` devices, analogous to a linter `too-many-statements` warning) pointing to `cktir refactor-hierarchy`, while `--suggest` serves only as a reviewable seed draft.
---

## 2. Pluggable Backend Contract (`BackendPlugin`)

Any simulator or EDA software can integrate with CktIR by implementing the `BackendPlugin` interface:

- **Input**: A validated `cktir.model.Design` (and optional target module / simulation config).
- **Capabilities** (incremental):
  1. `emit_netlist(design) -> str`: Compile to a target simulator dialect (`ngspice`, `Xyce`, `Spectre`, `ADS`, `LTspice`, etc.).
  2. `materialize(design, target_dir)` *(optional)*: Emit native schematic/project files (e.g., KiCad `.kicad_sch`, LTspice `.asc`, or custom EDA scripts).
  3. `run_sim(netlist_path, work_dir)` *(optional)*: Execute batch simulation and return structured metrics/waveforms.

### Open-Source First, Custom-Friendly

- Built-in `spice` (`ngspice`-compatible) backend works out of the box with zero proprietary tools.
- Users or organizations can register external backends via Python entry points or workspace configuration without forking `cktir` core.

---

## 3. Pluggable Schematic Compiler Contract (`SchematicCompilerPlugin`)

CktIR (`API_VERSION = 2`) decouples core IR and zero-trust connectivity auditing (`cktir.schematic`) from external schematic layout/routing compilers via Python `entry_points`:

- **Entry-Point Group**: `cktir.schematic_compilers` (no built-in layout engine is bundled in `v4.0+`; when `compiler` is `"default"`, `get_schematic_compiler` prefers `"flow"` from [`cktir-flow`](https://github.com/why250/cktir-flow) if installed and raises `SchematicCompilerUnavailableError` with `pip install "cktir[schematic]"` guidance if no plugin is registered).
- **Protocol**: Implement `SchematicCompilerPlugin` (`name: str` and `compile(module, *, dc_op=None, solver="default") -> CompiledSchematic`).
- **Automatic Connectivity Hard-Gate**: Whenever an external plugin compiles a schematic via `compile_schematic(..., compiler=...)`, CLI (`cktir render --compiler <name>`), Web Viewer (`/api/metrics?compiler=<name>`), or MCP (`cktir_render_svg`), CktIR automatically runs `audit_svg_connectivity()` on the returned `CompiledSchematic` and populates `connectivity_opens`, `connectivity_shorts`, and `floating_ports` in `LayoutMetrics`.

### External Renderer Packaging Template (e.g. `cktir-flow`)

A standalone compiler plugin (such as `cktir-flow`, which runs a pure-Python $\Lambda = 10\mathbb{Z}^2$ single kernel consuming `Module.semantics` and optional `*.sketch.json` / `*.geom.json` sidecars with zero heavy runtime dependencies after retiring legacy `P1–P7` / `semantic-layout-plan-v3` in M14) can register itself with `pip install cktir-flow` without modifying `cktir` core:

```toml
[project]
name = "cktir-flow"
dependencies = ["cktir>=6.0.0"]

[project.entry-points."cktir.schematic_compilers"]
flow = "cktir_flow:FlowSchematicCompiler"
```

Once installed, `cktir info` lists `flow`, and `cktir render design.ckt.json --compiler flow` delegates rendering to `FlowSchematicCompiler`.

---

## 4. External Interactive Editor Interoperability

CktIR (`Apache-2.0`, zero-dep Python) and [`why250/cktir-flow`](https://github.com/why250/cktir-flow) (`Apache-2.0`) interoperate with external interactive schematic editors such as [`cascode-ai/analog-canvas`](https://github.com/cascode-ai/analog-canvas) (`AGPL-3.0-only`, `v0.9+`, `schema-65` `.icproj.json`) strictly through **out-of-process interchange files** — standard structural SPICE (`.sp`/`.cir`/`.scs`), user-authored `.icproj.json` circuit data files, and published OpenAPI/MCP Agent interfaces. Zero AGPL-3.0 source code, symbol artwork, or Node.js runtimes are ever vendored or bundled into `cktir`, `cktir-flow`, or `cktir-eda`.

> **Legacy RNL note:** `cktir-eda` retains `flow-rnl` (`RNL 0.4` `@PLACE`/`@WIRE`) and `flow-canvas` (`Portable Canvas JSON`) as general-purpose open geometry exporters, but `analog-canvas` retired its legacy `rnl core 0.6` parser; do not assume `analog-canvas` consumes `.rnl.sp` or `.canvas.json`.

### Dual-Channel `ModuleGeometryPlan v2` Pipeline & Clean-Room Readability Rules

Both automated batch compilation and optional interactive polish converge onto the single `ModuleGeometryPlan v2` contract (`cktir.schematic.api`) before native Xschem materialization:

1. **IR De-gauging & Folding (`cktir`)**: Import and decompose flat/large SPICE netlists toward `<= 20` logical symbols per sheet, fold bused device/instance arrays and parallel fingers, and stratify nets into Tier-1 (continuous signal wires), Tier-2 (local self-ties), and Tier-3 (power/ground rails, bulk ties, clocks, and `> ~4`-pitch distant bias nets truncated to local label stubs).
2. **Channel A — Default Headless Batch (`cktir-flow`, frozen Post-M18 `10Z^2` kernel)**: Produces deterministic `ModuleGeometryPlan v2` (`grid_step=10.0`) in `<20 ms` via `auto_sketch` or pinned `*.geom.json` lockfiles for CI, agent loops, and multi-sheet batch compilation.
3. **Channel B — Optional External Interactive/Agent Polish (`analog-canvas` -> `cktir-eda`)**: Export cleaned structural SPICE to an independent local `analog-canvas` instance for human or Agent layout polish, save the user's `.icproj.json` circuit data file, and read instance placements, `D4` orientations, and wire polylines via a lightweight Apache-2.0 clean-room `cktir-eda` adapter back into `ModuleGeometryPlan v2`.
4. **Native Xschem Project Materialization (`cktir-eda`)**: `XschemBackend` consumes `ModuleGeometryPlan v2` from either channel, enforcing three clean-room readability rules: left-to-right hierarchical sub-instance placement, Xschem symbol ink-bounds obstacle avoidance (preventing wires from cutting across device bodies), and outward-facing `ipin`/`opin`/`lab_pin` stubs (`> ~4`-pitch Tier-3 nets truncated to local labels) verified by real `xschem -n -s -q` CLI netlist extraction SVS against `$PDK_ROOT`.
5. **Subspace PR Review (`cktir diff` & `.github/workflows/cktir-pr-review.yml`)**: Stratify `.ckt.json` / `.plan.json` diffs into electrical (`ΔE`), semantic/constraint (`ΔM`), and layout-plan (`ΔT`) channels with Merkle + `1-WL SVS` invariance proofs (`--fail-on-electrical` exits `2` on electrical mutations).

### Dual-MCP Server Responsibility Split

When an AI agent connects to both `cktir` MCP and `analog-canvas` MCP simultaneously, enforce strict tool ownership:

| Domain | Authoritative MCP Server | Typical Operations |
|---|---|---|
| **Topology, Sizing, Sim & Signoff** | `cktir` MCP | Edit `.ckt.json` IR, ERC, `ngspice`/`Xyce` simulation, PVT/MC Pareto sizing, PEX/LVS export, 1-WL `svs` verification |
| **Deterministic Batch Auto-Layout & Interchange** | `cktir` MCP (`--compiler flow`) | Compile headless audited SVG via frozen `cktir-flow` M18 and materialize native EDA projects (or open RNL/JSON snapshots) via `cktir-eda` consuming `ModuleGeometryPlan v2` |
| **Interactive Visual Polish (Optional Channel B)** | `analog-canvas` MCP *(user-hosted)* | Move/rotate symbols on canvas, adjust wire aesthetics, save `.icproj.json` for optional clean-room `cktir-eda` coordinate import, or export presentation figures |

For historical context on earlier RNL work, see [`docs/archive/analog-canvas-interop-plan.md`](archive/analog-canvas-interop-plan.md). For cross-tool pin arity, unit (`m`/`meg`), PDK lowering, and geometry re-anchoring pitfalls, see [`docs/cross-eda-pdk-pitfalls-guide.md`](cross-eda-pdk-pitfalls-guide.md).

---

## 5. Core LOC Budget & Three-Repository Plugin Boundary

To keep `src/cktir/` lean and zero-dependency without fragmenting the ecosystem into extra single-format repositories:

- **Steady-State Guardrails (enforced in `tests/test_v32_architecture_guardrails.py`):**
  - Ring-1 Language Kernel & Thin Adapters (`40` modules): `<= 9,240` non-blank/comment LOC (`8,225` at `v6.0.0` cut; `9,234` on post-`#157` `main` — `6` LOC remaining headroom, so slim Ring-1 or explicitly revise the budget before adding new Ring-1 features).
  - Ring-2 Scope-Frozen Analog Design Stdlib (`8` modules: `gmid*`, `workbench_opt`, `sim_mc`, `sim_pex`, `measure_extended`, `measure_fft`, `measure_serdes`): `<= 2,260` non-blank/comment LOC (`2,230` at `v6.0.0`, strictly frozen against vertical domain expansion).
  - Total `src/cktir/` package ceiling: `<= 11,500` non-blank/comment LOC; per-module cap `<= 600` LOC (aligned with `cktir-flow`); CLI modules `<= 250` LOC.
  - Zero third-party Python runtime dependencies in `src/cktir/`.
- **Three-Repository Ecosystem Boundary (`cktir` / `cktir-flow` / `cktir-eda`):** Do **not** create a 4th repository for single-format bridges (e.g., no standalone `cktir-vlsir` repo). Per the completed [`v6.0.0` Core-Boundary Slimming & Ring-3 Extraction Plan](archive/core-boundary-slimming-and-ring3-extraction-plan.md), `~950` core LOC were reclaimed and the steady-state guardrail moved to per-ring budgets (`Ring-1 <= 9,240` + frozen `Ring-2 <= 2,260`, freeing `> 1,000` LOC of dedicated language headroom) by:
  1. Migrating `interop_vlsir.py` (`210` LOC) and `layout_constraints.py` (`181` LOC) into existing **`why250/cktir-eda`** (`v0.5.0`), leaving lazy forwarding shims and explicit `pip install "cktir[eda]"` errors in `cktir`.
  2. Relocating `bench.py` (`331` LOC) and `external_fetch.py` (`218` LOC) from `src/cktir/` to repository scripts under `benchmarks/`.

## Geometry Handoff Contract (`cktir.schematic.api`, `v5.3.0`)

External schematic compilers such as `cktir-flow` may expose `compile_geometry(module, *, solver="default") -> ModuleGeometryPlan` to share deterministic placement and routed wire segments with EDA materializers (`cktir-eda`).

- `PlacedSymbolPlan(ref: str, x: float, y: float, orient: str = "R0")` — bbox-center anchor for every device ref and hierarchical instance name in the module.
- `ModuleGeometryPlan(module_name: str, grid_step: float, placements: dict[str, PlacedSymbolPlan], wires: dict[str, tuple[tuple[float, float, float, float], ...]], geometry_plan_version: int = 1)` — validated structurally via `validate_geometry_plan(plan, module)` (`grid_step > 0`, complete device + instance coverage, finite coordinates).
- `cktir materialize --layout-compiler flow` enforces the contract strictly (exit `2` with no output files written if the plugin, `compile_geometry`, backend `geometry_plan` parameter, or plan validation fails); `--layout-compiler auto` logs `layout: flow` or `layout: builtin (flow unavailable: <reason>)`.

## Strategic Positioning, Differentiation, and Anti-Wheel-Reinvention

- **Effective date:** `2026-12-27` (Tri-Repo Ultimate Mission codified `2026-12-30`)
- **Scope:** Canonical strategic policy across `why250/cktir`, `why250/cktir-eda`, and `why250/cktir-flow`

### Tri-Repository Ultimate Mission (The "Lean-Proof" Gap)

LLMs and automated synthesis tools can increasingly emit SPICE netlists that pass simulator checks—much like Lean can formally verify a mathematical proof—yet **no human analog engineer can read, audit, trust, or sign off on a raw multi-hundred-transistor text netlist**. In real tape-out engineering, an uninspectable netlist is an unshippable black box.

> **Shared North Star Goal:** Given **pure netlist input only** (LLM-generated or open-source, with zero schematic coordinate leakage), end-to-end produce a **real native EDA project** (e.g., Xschem `.sch`/`.sym`/`xschemrc` + runnable testbenches) that human engineers can read at a glance, drill down hierarchically, and independently verify against core circuit business specs in real PDK simulation.

Every repository owns one non-overlapping stage of this pipeline:
1. **`why250/cktir`** — Translate machine netlists into human circuit semantics (hierarchy decomposition, array/series-parallel folding, functional block annotation, static ERC) and enforce electrical equivalence (`1-WL SVS`, `@spec` signoff contracts).
2. **`why250/cktir-flow`** *(Post-M18 Maintenance Mode)* — Compile semantic circuit graphs into deterministic, human-readable schematic geometry (`ModuleGeometryPlan v2`).
3. **`why250/cktir-eda`** — Materialize pure-fidelity native EDA projects and execute the canonical 4-gate acceptance & two-tier (`Tier A` + `Tier B`) real-PDK signoff protocol, including Set A (blind reference-paired) / Set B (netlist-only) benchmark curation across Public CI and Private Commercial tracks ([`why250/cktir-eda/docs/ACCEPTANCE_STANDARD.md`](https://github.com/why250/cktir-eda/blob/main/docs/ACCEPTANCE_STANDARD.md)).

In the open-source analog/RF IC and LLM-EDA ecosystem, mature tools already cover schematic GUI authoring (`xschem`), interactive web canvas & community circuit galleries (`analog-canvas`), parameterized structural netlist generation (`Hdl21`/`Vlsir`), and physical layout automation (`gLayout`). **CktIR's uncontested moat is an Apache-2.0, pure-Python, semantic-first Circuit IR, cross-EDA/cross-PDK compiler bus, and deterministic electrical verifier kernel.**

> **The missing layer in one sentence:** Just as digital IC design relies on `SystemVerilog -> Yosys / FIRRTL / CIRCT -> OpenROAD`, analog/RF IC design has lacked an **Analog LLVM/CIRCT intermediate layer** between human/LLM design intent and heterogeneous simulators, PDKs, and schematic GUIs — a layer that understands analog circuit mechanisms (differential pairs, current mirrors, feedback loops, bias chains), serves as a deterministic electrical referee, and compiles cleanly across tools (`IR + Verifier`).

### Ecosystem Niche Map

| Tool / Ecosystem | Primary Niche | License & Stack | Structural Gap Filled by CktIR | Relationship to CktIR |
|---|---|---|---|---|
| **xschem** (+ IIC-OSIC-TOOLS / CACE) | Open-source IC schematic entry & tapeout-oriented SPICE frontend | GPL / C + Tcl/Tk + X11 | Hand-drawn `.sch` coordinate text is brittle under LLM edits and lacks cross-PDK/mechanism semantics | **Upstream & downstream partner** — ingest via `cktir-eda` de-gauging and materialize clean `.sch` projects; never replace |
| **analog-canvas** | Human+Agent interactive web canvas, Razavi textbook rendering & circuit gallery | AGPL-3.0 / TypeScript + Node | `AGPL-3.0` canvas-first model with no netlist-only topological auto-layout, native Xschem/Virtuoso project materialization, or cross-PDK migration | **Optional Channel B frontend** — interoperate out-of-process via structural SPICE & clean-room `.icproj.json -> ModuleGeometryPlan v2` coordinate import; never fork AGPL-3.0 core and never compete on canvas UX or publication typesetting |
| **Hdl21 / Vlsir** | Python-embedded structural netlist & parameterized generator | BSD / Python | Models pure structural connectivity (`E`) without analog mechanism semantics (`M`), reverse de-gauging, or `@spec` verification | **Complementary structural layer** — interop via `VLSIR`; CktIR differentiates through first-class analog semantics, reverse de-gauging, and electrical signoff |
| **gLayout / commercial bridges** (`virtuoso-bridge`, `ads-bridge`) | PDK-agnostic physical layout generators / commercial EDA RPC executors | Permissive / Python | Downstream physical/execution hands requiring an upstream anti-hallucination semantic & matching-constraint brain | **Downstream physical/commercial execution** — consume CktIR semantic & matching constraints |
| **CktIR Ecosystem** (`cktir` + `cktir-eda` + `cktir-flow`) | **Semantic Circuit IR + Cross-PDK/EDA Compiler Bus + Deterministic Electrical Verifier** | Apache-2.0 / Pure Python | Bridges the `Analog LLVM/CIRCT` gap between intent, simulators, PDKs, and GUIs | **Core semantic & verification backbone** |

### Tri-Repository Mandate, Non-Goals, and Effort Allocation

| Repository | Role & Mandate | Explicit Non-Goals (Do NOT Rebuild) | Target Effort Share |
|---|---|---|---|
| **`why250/cktir`** | Semantic-first Circuit IR (`Module.semantics`), static analog ERC, deterministic `ngspice`/`Xyce` `@spec` verifier, and LLM-EDA Level-1 vs Level-0 evaluation harness | Do not build a SPICE simulator; do not duplicate Hdl21-style pure-structural netlist DSL sugar | **~45%** |
| **`why250/cktir-eda`** | Real-world reverse de-gauging (`xschem`/SPICE/commercial -> semantic IR), automated cross-PDK migration (`SKY130` <-> `IHP SG13G2` <-> `GF180`), and lightweight multi-backend bridges (including external `analog-canvas` export) | Do not build an interactive GUI schematic editor; do not build a physical layout engine | **~45%** |
| **`why250/cktir-flow`** | Apache-2.0, pure-Python, headless baseline schematic layout kernel (`0` violations, deterministic topology readability) serving CI and `cktir-eda` coordinate handoff | **Post-M18 Maintenance Mode:** stop chasing `analog-canvas` textbook aesthetic parity, multi-turn VLM visual polish milestones, or interactive canvas features | **<= 10% (Maintenance)** |

### Three Defensible Moats & North Star KPIs

**Three Differentiated Product Pillars:**

1. **Static Analog Type-Checker, DC OP Assertions & Agent/RLVR Electrical Verifier (`cktir`)**: Combine `Module.semantics` + `G_sig` static analog ERC with fast DC operating-region assertions (catching linear/cutoff saturation drops, inverted bulk ties, reversed CMFB polarity, and floating high-Z bias nodes that visual checks cannot detect), serving as a zero-hallucination signoff and RLVR reward verifier for any coding agent (`cktir`, `analog-canvas`, `xschem`, or commercial bridges).
2. **Reverse De-gauging & Git-Native `ΔE`/`ΔM`/`ΔT` Subspace Diff (`cktir-eda` + `cktir`)**: Decompile flat/legacy SPICE, CDL, Spectre, and `.sch` decks into folded hierarchical/bused semantic IR (eliminating AI context rot and boosting `Level-1` vs `Level-0` agent pass rates) while enabling GitOps PR review that mathematically separates electrical mutations (`ΔE`), mechanism/matching updates (`ΔM`), and pure schematic motion (`ΔT`).
3. **Electrical-Preserving `gm/Id` Cross-PDK & Spectre/CDL Retargeting (`cktir-eda` + `cktir`)**: Go beyond naive device-name syntax lowering by coupling semantic topology roles with `gm/Id` LUT operating-point preservation across open PDKs (`SKY130` <-> `IHP SG13G2` <-> `GF180MCU`) and commercial Spectre (`.scs`) / CDL legacy assets.

**Foundational Delivery Principle (`Apache-2.0`, Pure-Python Zero-Dep, Headless CI-Ready):** Keep the entire stack zero-GUI, `pip install`-ready, and permissively licensed for frictionless embedding in CI pipelines, commercial workflows, and RL/agent evaluation loops.

Track progress by three North Star KPIs: **(1) Real-World De-gauging Coverage**, **(2) Cross-PDK Migration Electrical Pass Rate**, and **(3) Agent Electrical Signoff Gain (`Level-1` vs `Level-0`)**. Before starting any new milestone or PR, apply the **Milestone Decision Gate**: *does this work deepen Semantic IR, Cross-PDK De-gauging/Migration, or Electrical Verifier loops—or is it reinventing an interactive canvas / textbook renderer?*

### Staged Execution Sequence (Near-Term vs. Long-Term)

- **Near-Term Active Stage (`Phase 1` — Netlist-Only Complex IP -> Readable Schematic -> Truly Openable Xschem Project):** Focus `why250/cktir` and `why250/cktir-eda` (tracked in [`why250/cktir-eda/docs/ROADMAP.md`](https://github.com/why250/cktir-eda/blob/main/docs/ROADMAP.md)) on turning netlist-only multi-module IP (benchmark target: `why250/serdes_sky130`) into readable schematics and genuinely openable, `e`-key drillable, `xschem -n -s -q` CLI-extractable SKY130 Xschem projects via the Dual-Channel `ModuleGeometryPlan v2` pipeline (default Channel A: frozen `cktir-flow` M18; optional Channel B: external `analog-canvas` `.icproj.json` coordinate adapter in `cktir-eda`). Keep `why250/cktir-flow` strictly frozen in Post-M18 Maintenance Mode. *Status:* `why250/cktir-eda#42`–`#48` landed `Track 1A` (`G1`–`G3`, `G4`/`G5` `verify_serdes_native_xschem.py` + `71/71` bundled sandbox materialization) and `Track 1B` (`icproj_geometry.py`), leaving only live host `G4`/`G5` sign-off and `why250/cktir#165` flattened bus-order SVS cleanup before closing Phase 1.
- **Deferred Long-Term Stage (`Phase 2+` — Cross-PDK Electrical-Preserving `gm/Id` Retargeting & Spectre/CDL De-gauging):** Explicitly deferred until `Phase 1` passes native `xschem -n -s -q` CLI netlist extraction SVS, `ngspice` DC/AC parity, and real Xschem GUI drill-down sign-off.
