# `sky130_serdes_5g` Full 4-EDA Bidirectional Migration Showcase Plan (`v5.4.0 -> v5.4.1` / `cktir-eda v0.4.0` / `cktir-flow v0.10.2`)

> **Baseline:** `why250/cktir` `main@8859ead` (`v5.4.0`, `10,913 / 11,500` LOC, max `sim.py` `537/600`), `why250/cktir-eda` `main@c2ba7f7` (`v0.3.1`, `48 passed`), `why250/cktir-flow` `main@f2145c3` (`v0.10.1`, 4-card live Pages demo at `https://why250.github.io/cktir-flow/`). Currently `examples/cross_eda_migration_showcase/run_showcase.py` runs the 4-EDA loop only on `01_five_t_ota.ckt.json`; live roundtrip on `SERDES_TCOIL_CTLE_TOP` (`14` devices, `12` nets, `8` ports, hierarchical `CTLE_STAGE` + `K`/`S`) passes `Xschem` (`EQUIVALENT`) but fails `KiCad` and `LTspice` (`4 mismatch(es)` each).
> **Objective:** Elevate the cross-EDA migration showcase from a 5-transistor OTA to the real **SKY130 5 Gb/s NRZ SerDes (`why250/serdes_sky130`)** by adding lossless `K`/`S`/`B` primitive roundtrip support in `cktir-eda` (`M1`), upgrading `examples/cross_eda_migration_showcase/` to run full 4-EDA (`Xschem ↔ CktIR ↔ KiCad ↔ LTspice`) migration + CTLE/T-Coil AC peaking Bode parity on `sky130_serdes_5g` (`M2`), and upgrading the live GitHub Pages showcase card in `cktir-flow` (`M3`).
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/cross-eda-pdk-pitfalls-guide.md`](cross-eda-pdk-pitfalls-guide.md) · [`docs/archive/cross-eda-migration-showcase-plan.md`](archive/cross-eda-migration-showcase-plan.md).

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | `KiCad` & `LTspice` drop `K` (`mutual`), `S` (`vswitch`), and `B` (`bsrc`) primitives to 2-pin `res` | `cktir-eda:src/cktir_eda/backends_eda.py:KiCadBackend._LIB_MAP` (`L40`), `_PIN_OFFSETS_MM` (`L81`), `LTspiceBackend._SYM_MAP` (`L213`), `_PIN_OFFSETS` (`L219`) map only 10 basic device kinds; live test on `SERDES_TCOIL_CTLE_TOP` re-imports `K_TCOIL` and `S_CAL` as `('res', ['N', 'P'])`, dropping port `CAL_EN` (`A=8 vs B=7`). | Add native 4-pin `vswitch` (`P/N/CP/CN`), 2-pin `bsrc` (`P/N`), and 0-pin `mutual` (`l1/l2/k` SPICE directive/symbol) roundtrip support in `KiCadBackend`/`KiCadFrontend` and `LTspiceBackend`/`LTspiceFrontend`, passing `1-WL SVS` (`equivalent=True`) on `SERDES_TCOIL_CTLE_TOP` across all 4 EDAs. |
| **G2** | Cross-EDA migration showcase only runs 5T OTA & breaks in `PYTHONPATH` sibling-checkout mode | `examples/cross_eda_migration_showcase/run_showcase.py` seeds from `01_five_t_ota.ckt.json` and relies solely on `importlib.metadata` entry points, causing `tests/test_cross_eda_showcase.py:39` (`find_spec("cktir_eda")`) to fail under `PYTHONPATH=src:../cktir-eda/src`. | Add `PYTHONPATH` fallback plugin registration in `run_showcase.py`, add `--target serdes` (and default `sky130_serdes_5g` showcase script) running `SERDES_TCOIL_CTLE_TOP` + `--serdes-repo` 12-block batch across `Xschem → CktIR → KiCad → CktIR → LTspice → CktIR`, and emit an overlaid **CTLE + Bridged T-Coil AC Peaking Bode SVG** (`< 0.1 dB` / `< 1%` parity). |
| **G3** | Live GitHub Pages `cross_eda_migration.html` showcases 5T OTA instead of `sky130_serdes_5g` | `cktir-flow:demo/cross_eda_migration.html` and `demo/index.html` feature the 5T OTA migration example rather than the flagship SKY130 5 Gb/s SerDes cross-EDA migration and CTLE/T-Coil peaking waveform comparison. | Upgrade `cktir-flow:demo/cross_eda_migration.html` & `demo/index.html` to showcase **`sky130_serdes_5g` (`SERDES_TCOIL_CTLE_TOP`)** interactive zero-defect schematic, overlaid CTLE + T-Coil AC peaking Bode SVG, and the verified 4×4 SerDes migration scoreboard. |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Repo | Version | Fixes | Depends On | Parallelizable With | Est. Src LOC | Example/Demo LOC | Risk | CI Impact |
|---|---|---|---|---|---|---:|---:|---|---|
| **M1** | `why250/cktir-eda` | `v0.4.0` | G1 | None | None | `+110` | `+95` (tests) | Medium | `< 2s` |
| **M2** | `why250/cktir` | `v5.4.1` | G2 | M1 | M3 prep | `+0` | `+190` | Low | `< 5s` |
| **M3** | `why250/cktir-flow` | `v0.10.2` | G3 | M2 assets | None | `+0` | `+120` | Low | `< 2s` |

## 3. Sequenced PR Specifications

### M1 (`why250/cktir-eda`, `v0.4.0`): Lossless `K`/`S`/`B` Primitives in KiCad & LTspice Backends + Frontends
- **Fixes Gap:** `G1`
- **Target Files:**
  - `src/cktir_eda/backends_eda.py` (`KiCadBackend._LIB_MAP` / `_PIN_OFFSETS_MM`, `LTspiceBackend._SYM_MAP` / `_PIN_OFFSETS`, emit `mutual` directive/metadata, 4-pin `vswitch`, 2-pin `bsrc`; keep file `<= 420` LOC)
  - `src/cktir_eda/frontend_kicad.py` (parse `Simulation_SPICE:VSWITCH`, `Simulation_SPICE:BV`, and `K*` mutual coupling directive/symbol back into `Device(kind="vswitch"|"bsrc"|"mutual")`, preserving `l1`/`l2`/`k`/`model`/`value`)
  - `src/cktir_eda/frontend_ltspice.py` (parse native `sw` 4-pin, `bv` 2-pin, and `TEXT ... !K...` mutual coupling directives back into `Device(kind="vswitch"|"bsrc"|"mutual")`)
  - `tests/test_serdes_4x4_roundtrip.py` (new: 4×4 bidirectional roundtrip on `SERDES_TCOIL_CTLE_TOP` covering `K_TCOIL`, `S_CAL`, `CTLE_STAGE` hierarchy, and `sky130_fd_pr` params)
  - `pyproject.toml`, `src/cktir_eda/__init__.py`, `CHANGELOG.md` (bump `v0.4.0`)
- **Interface & Mapping Contracts:**
  - **KiCad**:
    - `vswitch` -> `Simulation_SPICE:VSWITCH` (`P: (2.54, -5.08)`, `N: (2.54, 5.08)`, `CP: (-5.08, -2.54)`, `CN: (-5.08, 2.54)`)
    - `bsrc` -> `Simulation_SPICE:BV` (`P: (0.0, -5.08)`, `N: (0.0, 5.08)`)
    - `mutual` -> emitted as SPICE directive `(text "K<ref> <l1> <l2> <k>" ...)` (and preserved in `.net` / re-parsed cleanly by `KiCadFrontend` with `pins={}`, `params={"l1": ..., "l2": ...}`, `value=k`)
  - **LTspice**:
    - `vswitch` -> native `sw` (`P: (16, 0)`, `N: (16, 96)`, `CP: (-32, 32)`, `CN: (-32, 64)`)
    - `bsrc` -> native `bv` (`P: (0, 16)`, `N: (0, 96)`)
    - `mutual` -> native SPICE directive `TEXT x y Left 2 !<ref> <l1> <l2> <k>` (re-parsed by `LTspiceFrontend` into `Device(kind="mutual", pins={}, value=k, params={"l1": l1, "l2": l2})`)
- **Non-Goals & Compatibility Guardrails:**
  - Zero third-party dependencies beyond `cktir>=5.2.0`; every module in `src/cktir_eda/` stays `<= 600` LOC.
  - All `48` existing tests stay 100% green, including MOSFET `m`/`nf` preservation.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=../cktir/src:../cktir-flow/src:src pytest -q
  ```
  - `SERDES_TCOIL_CTLE_TOP` passes `check_svs(..., allow_port_rename=True)` (`EQUIVALENT (14 devices, 12 nets, 8 root ports)`) across **all 3** EDA roundtrips (`Xschem`, `KiCad`, `LTspice`) and all **16** 4×4 matrix pairs.

