# PyPI Release, Packaging & Docs Hygiene Plan (`v4.3.1 -> v4.3.2`)

> **Baseline:** `main@5d044dd` (`5d044dd4273b1cd8300895ae68d5fa93e92af38c`, `40` modules in `src/cktir/`, `11,447` non-blank/non-comment LOC against the `11,500` ceiling, largest module `src/cktir/cli.py` at `747 / 750` LOC, `278` pytest passing, `ruff check src tests` clean, `0` PyPI releases [`HTTP 404`], `0` Git tags, `0` GitHub topics).
> **Objective:** Unblock end-to-end `pip install cktir` and `pip install "cktir[schematic]"` on PyPI, eliminate stale packaging/README/CHANGELOG metadata, archive completed historical plans without breaking internal links, and add automated packaging & link-integrity checks with `0` added runtime LOC.
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/architecture.md`](architecture.md) · Companion plugin plan `why250/cktir-flow:docs/pypi-sync-and-docs-hygiene-plan.md`.

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | PyPI distribution & release workflow missing | `pyproject.toml:[project]` (`version = "4.3.1"`) returns `HTTP 404` on `https://pypi.org/pypi/cktir/json`; `.github/workflows/` has `ci.yml`, `external-rf-bench.yml`, `nightly-signoff.yml` but no `publish.yml`; `git tag` is empty (`0` tags). This breaks `pip install "cktir[schematic]"` and `cktir-flow`'s `dependencies = ["cktir>=3.8.0"]`. | Automated `.github/workflows/publish.yml` (sdist + wheel build, `twine check`, isolated wheel import/CLI smoke test, PyPI Trusted Publishing with initial-bootstrap fallback) + live `cktir==4.3.2` on PyPI and GitHub Release `v4.3.2`. |
| **G2** | Stale packaging metadata & dead optional extra | `pyproject.toml:8` (`description`) still advertises `"schematic renderer"` (removed in `v4.0.0`); `pyproject.toml:41–43` (`[project.optional-dependencies].milp`) still declares `"highspy>=1.7"` despite `0` occurrences of `highspy` in `src/cktir/`. | Accurate `description` reflecting the v4.x coordinate-free IR + simulation/verification + pluggable EDA core; remove dead `milp` extra and verify all declared extras in a unit test. |
| **G3** | README & CHANGELOG version drift | `README.md:5` badge is stuck at `version-4.0.1`; `README.md:137` still calls `v4.3` `"proposed"`; `README.md:157–161` still lists completed `v2.7 -> v3.0` `"Earlier targets"` referencing `cktir[milp]` and the removed core renderer; `CHANGELOG.md` jumps from `4.1.0` to `2.6.0` and is missing `v4.2.0`, `v4.3.0`, and `v4.3.1`. | `README.md` badge, install instructions (`pip install cktir` / `pip install "cktir[schematic]"`), and Roadmap Status synchronized to `v4.3.2`; `CHANGELOG.md` backfilled through `v4.3.2` with no missing minor releases. |
| **G4** | `docs/` root sprawl & unchecked relative links | `docs/` contains `25` files with completed historical plans (`hardening-improvement-plan.md`, `roadmap-v2.4-v3.0.md`, `roadmap-v3.1-v3.3.md`, `schematic-rendering-and-plugin-plan.md`, `v4-schematic-handoff-and-core-slimming-plan.md`, etc.) mixed at root alongside active specs (`architecture.md`, `spec-v0.1.md`, `spec-v0.2.md`, `improvement-plan-template.md`); `README.md` links to `11` `docs/*.md` paths with no automated link verifier. | Archive completed historical plans under `docs/archive/`, keep root `docs/` focused on active specs/templates/current plans, update all relative references in `README.md`, `CONTRIBUTING.md`, `docs/architecture.md`, and `docs/improvement-plan-template.md`, and guard internal markdown links in `pytest`. |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Runtime LOC | Test/CI LOC | Risk | CI Impact |
|---|---|---|---|---|---:|---:|---|---|
| **P1** | `v4.3.2` prep | G2, G3 | None | Companion `cktir-flow` F1 | `0` | `+60` | Low | `< 2s` (unit test) |
| **P2** | `v4.3.2` prep | G4 | P1 | Companion `cktir-flow` F1 | `0` | `+45` | Low | `< 2s` (link check) |
| **P3** | `v4.3.2` | G1 | P1, P2 | Unblocks `cktir-flow` F2 | `0` | `+85` | Medium | Release workflow only (`~60s`) |

## 3. Sequenced PR Specifications

### P1 (`v4.3.2` prep): Clean `pyproject.toml`, README & CHANGELOG Metadata
- **Fixes Gaps:** `G2`, `G3`
- **Target Files:**
  - `pyproject.toml`
  - `README.md`
  - `CHANGELOG.md`
  - `tests/test_packaging_and_docs_hygiene.py`
