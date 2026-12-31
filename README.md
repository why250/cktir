# CktIR

**An open-source, AI-native Circuit Intermediate Representation (IR), simulation/signoff kernel, and pluggable multi-backend EDA toolchain.**

[![Version](https://img.shields.io/badge/version-6.0.0-blue.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Runtime Dependencies](https://img.shields.io/badge/runtime%20deps-0%20(pure%20stdlib)-brightgreen.svg)](pyproject.toml)

> **Ultimate Tri-Repo Mission:** Just as Lean can formally verify a proof that humans cannot read, LLMs can synthesize SPICE netlists that pass simulation yet cannot be audited or signed off by analog engineers. Given **pure netlist input only** (LLM-generated or open-source), the CktIR three-repo ecosystem (`cktir` + `cktir-flow` + `cktir-eda`) turns raw netlists into **real native EDA projects** that human engineers can read, hierarchically drill down, and independently verify against core business specs. See [`docs/architecture.md`](docs/architecture.md#tri-repository-ultimate-mission-the-lean-proof-gap) and [`cktir-eda/docs/ACCEPTANCE_STANDARD.md`](https://github.com/why250/cktir-eda/blob/main/docs/ACCEPTANCE_STANDARD.md).

> **Design Philosophy:** Manage analog, RF, and mixed-signal circuits like modern software — keep circuit topology and semantics coordinate-free in `.ckt.json`, compile clean schematics deterministically from source via [`cktir-flow`](https://github.com/why250/cktir-flow), verify with `ngspice` and formal 1-WL SVS, and plug in native EDA bridges via [`cktir-eda`](https://github.com/why250/cktir-eda) with zero vendor lock-in.

> **Foundational Charter (Start Here):** Analog/RF schematics—not flat netlists—are the primary engineering artifact. Read the position paper on **gauge-invariant schematic textualization** (`I(S) = E (+) M (+) T (+) G_gauge`, Scheme A decoupling, and PR semantic/visual diff contracts): [`docs/papers/gauge-invariant-analog-schematic-textualization.md`](docs/papers/gauge-invariant-analog-schematic-textualization.md) · [`docs/architecture.md`](docs/architecture.md).

> **Live Ecosystem Portal & Demos:** [CktIR Portal](https://why250.github.io/cktir/) · [Live Schematic Demo (`cktir-flow`)](https://why250.github.io/cktir-flow/) · [SKY130 SerDes 12/12 (`cktir-eda`)](https://why250.github.io/cktir-eda/) · [`examples/cross_eda_migration_showcase/`](examples/cross_eda_migration_showcase/README.md)

## Three-Repository Ecosystem

| Repository | Subspace / Role | Core Responsibility | Install |
|---|---|---|---|
| **[`why250/cktir`](https://github.com/why250/cktir)** *(this repo)* | $\mathcal{E} \oplus \mathcal{M}$ · Language Kernel & Contracts | Coordinate-free Circuit IR (`cktir/v0.2`), zero-hash `semantics` & `G_sig` verification, `1-WL SVS`, `ngspice`/`Xyce` `@spec` signoff kernel, MCP server (`11` core / `22` full), and `API_VERSION = 2` plugin protocols (zero runtime deps; built-in `spice`, `sky130`, `rnl`) | `pip install cktir` |
| **[`why250/cktir-flow`](https://github.com/why250/cktir-flow)** | $\mathcal{T} \to \mathcal{G}_{\text{gauge}}$ · Schematic Compiler | Pure-Python $\Lambda = 10\mathbb{Z}^2$ single-kernel schematic compiler (`auto_sketch`, `*.sketch.json` / `*.geom.json`), stateful MCP & `--llm` synthesis, Union-Find SVS referee, `ModuleGeometryPlan v2` handoff, and offline Web Viewer | `pip install "cktir[schematic]"` |
| **[`why250/cktir-eda`](https://github.com/why250/cktir-eda)** | Ring-3 · Native EDA & Interchange Bridges | Bidirectional `Xschem`, `KiCad`, and `LTspice` frontends/backends, `VLSIR` & physical `layout_constraints`, plus `flow-rnl` / `flow-canvas` / `eda_source_v3` geometry exporters | `pip install "cktir[eda]"` |

---

### Strategic Positioning & Focus

> **Canonical Policy:** See [`docs/architecture.md#strategic-positioning-differentiation-and-anti-wheel-reinvention`](docs/architecture.md#strategic-positioning-differentiation-and-anti-wheel-reinvention) for the ecosystem niche map, non-goals, and North Star KPIs.
>
> - **Primary investment (~90% combined):** `why250/cktir` (Semantic-first IR, static analog ERC & deterministic electrical Verifier) and `why250/cktir-eda` (real-world reverse de-gauging, cross-PDK migration & multi-backend bridges).
> - **Maintenance mode (<=10%, post-M18):** `why250/cktir-flow` remains our Apache-2.0, pure-Python headless baseline layout kernel for CI and EDA coordinate handoff—interoperating with rather than competing against interactive canvas editors such as `analog-canvas` or `xschem`.

## Ecosystem Showcases (`cktir[eda]` & `cktir[schematic]`)

### SPICE Netlist → Drillable Xschem Project (`12/12` SKY130 SerDes via `cktir[eda]`)

Using the optional [`why250/cktir-eda`](https://github.com/why250/cktir-eda) plugin (`pip install "cktir[eda]"`), convert all **12 real 5 Gb/s SKY130 SerDes blocks** from [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) directly from SPICE into drillable Xschem projects (`.sch`, `.sym`, `xschemrc`, `K`/`S` primitive stubs) with **`12/12` `1-WL SVS` equivalence** (`2,043` flattened devices, `122` `.sch` schematics, `114` `.sym` symbols, up to `32`-module `ldo_hv18` and `962`-device `28`-module `pi_v4_5g`):

- **Zero-Install Interactive Preview:** [SKY130 SerDes 5G (`12/12`) SPICE-to-Xschem Live Showcase](https://why250.github.io/cktir-eda/)
- **Full `12/12` Scoreboard & `4×4` Cross-EDA Matrix:** [`examples/cross_eda_migration_showcase/README.md`](examples/cross_eda_migration_showcase/README.md#2-one-command-sky130-serdes-5g-xschem-materialization-1212-real-blocks)
- **15s Xschem GUI Drill-Down Demo Slot:** Reserved for native Xschem `e`-key hierarchy drill-down recording (`docs/assets/serdes_xschem_drilldown.gif`, attached on Release alongside `serdes_sky130_xschem.zip`).

```bash
pip install "cktir[eda]"
git clone https://github.com/why250/serdes_sky130.git
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py \
  --serdes-repo ./serdes_sky130 -o ./serdes_xschem --zip ./serdes_sky130_xschem.zip
```

### Auto-Compiled Schematic Gallery (via `cktir[schematic]` / `cktir-flow`)

Every schematic below is compiled deterministically from coordinate-free `.ckt.json` source via [`cktir-flow`](https://github.com/why250/cktir-flow) (`pip install "cktir[schematic]"`) with **0 device overlaps**, **0 wire-device crossings**, and **0 label collisions**:

#### 1. Differential Stage with Live `ngspice` DC Operating-Point Overlay
Compiled from [`examples/diff_stage.ckt.json`](examples/diff_stage.ckt.json) (`cktir sim` + `cktir render --dc-op`):

![DIFF_STAGE Auto-Compiled Analog Schematic](docs/assets/diff_stage_preview.svg)

#### 2. StrongARM Dynamic Latch Comparator (45° Cross-Coupled Box IR)
Compiled from [`benchmarks/sar_adc/strongarm_comp.ckt.json`](benchmarks/sar_adc/strongarm_comp.ckt.json) (`score=82.2`, symmetric precharge wings, solid `VON`/`VOP`/`FN`/`FP` routing, `overlaps=0`, `opens=0`, `shorts=0`):

![STRONGARM_COMP Auto-Compiled Schematic](docs/assets/strongarm_comp_preview.svg)

#### 3. Hierarchical 8-Bit Differential Monotonic SAR ADC Top-Level
Compiled from [`benchmarks/sar_adc/sar_adc_top.ckt.json`](benchmarks/sar_adc/sar_adc_top.ckt.json) (7 sub-module instances, `score=78.6`, directional signal pins, top/bottom rails, 1-to-1 aligned `D0..D7` bus, `overlaps=0`, `opens=0`, `shorts=0`):

![SAR_ADC_8B_TOP Hierarchical Schematic](docs/assets/sar_adc_top_preview.svg)

---

## Why CktIR?

Digital IC design has Verilog/Chisel + Yosys/OpenROAD, and PCB design has KiCad. Yet **analog and mixed-signal circuit design** still faces three structural bottlenecks:

1. **Vendor Lock-in:** Circuit topology, `(x, y)` schematic coordinates, and foundry/simulator bindings are tightly coupled inside proprietary binary databases.
2. **AI Context Rot:** Raw SPICE netlists lack modularity, indexing, and safe structural editing primitives — causing LLM/Coding Agents to corrupt connectivity or drown in thousands of tokens.
3. **Fragmented Verification:** Moving between open simulators (`ngspice`, `Xyce`), schematic tools (`Xschem`, `KiCad`, `LTspice`), and PDK sizing flows typically requires manual redrawing and fragile glue scripts.

**CktIR** cleanly decouples **circuit essence**, **visual compilation**, and **EDA/PDK backends** inside a modular, stdlib-only Python core with a [per-ring 11,500-line budget](tests/test_v32_architecture_guardrails.py) (`<= 9,240` Ring-1 language kernel + `<= 2,260` frozen Ring-2 stdlib):

```text
  [1. Source IR Layer]          *.ckt.json / .ckt.jsonc / .ckt.yaml (cktir/v0.2, coordinate-free)
           │
           ├──► [2. Schematic Plugin API v2]   Pure-topology motifs + zero-trust SVG connectivity auditor
           │                                   Optional rendering & Web Viewer via cktir[schematic] (cktir-flow>=0.9.0)
           │
           ├──► [3. Verification & Sizing]     ngspice/Xyce PVT & Monte Carlo + gm/Id LUT + Radix-2 FFT + 1-WL SVS + @spec
           │
           └──► [4. Pluggable Backends]        Built-in: spice, sky130, rnl
                                               Optional via cktir[eda] (cktir-eda>=0.5.0): xschem, kicad, ltspice, flow-rnl, flow-canvas
                                               Custom plugins via Python entry_points ("cktir.backends", "cktir.frontends")
```

For the formal theory of gauge-invariant schematic textualization (`I(S) = E (+) M (+) T (+) G_gauge`), analog visual grammar axioms, and dual Xschem/SPICE convergence pipelines, see [`docs/papers/gauge-invariant-analog-schematic-textualization.md`](docs/papers/gauge-invariant-analog-schematic-textualization.md) and [`docs/architecture.md`](docs/architecture.md).

### Measured Differentiation: CktIR vs. Raw SPICE & Xschem (`.sch`)

![CktIR vs. Raw SPICE & Xschem Comparative Benchmark Summary](docs/assets/cktir_vs_spice_summary.svg)

| Experiment | Scenario & Corpus | Raw SPICE / Xschem `.sch` | CktIR (`erc` / `diff` / `merge-driver` / `check`) | Evidence Report |
|---|---|---|---|---|
| **Exp A** | Static pre-sim fault catch (`102` SPICE-legal faults + `22` controls) | `0.0%` static recall | **`100.0%`** recall, **`0.0%`** FPR (`0.404 ms` median) | [`spice_vs_cktir_benchmark.md`](docs/reports/spice_vs_cktir_benchmark.md) |
| **Exp B** | LLM context compression & cosmetic PR diff (`22` circuits) | `20.0` median noisy diff lines | **`1.696×`** Tier-1 compression, **`100.0%`** `ΔE == 0` | [`spice_vs_cktir_benchmark.md`](docs/reports/spice_vs_cktir_benchmark.md) |
| **Exp D** | Hierarchical ECO (`4` real `serdes_sky130` hierarchies, `23` turns) | `256k`–`261k` prompt tok, `0` pre-sim catches | **`3.10×`–`3.15×`** compression, **`-94.2%`** scanned elems, **`13`** pre-sim catches *(single-model blind pilots archived; multi-model API sweep pending)* | [`spice_vs_cktir_benchmark.md`](docs/reports/spice_vs_cktir_benchmark.md) · [`exp_d_bias_v2_subagent_pilot.md`](docs/reports/exp_d_bias_v2_subagent_pilot.md) |
| **Exp E1** | Real 3-way `git merge` (`34` parallel branches across 3 tiers) | SPICE `100.0%` / Xschem `58.3%`–`91.7%` conflict | **`0.0%`** conflict across all 3 tiers (`34/34`, `1-WL SVS` verified via `cktir merge-driver`) | [`exp_e_git_collab_benchmark.md`](docs/reports/exp_e_git_collab_benchmark.md) |
| **Exp E2 / E3** | PR hidden-bug diff SNR (`48` PRs) & Merkle cache reuse (`918` mod-evals) | Xschem `112.5` lines (`0.89%` SNR); cosmetic reuse `52.9%` | **`1.0` `ΔE`** (`100.0%` recall, `1.28 ms`); **`91.2%`** overall / **`100.0%`** cosmetic reuse | [`exp_e_git_collab_benchmark.md`](docs/reports/exp_e_git_collab_benchmark.md) |
| **Exp F** | AST auto-fix (`cktir check --fix` / `--unsafe-fixes`) & batch CI scan | SPICE regex: `50.0%` fix, `75.0%` silent regression | **`100.0%`** safe SVS invariance (`F1`); **`100.0%`** fix / **`0.0%`** regression (`F2`); `0.464 ms/file` (`F3`) | [`exp_f_lint_autofix_benchmark.md`](docs/reports/exp_f_lint_autofix_benchmark.md) |

Reproduce all deterministic offline benchmarks (zero API keys required; governed by [`docs/reports/BENCHMARK_STANDARD.md`](docs/reports/BENCHMARK_STANDARD.md)):

```bash
PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all --exp a,b,e,f
```

---

## Key Capabilities

- **Coordinate-Free Modular IR (`cktir/v0.1` & `cktir/v0.2`)**: Formal Draft 2020-12 JSON Schemas (`schemas/cktir-v0.2.schema.json`), zero-copy cross-file `imports`, bus/array expansion (`C_P<0:7>`, `B_P<0:7>`), instance bus slices (`X<0:N>`), first-class `"kind": "blackbox"`, brace-aware `{EXPR}` parameter evaluation, static ERC (`--strict`), canonical formatter (`cktir fmt`), and SPICE import with a statement ledger and optional hierarchical decomposition (`cktir import-spice --decompose`).
- **Schematic Plugin Contract & Zero-Trust Auditor (`src/cktir/motifs.py`, `src/cktir/schematic/`)**: Pure-topology motif recognition (`diff_pair`, `current_mirror`, `cascode`, `tail_source`, `cross_coupled_pair`, `transmission_gate`, `resistor_ladder`), `API_VERSION = 2` entry-point discovery (`cktir.schematic_compilers`), `ModuleGeometryPlan` handoff validation, and host-side zero-trust SVG connectivity auditing (`audit_svg_connectivity`). Automatic schematic placement, routing, SVG rendering, and the local Web Workbench are provided by [`cktir-flow`](https://github.com/why250/cktir-flow) (`pip install "cktir[schematic]"`).
- **Open-PDK `gm/Id` LUT, Parallel PVT Pool & Monte Carlo Yield (`src/cktir/gmid.py`, `sim.py`, `sdk.py`)**: Live `ngspice` BSIM4 DC sweep LUT characterization (`cktir char-pdk`), 2D log-linear interpolation, declarative PDK `LoweringRule` presets (`sky130`, `ihp_sg13g2`, `gf180mcu`), multi-process PVT corner pool (`cktir sim-batch`), and seeded parallel Monte Carlo yield analysis (`cktir mc` / `cktir_monte_carlo`) with Gaussian `ParamSpread` and `MetricStats` (`mean`, `std`, `p05`, `p50`, `p95`).
- **Dual-Track Contracts, Built-in & Pluggable EDA Backends (`src/cktir/sdk.py`, `backend.py`, `backends_eda.py`)**: Content-hashed `FrozenRunSnapshot` (`schemas/frozen-run-snapshot-v0.2.schema.json`) separating `process_exact` signoff from `functional_equiv` (`NON_SIGNOFF` watermark), built-in `spice`, `sky130`, and `rnl` backends, plus bidirectional **Xschem**, **KiCad**, **LTspice**, `flow-rnl`, `flow-canvas`, `VLSIR`, and physical `layout_constraints` via [`cktir-eda`](https://github.com/why250/cktir-eda) (`pip install "cktir[eda]"`), verified by automated roundtrip SVS equivalence and `cktir plugin-check`.
- **Pure-Stdlib Radix-2 FFT, SerDes Metrics & Mixed-Signal `@spec` Gates (`src/cktir/measure.py`, `measure_serdes.py`)**: Zero-dependency Cooley-Tukey `radix2_fft()`, clock-edge linear-interpolation sampling (`sample_at_clock_edges()`), `rect`/`hann`/`blackman_harris` windowing, `ENOB` / `SNDR` / `SFDR` / `SNR` / `THD` extraction via `cktir measure-adc`, plus NRZ eye, PLL lock window, and non-uniform tone extraction via `cktir measure-serdes`.
- **AI-Native Workbench, Closed-Loop Optimizer & Zero-Dependency MCP Server (`src/cktir/workbench.py`, `mcp_server.py`)**: Three-tier anti-bloat context isolation (`index` → `source` → cold-path `materialization`), optimistic-locked `transact_edits`, `@match`-synchronized sizing (`cktir_size_loop`), closed-loop multi-iteration spec optimization (`optimize_specs` / `cktir_optimize_specs`), tiered JSON-RPC stdio MCP server (`cktir mcp --profile core|full`, `11` core / `22` full tools), and optional interactive Web Viewer (`cktir serve` via `cktir[schematic]`).

---

## Dual-Pillar Open-Source Benchmarks

The [benchmark corpus](benchmarks/) includes the two internal suites below. `python benchmarks/run_bench.py --suite all` runs 22 internal designs and [15 external PDK cases](benchmarks/external_pdk/manifest.json). Six external cases cover SKY130 SAR12 components. The [full top drawing probe](docs/archive/sar12-verification-and-interface-plan.md#independent-top-drawing-probe) and live FFT measurements are separate checks. The opt-in [external RF suite](benchmarks/external_rf/sources.json) adds 10 SG13G2 and 12 SKY130 SerDes tasks.

**Reading the current reports.** Only measured pages count toward the schematic hard-gate rate. When all pages are skipped, the rate is `null` in JSON and N/A in Markdown. A task with `pex_status=verified` passed the [PEX interface checks](docs/archive/pex-serdes-verification-plan.md#pex-interface-inventory). Electrical performance still requires a simulation with a driven testbench.

| Benchmark Pillar | Location | Scope | Verification Gate |
|---|---|---|---|
| **Pillar 1: Analog Standard IP** | [`benchmarks/analog_ip/`](benchmarks/analog_ip/) | 12 classic cells (`MOS_GMID_CHAR`, 5T OTA, 2-stage & 3-stage Miller OTA, Folded Cascode, RRIO, Fully-Diff CMFB, Beta-Multiplier, Bandgap, High-PSRR LDO, StrongARM, Bootstrap Switch) | 12/12 ERC clean, 12/12 SVG Hard Gates passing, KiCad/Xschem/LTspice companion-netlist SVS |
| **Pillar 2: 8-Bit Differential Monotonic SAR ADC** | [`benchmarks/sar_adc/`](benchmarks/sar_adc/) | 10 hierarchical modules plus a testbench (`SAR_ADC_8B_TB` → `SAR_ADC_8B_TOP`, `<0:7>` CDAC bus array, bootstrapped switches, StrongARM comparator, async SAR logic, clock & bias generators) | 10/10 structural checks. Separate `ngspice` tests cover a 16-point generic transistor simulation and a 256-point behavioral FFT. |

---

## Quickstart

Requires Python **3.11+** (optional: `ngspice` for live simulation and LUT characterization).

```bash
# Install the zero-dependency core (IR, ERC, spice/sky130/rnl backends, SVS, ngspice, MCP)
pip install cktir

# Include automatic schematic rendering & Web Workbench (cktir-flow>=0.9.0)
pip install "cktir[schematic]"

# Include bidirectional Xschem / KiCad / LTspice / flow-rnl / flow-canvas bridges (cktir-eda>=0.5.0)
pip install "cktir[eda]"

# Or install the full three-repo ecosystem together
pip install "cktir[schematic,eda]"
```

For contributor / editable development from source:

```bash
git clone https://github.com/why250/cktir.git
cd cktir
pip install -e ".[dev]"
pip install -e ".[schematic,eda,dev]"
```

Run the core workflows from the CLI:

```bash
# 1. Inspect version and registered backends (built-in: spice, sky130, rnl; plus installed plugins)
cktir info

# 2. Validate modules & testbenches with strict static ERC
cktir validate --strict examples/tb_diff_ac.ckt.json
cktir validate --strict benchmarks/sar_adc/sar_adc_top.ckt.json

# 3. Compile to hierarchical SPICE or materialize native Xschem / KiCad / LTspice schematics
cktir netlist examples/tb_diff_ac.ckt.json
cktir materialize --backend xschem benchmarks/sar_adc/strongarm_comp.ckt.json -o out_xschem  # requires cktir[eda]

# 4. Run progressive simulation, parallel PVT/Monte Carlo sweeps, or open-PDK gm/Id characterization
cktir sim --mode full examples/rc_lowpass.ckt.jsonc
cktir mc examples/tb_diff_ac.ckt.json --samples 16 --seed 42
cktir char-pdk --pdk gf180mcu --l-grid 280n,500n

# 5. Verify 1-WL SVS, run benchmarks (core-only or with cktir-flow), and render SVGs
cktir svs examples/diff_stage.ckt.json examples/diff_stage.ckt.json
python benchmarks/run_bench.py --suite all --skip-render --benchmarks-root benchmarks
cktir render benchmarks/sar_adc/strongarm_comp.ckt.json -o strongarm.svg   # requires cktir[schematic]
cktir plugin-check xschem examples/diff_stage.ckt.json                     # requires cktir[eda]

# 6. Seed, audit, summarize, or strip optional circuit semantics (cktir-semantics/v0.2)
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

Connect CktIR's zero-dependency MCP server (`cktir mcp`, defaulting to `--profile core` with 11 Ring-1 tools to cut tool-schema tokens by `>= 55%`; pass `--profile full` or `CKTIR_MCP_PROFILE=full` to list all 22 tools) to **Claude Desktop**, **Cursor**, or **Gemini CLI**:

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

### Ecosystem Touchstone & Cross-Repo Status

| Touchstone / Track | Scope | Current Status | Primary Evidence |
|---|---|---|---|
| **T1 — Xschem De-gauging Roundtrip** | `.sch` $\to$ `.ckt.json` + coordinate-free hints $\to$ `cktir-flow` SVG / `.sch` | **Active (CI Hard-Gated)** | `why250/cktir-eda` `xschem_degauge.py` (`cktir-degauge-hints-v1` + `semantics.blocks`) & `test_xschem_degauging.py` |
| **T2 — Bused Mixed-Signal (`SAR_ADC_12bit`)** | Vector folding + 3-tier net stratification + `audit_svg_connectivity` | **Verified (`0/0/0`)** | `benchmarks/external_pdk/audit_sar12_top.py` & `tests/test_external_pdk_corpus.py` |
| **T3 — Multi-Block SerDes Progressive Compilation** | `why250/serdes_sky130` (`12/12`) Level-0/1/2 lockfile & Xschem flow | **Verified (`12/12` Lockfiles + Level-0 vs Level-1 Report)** | `cktir-flow` M17 (`#227`), `cktir-eda` `#35`–`#37`, [`touchstone3_serdes_level0_vs_level1.md`](docs/reports/touchstone3_serdes_level0_vs_level1.md) |
| **T4 — GitHub PR Semantic, Visual & `@spec` Diff** | `cktir diff` + `cktir-pr-review.yml` (Channels 1–3) | **Implemented (Ch.2/3 Opt-In); Paired PR Dogfooding Pending** | `src/cktir/index.py`, `.github/workflows/cktir-pr-review.yml` (`#148`, `#151`, `#153`, `#154`) |
| **Compiler Milestones (`M1–M18`)** | Pure $10\mathbb{Z}^2$ single-kernel cutover, P1–P7 retirement, compaction/routing/semantic VLM, live `analog12plus` sign-off | **Completed (`M1–M18`; Post-M18 Maintenance Mode)** | [`cktir-flow/docs/ROADMAP.md`](https://github.com/why250/cktir-flow/blob/main/docs/ROADMAP.md) |

### Active Ecosystem Phase & Deferred Backlog

- **Active (`Phase 1`):** Turn netlist-only complex IP (`why250/serdes_sky130`) into readable schematics and genuinely openable, `xschem -n -s -q` CLI-extractable Xschem projects via the Dual-Channel `ModuleGeometryPlan v2` bus (`cktir` folding/semantics + frozen `cktir-flow` M18 default + optional external `analog-canvas` `.icproj.json` coordinate reader in `cktir-eda`). See [`docs/architecture.md#staged-execution-sequence-near-term-vs-long-term`](docs/architecture.md#staged-execution-sequence-near-term-vs-long-term) and [`why250/cktir-eda/docs/ROADMAP.md`](https://github.com/why250/cktir-eda/blob/main/docs/ROADMAP.md).
- **Deferred (`Phase 2+`):** Automated cross-PDK electrical-preserving `gm/Id` re-sizing (`SKY130` <-> `IHP SG13G2` <-> `GF180MCU`) and Spectre/CDL de-gauging stay deferred until `Phase 1` closes.

> **Core Budget Note (`main`):** `src/cktir/` is currently at `9,234 / 9,240` non-blank LOC in Ring-1 (`6` LOC remaining headroom) and `2,230 / 2,260` in frozen Ring-2 (`11,464 / 11,500` total). Slim Ring-1 or explicitly revise the guardrail before adding new Ring-1 features.

### Recent Highlights (`v6.0.0` & `v5.6.0`)

- **Core-Boundary Slimming, Ring-3 Extraction & AST Boundary Enforcement (`v6.0.0`, `cktir-eda#19` + `cktir#134`–`#135`):** Migrated `interop_vlsir.py` and `layout_constraints.py` into `why250/cktir-eda` (`v0.5.0`, lazy-forwarded via `pip install "cktir[eda]"`), relocated `bench.py` and `external_fetch.py` to `benchmarks/run_bench.py` & `benchmarks/external_fetch.py` (`30` CLI commands, `21` full / `11` core MCP tools), converted `sim.py`/`measure.py` Ring-2 re-exports to lazy `__getattr__`, and slimmed `src/cktir/` to `48` modules (`~10,459` LOC under per-ring `Ring-1 <= 9,240` / frozen `Ring-2 <= 2,260` budgets, freeing `> 1,000` LOC of dedicated language headroom) with CI-enforced AST zero-reverse-import guardrails. See [archived plan](docs/archive/core-boundary-slimming-and-ring3-extraction-plan.md).
- **Language-Core Focus, Unified Target Lowering, Instance Bus Grammar & MCP Context Tiering (`v5.6.0`, `PR #128`–`#131`):** Codified the [three-ring in-repo boundary & domain-expansion freeze](docs/architecture.md#14-three-ring-in-repo-boundary-domain-expansion-freeze), unified `TargetProfile` ↔ `DomainManifest` lowering (`resolve_manifest`, `validate_target_profile`, `fold_geometry=True`) while reclaiming `-80` LOC in VLSIR/SDK boilerplate, added HDL-grade `instances` bus-slice/array bindings (`X<0:N>`) and first-class `"kind": "blackbox"` modules (upgrading `benchmarks/sar_adc/sar_adc_top.ckt.json` with byte-identical SPICE & `1-WL SVS`), and shipped `cktir mcp --profile core|full` (`11` Ring-1 tools by default, `-58.1%` `tools/list` schema payload). See [archived plan](docs/archive/language-core-focus-and-mcp-tiering-plan.md).
- **Zero-Hash Semantic Layer (`cktir-semantics/v0.2`, `v5.6.0`, `PR #122`–`#124` + `cktir-flow#124`):** Unified IR ontology (`constraints.match` canonical home + `<start:end>` bus slices), canonical `Mapping`-HIR lowering, two-tier universal `G_sig` verification in `cktir validate`, atomic `rename-net` semantic sync, and 3-tier progressive `cktir index` (`--view summary` / `--view semantic`). See [archived plan](docs/archive/semantic-v02-zero-hash-graph-verification-plan.md).
- **`sky130_serdes_5g` (`12/12`) SPICE-to-Xschem & 4-EDA Showcase (`v5.4.0`–`v5.4.1`):** Lossless `K`/`S`/`B` primitive roundtrips across `Xschem`, `KiCad`, `LTspice`, and `SPICE` with `12/12` `1-WL SVS` equivalence (`2,043` flattened devices, up to `32`-level hierarchy) and live `ngspice` CTLE + Bridged T-Coil Bode parity. See [`examples/cross_eda_migration_showcase/README.md`](examples/cross_eda_migration_showcase/README.md).
- **Full Release History:** Detailed per-version notes live in [`CHANGELOG.md`](CHANGELOG.md), and completed engineering plans (`v0.1`–`v6.0.0`) are preserved in [`docs/archive/`](docs/archive/).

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
│   ├── development-workflow.md   # Canonical ecosystem PR & review workflow
│   ├── improvement-plan-template.md  # Codified authoring standard & template for PR plans
│   ├── spec-v0.2.md              # Formal v0.2 IR grammar & SimRunner specification
│   ├── spec-v0.1.md              # Legacy v0.1 IR grammar specification
│   ├── plans/                    # Active milestone plan-gate specs
│   ├── papers/                   # Foundational whitepaper on gauge-invariant schematic textualization
│   ├── releases/v2.0.0.md        # v2.0.0 public release notes
│   ├── assets/                   # Auto-compiled SVG schematic previews
│   └── archive/                  # Completed historical roadmaps & engineering plans
├── examples/                     # Starter modules & testbenches (.ckt.json / .ckt.jsonc)
├── schemas/                      # Draft 2020-12 JSON Schemas (v0.1 & v0.2)
├── src/cktir/                    # Zero-dependency stdlib core
│   ├── model.py / parser.py / erc.py / fmt.py / expr.py / index.py / migrate.py
│   ├── motifs.py / schematic/    # Topology motifs, API v2 plugin contract & SVG connectivity auditor
│   ├── backend.py / backends_eda.py / sdk.py / import_spice.py / svs.py
│   ├── sim.py / raw_parser.py / measure.py / gmid.py
│   ├── refactor.py / workbench.py / mcp_server.py / cli/
├── tests/                        # Unit, live ngspice & roundtrip SVS tests
├── CHANGELOG.md
├── CITATION.cff
├── CONTRIBUTING.md
├── NOTICE
└── pyproject.toml
```

---

## Citation

If you use CktIR, its IR schemas, or the gauge-invariant schematic textualization framework in your research or engineering work, please cite the foundational position paper or repository (also available via GitHub's **Cite this repository** button powered by [`CITATION.cff`](CITATION.cff)):

```bibtex
@techreport{why250_cktir_gauge_2026,
  author      = {why250},
  title       = {Gauge-Invariant Textualization of Open-Source CMOS Analog IC Schematics: Goals, First Principles, and Tri-Repository Architecture},
  year        = {2026},
  institution = {CktIR Project},
  url         = {https://github.com/why250/cktir/blob/main/docs/papers/gauge-invariant-analog-schematic-textualization.md}
}

@software{why250_cktir_software_2026,
  author  = {why250},
  title   = {CktIR: Gauge-Invariant Analog Circuit Intermediate Representation},
  version = {6.0.0},
  year    = {2026},
  license = {Apache-2.0},
  url     = {https://github.com/why250/cktir}
}
```

---

## License

Licensed under the [Apache License 2.0](LICENSE) (see [NOTICE](NOTICE) for attribution requirements).
