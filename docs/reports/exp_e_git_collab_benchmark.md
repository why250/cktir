# Experiment E — Real-Git Collaborative Management Benchmark Report

- **Schema Version:** `1.0`
- **Base Commit:** `9b003a1` (`2026-12-29 UTC`)
- **Environment:** Python `3.11.2` · `git version 2.39.5`
- **Standard Compliance:** [`BENCHMARK_STANDARD.md`](BENCHMARK_STANDARD.md) (Rules 1–6)
- **Committed Evidence Artifact:** [`exp_e_git_collab.json`](exp_e_git_collab.json)
- **Companion Report (Exp A–D):** [`spice_vs_cktir_benchmark.md`](spice_vs_cktir_benchmark.md)

## Reproduction Commands

```bash
# 1. Reproduce all Exp E real-git metrics from scratch (JSON + Markdown):
PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all \
  --exp e \
  --out-md /tmp/exp_e_repro.md \
  --out-json /tmp/exp_e_repro.json

# 2. Run Exp E deterministic unit & CLI integration test suite:
pytest -q tests/test_spice_vs_cktir_exp_e.py
```

All trials run real `git init`, `git commit`, `git checkout -b`, `git merge --no-edit`, and `git diff --numstat` subprocesses in isolated temporary repositories (`GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`).

---

## E1 — Parallel-Branch 3-Way `git merge` Conflict Rate & Semantic Integrity

Two engineers branch off `main` (`feat/branch_a` and `feat/branch_b`) to make disjoint electrical edits across three realistic collaboration tiers:
1. **`same_module_disjoint` (`n=12` built-in circuits):** Non-adjacent devices (`d_0` vs `d_{-1}`) in the same cell. Branch A edits `d_0` with realistic format save side effects (Xschem GUI canvas reflow `+20` grid shift; Raw SPICE netlist re-export; CktIR canonical `cktir fmt`). Branch B edits `d_{-1}`.
2. **`same_module_adjacent` (`n=12` built-in circuits — Honest Stress Case):** Immediately adjacent devices (`d_0` vs `d_1`) in the same cell.
3. **`multi_module_disjoint` (`n=10` disjoint module pairs across 4 real [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) hierarchies):** Branch A edits module `M_a`; Branch B edits disjoint module `M_b`. Compares per-module Xschem `.sch` files (fair hierarchical baseline), monolithic `.spice` (matching `serdes_sky130` repo layout), and modular per-module `.ckt.json` files.

| Merge Tier | Arm | Trials | Clean Merges | Conflicts | Conflict Rate | Both Edits Preserved | Silent Corruptions |
|---|---|---|---|---|---|---|---|
| `same_module_disjoint` | `xschem_sch` | `12` | `1` | `11` | `91.7%` | `8.3%` | `0` |
| `same_module_disjoint` | `raw_spice` | `12` | `0` | `12` | `100.0%` | `0.0%` | `0` |
| `same_module_disjoint` | `cktir` | `12` | `12` | `0` | **`0.0%`** | **`100.0%`** (`1-WL SVS`) | `0` |
| `same_module_adjacent` | `xschem_sch` | `12` | `5` | `7` | `58.3%` | `41.7%` | `0` |
| `same_module_adjacent` | `raw_spice` | `12` | `0` | `12` | `100.0%` | `0.0%` | `0` |
| `same_module_adjacent` | `cktir` | `12` | `0` | `12` | **`100.0%`** | **`0.0%`** | `0` |
| `multi_module_disjoint` | `xschem_sch` | `10` | `10` | `0` | `0.0%` | `100.0%` | `0` |
| `multi_module_disjoint` | `raw_spice` | `10` | `0` | `10` | `100.0%` | `0.0%` | `0` |
| `multi_module_disjoint` | `cktir` | `10` | `10` | `0` | **`0.0%`** | **`100.0%`** (Full Merkle) | `0` |

