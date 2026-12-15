# `sky130_serdes_5g` (12/12) SPICE-to-Xschem Showcase & Community Launch Plan (`v5.4.1 -> v5.5.0`)

> **Baseline:** `why250/cktir` `main@2180132` (`v5.4.1`, `10,913 / 11,500` LOC, max `sim.py` `537/600`) + pending `12/12` Xschem PRs [`why250/cktir-eda#6`](https://github.com/why250/cktir-eda/pull/6) and [`why250/cktir#113`](https://github.com/why250/cktir/pull/113); `why250/cktir-flow` `v0.10.2` live 4-card GitHub Pages demo (`https://why250.github.io/cktir-flow/`). Live verification on real `why250/serdes_sky130` passes **`12 / 12`** blocks (`1,993` flattened devices, `114` `.sch` + `104` `.sym` files, up to `32`-module `ldo_hv18` and `962`-device `28`-module `pi_v4_5g`, `0` SVS mismatches).
> **Objective:** Turn the verified `12/12` `serdes_sky130` `SPICE -> CktIR -> Xschem (.sch/.sym/xschemrc)` milestone into a zero-friction, high-impact public showcase across 4 layers: (1) reproducible `12/12` scoreboard + `--zip` Xschem bundle packager & Hero GIF slot (`L1`), (2) dedicated zero-install GitHub Pages showcase page (`L2`), (3) bidirectional cross-link in `why250/serdes_sky130` (`L3`), and (4) aligned three-repo PyPI/Release publication + Show HN / `r/chipdesign` / Zhihu launch kit (`L4`).
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/archive/serdes-sky130-cross-eda-migration-plan.md`](archive/serdes-sky130-cross-eda-migration-plan.md) · [`examples/cross_eda_migration_showcase/README.md`](../examples/cross_eda_migration_showcase/README.md).

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | No turnkey `serdes_sky130_xschem.zip` packager or `12/12` scoreboard in `cktir` docs | `examples/cross_eda_migration_showcase/materialize_serdes_xschem.py` (with `#113`) emits `12` directories + `serdes_xschem_manifest.json`, but has no `--zip` archive generator for one-click download and neither `README.md` nor `examples/cross_eda_migration_showcase/README.md` embeds the `12/12` (`1,993`-device) table or Xschem GUI drill-down GIF slot. | Add `--zip <path>` (pure stdlib `zipfile`, deterministic timestamps) to `materialize_serdes_xschem.py`, auto-generate the Markdown `12/12` scoreboard, and embed the scoreboard + before/after Xschem drill-down visual in `README.md` and `examples/cross_eda_migration_showcase/README.md`. |
| **G2** | Live GitHub Pages demo does not showcase the `12/12` real `serdes_sky130` Xschem conversion | `cktir-flow:demo/index.html` shows 4 cards (3 single-circuit renders + 1 `SERDES_TCOIL_CTLE_TOP` 4-EDA card), without the `12/12` real `serdes_sky130` scoreboard, multi-block browser-zoomable Xschem preview, or `serdes_sky130_xschem.zip` download CTA. | Add `demo/serdes_xschem_12x12.html` and a featured card in `cktir-flow:demo/index.html` displaying the `12/12` scoreboard (`1,993` devices, `114` `.sch`, `104` `.sym`), interactive zero-defect schematic previews (`tcoil_5g`, `ctle_5g`, `pfd_5g`), and 1-click `.zip` download link. |
| **G3** | No cross-link from `why250/serdes_sky130` back to `cktir[eda]` Xschem generation | `why250/serdes_sky130` hosts the real 5 Gb/s SPICE netlists without linking to the 1-command Xschem schematic generator or downloadable Xschem bundle. | Add an `"Auto-Generated Xschem Schematics (12/12 SVS Verified)"` section to `why250/serdes_sky130:README.md` with the 3-line CLI quickstart, live Pages link, and Release `.zip` link. |
| **G4** | PyPI `cktir` / `cktir-eda` lag behind GitHub Releases & no ready-to-publish launch kit | Live PyPI hosts `cktir==5.0.0` and `cktir-eda==0.1.0` (while `main` is `v5.4.1` / `v0.4.0`), so newcomers running `pip install "cktir[eda]"` do not receive `cktir.frontends` or `12/12` Xschem materialization. | Synchronize three-repo GitHub Releases + PyPI (`cktir`, `cktir-eda`, `cktir-flow`), attach `serdes_sky130_xschem.zip` to the GitHub Release, and publish vetted Show HN / `r/chipdesign` / Zhihu launch posts. |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR / Step | Repo | Fixes | Depends On | Parallelizable With | Est. Src LOC | Example/Demo LOC | Risk | CI Impact |
|---|---|---|---|---|---:|---:|---|---|
| **L1** | `why250/cktir` | G1 | `#113`, `cktir-eda#6` | L3 | `+0` | `+85` | Low | `< 2s` |
| **L2** | `why250/cktir-flow` | G2 | L1 | L3 | `+0` | `+160` | Low | `< 2s` |
| **L3** | `why250/serdes_sky130` | G3 | L1 | L2 | `+0` | `+35` (README) | Low | `0s` |
| **L4** | Three-Repo Release | G4 | L1, L2, L3 | None | `+0` | `+0` | Low | Release CI |

## 3. Sequenced PR Specifications

### L1 (`why250/cktir`): Deterministic `--zip` Packager, `12/12` Scoreboard & Hero Visual Slot
- **Fixes Gap:** `G1`
- **Target Files:**
  - `examples/cross_eda_migration_showcase/materialize_serdes_xschem.py` (add `--zip <out.zip>` pure-stdlib deterministic `zipfile` packager + `--markdown-table <out.md>` scoreboard generator)
  - `examples/cross_eda_migration_showcase/README.md` (add full `12/12` verified `why250/serdes_sky130` table highlighting `pi_v4_5g` `28` mods / `962` devs, `ldo_hv18` `32` mods / `210` devs, `lc_vco_5g` `11` mods / `192` devs, `tcoil_5g` `K` stub)
  - `README.md` (add concise `"SPICE Netlist -> Drillable Xschem Project (12/12 SKY130 SerDes)"` Hero callout + slot for 15s Xschem GUI drill-down GIF `docs/assets/serdes_xschem_drilldown.gif`)
  - `tests/test_cross_eda_showcase.py` (verify `--zip` produces a valid archive containing `xschemrc`, `.sch`, `.sym`, and `serdes_xschem_manifest.json`)
- **Non-Goals & Compatibility Guardrails:**
  - `0` LOC added to `src/cktir/` (stays `10,913 / 11,500` LOC, `0` third-party runtime deps).
  - Do NOT commit multi-megabyte `.zip` binaries into Git history; generate `serdes_sky130_xschem.zip` via `--zip` and attach it as a GitHub Release asset in `L4`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests examples/cross_eda_migration_showcase
  PYTHONPATH=src:../cktir-eda/src pytest -q tests/test_cross_eda_showcase.py tests/test_packaging_and_docs_hygiene.py
  PYTHONPATH=src:../cktir-eda/src python3 examples/cross_eda_migration_showcase/materialize_serdes_xschem.py --serdes-repo /path/to/serdes_sky130 -o /tmp/serdes_out --zip /tmp/serdes_sky130_xschem.zip
  ```
  - `/tmp/serdes_sky130_xschem.zip` contains all `12` Xschem project folders (`114` `.sch`, `104` `.sym`, `12` `xschemrc`) and `serdes_xschem_manifest.json` with `"status": "passed"`.

### L2 (`why250/cktir-flow`): Zero-Install GitHub Pages `SKY130 SerDes 5G (12/12) -> Xschem` Page
- **Fixes Gap:** `G2`
- **Target Files:**
  - `demo/serdes_xschem_12x12.html` (new, 100% offline static HTML page combining the verified `12/12` `serdes_sky130` scoreboard, interactive zoom/search schematic previews of `tcoil_5g` / `ctle_5g` / `pfd_5g`, 3-line CLI copy box, and 1-click `serdes_sky130_xschem.zip` Release download button)
  - `demo/index.html` (add featured card linking `serdes_xschem_12x12.html` with `12/12 SVS · 1,993 Devices · 32-Level Hierarchy` badge)
  - `tests/test_static_html_export.py` (assert `serdes_xschem_12x12.html` exists, has zero external CDN links, and is linked from `demo/index.html`)
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=../cktir/src:src pytest -q tests/test_static_html_export.py
  ```
  - `https://why250.github.io/cktir-flow/serdes_xschem_12x12.html` returns `HTTP 200` with zero external requests and interactive pan/zoom/net-search.

### L3 (`why250/serdes_sky130`): Cross-Link Auto-Generated Xschem Schematics in SerDes Repo
- **Fixes Gap:** `G3`
- **Target Files:**
  - `README.md` in `why250/serdes_sky130` (add `"Auto-Generated Xschem Schematics (12/12 SVS Verified)"` section with 3-line CLI command, live Pages link, and `serdes_sky130_xschem.zip` download link)
- **Definition of Done:**
  - Visitors landing on `why250/serdes_sky130` can reproduce all `12` Xschem schematic projects in 1 command or download the prebuilt `.zip` directly.

### L4 (Three-Repo Release & Community Launch Kit): PyPI Sync, Release Asset & Launch Posts
- **Fixes Gap:** `G4`
- **Release Checklist:**
  1. Merge `why250/cktir-eda#6` and `why250/cktir#113` + `L1–L2`.
  2. Publish synchronized GitHub Releases + PyPI wheels/sdists for `cktir` (`v5.5.0`), `cktir-eda` (`v0.4.1`), and `cktir-flow` (`v0.10.3`), verifying `pip install -U "cktir[eda,schematic]"` in a clean venv.
  3. Attach `serdes_sky130_xschem.zip` to the `cktir` GitHub Release (and optionally record & embed the 15-second native Xschem GUI `e`-key drill-down GIF).
  4. Publish launch posts with the exact verified hook (`12/12` real 5 Gb/s SKY130 SerDes blocks, `1,993` devices, `32`-level hierarchy, `1-WL SVS` verified, live zero-install Pages Demo + downloadable `.zip`) on Show HN, Reddit `r/chipdesign`, and Zhihu.

## 4. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`main@2180132`) | Target After Plan (`L1–L4`) |
|---|---|---|
| Real `why250/serdes_sky130` `SPICE -> CktIR -> Xschem` pass rate | `12 / 12` in `#113` + `cktir-eda#6` | **`12 / 12` merged, documented & downloadable (`.zip`)** |
| One-click downloadable `serdes_sky130_xschem.zip` Release asset | None | Published (`114` `.sch`, `104` `.sym`, `12` `xschemrc`) |
| Live GitHub Pages `12/12` SerDes Xschem showcase page | Not yet added | Live `HTTP 200` (`serdes_xschem_12x12.html`) |
| Public PyPI triad aligned (`cktir` / `cktir-eda` / `cktir-flow`) | `5.0.0` / `0.1.0` / `0.10.0` | **All 3 latest releases synced on PyPI** |
| `src/cktir/` core LOC / third-party runtime deps | `10,913 / 11,500` / `0` | **`10,913 / 11,500` (`+0` core LOC) / `0`** |
