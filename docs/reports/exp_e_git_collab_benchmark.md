# Experiment E — Real-Git Collaborative Management Benchmark Report

- **Schema Version:** `1.0`
- **Base Commit:** `e2d0c09` (`2026-12-29 UTC`, post-Wave 1 `#180`/`#181`/`#182`)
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

Two engineers branch off `main` (`feat/branch_a` and `feat/branch_b`) to make disjoint electrical edits across three realistic collaboration tiers and four arms (`xschem_sch`, `raw_spice`, plain line-based `cktir`, and `cktir_merge_driver` via `.gitattributes` `*.ckt.json merge=cktir`):
1. **`same_module_disjoint` (`n=12` built-in circuits):** Non-adjacent devices (`d_0` vs `d_{-1}`) in the same cell. Branch A edits `d_0` with realistic format save side effects (Xschem GUI canvas reflow `+20` grid shift; Raw SPICE netlist re-export; CktIR canonical `cktir fmt`). Branch B edits `d_{-1}`.
2. **`same_module_adjacent` (`n=12` built-in circuits — Honest Stress Case):** Immediately adjacent devices (`d_0` vs `d_1`) in the same cell.
3. **`multi_module_disjoint` (`n=10` disjoint module pairs across 4 real [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) hierarchies):** Branch A edits module `M_a`; Branch B edits disjoint module `M_b`. Compares per-module Xschem `.sch` files (fair hierarchical baseline), monolithic `.spice` (matching `serdes_sky130` repo layout), modular per-module `.ckt.json` files, and modular `.ckt.json` with `cktir merge-driver`.

| Merge Tier | Arm | Trials | Clean Merges | Conflicts | Conflict Rate | Both Edits Preserved | Silent Corruptions |
|---|---|---|---|---|---|---|---|
| `same_module_disjoint` | `xschem_sch` | `12` | `1` | `11` | `91.7%` | `8.3%` | `0` |
| `same_module_disjoint` | `raw_spice` | `12` | `0` | `12` | `100.0%` | `0.0%` | `0` |
| `same_module_disjoint` | `cktir` | `12` | `12` | `0` | **`0.0%`** | **`100.0%`** (`1-WL SVS`) | `0` |
| `same_module_disjoint` | `cktir_merge_driver` | `12` | `12` | `0` | **`0.0%`** | **`100.0%`** (`1-WL SVS`) | `0` |
| `same_module_adjacent` | `xschem_sch` | `12` | `5` | `7` | `58.3%` | `41.7%` | `0` |
| `same_module_adjacent` | `raw_spice` | `12` | `0` | `12` | `100.0%` | `0.0%` | `0` |
| `same_module_adjacent` | `cktir` | `12` | `0` | `12` | `100.0%` | `0.0%` | `0` |
| `same_module_adjacent` | `cktir_merge_driver` | `12` | `12` | `0` | **`0.0%`** | **`100.0%`** (`1-WL SVS`) | `0` |
| `multi_module_disjoint` | `xschem_sch` | `10` | `10` | `0` | `0.0%` | `100.0%` | `0` |
| `multi_module_disjoint` | `raw_spice` | `10` | `0` | `10` | `100.0%` | `0.0%` | `0` |
| `multi_module_disjoint` | `cktir` | `10` | `10` | `0` | **`0.0%`** | **`100.0%`** (Full Merkle) | `0` |
| `multi_module_disjoint` | `cktir_merge_driver` | `10` | `10` | `0` | **`0.0%`** | **`100.0%`** (Full Merkle) | `0` |

**Key Findings:**
- **Same-Cell Non-Adjacent Edits (`same_module_disjoint`):** Decoupling schematic coordinates from electrical topology via `cktir fmt` drops 3-way `git merge` conflicts from `91.7%` (Xschem `.sch`) / `100.0%` (Raw SPICE re-export) to **`0.0%`** (`12/12` clean merges, `100.0%` post-merge `1-WL SVS` verified).
- **Adjacent-Line Stress Case Resolved (`same_module_adjacent`):** Plain line-based `git merge` conflicts `100.0%` (`12/12`) on canonical `.ckt.json` when two engineers edit immediately adjacent single-line device entries (`d_0` and `d_1`). Enabling the semantic 3-way JSON driver (`cktir git-setup --write-gitattributes` / `cktir merge-driver`) drops adjacent-line conflicts from **`100.0%` (`12/12`) to `0.0%` (`0/12`)** with **`100.0%` (`12/12`)** post-merge `1-WL SVS` equivalence and `0` silent corruptions, achieving `34/34` (`0.0%` conflict) across all three tiers.
- **Multi-Module Disjoint Edits (`multi_module_disjoint`):** Modular per-module `.ckt.json` (with or without `cktir merge-driver`) and per-module Xschem `.sch` achieve `0.0%` conflict (`10/10`), whereas monolithic `.spice` conflicts `100.0%` (`10/10`) on shared file headers.

---

## E2 — Cosmetic Schematic Churn Hiding 1 Real Electrical Bug in PR Review

Evaluates `48` real `git diff main..HEAD` Pull Requests across `24` circuits (`20` device-bearing built-in `analog_ip`/`sar_adc` circuits + `4` largest device-bearing modules from `serdes_sky130`):
- **`24` Bug-Hidden PRs:** Combine realistic cosmetic churn (Xschem canvas pan `+40,+20` + wire reorder; SPICE comment + reversed device order; CktIR reversed JSON key order + `intent_notes` update) with **1 foundry-legal electrical parameter perturbation** (zero `*_typo` naming leakage).
- **`24` Pure-Cosmetic Negative-Control PRs:** Apply identical cosmetic churn with **zero** electrical changes.

