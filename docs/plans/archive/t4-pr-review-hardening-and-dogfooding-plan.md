# T4 PR Review Action Hardening, Detail Rendering & Live Dogfooding Plan

- **Status:** `Completed` (Lightweight Hardening Plan Gate — runs in parallel with `why250/cktir-flow` and `why250/cktir-eda` hardening PRs)
- **Baseline:** `why250/cktir` `origin/main@e411be3` (`PR #148`, `#149`, `#151` merged; `0` open PRs; `Ring-1 <= 9,240`, frozen `Ring-2 <= 2,260`, `cli/_ir.py <= 250`, `API_VERSION == 2`, `dependencies = []`).
- **Objective:** Fix the 3 concrete code-level bugs/gaps found in the post-Wave-2 health check of `src/cktir/index.py` and `.github/workflows/cktir-pr-review.yml`, and wire optional visual/electrical PR review summaries so Touchstone 4 works reliably on real multi-file open-PDK repositories.
- **Companion Parallel Plans:** `why250/cktir-flow` (`docs/plans/t2-tier3-folded-synergy-and-visual-verification-plan.md`), `why250/cktir-eda` (`docs/plans/t1-xschem-degauge-hardening-and-roundtrip-plan.md`).

---

## 1. Code-Audited Gaps (From Live Health Check)

| ID | Gap / Bug | Exact Code Evidence (`file:line` / `symbol`) | Target Standard |
|---|---|---|---|
| **G1** | `.plan.json`-only PRs are silently dropped | `.github/workflows/cktir-pr-review.yml:24,64` triggers on `**/*.plan.json`, but line 64 runs `git diff --name-only ... -- "*.ckt.json"`, causing pure `Delta T` PRs to post `"No modified .ckt.json files detected."`. | Detect changed `*.ckt.json` **and** `*.plan.json`; map standalone `<mod>.plan.json` changes back to their sibling `<mod>.ckt.json` and report `ELECTRICAL INVARIANT` + `Delta T` diff cleanly. |
| **G2** | Multi-file designs with relative `imports` break in `cktir-pr-review.yml` | `.github/workflows/cktir-pr-review.yml:83–85` extracts only the single root `base` file into `tmp_dir / Path(rel).name`, omitting imported sibling `.ckt.json` submodules. | Materialize `base_sha` via `git worktree add --detach` (or `git archive`) in a temp directory so relative `imports` resolve identically for both `base` and `head`. |
| **G3** | `diff_designs` omits `instances` deltas and `format_pr_diff_markdown` hides parameter `old -> new` values | `src/cktir/index.py:81–94,135` inspects `base.root.devices` only (omitting `instances` add/remove/modify) and prints only device names (`Modified devices: M1`) without concrete parameter deltas (`M1.w: 10u -> 20u`). | Add `added_instances` / `removed_instances` / `modified_instances` to `SubspaceDiff` (with backward-compatible defaults) and render concrete `ref.param: old -> new` bullets in `format_pr_diff_markdown`. |
| **G4** | Touchstone 4 Channel 2 (visual schematic diff) & Channel 3 (`ngspice` `@spec` table) not yet wired in workflow | `.github/workflows/cktir-pr-review.yml` runs `cktir diff` only. | Add opt-in workflow inputs (`render_visual_diff`, `run_spec_check`) that attach `cktir-flow` SVG diff artifacts / links and `ngspice` `@spec` Pass/Fail delta table when available, verified by a live dogfooding PR. |

---

## 2. Wave DAG & Execution Matrix

| Wave | PR | Repo & Branch | Fixes | Depends On | Parallel With | Allowed Write-Set | +LOC Quota | Risk |
|---|---|---|---|---|---|---|---|---|
| **Wave 1A** | **PR-H1** | `cktir` `fix/t4-subspace-diff-and-pr-action` | G1, G2, G3 | `origin/main@e411be3` | `cktir-flow` PR-H2, `cktir-eda` PR-H3 | `src/cktir/index.py`, `.github/workflows/cktir-pr-review.yml`, `tests/test_semantic_diff.py`, `tests/test_pr_review_action.py` | `<= +90` nb src LOC (`index.py <= 440 / 600`) | Low |
| **Wave 2A** | **PR-H4** | `cktir` `feat/t4-visual-and-spec-pr-channels` | G4 | PR-H1 | `cktir-flow` Pages refresh | `.github/workflows/cktir-pr-review.yml`, `tests/test_pr_review_action.py` | `0` `src/cktir/` LOC | Low |

---

## 3. Verification Commands & Definition of Done

```bash
ruff check src tests
PYTHONPATH=src pytest -q tests/test_semantic_diff.py tests/test_pr_review_action.py tests/test_v32_architecture_guardrails.py
```

- Pure `.plan.json` edit produces a non-empty `ELECTRICAL INVARIANT` diff section (zero `"No modified .ckt.json files detected."` false skips).
- Multi-file hierarchical `.ckt.json` with relative `imports` diffs cleanly in workflow simulation without missing-import errors.
- `diff_designs` reports `instances` changes and `format_pr_diff_markdown` prints exact `old -> new` parameter deltas.

---

## 4. Per-Track Handoff Packet (Parallel Session)

```text
Track / Wave: cktir Hardening Wave 1A (PR-H1 — parallel with cktir-flow PR-H2 & cktir-eda PR-H3)
Repository & branch: why250/cktir, fix/t4-subspace-diff-and-pr-action, base origin/main@e411be3
Plan path: docs/plans/t4-pr-review-hardening-and-dogfooding-plan.md
Allowed write-set: src/cktir/index.py, .github/workflows/cktir-pr-review.yml, tests/test_semantic_diff.py, tests/test_pr_review_action.py
Forbidden shared files: src/cktir/cli/_ir.py, all Ring-2 modules, why250/cktir-flow, why250/cktir-eda
+LOC quota & stop conditions: <= +90 nb LOC in src/cktir/index.py; stop if Ring-1 > 9,240 or any guardrail fails
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_semantic_diff.py tests/test_pr_review_action.py tests/test_v32_architecture_guardrails.py
```
