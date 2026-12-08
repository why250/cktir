# CktIR Architecture & Backend Extensibility

CktIR is designed around strict separation of concerns so the core remains lightweight, open, and vendor-neutral.

---

## 1. Layered Design

| Layer | Responsibility | Must NOT Contain |
|---|---|---|
| **IR Core** (`cktir.model`, `cktir.parser`) | Lexical parsing, schema validation, lexical parameter resolution, cross-file `imports`, structural linting | `(x, y)` coordinates, simulator binaries, vendor PDK secrets |
| **Schematic Compiler** (`cktir.render_svg` -> future DOF/routing) | Topology motif recognition, grid placement, orthogonal routing, SVG export & optional DC annotation overlay | Direct coupling to proprietary GUI databases |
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
