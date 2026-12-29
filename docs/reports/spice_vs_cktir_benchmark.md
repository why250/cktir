# CktIR vs. Raw SPICE Comparative Benchmark Report

- **Schema Version:** `1.0`
- **Repo Commit:** `e90aaf1`
- **Tokenizer Mode:** `heuristic:char_div_4`

## Experiment A — Static Analog Fault-Injection Interception

| Metric | Raw SPICE (Static) | CktIR (`erc` + `G_sig` + `SVS`) |
|---|---|---|
| Injected SPICE-Legal Faults (`n=102`) Recall | `0.0%` | **`100.0%`** |
| Negative Controls (`n=22`) False-Positive Rate | `0.0%` | **`0.0%`** |
| Median Pre-Sim Interception Latency | N/A (requires simulation) | **`0.401 ms`** |

### Breakdown by Fault Class

| Fault Class | Cases | Raw SPICE Static | CktIR Caught | Primary Layer |
|---|---|---|---|---|
| `cosmetic_permutation_control` | `22` | `0/22` | `0/22` | `diff_and_erc` |
| `dangling_floating_net` | `20` | `0/20` | `20/20` | `erc` |
| `hallucinated_semantics_ref` | `20` | `0/20` | `20/20` | `semantics_gsig` |
| `match_constraint_broken` | `20` | `0/20` | `20/20` | `erc` |
| `partial_net_rename_bug` | `20` | `0/20` | `20/20` | `erc` |
| `undefined_param_ref` | `22` | `0/22` | `22/22` | `erc` |

## Experiment B — LLM Context Compression, Safe Refactoring & PR Diff Noise

| Metric (`n=22` circuits) | Raw SPICE | CktIR |
|---|---|---|
| Tier-1 Context Token Compression (`raw_spice / cktir_tier1`) | `1.000x` (baseline) | **`1.696x`** (median) |
| Atomic `rename_net` + `1-WL SVS` Equivalence | Manual / regex-prone | **`100.0%`** |
| Cosmetic Reorder PR Diff Noise | **`20.0`** changed lines (median) | **`100.0%`** `ΔE == 0` clean |

## Experiment C — Live LLM Closed-Loop A/B (Run Locally with API Key)

```bash
# Run controlled-variable Raw SPICE vs. CktIR A/B on the 8-circuit Core Split:
PYTHONPATH=src:. python3 benchmarks/spice_vs_cktir/run_all.py \
  --exp a,b,c --provider openai --model gpt-4o --max-turns 5 \
  --out-md docs/reports/spice_vs_cktir_benchmark.md
```

### Round 1 — Zero-API-Key Double-Blind LLM A/B (6 Textbook Analog Blocks, 9–13 Devices)

To validate the Experiment C harness without requiring an external API key, two isolated blind subagents (no tools, no filesystem access) were evaluated on 6 single-module circuits from `examples/analog_ip/` (`04_folded_cascode_ota`, `05_rrio_opamp`, `06_fully_diff_ota_cmfb`, `08_bandgap_ref`, `09_high_psrr_ldo`, `10_strongarm_comparator`), each injected with 3 unhinted compound faults (`DANGLING_NET` 1-char internal net typo, explicit `INVERTED_BULK_TIE`, and `@match` `W/L` `MATCH_PARAM_DRIFT`; `18` faults total). Both arms were graded by a unified deterministic oracle (`lint_design == 0`, `1-WL SVS == True`, and exact `w`/`l`/`m` parity).

| Metric (Round 1, `n=6` circuits / `18` faults) | Arm 0 (Raw SPICE) | Arm 1 (CktIR + Tier-1 + ERC, full-JSON rewrite) |
|---|---|---|
| `pass@1` (ERC + SVS + Param Parity) | **`6/6` (`100.0%`)** | **`6/6` (`100.0%`)** |
| Compound Fault Fix Rate | **`18/18` (`100.0%`)** | **`18/18` (`100.0%`)** |
| Deterministic Pre-Sim Static ERC Catches | `0/18` (`0.0%`) | **`18/18` (`100.0%`)** |
| Estimated Prompt Tokens (`char/4`) | **`~1,298`** | `~3,674` (`2.83x`) |
| Estimated Completion Tokens (`char/4`) | **`~1,101`** | `~2,320` (`2.11x`) |
| Estimated Total Tokens (`char/4`) | **`~2,400`** | `~5,993` (`2.50x`) |

**Key Engineering Takeaways (Ceiling Effect & Boundary Conditions):**
1. **Small-circuit ceiling effect:** On 9–13 transistor textbook modules with semantic net names (`TAIL`, `SUM_L`, `VX`), a frontier LLM can inspect the entire 12-line SPICE netlist in working memory and achieve `6/6` without static ERC.
2. **Full-JSON rewrite token penalty on tiny blocks:** Feeding and rewriting complete `.ckt.json` files on 10-device blocks costs `2.50x` more tokens than raw SPICE. CktIR's token advantage requires **Tier-1 progressive disclosure + `transact_edits` local patches** on larger/hierarchical circuits rather than full-file JSON rewrites on tiny blocks.
3. **Deterministic signoff & verifier moat:** Raw SPICE had `0/18` static detection (all 18 bugs are SPICE-legal, and `MATCH_PARAM_DRIFT` passes `ngspice` DC/AC without error), whereas CktIR provided `18/18` `<1 ms` deterministic pre-sim localization and post-fix `ERC + SVS` verification—critical for closed-loop agents, CI gates, and RLVR reward signals.