| Metric | Xschem `.sch` (Raw `git diff`) | Raw SPICE (Raw `git diff`) | CktIR (`cktir diff` `ΔE` + `1-WL SVS`) |
|---|---|---|---|
| Median Diff Lines on Bug-Hidden PRs (`n=24`) | `112.5` | `22.0` | **`1.0`** `ΔE` (raw JSON diff: `25.0`) |
| Median Signal-to-Noise Ratio (`1 / diff_lines`) | `0.89%` | `4.55%` | **`100.0%`** (exact `ΔE` pinpointing) |
| Bug-Hidden PR Detection Recall (`n=24`) | Line-only (buried in noise) | Line-only (buried in noise) | **`100.0%`** (`24/24`, `1.280 ms` median) |
| Pure-Cosmetic Control False-Positive Rate (`n=24`) | `100.0%` noisy (`24/24`) | `100.0%` noisy (`24/24`) | **`0.0%`** (`0/24` — `ΔE == 0`) |

**Key Finding:** Even when raw JSON text itself has `25.0` churned lines (because a contributor skipped `cktir fmt`), `cktir diff` (`diff_designs` with hierarchical Merkle SVS pruning) deterministically strips all key-order and metadata noise in **`1.28 ms`** median (down from `9.90 ms` pre-Wave 1), flagging `24/24` (`100.0%`) hidden bugs with `1.0` exact `ΔE` delta and `0/24` (`0.0%`) false positives on pure-cosmetic PRs. In contrast, Xschem's `112.5` median diff lines bury a single-device bug at **`0.89%` SNR**.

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
| **Electrical Commits (`leaf_sizing`, `mid_sizing`, `second_leaf_sizing`)** | `0.0%` | `82.3%` | **`82.3%`** (`6.460 ms` median) |

### Per-Hierarchy Breakdown

| Hierarchy (Modules) | Monolithic SPICE | Per-Module Xschem `.sch` (Overall / Cosmetic) | CktIR Merkle (Overall / Cosmetic / Electrical) |
|---|---|---|---|
| `serdes_bias_v2` (`17`) | `0.0%` | `74.5%` / `60.8%` | **`94.1%`** / **`100.0%`** / `88.2%` |
| `serdes_tx_sst_driver_5g_v6` (`9`) | `0.0%` | `55.6%` / `44.4%` | **`83.3%`** / **`100.0%`** / `66.7%` |
| `serdes_monitor` (`7`) | `0.0%` | `61.9%` / `47.6%` | **`88.1%`** / **`100.0%`** / `76.2%` |
| `serdes_pll_top_r6` (`120`) | `0.0%` | `67.9%` / `52.8%` | **`91.5%`** / **`100.0%`** / `83.1%` |

**Key Finding:** On real electrical commits, a well-structured per-module Xschem repo with dependency-cone tracking matches CktIR's electrical reuse (`82.3%` vs `82.3%`, e.g., editing a shared primitive wrapper like `serdes_nfet` in 120-module `serdes_pll_top_r6` properly invalidates all 49 parent modules, while editing a dedicated leaf invalidates only 1/120). CktIR's decisive `+23.5 pp` overall advantage (`91.2%` vs `67.7%`) comes from **`100.0%` cache reuse on cosmetic/schematic/documentation commits** (vs `52.9%` for file-hash-based Xschem `.sch` and `0.0%` for monolithic SPICE), now directly usable in `cktir sim --cache` and `cktir materialize --cache`.

---

## Limitations & Threats to Validity

1. **Synthetic Self-Contained `.sch` Emitter vs. GUI Xschem Saves:** To keep `why250/cktir` CI zero-dependency, E1–E3 emit syntactically valid Xschem 3.4.5 `.sch` files directly from CktIR rather than driving an interactive Xschem GUI. Real GUI edits also rewrite wire routing junctions, bounding boxes, and `lab_pin.sym` positions, which can increase both diff noise and the risk of silent wire-overlap corruption beyond what our conservative grid-pan model measures.
2. **True Same-Key Conflicts Remain Manual:** While `cktir merge-driver` eliminates `100.0%` of adjacent-key line conflicts (`12/12` -> `0/12`), two branches editing the exact same device key (`devices.M1`) with different values still intentionally exit `1` with conflict markers for engineer review, and post-merge ERC rejects newly introduced hard ERC errors.
3. **File-Split SPICE Baseline:** E1 Tier 3 and E3 evaluate monolithic `.spice` (matching how `why250/serdes_sky130` stores netlists in Git). Splitting SPICE into one `.subckt` per file would match per-module Xschem's `0.0%` disjoint-module merge conflict rate and `82.3%` electrical-commit reuse, though text-only `git diff` would still lack `ΔE` cosmetic-vs-electrical separation (`E2`) and `100.0%` cosmetic Merkle invariance (`E3`).
4. **Static Topological Cache Reuse vs. Analog Simulation Cost:** E3 measures module-level Merkle cache hit rate (e.g., for ERC, SVS, netlist emission, and unit testbench caching). Full-chip transient/noise SPICE simulations that depend on top-level parasitics or coupled supply rails still require re-simulation whenever the top-level root Merkle hash changes.
