# Three-Repository README & Entry-Docs Alignment Plan

- **Status:** `Draft` (Plan Gate — pending maintainer approval before implementation)
- **Classification:** Cross-repo `Docs` alignment (Tier 2 / coordinated 3-repo `Docs` PRs; zero runtime or public API changes)
- **Baselines (measured directly on `2026-12-22`):**
  - `why250/cktir`: `main@f66d25c` (`v6.0.0`, `README.md` `245` lines, `dependencies = []`, `cktir.backends = [spice, sky130, rnl]`, `cktir.frontends = [spice]`, `optional-dependencies.schematic = ["cktir-flow>=0.9.0"]`, `optional-dependencies.eda = ["cktir-eda>=0.5.0"]`, `optional-dependencies.vlsir = ["cktir-eda[vlsir]>=0.5.0", "vlsir>=6.0"]`, `MCP_TOOLS = 21` / `CORE_MCP_TOOL_NAMES = 11`, open PRs: none).
  - `why250/cktir-flow`: `main@a8cf7a5` (`v0.28.0`, `README.md` `163` lines, `dependencies = ["cktir>=4.1.0", "numpy>=1.26", "highspy>=1.7"]`, `cktir.schematic_compilers = [flow]`, `96` files / `<= 26,250` raw LOC budget, open PRs: `#131` CI/Pages only — non-conflicting).
  - `why250/cktir-eda`: `main@b1ac612` (`v0.5.0`, `README.md` `62` lines, `dependencies = ["cktir>=5.2.0"]`, `optional-dependencies.schematic = ["cktir-flow>=0.9.0"]`, `optional-dependencies.vlsir = ["vlsir>=6.0"]`, `cktir.backends = [xschem, kicad, ltspice, flow-rnl, flow-canvas]`, `cktir.frontends = [xschem, kicad, ltspice]`, open PRs: none).
- **Objective:** Align `README.md` and top-level entry docs across `why250/cktir`, `why250/cktir-flow`, and `why250/cktir-eda` with the finalized Three-Repository architecture, Ring-1/2/3 boundary freeze (`cktir v6.0.0`, `cktir-flow v0.28.0`, `cktir-eda v0.5.0`), and the Foundational Charter (`I(S) = E (+) M (+) T (+) G_gauge`), eliminating stale backend claims, version drift, and missing entry-point docs.
- **Related Docs:** [`docs/architecture.md`](../architecture.md) · [`docs/papers/gauge-invariant-analog-schematic-textualization.md`](../papers/gauge-invariant-analog-schematic-textualization.md) · [`docs/development-workflow.md`](../development-workflow.md) · [`docs/improvement-plan-template.md`](../improvement-plan-template.md).

---

## 1. Code-Audited Gaps

