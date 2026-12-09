# CktIR

**An open-source, AI-native Circuit Intermediate Representation (IR), topology-aware schematic compiler, and pluggable multi-backend EDA toolchain.**

[![Version](https://img.shields.io/badge/version-2.0.0-blue.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Runtime Dependencies](https://img.shields.io/badge/runtime%20deps-0%20(pure%20stdlib)-brightgreen.svg)](pyproject.toml)

> **Design Philosophy:** Manage analog, RF, and mixed-signal circuits like modern software — keep circuit topology coordinate-free in `.ckt.json`, compile clean schematics deterministically from source, verify with `ngspice` and formal 1-WL SVS, and plug in any open-source or custom EDA backend with zero vendor lock-in.

---

## Auto-Compiled Schematic Gallery

Every schematic below is compiled deterministically from coordinate-free `.ckt.json` source with **0 device overlaps**, **0 wire-device crossings**, and **0 label collisions**:

### 1. Differential Stage with Live `ngspice` DC Operating-Point Overlay
Compiled from [`examples/diff_stage.ckt.json`](examples/diff_stage.ckt.json) (`cktir sim` + `cktir render --dc-op`):

![DIFF_STAGE Auto-Compiled Analog Schematic](docs/assets/diff_stage_preview.svg)

### 2. StrongARM Dynamic Latch Comparator (45° Cross-Coupled Box IR)
Compiled from [`benchmarks/sar_adc/strongarm_comp.ckt.json`](benchmarks/sar_adc/strongarm_comp.ckt.json) (`score=96.2`, `overlaps=0`):

![STRONGARM_COMP Auto-Compiled Schematic](docs/assets/strongarm_comp_preview.svg)

### 3. Hierarchical 8-Bit Differential Monotonic SAR ADC Top-Level
Compiled from [`benchmarks/sar_adc/sar_adc_top.ckt.json`](benchmarks/sar_adc/sar_adc_top.ckt.json) (7 sub-module instances, multi-column dynamic block placement):

![SAR_ADC_8B_TOP Hierarchical Schematic](docs/assets/sar_adc_top_preview.svg)

---

## Why CktIR?

Digital IC design has Verilog/Chisel + Yosys/OpenROAD, and PCB design has KiCad. Yet **analog and mixed-signal circuit design** still faces three structural bottlenecks:

1. **Vendor Lock-in:** Circuit topology, `(x, y)` schematic coordinates, and foundry/simulator bindings are tightly coupled inside proprietary binary databases.
2. **AI Context Rot:** Raw SPICE netlists lack modularity, indexing, and safe structural editing primitives — causing LLM/Coding Agents to corrupt connectivity or drown in thousands of tokens.
3. **Fragmented Verification:** Moving between open simulators (`ngspice`, `Xyce`), schematic tools (`Xschem`, `KiCad`, `LTspice`), and PDK sizing flows typically requires manual redrawing and fragile glue scripts.

**CktIR** cleanly decouples **circuit essence**, **visual compilation**, and **EDA/PDK backends** inside a lean **~9.7k LOC** pure-Python stdlib core:

```text
  [1. Source IR Layer]          *.ckt.json / .ckt.jsonc / .ckt.yaml (cktir/v0.2, coordinate-free)
           │
           ├──► [2. Box IR & P1–P7 Compiler]   Motifs + 2D Slot Placement + State-Aware A* ──► SVG / Web Viewer
           │
           ├──► [3. Verification & Sizing]     ngspice PVT Pool + gm/Id LUT + Radix-2 FFT + 1-WL SVS + @spec
           │
           └──► [4. Pluggable Backends]        Built-in: spice, sky130, kicad, xschem, ltspice, rnl
                                               Custom plugins via Python entry_points ("cktir.backends")
```

---

## Key Capabilities (`v2.0.0`)

- **Coordinate-Free Modular IR (`cktir/v0.1` & `cktir/v0.2`)**: Zero-copy cross-file `imports`, bus/array expansion (`C_P<0:7>`, `B_P<0:7>`), brace-aware `{EXPR}` parameter evaluation, static ERC (`--strict`), canonical formatter (`cktir fmt`), and lossless SPICE import (`cktir import-spice`) with thousand-device flat-netlist hierarchical decomposition (`decompose_flat_spice_module()`).
- **Box IR & P1–P7 Schematic Compiler (`src/cktir/motifs.py`, `render_svg.py`)**: Pure-topology motif recognition (`diff_pair`, `current_mirror`, `cascode`, `tail_source`, `cross_coupled_pair`, `transmission_gate`, `resistor_ladder`), pluggable `PlacementSolver` protocol, 45° cross-coupled Box primitive, state-aware orthogonal A\* routing `(gx, gy, dir)`, and 8-dimensional Hard Gates.
- **Open-PDK `gm/Id` LUT & Parallel PVT Pool (`src/cktir/gmid.py`, `sim.py`, `sdk.py`)**: Live `ngspice` BSIM4 DC sweep LUT characterization (`cktir char-pdk`), 2D log-linear interpolation, declarative PDK `LoweringRule` engine (`sky130`, `ihp_sg13g2`), and multi-process PVT corner pool (`cktir sim-batch`) with hang watchdog and convergence controls.
- **Dual-Track Contracts, D4 Zero-Jog Alignment & EDA Roundtrip SVS (`src/cktir/sdk.py`, `backends_eda.py`)**: Content-hashed `FrozenRunSnapshot` separating `process_exact` signoff from `functional_equiv` (`NON_SIGNOFF` watermark), dihedral D4 orientation solver, native **KiCad**, **Xschem**, **LTspice**, and **RNL** materializers, plus automated roundtrip SVS equivalence verification and `cktir plugin-check`.
- **Pure-Stdlib Radix-2 FFT & Mixed-Signal `@spec` Gates (`src/cktir/measure.py`)**: Zero-dependency Cooley-Tukey `radix2_fft()`, clock-edge linear-interpolation sampling (`sample_at_clock_edges()`), `rect`/`hann`/`blackman_harris` windowing, and `ENOB` / `SNDR` / `SFDR` / `SNR` / `THD` extraction wired directly into 4-state `@spec` verdicts.
- **AI-Native Workbench & Zero-Dependency MCP Server (`src/cktir/workbench.py`, `mcp_server.py`)**: Three-tier anti-bloat context isolation (`index` → `source` → cold-path `materialization`), optimistic-locked `transact_edits`, `@match`-synchronized sizing (`cktir_size_loop`), and full JSON-RPC stdio MCP server (`cktir mcp`) + local interactive Web Viewer (`cktir serve`).

---

## Dual-Pillar Open-Source Benchmarks

CktIR ships with two end-to-end verification benchmark suites under [`benchmarks/`](benchmarks/):

| Benchmark Pillar | Location | Scope | Verification Gate |
|---|---|---|---|
| **Pillar 1: Analog Standard IP** | [`benchmarks/analog_ip/`](benchmarks/analog_ip/) | 12 classic cells (`MOS_GMID_CHAR`, 5T OTA, 2-stage & 3-stage Miller OTA, Folded Cascode, RRIO, Fully-Diff CMFB, Beta-Multiplier, Bandgap, High-PSRR LDO, StrongARM, Bootstrap Switch) | 12/12 ERC clean, 12/12 SVG Hard Gates passing, KiCad/Xschem/LTspice roundtrip SVS |
| **Pillar 2: 8-Bit Differential Monotonic SAR ADC** | [`benchmarks/sar_adc/`](benchmarks/sar_adc/) | 10 hierarchical modules (`SAR_ADC_8B_TB` → `SAR_ADC_8B_TOP`, `<0:7>` CDAC bus array, bootstrapped switches, StrongARM comparator, async SAR logic, clock & bias generators) | 10/10 ERC clean, 10/10 SVG Hard Gates passing, bus expansion + dynamic `@spec` FFT gates |

---

## Quickstart

Requires Python **3.11+** (optional: `ngspice` for live simulation and LUT characterization).

```bash
git clone https://github.com/why250/cktir.git
cd cktir
pip install -e ".[dev]"
```

Run the core workflows from the CLI:

```bash
# 1. Inspect version and registered backends (spice, sky130, kicad, xschem, ltspice, rnl)
cktir info

# 2. Validate modules & testbenches with strict static ERC
cktir validate --strict examples/tb_diff_ac.ckt.json
cktir validate --strict benchmarks/sar_adc/sar_adc_top.ckt.json

# 3. Compile to hierarchical SPICE or materialize native KiCad / Xschem / LTspice schematics
cktir netlist examples/tb_diff_ac.ckt.json
cktir materialize --backend xschem benchmarks/sar_adc/strongarm_comp.ckt.json -o out_xschem

# 4. Run progressive simulation, parallel PVT sweeps, or open-PDK gm/Id characterization
cktir sim --mode full examples/rc_lowpass.ckt.jsonc
cktir char-pdk --pdk sky130 --l-grid 180n 360n 500n

# 5. Render schematic SVGs, verify 1-WL SVS, and run backend plugin compliance checks
cktir render benchmarks/sar_adc/strongarm_comp.ckt.json -o strongarm.svg
cktir svs examples/diff_stage.ckt.json examples/diff_stage.ckt.json
cktir plugin-check xschem examples/diff_stage.ckt.json

# 6. Start the zero-dependency MCP server or local Web Workbench
cktir mcp
cktir serve examples/diff_stage.ckt.json
```

Run the full test suite (127 tests):

```bash
ruff check src tests
PYTHONPATH=src pytest -q
```

---

## Roadmap Status

See the authoritative [Implementation Blueprint & Benchmark Plan (`v1.4.1 → v2.0`)](docs/implementation-blueprint.md) and full [v2.0.0 Release Notes](docs/releases/v2.0.0.md) (historical plans are archived under [`docs/archive/`](docs/archive/)).

- **v0.1 – v1.0 (Completed)**: Coordinate-free IR, static ERC, `ngspice` runner & `.raw` parser, topology-aware SVG compiler, 1-WL SVS, KiCad/LTspice materializers, `WorkbenchKernel`, zero-dependency MCP server, local Web Viewer, and `gm/Id` + SOA audit.
- **v1.1 – v1.4.1 (Completed)**: Optimistic-locked `transact_edits`, 4-state `@spec` verdicts, lossless SPICE statement ledger, cold-path `RNLBackend`, and single-source-of-truth doc convergence.
- **v1.5 (Completed)**: Box IR + P1–P7 orthogonal A\* compiler, 45° cross-coupled primitive, 8-dim Hard Gates, and Pillar 1 (12 Analog IP benchmarks).
- **v1.6 (Completed)**: Live `ngspice` BSIM4 `gm/Id` LUT extraction + 2D interpolation, parallel PVT corner pool, `LoweringRule` + `ihp_sg13g2` manifest, and CLI/MCP parity.
- **v1.7 (Completed)**: `cktir/v0.2`, dual-track `FrozenRunSnapshot` (`process_exact` / `functional_equiv`), D4 zero-jog alignment, `XschemBackend`, KiCad/Xschem/LTspice roundtrip SVS, and `cktir plugin-check`.
- **v2.0 (Completed)**: Pure-stdlib Radix-2 FFT + clock-edge sampling + ADC dynamic metrics, 1,000-device flat SPICE decomposition (SVS-verified), Pillar 2 hierarchical 8-bit SAR ADC benchmark, and `cktir_measure_adc` / `cktir_size_loop` MCP tools.
- **v2.1+ (Next)**: Full open-PDK (`sky130`/`gf180mcu`/`ihp_sg13g2`) CI model-pack signoff runs, full transistor-level SAR ADC transient FFT signoff testbench, and optional external MILP placement solver plugin.

---

## Repository Layout

```text
cktir/
├── benchmarks/
│   ├── README.md                 # Dual-pillar benchmark overview
│   ├── analog_ip/                # Pillar 1: 12 classic analog IP cells (00..11)
│   └── sar_adc/                  # Pillar 2: 10-module hierarchical 8-bit SAR ADC + TB
├── docs/
│   ├── architecture.md           # Layered architecture & backend plugin direction
│   ├── implementation-blueprint.md  # Authoritative v1.4.1-v2.0 blueprint & benchmark plan
│   ├── releases/v2.0.0.md        # v2.0.0 public release notes
│   ├── assets/                   # Auto-compiled SVG schematic previews
│   ├── archive/                  # Historical v0.1-v1.5 roadmap & gap-assessment docs
│   └── spec-v0.1.md              # Formal IR grammar specification
├── examples/                     # Starter modules & testbenches (.ckt.json / .ckt.jsonc)
├── schemas/                      # Draft 2020-12 JSON Schema
├── src/cktir/                    # Zero-dependency stdlib core (~9.7k LOC)
│   ├── model.py / parser.py / erc.py / fmt.py / expr.py / index.py
│   ├── motifs.py / symbols.py / render_svg.py / web_viewer.py
│   ├── backend.py / backends_eda.py / sdk.py / import_spice.py / svs.py
│   ├── sim.py / raw_parser.py / measure.py / gmid.py
│   ├── refactor.py / workbench.py / mcp_server.py / cli.py
├── tests/                        # 127 automated unit, live ngspice & roundtrip SVS tests
├── CHANGELOG.md
├── CONTRIBUTING.md
└── pyproject.toml
```

---

## License

Licensed under the [Apache License 2.0](LICENSE).
