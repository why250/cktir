# Exp F (`cktir check --fix`) & Multi-Model Exp C/D Transcript Benchmark Plan

- **Status:** Proposed (Plan PR)
- **Baseline Commit:** `eb2f7df` (`main`, post-`#183` Git Collab Hardening & `#184` `cktir check` Ruff-style Linter)
- **Date:** `2026-12-29`
- **Standard Compliance:** [`docs/reports/BENCHMARK_STANDARD.md`](../reports/BENCHMARK_STANDARD.md) (Rules 1–6) & `docs/improvement-plan-template.md`
- **Scope:** Benchmark harness & evidence only (**`+0` Ring-1 / `+0` Ring-2 production LOC**, zero new core dependencies)

## 1. Code-Grounded Baseline (`main@eb2f7df`)

Measured directly from the local repository at commit `eb2f7df`:

| Metric | Current Value | Guardrail / Source |
|---|---|---|
| Core package LOC (`src/cktir/`) | `12,081` nb-LOC (`Ring-1: 10,671`, `Ring-2: 1,410`) | Zero production changes planned (`+0` LOC) |
| Root `docs/*.md` count | `6` (`architecture.md`, `cross-eda-pdk-pitfalls-guide.md`, `development-workflow.md`, `improvement-plan-template.md`, `spec-v0.1.md`, `spec-v0.2.md`) | Plan lives under `docs/plans/` (`docs/*.md` stays `6`) |
| Existing benchmark & linter tests | `23` collected (`tests/test_spice_vs_cktir_*.py` + `tests/test_linter.py`) | `ruff` & `pytest` green |
| Open PRs on `why250/cktir` | `0` | No competing PRs |
| Core `pyproject.toml` dependencies | `[]` | Pure Python stdlib (`tomllib`, `urllib.request`, `hashlib`) |

## 2. Gap Analysis (Backed by Exact `file:symbol`)

| Gap ID | Evidence (`file:symbol`) | Problem | Impact on Differentiation Proof |
|---|---|---|---|
| **G1** | `benchmarks/spice_vs_cktir/schema.py:LlmArmRun`, `EcoTurnResult` | No fields for `prompt_sha256`, `temperature`, `seed`, `tokenizer_mode`, `latency_ms`, or verbatim `raw_model_output`. | Violates `BENCHMARK_STANDARD.md` Rule 2; cannot audit or reproduce live LLM claims. |
| **G2** | `benchmarks/spice_vs_cktir/llm_providers.py:OpenAICompatibleProvider`, `GeminiProvider`, `AnthropicProvider` | Single-shot `_post_json` without retry/backoff, `seed` passthrough, `latency_ms` timing, or cost-cap / checkpoint support. | Multi-model / multi-seed live API sweeps risk wasting tokens on transient HTTP 429/5xx errors. |
| **G3** | `benchmarks/spice_vs_cktir/exp_c_llm_ab.py`, `exp_d_multiturn_hier.py`, `run_all.py` | No `--models` matrix, `--seeds`, `--transcript-out`, or `--resume` CLI options; Exp C Rounds 1–3 lack archived transcripts; Exp D blind pilot hit a single-model `3/3` ceiling and did not measure multi-turn `comment_drift_detected`. | Prevents statistically valid `pass@k`, cross-tier divergence, and live comment-drift measurement. |
| **G4** | `src/cktir/linter.py:check_file`, `RULE_CATALOG` (`#184`) | Newly merged 17-rule `cktir check` and SVS-verified `--fix` / `--unsafe-fixes` have unit tests (`tests/test_linter.py`) but **no comparative benchmark (Exp F)** against regex/manual SPICE edits. | Missing quantitative proof of safe AST auto-fix invariance and zero-regression electrical repair. |

## 3. Parallel-First Wave DAG & Execution Matrix

```text
Wave 0 (Contract Stub)
  └─ PR-0: feat/bench-wave0-transcript-and-exp-f-schema
       ├── Wave 1 / PR-A: feat/bench-exp-f-linter-autofix        (disjoint)
       └── Wave 1 / PR-B: feat/bench-multimodel-transcript-harness (disjoint)
             └── Wave 2 / PR-C: feat/bench-run-all-exp-f-and-multimodel (join)
```