**Key Findings:**
- **Same-Cell Non-Adjacent Edits (`same_module_disjoint`):** Decoupling schematic coordinates from electrical topology via `cktir fmt` drops 3-way `git merge` conflicts from `91.7%` (Xschem `.sch`) / `100.0%` (Raw SPICE re-export) to **`0.0%`** (`12/12` clean merges, `100.0%` post-merge `1-WL SVS` verified).
- **Honest Boundary on Adjacent Lines (`same_module_adjacent`):** Plain line-based `git merge` still conflicts `100.0%` (`12/12`) on canonical `.ckt.json` when two engineers edit immediately adjacent single-line device entries (`d_0` and `d_1`). Notably, multi-line Xschem `.sch` had a *lower* conflict rate (`58.3%`) on this specific tier because its 4–6 line `C {...}` attribute blocks occasionally put `>= 3` unchanged lines between `d_1`'s shifted coordinate line and its edited parameter line. Eliminating adjacent-line conflicts in CktIR requires a dedicated JSON/AST Git merge driver (`gitattributes` `merge=cktir`).
- **Multi-Module Disjoint Edits (`multi_module_disjoint`):** Both modular per-module `.ckt.json` and per-module Xschem `.sch` achieve `0.0%` conflict (`10/10`), whereas monolithic `.spice` conflicts `100.0%` (`10/10`) on shared file headers.

---

## E2 — Cosmetic Schematic Churn Hiding 1 Real Electrical Bug in PR Review

Evaluates `48` real `git diff main..HEAD` Pull Requests across `24` circuits (`20` device-bearing built-in `analog_ip`/`sar_adc` circuits + `4` largest device-bearing modules from `serdes_sky130`):
- **`24` Bug-Hidden PRs:** Combine realistic cosmetic churn (Xschem canvas pan `+40,+20` + wire reorder; SPICE comment + reversed device order; CktIR reversed JSON key order + `intent_notes` update) with **1 foundry-legal electrical parameter perturbation** (zero `*_typo` naming leakage).
- **`24` Pure-Cosmetic Negative-Control PRs:** Apply identical cosmetic churn with **zero** electrical changes.

| Metric | Xschem `.sch` (Raw `git diff`) | Raw SPICE (Raw `git diff`) | CktIR (`cktir diff` `ΔE` + `1-WL SVS`) |
|---|---|---|---|
| Median Diff Lines on Bug-Hidden PRs (`n=24`) | `112.5` | `22.0` | **`1.0`** `ΔE` (raw JSON diff: `25.0`) |
| Median Signal-to-Noise Ratio (`1 / diff_lines`) | `0.89%` | `4.55%` | **`100.0%`** (exact `ΔE` pinpointing) |
| Bug-Hidden PR Detection Recall (`n=24`) | Line-only (buried in noise) | Line-only (buried in noise) | **`100.0%`** (`24/24`, `9.901 ms` median) |
| Pure-Cosmetic Control False-Positive Rate (`n=24`) | `100.0%` noisy (`24/24`) | `100.0%` noisy (`24/24`) | **`0.0%`** (`0/24` — `ΔE == 0`) |

**Key Finding:** Even when raw JSON text itself has `25.0` churned lines (because a contributor skipped `cktir fmt`), `cktir diff` (`diff_designs`) deterministically strips all key-order and metadata noise in **`9.9 ms`** median, flagging `24/24` (`100.0%`) hidden bugs with `1.0` exact `ΔE` delta and `0/24` (`0.0%`) false positives on pure-cosmetic PRs. In contrast, Xschem's `112.5` median diff lines bury a single-device bug at **`0.89%` SNR**.

---

## E3 — Module-Level Merkle Incremental Cache Reuse Across Multi-Commit Histories

Evaluates `6` sequential real Git commits (`3` cosmetic + `3` electrical) across all `4` real `serdes_sky130` hierarchies (`153` modules total, `24` commits, `918` module evaluations):
1. `cosmetic_all` (global tidy/comment across all modules)
2. `leaf_sizing` (1 transistor parameter edit in leaf module `L1`)
3. `cosmetic_leaf` (cosmetic-only tidy in `L1`)
4. `mid_sizing` (1 transistor parameter edit in mid-level module `M1`)
5. `top_comment` (cosmetic-only comment in top-level module)
6. `second_leaf_sizing` (1 transistor parameter edit in independent leaf module `L2`)

