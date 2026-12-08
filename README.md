# CktIR

**An open-source, AI-native Circuit Intermediate Representation (IR), schematic renderer, and pluggable multi-backend EDA compiler.**

> **Design Philosophy:** Manage analog, RF, and mixed-signal circuits like modern Python software — keep circuit topology pure, render schematics automatically from source, and let users plug in any open-source or custom EDA/simulator backend.

---

## Why CktIR?

Digital IC design has Verilog/Chisel + Yosys/OpenROAD, and PCB design has KiCad. Yet **analog and transistor-level circuit design** still struggles with three bottlenecks:

1. **Vendor Lock-in:** Circuit topology, `(x, y)` schematic coordinates, and foundry/simulator bindings are tightly coupled inside proprietary binary databases.
2. **AI Context Rot:** Raw SPICE netlists lack modularity, indexing, and safe structural editing primitives—causing LLM/Coding Agents to break connectivity or lose track of large schematics.
3. **Rigid Simulation Workflows:** Switching between an open solver (`ngspice`, `Xyce`) and a custom/commercial EDA backend often requires redrawing or manually translating files.

**CktIR** separates **circuit essence** from **visual layout** and **EDA backends**:

```text
  [1. Source IR Layer]          *.ckt.json (coordinate-free, modular, zero-copy imports)
           │
           ├──► [2. Schematic Compiler]    Auto-placement + orthogonal routing ──► SVG / Canvas
           │
           └──► [3. Pluggable Backends]    Open backends (ngspice / Xyce / KiCad)
                                           or user-defined custom EDA plugins
```

---

## Project Goals & Direction

1. **EDA-Neutral Circuit Essence (`cktir/v0.1`)**:
   - Store only topology, device parameters, port contracts, matching constraints, and optional signal-flow hints—never `(x, y)` coordinates or simulation output clutter.
   - Unified parentheses-delimited device syntax (`<kind>[.<variant>] (<pins...>) [value] [k=v...]`) with zero positional special cases.
2. **Code-First Modularity & AI-Friendly Tooling**:
   - Zero-copy cross-file `imports`, parameter scoping, static linting, formatting, global module-graph indexing, and graph-isomorphism equivalence checks (SVS) for safe refactoring.
3. **Automatic Schematic Rendering**:
   - Deterministic, topology-aware placement and routing (recognizing differential pairs, current mirrors, cascodes, and passives) directly from `.ckt.json` to clean SVG schematics.
4. **Open Plugin Ecosystem**:
   - Core ships with zero proprietary or NDA dependencies.
   - Standard backend plugin interfaces allow anyone to connect `ngspice`, `Xyce`, `KiCad`, or private/custom EDA tools cleanly.

---

## Roadmap

See the detailed [Long-Term Technical Roadmap](docs/roadmap.md) for the full 5-track engineering plan (`v0.1` $\rightarrow$ `v1.0`). Summary:

- **v0.1 (Current Bootstrap): Core IR + Open SPICE Netlist Backend**
  - `cktir/v0.1` schema & parser (`imports`, param expressions, static validation)
  - Built-in SPICE / `ngspice` hierarchical netlist compiler (`SpiceBackend`)
  - Seed SVG schematic preview & CLI (`validate`, `netlist`, `render`)
- **v0.2: `ngspice` / `Xyce` Batch Runner & Language Ergonomics**
  - Progressive simulation loop, `.dc_op.json` sidecars, YAML/JSONC support, Script vs. Package modes
- **v0.3: Topology-Aware Auto Schematic Compiler**
  - Analog motif recognition, MILP grid placement (`highspy`), orthogonal routing, `layout_score` hard gates
- **v0.4: AI-Native Indexing, Guarded CRUD & 1-WL SVS**
  - 1-line-per-module topological index, `match`-aware edits, MCP server, and graph-isomorphism refactoring verification
- **v0.5 – v1.0: Pluggable Backend SDK, Workbench Micro-Kernel & Open-PDK `gm/Id`**
  - Declarative `BackendPlugin` SDK (`KiCad` / custom EDA), `Web ≡ CLI ≡ MCP` parity, and open-PDK `gm/Id` sizing audit

---

## Quickstart

Requires Python **3.11+**.

```bash
git clone https://github.com/why250/cktir.git
cd cktir
pip install -e ".[dev]"
```

Run the CLI on the included examples:

```bash
# 1. Validate module & testbench (with cross-file imports)
cktir validate examples/tb_diff_ac.ckt.json

# 2. Compile to a hierarchical SPICE / ngspice netlist
cktir netlist examples/tb_diff_ac.ckt.json

# 3. Render a schematic SVG preview
cktir render examples/diff_stage.ckt.json -o diff_stage.svg
```

---

## Repository Layout

```text
cktir/
├── docs/
│   ├── architecture.md       # Layered architecture & backend plugin direction
│   ├── roadmap.md            # Long-term 5-track technical roadmap (v0.1 -> v1.0)
│   └── spec-v0.1.md          # Formal cktir/v0.1 IR grammar specification
├── examples/
│   ├── diff_stage.ckt.json   # Differential pair stage module example
│   └── tb_diff_ac.ckt.json   # AC testbench using zero-copy imports
├── src/cktir/
│   ├── model.py              # Core AST data structures
│   ├── parser.py             # cktir/v0.1 lexer, parser, validator & import resolver
│   ├── backend.py            # BackendPlugin protocol & built-in SPICE emitter
│   ├── render_svg.py         # Seed SVG schematic renderer
│   └── cli.py                # CLI entrypoint (validate / netlist / render / info)
├── tests/
│   └── test_cktir_core.py    # Unit tests (stdlib unittest / pytest compatible)
├── CONTRIBUTING.md
└── pyproject.toml
```

---

## License

Licensed under the [Apache License 2.0](LICENSE).