| Wave / PR | Branch | Depends On | Parallelizable | Allowed Write-Set | Forbidden Files | Est. `+LOC` | Risk | CI Impact |
|---|---|---|---|---|---|---|---|---|
| **Wave 0 / PR-0** | `feat/bench-wave0-transcript-and-exp-f-schema` | `main@eb2f7df` | Gate | `benchmarks/spice_vs_cktir/schema.py`, `tests/test_spice_vs_cktir_schema.py` | `src/cktir/**`, `run_all.py`, `exp_*.py` | `~110` | Low | `< 2s` |
| **Wave 1 / PR-A** | `feat/bench-exp-f-linter-autofix` | PR-0 | **Yes (with PR-B)** | `benchmarks/spice_vs_cktir/exp_f_lint_autofix.py`, `tests/test_spice_vs_cktir_exp_f.py`, `docs/reports/exp_f_lint_autofix_benchmark.md`, `docs/reports/exp_f_lint_autofix.json` | `src/cktir/**`, `exp_c_*.py`, `exp_d_*.py`, `run_all.py` | `~320` | Low | `< 5s` |
| **Wave 1 / PR-B** | `feat/bench-multimodel-transcript-harness` | PR-0 | **Yes (with PR-A)** | `benchmarks/spice_vs_cktir/llm_providers.py`, `benchmarks/spice_vs_cktir/exp_c_llm_ab.py`, `benchmarks/spice_vs_cktir/exp_d_multiturn_hier.py`, `tests/test_spice_vs_cktir_transcripts.py` | `src/cktir/**`, `exp_f_*.py`, `run_all.py` | `~280` | Med | `< 3s` |
| **Wave 2 / PR-C** | `feat/bench-run-all-exp-f-and-multimodel` | PR-A + PR-B | Join | `benchmarks/spice_vs_cktir/run_all.py`, `docs/reports/spice_vs_cktir_benchmark.md`, `tests/test_spice_vs_cktir_run_all.py` | `src/cktir/**` | `~150` | Low | `< 5s` |

## 4. Explicit Interface, Schema & CLI Contracts

### 4.1 Wave 0 (`benchmarks/spice_vs_cktir/schema.py`)
- **`LlmTranscriptRecord`** (frozen dataclass): `exp_id`, `case_id`, `circuit_id`, `arm`, `turn_index`, `seed`, `provider`, `model`, `temperature`, `tokenizer_mode`, `prompt_sha256`, `prompt_tokens`, `completion_tokens`, `token_source` (`"usage" | "heuristic:char_div_4"`), `latency_ms`, `raw_model_output`, `grading: dict[str, Any]`.
- **`append_transcript_jsonl(path: Path, record: LlmTranscriptRecord) -> None`** & **`load_completed_keys(path: Path) -> set[tuple[str, str, str, int, int]]`** for resumable append-only JSONL archival.
- **`LintFixCaseResult`** (frozen dataclass): `case_id`, `circuit_id`, `suite` (`"f1_safe" | "f2_unsafe" | "f3_batch"`), `rule_codes: list[str]`, `arm` (`"raw_spice_regex" | "cktir_check_safe" | "cktir_check_unsafe"`), `is_control`, `initial_findings`, `fixed_count`, `remaining_count`, `svs_equivalent`, `silent_regression`, `exact_rail_preserved`, `latency_ms`.
- **`ExperimentFReport`** (frozen dataclass): `cases`, `summary_by_suite_arm: dict[str, dict[str, Any]]`, `batch_scaling: list[dict[str, Any]]`.
- Extend **`BenchmarkSummary`** with optional `exp_f: ExperimentFReport | None = None` (backward compatible default `None`).

### 4.2 Wave 1 / PR-A (`benchmarks/spice_vs_cktir/exp_f_lint_autofix.py`)
Evaluates `cktir check` (`#184`) deterministically (zero LLM API calls, zero external tools) across three sub-suites:
- **F1 — Safe Canonical & Dedup (`F001` + `F002`):** Unformatted JSON key order + non-canonical engineering units + duplicate `@match` entries vs. regex/text formatting on Raw SPICE. Metrics: `fixed_rate`, `1-WL SVS` invariance (`100.0%` required), `silent_regression_rate`, median `latency_ms`.
- **F2 — Unsafe Electrical Repair (`E002` `INVERTED_BULK_TIE` + `M001` `MATCH_PARAM_DRIFT`) & Negative Controls:** Compound bulk-tie inversions (mixed-case rails such as `VDD`/`vdd`, `VSS`/`vss`, `AVDD`/`AGND`) and matched-pair `w`/`l` drift vs. naive SPICE regex replacement, plus clean negative controls. Metrics: `repair_recall`, `control_fpr`, `exact_rail_preserved_rate`, `silent_regression_rate`.
- **F3 — Batch CI / Pre-commit Scaling:** Recursive directory scan (`10`, `50`, `100` files) with `cktir.toml` (`select`, `ignore`, `max_devices_per_module`). Metrics: wall-clock latency, findings determinism across runs.

### 4.3 Wave 1 / PR-B (Multi-Model Transcript Harness)
- Extend `LlmResponse` with `latency_ms: float` and `token_source: Literal["usage", "heuristic:char_div_4"]`.
- Add retry with exponential backoff (HTTP `429`, `500`, `502`, `503`, `504`, max 3 retries) in `llm_providers._post_json` and optional `seed` support (where provider supports it, e.g., OpenAI-compatible).
- Upgrade `run_experiment_c` & `run_experiment_d` to accept `seeds: Sequence[int] = (0,)`, `transcript_path: Path | None = None`, and `resume_keys: set[...] | None = None`, writing every single LLM call verbatim to JSONL before grading.
- Add mock end-to-end multi-turn test asserting `comment_drift_detected == True` when an `annotated_spice` arm updates device sizing without updating stale `@match` / `@net` comments.

