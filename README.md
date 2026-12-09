# CktIR

**An open-source, AI-native Circuit Intermediate Representation (IR), schematic renderer, and pluggable multi-backend EDA compiler.**

> **Design Philosophy:** Manage analog, RF, and mixed-signal circuits like modern Python software — keep circuit topology pure, render schematics automatically from source, and let users plug in any open-source or custom EDA/simulator backend.

---

## Auto-Compiled Analog Schematic Preview

Generated directly from coordinate-free [`examples/diff_stage.ckt.json`](examples/diff_stage.ckt.json) and annotated with real `ngspice` DC operating-point voltages (`cktir sim` + `cktir render --dc-op`):

![DIFF_STAGE Auto-Compiled Analog Schematic](docs/assets/diff_stage_preview.svg)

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
   - Unified parentheses-delimited device syntax (`<kind>[.<variant>] (<pins...>) [value] [k=v...]`) with zero positional special cases and brace-aware `{EXPR}` parameter expressions.
2. **Code-First Modularity, ERC & AI-Friendly Tooling**:
   - Zero-copy cross-file `imports`, lexical parameter scoping, static Electrical Rules Check (ERC: dangling nets, unused ports, undefined parameters, match-group validation), engineering-suffix formatting (`cktir fmt`), JSON Schema validation, and future 1-WL graph-isomorphism checks (SVS).
3. **Automatic Schematic Rendering**:
   - Deterministic, topology-aware placement and routing (recognizing differential pairs, current mirrors, cascodes, and passives) directly from `.ckt.json` to clean SVG schematics.
4. **Open Plugin Ecosystem**:
   - Core ships with zero proprietary or NDA dependencies.
   - Standard `BackendPlugin` interface with automatic Python `entry_points` (`cktir.backends`) discovery allows anyone to connect `ngspice`, `Xyce`, `KiCad`, or private/custom EDA tools cleanly.

---

## Roadmap

See the authoritative [Implementation Blueprint & Benchmark Verification Plan (`v1.4.1` $\rightarrow$ `v2.0`)](docs/implementation-blueprint.md), alongside the [Current Gaps & Long-Term Direction (`v1.5`–`v2.0+`)](docs/long-term-direction.md), [v1.1–v1.4 Improvement Plan](docs/improvement-plan.md), and [v0.1–v1.0 Technical Roadmap](docs/roadmap.md). Summary:

- **v0.1 (Completed): Core IR, Static ERC, Formatter & Open SPICE Netlist Backend**
  - `cktir/v0.1` schema & brace-aware parser (`imports`, param expressions, static ERC & linting)
  - Built-in `ngspice`-compatible hierarchical SPICE netlist compiler (`SpiceBackend`) with `entry_points` plugin discovery
  - Canonical formatter (`cktir fmt`), Draft 2020-12 JSON Schema, CI workflow, seed SVG preview & CLI (`validate`, `netlist`, `render`, `fmt`, `info`)
- **v0.2 (Completed): `ngspice` Batch Runner, `.raw` Parser & Multi-Frontend Ergonomics**
  - Progressive `cktir sim` (`dry-run` / `short` / `full`), ASCII/Binary SPICE `.raw` parser, non-invasive `.dc_op.json` sidecars, safe AST parameter expression evaluator, and `.ckt.jsonc`/`.ckt.yaml` frontends
- **v0.3 (Completed): Topology-Aware Auto Schematic Compiler**
  - Pure-topology analog motif recognition (`diff_pair`, `current_mirror`, `tail_source`, `cascode`), IEEE/IEC SVG symbol library, symmetric placement, orthogonal routing with junction dots, `device_overlaps == 0` hard gates, and `--dc-op` voltage overlays
- **v0.4 (Completed): AI-Native Indexing, Guarded CRUD & 1-WL SVS**
  - 1-line-per-module topological index with bottom-up Merkle hashes (`cktir index`), `constraints.match`-synchronized AST edits (`cktir edit`), and 1-WL bipartite graph isomorphism SVS (`cktir svs`)
- **v0.5 (Completed): Pluggable EDA Backend SDK & Native Materializers**
  - Declarative `DomainManifest` + `DeviceAlignment` SDK with parameter-envelope checks (`sky130` open-PDK preset), plus built-in **KiCad** (`.kicad_sch` / `.net`) and **LTspice** (`.asc` / `.cir`) native materializers (`cktir materialize`)
- **v1.0 (Completed): Workbench Micro-Kernel, MCP/Web Parity & Open-PDK `gm/Id`**
  - `WorkbenchKernel` with three-zone storage isolation (reversible trash + ledger), native zero-dependency MCP server (`cktir mcp`), local Web Viewer (`cktir serve`), and open-PDK `gm/Id` sizing (`cktir size`) + SOA/saturation margin audit (`cktir audit`)