| ID | Repo | Gap Area | Current Code Evidence (`file:line/symbol`) | Target Standard |
|---|---|---|---|---|
| **G1** | `cktir` | Built-in vs. plugin backends misstated | `README.md:L72,L85,L128` list `kicad, xschem, ltspice` as `Built-in` backends; `L137,L148` run `--backend xschem` and `plugin-check xschem` without noting `cktir[eda]`. Actual `pyproject.toml:L56-59` registers only `spice`, `sky130`, `rnl`. | Clearly separate built-in (`spice`, `sky130`, `rnl`) from `cktir[eda]` plugin backends (`xschem`, `kicad`, `ltspice`, `flow-rnl`, `flow-canvas`); annotate plugin commands in Quickstart. |
| **G2** | `cktir` | Three-repo division buried & first-screen framing inverted | `README.md:L188-194` buries the `Three-Repository Ecosystem` table under `Roadmap Status`, while `L16-50` open with `cktir-eda` SerDes conversion and `cktir-flow` SVG previews without first stating the three-repo boundary. | Move the canonical `Three-Repository Ecosystem` table and four-subspace mapping (`E (+) M (+) T (+) G_gauge`) up front (above or at the start of `Why CktIR?`), and label SerDes / Gallery demos with their owning plugin extras (`cktir[eda]`, `cktir[schematic]`). |
| **G3** | `cktir` | Stale version, tool-count & spec references in `README.md` | `README.md:L87` claims `11 core / 23 full tools` (contradicts `src/cktir/mcp_server.py:MCP_TOOLS` = `21` and `README.md:L169,L198`); `L68,L112` cite `cktir-flow>=0.8.0` vs. `pyproject.toml:L43` (`>=0.9.0`); `L150` cites `cktir-semantics/v0.1` vs. `v0.2`; `L204` says archived plans `v0.1–v5.5` (now through `v6.0.0`); `L220` credits `spec-v0.2.md` with VLSIR (now in `cktir-eda`). | Reconcile every count, version floor, and spec description to `v6.0.0` truth and guard key invariants in `tests/test_packaging_and_docs_hygiene.py`. |
| **G4** | `cktir` | Companion entry docs (`CONTRIBUTING.md`, `docs/architecture.md`, `scripts/build_pages.py`) out of sync | `CONTRIBUTING.md:L17` uses `python -m unittest discover` instead of `ruff`/`pytest`, `L24` points to `docs/spec-v0.1.md`, and omits `docs/development-workflow.md` + Ring-1/2 boundaries. `docs/architecture.md:L114` example still says `cktir>=3.0.0`. `scripts/build_pages.py:L225-240,L293` still says `Three-Layer` (pre-Charter) and omits `VLSIR`/`layout_constraints`/`flow-rnl`/`flow-canvas` on the `cktir-eda` card. | Update `CONTRIBUTING.md`, `docs/architecture.md:L114`, and `scripts/build_pages.py` portal copy to match the four-subspace charter and `v6.0.0` / `v0.5.0` boundaries. |
| **G5** | `cktir-flow` | Missing shared Three-Repo table & Charter link; stale host/benchmark versions | `cktir-flow/README.md` omits the canonical Three-Repository table and Foundational Charter link; `L45,L47` (`Host Compatibility Policy`) list `4.x, 5.x` and `5.3.0` (omitting `6.x` / `6.0.0`); `L139` still heads `Benchmarks & Golden Calibration (v0.23.0)` and omits the `20`-module real-world semantics closed loop (`12` SKY130 SerDes + `8` SG13G2 FPLL) and Ring-3 exporter migration (`flow-rnl`/`flow-canvas`/`eda_source_v3` → `cktir-eda`). | Add the canonical Three-Repo table + Charter link; update `Host Compatibility Policy` to cover `6.x` while keeping `cktir>=4.1.0` & `API_VERSION` intact; refresh benchmark & Ring-3 boundary section to `v0.28.0`. |
| **G6** | `cktir-eda` | `README.md` stuck at `v0.3.0`, missing `v0.5.0` backends & Ring-3 modules | `cktir-eda/README.md:L5,L36,L54-62` omits `flow-rnl` (`FlowRnlBackend`), `flow-canvas` (`FlowCanvasJsonBackend`), `eda_source_v3`, `interop_vlsir` (`cktir-eda[vlsir]`), and `layout_constraints` (all present in `cktir-eda/pyproject.toml:L40-53` and `src/cktir_eda/`), still labels the matrix `v0.3.0`, and stops `Roadmap` at `v0.3.0`. | Rewrite `cktir-eda/README.md` to `v0.5.0` scope with the canonical Three-Repo table, Charter link, all `5` registered `cktir.backends` (`xschem`, `kicad`, `ltspice`, `flow-rnl`, `flow-canvas`), `3` `cktir.frontends`, `vlsir` + `layout_constraints` coverage, and `v0.5.0` milestones. |
| **G7** | `cktir-eda` | No automated README/entry-point hygiene test | `cktir-eda/tests/` has no `test_docs_hygiene.py`, allowing `pyproject.toml` entry points (`flow-rnl`, `flow-canvas`) and version (`0.5.0`) to drift from `README.md` undetected. | Add lightweight `cktir-eda/tests/test_docs_hygiene.py` validating `pyproject.toml` entry points, version mention, and relative links in `README.md`. |

---

## 2. Canonical Shared Ecosystem Positioning Contract

