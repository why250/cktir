## Summary

- **Intent & scope**: <What changed and why; cite `file:symbol` for code changes>
- **Out of scope**: <What intentionally did not change>

## Classification & revisions

- **Path**: `Docs` | `Patch` | `Patch (lightweight <= 50 LOC)` | `Milestone` | `Release` | `P0 Hotfix`
- **Workflow revision**: `why250/cktir@<SHA>` (`docs/development-workflow.md`)
- **Base SHA**: `<base_sha>`
- **Approved plan commit / link**: `<plan_sha_or_N/A>`
- **Verified head SHA**: `<head_sha>`
- **Reviewed head SHA & verdict**: `<head_sha_or_N/A>` — `mergeable` | `mergeable after minor fixes` | `send back for rework` | `N/A (Docs / lightweight Patch)`

## Verification

| Check | Layer | Status | Evidence or N/A reason |
|---|---|---|---|
| Lint & unit / contract tests | L1 | `NOT_RUN` | `<command / CI run link>` |
| Cross-repo integration / bridges | L2 | `NOT_RUN` | `<command / CI run link / N/A reason>` |
| Benchmarks / strict audits | L3 | `NOT_RUN` | `<command / CI run link / N/A reason>` |
| Held-out blind evaluation | L4 | `N/A` | `<aggregate-only report / N/A reason>` |
| Clean wheel install & compat matrix | L5 | `N/A` | `<command / CI run link / N/A reason>` |
| GitHub Actions CI (all required jobs) | CI | `NOT_RUN` | `<run link>` |

## Risks, rollback & visual check

- **Primary failure mode & catching test**: <Where this is most likely to break and which test detects it>
- **Rollback**: <Exact commit(s) / revert order and affected behavior>
- **Human schematic spot-check** (if drawing behavior changed): `N/A` | `Pending` | `Approved` (attach largest gain, worst regression / smallest gain, and seeded random non-blind pair with metric & seed)
