# CktIR vs. Raw SPICE Comparative Benchmark Report

- **Schema Version:** `1.0`
- **Repo Commit:** `ce56609` (updated `2026-12-29`)
- **Tokenizer Mode:** `heuristic:char_div_4` (offline & blind pilot estimates)
- **Committed Evidence Artifacts:**
  - Offline Exp A / B / D JSON: [`spice_vs_cktir_offline_abd.json`](spice_vs_cktir_offline_abd.json)
  - Hardened Exp D Blind Pilot Transcript & Grading JSON: [`exp_d_blind_pilot_transcript.json`](exp_d_blind_pilot_transcript.json)
  - Experiment E (Real-Git Collaborative Management) Report & JSON: [`exp_e_git_collab_benchmark.md`](exp_e_git_collab_benchmark.md) · [`exp_e_git_collab.json`](exp_e_git_collab.json)
  - Mandatory Future Benchmark Standard: [`BENCHMARK_STANDARD.md`](BENCHMARK_STANDARD.md)

## Reproduction Commands

```bash
# 1. Reproduce all deterministic offline metrics (Exp A + Exp B + Exp D dry-run):
PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all \
  --exp a,b,d \
  --out-md /tmp/spice_vs_cktir_repro.md \
  --out-json /tmp/spice_vs_cktir_repro.json

# 2. Run Exp D full test suite (69 deterministic oracle arm-turns + anti-leakage assertions):
pytest -q tests/test_spice_vs_cktir_exp_d.py

# 3. Run live multi-model API A/B & 3-arm sequential ECO (requires provider API key):
PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all \
  --exp a,b,c,d --provider openai --model gpt-4o --max-turns 5 \
  --out-md /tmp/live_report.md --out-json /tmp/live_report.json
```

---

## Experiment A — Static Analog Fault-Injection Interception

| Metric | Raw SPICE (Static) | CktIR (`erc` + `G_sig` + `SVS`) |
|---|---|---|
| Injected SPICE-Legal Faults (`n=102`) Recall | `0.0%` | **`100.0%`** |
| Negative Controls (`n=22`) False-Positive Rate | `0.0%` | **`0.0%`** |
| Median Pre-Sim Interception Latency | N/A (requires simulation) | **`0.404 ms`** |

### Breakdown by Fault Class

| Fault Class | Cases | Raw SPICE Static | CktIR Caught | Primary Layer |
|---|---|---|---|---|
| `cosmetic_permutation_control` | `22` | `0/22` | `0/22` | `diff_and_erc` |
| `dangling_floating_net` | `20` | `0/20` | `20/20` | `erc` |
| `hallucinated_semantics_ref` | `20` | `0/20` | `20/20` | `semantics_gsig` |
| `match_constraint_broken` | `20` | `0/20` | `20/20` | `erc` |
| `partial_net_rename_bug` | `20` | `0/20` | `20/20` | `erc` |
| `undefined_param_ref` | `22` | `0/22` | `22/22` | `erc` |

---

## Experiment B — LLM Context Compression, Safe Refactoring & PR Diff Noise

| Metric (`n=22` circuits) | Raw SPICE | CktIR |
|---|---|---|
| Tier-1 Context Token Compression (`raw_spice / cktir_tier1`) | `1.000x` (baseline) | **`1.696x`** (median) |
| Atomic `rename_net` + `1-WL SVS` Equivalence | Manual / regex-prone | **`100.0%`** |
| Cosmetic Reorder PR Diff Noise | **`20.0`** changed lines (median) | **`100.0%`** `ΔE == 0` clean |

---

## Experiment C — Live LLM Closed-Loop A/B (Pre-Standard Pilot, Rounds 1–3)

> **Evidence Note:** Rounds 1–3 were executed on `2026-12-28` as single-model, single-run zero-API-key blind agent pilots prior to adopting [`BENCHMARK_STANDARD.md`](BENCHMARK_STANDARD.md). Per-case raw JSON transcripts were not archived for Rounds 1–3; treat these figures as directional pilot findings until superseded by multi-model API runs with committed transcripts.

Three progressive rounds of isolated double-blind A/B experiments were executed (each arm running in a separate blind agent session with zero tools and zero filesystem access). All candidate patches across all three rounds were graded by the same deterministic Python oracle: `lint_design == 0` (ERC clean), `check_svs(golden, candidate).equivalent == True` (`1-WL SVS` topological isomorphism), and exact device parameter parity (`w`, `l`, `m`, `value`).

