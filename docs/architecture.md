# CktIR Architecture & Backend Extensibility

CktIR is designed around strict separation of concerns so the core remains lightweight, open, and vendor-neutral.

---

## 1. Layered Design

| Layer | Responsibility | Must NOT Contain |
|---|---|---|
| **IR Core** (`cktir.model`, `cktir.parser`) | Lexical parsing, schema validation, lexical parameter resolution, cross-file `imports`, structural linting | `(x, y)` coordinates, simulator binaries, vendor PDK secrets |
| **Optional Semantic Layer** (`cktir.semantics`) | Zero-hash circuit analysis overlay (`cktir-semantics/v0.2`, backward-compatible with `v0.1`; see [`docs/archive/semantic-v02-zero-hash-graph-verification-plan.md`](archive/semantic-v02-zero-hash-graph-verification-plan.md)) with canonical `Mapping`-HIR desugaring, two-tier compile-time signal-graph verification, lossless SPICE fallback, and 3-tier progressive LLM context projection | 2D schematic coordinates, `plan.json` grid/corridor directives, ML/third-party deps |
| **Schematic Compiler** (`cktir.schematic`, shim `cktir.render_svg`) | Topology motif recognition, grid placement, orthogonal routing, SVG export & optional DC annotation overlay | Direct coupling to proprietary GUI databases |
| **Backend Plugin Layer** (`cktir.backend`) | Translating validated `Design` objects into simulator netlists or external EDA native schematics/projects | Hardcoded corporate workflows or NDA foundry rules |
| **Thin Interfaces** (`cktir.cli`, future MCP / Web UI) | Stateless adapters delegating to the same Python kernel APIs | Duplicate business logic |

### 1.1 Three-Layer Lossless Schematic ↔ Text Decomposition

Compared with a bare SPICE netlist, a human-readable analog schematic carries three orthogonal layers of engineering information:

1. **Electrical Topology Layer (`.ckt.json` baseline, SPICE-equivalent):** Devices, connectivity, parameters, and module hierarchy. Governs exact electrical equivalence (`1-WL SVS` and simulation parity).
2. **Analog Semantic Layer (`constraints` + `semantics`):** Binding matching invariants (`constraints.match`), supplemental internal/mid rails, signal paths, functional blocks, feedback loops, and design intent notes. Captures *why* the circuit works—the implicit knowledge engineers read immediately from a schematic that is lost in bare SPICE.
3. **Layout Topology Intent Layer (`plan.json`):** Left-to-right stage ordering, differential symmetry wings, bias placement, and routing corridors. Captures *how* the schematic should be organized without coupling to brittle absolute `(x, y)` pixel coordinates.

Decomposing a schematic into these three layers enables **engineering-lossless bidirectional schematic ↔ text conversion**: electrical connectivity, design intent, and human-readable layout topology are preserved across round-trips and across target EDA tools (SVG, Xschem, KiCad, LTspice), without inheriting the fragility of legacy coordinate-bound `.sch` files.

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

1. **Ring 1 — Universal Language & `@spec` Verification Kernel:** `model`, `parser`, `fmt`, `expr`, `erc`, `semantics`, `motifs`, `svs`, `index`, `refactor`, `migrate`, `backend`, `backends_eda`, `frontend`, target/PDK lowering (`profiles` / `sdk`), `import_spice*`, `spice_partition`, `interop_matrix`, `schematic/*`, and core `sim` + `raw_parser` + `measure` (`@spec` 4-state verdict engine).
2. **Ring 2 — Optional Analog Design Stdlib (Scope-Frozen):** `gmid*`, `workbench_opt`, `sim_mc`, `sim_pex`, `measure_fft`, `measure_extended`, and `measure_serdes` (lazy-forwarded from `sim.py` and `measure.py`; zero reverse imports from the 27 pure Ring-1 modules, enforced by AST guardrails). Existing zero-dependency stdlib implementations stay maintained in place, but `src/cktir/` accepts **no** new vertical circuit-category `measure-*` subcommands (e.g., `measure-lna`, `measure-dcdc`, `measure-pam4`) and **no** new black-box optimization algorithms. Future scientific (`numpy`/`scipy`/Bayesian) AI-agent workflows belong in a dedicated upper-layer application package once external dependencies are warranted.
3. **Ring 3 — Externalized Outside `src/cktir/` (`v6.0.0`):** `interop_vlsir` and `layout_constraints` live in `why250/cktir-eda` (`>= 0.5.0`, lazy-forwarded with `pip install "cktir[eda]"` hints), while the repository benchmark harness and external fetcher live in `benchmarks/run_bench.py` and `benchmarks/external_fetch.py`.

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

CktIR separates its zero-dependency built-in SVG compiler (`cktir.schematic`) from heavy external optimization engines via Python `entry_points`:

- **Entry-Point Group**: `cktir.schematic_compilers` (built-in default: `builtin = "cktir.schematic:BuiltinSchematicCompiler"`).
- **Protocol**: Implement `SchematicCompilerPlugin` (`name: str` and `compile(module, *, dc_op=None, solver="default") -> CompiledSchematic`).
- **Automatic Connectivity Hard-Gate**: Whenever an external plugin compiles a schematic via `compile_schematic(..., compiler=...)`, CLI (`cktir render --compiler <name>`), Web Viewer (`/api/metrics?compiler=<name>`), or MCP (`cktir_render_svg`), CktIR automatically runs `audit_svg_connectivity()` on the returned `CompiledSchematic` and populates `connectivity_opens`, `connectivity_shorts`, and `floating_ports` in `LayoutMetrics`.

