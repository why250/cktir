# cktir Ecosystem Development Workflow (Draft)

* Status: Draft, pending maintainer approval

* Date: 2026-12-17

* Scope: `why250/cktir`, `why250/cktir-flow`, `why250/cktir-eda`, and future repositories in the same ecosystem

* Proposed home after adoption: `why250/cktir` at `docs/development-workflow.md` (see Section 13). This Flow draft does not activate policy in other repositories.

## 1. Purpose

The maintainer owns circuit semantics, architecture and final decisions. LLMs develop plans, implement changes, test them and document the evidence. Each change should be reproducible and reversible.

Two choices keep review manageable.

* **The PR is the change record.** The maintainer reviews evidence, risks and representative outputs. CI and an independent reviewer check implementation details for functional changes.

* **One milestone, one PR per affected repository** by default. Keep related work together in small commits with explicit dependencies and rollback instructions.

Core principles:

1. **Choose the path by impact** (Section 3). Agree on milestone scope before implementation.

2. **Evidence over claims.** Distinguish checks that passed, failed, did not run or do not apply (Section 8).

3. **The maintainer owns merge and release decisions.** LLMs do not auto-merge or auto-release unless the current task explicitly authorizes it.

4. **The maintainer signs off circuit correctness and readability.** Passing automated metrics does not mean a schematic is sensible.

### 1.1 Language policy

All in-repository documentation, plans, specifications, code comments, commit messages, and PR descriptions are written in English only. Discussion with the maintainer may be in Chinese, but nothing in Chinese lands in the repository.

## 2. Roles

| Role | Responsibility | Must not |
| ----- | ----- | ----- |
| Maintainer (architect / sign-off) | Set direction, approve the plan, read the sign-off packet, spot-check schematics, decide merges and releases | Be expected to line-review every diff |
| Planning LLM | Survey current state, propose options, write the plan, split it into slice commits | Sneak functional code changes into the plan commit |
| Implementation LLM | Implement the approved slices, write tests, run verification | Expand scope, change acceptance criteria, approve its own work, use `--no-verify`, or force-push shared branches |
| Review LLM | Independently review the diff, find counterexamples, audit evidence, produce the sign-off packet | Share the implementation conversation and rubber-stamp it |
| CI / automation | Run tests, benchmarks, compatibility matrices, release checks | Replace human circuit judgment |

Use separate conversations for milestone planning, implementation and review. A fresh review conversation can inspect the repository, reproduce failures and rerun checks. Keep the implementation conversation private to reduce anchoring. Prefer a different reviewer model when available.

## 3. Choose the development path

Classify by behavior and risk before starting. Use the highest applicable path for mixed changes. Reclassify if the scope grows. Release is a separate decision after merge.

| Path | Scope | Plan gate | Merge or release evidence |
| ----- | ----- | ----- | ----- |
| Docs | Prose, links, plans and policy proposals with no runtime or enforcement change | State intent and scope in the PR | Check changed documents, references and affected consistency rules. Independent review optional |
| Patch | Local fixes or refactors within an existing contract | Short PR plan with reproduction, expected result and rollback | L1-L3, independent review (unless lightweight-exempt below) and a short decision summary |
| Milestone | Features, algorithms, circuit semantics, connectivity, public APIs, schemas or scoring | Open a draft with a plan-only commit. Obtain maintainer approval before implementation | L1-L4, independent review and the Section 7 packet |
| Release | Publication of a specific candidate | Identify the candidate, paired versions and release scope | L1-L5 and maintainer authorization under Section 9 |

**Lightweight Patch exemption.** A Patch with `<= 50` changed lines that does not touch public APIs, schemas, layout or routing algorithms, scoring, or CI gates may skip the separate Review LLM conversation if it includes a targeted regression test, passes all GitHub Actions CI checks, and receives direct maintainer diff sign-off.

