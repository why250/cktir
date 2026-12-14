# CktIR Improvement Plan Authoring Standard & Template

> **Purpose:** Codified standard for scoping changes and writing engineering improvement plans in `why250/cktir`. Match process weight to change size so human maintainers and AI coding agents stay aligned without creating unnecessary PR or doc overhead.

---

## 0. Change-Size Tiering & PR Workflow

| Tier | Scope | Recommended Workflow | Plan Location |
|---|---|---|---|
| **Tier 1 (Small)** | Bugfixes, doc tweaks, or single-module changes (`<= 200` net LOC, no public API / schema / guardrail change) | Open the implementation PR directly | PR description only (no new `docs/` file) |
| **Tier 2 (Standard)** | Feature iterations or multi-file fixes finishing in 1–2 PRs | **Two-stage Draft PR** on one branch: post plan & acceptance checks in Draft PR description → approve → push implementation commits on the same branch → Ready & Squash Merge (or track in a GitHub Issue) | Draft PR body / Issue (no `docs/archive/` churn) |
| **Tier 3 (Milestone)** | Architectural refactors, public API / schema bumps, cross-repo contracts (`cktir-flow`), or multi-PR epics | Standalone **Plan PR → Implementation PR(s)** using the template below | `docs/<plan>.md` → fold durable decisions into `docs/architecture.md` and archive to `docs/archive/` on completion |

---

## 1. Mandatory Quality Rules (Tier 2 & Tier 3)

1. **Code-Grounded Baseline:** Every baseline figure (commit SHA, `src/cktir/` module count, LOC, `pytest` count, benchmark metrics) must be measured directly from the current `main` branch — never copied from older docs.
2. **Exact Code Evidence (`file:symbol`):** Every identified gap must cite the exact file path and function/class/device name proving the gap exists today.
3. **Explicit Interface Contracts:** Each PR must specify exact public/internal function signatures, return dataclasses, JSON schema fields, CLI flags, or MCP tool parameters before implementation starts.
4. **Non-Goals & Hard Guardrails:** Every PR must explicitly list what it will *not* change and which repo invariants must stay unbroken (zero third-party runtime deps in `src/cktir/`, `v0.1` backward compatibility, `0` schematic hard-gate violations, CI runtime cap).
5. **Risk & Mitigation:** Any PR touching SPICE convergence, geometric routing, or schema migrations must name the primary failure mode and its concrete fallback/mitigation.
6. **Copy-Pasteable Verification Commands:** Every Definition of Done must include runnable `ruff` / `pytest` / `cktir` CLI commands with quantitative pass thresholds (not vague wording like "works well" or "looks cleaner").
7. **Dependency & Budget Transparency:** State PR ordering/parallelism, estimated `+LOC`, and impact on total steady-state `src/cktir/` LOC (`<= 11,500` non-blank/comment LOC; `<= 600` non-blank LOC per module) and CI duration.

---

## 2. Reusable Plan Template (Tier 3 Milestones)

```markdown
# <Plan Title> (`vX.Y.Z – vX.Y.W`)

> **Baseline:** `main@<short_sha>` (`<N>` modules in `src/cktir/`, `<LOC>` LOC, `<T>` pytest passing, `<B>` benchmark circuits with `0` hard-gate violations).
> **Objective:** <1–2 sentence concrete outcome and scope boundary>.
> **Related Docs:** Link to `docs/architecture.md` and any superseded/companion specs.

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | ... | `path/to/file.py:func_name` — concrete observation | Concrete measurable target |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-1** | `vX.Y.1` | G1 | None | PR-2, PR-5 | `+300` | High | `+20s` (`@pytest.mark.sim`) |

## 3. Sequenced PR Specifications

### PR-1 (`vX.Y.1`): <Concise Imperative Title>
- **Fixes Gap:** `G1`
- **Target Files:**
  - `src/cktir/...`
  - `tests/...`
- **Interface & Schema Contracts:**
  - `func_name(arg: Type) -> ReturnType`
  - CLI / MCP flags (if any)
- **Concrete Implementation Steps:**
  1. ...
  2. ...
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT ...
  - Preserve backward compatibility for ...
- **Risk & Mitigation:**
  - **Risk:** ...
  - **Mitigation:** ...
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_...py
  ```
  - Quantitative threshold 1 (`metric >= X` / `== 0`).

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@<sha>`) | Target After Plan |
|---|---|---|
| ... | ... | ... |

## 5. Roadmap Handoff & LOC Budget Check
- Map each PR to the downstream milestone it unblocks.
- Verify projected `src/cktir/` LOC stays within `<= 11,500` total (`<= 600` non-blank LOC/module) and zero-dependency core invariant holds.
```
