# CktIR Comparative Benchmark & Evidence Standard

Every published benchmark claim comparing CktIR against Raw SPICE, Annotated SPICE, or any external representation MUST satisfy all six rules below before being cited in docs, READMEs, or papers.

## 1. Deterministic Reproducibility & Commit Pinning

- Every report MUST state the exact Git commit SHA (`git rev-parse --short HEAD`), date (UTC), Python version, and exact CLI command required to reproduce all offline metrics from scratch.
- Offline metrics (Exp A, Exp B, Exp D dry-run) MUST be generated directly by `python3 -m benchmarks.spice_vs_cktir.run_all` and backed by a committed machine-readable JSON artifact in `docs/reports/`.

## 2. Mandatory Evidence Artifacts for LLM Experiments

- No live LLM accuracy, token, or latency number may be added to a report without committing a companion structured JSON transcript artifact in `docs/reports/` containing:
  - `date_utc`, `repo_commit`, `provider`, `model`, `temperature`, `protocol` (stateless vs. multi-turn), and `tokenizer_mode`.
  - Per-case `prompt_sha256` (or full prompt reference), `prompt_tokens`, `completion_tokens`, `elements_scanned`, `erc_pre_sim_catches`, verbatim `raw_model_output`, and deterministic oracle `grading` output.
- Any legacy pilot run executed before this standard took effect (specifically Exp C Rounds 1–3) MUST be explicitly labeled as a pre-standard pilot lacking archived per-case transcripts, and MUST NOT be mixed with transcript-backed multi-seed runs.

## 3. Fair Baselines & Anti-Leakage Controls

- **Three-Arm Information Parity:** Whenever CktIR includes semantic metadata (`@match`, `@net`, comments), benchmarks MUST include an `annotated_spice` arm carrying identical design-intent comments so gains are attributed to structural enforcement (`erc`, `1-WL SVS`, progressive disclosure) rather than withheld information.
- **Zero Naming Leakage:** Fault injection MUST NEVER use giveaway identifiers (`*_typo`, `*_bug`, `*_bad`, `*_broken`) or anomalous decimal perturbations (e.g., `w=18.72`) that visually stand out in raw text. Use realistic foundry-legal parameters and schematic net names.
- **Untouched Audit Isolation:** Multi-turn audit faults MUST be injected into modules strictly disjoint from earlier edited turns, and LLM calls MUST be stateless (or identically windowed across arms) to prevent session-memory shortcuts.
- **Equivalent Edit Protocol:** Never pit local patch edits on one arm against full-file rewrites on another arm (unless explicitly studying protocol overhead, as in Round 1).

## 4. Honest Metric & Tokenizer Accounting

- Clearly distinguish estimated tokens (`heuristic:char_div_4`) from exact provider API `usage` token counts; never present heuristic estimates as exact billed tokens.
- Report wall-clock latency only with explicit hardware/provider/thinking-mode context, and separate deterministic static ERC latency (`< 1 ms`) from LLM generation latency.
- Always report both **False Negatives (missed faults)** and **False Positives (hallucinated edits / cross-module regressions)**.

## 5. Multi-Model & Multi-Seed Rigor (Publication Gate)

- Single-model, single-run blind pilots are strictly labeled **Pilot** (directional sanity checks, never statistically significant claims).
- Any headline `pass@k` or survival-rate claim intended for external publication MUST evaluate:
  - At least **3 model tiers** (e.g., frontier reasoning, frontier non-reasoning, and lightweight/fast model) via live provider APIs (`--provider openai|gemini|anthropic`),
  - At least **3 repeated seeds/trials** per arm-circuit pair (`temperature=0.0` or fixed seed), reporting mean + 95% confidence interval or exact pass counts per trial,
  - Full sequential execution (all turns applied end-to-end, never standalone single-turn slices presented as full-sequence survival).

## 6. Mandatory Limitations & Negative-Result Disclosure

- Every benchmark report MUST include a dedicated **Limitations & Threats to Validity** section disclosing:
  - Cases where CktIR adds overhead or does not outperform the baseline (e.g., tiny 10-device blocks with full-JSON rewrite),
  - Remaining pattern cues or ceiling effects observed on frontier reasoning models,
  - Exact scope boundaries (e.g., static electrical signoff vs. full transient/Monte Carlo SPICE simulation).