### External Renderer Packaging Template (e.g. `cktir-flow`)

A standalone heavy package (using `highspy` MILP, `numpy`, and negotiated orthogonal A*, optionally consuming fresh `Module.semantics` to seed anchor-free `semantic-layout-plan-v3` constraints) can register itself with `pip install cktir-flow` without modifying `cktir` core:

```toml
[project]
name = "cktir-flow"
dependencies = ["cktir>=3.0.0", "highspy>=1.7"]

[project.entry-points."cktir.schematic_compilers"]
flow = "cktir_flow:FlowSchematicCompiler"
```

Once installed, `cktir info` lists `flow`, and `cktir render design.ckt.json --compiler flow` delegates rendering to `FlowSchematicCompiler`.

---

## 4. External Interactive Editor Interoperability

CktIR (`Apache-2.0`, zero-dep Python) and [`why250/cktir-flow`](https://github.com/why250/cktir-flow) (`Apache-2.0`) interoperate with external interactive schematic editors such as [`cascode-ai/analog-canvas`](https://github.com/cascode-ai/analog-canvas) (`AGPL-3.0-only`) strictly through **out-of-process open interchange files** (SPICE+RNL `0.4`/`0.6` and Portable Canvas JSON). Zero AGPL source code, symbol artwork, or Node.js runtimes are ever vendored or bundled into `cktir` or `cktir-flow`.

### Human-in-the-Loop Tri-Repo Workflow

1. **Author, Size & Signoff (`cktir`)**: Author coordinate-free `.ckt.json` topology, run `gm/Id` sizing and PVT+MC Pareto optimization (`optimize_specs`), and verify electrical `@spec` compliance (`cktir sim`, `cktir verify`).
2. **Auto-Layout & Editable Geometry Export (`cktir-flow` + `cktir-eda`)**: `cktir-flow` compiles deterministic `ModuleGeometryPlan` schematics while `cktir-eda` (`>= 0.5.0`, `cktir-eda#21`) provides the `flow-rnl` and `flow-canvas` `cktir.backends` exporters consuming that upstream geometry:
   - `cktir materialize -b flow-rnl design.ckt.json -o out/` — emits `<root>.rnl.sp` (`RNL 0.4` `@PLACE` + `@WIRE` comments readable by `analog-canvas`'s `rnl core 0.6.0` parser).
   - `cktir materialize -b flow-canvas design.ckt.json -o out/` — emits `<root>.canvas.json` (clean-room Portable Canvas JSON carrying positions, `D4` orientations, pin-to-net bindings, and orthogonal wire polylines).
   - *(Without `cktir-flow`, `cktir`'s built-in `RNLBackend` supports optional `placements`/`wires` injection and falls back to its deterministic stdlib grid.)*
3. **Interactive Visual Polish (`analog-canvas`, external)**: Open the exported `.rnl.sp` or `.canvas.json` in an independent `analog-canvas` instance for manual drag-and-drop tweaks, publication-style labeling, or slide embedding.
4. **Electrical Verification Roundtrip (`cktir`)**: Re-import any modified SPICE+RNL file with `cktir import-spice` and run 1-WL structural verification (`cktir svs original.ckt.json reimported.ckt.json`) to prove zero unintended netlist drift.

### Dual-MCP Server Responsibility Split

When an AI agent connects to both `cktir` MCP and `analog-canvas` MCP simultaneously, enforce strict tool ownership:

| Domain | Authoritative MCP Server | Typical Operations |
|---|---|---|
| **Topology, Sizing, Sim & Signoff** | `cktir` MCP | Edit `.ckt.json` IR, ERC, `ngspice`/`Xyce` simulation, PVT/MC Pareto sizing, PEX/LVS export, 1-WL `svs` verification |
| **Deterministic Batch Auto-Layout & Interchange** | `cktir` MCP (`--compiler flow`) | Compile headless audited SVG via `cktir-flow` and export `.rnl.sp` / `.canvas.json` snapshots via `cktir-eda` consuming `ModuleGeometryPlan` |
| **Interactive Visual Polish** | `analog-canvas` MCP *(optional, user-hosted)* | Move/rotate symbols on canvas, adjust wire aesthetics, add visual callouts, export presentation figures |

For full implementation details and verification gates, see [`docs/archive/analog-canvas-interop-plan.md`](archive/analog-canvas-interop-plan.md). For cross-tool pin arity, unit (`m`/`meg`), PDK lowering, and geometry re-anchoring pitfalls, see [`docs/cross-eda-pdk-pitfalls-guide.md`](cross-eda-pdk-pitfalls-guide.md).

---

## 5. Core LOC Budget & Three-Repository Plugin Boundary

To keep `src/cktir/` lean and zero-dependency without fragmenting the ecosystem into extra single-format repositories:

- **Steady-State Guardrails (enforced in `tests/test_v32_architecture_guardrails.py`):**
  - Ring-1 Language Kernel & Thin Adapters (`40` modules): `<= 9,240` non-blank/comment LOC (`8,225` at `v6.0.0`, preserving `> 1,000` LOC of dedicated language-core growth headroom).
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
