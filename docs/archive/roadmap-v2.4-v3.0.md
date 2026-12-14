# CktIR Development Roadmap & Implementation Plan (`v2.4` – `v3.0`)

> **Status:** Active engineering roadmap following the completion of `v1.4.1 → v2.6.0` (`27` modules, `13,545` LOC in `src/cktir/`). For immediate schematic compiler hardening (`v2.6.1 – v2.6.3`) and the `cktir.schematic_compilers` external plugin split boundary (`v2.7.0`), see [`docs/schematic-rendering-and-plugin-plan.md`](schematic-rendering-and-plugin-plan.md).
> **Objective:** Evolve CktIR from a verified single-simulator (`ngspice`) analog IR & workbench into a **multi-simulator, open-PDK signoff, layout-constraint-aware, and AI-benchmark-ready** open-source analog EDA platform (`target steady state: <= 15.5k LOC`, keeping heavyweight schematic optimization solvers cleanly pluggable via `entry_points`).

---

## 1. Current Baseline (`v2.3.0`)

| Dimension | Current State (`v2.3.0`) | Remaining Gap to Close in `v2.4 → v3.0` |
|---|---|---|
| **Core IR & Schemas** | `cktir/v0.1` & `v0.2` Draft 2020-12 JSON Schemas (`schemas/`), bus slicing, lossless SPICE import + 1k-device decomposition | No `cktir migrate` CLI for `v0.1 → v0.2`; formal grammar doc still at `docs/spec-v0.1.md` |
| **Schematic Compiler** | Box IR + P1–P7 pipeline, 45° cross-coupled primitive, deterministic grid + SA solver (`--solver sa`), 8-dim Hard Gates | Optional external MILP solver plugin (`cktir[milp]`) not yet implemented; Web Workbench lacks waveform/FFT/MC plots |
| **PDK & `gm/Id` Sizing** | `sky130`, `ihp_sg13g2`, `gf180mcu` BSIM4 presets + 2D log-linear LUT interpolation (`cktir char-pdk`) | Real foundry model-pack quirks (`*.corner.spice` / `*.pm3.spice`, bin-limit `W` fingering, parasitic caps $C_{gg}/C_{gd}/C_{gs}$, $V_{bs}$ sweep) not yet covered in live open-PDK CI |
| **Simulation & Metrics** | `ngspice` runner, parallel PVT pool (`sim-batch`), parallel Monte Carlo (`mc`), AC (`A0/BW/UGBW/PM/Power`), ADC Radix-2 FFT (`ENOB/SNDR/SFDR/SNR/THD`) | Single simulator (`ngspice`) coupling; missing transient slew/settling, noise, PSRR/CMRR, Monte Carlo offset ($\sigma_{V_{os}}$), and post-layout PEX back-annotation |
| **EDA & Layout Interop** | KiCad, Xschem, LTspice, RNL materializers with D4 alignment & roundtrip SVS | No layout constraint bridge (ALIGN `.const.json` / KLayout / Netgen LVS) and no VLSIR interchange adapter |
| **AI Agent Loop** | 17 MCP tools including `cktir_optimize_specs` & `cktir_monte_carlo`; 22 dual-pillar benchmarks | No standardized agent evaluation harness (`Pass@k`, convergence iterations, token budget) or multi-objective PVT+MC Pareto optimizer |

---

## 2. Ecosystem Benchmark: Lessons from Similar GitHub Projects

CktIR's roadmap explicitly adopts proven engineering patterns from leading open-source analog EDA and AI-for-EDA repositories while preserving its **zero-dependency core** and **coordinate-free IR**:

