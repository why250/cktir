# Subspace Semantic Diff (Touchstone 4) & SerDes Level-1 Triage (Touchstone 3) Parallel Improvement Plan

- **Status:** `Completed & Archived` (Merged: PR `#148` `@1588bd4`, PR `#149` `@4a1f276`, PR `#151` `@c650841`)
- **Baseline:** `why250/cktir` `origin/main@409b83b` (`v6.0.0` + `#140–#146`, `48` modules in `src/cktir/`, `Ring-1 <= 9,240`, frozen `Ring-2 <= 2,260`, total `<= 11,500`, `cli/_ir.py = 230 / 250` non-blank LOC, `svs.py = 283 / 600`, `index.py = 203 / 600`, `API_VERSION == 2`, `dependencies = []`, `0` open PRs).
- **Objective:** Deliver Touchstone 4's deterministic subspace-stratified diff kernel (`E` / `M` / `T` + `1-WL SVS`/Merkle invariance proof) and Touchstone 3's progressive Level-0 -> Level-1 `semantics` triage on real SKY130 SerDes blocks via **two disjoint parallel Wave-1 PRs**, followed by a Wave-2 PR wiring `cktir diff` and a turnkey GitHub PR Review Action.
- **Companion Parallel Plans:** `why250/cktir-flow` (`docs/plans/tier3-routing-and-folded-arrays-plan.md`), `why250/cktir-eda` (`docs/plans/xschem-visual-degauging-and-folded-export-plan.md`).
- **Related Docs:** [`docs/papers/gauge-invariant-analog-schematic-textualization.md`](../papers/gauge-invariant-analog-schematic-textualization.md) · [`docs/architecture.md`](../architecture.md) · [`docs/improvement-plan-template.md`](../improvement-plan-template.md).

---

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`, `origin/main@409b83b`) | Target Production Standard |
|---|---|---|---|
| **G1** | No subspace-stratified semantic diff (`Delta E`, `Delta M`, `Delta T`) | `src/cktir/svs.py:check_svs` (`283` nb LOC) proves electrical isomorphism and `src/cktir/index.py:_module_canonical_payload` (`203` nb LOC) computes electrical Merkle hashes, but no API computes structured per-subspace diffs or renders GitHub PR Markdown summaries proving `Delta E == empty`. | Deterministic `SubspaceDiff` + `diff_designs(base, head)` + `format_pr_diff_markdown(...)` separating electrical mutations from non-electrical `semantics`/`.plan.json` edits. |
| **G2** | No turnkey GitHub PR Review Action (Touchstone 4) | `.github/workflows/` runs unit/doc CI only; no workflow computes subspace diff + `ngspice` `@spec`/DC OP delta table on PRs touching `.ckt.json`. | Reusable `.github/workflows/cktir-pr-review.yml` + `cktir diff` CLI hook verified on two contrasting PR scenarios (pure semantic PR vs. circuit-mutation PR). |
| **G3** | Progressive Level-0 -> Level-1 `semantics` triage not benchmarked on raw `serdes_sky130` blocks (Touchstone 3) | PR `#145` landed `import_spice.py` recursive `.include`, port causality inference, and `--fold-arrays`, but `benchmarks/external_rf/` has no automated Level-0 -> Level-1 `G_sig` strict-audit pipeline comparing bare vs. semantically enriched schematics on representative SerDes blocks (`ctle_5g`, `lc_vco_5g`, `cp_v5`, `slicer_5g`). | Reproducible benchmark script + strict `G_sig` anti-hallucination test suite measuring readability and hard-gate deltas across Level-0 vs. Level-1 SerDes blocks. |

---

## 2. Wave DAG & Execution Matrix (Dependencies, Write-Set, Quota & Risk)

| Wave | PR | Repo & Branch | Fixes | Depends On | Parallel With | Allowed Write-Set (Disjoint Within Wave) | +LOC Quota | Risk | CI Impact |
|---|---|---|---|---|---|---|---|---|---|
| **Wave 1A** | **PR-1A** | `cktir` `feat/subspace-semantic-diff` | G1 | `origin/main@409b83b` | PR-1D (and `cktir-flow` / `cktir-eda` Wave 1) | `src/cktir/index.py` (or `src/cktir/svs.py`), `tests/test_semantic_diff.py` | `<= +220` nb src LOC (module `<= 600`) | Low | `+5s` |
| **Wave 1D** | **PR-1D** | `cktir` `feat/serdes-level1-triage` | G3 | `origin/main@409b83b` | PR-1A (and `cktir-flow` / `cktir-eda` Wave 1) | `benchmarks/external_rf/*`, `tests/test_level1_semantics_triage.py` | `0` `src/cktir/` LOC (`benchmarks/` only) | Low | `+10s` |
| **Wave 2B** | **PR-2B** | `cktir` `feat/pr-review-action` | G2 | PR-1A | `cktir-flow` Wave 2A, `cktir-eda` Wave 2C | `src/cktir/cli/_ir.py` (or dedicated CLI helper keeping `<= 250` LOC/file), `.github/workflows/cktir-pr-review.yml`, `tests/test_pr_review_action.py`, `docs/architecture.md` | `<= +80` nb src LOC | Medium | `+15s` |

---

## 3. Track PR Specifications

### PR-1A (`Wave 1A`): Subspace-Stratified Semantic Diff Kernel
- **Fixes Gap:** `G1`
- **Branch & Base:** `feat/subspace-semantic-diff` from `origin/main@409b83b`
- **Allowed Write-Set:**
  - `src/cktir/index.py` (current `203 / 600` nb LOC — `397` LOC headroom, avoids adding a 49th module)
  - `tests/test_semantic_diff.py`
