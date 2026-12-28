# CktIR vs. Raw SPICE Comparative Benchmark Plan (`Exp A / B / C`)

> **Baseline:** `origin/main@d8d3788` (`v6.0.0`, `48` modules in `src/cktir/`, `Ring-1 = 9,077 / 9,240`, `Ring-2 = 2,230 / 2,260`, total `11,307 / 11,500` non-blank LOC, `407` pytest tests collected, `0` open PRs).
> **Objective:** Build a reproducible, falsifiable, three-experiment benchmark suite under `benchmarks/spice_vs_cktir/` (Ring-3, `+0` LOC in `src/cktir/`) that quantitatively proves—or falsifies—CktIR's advantages over raw SPICE across (A) static analog fault interception, (B) LLM context compression & zero-regression refactoring/diffing, and (C) real LLM closed-loop electrical signoff (`pass@1`, iterations, token cost, and wasted simulator runs).
> **Related Docs:** [`docs/architecture.md`](../architecture.md), [`docs/improvement-plan-template.md`](../improvement-plan-template.md), [`docs/reports/touchstone3_serdes_level0_vs_level1.md`](../reports/touchstone3_serdes_level0_vs_level1.md), [`benchmarks/agent_eval/manifest.json`](../../benchmarks/agent_eval/manifest.json).

---

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | No quantitative Raw SPICE vs. CktIR fault-interception benchmark | `src/cktir/erc.py:lint_design`, `src/cktir/semantics.py:audit_semantics`, `src/cktir/svs.py:check_svs` exist and pass unit tests, but no benchmark compares CktIR pre-sim interception against raw `ngspice` on syntactically valid SPICE-legal analog bugs. | Deterministic 6-class fault-injection benchmark (`Exp A`) reporting Recall, FPR, and median interception latency (`ms`) for CktIR vs. Raw SPICE. |
| **G2** | No measured LLM context-compression or PR diff noise-reduction evidence | `src/cktir/index.py:build_modules_index`, `diff_designs`, `src/cktir/refactor.py:rename_net` & `transact_edits` are implemented, but no script quantifies token compression or cosmetic diff filtering across `benchmarks/analog_ip`, `benchmarks/sar_adc`, and external PDK netlists. | Reproducible `Exp B` benchmark measuring Token Compression Ratio, `1-WL SVS` refactor invariance (`100%`), and cosmetic diff noise rejection (`ΔE == 0`). |
| **G3** | North Star KPI #3 (`Agent Electrical Signoff Gain`) has manifest only, no runnable LLM A/B harness | `benchmarks/agent_eval/manifest.json` defines `22` tasks and `pass_at_1`/`median_iterations`/`mcp_token_budget`, and `docs/reports/touchstone3_serdes_level0_vs_level1.md` currently shows a flat `100.0 -> 100.0` tie (`svg_changed=False`) on 4 small hermetic blocks with zero real LLM runs. | Controlled-variable LLM A/B harness (`Exp C`) comparing Arm 0 (Raw SPICE + raw `ngspice` logs) vs. Arm 1 (CktIR + `semantics` + ERC/`@spec` verifier) with offline `MockLLMProvider` for CI and real OpenAI/Gemini/Anthropic API adapters for live signoff. |
| **G4** | No unified benchmark report generator for README / paper citations | `benchmarks/run_bench.py` runs simulation/ERC checks only; no unified comparative report under `docs/reports/`. | Single CLI (`benchmarks/spice_vs_cktir/run_all.py`) emitting versioned JSON + Markdown report (`docs/reports/spice_vs_cktir_benchmark.md`) with clear separation between deterministic (`Exp A/B`) and live-LLM (`Exp C`) tables. |

---

## 2. Wave DAG & Execution Matrix (Dependencies, Write-Set, Quota & Risk)

> All implementation code lives strictly in Ring-3 (`benchmarks/spice_vs_cktir/`) and `tests/` so **`src/cktir/` net `+LOC == 0`** (preserving full `Ring-1 <= 9,240` and frozen `Ring-2 <= 2,260` headroom).