### Aggregate Reuse Summary

| Commit Slice | Monolithic Raw SPICE (`git diff`) | Per-Module Xschem `.sch` (`git diff` + Ancestor Cone) | CktIR Topological Merkle (`build_modules_index`) |
|---|---|---|---|
| **Overall Weighted Reuse (`918` mod-evals)** | `0.0%` | `67.7%` | **`91.2%`** |
| **Cosmetic Commits (`cosmetic_all`, `cosmetic_leaf`, `top_comment`)** | `0.0%` | `52.9%` | **`100.0%`** |
| **Electrical Commits (`leaf_sizing`, `mid_sizing`, `second_leaf_sizing`)** | `0.0%` | `82.3%` | **`82.3%`** (`44.066 ms` median) |

### Per-Hierarchy Breakdown

| Hierarchy (Modules) | Monolithic SPICE | Per-Module Xschem `.sch` (Overall / Cosmetic) | CktIR Merkle (Overall / Cosmetic / Electrical) |
|---|---|---|---|
| `serdes_bias_v2` (`17`) | `0.0%` | `74.5%` / `60.8%` | **`94.1%`** / **`100.0%`** / `88.2%` |
| `serdes_tx_sst_driver_5g_v6` (`9`) | `0.0%` | `55.6%` / `44.4%` | **`83.3%`** / **`100.0%`** / `66.7%` |
| `serdes_monitor` (`7`) | `0.0%` | `61.9%` / `47.6%` | **`88.1%`** / **`100.0%`** / `76.2%` |
| `serdes_pll_top_r6` (`120`) | `0.0%` | `67.9%` / `52.8%` | **`91.5%`** / **`100.0%`** / `83.1%` |

**Key Finding:** On real electrical commits, a well-structured per-module Xschem repo with dependency-cone tracking matches CktIR's electrical reuse (`82.3%` vs `82.3%`, e.g., editing a shared primitive wrapper like `serdes_nfet` in 120-module `serdes_pll_top_r6` properly invalidates all 49 parent modules, while editing a dedicated leaf invalidates only 1/120). CktIR's decisive `+23.5 pp` overall advantage (`91.2%` vs `67.7%`) comes from **`100.0%` cache reuse on cosmetic/schematic/documentation commits** (vs `52.9%` for file-hash-based Xschem `.sch` and `0.0%` for monolithic SPICE).

---

## Limitations & Threats to Validity

1. **Synthetic Self-Contained `.sch` Emitter vs. GUI Xschem Saves:** To keep `why250/cktir` CI zero-dependency, E1–E3 emit syntactically valid Xschem 3.4.5 `.sch` files directly from CktIR rather than driving an interactive Xschem GUI. Real GUI edits also rewrite wire routing junctions, bounding boxes, and `lab_pin.sym` positions, which can increase both diff noise and the risk of silent wire-overlap corruption beyond what our conservative grid-pan model measures.
2. **Adjacent-Line Conflicts Require a Semantic Merge Driver:** As shown in E1 `same_module_adjacent`, canonical single-line-per-device `.ckt.json` still hits `100.0%` line-level conflicts in plain `git merge` when two branches edit adjacent keys. A custom `cktir merge-driver` registered via `.gitattributes` is needed to resolve adjacent-key JSON merges automatically.
3. **File-Split SPICE Baseline:** E1 Tier 3 and E3 evaluate monolithic `.spice` (matching how `why250/serdes_sky130` stores netlists in Git). Splitting SPICE into one `.subckt` per file would match per-module Xschem's `0.0%` disjoint-module merge conflict rate and `82.3%` electrical-commit reuse, though text-only `git diff` would still lack `ΔE` cosmetic-vs-electrical separation (`E2`) and `100.0%` cosmetic Merkle invariance (`E3`).
4. **Static Topological Cache Reuse vs. Analog Simulation Cost:** E3 measures module-level Merkle cache hit rate (e.g., for ERC, SVS, netlist emission, and unit testbench caching). Full-chip transient/noise SPICE simulations that depend on top-level parasitics or coupled supply rails still require re-simulation whenever the top-level root Merkle hash changes.
