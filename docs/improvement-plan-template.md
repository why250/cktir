# CktIR Improvement Plan Authoring Standard & Template

> **Purpose:** Codified standard for scoping changes and writing engineering improvement plans in `why250/cktir` (and companion repos `cktir-flow`, `cktir-eda`). Match process weight to change size so human maintainers and parallel AI coding sessions stay aligned without creating unnecessary PR conflicts or doc overhead.

---

## 0. Change-Size Tiering & PR Workflow

| Tier | Scope | Recommended Workflow | Plan Location |
|---|---|---|---|
| **Tier 1 (Small)** | Bugfixes, doc tweaks, or single-module changes (`<= 200` net LOC, no public API / schema / guardrail change) | Open the implementation PR directly | PR description only (no new `docs/` file) |
| **Tier 2 (Standard)** | Feature iterations or multi-file fixes finishing in 1–2 PRs | **Two-stage Draft PR** on one branch: post plan & acceptance checks in Draft PR description → approve → push implementation commits on the same branch → Ready & Squash Merge (or track in a GitHub Issue) | Draft PR body / Issue (no `docs/archive/` churn) |
| **Tier 3 (Milestone)** | Architectural refactors, public API / schema bumps, cross-repo contracts (`cktir-flow` / `cktir-eda`), or multi-PR epics | Standalone **Plan PR → Parallel Wave Implementation PRs** using the template below | `docs/plans/<plan>.md` → fold durable decisions into `docs/architecture.md` and archive to `docs/archive/` on completion |

---

## 1. Mandatory Quality Rules (Tier 2 & Tier 3)

1. **Code-Grounded Baseline:** Every baseline figure (commit SHA, `src/cktir/` module count, LOC, `pytest` count, benchmark metrics) must be measured directly from the current `main` branch — never copied from older docs.
2. **Exact Code Evidence (`file:symbol`):** Every identified gap must cite the exact file path and function/class/device name proving the gap exists today.
3. **Explicit Interface Contracts:** Each PR must specify exact public/internal function signatures, return dataclasses, JSON schema fields, CLI flags, or MCP tool parameters before implementation starts.
4. **Non-Goals & Hard Guardrails:** Every PR must explicitly list what it will *not* change and which repo invariants must stay unbroken (zero third-party runtime deps in `src/cktir/`, `v0.1`/`v0.2` backward compatibility, `0` schematic hard-gate violations, CI runtime cap).
5. **Risk & Mitigation:** Any PR touching SPICE convergence, geometric routing, or schema migrations must name the primary failure mode and its concrete fallback/mitigation.
6. **Copy-Pasteable Verification Commands:** Every Definition of Done must include runnable `ruff` / `pytest` / `cktir` CLI commands with quantitative pass thresholds (not vague wording like "works well" or "looks cleaner").
7. **Dependency & Budget Transparency:** State PR Wave/dependencies/parallelism, per-PR `+LOC` quota, and impact on total steady-state LOC (`Ring-1 <= 9,240`, frozen `Ring-2 <= 2,260`, total `src/cktir/` `<= 11,500` non-blank LOC; `<= 600` non-blank LOC/module; `<= 250` LOC/CLI module) and CI duration.

### 1.1 Parallel-First PR Plan Rules (5 Hard Rules for Multi-PR Milestones)

To avoid artificial serialization when multiple tracks or companion repositories can progress concurrently:

1. **Wave DAG over Serial Lists:** Structure multi-PR milestones as a **Wave DAG** — **Wave 0** (tiny contract/stub PR merged first to `main`) → **Wave 1** (2–4 independent parallel PRs on separate branches) → **Wave 2** (lightweight join/integration PR if needed). Never bundle independent tracks onto one branch or add artificial serial ordering when no data/interface dependency exists.
2. **Contract-First Decoupling (Wave 0):** Whenever multiple tracks (intra-repo or cross-repo across `cktir`, `cktir-flow`, and `cktir-eda`) depend on shared dataclasses, protocol signatures, JSON schemas, or fixtures, land a minimal Wave 0 contract PR first so all implementation PRs can fan out immediately without rebase churn.
3. **Disjoint Write-Set Matrix:** Every PR within the same Wave must declare an explicit **Allowed Write-Set** (file whitelist) and **Forbidden Shared Files**. Concurrent PRs in the same Wave must **never** modify the same production file (each track adds its own `tests/test_<track>.py`). High-contention entrypoints (`cli/_ir.py`, `__init__.py`, `docs/architecture.md`, `CHANGELOG.md`) belong strictly to Wave 0 or a single Wave 2 join PR.
4. **Per-Track LOC Quota Allocation:** Partition available global LOC headroom across parallel PRs as explicit per-track `+LOC` quotas, reserving at least `20%` safety buffer so concurrent PRs that pass CI individually cannot breach global LOC guardrails when merged together.
5. **Per-Track Handoff Packets:** Emit one self-contained Handoff Packet per parallel PR (branch name, base SHA, Allowed Write-Set, Forbidden Files, `+LOC` quota, focused verification command, and stop conditions) so separate human or AI coding sessions can execute Wave 1 tracks concurrently with zero coordination overhead.