| Dimension | Round 1 (Small Textbook, Full-JSON Rewrite) | Round 2 (Large SKY130, Hinted, Decimal Drift) | Round 3 (Large SKY130, Unhinted, Legal Integer Drift) |
|---|---|---|---|
| Circuit Scale (`n=6` / `18` faults) | `9–13` devs (`66` total), semantic nets | `54–81` devs (`397` total), `net1..net51` | `54–81` devs (`397` total), `net1..net51` |
| Arm 1 Context & Edit Protocol | Full `.ckt.json` + ERC, full-JSON rewrite | Tier-1 Index + ERC + implicated slice (`29/397` devs) + local patch | Tier-1 Index + ERC + implicated slice (`29/397` devs) + local patch |
| Fault Hints & Width Perturbation | Unhinted; `×1.25` drift on small blocks | Hinted 3 fault classes; decimal `×1.17` drift | **Zero count/class hints; legal integer widths** (`16->12`, `24->16`, `12->8`, `64->48`, `8->6`) |
| **Arm 0 (Raw SPICE) `pass@1`** | `6/6` (`100.0%`) | `6/6` (`100.0%`) | **`5/6` (`83.3%`)** (1 FN + 1 FP regression) |
| **Arm 1 (CktIR) `pass@1`** | **`6/6` (`100.0%`)** | **`6/6` (`100.0%`)** | **`6/6` (`100.0%`)** (`0` FP) |
| **Static Pre-Sim ERC Catches** | `0/18` vs **`18/18`** | `0/18` vs **`18/18`** | `0/18` vs **`18/18`** |
| **Devices Scanned (Arm 0 vs Arm 1)** | `66` vs `66` | `397` vs **`29`** (`-92.7%`) | `397` vs **`29`** (`-92.7%`) |
| **Est. Total Tokens (`char/4`)** | `~2,400` vs `~5,993` (`2.50x` worse) | `~6,500` vs **`~3,956`** (**`1.64x`** saved) | `~6,421` vs **`~3,954`** (**`1.62x`** saved) |
| **Wall-Clock Latency (Arm 0 vs Arm 1)** | N/A | `~37s` vs **`~16s`** (**`2.31x`** faster) | `~80s` vs **`~18s`** (**`4.44x`** faster) |

### Key Failure Mode Observed in Round 3 (`circuit_5_7thj2tgy92`, 60 Devices)

- **Arm 0 (Raw SPICE):**
  - **False Negative (Missed Real Fault):** Failed to detect `XMNTAUX` (`w=6` vs. matched pair `XMBAUX` `w=8`), because `w=6` with `nf=2` appears syntactically and physically plausible without `@match` metadata.
  - **False Positive (Hallucinated Regression):** Actively corrupted healthy transistor `XMFN` from golden `w=390` (`nf=48`) to `w=384` (mistakenly normalizing `390` to `48 × 8`), failing `1-WL SVS` and parameter parity.
- **Arm 1 (CktIR Progressive Disclosure):** `6/6` `pass@1`, `0` false-positive edits, `18/18` `< 1 ms` static ERC catches.

---

## Experiment D — Multi-Turn Hierarchical ECO & Three-Arm Information Parity (`serdes_sky130`)

Experiment D evaluates three arms — `raw_spice`, `annotated_spice` (carrying identical `@match` and `@net` design-intent comments for strict information parity), and `cktir` (Tier-1 topological index + targeted module slice + `< 1 ms` static ERC) — across **4 real MIT-licensed SKY130 SerDes hierarchies** from [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) (`23` total sequential ECO turns, `69` arm-turns).

Every final audit turn injects **3 unhinted compound faults** (`MATCH_PARAM_DRIFT`, `INVERTED_BULK_TIE` on 4-pin PDK MOSFET wrappers, and `DANGLING_NET` using realistic schematic net names with zero `*_typo` cues) strictly into **untouched deep modules** disjoint from all earlier edited turns.

### 1. Deterministic Offline Dry-Run Audit (`n=4` Hierarchies, `23` Turns, Commit `ce56609`)

Source artifact: [`spice_vs_cktir_offline_abd.json`](spice_vs_cktir_offline_abd.json).

| Hierarchy (Modules / Elements / Turns) | `raw_spice` Prompt Tok / Scanned Elem | `annotated_spice` Prompt Tok / Scanned Elem | `cktir` Prompt Tok / Scanned Elem | Compression (vs Raw / Ann) | Pre-Sim ERC Catches (Raw / Ann / CktIR) |
|---|---|---|---|---|---|
| `serdes_bias_v2` (`17` / `226` / `5t`) | `25,418` / `1,130` | `26,213` / `1,130` | **`9,043` / `123`** | **`2.81×` / `2.90×`** | `0` / `0` / **`3`** |
| `serdes_tx_sst_driver_5g_v6` (`9` / `165` / `5t`) | `21,810` / `825` | `22,550` / `825` | **`7,555` / `121`** | **`2.89×` / `2.98×`** | `0` / `0` / **`4`** |
| `serdes_monitor` (`7` / `109` / `5t`) | `13,009` / `545` | `13,580` / `545` | **`6,207` / `107`** | **`2.10×` / `2.19×`** | `0` / `0` / **`3`** |
| `serdes_pll_top_r6` (`120` / `904` / `8t`) | `196,373` / `7,232` | `198,387` / `7,232` | **`59,886` / `212`** | **`3.28×` / `3.31×`** | `0` / `0` / **`3`** |
| **Total (`4` hierarchies / `23` turns)** | **`256,610` / `9,732`** | **`260,730` / `9,732`** | **`82,691` / `563`** (`-94.2%`) | **`3.10×` / `3.15×`** | **`0` / `0` / `13`** |

