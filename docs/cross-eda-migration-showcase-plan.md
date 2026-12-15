# Cross-EDA One-Click Migration Showcase & Live Pages Demo Plan (`v5.3.0 -> v5.4.0`)

> **Baseline:** `why250/cktir` `main@5723ec4` (`v5.3.0`, `51` Python files, `10,913 / 11,500` LOC, max `sim.py` `537 / 600` LOC), `why250/cktir-eda` `main@d8c8259` (`v0.3.0`, `12` files, `2,164` LOC, `47 passed`, 16/16 4×4 matrix), `why250/cktir-flow` `main@0f839bb` (`v0.10.0`, `45` files, `8,779` LOC, `83 passed`, live Pages demo at `https://why250.github.io/cktir-flow/` with `3` single-circuit cards).
> **Objective:** Turn the completed three-repo bidirectional EDA stack into a high-impact, community-facing showcase: (1) upgrade `interop_matrix.py` to prefer native `FrontendPlugin` re-import (`S1`), (2) ship a runnable **Cross-EDA One-Click Migration Showcase** (`Xschem <-> CktIR <-> KiCad <-> LTspice` with `1-WL SVS` + live `ngspice` DC/AC waveform overlay, `S1`) and a **`sky130_serdes_5g` One-Click Xschem Materialization** showcase (`S2`), and (3) upgrade the live GitHub Pages Demo in `cktir-flow` to display interactive before/after topology & waveform comparison (`S3`).
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`examples/mcp_5t_ota_walkthrough/README.md`](../examples/mcp_5t_ota_walkthrough/README.md) · [`docs/archive/universal-circuit-language-plan.md`](archive/universal-circuit-language-plan.md) · [`why250/cktir-eda:docs/bidirectional-frontends-and-4x4-matrix-plan.md`](https://github.com/why250/cktir-eda/blob/main/docs/bidirectional-frontends-and-4x4-matrix-plan.md).

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | `interop_matrix.py` still re-imports companion `.spice` instead of native EDA schematics | `src/cktir/interop_matrix.py:evaluate_interop_pair` (`L111–119`) calls `import_spice_file(sp_f, ...)` directly even when `cktir-eda v0.3.0` registers native `xschem`/`kicad`/`ltspice` frontends via `cktir.frontends`. | Prefer `get_frontend(backend_name)` on the native schematic artifact (`.sch` / `.kicad_sch` / `.asc`) when installed, falling back to `.spice` only when the frontend plugin is absent; record `reimport_source` cleanly in `details`. |
| **G2** | No runnable, visual "Cross-EDA Migration" showcase for newcomers | `examples/` has `mcp_5t_ota_walkthrough/` (MCP AI sizing demo) and starter `.ckt.json` files, but no runnable end-to-end showcase proving `Xschem -> CktIR -> KiCad -> CktIR -> LTspice -> CktIR` with before/after DC/AC waveform parity. | Add `examples/cross_eda_migration_showcase/` (`run_showcase.py`, `README.md`, committed pure-stdlib AC Bode + DC parity SVG & 4×4 matrix table) runnable in `< 15s` with `python examples/cross_eda_migration_showcase/run_showcase.py`. |
| **G3** | No one-command `sky130_serdes_5g` Xschem project materialization demo | `benchmarks/external_rf/regression-baseline.json` tracks `12` `sky130_serdes_5g` blocks (`K`/`S`/`B` + PDK devices), and `cktir-eda v0.2.0+` supports full Xschem materialization, but there is no self-contained one-command script demonstrating `serdes_sky130 -> Xschem` (`xschemrc` + `.sym` + `.sch` + SVS). | Add `examples/cross_eda_migration_showcase/materialize_serdes_xschem.py` with an offline-safe representative SerDes T-Coil/CTLE/ESD fixture (plus `--serdes-repo <path>` for full `why250/serdes_sky130`), emitting a drillable Xschem project and `serdes_xschem_manifest.json`. |
| **G4** | Live GitHub Pages demo only shows 3 single-circuit renders, not bidirectional EDA migration | `cktir-flow/demo/index.html` (`L52–188`) embeds `strongarm_comp.html`, `rrio_opamp.html`, and `sar_adc_top.html`, with no cross-EDA migration card, 4×4 compatibility strip, or before/after waveform parity panel. | Add a 4th showcase card + comparison view (`demo/cross_eda_migration.html`) in `why250/cktir-flow/demo/` showing interactive before/after schematic + DC/AC Bode parity SVG + 4×4 matrix badge strip, and link it prominently from `cktir/README.md`. |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Repo | Version | Fixes | Depends On | Parallelizable With | Est. Core LOC | Example/Demo LOC | Risk | CI Impact |
|---|---|---|---|---|---|---:|---:|---|---|
| **S1** | `why250/cktir` | `v5.4.0` prep | G1, G2 | `cktir-eda>=0.3.0` (optional) | S3 prep | `+25` | `+220` | Low | `< 5s` |
| **S2** | `why250/cktir` | `v5.4.0` | G3 | S1 | S3 | `+0` | `+140` | Low | `< 3s` |
| **S3** | `why250/cktir-flow` | `v0.10.1` | G4 | S1 assets | S2 | `+0` | `+180` | Low | `< 2s` |

## 3. Sequenced PR Specifications

### S1 (`why250/cktir`, `v5.4.0` prep): Native Frontend Matrix Re-Import & Cross-EDA Migration Showcase
- **Fixes Gap:** `G1`, `G2`
- **Target Files:**
  - `src/cktir/interop_matrix.py` (`+25` LOC; keep file `<= 220` LOC)
  - `examples/cross_eda_migration_showcase/run_showcase.py` (new, pure stdlib + `cktir` + optional `cktir-eda`/`cktir-flow`)
  - `examples/cross_eda_migration_showcase/README.md` (new, walkthrough with embedded SVGs + 4×4 matrix)
  - `examples/cross_eda_migration_showcase/assets/migration_bode_parity.svg` (new, pure-stdlib overlaid before/after AC Bode & DC OP delta SVG)
  - `tests/test_cross_eda_showcase.py` (new)
- **Interface & Behavior Contracts:**
  - In `src/cktir/interop_matrix.py:evaluate_interop_pair`:
    - When `backend_name` has a registered `FrontendPlugin` in `cktir.frontend.list_frontends()` and a matching native schematic artifact exists in `written` (`.sch`, `.kicad_sch`, `.asc`), invoke `fe.import_project(native_artifact, pair_dir / "reimp_native")` to produce `reimported` for `1-WL SVS` (`L1`) and `ngspice` DC parity (`L2`).
    - When no native frontend is installed (zero-dependency core mode), fall back seamlessly to the existing `.spice` / KiCad `.net` path without breaking any existing tests.
  - `examples/cross_eda_migration_showcase/run_showcase.py`:
    - Runs the full multi-hop migration chain starting from `examples/tb_diff_ac.ckt.json` (plus standalone `examples/diff_stage.ckt.json`):
      `CktIR -> Xschem (.sch) -> CktIR -> KiCad (.kicad_sch) -> CktIR -> LTspice (.asc) -> CktIR -> SPICE`
    - Verifies `1-WL SVS` (`equivalent=True`) at every hop, preserves custom `extensions` metadata, runs `ngspice` DC OP & AC Bode before and after the full 3-EDA loop (`max |ΔV_DC| < 1%`, `max |ΔGain_dB| < 0.1 dB`), and renders `assets/migration_bode_parity.svg` directly in pure Python stdlib.
    - Prints a concise JSON + Markdown summary report and exits `0` (gracefully skipping EDA hops with a clear install hint if `cktir-eda` is not installed).
- **Non-Goals & Compatibility Guardrails:**
  - Keep `src/cktir/` strictly zero third-party runtime dependencies (`<= 11,500` LOC total, `<= 600` LOC/module).
  - Do NOT add binary PNG/GIF blobs > 100 KB; use crisp, deterministic vector SVGs.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests examples/cross_eda_migration_showcase
  PYTHONPATH=src pytest -q tests/test_cross_eda_showcase.py tests/test_interop_dc.py tests/test_interop_evidence.py
  PYTHONPATH=src:../cktir-eda/src python3 examples/cross_eda_migration_showcase/run_showcase.py
  ```
  - All 3 hops (`Xschem`, `KiCad`, `LTspice`) pass `1-WL SVS` (`L1`) and live `ngspice` DC/AC parity (`L2`, `< 1%`), and `assets/migration_bode_parity.svg` renders cleanly in GitHub Markdown.

### S2 (`why250/cktir`, `v5.4.0` release): `sky130_serdes_5g` One-Click Xschem Materialization Showcase
- **Fixes Gap:** `G3`
- **Target Files:**
  - `examples/cross_eda_migration_showcase/materialize_serdes_xschem.py` (new)
  - `examples/cross_eda_migration_showcase/fixtures/serdes_tcoil_ctle_slice.ckt.json` (new, compact SKY130 SerDes slice exercising `K` mutual inductor, `S` voltage switch, `sky130_fd_pr` MOS/passives, and hierarchical subcircuit instantiation)
  - `examples/cross_eda_migration_showcase/README.md` (add `sky130_serdes_5g` section + manifest output)
  - `README.md`, `CHANGELOG.md`, `pyproject.toml`, `src/cktir/__init__.py` (link showcase in top Hero/Quickstart; bump `v5.4.0`)
- **Behavior Contracts:**
  - Default offline run (`python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py -o /tmp/serdes_xschem`) materializes the bundled SKY130 SerDes slice via `cktir-eda` `XschemBackend` (`--layout-compiler auto`), emitting `<top>.sch`, `<sub.sch>`, `<sub.sym>`, `cktir_mutual.sym`, `cktir_vswitch.sym`, `xschemrc`, and `serdes_xschem_manifest.json`, then runs `verify_xschem_extraction()` (`1-WL SVS` `equivalent=True`, plus native `xschem -n` when `xschem` is on `PATH`).
  - Optional `--serdes-repo <path>` flag runs the exact same pipeline across all `12` `sky130_serdes_5g` tasks from `why250/serdes_sky130`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests examples/cross_eda_migration_showcase
  PYTHONPATH=src:../cktir-eda/src python3 examples/cross_eda_migration_showcase/materialize_serdes_xschem.py -o /tmp/serdes_xschem
  PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py tests/test_v32_architecture_guardrails.py
  ```
  - Emitted Xschem project contains `xschemrc`, submodule `.sym` files, and `K`/`S` stubs, and passes `verify_xschem_extraction()` with `equivalent=True`.

### S3 (`why250/cktir-flow`, `v0.10.1`): Live GitHub Pages Demo Upgrade (Cross-EDA Migration & Waveform Comparison)
- **Fixes Gap:** `G4`
- **Target Files:**
  - `demo/cross_eda_migration.html` (new, self-contained interactive comparison page combining the `cktir-flow render --html` compiled schematic of the migrated `DIFF_STAGE` / `TB_DIFF_AC` with the overlaid before/after DC & AC Bode parity SVG and the verified 4×4 Compatibility Matrix)
  - `demo/index.html` (add a 4th card `"Cross-EDA Migration (Xschem ↔ KiCad ↔ LTspice)"` with `16/16 SVS · <0.1% DC` badge and 1-click CLI copy bar)
  - `tests/test_static_html_export.py` (verify `demo/index.html` references all 4 existing HTML demo files)
- **Non-Goals & Compatibility Guardrails:**
  - Keep `demo/` 100% static offline HTML/SVG (zero external CDN requests, zero runtime server).
  - Existing 3 zero-defect interactive schematic demos (`STRONGARM_COMP`, `RRIO_OPAMP`, `SAR_ADC_8B_TOP`) stay unchanged and functional.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=../cktir/src:src pytest -q tests/test_static_html_export.py
  ```
  - Opening `https://why250.github.io/cktir-flow/` shows all 4 cards, including the interactive Cross-EDA Migration topology + before/after waveform parity view (`HTTP 200`, `0` broken links).

## 4. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`v5.3.0`) | Target After Plan (`v5.4.0` + Pages) |
|---|---|---|
| `interop_matrix.py` native frontend re-import | `.spice` fallback only | Native `.sch`/`.kicad_sch`/`.asc` when `cktir-eda` installed |
| Multi-hop `Xschem → KiCad → LTspice` migration showcase | None | Runnable script + `1-WL SVS` pass + `< 1%` DC/AC Bode SVG |
| `sky130_serdes_5g` Xschem one-command materialization | Internal tests only | Runnable CLI script + `xschemrc`/`.sym`/`K`/`S` manifest |
| Live GitHub Pages Demo showcase cards | `3` single-circuit cards | **`4` cards** (adding Cross-EDA Migration & waveform parity) |
| `src/cktir/` non-blank/comment LOC | `10,913 / 11,500` (max `537/600`) | `<= 10,960 / 11,500` (max `<= 600`, `0` third-party deps) |
