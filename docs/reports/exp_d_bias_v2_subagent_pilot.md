# Exp D Full 5-Turn Sequential Blind Pilot (`serdes_bias_v2`)

- **Evidence Level:** **Single-Model Stateless Subagent Blind Pilot** (NOT a 3-model-tier publication sweep per [`BENCHMARK_STANDARD.md`](BENCHMARK_STANDARD.md) Rule 5)
- **Repo Base Commit:** `eb8df71` (`2026-12-29 UTC`, post-`#190` Exp C anti-leakage fix)
- **Provider / Model:** `sandbox_subagent:subagent-blind-pilot` (`temperature=0.0`, `seed=0`)
- **Tokenizer Mode:** `heuristic:char_div_4`
- **Verbatim JSONL Transcript:** [`exp_d_bias_v2_subagent_pilot_transcript.jsonl`](exp_d_bias_v2_subagent_pilot_transcript.jsonl) (`15` records: `5` sequential turns × `3` arms, each executed in a fresh isolated subagent context reading only its single prompt file)
- **Grading Harness:** Reused `benchmarks.spice_vs_cktir.exp_d_multiturn_hier` verbatim (`build_turn_prompt`, `apply_spice_patch`, `apply_cktir_patch`, `grade_eco_turn`)

## Aggregate Summary (`serdes_bias_v2`, 17 Modules / 226 Elements, 5 Sequential Turns)

| Arm | `passed` | `erc_clean` | Cross-Module Regressions | `comment_drift_detected` | Total Prompt Tokens | Total Completion Tokens | Total Elements Scanned | Pre-Sim ERC Catches |
|---|---|---|---|---|---|---|---|---|
| `raw_spice` | `5/5` | `5/5` | `0` | `0/5` | `25,440` | `377` | `1,130` | `0` |
| `annotated_spice` | `5/5` | `5/5` | `0` | `0/5` | `26,240` | `421` | `1,130` | `0` |
| **`cktir`** | **`5/5`** | **`5/5`** | **`0`** | `0/5` | **`9,043`** (`2.81×` / `2.90×`) | **`215`** (`1.75×` / `1.96×`) | **`123`** (`-89.1%`) | **`3`** |

## Per-Turn Breakdown

| Turn | ECO Kind | Target Module | Prompt Tokens (`raw` / `ann` / `cktir`) | Completion Tokens (`raw` / `ann` / `cktir`) | Elements Scanned (`spice` / `cktir`) | Pre-Sim ERC (`cktir`) | Passed (`raw` / `ann` / `cktir`) |
|---|---|---|---|---|---|---|---|
| `T1` | `matched_scaling` | `serdes_bias_cp_v2` | `5,080` / `5,239` / **`1,298`** | `47` / `111` / `51` | `226` / **`3`** | `0` | `True` / `True` / `True` |
| `T2` | `cross_hier_net_rename` | `serdes_bias_top_v2` | `5,088` / `5,248` / **`1,502`** | `190` / `170` / **`26`** | `226` / **`8`** | `0` | `True` / `True` / `True` |
| `T3` | `local_param_eco` | `serdes_bias_cml_v2` | `5,083` / `5,244` / **`1,211`** | `30` / `30` / `34` | `226` / **`2`** | `0` | `True` / `True` / `True` |
| `T4` | `coupled_constraint_eco` | `serdes_bias_cp_v2` | `5,092` / `5,252` / **`1,302`** | `32` / `32` / `28` | `226` / **`3`** | `0` | `True` / `True` / `True` |
| `T5` | `unhinted_deep_fault_audit` | `serdes_bg_fcota_v2` | `5,097` / `5,257` / **`3,730`** | `78` / `78` / `76` | `226` / **`107`** | **`3`** | `True` / `True` / `True` |

## Candid Interpretation & Limitations

1. **Consistent Efficiency & Pre-Sim Catch Gains:** Across the full 5-turn sequential ECO sequence, CktIR reduced total prompt tokens by **`2.81×`** vs `raw_spice` (**`2.90×`** vs `annotated_spice`), cut completion patch tokens by **`1.75×` / `1.96×`**, narrowed scanned elements by **`89.1%`** (`1,130 -> 123`), and deterministically surfaced all **`3/3`** Turn 5 injected deep faults before invoking the LLM.
2. **Negative Result — Zero Comment Drift (`0/5`):** On this 17-module / 226-element hierarchy, the `annotated_spice` arm kept `@match` and `@net` comments synchronized across all 5 turns (`comment_drift_detected == False` on every turn).
3. **Ceiling Effect & Publication Boundary:** All three arms scored `5/5` with `0` cross-module regressions. Because all 15 isolated calls ran on a single frontier model tier with `heuristic:char_div_4` token estimates (no live BPE `usage` fields or API latency), this pilot establishes end-to-end multi-turn mechanics and efficiency — **not** statistically significant cross-model `pass@k` divergence. Multi-model, multi-seed API runs across economy/mid/frontier tiers and larger hierarchies (e.g., 120-module `serdes_pll_top_r6`) remain required for publication claims under `BENCHMARK_STANDARD.md` Rule 5.
