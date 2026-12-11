# CktIR Architecture & Backend Extensibility

CktIR is designed around strict separation of concerns so the core remains lightweight, open, and vendor-neutral.

---

## 1. Layered Design

| Layer | Responsibility | Must NOT Contain |
|---|---|---|
| **IR Core** (`cktir.model`, `cktir.parser`) | Lexical parsing, schema validation, lexical parameter resolution, cross-file `imports`, structural linting | `(x, y)` coordinates, simulator binaries, vendor PDK secrets |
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

A standalone heavy package (using `highspy` MILP, `scipy` continuous fields, or C-accelerated A*) can register itself with `pip install cktir-flow` without modifying `cktir` core:

```toml
[project]
name = "cktir-flow"
dependencies = ["cktir>=2.7.0", "highspy>=1.7"]

[project.entry-points."cktir.schematic_compilers"]
flow = "cktir_flow:FlowSchematicCompiler"
```

Once installed, `cktir info` lists `flow`, and `cktir render design.ckt.json --compiler flow` delegates rendering to `FlowSchematicCompiler`.

---

## 4. External Interactive Editor Interoperability

For loose-coupled, license-clean (`Apache-2.0` vs. `AGPL-3.0-only`) interoperability with interactive schematic editors such as [`cascode-ai/analog-canvas`](https://github.com/cascode-ai/analog-canvas) via SPICE+RNL (`0.4`/`0.6`) and dual-MCP workflows alongside [`why250/cktir-flow`](https://github.com/why250/cktir-flow), see [`docs/analog-canvas-interop-plan.md`](analog-canvas-interop-plan.md).