| Wave | PR | Repo & Branch | Fixes | Depends On | Parallel With | Allowed Write-Set (Disjoint Within Wave) | `src/cktir/` `+LOC` | `benchmarks/` Est. LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|---|---|---|---|
| **Wave 0** | **PR-0** | `cktir` `feat/bench-spice-vs-cktir-contracts` | Contracts | `origin/main` | None (unlocks Wave 1) | `benchmarks/spice_vs_cktir/__init__.py`, `benchmarks/spice_vs_cktir/schema.py`, `benchmarks/spice_vs_cktir/corpus.py`, `tests/test_spice_vs_cktir_schema.py` | `0` | `<= 220` | Low | `+2s` |
| **Wave 1A** | **PR-1A** | `cktir` `feat/bench-exp-a-fault-injection` | G1 | PR-0 | PR-1B, PR-1C | `benchmarks/spice_vs_cktir/exp_a_fault_injection.py`, `tests/test_exp_a_fault_injection.py` | `0` | `<= 320` | Low | `+4s` |
| **Wave 1B** | **PR-1B** | `cktir` `feat/bench-exp-b-context-and-diff` | G2 | PR-0 | PR-1A, PR-1C | `benchmarks/spice_vs_cktir/exp_b_context_and_diff.py`, `tests/test_exp_b_context_and_diff.py` | `0` | `<= 280` | Low | `+4s` |
| **Wave 1C** | **PR-1C** | `cktir` `feat/bench-exp-c-llm-ab-harness` | G3 | PR-0 | PR-1A, PR-1B | `benchmarks/spice_vs_cktir/llm_providers.py`, `benchmarks/spice_vs_cktir/exp_c_llm_ab.py`, `tests/test_exp_c_llm_ab.py` | `0` | `<= 420` | Medium | `+5s` |
| **Wave 2** | **PR-2** | `cktir` `feat/bench-spice-vs-cktir-report-join` | G4 | PR-1A, PR-1B, PR-1C | None | `benchmarks/spice_vs_cktir/run_all.py`, `docs/reports/spice_vs_cktir_benchmark.md`, `benchmarks/README.md`, `tests/test_spice_vs_cktir_join.py` | `0` | `<= 220` | Low | `+5s` |

---

## 3. Track PR Specifications

### PR-0 (`Wave 0`): Shared Benchmark Schemas, Token Proxy & Corpus Loader
- **Fixes Gap:** Contract foundation for `G1`–`G4`
- **Branch & Base:** `feat/bench-spice-vs-cktir-contracts` from `origin/main`
- **Allowed Write-Set:**
  - `benchmarks/spice_vs_cktir/__init__.py`
  - `benchmarks/spice_vs_cktir/schema.py`
  - `benchmarks/spice_vs_cktir/corpus.py`
  - `tests/test_spice_vs_cktir_schema.py`
- **Forbidden Shared Files:** Do NOT edit any file in `src/cktir/`, `docs/architecture.md`, or `benchmarks/README.md`.
- **Interface & Schema Contracts:**
  - `FaultCaseResult(case_id: str, fault_class: str, circuit_id: str, spice_caught: bool, cktir_caught: bool, cktir_layer: str, cktir_ms: float, spice_ms: float | None)`
  - `ContextDiffResult(circuit_id: str, raw_spice_tokens: int, cktir_full_tokens: int, cktir_tier1_tokens: int, compression_ratio: float, refactor_svs_pass: bool, raw_diff_lines: int, cktir_delta_e_count: int)`
  - `LlmArmRun(task_id: str, arm: Literal["raw_spice", "cktir"], passed: bool, pass_turn: int | None, turns_used: int, prompt_tokens: int, completion_tokens: int, sim_calls: int, erc_pre_sim_catches: int, failure_reason: str | None)`
  - `estimate_tokens(text: str) -> int` (uses `tiktoken` if installed, deterministic `max(1, round(len(text) / 4))` fallback with `tokenizer_mode` recorded in JSON metadata).
  - `load_benchmark_corpus(include_sar: bool = True, golden_root: Path | None = None) -> list[CorpusCircuit]`
- **Non-Goals & Compatibility Guardrails:** Zero third-party mandatory dependencies; zero edits to `src/cktir/`.
- **Verification Commands:**
  ```bash
  ruff check benchmarks/spice_vs_cktir tests/test_spice_vs_cktir_schema.py
  PYTHONPATH=src pytest -q tests/test_spice_vs_cktir_schema.py tests/test_v32_architecture_guardrails.py
  ```

### PR-1A (`Wave 1A`): Experiment A — Static Analog Fault-Injection Interception (Raw SPICE vs. CktIR)
- **Fixes Gap:** `G1`
- **Branch & Base:** `feat/bench-exp-a-fault-injection` from `origin/main` (post-Wave 0)
- **Allowed Write-Set:**
  - `benchmarks/spice_vs_cktir/exp_a_fault_injection.py`
  - `tests/test_exp_a_fault_injection.py`