### M2 (`why250/cktir`, `v5.4.1`): `sky130_serdes_5g` 4-EDA Migration Showcase, CTLE/T-Coil Bode Parity & `PYTHONPATH` Fix
- **Fixes Gap:** `G2`
- **Target Files:**
  - `examples/cross_eda_migration_showcase/run_showcase.py` (add `cktir_eda` `PYTHONPATH` fallback registration; add `--design serdes|ota` with `serdes` running the full `Xschem → CktIR → KiCad → CktIR → LTspice → CktIR` loop on `SERDES_TCOIL_CTLE_TOP` + optional `--serdes-repo <path>` batch mode over all `12` `why250/serdes_sky130` blocks)
  - `examples/cross_eda_migration_showcase/fixtures/tb_serdes_tcoil_ctle_ac.ckt.json` (new, compact `ngspice`-simulatable AC peaking testbench driving `SERDES_TCOIL_CTLE_TOP` so `ngspice` verifies bridged T-Coil + CTLE peaking before and after the 3-EDA loop without requiring external PDK install)
  - `examples/cross_eda_migration_showcase/assets/serdes_migration_bode_parity.svg` (new, pure-stdlib overlaid before/after CTLE + T-Coil AC peaking Bode SVG)
  - `examples/cross_eda_migration_showcase/README.md`, `tests/test_cross_eda_showcase.py`
  - `pyproject.toml`, `src/cktir/__init__.py`, `CHANGELOG.md`, `README.md` (bump `v5.4.1`)
