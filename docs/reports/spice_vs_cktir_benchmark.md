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