- **Forbidden Shared Files:** `src/cktir/**`, `benchmarks/spice_vs_cktir/exp_b_*`, `benchmarks/spice_vs_cktir/exp_c_*`, `benchmarks/spice_vs_cktir/run_all.py`.
- **Interface Contracts:**
  - `run_experiment_a(corpus: list[CorpusCircuit], *, run_ngspice: bool = False) -> ExperimentAReport`
  - **6 Deterministic Fault Classes** (all syntactically legal SPICE, injected programmatically across `benchmarks/analog_ip` circuits + negative control clean circuits for FPR):
    1. `bulk_tie_inversion` (PMOS bulk tied to `VSS`/`GND` or NMOS bulk tied to `VDD`) -> caught by `cktir.erc:lint_design`.
    2. `dangling_floating_net` (disconnected high-Z gate or bias node) -> caught by `cktir.erc:lint_design`.
    3. `match_constraint_violation` (breaking `@match` diff-pair/mirror `W`/`L` equality) -> caught by `cktir.erc:lint_design` / `validate`.
    4. `hallucinated_semantics_ref` (LLM-style `semantics.blocks` / `signal_paths` citing non-existent device or disconnected path) -> caught by `cktir.semantics:audit_semantics` (`G_sig`).
    5. `partial_net_rename_bug` (naive regex net rename corrupting one branch while leaving others unchanged) -> caught by `cktir.svs:check_svs` + `cktir.erc:lint_design`.
    6. `cosmetic_permutation_control` (negative control: device/line reordering & comment edits) -> `cktir.index:diff_designs` verifies `ΔE == 0` (`0` false positives).
- **Risk & Mitigation:**
  - **Risk:** `ngspice` may be absent in minimal CI containers.
  - **Mitigation:** Default `run_ngspice=False` evaluates SPICE static syntax validity deterministically (proving `SpiceBackend.emit_netlist()` emits syntactically valid SPICE that carries no static analog check), while `--run-ngspice` optionally invokes real `ngspice` to record actual simulator runtime vs. CktIR's millisecond ERC latency.
- **Verification Commands & DoD:**
  ```bash
  ruff check benchmarks/spice_vs_cktir/exp_a_fault_injection.py tests/test_exp_a_fault_injection.py
  PYTHONPATH=src pytest -q tests/test_exp_a_fault_injection.py
  ```
  - DoD: CktIR fault recall `>= 90%` across injected classes, FPR `== 0%` on clean/control circuits, Raw SPICE static interception `== 0%` on SPICE-legal analog faults.

### PR-1B (`Wave 1B`): Experiment B — Context Compression, Safe Refactoring & PR Diff Noise Filtering
- **Fixes Gap:** `G2`
- **Branch & Base:** `feat/bench-exp-b-context-and-diff` from `origin/main` (post-Wave 0)
- **Allowed Write-Set:**
  - `benchmarks/spice_vs_cktir/exp_b_context_and_diff.py`
  - `tests/test_exp_b_context_and_diff.py`
- **Forbidden Shared Files:** `src/cktir/**`, `benchmarks/spice_vs_cktir/exp_a_*`, `benchmarks/spice_vs_cktir/exp_c_*`, `benchmarks/spice_vs_cktir/run_all.py`.
- **Interface Contracts:**
  - `run_experiment_b(corpus: list[CorpusCircuit]) -> ExperimentBReport`
  - **3 Quantitative Comparisons per Circuit**:
    1. **LLM Context Token Budget**: Raw flattened SPICE netlist tokens vs. `cktir.index:build_modules_index` + `cktir.semantics:render_semantics_summary` (Tier-1 progressive context card) vs. full `.ckt.json`.
    2. **Atomic Refactoring Safety**: Execute `cktir.refactor:rename_net` on an internal signal net + verify `cktir.svs:check_svs` electrical isomorphism (`100%` pass) and `semantics` sync vs. naive string-replace failure modes on substring-colliding net names (e.g., `v1` vs `v10`).
    3. **PR Review Diff Noise Filtering**: Permute instance ordering and append semantic notes; compare `difflib.unified_diff` changed line count on raw SPICE vs. `cktir.index:diff_designs` (`ΔE == 0`, `ΔM` isolated).