- **Forbidden Shared Files:**
  - Do NOT edit `src/cktir/cli/_ir.py`, `src/cktir/__init__.py`, `benchmarks/*`, or any frozen Ring-2 module.
- **+LOC Quota:** `<= +220` non-blank LOC in `src/cktir/index.py` (`<= 425 / 600`).
- **Interface Contracts:**
  - `SubspaceDiff` dataclass (`electrical_invariant: bool`, `base_merkle: str`, `head_merkle: str`, `svs_equivalent: bool`, `added_devices`, `removed_devices`, `modified_devices`, `net_changes`, `match_changes`, `semantic_changes`, `plan_changes`).
  - `diff_designs(base: Design, head: Design, *, base_plan: dict | None = None, head_plan: dict | None = None) -> SubspaceDiff`
  - `format_pr_diff_markdown(diff: SubspaceDiff) -> str`
- **Non-Goals & Guardrails:** Do NOT add CLI subcommands yet (deferred to Wave 2B), do NOT bump `API_VERSION` (`2`), zero third-party deps, zero Ring-1 -> Ring-2 imports.
- **Verification Commands & DoD:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_semantic_diff.py tests/test_v32_architecture_guardrails.py
  ```
  - Pure semantic/plan edit reports `electrical_invariant == True`, identical Merkle hashes, and `svs_equivalent == True`.
  - Device resize / Miller `Cc/Rz` insertion reports `electrical_invariant == False` with exact device/parameter deltas.

### PR-1D (`Wave 1D`): Level-0 -> Level-1 SerDes Progressive Triage Benchmark
- **Fixes Gap:** `G3`
- **Branch & Base:** `feat/serdes-level1-triage` from `origin/main@409b83b`
- **Allowed Write-Set:**
  - `benchmarks/external_rf/*`
  - `tests/test_level1_semantics_triage.py`
- **Forbidden Shared Files:**
  - Do NOT edit any file under `src/cktir/`.
- **+LOC Quota:** `0` production LOC in `src/cktir/`.
- **Verification Commands & DoD:**
  ```bash
  ruff check tests benchmarks
  PYTHONPATH=src pytest -q tests/test_level1_semantics_triage.py tests/test_v32_architecture_guardrails.py
  ```
  - Level-0 SPICE import + Level-1 `semantics` passes `cktir validate --strict` (`0` `G_sig` hallucination errors) on target SerDes blocks (`ctle_5g`, `lc_vco_5g`, `cp_v5`, `slicer_5g`).

### PR-2B (`Wave 2B`): `cktir diff` Wiring & GitHub PR Review Action
- **Fixes Gap:** `G2`
- **Depends On:** `PR-1A` merged to `main`.
- **Note on CLI budget:** `src/cktir/cli/_ir.py` is currently `230 / 250` nb LOC; keep CLI wiring minimal (`<= +15` LOC) or factor into existing CLI modules respecting `<= 250` LOC/file and updating CLI count guardrails explicitly if a new subcommand is added.

---

## 4. Quantitative Acceptance Dashboard

| Metric | Baseline (`origin/main@409b83b`) | Target After Plan |
|---|---|---|
| `src/cktir/` module count & Ring-1 budget | `48` mods, `Ring-1 <= 9,240`, `Ring-2 <= 2,260` | `48` mods, `Ring-1 <= 8,900 / 9,240`, `Ring-2` untouched |
| Touchstone 3 (`serdes_sky130` Level-0 -> Level-1) | Manual overlays only | Reproducible strict `G_sig`-gated triage across 4 representative RF/HS blocks |
| Touchstone 4 (Subspace diff + PR review) | `0%` | Deterministic `SubspaceDiff` + Markdown PR summary + reusable GitHub Action |

---

## 5. Per-Track Handoff Packets (Copy-Paste for Parallel Sessions)

```text
Track / Wave: PR-1A (Wave 1A — parallel with PR-1D, cktir-flow Wave 1, cktir-eda Wave 1)
Repository & branch: why250/cktir, feat/subspace-semantic-diff, base origin/main@409b83b
Plan path: docs/plans/pr-semantic-diff-and-serdes-level1-plan.md
Allowed write-set: src/cktir/index.py, tests/test_semantic_diff.py
Forbidden shared files: src/cktir/cli/_ir.py, src/cktir/__init__.py, benchmarks/*, all Ring-2 modules
+LOC quota & stop conditions: <= +220 nb LOC in src/cktir/index.py (cap 600); stop if Ring-1 > 9,240 or any guardrail fails
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_semantic_diff.py tests/test_v32_architecture_guardrails.py
```

```text
Track / Wave: PR-1D (Wave 1D — parallel with PR-1A, cktir-flow Wave 1, cktir-eda Wave 1)
Repository & branch: why250/cktir, feat/serdes-level1-triage, base origin/main@409b83b
Plan path: docs/plans/pr-semantic-diff-and-serdes-level1-plan.md
Allowed write-set: benchmarks/external_rf/*, tests/test_level1_semantics_triage.py
Forbidden shared files: src/cktir/* (zero production edits)
+LOC quota & stop conditions: 0 src/cktir/ LOC; stop if any G_sig strict audit or existing benchmark regresses
Verification commands: ruff check tests benchmarks && PYTHONPATH=src pytest -q tests/test_level1_semantics_triage.py tests/test_v32_architecture_guardrails.py
```
