# Experiment F: `cktir check --fix` AST Linter & Auto-Fix Benchmark

- **Baseline Commit:** `562b5e9`
- **Mode:** 100% deterministic offline benchmark (zero LLM API calls, zero external binaries)
- **Standard Compliance:** [`BENCHMARK_STANDARD.md`](BENCHMARK_STANDARD.md) (Rules 1–6)

## 1. F1 — Safe Canonical Formatting (`F001`) & `@match` Dedup (`F002`)

| Arm | Cases | Fixed Rate | 1-WL SVS Invariance | Silent Regression | Median Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `cktir_check_safe` | 12 | 100.0% | 100.0% | 0.0% | 2.603 |
| `raw_spice_regex` | 12 | 50.0% | 100.0% | 0.0% | 0.069 |

## 2. F2 — Unsafe Electrical Repair (`E002` Bulk Tie + `M001` Match Drift) & Negative Controls

| Arm | Fault Cases | Control Cases | Repair Recall | Control FPR | Exact Rail Preserved | Silent Regression | Median Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `cktir_check_unsafe` | 12 | 12 | 100.0% | 0.0% | 100.0% | 0.0% | 1.343 |
| `cktir_check_safe` | 12 | 12 | 0.0% | 0.0% | 100.0% | 0.0% | 1.000 |
| `raw_spice_regex` | 12 | 12 | 50.0% | 0.0% | 25.0% | 75.0% | 0.013 |

## 3. F3 — Batch CI / Pre-Commit Directory Scaling (`cktir.toml`)

| Scale (Files) | Files Checked | Findings | Run 1 (ms) | Run 2 (ms) | ms / File | Cross-Run Deterministic |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 10 | 10 | 0 | 5.19 | 5.15 | 0.519 | YES |
| 50 | 50 | 0 | 25.19 | 22.93 | 0.504 | YES |
| 100 | 100 | 0 | 46.39 | 45.74 | 0.464 | YES |

## 4. Negative Findings & Scope Disclosures

1. **Safe vs. Unsafe Boundary (`--unsafe-fixes`):** `cktir check --fix` without `--unsafe-fixes` intentionally refuses to auto-repair `E002` and `M001` (`0.0%` repair recall on F2) because altering net connectivity or device sizing changes circuit electrical behavior and requires explicit engineer opt-in.
2. **2-Device `M001` Canonical Width Heuristic:** When a 2-device `@match` pair drifts (`w_1 != w_2`), `_fix_m001` harmonizes to the first-listed device's width (`vbr[0]`) because there is no majority vote; if the first device was the erroneous one, the engineer should review `--diff` before applying `--unsafe-fixes`.
3. **Isolated-Well / Body-Biased MOSFETs:** Designs with intentional forward/reverse body-biasing or isolated deep N-well bulk nets should disable `E002` via `cktir.toml` (`ignore = ["E002"]`) rather than running `--unsafe-fixes` blindly.
4. **Fairness of Raw SPICE Regex Baseline:** The Raw SPICE regex baseline achieves `0.0%` control FPR and accurately fixes `E002` when rails are standard uppercase `VDD`/`VSS`, but cannot preserve custom/mixed-case rails (`AVDD`/`AVSS`, `vdd`/`vss`, `VPWR`/`VGND`) without full netlist symbol resolution and cannot repair `M001` because SPICE has no executable `@match` AST.