---

## 2. Reusable Plan Template (Tier 3 Milestones)

```markdown
# <Plan Title> (`vX.Y.Z – vX.Y.W`)

> **Baseline:** `origin/main@<short_sha>` (`<N>` modules in `src/cktir/`, `Ring-1 = <R1> / 9,240`, `Ring-2 = <R2> / 2,260`, total `<LOC> / 11,500` LOC, `<T>` pytest passing, `<B>` benchmark circuits with `0` hard-gate violations).
> **Objective:** <1–2 sentence concrete outcome and scope boundary>.
> **Related Docs:** Link to `docs/architecture.md` and any superseded/companion specs.

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | ... | `path/to/file.py:func_name` — concrete observation | Concrete measurable target |

## 2. Wave DAG & Execution Matrix (Dependencies, Write-Set, Quota & Risk)

| Wave | PR | Repo & Branch | Fixes | Depends On | Parallel With | Allowed Write-Set (Disjoint Within Wave) | +LOC Quota | Risk | CI Impact |
|---|---|---|---|---|---|---|---|---|---|
| **Wave 0** | **PR-0** | `cktir` `feat/<topic>-contracts` | Contracts | `origin/main` | None (unlocks Wave 1) | `src/cktir/model.py`, `src/cktir/schematic/api.py` | `<= +60` | Low | `+5s` |
| **Wave 1A** | **PR-1A** | `cktir` `feat/<topic>-track-a` | G1 | PR-0 | PR-1B, PR-1C | `src/cktir/parser.py`, `tests/test_<track_a>.py` | `<= +140` | Medium | `+10s` |
| **Wave 1B** | **PR-1B** | `cktir` `feat/<topic>-track-b` | G2 | PR-0 | PR-1A, PR-1C | `src/cktir/import_spice*.py`, `tests/test_<track_b>.py` | `<= +140` | Medium | `+10s` |
| **Wave 2** | **PR-2** | `cktir` `feat/<topic>-join` | Integration | PR-1A, PR-1B | None | `src/cktir/cli/_ir.py`, `docs/architecture.md`, `tests/test_<join>.py` | `<= +60` | Low | `+15s` |

## 3. Track PR Specifications

### PR-1A (`Wave 1A`): <Concise Imperative Title>
- **Fixes Gap:** `G1`
- **Branch & Base:** `feat/<topic>-track-a` from `origin/main` (after Wave 0)
- **Allowed Write-Set:**
  - `src/cktir/...`
  - `tests/test_<track_a>.py`
- **Forbidden Shared Files (owned by Wave 0 / Wave 2 / sibling tracks):**
  - Do NOT edit `src/cktir/cli/_ir.py`, `src/cktir/import_spice*.py`, `docs/architecture.md`
- **+LOC Quota:** `<= +140` non-blank production LOC (module cap `<= 600`)
- **Interface & Schema Contracts:**
  - `func_name(arg: Type) -> ReturnType`
  - CLI / MCP flags (if any; otherwise deferred to Wave 2)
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
  PYTHONPATH=src pytest -q tests/test_<track_a>.py tests/test_v32_architecture_guardrails.py
  ```
  - Quantitative threshold 1 (`metric >= X` / `== 0`).

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`origin/main@<sha>`) | Target After Plan |
|---|---|---|
| ... | ... | ... |

## 5. Roadmap Handoff & Aggregate LOC Budget Check
- Verify sum of all track `+LOC` quotas retains `>= 20%` buffer under `Ring-1 <= 9,240`, frozen `Ring-2 <= 2,260`, total `<= 11,500`, `<= 600` LOC/module, and `<= 250` LOC/CLI module.
- Map each Wave to the downstream `cktir-flow` / `cktir-eda` milestone it unblocks.

## 6. Per-Track Handoff Packets (Copy-Paste for Parallel Sessions)

```text
Track / Wave: PR-1A (Wave 1A — parallel with PR-1B)
Repository & branch: why250/cktir, feat/<topic>-track-a, base origin/main@<post_wave0_sha>
Plan path & approved SHA: docs/plans/<plan>.md, <approved_sha>
Allowed write-set: <exact file list>
Forbidden shared files: <exact sibling/shared file list>
+LOC quota & stop conditions: <= +<N> net src LOC; stop if any module > 600 LOC or guardrail fails
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_<track_a>.py tests/test_v32_architecture_guardrails.py
```
```
