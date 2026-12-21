# CktIR Architecture & Backend Extensibility

CktIR is designed around strict separation of concerns so the core remains lightweight, open, and vendor-neutral.

---

## 1. Layered Design

| Layer | Responsibility | Must NOT Contain |
|---|---|---|
| **IR Core** (`cktir.model`, `cktir.parser`) | Lexical parsing, schema validation, lexical parameter resolution, cross-file `imports`, structural linting | `(x, y)` coordinates, simulator binaries, vendor PDK secrets |
| **Optional Semantic Layer** (`cktir.semantics`) | Open-world circuit analysis overlay (`cktir-semantics/v0.1`), local `topo_hash` stale auditing, lossless SPICE fallback, compact LLM text summary | 2D schematic coordinates, `plan.json` grid/corridor directives, ML/third-party deps |
| **Schematic Compiler** (`cktir.schematic`, shim `cktir.render_svg`) | Topology motif recognition, grid placement, orthogonal routing, SVG export & optional DC annotation overlay | Direct coupling to proprietary GUI databases |
| **Backend Plugin Layer** (`cktir.backend`) | Translating validated `Design` objects into simulator netlists or external EDA native schematics/projects | Hardcoded corporate workflows or NDA foundry rules |
| **Thin Interfaces** (`cktir.cli`, future MCP / Web UI) | Stateless adapters delegating to the same Python kernel APIs | Duplicate business logic |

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
2. **Auto-Layout & Editable Geometry Export (`cktir-flow`)**: Compile deterministic schematics and export geometry-rich editable files via registered `cktir.backends` entry points:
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
| **Deterministic Batch Auto-Layout** | `cktir` MCP (`--compiler flow`) | Compile headless audited SVG and export `.rnl.sp` / `.canvas.json` snapshots via `cktir-flow` |
| **Interactive Visual Polish** | `analog-canvas` MCP *(optional, user-hosted)* | Move/rotate symbols on canvas, adjust wire aesthetics, add visual callouts, export presentation figures |

For full implementation details and verification gates, see [`docs/archive/analog-canvas-interop-plan.md`](archive/analog-canvas-interop-plan.md). For cross-tool pin arity, unit (`m`/`meg`), PDK lowering, and geometry re-anchoring pitfalls, see [`docs/cross-eda-pdk-pitfalls-guide.md`](cross-eda-pdk-pitfalls-guide.md).

---

## 5. Core LOC Budget & `v5.0` Plugin Extraction Trigger

To prevent premature multi-repo CI/PyPI fragmentation while keeping `src/cktir/` lean and zero-dependency:

- **Steady-State Guardrails (enforced in `tests/test_v32_architecture_guardrails.py`):**
  - Total `src/cktir/` non-blank/comment LOC: `<= 11,500` (target steady-state `<= 11,350`).
  - Per-module cap across all `src/cktir/**/*.py`: `<= 600` LOC (aligned with `cktir-flow`).
  - Zero third-party Python runtime dependencies in `src/cktir/`.
- **`v5.0` Extraction Trigger:** Do **not** split additional packages while total core LOC stays `<= 11,350`. If future capabilities push `src/cktir/` above `11,350` LOC, extract optional domain packs in priority order via Python `entry_points`:
  1. `interop_vlsir.py` (`291` LOC) → optional `cktir-vlsir` interop bridge package.
  2. `measure_serdes.py` (`282` LOC) + `external_fetch.py` (`218` LOC) → optional `cktir-rf-bench` plugin package.

## Geometry Handoff Contract (`cktir.schematic.api`, `v5.3.0`)

External schematic compilers such as `cktir-flow` may expose `compile_geometry(module, *, solver="default") -> ModuleGeometryPlan` to share deterministic placement and routed wire segments with EDA materializers (`cktir-eda`).

- `PlacedSymbolPlan(ref: str, x: float, y: float, orient: str = "R0")` — bbox-center anchor for every device ref and hierarchical instance name in the module.
- `ModuleGeometryPlan(module_name: str, grid_step: float, placements: dict[str, PlacedSymbolPlan], wires: dict[str, tuple[tuple[float, float, float, float], ...]], geometry_plan_version: int = 1)` — validated structurally via `validate_geometry_plan(plan, module)` (`grid_step > 0`, complete device + instance coverage, finite coordinates).
- `cktir materialize --layout-compiler flow` enforces the contract strictly (exit `2` with no output files written if the plugin, `compile_geometry`, backend `geometry_plan` parameter, or plan validation fails); `--layout-compiler auto` logs `layout: flow` or `layout: builtin (flow unavailable: <reason>)`.