- **Verification Commands & DoD:**
  ```bash
  ruff check benchmarks/spice_vs_cktir/exp_b_context_and_diff.py tests/test_exp_b_context_and_diff.py
  PYTHONPATH=src pytest -q tests/test_exp_b_context_and_diff.py
  ```
  - DoD: `100%` `1-WL SVS` pass rate across `rename_net` refactors, `100%` `ΔE == 0` noise rejection on cosmetic permutations, and measured Tier-1 token compression ratio reported across all `analog_ip` + `sar_adc` modules (plus optional `--golden-root` 32 CMOS PDK circuits).

### PR-1C (`Wave 1C`): Experiment C — Real LLM Closed-Loop A/B Evaluation Harness (Raw SPICE vs. CktIR)
- **Fixes Gap:** `G3`
- **Branch & Base:** `feat/bench-exp-c-llm-ab-harness` from `origin/main` (post-Wave 0)
- **Allowed Write-Set:**
  - `benchmarks/spice_vs_cktir/llm_providers.py`
  - `benchmarks/spice_vs_cktir/exp_c_llm_ab.py`
  - `tests/test_exp_c_llm_ab.py`
- **Forbidden Shared Files:** `src/cktir/**`, `benchmarks/spice_vs_cktir/exp_a_*`, `benchmarks/spice_vs_cktir/exp_b_*`, `benchmarks/spice_vs_cktir/run_all.py`.
- **Interface Contracts:**
  - `LlmProvider` protocol: `complete(system: str, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LlmResponse(text: str, prompt_tokens: int, completion_tokens: int)`
  - Built-in stdlib-only (`urllib.request`) adapters:
    - `MockLlmProvider` (scripted deterministic responses for zero-cost offline CI testing of the A/B loop, retry budgets, and metrics aggregation)
    - `OpenAICompatibleProvider` (`OPENAI_API_KEY` / `OPENAI_BASE_URL` — works with OpenAI, OpenRouter, DeepSeek, local vLLM/Ollama)
    - `GeminiProvider` (`GEMINI_API_KEY`)
    - `AnthropicProvider` (`ANTHROPIC_API_KEY`)
  - `run_experiment_c(tasks: list[EvalTask], provider: LlmProvider, *, max_turns: int = 5, arms: tuple[str, ...] = ("raw_spice", "cktir")) -> ExperimentCReport`
  - **Core 8-Task Paired Split** (drawn from `benchmarks/agent_eval/manifest.json`, extensible to all `22` tasks via `--suite all`):
    - `01_five_t_ota`, `02_two_stage_miller_ota`, `04_folded_cascode_ota`, `07_beta_multiplier_ref`, `08_bandgap_ref`, `09_high_psrr_ldo`, `10_strongarm_comparator`, `sar_adc/bootstrap_sw`.
    - Each task defines a concrete **bug-fix or spec-retune objective** (e.g., fix injected bulk/mirror fault + meet `@spec` DC/AC target) evaluated by the **exact same `ngspice` + `cktir.measure:evaluate_specs` oracle** for both arms so neither arm gets an unfair scoring advantage.
  - **Strict Controlled Variables**:
    - Identical model, `temperature=0.0`, `max_turns=5`, identical task goal, identical `ngspice` `@spec` oracle.
    - **Arm 0 (`raw_spice`)**: Sees raw `.sp` netlist + raw `ngspice` stdout/stderr; returns patched `.sp`.
    - **Arm 1 (`cktir`)**: Sees `.ckt.json` (with `semantics` + Tier-1 index) + pre-sim `lint_design`/`audit_semantics` diagnostics + structured `@spec` 4-state verdict; returns JSON edit patch applied via `transact_edits`.
- **Risk & Mitigation:**
  - **Risk:** LLM API non-determinism or prompt bias skewing A/B fairness.
  - **Mitigation:** Lock `temperature=0.0`, log full prompt/response transcripts to `artifacts/exp_c_transcripts/<run_id>.jsonl` for open audit, enforce identical token-budget accounting, and keep both system prompts concise and symmetric.
- **Verification Commands & DoD:**
  ```bash
  ruff check benchmarks/spice_vs_cktir/llm_providers.py benchmarks/spice_vs_cktir/exp_c_llm_ab.py tests/test_exp_c_llm_ab.py
  PYTHONPATH=src pytest -q tests/test_exp_c_llm_ab.py
  ```
  - DoD: Offline `MockLlmProvider` verifies both arms end-to-end (including pre-sim ERC interception incrementing `erc_pre_sim_catches` without wasting `sim_calls`), and live CLI dry-run works with `--provider openai|gemini|anthropic --model <id> --max-turns 5`.