### 2. Hardened Two-Scale Stateless Blind Pilot (`serdes_bias_v2` T5 & `serdes_pll_top_r6` T8)

Source transcript & deterministic grading artifact: [`exp_d_blind_pilot_transcript.json`](exp_d_blind_pilot_transcript.json) (`2026-12-29`, 6 isolated stateless blind agent runs, zero tools other than reading the single prompt file).

Both audit turns injected 3 unhinted faults into untouched deep modules: `serdes_bg_fcota_v2.Xfb` (`w={wf} -> w=44`), `serdes_bg_fcota_v2.Xnca` (bulk `vss -> vdd`), and `serdes_ref_pbuf_v2.Xg9` (`en` net `s9 -> s9_d`).

| Audit Case | Arm | Faults Repaired | `erc_clean` | Cross-Module Regressions | Prompt Tokens (`char/4`) | Elements Scanned | Pre-Sim ERC Catches |
|---|---|---|---|---|---|---|---|
| `serdes_bias_v2` T5 (`17` mods / `226` elem) | `raw_spice` | `3/3` | `True` | `0` | `5,090` | `226` | `0` |
| `serdes_bias_v2` T5 (`17` mods / `226` elem) | `annotated_spice` | `3/3` | `True` | `0` | `5,249` | `226` | `0` |
| `serdes_bias_v2` T5 (`17` mods / `226` elem) | `cktir` | `3/3` | `True` | `0` | **`3,731`** (`1.41×`) | **`107`** (`-52.7%`) | **`3`** |
| `serdes_pll_top_r6` T8 (`120` mods / `904` elem) | `raw_spice` | `3/3` | `True` | `0` | `24,556` | `904` | `0` |
| `serdes_pll_top_r6` T8 (`120` mods / `904` elem) | `annotated_spice` | `3/3` | `True` | `0` | `24,808` | `904` | `0` |
| `serdes_pll_top_r6` T8 (`120` mods / `904` elem) | `cktir` | `3/3` | `True` | `0` | **`9,262`** (`2.68×`) | **`107`** (`-88.2%`) | **`3`** |

**Candid Pilot Interpretation:**
- **Structural & Efficiency Scaling:** On the 120-module / 1,831-line chip-level PLL audit turn, CktIR reduced single-turn context by **`2.68×`** (`24,808 -> 9,262` tokens; **`3.31×`** across all 8 turns), narrowed scanned elements by **`88.2%`** (`904 -> 107`, strictly the 2 ERC-flagged modules out of 120; **`-97.1%`** across all 8 turns), and surfaced all `3/3` faults deterministically prior to LLM invocation.
- **Why Accuracy Did Not Diverge in This Pilot:** All 3 arms repaired `3/3` faults on both scales. Two factors explain this ceiling effect on a frontier thinking model: (1) the prompt explicitly framed the turn as a fault audit, prompting exhaustive multi-pass scanning over 1,831 lines; and (2) even without `*_typo` cues, `w=44` contrasting with sibling `w={wf}` expressions and `s9_d` contrasting with the regular `s0..s15` decoder bus still provide syntactic anomaly signals to a high-reasoning-budget model.

---

## Limitations & Threats to Validity

1. **Pilot Sample Size & Model Diversity:** Both Exp C (Rounds 1–3) and Exp D blind pilots were single-model, single-seed runs (`n=1` per arm-case). They establish engineering mechanics and efficiency curves, not statistically significant cross-model `pass@k` bounds. Full publication claims require live multi-model, multi-seed API runs per [`BENCHMARK_STANDARD.md`](BENCHMARK_STANDARD.md).
2. **Pre-Standard Archive Gap (Exp C Rounds 1–3):** Exp C Rounds 1–3 pre-dated the transcript archival rule; only Exp D's hardened pilot has committed `prompt_sha256` + verbatim `raw_model_output` transcripts in [`exp_d_blind_pilot_transcript.json`](exp_d_blind_pilot_transcript.json).
3. **Standalone Audit Slices vs. Full 23-Turn Sequential Drift:** The Exp D blind pilot evaluated standalone stateless T5/T8 audit turns rather than running all 23 sequential turns end-to-end via live APIs; therefore `annotated_spice` multi-turn comment drift rate (`comment_drift_detected`) has not yet been measured under live multi-turn LLM execution.
4. **Heuristic Token Counts:** All reported token figures use `heuristic:char_div_4` (`len(text) // 4`). Exact billed token ratios will vary slightly by model tokenizer (BPE/SentencePiece) and should be verified from live provider `usage` fields.
5. **Scope of Static Signoff:** CktIR's `< 1 ms` ERC and `1-WL SVS` catch structural, connectivity, bulk-tie, and `@match` parameter-drift defects deterministically before simulation, but do not replace transient, AC, noise, or Monte Carlo SPICE simulation for analog performance signoff (phase margin, jitter, PSRR).