All three `README.md` files MUST include the same concise **Three-Repository Ecosystem** table (with the current repo row bolded) and link to the Foundational Charter paper ([`gauge-invariant-analog-schematic-textualization.md`](https://github.com/why250/cktir/blob/main/docs/papers/gauge-invariant-analog-schematic-textualization.md)):

| Repository | Subspace / Role | Core Responsibility | Install |
|---|---|---|---|
| **[`why250/cktir`](https://github.com/why250/cktir)** | $\mathcal{E} \oplus \mathcal{M}$ · Language Kernel & Contracts | Coordinate-free Circuit IR (`cktir/v0.2`), zero-hash `semantics` & `G_sig` verification, `1-WL SVS`, `ngspice`/`Xyce` `@spec` signoff kernel, MCP server (`11` core / `21` full), and `API_VERSION = 2` plugin protocols (zero runtime deps; built-in `spice`, `sky130`, `rnl`) | `pip install cktir` |
| **[`why250/cktir-flow`](https://github.com/why250/cktir-flow)** | $\mathcal{T} \to \mathcal{G}_{\text{gauge}}$ · Schematic Compiler | Deterministic analog/mixed-signal schematic placement (`P1–P7` + MILP), negotiated orthogonal routing, zero-trust Layer D auditing, `ModuleGeometryPlan` handoff, and interactive Web Viewer | `pip install "cktir[schematic]"` |
| **[`why250/cktir-eda`](https://github.com/why250/cktir-eda)** | Ring-3 · Native EDA & Interchange Bridges | Bidirectional `Xschem`, `KiCad`, and `LTspice` frontends/backends, `VLSIR` & physical `layout_constraints`, plus `flow-rnl` / `flow-canvas` / `eda_source_v3` geometry exporters | `pip install "cktir[eda]"` |

---

## 3. Execution Matrix (Dependencies, Risk & Budget)

All three implementation PRs are independent (`Docs` path) and can execute in parallel once this Plan PR is approved.

| PR | Repository | Fixes | Depends On | Parallelizable With | Est. Diff | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-1** | `why250/cktir` | G1, G2, G3, G4 | Plan approval | PR-2, PR-3 | `~180` lines (`docs` + hygiene test) | Low | `0s` extra (fast `Docs`/L1 gate) |
| **PR-2** | `why250/cktir-flow` | G5 | Plan approval | PR-1, PR-3 | `~90` lines (`README.md` only) | Low | `0s` extra (doc-only fast gate) |
| **PR-3** | `why250/cktir-eda` | G6, G7 | Plan approval | PR-1, PR-2 | `~150` lines (`README.md` + `tests/test_docs_hygiene.py`) | Low | `< 1s` (`pytest` unit test) |

---

## 4. Sequenced PR Specifications

### PR-1 (`why250/cktir`): Align `README.md`, `CONTRIBUTING.md`, `docs/architecture.md`, and Pages Portal with `v6.0.0` Three-Repo Boundary
- **Fixes Gaps:** `G1`, `G2`, `G3`, `G4`
- **Target Files:**
  - `README.md`
  - `CONTRIBUTING.md`
  - `docs/architecture.md`
  - `scripts/build_pages.py`
  - `tests/test_packaging_and_docs_hygiene.py`
- **Concrete Implementation Steps:**
  1. In `README.md`:
     - Place the canonical **Three-Repository Ecosystem** table (Section 2) right after the top header/charter callouts (or at the top of `Why CktIR?`) and remove the duplicate table from `Roadmap Status`.
     - Update the ASCII architecture diagram (`L64-74`) and Quickstart (`L108-158`) so built-in backends list only `spice, sky130, rnl`, while `xschem, kicad, ltspice, flow-rnl, flow-canvas` are explicitly labeled as `cktir[eda]` plugins (and `cktir materialize --backend xschem` / `cktir plugin-check xschem` carry `# requires cktir[eda]`).
     - Label the SerDes 12/12 section (`cktir[eda]`) and Auto-Compiled Schematic Gallery (`cktir[schematic]`) clearly as ecosystem showcases powered by the corresponding plugins.
     - Fix drifted facts: `11 core / 21 full tools` (`L87`), `cktir-flow>=0.9.0` (`L68,L112`), `cktir-semantics/v0.2` (`L150`), archived plans `v0.1–v6.0.0` (`L204`), and `spec-v0.2.md` description without VLSIR (`L220`).
  2. In `CONTRIBUTING.md`:
     - Replace `python -m unittest discover -s tests -v` with `ruff check src tests` and `PYTHONPATH=src pytest -q`.
     - Replace `docs/spec-v0.1.md` with `docs/spec-v0.2.md`.
     - Add a pointer to `docs/development-workflow.md` and summarize the Three-Repo boundary (`cktir` = Ring-1/2 zero-dep core; `cktir-flow` = schematic compiler; `cktir-eda` = external EDA/VLSIR/interchange bridges).
  3. In `docs/architecture.md`:
     - Update the `cktir-flow` packaging snippet (`L114`) from `cktir>=3.0.0` to `cktir>=4.1.0` (matching `cktir-flow/pyproject.toml`).
  4. In `scripts/build_pages.py`:
     - Update the architecture section (`L225-240`) to reflect the four-subspace decomposition (`E (+) M (+) T (+) G_gauge`) with a direct link to the Foundational Charter paper.
     - Update the `why250/cktir-eda` ecosystem card (`L293`) to include `VLSIR`, `layout_constraints`, and `flow-rnl` / `flow-canvas`.
  5. In `tests/test_packaging_and_docs_hygiene.py`:
     - Add assertions verifying `README.md` does not claim `kicad`/`xschem`/`ltspice` as `Built-in:` backends and that the MCP tool counts in `README.md` match `len(CORE_MCP_TOOL_NAMES)` and `len(MCP_TOOLS)`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT modify any `src/cktir/**/*.py` runtime code, `schemas/**`, or `pyproject.toml`.
  - Keep root `docs/*.md` count `<= 6` (enforced by `test_internal_markdown_links_resolve`).
  - Preserve `"mcpServers"`, `"command": "cktir"`, and `examples/mcp_5t_ota_walkthrough/README.md` in `README.md` (enforced by `test_readme_includes_mcp_quickstart_and_walkthrough_link`).
  - Do NOT change `docs/development-workflow.md` status header unless the maintainer explicitly approves removing the `Draft` label in the PR review.
- **Risk & Mitigation:**
  - **Risk:** Moving sections or renaming headings breaks internal `#anchor` links checked by CI.
  - **Mitigation:** Run `PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py` and `python scripts/build_pages.py --out /tmp/cktir_pages_smoke` before pushing.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests scripts/build_pages.py
  PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py
  python scripts/build_pages.py --out /tmp/cktir_pages_smoke
  ```
  - `0` broken Markdown links/anchors; `0` `ruff` errors; all hygiene assertions pass; `src/cktir/` LOC delta `== 0`.

---

### PR-2 (`why250/cktir-flow`): Align `README.md` with Three-Repo Ecosystem, Charter & `v0.28.0` Reality
- **Fixes Gap:** `G5`
- **Target Files:**
  - `README.md`
- **Concrete Implementation Steps:**
  1. Add the canonical **Three-Repository Ecosystem** table (Section 2, bolding `why250/cktir-flow`) and a brief callout linking to the Foundational Charter paper in `why250/cktir`.
  2. In `## Host Compatibility Policy` (`L43-48`):
     - Update supported API v2 host versions to `4.x`, `5.x`, `6.x` and update the verified released host pair reference to `6.0.0` (while keeping `## Host Compatibility Policy`, `cktir>=4.1.0`, and `API_VERSION` intact for `tests/test_packaging_hygiene.py:test_host_compatibility_policy_matches_pyproject`).
  3. Add a concise **Scope & Ring-3 Boundary** note clarifying that `cktir-flow` focuses strictly on deterministic layout/routing (`ModuleGeometryPlan` + audited SVG/HTML), while `flow-rnl`, `flow-canvas`, and `eda_source_v3` now live in `why250/cktir-eda` (`>=0.5.0`) with lazy forwarding shims in `cktir-flow`.
  4. Update `## Benchmarks & Golden Calibration` (`L139-147`) from `v0.23.0` to `v0.28.0` and add a row for the `20`-module real-world semantics closed loop (`12` SKY130 SerDes 5G + `8` SG13G2 FPLL driven by SSOT `cktir.semantics` overlays).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT modify `pyproject.toml`, `src/cktir_flow/**`, or any `MAX_SRC_RAW_LOC` / `ALLOWED_*` guardrails.
  - Keep `## Host Compatibility Policy`, `cktir>=4.1.0`, and `API_VERSION` present in `README.md`.
- **Risk & Mitigation:**
  - **Risk:** Accidentally breaking `test_host_compatibility_policy_matches_pyproject` or relative doc links in `test_readme_links_and_status_hygiene`.
  - **Mitigation:** Run `pytest -q tests/test_packaging_hygiene.py` locally before pushing.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_packaging_hygiene.py
  ```
  - `test_readme_links_and_status_hygiene` and `test_host_compatibility_policy_matches_pyproject` pass with `0` failures; `src/cktir_flow/` raw LOC delta `== 0`.

---

### PR-3 (`why250/cktir-eda`): Upgrade `README.md` to `v0.5.0` Three-Repo Scope & Add Docs Hygiene Gate
- **Fixes Gaps:** `G6`, `G7`
- **Target Files:**
  - `README.md`
  - `tests/test_docs_hygiene.py` *(new)*
- **Concrete Implementation Steps:**
  1. In `README.md`:
     - Update the opening summary to cover all `v0.5.0` responsibilities: bidirectional `Xschem` / `KiCad` / `LTspice` frontends & backends, `flow-rnl` / `flow-canvas` / `eda_source_v3` geometry exporters, and `VLSIR` + physical `layout_constraints`.
     - Add the canonical **Three-Repository Ecosystem** table (Section 2, bolding `why250/cktir-eda`) and link to the Foundational Charter paper (noting `cktir-eda`'s role in Pipeline A `.sch` interoperability and Ring-3 externalization).
     - Update `## Installation` to show `pip install "cktir[eda]"`, `pip install "cktir[eda,schematic]"`, and `pip install "cktir[vlsir]"` / `pip install "cktir-eda[vlsir]"`.
     - Update `## Registered Entry Points` → `### cktir.backends` to list all `5` registered backends from `pyproject.toml:L48-53`: `xschem`, `kicad`, `ltspice`, `flow-rnl` (`FlowRnlBackend`), and `flow-canvas` (`FlowCanvasJsonBackend`), plus a short **Python Modules** subsection for `cktir_eda.interop_vlsir`, `cktir_eda.layout_constraints`, and `cktir_eda.backend_eda_source_v3`.
     - Update the `4×4 Compatibility Matrix` heading from `v0.3.0` to `v0.5.0` and refresh `## Roadmap` to include `v0.4.0`–`v0.5.0` milestones (Ring-3 extraction from `cktir` & `cktir-flow`, `VLSIR` & `layout_constraints`, `flow-rnl`/`flow-canvas`, and the Auto vs. Semantics SKY130 SerDes + SG13G2 FPLL showcase).
  2. Add `tests/test_docs_hygiene.py`:
     - Assert every entry point declared in `pyproject.toml` under `cktir.frontends` and `cktir.backends` is documented in `README.md`.
     - Assert every relative Markdown link in `README.md` resolves to an existing file in the repo.
     - Assert `pyproject.toml`'s `project.version` matches `cktir_eda.__version__` (if exposed) and appears in `CHANGELOG.md`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT modify `src/cktir_eda/**` runtime behavior or `pyproject.toml` dependency bounds.
  - Keep all existing `XschemBackend.materialize()` and `4×4` matrix documentation intact.
- **Risk & Mitigation:**
  - **Risk:** Adding a test file triggers the full pytest matrix instead of doc-only skip in `cktir-eda`'s CI.
  - **Mitigation:** `cktir-eda`'s fast `uv` + `pytest -n auto` CI (`#23`) runs in seconds, and verifying `test_docs_hygiene.py` in CI prevents future `README.md` ↔ `pyproject.toml` drift.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_docs_hygiene.py
  ```
  - All `5` `cktir.backends` and `3` `cktir.frontends` verified present in `README.md`; `0` broken relative links; `0` `ruff` errors.

---

## 5. Quantitative Acceptance Dashboard

| Metric | Current Baseline (`2026-12-22`) | Target After PR-1..PR-3 |
|---|---|---|
| Repos displaying the canonical Three-Repo Ecosystem table + Charter link in `README.md` | `0 / 3` (only buried in `cktir` L188, absent in `cktir-flow` & `cktir-eda`) | **`3 / 3`** |
| Stale built-in backend / MCP count / version claims in `cktir/README.md` | `7` drifted statements (`G1`, `G3`) | **`0`** (guarded by pytest) |
| `cktir-eda/README.md` documented vs. registered `cktir.backends` | `3 / 5` (`flow-rnl`, `flow-canvas` missing) | **`5 / 5`** (guarded by pytest) |
| `cktir-flow/README.md` Host Compatibility Policy & benchmark freshness | `5.3.0` / `v0.23.0` | **`6.0.0` (`6.x`) / `v0.28.0`** |
| Runtime `src/` LOC delta across all 3 repos | `0` | **`0`** (strictly docs & hygiene tests) |

## 6. Roadmap Handoff & LOC Budget Check

- **Unblocks:** Clean public onboarding for the upcoming `analog-schematic-host-contracts-plan.md` milestone (`S1–S4`) and companion `cktir-flow` / `cktir-eda` milestones without confusing contributors or AI agents about which repo owns IR, layout, or EDA bridges.
- **LOC Budget:** `0` non-blank LOC added to `src/cktir/` (`Ring-1 = 8,229 / 9,240`, `Ring-2 = 2,230 / 2,260`), `0` raw LOC added to `src/cktir_flow/` (`<= 26,250`), and `0` runtime dependencies added in any repository.
