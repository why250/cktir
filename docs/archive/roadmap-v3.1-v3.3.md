# CktIR Post-v3.1 Engineering Roadmap (`v3.1.3 – v3.3.0`)

> **Baseline:** `main@f0cd6f1` (`35` modules in `src/cktir/`, `17,239` raw lines / `15,360` non-blank LOC, `0` third-party runtime dependencies, `33` test files / `219` fast pytest passing, `31` non-TB benchmark circuits across `analog_ip` [12] + `sar_adc` [10] + `external_pdk` [9] with `100%` Pass@1, Hard Gates, SVS, and SPICE import completeness).
> **Objective:** Codify the short-, medium-, and long-term engineering evolution of `why250/cktir` after completing the `v3.1.0–v3.1.2` external open-PDK corpus onboarding (`PR #57–#59`), targeting (1) real-PDK schematic layout quality & routing robustness, (2) core LOC slimming & `cktir-flow` plugin convergence, and (3) foundry-exact open-PDK electrical + RC PEX signoff in Nightly CI.
> **Related Docs:** `docs/improvement-plan-template.md`, `docs/external-pdk-corpus-plan.md`, `docs/schematic-rendering-and-plugin-plan.md`, `docs/roadmap-v2.4-v3.0.md`.

## 1. Code-Audited Gaps (`main@f0cd6f1`)

| ID | Horizon | Gap Area | Current Code / Live Benchmark Evidence | Target Production Standard |
|---|---|---|---|---|
| **R1** | Short (`v3.1.x`) | Schematic soft-quality cliff & high-density routing short | `cktir bench --suite all` reports `layout_score == 0.0` on `external_pdk/sky130_isolated_switch` and `sar_adc/cdac_array_8b`, low scores + high stubs on `external_pdk/sky130_opamp_cascode` (`22.4`, `21` stubs) and `external_pdk/sky130_sar9b_adc` (`55.3`, `22` stubs); `comparator_final` (29 devices, `sky130_por_sch.spice`) triggers `connectivity_shorts == 1` when compiled on a single sheet without decomposition (`src/cktir/schematic/_placement.py`, `_routing.py`). | `0` single-sheet routing shorts on 25–40 device real PDK modules; eliminate `0.0` score cliff (`>= 50.0` median on `external_pdk`); reduce distant-net stubs by `>= 30%` on `opamp_cascode` & `sar9b_adc`. |
| **R2** | Short (`v3.1.x`) | Release metadata & heavy FFT test stability | `pyproject.toml` and `src/cktir/__init__.py` remain at `3.0.2` despite `v3.1.0–v3.1.2` features merged on `main`; `test_live_ngspice_pillar2_sar_adc_transistor_transient_fft` is sensitive to `90s` timeout under constrained sandbox CPU. | Sync package version (`3.1.x`), `README.md` 31-circuit coverage, and calibrate CI/sandbox transient timeout or mark separation so full `pytest` passes reliably. |
| **R3** | Medium (`v3.2.0`) | Core LOC ceiling & monolithic modules | `src/cktir/` stands at `15,360` non-blank LOC—only `140` LOC below the `15.5k` steady-state guardrail—with 5 modules near/above 1,000 non-blank LOC (`sim.py` 1,140, `workbench.py` 991, `backends_eda.py` 984, `import_spice.py` 972, `measure.py` 937) and `schematic/` (`_routing.py` 854 + `_placement.py` 849) overlapping with `why250/cktir-flow`. | Slim `src/cktir/` to `<= 13.5k` non-blank LOC by converging advanced schematic placement/routing into the `cktir-flow` plugin (retaining a lean deterministic built-in fallback) and modularizing oversized core files with 100% public import compatibility. |
| **R4** | Long (`v3.3.0`) | Missing foundry-exact open-PDK electrical & PEX signoff in CI | `external_pdk` currently verifies structural gates (import → ERC → SVS → schematic → ALIGN → non-invasive PEX binding), but Nightly CI does not run live `ngspice` BSIM4/PSP pre-layout + Magic/KLayout RC PEX post-layout `pex-delta` simulations against real SKY130 / IHP SG13G2 / GF180MCU models. | Add containerized Nightly PDK signoff job (`iic-jku/iic-osic-tools` or pinned open-PDK model slices) running live DC/AC/Tran + `cktir pex-delta` on curated SKY130, IHP SG13G2, and GF180MCU circuits, emitting `FrozenRunSnapshot(track="process_exact_pex")`. |

## 2. Execution Matrix (Short / Medium / Long Term)