### 4.4 Wave 2 / PR-C (`benchmarks/spice_vs_cktir/run_all.py`)
New CLI flags (backward compatible with existing `--exp a,b,c,d,e`):
- `--exp ...` adds `f` (offline deterministic Exp F).
- `--models provider:model[,provider:model...]` (e.g., `openai:gpt-4o-mini,openai:gpt-4o,anthropic:claude-3-5-sonnet`).
- `--seeds 0,1,2` (default `0`).
- `--transcript-out <path.jsonl>` (mandatory when running live API Exp C/D).
- `--resume` (skips keys already recorded in `--transcript-out`).
- `--max-est-usd <float>` (aborts cleanly before crossing budget ceiling).

## 5. Planned Live Multi-Model API Matrix & Cost Estimate (Post-Wave 2)

To clear `BENCHMARK_STANDARD.md` Rule 5 (Publication Gate: `>= 3` model tiers, `>= 3` seeds, full sequential turns):

| Tier | Example Model | Scope | Est. Total Calls (3 seeds) | Est. Input / Output Tokens |
|---|---|---|---|---|
| **Fast / Economy** | `gpt-4o-mini` / `gemini-2.5-flash` | Exp C (6 circuits × 2 arms) + Exp D (4 hierarchies × 23t × 3 arms) | `~243` turns | `~2.1M` in / `~0.4M` out |
| **Mid / Workhorse** | `gpt-4o` / `claude-sonnet-4` | Same matrix | `~243` turns | `~2.1M` in / `~0.4M` out |
| **Frontier / Reasoning** | High-reasoning tier | Same matrix | `~243` turns | `~2.1M` in / `~0.4M` out |

> Note: Actual spend depends on provider pricing and exact BPE `usage` tokens recorded in the JSONL transcripts. Running Wave 0–2 itself requires **zero API spend** (`MockLlmProvider` + deterministic Exp F).

## 6. Non-Goals & Compatibility Guardrails

- **No `src/cktir/` edits:** Neither Ring-1 nor Ring-2 production code or CLI behavior changes.
- **Zero new core dependencies:** `pyproject.toml` `dependencies == []` remains untouched; only stdlib (`json`, `hashlib`, `time`, `urllib.request`).
- **Docs hygiene:** Root `docs/*.md` remains `6` files; all reports live in `docs/reports/`.
- **Backward compatibility:** Existing `run_all.py --exp a,b,d` and `--exp e` invocations keep identical CLI flags and JSON keys.

## 7. Risks & Mitigations

| Risk | Affected PR | Mitigation |
|---|---|---|
| Live API rate limits (429) or mid-run abort | PR-B / PR-C | Exponential backoff + append-only JSONL `--transcript-out` + `--resume` checkpointing. |
| Single-model ceiling effect hides accuracy delta | PR-B (Live Run) | Run 3 distinct model tiers (economy / mid / frontier) × 3 seeds + log both FN and FP/regression rates. |
| Regex SPICE baseline artificially weak in Exp F | PR-A | Use fair, realistic multi-line aware regexes for SPICE bulk/param edits and explicitly disclose what SPICE syntax allows vs. forbids. |
| CI runtime regression | PR-A / PR-C | Keep Exp F offline suite `< 5s` total; live API sweeps stay manual/opt-in behind provider API keys. |

## 8. Verification Commands, Handoff Packets & DoD

### Verification Commands (Every PR Must Pass)
```bash
ruff check benchmarks/spice_vs_cktir/ tests/
pytest -q tests/test_spice_vs_cktir_*.py tests/test_v32_architecture_guardrails.py tests/test_packaging_and_docs_hygiene.py
PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all --exp f --out-md /tmp/exp_f.md --out-json /tmp/exp_f.json
```

### Quantitative Definition of Done (DoD)
- **PR-0:** `LlmTranscriptRecord`, `LintFixCaseResult`, `ExperimentFReport`, JSONL helpers merged with unit tests green.
- **PR-A (Exp F):** Offline JSON + Markdown report committed (`docs/reports/exp_f_lint_autofix.{json,md}`), `F1` `1-WL SVS` invariance = **`100.0%`**, `F2` `control_fpr` = **`0.0%`**, `exact_rail_preserved_rate` = **`100.0%`**, negative/limit disclosure included.
- **PR-B (Harness):** Verbatim JSONL transcript archival (`prompt_sha256`, `usage` vs `heuristic`, `latency_ms`), multi-seed loop, `--resume` idempotency, and mock `comment_drift_detected == True` test green.
- **PR-C (Join):** `run_all.py --exp f` and `--models`/`--seeds`/`--transcript-out`/`--resume`/`--max-est-usd` verified end-to-end; all GitHub Actions checks green.