- **v1.1–v1.4 (Completed): Agent Hardening, 4-State `@spec`, Lossless SPICE & Cold RNL**
  - Optimistic-locked `transact_edits`, anti-bloat MCP receipts, quantified compactness metrics, 4-state `@spec` verdicts, lossless SPICE statement ledger, and cold-path `RNLBackend` (`SPICE+RNL`)
- **v1.5–v2.0 (Active Blueprint): Box IR Schematic Compiler, Real Open-PDK PVT & SAR ADC Benchmark**
  - Box IR + P1–P7 compiler, real open-PDK `gm/Id` LUTs + parallel PVT pool, dual-track `process_exact`/`functional_equiv` contracts, D4 zero-jog KiCad/Xschem/LTspice SVS roundtrip, and Dual-Pillar benchmarks (12–15 Analog IP cells + 8/10-bit SAR ADC)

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
# 1. Validate module & testbench with ERC checks (--strict fails on warnings)
cktir validate --strict examples/tb_diff_ac.ckt.json
cktir validate --strict examples/two_stage_opamp.ckt.json

# 2. Compile to an ngspice-compatible hierarchical SPICE netlist
cktir netlist examples/tb_diff_ac.ckt.json

# 3. Format & normalize SPICE engineering suffixes (e.g. 1e3 -> 1k, 2e-12 -> 2p)
cktir fmt --check examples/diff_stage.ckt.json

# 4. Run progressive simulation (dry-run / short / full) with .dc_op.json sidecar
cktir sim --mode dry-run examples/rc_lowpass.ckt.jsonc

# 5. Render a schematic SVG preview
cktir render examples/diff_stage.ckt.json -o diff_stage.svg

# 6. Build a 1-line-per-module topological index & verify SVS equivalence
cktir index examples
cktir svs examples/diff_stage.ckt.json examples/diff_stage.ckt.json
```

---

## Repository Layout

```text
cktir/
├── .github/workflows/
│   └── ci.yml                # GitHub Actions CI (ruff + pytest + strict example validation)
├── docs/
│   ├── architecture.md       # Layered architecture & backend plugin direction
│   ├── implementation-blueprint.md  # Authoritative v1.4.1-v2.0 engineering blueprint & benchmark plan
│   ├── improvement-plan.md   # v1.1-v1.4 hardening plan & anti-bloat guardrails
│   ├── long-term-direction.md # Honest v1.5+ gap analysis & v2.0+ milestones
│   ├── roadmap.md            # Long-term 5-track technical roadmap (v0.1 -> v1.0)
│   └── spec-v0.1.md          # Formal cktir/v0.1 IR grammar specification
├── examples/
│   ├── diff_stage.ckt.json       # Differential pair stage module example
│   ├── two_stage_opamp.ckt.json  # Hierarchical two-stage op-amp importing DIFF_STAGE
│   ├── tb_diff_ac.ckt.json       # AC testbench using zero-copy imports
│   └── rc_lowpass.ckt.jsonc      # JSONC RC filter testbench with comments & param expressions
├── schemas/
│   └── cktir-v0.1.schema.json    # Draft 2020-12 JSON Schema for IDE autocomplete & validation
├── src/cktir/
│   ├── model.py              # Core AST data structures
│   ├── parser.py             # Brace-aware lexer, parser, validator & import resolver
│   ├── erc.py                # Static ERC, parameter-scope & match-constraint linter
│   ├── fmt.py                # SPICE-safe engineering-suffix normalizer & JSON formatter
│   ├── backend.py            # BackendPlugin protocol, entry_points discovery & SPICE emitter
│   ├── motifs.py             # Pure-topology analog motif recognizer (diff pair, mirror, tail, cascode)
│   ├── symbols.py            # Standard IEEE/IEC analog SVG symbol library
│   ├── render_svg.py         # Topology-aware analog schematic SVG compiler & layout metrics
│   └── cli.py                # CLI entrypoint (validate / netlist / render / fmt / info)
├── tests/
│   ├── test_cktir_core.py    # Core parser, backend, plugin & CLI tests
│   ├── test_erc_and_fmt.py   # ERC, strict validation, formatter & schema tests
│   ├── test_sim_and_lang.py        # v0.2 expr, JSONC/YAML, .raw parser & sim runner tests
│   ├── test_schematic_compiler.py  # v0.3 motif detection, zero-overlap gate & DC OP overlay tests
│   └── test_ai_infra.py            # v0.4 topological index, 1-WL SVS & guarded edit tests
├── CONTRIBUTING.md
└── pyproject.toml
```

---

## License

Licensed under the [Apache License 2.0](LICENSE).