| Horizon | Milestone | PR Series | Fixes | Depends On | Est. `src/` LOC Delta | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **Short-Term** | `v3.1.3` | `PR-Q1`, `PR-Q2` | R1, R2 | None | `+80` | Medium | `+2s` (PR CI) |
| **Medium-Term** | `v3.2.0` | `PR-M1`, `PR-M2` | R3 | `v3.1.3` | `-1,800` (net slimming) | Medium | `0s` (PR CI) |
| **Long-Term** | `v3.3.0` | `PR-L1`, `PR-L2` | R4 | `v3.2.0` | `+180` | High (SPICE convergence) | `0s` PR / `+180s` Nightly |

## 3. Horizon Specifications

### A. Short-Term (`v3.1.3`): Real-PDK Schematic Quality, Routing Hardening & Release Sync
- **Fixes Gaps:** `R1`, `R2`
- **Target Files:**
  - `src/cktir/schematic/_placement.py`, `src/cktir/schematic/_routing.py`, `src/cktir/schematic/_metrics.py`
  - `pyproject.toml`, `src/cktir/__init__.py`, `README.md`
  - `tests/test_external_pdk_corpus.py`, `tests/test_v20_fft_partition_sar_adc.py`
- **Concrete Scope:**
  1. Audit and fix why `sky130_isolated_switch` and `cdac_array_8b` score `0.0` (aspect-ratio / wirelength penalty clamp in `_metrics.py` and placement column balance in `_placement.py`).
  2. Fix the 29-device `comparator_final` single-sheet `connectivity_shorts == 1` routing bug in `_routing.py` (shared-segment / T-junction net-ID collision guard during 2-pass rip-up).
  3. Reduce distant-net stub count on `sky130_opamp_cascode` and `sky130_sar9b_adc` via improved local-net routing priority.
  4. Sync package version to `3.1.x`, update `README.md` with the 31-circuit / 3-PDK benchmark scoreboard, and make heavy SAR ADC FFT tests resilient to sandbox CPU throttling.
- **Non-Goals & Guardrails:**
  - Keep `src/cktir/` non-blank LOC `<= 15.5k`; zero third-party runtime dependencies; zero regressions on all 31 `cktir bench --suite all` tasks.
- **Verification Commands & DoD:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  cktir bench --suite all --format markdown
  ```
  - `comparator_final` passes single-sheet `compile_schematic` with `connectivity_shorts == 0`; `sky130_isolated_switch` and `cdac_array_8b` achieve `layout_score >= 40.0`; `cktir bench --suite all` remains `31/31 PASS`.

### B. Medium-Term (`v3.2.0`): Core Slimming & `cktir-flow` Plugin Convergence
- **Fixes Gap:** `R3`
- **Target Files:**
  - `src/cktir/schematic/` (lean built-in fallback boundary)
  - `src/cktir/sim.py`, `src/cktir/workbench.py`, `src/cktir/backends_eda.py`
  - `why250/cktir-flow` (companion plugin repository)
- **Concrete Scope:**
  1. Migrate heavy schematic placement/routing heuristics (advanced rip-up, multi-pass crossing minimization, publication aesthetics) into `why250/cktir-flow` behind `SchematicCompilerPlugin`, keeping a minimal, fast, 0-violation deterministic fallback in `src/cktir/schematic/`.
  2. Decompose `>950`-LOC core files (`sim.py`, `workbench.py`, `backends_eda.py`) into focused internal submodules while preserving 100% top-level import paths (`cktir.sdk`, `cktir.sim`, `cktir.backend`).
  3. Enforce an automated LOC budget check (`<= 14.0k` target / `<= 15.5k` hard ceiling) in CI.
- **Non-Goals & Guardrails:**
  - Do NOT break zero-dependency standalone operation of `cktir` when `cktir-flow` is not installed; preserve 100% `v0.1`/`v0.2` IR and CLI/MCP backward compatibility.
- **Risk & Mitigation:**
  - **Risk:** Slimming built-in schematic engine could drop hard-gate pass rate when `cktir-flow` is absent.
  - **Mitigation:** Run `cktir bench --suite all` in CI both *without* `cktir-flow` (built-in fallback must stay `100%` hard-gate clean) and *with* `cktir-flow` (aesthetic score parity/improvement).
- **Verification Commands & DoD:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  cktir bench --suite all --format json
  ```
  - `src/cktir/` non-blank LOC reduced to `<= 13.5k`; no single module in `src/cktir/` exceeds `750` non-blank LOC; `31/31` hard gates pass without optional plugins.

### C. Long-Term (`v3.3.0`): Foundry-Exact Open-PDK Electrical & PEX Signoff CI
- **Fixes Gap:** `R4`
- **Target Files:**
  - `.github/workflows/nightly-signoff.yml`
  - `benchmarks/external_pdk/testbenches/` (DC/AC/Tran signoff testbenches for SKY130, IHP SG13G2, GF180MCU)
  - `src/cktir/sim.py`, `src/cktir/bench.py`