| Reference Project | Core Strength | Concrete Pattern Adopted in CktIR | Target Milestone |
|---|---|---|---|
| **[Vlsir/Vlsir](https://github.com/vlsir/vlsir)** & **[dan-fritchman/Hdl21](https://github.com/dan-fritchman/Hdl21)** | Typed Protobuf circuit IR (`vlsir.circuit`), multi-simulator drivers (`ngspice`, `Xyce`, `Spectre`), and SVG roundtrip ([Hdl21Schematics](https://github.com/vlsir/hdl21schematics)) | Pluggable `SimRunner` protocol (`ngspice`, `Xyce`, external `Spectre` plugin) and optional `cktir[vlsir]` Protobuf interchange bridge | `v2.5` |
| **[medwatt/gmid](https://github.com/medwatt/gmid)** & **[nilaymastaadmi/gmid-char-sky130](https://github.com/nilaymastaadmi/gmid-char-sky130)** | Full `gm/Id` LUTs with parasitic capacitances ($C_{gg}, C_{gd}, C_{gs}, C_{dd}$), $V_{bs}$ sweeps, multi-corner equation sizing, and real SKY130 PDK quirk guards (`W <= 100µm` bin limits, `critical.spice` collisions) | Capacitance + $V_{bs}$-aware LUT schema, automatic PDK bin-limit `nf`/`m` folding in `LoweringRule`, and real SKY130/IHP/GF180 model-pack signoff fixtures | `v2.4` |
| **[ALIGN-analoglayout/ALIGN-public](https://github.com/ALIGN-analoglayout/ALIGN-public)** & **[gdsfactory](https://github.com/orgs/gdsfactory/packages/container/package/gdsfactory)** | Declarative layout constraint export (`<module>.const.json`: symmetry, matching, common-centroid, shielding) and schematic-to-layout-to-PEX verification loop | Export `constraints.match` + motif symmetry to ALIGN `.const.json` & Netgen LVS decks; import post-layout `*.pex.spice` back into CktIR `sim`/`measure`/`@spec` | `v2.6` |
| **[laiyao1/AnalogCoder](https://github.com/laiyao1/AnalogCoder)** & **[Arcadia-1/analog-circuit-skills](https://github.com/Arcadia-1/analog-circuit-skills)** | Verifiable simulator-in-the-loop agent benchmark (`Pass@k`), reusable modular circuit skill library, and multi-node PTM/open-PDK testbenches | Standardized `cktir bench` agent evaluation harness (`Pass@k`, iterations-to-converge, token count) and verified reusable subcircuit catalog | `v3.0` |
| **[devbisme/skidl](https://github.com/devbisme/skidl)** | Code-first hierarchical netlist/BOM/SVG workflow with ergonomic developer onboarding | Keep CktIR's superior analog P1–P7 Box IR while adding `cktir[milp]` optional placement plugin and rich interactive Web Workbench plots | `v2.7` |

---

## 3. Architectural Guardrails (Unchanged)

Every milestone in `v2.4 → v3.0` must obey these four hard constraints:

1. **Zero Third-Party Runtime Dependencies in Core (`src/cktir/`)**: Python 3.11+ standard library only. Any heavy dependency (`highspy` MILP, `vlsir` protobuf, `PyYAML`) must live behind `pyproject.toml` `optional-dependencies` with deterministic stdlib fallbacks.
2. **Controlled LOC Budget (`<= 15.5k LOC` Core)**: Current core is `~10.4k LOC`. Planned additions through `v3.0` are budgeted at **~4.5k–5.0k LOC**.
3. **Three-Tier Anti-Bloat Context Isolation**: Keep `Index -> Source -> Cold-Path Materialization` intact so every MCP tool call stays under `< 1.5k tokens`.
4. **No Mask-Layout Reinvention & No Proprietary Lock-in**: Physical mask generation, DRC, and LVS stay delegated to KLayout, Magic, Netgen, and ALIGN; commercial PDK/simulator bindings live strictly in external `cktir.backends` entry-point plugins.

---

## 4. Phased Execution Plan & Detailed Engineering Specs (`v2.4 → v3.0`)

### Milestone `v2.4` — Real Open-PDK Signoff & Extended Analog Metrics
**Goal:** Close the gap between synthetic BSIM4 presets and tapeout-grade open-PDK verification (`SKY130`, `GF180MCU`, `IHP SG13G2`), and expand `measure.py` beyond AC and ADC FFT.

- **Target Modules:** `src/cktir/gmid.py`, `src/cktir/sdk.py`, `src/cktir/measure.py`, `src/cktir/sim.py`, `src/cktir/cli.py`, `src/cktir/mcp_server.py`
- **Budgeted Delta:** `~1,000 LOC`
- **Engineering Details:**
  1. **Real Open-PDK Model-Pack Adapter (`sdk.py`, `gmid.py`)**:
     - Support external PDK root resolution (`--pdk-root` / `PDK_ROOT` env var) for real `sky130A`, `gf180mcuD`, and `ihp-sg13g2` `.lib` / `.corner.spice` / `.pm3.spice` files alongside built-in BSIM4 smoke presets.
     - Add PDK **bin-limit fingering** to `LoweringRule`: automatically split wide MOSFETs exceeding per-PDK `max_w_per_finger` (e.g., `100µm` in SKY130) into legal `(w_finger, nf, m)` while preserving `constraints.match` ratios.
     - Expand `gm/Id` LUT schema (`schema_version: 2`) to capture parasitic capacitances (`cgg_per_w`, `cgd_per_w`, `cgs_per_w`, `cdd_per_w`) and optional `vbs` slices for body-effect-aware sizing.
  2. **Extended Analog Measurement Engine (`measure.py`, `cli.py`, `mcp_server.py`)**:
     - **Transient Step Response (`measure_transient_step`)**: slew rate (`SR+`, `SR-`), 1%/0.1% settling time, overshoot.
     - **Noise (`measure_noise`)**: integrated input-referred noise ($\mu V_{\text{rms}}$) and spot noise ($\text{nV}/\sqrt{\text{Hz}}$) from `ngspice` `.noise` `.raw` files.
     - **PSRR & CMRR (`measure_psrr_cmrr`)**: DC and frequency-band rejection ratios from multi-source AC sweeps.
     - **Monte Carlo Offset (`mc` integration)**: compute $\mu_{V_{os}}$, $\sigma_{V_{os}}$, and $3\sigma$ yield gates directly from `run_monte_carlo()`.
     - Wire all new metrics into 4-state `@spec` verdicts, `cktir measure --kind ac|tran|noise|psrr`, and `cktir_measure` MCP tool.
- **Acceptance Gates (Definition of Done):**
  - `pytest -m "not pdk"` remains `< 10s` with 100% pass rate; dedicated `@pytest.mark.pdk` suite validates real `PDK_ROOT` characterization + `nf`/`m` bin-limit folding on at least `sky130A` and `gf180mcuD`.
  - All 4 new metric extractors (`tran`, `noise`, `psrr_cmrr`, `mc_offset`) pass live `ngspice` unit/integration tests and emit valid `FrozenRunSnapshot` receipts.

---

### Milestone `v2.5` — Multi-Simulator Abstraction, `v0.2` Migration & VLSIR Interop
**Goal:** Decouple simulation execution from `ngspice`-only internals, formalize `cktir/v0.2`, and add clean ecosystem interoperability.

- **Target Modules:** `src/cktir/sim.py`, `src/cktir/raw_parser.py`, `src/cktir/backend.py`, `src/cktir/cli.py`, `docs/spec-v0.2.md`, optional `src/cktir/interop_vlsir.py`
- **Budgeted Delta:** `~900 LOC`
- **Engineering Details:**
  1. **Pluggable `SimRunner` Protocol (`sim.py`, `backend.py`)**:
     - Extract a `SimRunner` protocol (`detect()`, `build_command()`, `parse_raw()`, `convergence_flags()`) registered via `cktir.simulators` entry points.
     - Keep `NgspiceRunner` as default built-in; add built-in `XyceRunner` (supporting Xyce `.cir` dialect, `.PRINT` / `.RAW` parsing, and parallel MPI/thread flags) and document external `SpectreRunner` / `ADS` plugin template.
     - Expose `--sim ngspice|xyce` across `cktir sim`, `cktir sim-batch`, `cktir mc`, and `WorkbenchKernel`.
  2. **`cktir/v0.2` Formalization & Migration (`cli.py`, `docs/spec-v0.2.md`)**:
     - Add `cktir migrate <file_or_dir>` to deterministically upgrade `cktir/v0.1` files to `cktir/v0.2` (canonical `@spec` blocks, explicit `schema: "cktir/v0.2"`, bus slice normalization) with `--check` dry-run mode.
     - Publish `docs/spec-v0.2.md` superseding `docs/spec-v0.1.md` as the formal grammar & schema reference.
  3. **Optional VLSIR Interchange Adapter (`pip install cktir[vlsir]`)**:
     - Bidirectional conversion between CktIR `Design` and `vlsir.circuit.Package` (Protobuf) verified via 1-WL `cktir svs` roundtrip, enabling interop with `Hdl21` and VLSIR-compatible toolchains without adding core runtime dependencies.
- **Acceptance Gates (Definition of Done):**
  - `cktir sim --sim ngspice` and `cktir sim --sim xyce` share identical `SimResult` / `FrozenRunSnapshot` schemas (with Xyce smoke-tested when installed and mocked deterministically in unit CI).
  - `cktir migrate --check` validates lossless upgrade on all `examples/` and `benchmarks/` files with 1-WL `svs` equivalence.
  - `vlsir` roundtrip test passes when `cktir[vlsir]` is installed and skips cleanly in pure-stdlib mode.

---

### Milestone `v2.6` — Layout Constraint Bridge & Post-Layout PEX Verification Loop
**Goal:** Connect CktIR's coordinate-free topology and `constraints.match` directly to physical layout tools (ALIGN, KLayout, Magic, Netgen) and close the pre-layout vs. post-layout PEX verification loop.

- **Target Modules:** `src/cktir/backends_eda.py`, `src/cktir/import_spice.py`, `src/cktir/sim.py`, `src/cktir/workbench.py`, `src/cktir/cli.py`, `src/cktir/mcp_server.py`
- **Budgeted Delta:** `~950 LOC`
- **Engineering Details:**
  1. **Layout Constraint & LVS Export (`backends_eda.py`, `cli.py`)**:
     - Add `cktir export-constraints --format align|klayout` translating `constraints.match`, motif-detected `diff_pair` / `current_mirror` / `cross_coupled_pair` symmetry groups, and power/shield net classes into:
       - **ALIGN** `<module>.const.json` (`SymmetricBlocks`, `SymmetricNets`, `GroupBlocks`, `PowerPorts`, `GroundPorts`).
       - **Netgen LVS** setup/comparison deck (`lvs_compare.sh` + clean schematic subcircuit netlist).
  2. **Post-Layout PEX Back-Annotation (`import_spice.py`, `sim.py`, `workbench.py`)**:
     - Add `cktir sim --pex <extracted.pex.spice>` (and `cktir_sim_pex` MCP tool) to bind a Magic/KLayout-extracted RC parasitic netlist into the existing CktIR testbench without editing the source `.ckt.json`.
     - Produce a structured **Pre-Layout vs. Post-Layout Delta Report** (`delta_gain_db`, `delta_ugbw_pct`, `delta_pm_deg`, `delta_enob_bits`, `@spec` regression status) stored in `FrozenRunSnapshot` with `track="process_exact_pex"`.
- **Acceptance Gates (Definition of Done):**
  - ALIGN `.const.json` export validated against ALIGN JSON schema on all 12 Pillar 1 analog IP benchmarks (`benchmarks/analog_ip/`).
  - End-to-end pre-layout vs. RC-parasitic post-layout delta test passes in live `ngspice` CI on 2-stage Miller OTA and StrongARM comparator.

---

### Milestone `v2.7` — Full-Transistor SAR ADC Signoff, Optional MILP Solver & Web Workbench v2
**Goal:** Complete full-transistor mixed-signal signoff on Pillar 2 (`benchmarks/sar_adc/`), add the optional MILP placement plugin, and upgrade `cktir serve` into a visual verification cockpit.

- **Target Modules:** `src/cktir/render_svg.py`, `src/cktir/web_viewer.py`, `benchmarks/sar_adc/`, `.github/workflows/`
- **Budgeted Delta:** `~900 LOC`
- **Engineering Details:**
  1. **Full-Transistor 8/10-Bit SAR ADC Nightly Signoff (`benchmarks/sar_adc/`, `.github/workflows/nightly-signoff.yml`)**:
     - Add a dedicated nightly GitHub Actions workflow running full-transistor `process_exact` 256-point coherent transient FFT simulation (with `.save` node allowlist and `.ic`/`uic`) and verifying `ENOB >= 7.2` (8-bit) + KiCad/Xschem/LTspice roundtrip SVS.
     - Keep PR CI fast (`< 2 min`) using the 64-point fast-gate configuration.
  2. **External `SchematicCompilerPlugin` Boundary & Optional MILP Solver (`pip install cktir[milp]` / external plugins)**:
     - Establish `[project.entry-points."cktir.schematic_compilers"]` (`SchematicCompilerPlugin`) as specified in [`docs/schematic-rendering-and-plugin-plan.md`](schematic-rendering-and-plugin-plan.md) (`PR-S4`), allowing heavyweight industrial placement/flow solvers (`highspy` MILP `HighsMilpPlacementSolver`, continuous potential fields, C-accelerated routers) to live outside `src/cktir/` while wrapping outputs in `audit_svg_connectivity()`.
     - Expose via `cktir render --compiler <name> --solver grid|sa|milp` and `/api/metrics?solver=milp`.
  3. **Web Workbench v2 (`web_viewer.py`)**:
     - Keep zero frontend build tools (single self-contained HTML/SVG/JS page served by stdlib `http.server`).
     - Add interactive **Waveform / FFT Spectrum SVG overlay**, **Monte Carlo yield histogram**, and **live `@spec` Pass/Fail dashboard** fed by `/api/metrics`, `/api/sim`, and `/api/mc`.
- **Acceptance Gates (Definition of Done):**
  - Nightly workflow passes full-transistor SAR ADC FFT signoff and publishes `FrozenRunSnapshot` artifact.
  - `HighsMilpPlacementSolver` improves wirelength/bends over grid baseline on `benchmarks/analog_ip/` and `sar_adc_top` while maintaining `0` Hard Gate violations and clean stdlib fallback when `highspy` is absent.

---

### Milestone `v3.0` — AI-Native Analog Design Benchmark & Multi-Objective Autonomous Sizing
**Goal:** Establish CktIR as the reproducible, simulator-verified benchmark and execution substrate for AI/LLM analog circuit design agents.

- **Target Modules:** `src/cktir/workbench.py`, `src/cktir/mcp_server.py`, `src/cktir/cli.py`, `benchmarks/agent_eval/`
- **Budgeted Delta:** `~950 LOC`
- **Engineering Details:**
  1. **Multi-Objective PVT + Monte Carlo Optimizer (`workbench.py`, `mcp_server.py`)**:
     - Upgrade `optimize_specs()` from single-corner sequential patching to **corner-aware & yield-aware optimization** (Pareto frontier tracking over `power`, `area_proxy`, `worst_case_pvt_margin`, and `mc_yield_pct`) with deterministic stdlib coordinate/Nelder-Mead/evolutionary search.
     - Enforce hard SOA and `constraints.match` invariants at every candidate step via `transact_edits`.
  2. **Standardized Agent Evaluation Harness (`benchmarks/agent_eval/`, `cktir bench`)**:
     - Inspired by [AnalogCoder](https://github.com/laiyao1/AnalogCoder) and [analog-circuit-skills](https://github.com/Arcadia-1/analog-circuit-skills), define a reproducible task manifest (`spec -> CktIR topology/sizing -> ngspice -> @spec -> FrozenRunSnapshot`) covering all 22 dual-pillar circuits (from 5T OTA and Bandgap to StrongARM, Bootstrap Switch, LDO, and 8-bit SAR ADC).
     - Report standardized metrics: `Pass@1`, `Pass@k`, `median_iterations`, `hard_gate_pass_rate`, `svs_clean_rate`, and `mcp_token_budget`.
  3. **Verified Subcircuit Skill Catalog (`benchmarks/catalog.index.json`)**:
     - Publish a compact, Merkle-hashed index of verified, parameterized CktIR building blocks (mirrors, diff pairs, cascode stages, comparators, bootstrap switches, CDAC slices) that AI agents can query in `< 500 tokens` and compose hierarchically via `imports`.
- **Acceptance Gates (Definition of Done):**
  - `cktir bench --suite analog_ip` runs deterministically in CI (baseline optimizer mode) and emits a reproducible JSON/Markdown scoreboard.
  - Multi-objective `optimize_specs()` demonstrates simultaneous PVT + Monte Carlo yield convergence on 2-stage Miller OTA and StrongARM comparator with `100%` SOA compliance.

---

## 5. Summary Milestone Table (`v2.4 → v3.0`)

| Milestone | Theme | Key Deliverables | Budgeted Delta | Primary Acceptance Gate |
|---|---|---|---|---|
| **`v2.4`** | Real Open-PDK & Analog Metrics | `PDK_ROOT` real model-pack support, bin-limit `nf`/`m` folding, cap+$V_{bs}$ LUT v2, `tran`/`noise`/`psrr_cmrr`/`mc_offset` metrics | ~1,000 LOC | Live `ngspice` + `@pytest.mark.pdk` signoff on `sky130A`/`gf180mcuD`; all 4 new `@spec` metrics verified |
| **`v2.5`** | Multi-Sim & Ecosystem Interop | `SimRunner` protocol (`ngspice` + `Xyce`), `cktir migrate`, `docs/spec-v0.2.md`, optional `cktir[vlsir]` Protobuf bridge | ~900 LOC | Identical `FrozenRunSnapshot` across runners; `v0.1 -> v0.2` SVS-verified migration; VLSIR roundtrip SVS |
| **`v2.6`** | Layout Constraints & PEX Loop | ALIGN `.const.json` + Netgen LVS export, `cktir sim --pex`, pre- vs post-layout delta report | ~950 LOC | 12/12 Pillar 1 cells export valid ALIGN constraints; live `ngspice` PEX delta gate passes |
| **`v2.7`** | Full SAR Signoff, MILP & Web v2 | Full-transistor nightly SAR FFT CI, optional `cktir[milp]` (`highspy`) solver, Web Workbench waveform/FFT/MC panels | ~900 LOC | Full-transistor 8-bit SAR `ENOB >= 7.2` nightly pass; MILP `<= 2s` timeout + `0` Hard Gate violations |
| **`v3.0`** | AI Benchmark & Pareto Sizing | PVT+MC multi-objective `optimize_specs()`, `cktir bench` agent eval harness, verified subcircuit catalog | ~950 LOC | Reproducible `cktir bench` scoreboard; simultaneous PVT+MC yield convergence with 100% SOA compliance |

---

## 6. Contribution & Execution Workflow

- **Per-Milestone PR Cadence**: Each minor version (`v2.4`–`v3.0`) should land as 1–3 focused, CI-verified PRs (`feat/v2.4-...`) with accompanying unit tests, live `ngspice` integration tests, `CHANGELOG.md` entries, and CLI/MCP parity checks.
- **CI Two-Tier Policy**:
  - **PR Fast Gate (`.github/workflows/ci.yml`)**: `ruff check`, full unit + fast `ngspice` suite (`< 2 min`), CLI smoke checks across Python `3.11 / 3.12 / 3.13`.
  - **Nightly Signoff (`.github/workflows/nightly-signoff.yml`, added in `v2.7`)**: Heavy full-transistor transient FFT, 100-sample Monte Carlo, and real `PDK_ROOT` characterization runs.
