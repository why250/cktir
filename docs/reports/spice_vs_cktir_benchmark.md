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

## Experiment C — Live LLM Closed-Loop A/B

```bash
# Run controlled-variable Raw SPICE vs. CktIR A/B locally with an API key:
PYTHONPATH=src:. python3 benchmarks/spice_vs_cktir/run_all.py \
  --exp a,b,c --provider openai --model gpt-4o --max-turns 5 \
  --out-md docs/reports/spice_vs_cktir_benchmark.md
```

### Zero-API-Key Double-Blind LLM A/B Progression (Rounds 1–3)

To validate the Experiment C harness with real LLM reasoning without requiring an external API key, three progressive rounds of isolated double-blind A/B experiments were executed (each arm running in a separate blind agent session with zero tools and zero filesystem access). All candidate patches across all three rounds were graded by the same deterministic Python oracle: `lint_design == 0` (ERC clean), `check_svs(golden, candidate).equivalent == True` (`1-WL SVS` topological isomorphism), and exact device parameter parity (`w`, `l`, `m`, `value`).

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

#### Round 1 — 6 Textbook Analog Blocks (`9–13` Devices, Full-JSON Rewrite)

Evaluated on 6 single-module circuits from `examples/analog_ip/` (`04_folded_cascode_ota`, `05_rrio_opamp`, `06_fully_diff_ota_cmfb`, `08_bandgap_ref`, `09_high_psrr_ldo`, `10_strongarm_comparator`), each injected with 3 compound faults (`DANGLING_NET`, `INVERTED_BULK_TIE`, `MATCH_PARAM_DRIFT`; `18` faults total).

- **Arm 0 (Raw SPICE):** `6/6` `pass@1`, `0/18` static ERC, `~1,298` prompt / `~1,101` completion / `~2,400` total est. tokens.
- **Arm 1 (CktIR full-JSON rewrite):** `6/6` `pass@1`, `18/18` static ERC, `~3,674` prompt / `~2,320` completion / `~5,993` total est. tokens (`2.50x` overhead).
- **Finding:** Exposes two boundary conditions: (1) on 10-device blocks with semantic net names (`TAIL`, `SUM_L`, `VX`), frontier LLMs hit a `6/6` ceiling without ERC; (2) full-file JSON rewrite on tiny blocks loses on token cost—motivating Tier-1 progressive disclosure + local patch edits.

#### Round 2 — 6 Real SKY130 Circuits (`54–81` Devices, `397` Total, Progressive Disclosure + Local Patch)

Evaluated on 6 real SKY130 analog circuits (`54–81` devices each, `397` devices total) with all internal nets anonymized (`net1..net51`), switching Arm 1 to **Tier-1 Index + Pre-Sim ERC + Implicated Device Slice (`29/397` devices, `-92.7%`) + Local Patch** while giving Arm 0 equivalent local-line SPICE patching.

- **Arm 0 (Raw SPICE):** `6/6` `pass@1`, `0/18` static ERC, `~6,115` prompt / `~386` completion / `~6,500` total est. tokens, `~37s` wall-clock.
- **Arm 1 (CktIR Progressive Disclosure):** `6/6` `pass@1`, `18/18` static ERC, `~3,461` prompt (`1.77x` compression) / `~494` completion / `~3,956` total est. tokens (`1.64x` / `39.1%` saved), `~16s` wall-clock (`2.31x` faster).
- **Finding:** Progressive disclosure + local patching completely inverted the token and latency curves at realistic circuit scale. However, decimal `×1.17` width perturbations (e.g., `w=18.72`, `w=28.08`) acted as visual anomalies in raw SPICE, still allowing Arm 0 to reach `6/6`.

#### Round 3 — Unhinted Legal-Integer Drift Stress Test (`pass@1` Divergence)

Retained the exact same 6 de-semanticized SKY130 circuits (`397` devices total) and progressive-disclosure protocol from Round 2, but removed **all visual giveaways and prompt hints**:
1. Replaced decimal `×1.17` drift with **legal integer widths** indistinguishable from valid SKY130 sizing (`16->12`, `24->16`, `12->8`, `64->48`, `8->6`).
2. Removed fault count and fault category hints from both arms' prompts.

- **Arm 0 (Raw SPICE):** Dropped to **`5/6` (`83.3%`) `pass@1`**, `0/18` static ERC, `~6,056` prompt / `~364` completion / `~6,421` total est. tokens, **`~80s` wall-clock**.
  - **Failure Analysis (`circuit_5_7thj2tgy92`, 60 devices):**
    - **False Negative (Missed Real Fault):** Failed to detect `XMNTAUX` (`w=6` vs. matched pair `XMBAUX` `w=8`), because `w=6` with `nf=2` appears syntactically and physically plausible without `@match` constraint metadata.
    - **False Positive (Hallucinated Regression):** Actively corrupted a healthy transistor `XMFN` from golden `w=390` (`nf=48`) to `w=384` (mistakenly "normalizing" `390` to `48 × 8 = 384`), causing `1-WL SVS` and parameter parity failure.
- **Arm 1 (CktIR Progressive Disclosure):** Maintained **`6/6` (`100.0%`) `pass@1`**, **`0` false-positive edits**, `18/18` `<1 ms` static ERC catches, `~3,460` prompt (`1.75x` compression) / `~494` completion / `~3,954` total est. tokens (`1.62x` / `38.4%` saved), **`~18s` wall-clock (`4.44x` faster)**.
  - *Note on `1-WL SVS` equivalence:* On 4 of the 6 circuits, Arm 1 resolved the dangling-net split by reconnecting the opposite degree-1 terminal onto the split net ID; `check_svs` verified `100%` topological isomorphism to golden regardless of arbitrary anonymized net numbering.

**Summary of Engineering Takeaways:**
1. **When CktIR wins (and when it doesn't):** On tiny 10-device textbook modules with full-file JSON rewrites (Round 1), CktIR adds token overhead (`2.50x`). On realistic 50–80+ device de-semanticized analog blocks with progressive disclosure + local patching (Rounds 2–3), CktIR cuts tokens by **`38–39%` (`1.62–1.64x`)**, cuts scanned devices by **`92.7%`**, and speeds up LLM repair by **`2.31–4.44x`**.
2. **Why `pass@1` diverges without visual giveaways (Round 3):** Once width perturbations look like legal integer foundry parameters and prompts omit fault-count hints, raw SPICE forces the LLM to guess intent from 60+ anonymous netlist lines—simultaneously causing **missed faults (FN)** and **unrequested edits to healthy devices (FP)**. CktIR's explicit `@match` constraints, `<1 ms` deterministic ERC, and `1-WL SVS` signoff eliminate both failure modes.
