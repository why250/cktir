# CktIR

**An open-source, AI-native Circuit Intermediate Representation (IR), simulation/signoff kernel, and pluggable multi-backend EDA toolchain.**

[![Version](https://img.shields.io/badge/version-5.4.1-blue.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Runtime Dependencies](https://img.shields.io/badge/runtime%20deps-0%20(pure%20stdlib)-brightgreen.svg)](pyproject.toml)

> **Design Philosophy:** Manage analog, RF, and mixed-signal circuits like modern software — keep circuit topology coordinate-free in `.ckt.json`, compile clean schematics deterministically from source via [`cktir-flow`](https://github.com/why250/cktir-flow), verify with `ngspice` and formal 1-WL SVS, and plug in any open-source or custom EDA backend with zero vendor lock-in.

> **Live Ecosystem Portal & Demos:** [CktIR Portal](https://why250.github.io/cktir/) · [Live Schematic Demo (`cktir-flow`)](https://why250.github.io/cktir-flow/) · [SKY130 SerDes 12/12 (`cktir-eda`)](https://why250.github.io/cktir-eda/) · [`examples/cross_eda_migration_showcase/`](examples/cross_eda_migration_showcase/README.md) for one-click `Xschem <-> CktIR <-> KiCad <-> LTspice` migration with `1-WL SVS` + live `ngspice` DC/AC Bode parity and `sky130_serdes_5g` Xschem project materialization.

## SPICE Netlist → Drillable Xschem Project (`12/12` SKY130 SerDes)

Convert all **12 real 5 Gb/s SKY130 SerDes blocks** from [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) directly from SPICE into drillable Xschem projects (`.sch`, `.sym`, `xschemrc`, `K`/`S` primitive stubs) with **`12/12` `1-WL SVS` equivalence** (`2,043` flattened devices, `122` `.sch` schematics, `114` `.sym` symbols, up to `32`-module `ldo_hv18` and `962`-device `28`-module `pi_v4_5g`):

- **Zero-Install Interactive Preview:** [SKY130 SerDes 5G (`12/12`) SPICE-to-Xschem Live Showcase](https://why250.github.io/cktir-eda/)
- **Full `12/12` Scoreboard & `4×4` Cross-EDA Matrix:** [`examples/cross_eda_migration_showcase/README.md`](examples/cross_eda_migration_showcase/README.md#2-one-command-sky130-serdes-5g-xschem-materialization-1212-real-blocks)
- **15s Xschem GUI Drill-Down Demo Slot:** Reserved for native Xschem `e`-key hierarchy drill-down recording (`docs/assets/serdes_xschem_drilldown.gif`, attached on Release alongside `serdes_sky130_xschem.zip`).

```bash
pip install "cktir[eda]"
git clone https://github.com/why250/serdes_sky130.git
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py \
  --serdes-repo ./serdes_sky130 -o ./serdes_xschem --zip ./serdes_sky130_xschem.zip
```

---

## Auto-Compiled Schematic Gallery

Every schematic below is compiled deterministically from coordinate-free `.ckt.json` source with **0 device overlaps**, **0 wire-device crossings**, and **0 label collisions**:

### 1. Differential Stage with Live `ngspice` DC Operating-Point Overlay
Compiled from [`examples/diff_stage.ckt.json`](examples/diff_stage.ckt.json) (`cktir sim` + `cktir render --dc-op`):

![DIFF_STAGE Auto-Compiled Analog Schematic](docs/assets/diff_stage_preview.svg)

### 2. StrongARM Dynamic Latch Comparator (45° Cross-Coupled Box IR)
Compiled from [`benchmarks/sar_adc/strongarm_comp.ckt.json`](benchmarks/sar_adc/strongarm_comp.ckt.json) (`score=82.2`, symmetric precharge wings, solid `VON`/`VOP`/`FN`/`FP` routing, `overlaps=0`, `opens=0`, `shorts=0`):

![STRONGARM_COMP Auto-Compiled Schematic](docs/assets/strongarm_comp_preview.svg)

### 3. Hierarchical 8-Bit Differential Monotonic SAR ADC Top-Level
Compiled from [`benchmarks/sar_adc/sar_adc_top.ckt.json`](benchmarks/sar_adc/sar_adc_top.ckt.json) (7 sub-module instances, `score=78.6`, directional signal pins, top/bottom rails, 1-to-1 aligned `D0..D7` bus, `overlaps=0`, `opens=0`, `shorts=0`):

![SAR_ADC_8B_TOP Hierarchical Schematic](docs/assets/sar_adc_top_preview.svg)

---

## Why CktIR?

Digital IC design has Verilog/Chisel + Yosys/OpenROAD, and PCB design has KiCad. Yet **analog and mixed-signal circuit design** still faces three structural bottlenecks:

1. **Vendor Lock-in:** Circuit topology, `(x, y)` schematic coordinates, and foundry/simulator bindings are tightly coupled inside proprietary binary databases.
2. **AI Context Rot:** Raw SPICE netlists lack modularity, indexing, and safe structural editing primitives — causing LLM/Coding Agents to corrupt connectivity or drown in thousands of tokens.
3. **Fragmented Verification:** Moving between open simulators (`ngspice`, `Xyce`), schematic tools (`Xschem`, `KiCad`, `LTspice`), and PDK sizing flows typically requires manual redrawing and fragile glue scripts.

**CktIR** cleanly decouples **circuit essence**, **visual compilation**, and **EDA/PDK backends** inside a modular, stdlib-only Python core with an [11,500-line budget](tests/test_v32_architecture_guardrails.py):

```text
  [1. Source IR Layer]          *.ckt.json / .ckt.jsonc / .ckt.yaml (cktir/v0.2, coordinate-free)
           │
           ├──► [2. Schematic Plugin API v2]   Pure-topology motifs + zero-trust SVG connectivity auditor
           │                                   Optional rendering & Web Viewer via cktir[schematic] (cktir-flow>=0.8.0)
           │
           ├──► [3. Verification & Sizing]     ngspice PVT & Monte Carlo + gm/Id LUT + Radix-2 FFT + 1-WL SVS + @spec
           │
           └──► [4. Pluggable Backends]        Built-in: spice, sky130, kicad, xschem, ltspice, rnl
                                               Custom plugins via Python entry_points ("cktir.backends")
```

---

## Key Capabilities

- **Coordinate-Free Modular IR (`cktir/v0.1` & `cktir/v0.2`)**: Formal Draft 2020-12 JSON Schemas (`schemas/cktir-v0.2.schema.json`), zero-copy cross-file `imports`, bus/array expansion (`C_P<0:7>`, `B_P<0:7>`), brace-aware `{EXPR}` parameter evaluation, static ERC (`--strict`), canonical formatter (`cktir fmt`), and SPICE import with a statement ledger and optional hierarchical decomposition (`cktir import-spice --decompose`).
- **Schematic Plugin Contract & Zero-Trust Auditor (`src/cktir/motifs.py`, `src/cktir/schematic/`)**: Pure-topology motif recognition (`diff_pair`, `current_mirror`, `cascode`, `tail_source`, `cross_coupled_pair`, `transmission_gate`, `resistor_ladder`), `API_VERSION = 2` entry-point discovery (`cktir.schematic_compilers`), and host-side zero-trust SVG connectivity auditing (`audit_svg_connectivity`). Automatic schematic placement, routing, SVG rendering, and the local Web Workbench are provided by the optional [`cktir-flow`](https://github.com/why250/cktir-flow) plugin (`pip install "cktir[schematic]"`).
- **Open-PDK `gm/Id` LUT, Parallel PVT Pool & Monte Carlo Yield (`src/cktir/gmid.py`, `sim.py`, `sdk.py`)**: Live `ngspice` BSIM4 DC sweep LUT characterization (`cktir char-pdk`), 2D log-linear interpolation, declarative PDK `LoweringRule` presets (`sky130`, `ihp_sg13g2`, `gf180mcu`), multi-process PVT corner pool (`cktir sim-batch`), and seeded parallel Monte Carlo yield analysis (`cktir mc` / `cktir_monte_carlo`) with Gaussian `ParamSpread` and `MetricStats` (`mean`, `std`, `p05`, `p50`, `p95`).
- **Dual-Track Contracts, D4 Zero-Jog Alignment & EDA Roundtrip SVS (`src/cktir/sdk.py`, `backends_eda.py`)**: Content-hashed `FrozenRunSnapshot` (`schemas/frozen-run-snapshot-v0.2.schema.json`) separating `process_exact` signoff from `functional_equiv` (`NON_SIGNOFF` watermark), dihedral D4 orientation solver, native **KiCad**, **Xschem**, **LTspice**, and **RNL** materializers, plus automated roundtrip SVS equivalence verification and `cktir plugin-check`.
- **Pure-Stdlib Radix-2 FFT, SerDes Metrics & Mixed-Signal `@spec` Gates (`src/cktir/measure.py`, `measure_serdes.py`)**: Zero-dependency Cooley-Tukey `radix2_fft()`, clock-edge linear-interpolation sampling (`sample_at_clock_edges()`), `rect`/`hann`/`blackman_harris` windowing, `ENOB` / `SNDR` / `SFDR` / `SNR` / `THD` extraction via `cktir measure-adc`, plus NRZ eye, PLL lock window, and non-uniform tone extraction via `cktir measure-serdes`.
- **AI-Native Workbench, Closed-Loop Optimizer & Zero-Dependency MCP Server (`src/cktir/workbench.py`, `mcp_server.py`)**: Three-tier anti-bloat context isolation (`index` → `source` → cold-path `materialization`), optimistic-locked `transact_edits`, `@match`-synchronized sizing (`cktir_size_loop`), closed-loop multi-iteration spec optimization (`optimize_specs` / `cktir_optimize_specs`), 22-tool JSON-RPC stdio MCP server (`cktir mcp`), and optional interactive Web Viewer (`cktir serve` via `cktir[schematic]`).

---

## Dual-Pillar Open-Source Benchmarks

The [benchmark corpus](benchmarks/) includes the two internal suites below. `cktir bench --suite all` runs 22 internal designs and [15 external PDK cases](benchmarks/external_pdk/manifest.json). Six external cases cover SKY130 SAR12 components. The [full top drawing probe](docs/archive/sar12-verification-and-interface-plan.md#independent-top-drawing-probe) and live FFT measurements are separate checks. The opt-in [external RF suite](benchmarks/external_rf/sources.json) adds 10 SG13G2 and 12 SKY130 SerDes tasks.

**Reading the current reports.** Only measured pages count toward the schematic hard-gate rate. When all pages are skipped, the rate is `null` in JSON and N/A in Markdown. A task with `pex_status=verified` passed the [PEX interface checks](docs/archive/pex-serdes-verification-plan.md#pex-interface-inventory). Electrical performance still requires a simulation with a driven testbench.

| Benchmark Pillar | Location | Scope | Verification Gate |
|---|---|---|---|
| **Pillar 1: Analog Standard IP** | [`benchmarks/analog_ip/`](benchmarks/analog_ip/) | 12 classic cells (`MOS_GMID_CHAR`, 5T OTA, 2-stage & 3-stage Miller OTA, Folded Cascode, RRIO, Fully-Diff CMFB, Beta-Multiplier, Bandgap, High-PSRR LDO, StrongARM, Bootstrap Switch) | 12/12 ERC clean, 12/12 SVG Hard Gates passing, KiCad/Xschem/LTspice companion-netlist SVS |
| **Pillar 2: 8-Bit Differential Monotonic SAR ADC** | [`benchmarks/sar_adc/`](benchmarks/sar_adc/) | 10 hierarchical modules plus a testbench (`SAR_ADC_8B_TB` → `SAR_ADC_8B_TOP`, `<0:7>` CDAC bus array, bootstrapped switches, StrongARM comparator, async SAR logic, clock & bias generators) | 10/10 structural checks. Separate `ngspice` tests cover a 16-point generic transistor simulation and a 256-point behavioral FFT. |

---

## Quickstart

Requires Python **3.11+** (optional: `ngspice` for live simulation and LUT characterization).

```bash
# Install the zero-dependency core (IR, ERC, SPICE/EDA backends, SVS, ngspice, MCP)
pip install cktir

# Or include automatic schematic rendering & Web Workbench (cktir-flow>=0.8.0)
pip install "cktir[schematic]"
```

For contributor / editable development from source:

```bash
git clone https://github.com/why250/cktir.git
cd cktir
pip install -e ".[dev]"
pip install -e ".[schematic,dev]"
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

# 4. Run progressive simulation, parallel PVT/Monte Carlo sweeps, or open-PDK gm/Id characterization
cktir sim --mode full examples/rc_lowpass.ckt.jsonc
cktir mc examples/tb_diff_ac.ckt.json --samples 16 --seed 42
cktir char-pdk --pdk gf180mcu --l-grid 280n,500n

# 5. Verify 1-WL SVS, run benchmarks (core-only or with cktir-flow), and render SVGs
cktir svs examples/diff_stage.ckt.json examples/diff_stage.ckt.json
cktir bench --suite all --skip-render
cktir render benchmarks/sar_adc/strongarm_comp.ckt.json -o strongarm.svg   # requires cktir[schematic]
cktir plugin-check xschem examples/diff_stage.ckt.json

# 6. Seed, audit, summarize, or strip optional circuit semantics (cktir-semantics/v0.1)
cktir semantics seed examples/diff_stage.ckt.json -o diff_stage.sem.ckt.json
cktir semantics audit diff_stage.sem.ckt.json
cktir semantics summary diff_stage.sem.ckt.json

# 7. Start the zero-dependency MCP server or local Web Workbench (requires cktir[schematic])
cktir mcp
cktir serve examples/diff_stage.ckt.json
```

Run the lint and test suite:

```bash
ruff check src tests
PYTHONPATH=src pytest -q
```

### AI Agent / MCP Quickstart

Connect CktIR's zero-dependency 23-tool MCP server (`cktir mcp`) to **Claude Desktop**, **Cursor**, or **Gemini CLI**:

```json
{
  "mcpServers": {
    "cktir": {
      "command": "cktir",
      "args": ["mcp"]
    }
  }
}
```

See the runnable [5-Minute 5T OTA MCP Walkthrough](examples/mcp_5t_ota_walkthrough/README.md) (`python examples/mcp_5t_ota_walkthrough/run_walkthrough.py`) for a complete JSON-RPC session covering Tier-1 indexing, `gm/Id` sizing, `ngspice` verification, and optional `cktir-flow` SVG rendering.

---

## Roadmap Status

On `main` (`Unreleased`), the completed **[Zero-Hash Semantic Source & Compile-Time Graph Verification Plan](docs/archive/semantic-v02-zero-hash-graph-verification-plan.md)** (`PR #122`–`#124` in `why250/cktir`, paired with `PR #124` in `why250/cktir-flow`) codified CktIR's [three-layer lossless schematic ↔ text architecture and compiler paradigm](docs/architecture.md#11-three-layer-lossless-schematic-text-decomposition), unifying the IR ontology (`constraints.match` + zero-hash `semantics` with `<start:end>` bus slices), lowering compact `v0.2` surface syntax into a canonical `Mapping`-based Semantic HIR, running two-tier universal signal-graph verification (`G_sig`) in `cktir validate`, synchronizing `semantics` under `rename-net`, and projecting 3-tier progressive context in `cktir index` (`--view summary` / `--view semantic`).

On `main` (`Unreleased`), the **[Semantic CktIR Layer & End-to-End Flow Pipeline Plan](docs/archive/semantic-ir-to-flow-pipeline-plan.md)** (`PR #119`–`#120` in `why250/cktir`, paired with `PR #122`–`#123` in `why250/cktir-flow`) established the end-to-end architecture `SPICE <-> cktir (electrical baseline + optional semantic layer) -> plan.json (layout intent) -> schematic`, adding optional `cktir-semantics/v0.1` annotations (`Module.semantics`, local `topo_hash` stale detection, lossless SPICE fallback, `cktir semantics {seed,audit,summary,strip}`, and the `cktir_semantics` MCP tool) with anchor-free seeding into `cktir-flow --use-cktir-semantics`.

The active **[`sky130_serdes_5g` (12/12) SPICE-to-Xschem Showcase & Community Launch Plan (`v5.4.1 → v5.5.0`)](docs/archive/serdes-xschem-community-launch-plan.md)** packages all 12 real `why250/serdes_sky130` Xschem projects (`1,993` devices, up to 32-level hierarchy) with a deterministic `--zip` bundle & scoreboard (`L1`), adds a zero-install GitHub Pages `12/12` showcase page (`L2`), cross-links `why250/serdes_sky130` (`L3`), and coordinates the three-repo PyPI release & Show HN / `r/chipdesign` / Zhihu launch (`L4`).

Version `5.4.1` completed the **[`sky130_serdes_5g` Full 4-EDA Bidirectional Migration Showcase Plan (`v5.4.0 → v5.4.1` / `cktir-eda v0.4.0` / `cktir-flow v0.10.2`)](docs/archive/serdes-sky130-cross-eda-migration-plan.md)** (`M1–M3`), adding lossless `K`/`S`/`B` primitive roundtrip support in KiCad & LTspice, upgrading the Cross-EDA showcase to `sky130_serdes_5g` with CTLE + Bridged T-Coil AC peaking Bode parity, and upgrading the live [`cktir-flow`](https://why250.github.io/cktir-flow/cross_eda_migration.html) Pages showcase card.

Version `5.4.0` completed the **[Cross-EDA One-Click Migration Showcase & Live Pages Demo Plan (`v5.3.0 → v5.4.0`)](docs/archive/cross-eda-migration-showcase-plan.md)** (`S1–S3`), upgrading `interop_matrix.py` to prefer native `FrontendPlugin` re-import, adding the runnable `examples/cross_eda_migration_showcase/` walkthrough and `sky130_serdes_5g` Xschem materialization script, and adding the 4th live showcase card on [`cktir-flow`](https://why250.github.io/cktir-flow/).

Version `5.3.0` completed the **[CI Recovery, Geometry Handoff Contract & Evidence Completeness Plan (`v5.2.0 → v5.3.0`)](docs/archive/ci-geometry-evidence-plan.md)** (`R1–R2`), splitting zero-dependency core vs. plugin CI/nightly jobs, making `CKTIR_REQUIRE_FLOW_BRIDGES=1` fail instead of skipping on missing `cktir-eda`, adding clean exit-2 errors and explicit `SKIP` matrix rows in `cktir plugin-check`, and enforcing the versioned `ModuleGeometryPlan` / `PlacedSymbolPlan` contract (`validate_geometry_plan`) in `cktir materialize --layout-compiler flow|auto`.

Version `5.2.0` completed the **[Interoperability Evidence Plan (`v5.1.0 → v5.2.0`)](docs/archive/interop-evidence-plan.md)** (`E1–E2`), enforcing complete, finite DC operating-point coverage (`empty_dc` / `missing_node` / `nonfinite` / `mismatch` / `match`), exposing `FidelityReport.l2_reason` via opt-in `to_dict(include_evidence=True)` (keeping default `to_dict()` keys unchanged; direct `dataclasses.asdict()` includes `l2_reason`), and updating `format_matrix_markdown` with a `DC` column showing inline reasons (`not_requested`, `topology_failed`, `no_reimport`, `not_testbench`, `ngspice_unavailable`, `simulation_failed`, or DC comparator verdicts) and noting that `L3` checks project artifacts and can coexist with skipped DC.

Version `5.1.0` completed the **[Universal Circuit Language & Bidirectional EDA Interoperability Plan (`v5.0.0 → v5.1.0`)](docs/archive/universal-circuit-language-plan.md)**, adding a symmetric `cktir.frontends` plugin protocol (`U1`), an automated `L1/L2/L3` interoperability fidelity matrix (`U2`), and lossless namespaced `extensions` + declarative `TargetProfile` bindings (`U3`), paired with [`cktir-eda`](https://github.com/why250/cktir-eda).

Version `5.0.0` completed **E3** of the **[EDA Backends Routing Unification & Plugin Split Plan (`v4.5.0 – v5.0.0`)](docs/archive/eda-backends-routing-unification-and-plugin-plan.md)**, extracting `xschem`, `kicad`, and `ltspice` into the optional **`cktir-eda`** (`pip install "cktir[eda]"`) plugin package while retaining `spice`, `sky130`, `rnl`, `ngspice`, `gm/Id`, `1-WL SVS`, and `cktir mcp` in the zero-dependency core.

Version `4.4.0` completed the **[CLI Modularization & Core Slimming Plan (`v4.4.0`)](docs/archive/cli-modularization-and-core-slimming-plan.md)**, splitting `cli.py` into `src/cktir/cli/`, extracting `measure_extended.py` and `import_spice_lex.py`, tightening the per-module guardrail to `<= 600` LOC, and codifying the `v5.0` plugin extraction trigger.

Version `4.3.2` completed the **[PyPI Release, Packaging & Docs Hygiene Plan (`v4.3.2`)](docs/archive/pypi-release-and-metadata-hygiene-plan.md)** unblocks public `pip install cktir` / `pip install "cktir[schematic]"` distribution, cleans packaging/README/CHANGELOG metadata, archives completed historical plans, and enforces markdown link integrity in CI.

Version `4.3.0–4.3.1` completed the **[v4.3 SerDes PEX Simulation, PLL Windows & RF Regression Plan](docs/archive/serdes-pex-and-pll-validation-plan.md)**, carrying separate schematic and extracted block names (`--pex-source-subckt`), passing `--start`/`--stop` observation windows to `measure_pll_lock`, gating `external_rf` regressions by task name in CI, preserving `X`-subckt 2-terminal modeled passive calls, and adding `benchmarks/external_rf/run_sky130_lf.py`.

Version `4.2.0` completed the [PEX and SerDes verification plan](docs/archive/pex-serdes-verification-plan.md) following the [SKY130 SerDes integration](docs/archive/serdes-sky130-benchmark-and-metrics-plan.md). It checks ordered terminals, reads transient records for all three measurement modes, requires eye-window coverage, and counts only measured pages in schematic pass rates (`cktir/bench_report/v2`).

The completed **[v4 Schematic Handoff & Core Slimming Plan](docs/archive/v4-schematic-handoff-and-core-slimming-plan.md)** (`v3.8.0 → v4.0.1`) decoupled automatic schematic rendering and the Web Workbench into [`cktir-flow`](https://github.com/why250/cktir-flow) (`v0.8.0+`, `pip install "cktir[schematic]"`), promoted `cktir.schematic.api.API_VERSION = 2`, and slimmed `src/cktir/` under an `11,500`-LOC zero-dependency budget.

Earlier completed plans include the [SAR12 verification and differential interface plan](docs/archive/sar12-verification-and-interface-plan.md), [SAR12 benchmark integration](docs/archive/sar-adc-12bit-benchmark-plan.md), the [v3.1–v3.3 roadmap](docs/archive/roadmap-v3.1-v3.3.md), the [Development Roadmap (`v2.4 → v3.0`)](docs/archive/roadmap-v2.4-v3.0.md), the [Schematic Compiler & External Plugin Plan (`v2.6.1 → v2.7.0`)](docs/archive/schematic-rendering-and-plugin-plan.md), the [Hardening Plan (`v2.4.1 → v2.4.5`)](docs/archive/hardening-improvement-plan.md), and the [v2.0.0 Release Notes](docs/releases/v2.0.0.md) (historical plans are archived under [`docs/archive/`](docs/archive/)).

### Completed Milestones (`v0.1 – v4.3.1`)
- **v0.1 – v1.4.1**: Coordinate-free IR, static ERC, `ngspice` runner & `.raw` parser, topology-aware SVG compiler, 1-WL SVS, KiCad/LTspice/RNL backends, optimistic-locked `transact_edits`, 4-state `@spec` verdicts, lossless SPICE import ledger, `WorkbenchKernel`, MCP server, and Web Viewer.
- **v1.5 – v2.0**: Box IR + P1–P7 orthogonal A\* compiler, 45° cross-coupled primitive, 8-dim Hard Gates, live BSIM4 `gm/Id` LUT + parallel PVT pool, `cktir/v0.2` dual-track `FrozenRunSnapshot`, D4 zero-jog alignment, `XschemBackend`, pure-stdlib Radix-2 FFT, 1,000-device flat SPICE decomposition, and Pillar 1 + Pillar 2 benchmarks.
- **v2.1 – v2.6**: Live `ngspice` SAR ADC FFT signoff, `GF180MCU` open-PDK preset, formal Draft 2020-12 JSON Schemas, seeded parallel Monte Carlo & closed-loop `optimize_specs`, `GmidLut` v2, pluggable `SimRunner` (`ngspice`/`Xyce`), `cktir migrate` (`v0.1 → v0.2`), `cktir[vlsir]` bridge, layout constraint export (`align`/`klayout`/`netgen`), and post-layout PEX delta loop.
- **v3.0 – v4.0.1**: Corner/yield-aware Pareto sizing, `cktir bench` & Merkle-hashed `cktir catalog`, external PDK/RF/SAR12 benchmarks, full schematic rendering & Web Workbench handoff to [`cktir-flow`](https://github.com/why250/cktir-flow) (`API_VERSION = 2`, `cktir[schematic]`), and core slimming under `11,500` LOC.
- **v4.1.0 – v4.3.1**: `K`/`S`/`B` SPICE primitives, `sky130_serdes_5g` benchmark & pure-stdlib `measure_serdes.py`, strict PEX `.subckt` interface validation & `pex_source_subckt` simulation binding, `bench_report/v2`, PLL lock observation windows, named `external_rf` CI regression gate, and `X`-subckt 2-terminal modeled passive preservation + `run_sky130_lf.py`.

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
│   ├── improvement-plan-template.md  # Codified authoring standard & template for PR plans
│   ├── serdes-xschem-community-launch-plan.md  # Active 12/12 serdes_sky130 Xschem showcase & launch plan
│   ├── spec-v0.2.md              # Formal v0.2 IR grammar, SimRunner & VLSIR specification
│   ├── spec-v0.1.md              # Legacy v0.1 IR grammar specification
│   ├── releases/v2.0.0.md        # v2.0.0 public release notes
│   ├── assets/                   # Auto-compiled SVG schematic previews
│   └── archive/                  # Completed historical roadmaps & engineering plans
├── examples/                     # Starter modules & testbenches (.ckt.json / .ckt.jsonc)
├── schemas/                      # Draft 2020-12 JSON Schemas (v0.1 & v0.2)
├── src/cktir/                    # Zero-dependency stdlib core
│   ├── model.py / parser.py / erc.py / fmt.py / expr.py / index.py / migrate.py
│   ├── motifs.py / schematic/    # Topology motifs, API v2 plugin contract & SVG connectivity auditor
│   ├── backend.py / backends_eda.py / sdk.py / import_spice.py / svs.py / interop_vlsir.py
│   ├── sim.py / raw_parser.py / measure.py / gmid.py / layout_constraints.py
│   ├── refactor.py / workbench.py / mcp_server.py / cli/
├── tests/                        # Unit, live ngspice & roundtrip SVS tests
├── CHANGELOG.md
├── CONTRIBUTING.md
└── pyproject.toml
```

---

## License

Licensed under the [Apache License 2.0](LICENSE).