**Contract-bearing non-code files.** Files outside `src/` that carry runtime, prompt, schema, packaging, or enforcement contracts are never Docs-only. This includes generated prompt specs (for example, Flow's `docs/semantic-layout-plan-prompt.md`, which requires `python scripts/build_semantic_prompt.py --check`), JSON schemas, `.github/workflows/**`, and `pyproject.toml`. Changing the underlying rules or behavior takes the Milestone path; changing CI enforcement takes at least the Patch path. Never lower a gate in the same change it is intended to assess without separate maintainer approval.

For each functional PR, reproduce the problem, implement in slices, verify the candidate, request independent review (when required) and obtain a maintainer decision. Require a human schematic check whenever drawing behavior changes. Use Section 12 for urgent P0 fixes.

## 4. WIP limits and prioritization

1. Work on one functional milestone at a time. Keep future ideas in the backlog until selected for implementation.

2. Aim for at most one active functional Milestone PR plus one concurrent Docs or Patch PR per repository. Urgent P0 hotfixes and **orthogonal Wave-1 parallel Track PRs** declared with disjoint file write-sets and per-track `+LOC` quotas under [`docs/improvement-plan-template.md`](improvement-plan-template.md) are explicitly exempt. Finish or close stale work and move deferred ideas to the backlog. Changing a PR to draft does not free a slot.

3. Prioritize issues with supporting evidence in this order.

   * P0: wrong data, broken connectivity, broken on install, broken release chain, already-broken compatibility

   * P1: structural defects recurring across circuits, verification blind spots, interface drift

   * P2: single-circuit cosmetics, new features, long-term architecture ideas

4. **Correctness fixes** need one reproducible violation of an explicit invariant, a passing control and counterexamples that bound the fix. **Heuristics** such as spacing preferences or score weights normally need support from at least three distinct calibration circuits (`min_support >= 3`). Use a local sidecar for isolated preferences. Count distinct circuits, not renamed copies or parameter sweeps.

**Worked case: 5T OTA tail inversion.** A missing orientation diagnostic is a Milestone because it changes a circuit-semantic check. Reproduce the inversion on the current baseline and compare with a correctly placed tail. Reverse the expected ordering for PMOS and test an ambiguous switched topology. Judge final symbol positions after refinement. A drawing violation alone says nothing about electrical failure. One confirmed counterexample justifies proposing the fix. Obtain plan approval before implementation. A new preferred spacing rule still needs broader evidence.

## 5. Plans (plan gate)

### 5.1 Serial single-PR vs. parallel Wave-DAG stratification

Choose the execution topology based on write-set coupling before implementation starts:

* **Tightly-coupled core milestones (`One milestone, one PR`, default for kernel changes):** Start the milestone with a plan-only commit on a draft PR (or a Plan Gate PR when cross-repo coordination or a design decision is required). Implement sequential slice commits on that branch and mark it ready for independent review once all pre-review checks pass.
* **Orthogonal multi-asset or multi-module milestones (`Wave DAG + Disjoint Write-Set`):** When a milestone spans independent asset groups, modules, or repositories with non-overlapping file write-sets, author the plan using [`docs/improvement-plan-template.md`](improvement-plan-template.md) (`Wave 0` contract/plan gate -> `Wave 1` concurrent independent Track PRs with declared Allowed Write-Sets and per-track `+LOC` quotas -> `Wave 2` join/integration).
* **Single-orchestrator execution:** For multi-track or multi-repo Waves, a single orchestrator session may dispatch parallel read-only audits, advance all unblocked Wave PRs to green CI, and present one batched merge-approval summary to the maintainer.
* Keep long-term vision separate from actionable plans. Put deferred work in the backlog.

### 5.2 Plan template

Every Milestone plan contains at least the following sections.

```
# <Milestone> Improvement Plan

- Baseline: main@<SHA> (<version>), verified <YYYY-MM-DD>
- Workflow revision: <repository and commit SHA>
- Target repositories and compatibility constraints: <e.g. cktir>=4.1.0, API_VERSION == 2>

## 1. Problem and evidence
<Describe the reproducer, baseline metrics, and exact `file:symbol` code evidence. Separate observations from inferences.>

## 2. Goals and non-goals
<Describe included and excluded behavior.>

## 3. Invariants
<List hard gates, determinism, compatibility, dependency and license boundaries (e.g. Apache-2.0 clean repo, no vendored external data), module LOC budgets, and full green CI completion requirements.>

## 4. Approach and slice commits
| Slice commit | Scope | Depends on | Estimated change size | Risk |
|---|---|---|---|---|
| <commit> | <change> | <prerequisites> | <lines> | <risk> |

## 5. Acceptance criteria (definition of done)
<Quantified target metric + non-regressing guardrails + human spot-check items>

## 6. Verification plan
<What runs at unit / integration / benchmark / blind-test / clean-install level>

## 7. Risks, rollback, and stop conditions
<Describe when to stop and how to roll back each slice or dependent series.>

```

### 5.3 Plan validity

* Every plan states its baseline SHA. If `main` has moved materially before implementation starts, re-check the plan's assumptions first and revise the plan if needed.

* Quantified claims in a plan state their source: measurement, CI result, or estimate. Estimates must not be written as established facts.

* When a plan is superseded, mark it `Superseded by <link>`. The README links only currently valid plans.

## 6. Implementation inside the milestone PR

### 6.1 Handoff packet

Start milestone implementation in a fresh conversation. Copy the following fields into the handoff and keep the approval record in the PR, outside the files under review.

```
Repository, PR, branch and expected head SHA:
Plan path, approved plan commit SHA and maintainer decision reference:
Baseline commit and dependency revisions:
Slice commits to implement, in order:
Out-of-scope areas that must not change:
Acceptance criteria and verification commands:
Known risks and stop conditions:

```

Before writing, compare the remote head to the expected SHA. If it changed, inspect the intervening diff and refresh the handoff before continuing. Do not overwrite another contributor's work, bypass hooks with `--no-verify`, or force-push shared branches. A material change to scope, invariants or acceptance criteria requires a revised plan and renewed approval. Ordinary implementation commits leave the approved plan reference intact.

### 6.2 Slice commits and rollback

Keep the history useful for bisecting and rollback.

1. Keep each slice buildable and run its relevant checks before moving on. Record dependencies. For a dependent series, revert in reverse dependency order or revert the milestone as a unit.

2. Aim for a soft ceiling of 300-500 changed lines per slice, excluding documentation and generated files. Split PRs by risk or release needs.

3. Refactors and functional changes are separate slice commits.

4. Explain the reason for each change in its commit message.

5. No special-casing benchmark circuit IDs, file names, or exact device counts. General rules require counterexample tests.

6. Land low-risk prerequisites first. Drop a failed optional slice only if the remaining work still satisfies the approved plan. Otherwise return to the plan gate.

Push verified batches to the same branch and wait until all required GitHub Actions CI jobs complete green before treating the batch as verified. For multi-slice Milestones with foundational schema or API slices, request an interim checkpoint review on those slices before building the remaining stack so review diffs stay bounded.

Use a **merge commit** by default for Milestones so slice commits and PR-recorded `approved_plan`, `verified_head`, and `reviewed_head` SHAs remain intact for bisecting and rollback. If a rebase merge is used, record the resulting main-branch commit mapping in the PR close-out note.

Split into multiple PRs only for one of the following reasons.

* A breaking API or schema change that needs its own compatibility discussion

* Cross-repository changes that must land in a specific order

* An irreversible migration or data-format change

* Slices that genuinely need different release timing

* One slice is blocked externally while the rest should ship

* Orthogonal multi-asset or multi-module tracks declared with disjoint write-sets and per-track `+LOC` quotas in a Wave-DAG plan ([`docs/improvement-plan-template.md`](improvement-plan-template.md))

### 6.3 Implementation order

1. Reproduce the problem first, or write a failing test/audit first, then change the implementation.

2. Make the smallest change that satisfies the slice's acceptance criteria. If an assumption fails, stop and revise the plan before expanding scope.

3. Before marking the PR ready, run the required automated checks for its path (Section 8) and confirm all GitHub Actions CI jobs pass on the pushed head. Complete any remaining human or blind checks before the merge decision.

4. Map each acceptance criterion in the PR description to its status, evidence and remaining limitations.

### 6.4 Acceptance criteria are not self-editable

Do not loosen thresholds, remove failing cases or revise acceptance criteria to obtain a pass. Explain any proposed exception in a dedicated PR section and obtain separate maintainer approval first. For unstable timing tests, investigate variance and propose isolated runs or trend tracking.

## 7. Independent review and sign-off packet (merge gate)

### 7.1 Independent review

Start with the approved plan or PR scope, diff and evidence. Inspect related code and tests independently. Look for counterexamples and check at least the following.

* Whether the approved scope was expanded

* Benchmark special-casing or metric gaming

* Edge cases, compatibility, failure modes, and rollback paths

* Whether claims are grounded in exact `file:symbol` code and test evidence rather than subset-only verification

* Whether repository guardrails hold: module LOC budgets, zero unapproved runtime dependencies, and license/data boundaries

* Whether all required GitHub Actions CI checks completed green on the current head with no unapproved skipped jobs

* Whether documentation, CHANGELOG, and version numbers match the code

Use `mergeable`, `mergeable after minor fixes` or `send back for rework` with evidence. Address findings on the same branch and review the resulting diff. A conditional verdict stays open until the fixes have been verified.

### 7.2 Sign-off packet for the maintainer

For a Milestone, the independent reviewer prepares a five-minute summary in Chinese for the maintainer. Keep the evidence and decision record in English on the PR. For a Patch, condense this to the change, proof, remaining risk, rollback and recommendation.

```
## Decision requested
- Recommendation and open trade-offs:
- Approved plan / candidate head / reviewed head / verified head:
- What changed and how data flows (three to five bullets):

| Criterion | Baseline | Candidate | Status | Evidence or N/A reason |
|---|---|---|---|---|
| <invariant or target> | <before> | <after> | <status> | <command or run link> |

## Risks and recovery
- Worst regression, likely failure mode and test that detects it:
- Visual samples and maintainer decision, if applicable:
- Rollback commits, order and affected behavior:

```

For visual changes, compare the largest improvement, the worst regression and a seeded random example from the non-blind evaluation set. Record the selection metric and seed. If nothing regressed, show the smallest gain. If fewer than three cases exist, show all of them. Keep blind examples in the restricted review channel.

### 7.3 Human circuit spot-check

For changes to schematic output, the maintainer checks the following items on the paired images.

* Left-to-right signal flow and sensible stage ordering

* Symmetry and gate orientation of differential pairs, current mirrors, and cascodes

* Bias branches, bulk/substrate ties, supply/ground symbols correct

* Port placement, labels, and device size annotations readable

* Return a harder-to-read drawing for rework even when the metrics improve.

### 7.4 Merge conditions

Record `verified_head` and, where required, `reviewed_head` in the PR alongside the run links and review verdict. Both applicable SHAs must match the current PR head. Record the base SHA and actual tested revision as well when CI builds a synthetic merge. After a push, recheck the diff, rerun affected checks and refresh the verdict. Explain any reuse of unaffected evidence with its original SHA. Reassess integration if the base or paired dependencies change.

Merge only when all required checks pass, blocking findings are closed, applicable human checks are recorded and the maintainer agrees. When review is required, the final verdict must be `mergeable`. A green workflow alone cannot establish this.

## 8. Verification layers

### 8.1 Evidence and applicability

| Layer | What to verify | When |
| ----- | ----- | ----- |
| L1 Unit | Lint, unit tests, contract tests | Patch, Milestone, Release |
| L2 Integration | Cross-repository bridges, entry points, geometry handoff | Patch, Milestone, Release |
| L3 Benchmark | Full internal suite, hard gates and strict audits such as SAR | Patch, Milestone, Release |
| L4 Blind test | Frozen held-out evaluation and independent human comparisons | Milestone before merge, Release |
| L5 Release | Clean wheel install, smoke test, compatibility matrix and documentation consistency | Release before publishing |

Use these states for each check, including Docs checks. A skipped job needs classification.

| State | Meaning | Decision |
| ----- | ----- | ----- |
| `PASS` | Executed and met the criterion | Provide command, result and revision |
| `FAIL` | Executed and missed the criterion | Block until corrected and rerun |
| `NOT_RUN` | Required evidence missing, skipped, cancelled or stale | Block until verified |
| `N/A` | Outside this path or no relevant surface exists | Explain why. Get maintainer agreement for an exception within a required layer |

Missing tools, data or time never justify `N/A`. Distinguish structural checks, synthetic fixtures and real simulation. For a prose-only policy edit, verify the document and references. L1-L5 can be `N/A` because no executable or package contract changed.

For cross-repository checks, distinguish the minimum supported host, the pinned release pair and moving host `main`. Record resolved SHAs, versions, API level and which plugins participated in each run. A test against host `main` cannot certify a released pair.

### 8.2 Algorithm experiments

1. State the hypothesis, primary metric, guardrails and evaluation set before tuning. Pin baseline and candidate revisions, dependencies, dataset revision, split, seeds, solver settings and commands.

2. Change one factor at a time. Disable the new mechanism for an ablation when possible. For a deterministic defect, show a failing baseline, a passing fix and negative controls.

3. Report distributions or averages alongside worst cases, regressions, runtime, peak memory and repeatability. Identify unmeasured quantities. Keep electrical connectivity checks separate from drawing conventions.

4. If both layout and scoring change, freeze both output sets and evaluate all four combinations on the same inputs.

| Frozen output | Original scorer | Candidate scorer |
| ----- | ----- | ----- |
| Baseline layout | A | B |
| Candidate layout | C | D |

Compare C with A to isolate layout quality under the old scorer. Compare B with A and D with C to measure scoring changes on fixed drawings. A change from A to D alone cannot demonstrate a layout improvement.

### 8.3 Blind evaluation

Freeze the held-out set before tuning. A separate evaluator runs it on the candidate and returns only aggregates and gate outcomes to implementers. Prefer executing blind runs via a `--summary-only` script or isolated CI workflow that prints only aggregate metrics and pass/fail gates, preventing circuit IDs or per-case logs from entering implementation conversations and public PR evidence. If samples leak or results guide further tuning, retire the affected set to regression use and freeze a fresh one before claiming blind performance. Reuse an L4 report at release only if the evaluated behavior, dependencies and inputs are unchanged and documented.

## 9. Versioning and releases (release gate)

1. Update `Unreleased` in the CHANGELOG for user-visible changes. Merging a feature does not publish it or require a version bump.

2. Set the version at release close-out. Keep published artifacts immutable and record subsequent fixes in the next version.

3. Before publication, verify the candidate.

   * \[ \] `pyproject.toml`, package version, planned tag, CHANGELOG and README agree.

   * \[ \] Build the distribution from the recorded revision. Install the wheel in a clean environment and run the smoke test.

   * \[ \] Verify the minimum supported host, pinned release pair and moving host. Update the pairing record and check existing install paths.

   * \[ \] Record L1-L5 evidence for the candidate under Section 8. Resolve all required failures and missing runs.

   * \[ \] Obtain explicit maintainer authorization to publish.

4. After publication, check the Git tag, GitHub Release, published PyPI version and clean install from the index. Record discrepancies immediately and follow up with a new version if a published artifact needs correction.

5. Release cadence follows milestones. Keep unreleased behavior clearly labeled until publication.

## 10. Documentation lifecycle

* Track execution plans through `Draft -> Approved -> Implementing -> Done / Superseded`. Record transitions on the PR and finalize the plan header at close-out. Keep approval and verification SHAs in PR metadata to avoid commits that invalidate their own evidence.

* The README describes only the real state of the current release or current `main`. Roadmap content is labeled separately from current state.

* Metric numbers carry version and date, e.g. "v0.25.0, 2026-12-17, held-out n=49". Stale metrics are updated or removed.

* After each milestone, record incorrect assumptions, missed failures and proposed changes to the workflow, templates or rulebook. Keep the retrospective in the PR or backlog.

## 11. Maintainer learning loop

The decision summary should let the maintainer trace the change without reading the whole diff.

1. The core data flow of this change

2. Where it is most likely to break, and which test catches that

3. What exactly to roll back if needed, and what that affects

Reserve one weekly session for reading code and studying failure cases.

## 12. Exception: hotfixes

For P0 failures such as corrupted results, broken connectivity or installation failures, use a minimal reproduction and recovery plan in the PR. Keep L1-L3, applicable human checks, and independent review (hotfixes meeting the Section 3 lightweight Patch threshold may use direct maintainer diff sign-off). Use Section 9 for publication. Record root cause and prevention afterward. Keep unrelated features out of the fix.

## 13. Adoption and amendments

Finalize this draft in `cktir-flow` PR #72, then land the approved canonical workflow directly in `why250/cktir` at `docs/development-workflow.md` rather than merging and later deleting a full duplicate copy in `cktir-flow`. Until that canonical document lands, this proposal remains a Flow draft.

During adoption across `cktir`, `cktir-flow`, `cktir-eda`, and future ecosystem repositories, add two lightweight local files per repository instead of copying the policy text:

* `AGENTS.md`: links to the canonical policy revision in `why250/cktir` and lists repository-specific verification commands, contract-bearing files, and local guardrails.

* `.github/PULL_REQUEST_TEMPLATE.md`: captures the development path, base/verified/reviewed SHAs, and the four-state evidence table (`PASS`, `FAIL`, `NOT_RUN`, `N/A`).

| Repository | Local responsibilities |
| ----- | ----- |
| `cktir` | IR, public contracts, simulation and host compatibility |
| `cktir-flow` | Layout experiments, schematic audits, Golden evaluation and visual checks |
| `cktir-eda` | Import/export round trips, geometry handoff and tool-specific validation |

Record the shared policy revision in each milestone plan. Propose policy amendments as documentation PRs with a rationale and worked cases. Obtain maintainer approval before adoption. Changes to enforcement follow Section 3 separately.