### PR-2 (`Wave 2`): Unified Runner, Versioned Benchmark Report & README Link
- **Fixes Gap:** `G4`
- **Branch & Base:** `feat/bench-spice-vs-cktir-report-join` from `origin/main` (after PR-1A, PR-1B, PR-1C)
- **Allowed Write-Set:**
  - `benchmarks/spice_vs_cktir/run_all.py`
  - `docs/reports/spice_vs_cktir_benchmark.md`
  - `benchmarks/README.md`
  - `tests/test_spice_vs_cktir_join.py`
- **Forbidden Shared Files:** `src/cktir/**`, `docs/architecture.md` (do NOT add root files to `docs/` — `tests/test_packaging_and_docs_hygiene.py` caps `docs/*.md` at `<= 6`).
- **Verification Commands & DoD:**
  ```bash
  PYTHONPATH=src python3 benchmarks/spice_vs_cktir/run_all.py --exp a,b --out-md docs/reports/spice_vs_cktir_benchmark.md
  ruff check benchmarks/spice_vs_cktir tests/test_spice_vs_cktir_join.py
  PYTHONPATH=src pytest -q tests/test_spice_vs_cktir_*.py tests/test_exp_*.py tests/test_packaging_and_docs_hygiene.py tests/test_doc_drift.py tests/test_v32_architecture_guardrails.py
  ```

---

## 4. Quantitative Acceptance Dashboard

| Metric / Dimension | Current Baseline (`origin/main@d8d3788`) | Target After Plan |
|---|---|---|
| `Exp A` Fault-Injection Recall (CktIR vs. Raw SPICE static) | Unmeasured | CktIR `>= 90%`, FPR `0%` vs. Raw SPICE static `0%` |
| `Exp B` Tier-1 Context Token Compression & Refactor SVS | Unmeasured | Measured ratio across `>= 22` circuits; `100%` SVS refactor pass; `100%` `ΔE == 0` cosmetic diff rejection |
| `Exp C` LLM A/B Signoff Harness (`pass@1`, `pass@5`, turns, tokens) | Manifest only (`0` runs) | Runnable offline (`MockLlmProvider`) + live (`OpenAI`/`Gemini`/`Anthropic`) on 8-task Core Split & 22-task Full Split |
| `src/cktir/` Core LOC Impact | `Ring-1 = 9,077 / 9,240`, `Ring-2 = 2,230 / 2,260` | **`+0` LOC** (`100%` Ring-3 under `benchmarks/`) |
| Docs Hygiene & Guardrail Suites | `18/18` passing (`5 + 4 + 9`) | **`100%` passing** (`<= 6` root `docs/*.md`) |

---

## 5. Roadmap Handoff & Aggregate LOC Budget Check

- **Core LOC Check:** `0` production LOC added to `src/cktir/` (`Ring-1` remains `9,077 / 9,240`, `Ring-2` remains `2,230 / 2,260`, total `11,307 / 11,500`, zero third-party runtime dependencies).
- **Strategic Alignment:** Directly operationalizes **North Star KPI #3 (`Agent Electrical Signoff Gain: Level-1 vs. Level-0`)** and produces empirical, auditable evidence for `why250/cktir` README, position paper (`docs/papers/gauge-invariant-analog-schematic-textualization.md`), and RLVR electrical verifier benchmarking.

---

## 6. Per-Track Handoff Packets (Copy-Paste for Parallel Sessions)

```text
Track / Wave: PR-0 (Wave 0 — unlocks PR-1A, PR-1B, PR-1C)
Repository & branch: why250/cktir, feat/bench-spice-vs-cktir-contracts, base origin/main@d8d3788
Plan path: docs/plans/spice-vs-cktir-comparative-benchmark-plan.md
Allowed write-set: benchmarks/spice_vs_cktir/__init__.py, benchmarks/spice_vs_cktir/schema.py, benchmarks/spice_vs_cktir/corpus.py, tests/test_spice_vs_cktir_schema.py
Forbidden shared files: src/cktir/**, docs/architecture.md, benchmarks/README.md
+LOC quota & stop conditions: 0 src/cktir/ LOC; <= 220 benchmarks LOC; stop if any guardrail test fails
Verification commands: ruff check benchmarks/spice_vs_cktir tests/test_spice_vs_cktir_schema.py && PYTHONPATH=src pytest -q tests/test_spice_vs_cktir_schema.py tests/test_v32_architecture_guardrails.py
```