- **Concrete Scope:**
  1. Add a Nightly CI job running inside `iic-jku/iic-osic-tools` (or pinned open-PDK SPICE model container) with real SKY130, IHP SG13G2 (PSP), and GF180MCU `ngspice` / `Xyce` device models.
  2. Author minimal declarative `@spec` testbenches for at least 1 representative circuit per PDK (e.g., SKY130 `opamp_cascode` AC gain/UGBW/PM + Magic RC PEX `pex-delta`, IHP SG13G2 `inverter_pex` / `iqmod_mfb_lpf` AC/Tran, GF180MCU `inv1` Pre vs Magic RC PEX delay `pex-delta`).
  3. Emit signed `FrozenRunSnapshot(track="process_exact_pex")` JSON artifacts nightly with automated degradation alerts (`pex_delta` threshold gates).
- **Non-Goals & Guardrails:**
  - Never add heavy PDK downloads or container pulls to PR-level CI (PR CI remains `< 2 min`, pure offline).
- **Risk & Mitigation:**
  - **Risk:** Real BSIM4/PSP PDK models can fail DC operating-point convergence (`GMIN` stepping / `.nodeset` sensitivity) across ngspice versions.
  - **Mitigation:** Pin container digest + ngspice version in `nightly-signoff.yml`, use standard `.option` convergence ladders (`reltol`/`gmin`/`source stepping`) in `NgspiceRunner`, and record exact simulator version in `FrozenRunSnapshot`.
- **Verification Commands & DoD:**
  ```bash
  # Executed inside open-PDK Nightly container
  cktir sim --pex benchmarks/external_pdk/netlists/gf180_inv1_pex.spice benchmarks/external_pdk/testbenches/gf180_inv1_tb.ckt.json
  cktir pex-delta --pre pre.metrics.json --pex pex.metrics.json
  ```
  - All 3 open PDKs (`sky130`, `ihp_sg13g2`, `gf180mcu`) pass live pre-layout + RC PEX post-layout electrical signoff in Nightly CI with `FrozenRunSnapshot(track="process_exact_pex")` archived.

## 4. Quantitative Acceptance Dashboard

| Metric | Current Baseline (`main@f0cd6f1`) | Short (`v3.1.3`) | Medium (`v3.2.0`) | Long (`v3.3.0`) |
|---|---|---|---|---|
| Verified benchmark circuits (`all`) | 31 (`100%` structural) | 31 (`100%` structural) | 31 (with & without plugin) | 31+ (+3 PDK live electrical TBs) |
| Zero-score circuits (`layout_score == 0.0`) | 2 (`isolated_switch`, `cdac_array_8b`) | **0** | **0** | **0** |
| Single-sheet `comparator_final` shorts | 1 | **0** | **0** | **0** |
| `src/cktir/` non-blank LOC | `15,360` | `<= 15,450` | **`<= 13,500`** | `<= 13,700` |
| Max single-module non-blank LOC | `1,140` (`sim.py`) | `<= 1,150` | **`<= 750`** | `<= 750` |
| Open PDKs with live Nightly PEX electrical signoff | 0 | 0 | 0 | **3** (SKY130, IHP SG13G2, GF180MCU) |

## 5. Completion Status (All Horizons Achieved)

- **Short-Term (`v3.1.3`, R1/R2) — COMPLETE:** Merged via PR `#60` (`7e8e475`). Eliminated all `0.0` score cliffs, resolved single-sheet `comparator_final` routing short (`0` shorts), synced release metadata, and stabilized heavy SAR ADC FFT tests.
- **Medium-Term (`v3.2.0`, R3) — COMPLETE:** Merged via PR `#61` (`a16c852`), PR `#63` (`909aa45`), `why250/cktir-flow` PR `#13` (`d2f939d`), and core slimming PR (`12,353` non-blank LOC `<= 13,500`, max module `662` LOC `<= 750`, zero third-party runtime dependencies, `cktir bench --suite all` `31/31` PASS both standalone `--compiler builtin` and with `--compiler flow` in dual-matrix CI).
- **Long-Term (`v3.3.0`, R4) — COMPLETE:** Merged via PR `#62` (`9fb5cc1`) and PR `#64` (`0cb0509`). Verified strictly green on Nightly container CI (`hpretl/iic-osic-tools` `2026.11` with `ngspice-47` + KLU + OpenVAF OSDI, Run `#48750466229`): all 3 open PDKs (`gf180mcu`, `ihp_sg13g2`, `sky130`) pass live pre-layout + Magic RC PEX signoff with signed `FrozenRunSnapshot(track="process_exact_pex")` artifacts.