- **Interface & Metadata Contracts:**
  - `pyproject.toml`:
    - Update `description` to `"Open-source, AI-native Circuit Intermediate Representation (IR), simulation/signoff kernel, and pluggable EDA compiler"`.
    - Remove `[project.optional-dependencies].milp` (`highspy>=1.7`). Preserve `yaml`, `vlsir`, `schematic` (`cktir-flow>=0.8.0`), and `dev`.
  - `README.md`:
    - Sync version badge to match `pyproject.toml` (`version-4.3.2` on P3 bump, `version-4.3.1` until P3).
    - Lead Quickstart with `pip install cktir` and `pip install "cktir[schematic]"` alongside the editable contributor setup.
    - Mark `v4.3.1` SerDes PEX/PLL validation as completed and remove the obsolete `"Earlier targets (v2.7 -> v3.0)"` block referencing `cktir[milp]` and the removed core renderer.
  - `CHANGELOG.md`:
    - Backfill accurate entries for `v4.2.0` (PEX interface validation, `read_transient_series`, eye-window coverage, `bench_report/v2`) and `v4.3.0–v4.3.1` (`pex_source_subckt`, PLL lock window, `external_rf` regression gate, `X`-subckt 2-terminal passive preservation & `run_sky130_lf.py`).
  - `tests/test_packaging_and_docs_hygiene.py`:
    - `test_pyproject_version_matches_package_and_readme_badge()`
    - `test_no_unused_optional_dependencies_in_pyproject()` (asserts `milp` is absent and `schematic` points to `cktir-flow>=0.8.0`)
- **Non-Goals & Compatibility Guardrails:**
  - `0` changes to `src/cktir/` (`11,447 / 11,500` LOC and `cli.py = 747 / 750` LOC unchanged).
  - Preserve `cktir.schematic.api.API_VERSION == 2`, all `entry_points`, and zero third-party runtime dependencies.
- **Risk & Mitigation:**
  - **Risk:** Downstream script or doc invokes `pip install "cktir[milp]"`.
  - **Mitigation:** `highspy` has zero imports in `src/cktir/` since `v4.0.0` moved placement/routing to `cktir-flow`; document `cktir[schematic]` as the sole extra pulling `cktir-flow` (which depends on `highspy>=1.7`).
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py tests/test_v32_architecture_guardrails.py
  ```
  - `test_packaging_and_docs_hygiene.py` passes with `0` failures and `0` skips.
  - `grep -rn "highspy" src/ pyproject.toml` returns `0` matches.

### P2 (`v4.3.2` prep): Archive Completed Historical Plans & Enforce Doc Link Integrity
- **Fixes Gap:** `G4`
- **Target Files:**
  - `docs/archive/` (move completed historical plan/roadmap docs via `git mv`)
  - `README.md`
  - `docs/architecture.md`
  - `docs/improvement-plan-template.md`
  - `tests/test_packaging_and_docs_hygiene.py`
- **Concrete Implementation Steps:**
  1. Keep active reference docs at `docs/` root: `architecture.md`, `spec-v0.1.md`, `spec-v0.2.md`, `improvement-plan-template.md`, `assets/`, `releases/`, and the active Phase 1 plan (`pypi-release-and-metadata-hygiene-plan.md`).
  2. Move completed historical plans into `docs/archive/`: `analog-canvas-interop-plan.md`, `external-pdk-corpus-plan.md`, `external-rf-pll-benchmark-plan.md`, `hardening-improvement-plan.md`, `implementation-blueprint.md`, `pex-serdes-verification-plan.md`, `roadmap-v2.4-v3.0.md`, `roadmap-v3.1-v3.3.md`, `sar-adc-12bit-benchmark-plan.md`, `sar12-verification-and-interface-plan.md`, `schematic-rendering-and-plugin-plan.md`, `serdes-pex-and-pll-validation-plan.md`, `serdes-sky130-benchmark-and-metrics-plan.md`, `v4-schematic-handoff-and-core-slimming-plan.md`.
  3. Update all relative markdown links and anchors (`#pex-interface-inventory`, `#independent-top-drawing-probe`, etc.) in `README.md`, `CONTRIBUTING.md`, `docs/architecture.md`, and `docs/improvement-plan-template.md`, and refresh the `Repository Layout` tree in `README.md`.
  4. Add `test_internal_markdown_links_resolve()` in `tests/test_packaging_and_docs_hygiene.py` checking every relative `.md` link in `README.md`, `CONTRIBUTING.md`, and `docs/*.md` (excluding `docs/archive/`).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT move `docs/spec-v0.1.md`, `docs/spec-v0.2.md`, `docs/architecture.md`, `docs/improvement-plan-template.md`, or `docs/assets/*.svg` (referenced by `README.md` SVG gallery and `tests/test_v25_migrate_and_vlsir.py`).
  - Do NOT alter historical plan content beyond preserving git history via `git mv`.