```text
Track / Wave: PR-1A (Wave 1A — parallel with PR-1B, PR-1C)
Repository & branch: why250/cktir, feat/bench-exp-a-fault-injection, base origin/main@<post_wave0_sha>
Plan path: docs/plans/spice-vs-cktir-comparative-benchmark-plan.md
Allowed write-set: benchmarks/spice_vs_cktir/exp_a_fault_injection.py, tests/test_exp_a_fault_injection.py
Forbidden shared files: src/cktir/**, benchmarks/spice_vs_cktir/exp_b_*, benchmarks/spice_vs_cktir/exp_c_*, benchmarks/spice_vs_cktir/run_all.py
+LOC quota & stop conditions: 0 src/cktir/ LOC; <= 320 benchmarks LOC; CktIR recall >= 90%, FPR == 0%
Verification commands: ruff check benchmarks/spice_vs_cktir/exp_a_fault_injection.py tests/test_exp_a_fault_injection.py && PYTHONPATH=src pytest -q tests/test_exp_a_fault_injection.py
```

```text
Track / Wave: PR-1B (Wave 1B — parallel with PR-1A, PR-1C)
Repository & branch: why250/cktir, feat/bench-exp-b-context-and-diff, base origin/main@<post_wave0_sha>
Plan path: docs/plans/spice-vs-cktir-comparative-benchmark-plan.md
Allowed write-set: benchmarks/spice_vs_cktir/exp_b_context_and_diff.py, tests/test_exp_b_context_and_diff.py
Forbidden shared files: src/cktir/**, benchmarks/spice_vs_cktir/exp_a_*, benchmarks/spice_vs_cktir/exp_c_*, benchmarks/spice_vs_cktir/run_all.py
+LOC quota & stop conditions: 0 src/cktir/ LOC; <= 280 benchmarks LOC; 100% SVS refactor pass & 100% ΔE==0 cosmetic diff rejection
Verification commands: ruff check benchmarks/spice_vs_cktir/exp_b_context_and_diff.py tests/test_exp_b_context_and_diff.py && PYTHONPATH=src pytest -q tests/test_exp_b_context_and_diff.py
```

```text
Track / Wave: PR-1C (Wave 1C — parallel with PR-1A, PR-1B)
Repository & branch: why250/cktir, feat/bench-exp-c-llm-ab-harness, base origin/main@<post_wave0_sha>
Plan path: docs/plans/spice-vs-cktir-comparative-benchmark-plan.md
Allowed write-set: benchmarks/spice_vs_cktir/llm_providers.py, benchmarks/spice_vs_cktir/exp_c_llm_ab.py, tests/test_exp_c_llm_ab.py
Forbidden shared files: src/cktir/**, benchmarks/spice_vs_cktir/exp_a_*, benchmarks/spice_vs_cktir/exp_b_*, benchmarks/spice_vs_cktir/run_all.py
+LOC quota & stop conditions: 0 src/cktir/ LOC; <= 420 benchmarks LOC; zero mandatory 3rd-party deps (stdlib urllib only)
Verification commands: ruff check benchmarks/spice_vs_cktir/llm_providers.py benchmarks/spice_vs_cktir/exp_c_llm_ab.py tests/test_exp_c_llm_ab.py && PYTHONPATH=src pytest -q tests/test_exp_c_llm_ab.py
```

```text
Track / Wave: PR-2 (Wave 2 — join after PR-1A, PR-1B, PR-1C)
Repository & branch: why250/cktir, feat/bench-spice-vs-cktir-report-join, base origin/main@<post_wave1_sha>
Plan path: docs/plans/spice-vs-cktir-comparative-benchmark-plan.md
Allowed write-set: benchmarks/spice_vs_cktir/run_all.py, docs/reports/spice_vs_cktir_benchmark.md, benchmarks/README.md, tests/test_spice_vs_cktir_join.py
Forbidden shared files: src/cktir/**, docs/architecture.md, docs/*.md (root cap <= 6)
+LOC quota & stop conditions: 0 src/cktir/ LOC; <= 220 benchmarks LOC; docs hygiene & doc-drift tests pass
Verification commands: PYTHONPATH=src pytest -q tests/test_spice_vs_cktir_*.py tests/test_exp_*.py tests/test_packaging_and_docs_hygiene.py tests/test_doc_drift.py tests/test_v32_architecture_guardrails.py
```