- **Non-Goals & Compatibility Guardrails:**
  - `0` core LOC added to `src/cktir/` (stays `10,913 / 11,500` LOC, `0` third-party deps).
  - Offline showcase runs in `< 15s` without cloning `why250/serdes_sky130` or installing SKY130 PDK models; `--serdes-repo` enables full 12-block batch verification when available.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests examples/cross_eda_migration_showcase
  PYTHONPATH=src:../cktir-eda/src pytest -q tests/test_cross_eda_showcase.py tests/test_packaging_and_docs_hygiene.py tests/test_v32_architecture_guardrails.py
  PYTHONPATH=src:../cktir-eda/src python3 examples/cross_eda_migration_showcase/run_showcase.py --design serdes
  ```
  - `test_run_showcase_executes_cleanly` passes under both `pip install -e` AND `PYTHONPATH=src:../cktir-eda/src`.
  - `SERDES_TCOIL_CTLE_TOP` passes `1-WL SVS` across `Xschem → KiCad → LTspice` and live `ngspice` AC peaking parity (`max |ΔGain_dB| < 0.1 dB`, `max |ΔV_DC| < 1%`).

### M3 (`why250/cktir-flow`, `v0.10.2`): Upgrade Live GitHub Pages Demo to `sky130_serdes_5g` Cross-EDA Migration
- **Fixes Gap:** `G3`
- **Target Files:**
  - `demo/cross_eda_migration.html` (upgrade from 5T OTA to `sky130_serdes_5g` `SERDES_TCOIL_CTLE_TOP` interactive zero-defect schematic + CTLE/T-Coil AC peaking Bode parity SVG + 4×4 SerDes migration scoreboard)
  - `demo/index.html` (update 4th card title/badge to `"SKY130 SerDes 5G — Cross-EDA Migration (Xschem ↔ KiCad ↔ LTspice)"` with `14 devs · K/S/Hierarchy · <0.1 dB` badge)
  - `tests/test_static_html_export.py` (assert `SERDES_TCOIL_CTLE_TOP` and `cross_eda_migration.html` offline integrity)
  - `pyproject.toml`, `src/cktir_flow/__init__.py`, `CHANGELOG.md` (bump `v0.10.2`)
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=../cktir/src:src pytest -q tests/test_static_html_export.py
  ```
  - `https://why250.github.io/cktir-flow/cross_eda_migration.html` renders the `sky130_serdes_5g` interactive schematic and CTLE/T-Coil before/after AC Bode parity with `HTTP 200` and zero external CDN requests.

## 4. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`v5.4.0` / `v0.3.1`) | Target After Plan (`M1–M3`) |
|---|---|---|
| `SERDES_TCOIL_CTLE_TOP` (`K`/`S`/Hierarchy) EDA roundtrip SVS | `1 / 3` (`Xschem` only; `KiCad`/`LTspice` fail `4` mismatches) | **`3 / 3` (`16 / 16` 4×4 matrix PASS)** |
| `run_showcase.py` under `PYTHONPATH=src:../cktir-eda/src` | `1 failed` (`test_run_showcase_executes_cleanly`) | **`100% passed`** (both wheel & `PYTHONPATH`) |
| `sky130_serdes_5g` live `ngspice` CTLE + T-Coil AC parity | None (5T OTA only) | **`max \|ΔGain_dB\| < 0.1 dB`**, **`max \|ΔV_DC\| < 1%`** |
| GitHub Pages `cross_eda_migration.html` flagship circuit | 5T OTA | **`sky130_serdes_5g` (`SERDES_TCOIL_CTLE_TOP`)** |
| `src/cktir/` core LOC / third-party runtime deps | `10,913 / 11,500` / `0` | **`10,913 / 11,500` (`+0` core LOC) / `0`** |