- **Risk & Mitigation:**
  - **Risk:** Broken relative link or anchor in `README.md` or external cross-repo references.
  - **Mitigation:** External links from `cktir-flow` are commit-SHA pinned (unaffected by `main` moves), and `test_internal_markdown_links_resolve()` verifies both file targets and `#heading` anchors locally and in CI.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py
  ```
  - `0` broken relative markdown links across `README.md`, `CONTRIBUTING.md`, and root `docs/*.md`.
  - Root `docs/` contains `<= 6` markdown files (active specs, template, and current plan).

### P3 (`v4.3.2` release): Add PyPI Release Workflow, Publish `cktir==4.3.2` & Configure GitHub Release/Topics
- **Fixes Gap:** `G1`
- **Target Files:**
  - `.github/workflows/publish.yml`
  - `pyproject.toml` (`version = "4.3.2"`)
  - `src/cktir/__init__.py` (`__version__ = "4.3.2"`, `0` net LOC delta)
  - `README.md` (badge `4.3.2`)
  - `CHANGELOG.md` (`[4.3.2]` section)
- **Workflow & Release Contract:**
  - `.github/workflows/publish.yml`:
    - Triggers on `release: types: [published]` and `workflow_dispatch`.
    - `build` job: `python -m build`, `twine check dist/*`, plus an isolated clean-venv wheel smoke test (`pip install dist/*.whl`, `cktir info`, `python -c "import cktir; assert cktir.__version__ == '4.3.2'"`).
    - `pypi-publish` job: `pypa/gh-action-pypi-publish@release/v1` using OIDC Trusted Publishing (`id-token: write`). For the very first PyPI project registration (when no Trusted Publisher is bound yet on `pypi.org`), perform the initial `twine upload` out-of-band with a scoped PyPI API token (never committed to git or logs), then bind GitHub Actions Trusted Publishing on `pypi.org` for all subsequent releases.
  - Repository metadata (applied via GitHub API on release):
    - Create annotated tag `v4.3.2` and GitHub Release `v4.3.2`.
    - Set GitHub topics: `["eda", "analog-ic", "spice", "circuit-ir", "ngspice", "schematic", "mcp", "open-pdk"]`.
- **Non-Goals & Compatibility Guardrails:**
  - Never store PyPI tokens or GitHub PATs in repo files, workflow YAML, commit messages, or PR descriptions.
  - Keep `cktir` pure-stdlib wheel (`py3-none-any.whl`) with `dependencies = []`.
- **Risk & Mitigation:**
  - **Risk:** Publishing `cktir==4.3.2` before `cktir-flow==0.8.2` leaves `pip install "cktir[schematic]"` temporarily unresolvable until `cktir-flow` is published.
  - **Mitigation:** Publish `cktir==4.3.2` first (unblocking `cktir-flow`'s `cktir>=3.8.0` dependency), immediately publish `cktir-flow==0.8.2` per companion plan F2, then run the paired clean-venv install verification below.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  python -m build && twine check dist/*
  # Post-publish verification (after both cktir==4.3.2 and cktir-flow==0.8.2 are live on PyPI):
  python -m venv /tmp/cktir_pypi_smoke && /tmp/cktir_pypi_smoke/bin/pip install "cktir[schematic]==4.3.2"
  /tmp/cktir_pypi_smoke/bin/cktir info
  ```
  - `https://pypi.org/pypi/cktir/json` returns `HTTP 200` with `info.version == "4.3.2"`.
  - Clean-venv `pip install "cktir[schematic]"` succeeds from PyPI with `0` git URLs and `cktir info` lists `flow`.

## 4. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`main@5d044dd`) | Target After Plan (`v4.3.2`) |
|---|---|---|
| `src/cktir/` non-blank/comment LOC | `11,447 / 11,500` (`cli.py = 747 / 750`) | `11,447 / 11,500` (`+0` runtime LOC) |
| `pytest` passing | `278` passed (`0` failed) | `>= 281` passed (`0` failed, `0` skipped in hygiene tests) |
| PyPI `cktir` availability | `HTTP 404` (unpublished) | `HTTP 200` (`cktir==4.3.2` wheel + sdist) |
| Dead extras (`milp` / `highspy`) in `pyproject.toml` | `1` unused extra | `0` |
| Root `docs/*.md` files | `18` mixed active + historical | `<= 6` active docs (historical plans in `docs/archive/`) |
| Broken relative markdown links | Unchecked | `0` (CI-enforced) |
| GitHub tags / topics | `0` tags / `0` topics | `v4.3.2` Release + `8` topics |

## 5. Roadmap Handoff & LOC Budget Check

- **Downstream Unblock:** Completing P1–P3 and companion `cktir-flow` F1–F2 establishes a working public PyPI installation path (`pip install "cktir[schematic]"`), unblocking Phase 2 (`src/cktir/cli/` modularization to relieve the `747 / 750` LOC ceiling and core-vs-plugin boundary cleanup) and Phase 3 (AI-native MCP showcase & community outreach).
- **LOC & Dependency Budget:** Projected `src/cktir/` LOC remains **`11,447 + 0 = 11,447 <= 11,500`**, `cli.py` remains `747 <= 750`, and the zero third-party runtime dependency invariant remains unbroken.
