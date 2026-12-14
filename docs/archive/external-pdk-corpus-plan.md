# External Open-PDK Circuit Corpus & SPICE Dialect Hardening Plan (`v3.1.0 – v3.1.2`)

> **Baseline:** `main@20cb842` (`35` modules in `src/cktir/`, `16,865` raw lines / `15,008` non-blank LOC, `200` pytest tests [`199` passed; 1 transient sandbox CPU timeout on `test_live_ngspice_pillar2_sar_adc_transistor_transient_fft`], `22` non-TB benchmark circuits across `analog_ip` + `sar_adc` with `0` hard-gate violations).
> **Objective:** Onboard a curated, permissively licensed (`Apache-2.0` / `MIT`) external open-PDK circuit corpus spanning SKY130, IHP SG13G2, and GF180MCU—including a real Pre-Layout → Dummy → Magic RC PEX flow—and harden `cktir`'s SPICE importer, bus/net parser, benchmark harness, and nightly signoff CI against real-world PDK netlists.
> **Related Docs:** `docs/improvement-plan-template.md`, `docs/roadmap-v2.4-v3.0.md`, `docs/analog-canvas-interop-plan.md`.

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **E1** | PDK `X`-prefixed primitive misclassification & polarity bug | `src/cktir/import_spice.py:_parse_spice_element_line` (L221–239) routes every `X` instance (`XM1 ... sky130_fd_pr__nfet_01v8`, `XR1 ... sky130_fd_pr__res_high_po`, `XC1 ... sky130_fd_pr__cap_mim`, `XQ1 ... sky130_fd_pr__pnp`, `XM2 ... sg13_lv_nmos`) to opaque `instances`, disabling motif detection, schematic symbol rendering, and ALIGN constraint export. `_resolve_mos_kind` (L117) falls back to `"p" in mlow`, misclassifying `sky130_fd_pr__nfet_01v8` (contains `"p"` in `fd_pr`) as `pmos`. | Built-in SKY130 / GF180MCU / IHP SG13G2 primitive registry lowers `X`-prefixed PDK primitives to canonical `nmos`/`pmos`/`res`/`cap`/`npn`/`pnp`/`diode`/`ind` (preserving `md=<model>` and `W`/`L`/`nf`/`ng`/`mult`/`m`, with optional `SUB=`), achieving 100% polarity accuracy and full motif detection. |
| **E2** | Real-world PDK SPICE dialect gaps | `src/cktir/import_spice.py:_preprocess_spice_lines` (L73–91) does not strip ngspice/HSPICE inline `$ ` comments or normalize spaced `k = v` assignments, and discards Xschem `*.ipin`/`*.opin`/`*.iopin` port directions (`import_spice_with_ledger` L317 hardcodes `inout signal`). L344–356 marks absolute PDK `.lib` paths as `fate="refused"` (forcing `complete=False`). `src/cktir/parser.py:_BUS_SLICE_RE` (L22) only expands `<start:end>` and omits `[start:end]` bus slices. | Handle inline `$ ` comments, `k = v` spacing, Xschem `*.ipin`/`*.opin`/`*.iopin` port direction hints, controlled `fate="pdk_lib_ref"` for recognized open-PDK `.lib` references (while keeping `..` traversal strictly refused), and `[start:end]` bus slice expansion. |
| **E3** | Thin benchmark corpus & missing external open-PDK suite | `benchmarks/` contains only 22 in-house non-TB circuits (`analog_ip`: 12, `sar_adc`: 10) with zero real open-PDK tapeout netlists, zero real Pre/Dummy/Magic-RC-PEX comparisons, and no upstream attribution manifest. | Curate `benchmarks/external_pdk/` with 8 real `Apache-2.0` / `MIT` open-PDK circuits across SKY130, IHP SG13G2, and GF180MCU (including `embelon/SKY130_OpAmp` Pre/Dummy/PEX) with `manifest.json` + `ATTRIBUTION.md` and a 4-gate offline regression test suite. |
| **E4** | `cktir bench` & Nightly CI hardcode only 2 suites | `src/cktir/bench.py:build_subcircuit_catalog` (L29) and `run_benchmark_suite` (L128–131) hardcode `("analog_ip", "sar_adc")`; `.github/workflows/nightly-signoff.yml` runs only `sar_adc`. | Support `cktir bench --suite external_pdk` and `all` with 4-gate scoring (`import` + `SVS` + `hard_gates` + `ALIGN`), index external entries in catalog, and add `nightly-external-pdk-signoff` job to `nightly-signoff.yml`. |

## 2. Curated External Open-PDK Corpus (Apache-2.0 / MIT)

| Corpus ID | Upstream Repository | PDK / License | Verification Focus |
|---|---|---|---|
| `sky130_opamp_pre` / `pex` | `embelon/SKY130_OpAmp` | SKY130 / Apache-2.0 | Pre-layout (`01_IdeaDesign`), dummy-inserted (`03_Layout`), and Magic RC PEX (`06_ParasiticsSim`) 3-way check |
| `sky130_sar9b_top` | `wulffern/sun_sar9b_sky130nm` | SKY130 / Apache-2.0 | Tapeout 9-bit 8 MS/s SAR ADC hierarchy (comparator + CDAC + logic) |
| `sky130_ptat_bias` | `wulffern/rply_bias_sky130nm` | SKY130 / MIT | Vertical-PNP bandgap PTAT bias with `IBPS_1U[3:0]` bracket bus & parallel fingers |
| `sky130_por_bandgap` | `efabless/sky130_sw_ip__por` | SKY130 / Apache-2.0 | Xschem + CACE Power-on-Reset (bandgap + hysteresis comparator + `*.ipin`/`*.opin`) |
| `sky130_brownout_det` | `RTimothyEdwards/chipalooza_projects_1` | SKY130 / Apache-2.0 | Chipalooza brownout detector (`sky130_fd_pr__res_high_po` + comparator) |
| `sky130_tinywhisper_mfb` | `iic-jku/TinyWhisper` | SKY130 / Apache-2.0 | 3rd-order MFB active LPF + 4-phase passive CMOS IQ mixer (RF/AMS) |
| `ihp_sg13g2_ota` | `iic-jku/ihp-sg13g2-ams-chip-template` | IHP SG13G2 / Apache-2.0 | PSP-model `sg13_lv_nmos`/`sg13_lv_pmos`, `ng=` fingers, IHP PDK dialect |
| `gf180_comp_or_ldo` | `ALIGN-analoglayout/ALIGN-public` / `yuxi120407/AutoSizer` | GF180MCU / BSD-3 / MIT | Third open PDK (`nfet_03v3`/`pfet_03v3`) + ALIGN `.const.json` validation |

## 3. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. `src/` LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-E1** | `v3.1.0` | E1, E2 | None | None | `+210` | Medium | `+3s` (offline unit tests) |
| **PR-E2** | `v3.1.1` | E3 | PR-E1 | None | `+0` | Low | `+12s` (8-circuit 4-gate suite) |
| **PR-E3** | `v3.1.2` | E4 | PR-E2 | None | `+110` | Low | PR `+2s` / Nightly `+45s` |

## 4. Sequenced PR Specifications

### PR-E1 (`v3.1.0`): Harden SPICE Importer & Parser for Open-PDK Dialects
- **Fixes Gaps:** `E1`, `E2`
- **Target Files:**
  - `src/cktir/import_spice.py`
  - `src/cktir/parser.py`
  - `src/cktir/cli.py`
  - `tests/test_import_spice_pdk.py`
- **Interface & Schema Contracts:**
  - `import_spice_with_ledger(text: str, *, top_name: str = "IMPORTED_TOP", model_kinds: Mapping[str, str] | None = None, pdk_profile: str = "auto") -> tuple[dict[str, dict[str, Any]], StatementLedger]`
  - `import_spice_text(text: str, *, top_name: str = "IMPORTED_TOP", pdk_profile: str = "auto") -> dict[str, dict[str, Any]]`
  - `import_spice_file(path: str | Path, out_dir: str | Path, *, pdk_profile: str = "auto") -> list[Path]`
  - `StatementEntry.fate` adds `"pdk_lib_ref"` (counted in `coverage_report()["counts"]`, does not fail `complete`).
  - CLI: `cktir import-spice <file> -o <dir> [--pdk auto|sky130|gf180mcu|ihp_sg13g2|none]`.
- **Concrete Implementation Steps:**
  1. Replace `"p" in mlow` fallback in `_resolve_mos_kind` with token-boundary regex (`pmos|pfet|pch` vs `nmos|nfet|nch`) before single-letter prefix fallback.
  2. Add `_resolve_pdk_primitive(model, pdk_profile)` covering SKY130, GF180MCU, and IHP SG13G2 MOSFETs, resistors (2/3-pin with `SUB=`), capacitors (2/3-pin with `SUB=`), BJTs, diodes, and inductors; lower `X`-prefixed instances to `devices` whenever `mod_name not in subckt_ports`.
  3. Extend `_preprocess_spice_lines` with inline `$ ` comment stripping, safe `key = value` spacing normalization, and `_extract_xschem_port_dirs` (`*.ipin`/`*.opin`/`*.iopin`) to populate `in`/`out`/`inout` port directions.
  4. Classify recognized open-PDK `.lib`/`.include` references (without `..` traversal) as `fate="pdk_lib_ref"`, while keeping arbitrary absolute paths (e.g., `/etc/passwd`) strictly `refused`.
  5. Extend `parser.py:_BUS_SLICE_RE` to support `[start:end]` alongside `<start:end>`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT bundle external PDK model libraries or add any third-party runtime dependencies in `src/cktir/`.
  - Preserve 100% compatibility with existing `v0.1`/`v0.2` schemas, `SPICE_INCLUDE_SANDBOX_VIOLATION` security checks, and all 200 existing tests.
- **Risk & Mitigation:**
  - **Risk:** A user-defined `.subckt` whose name happens to contain `nfet` or `rhigh` could be misclassified as a PDK primitive.
  - **Mitigation:** Always check `mod_name in subckt_ports` first so local `.subckt` definitions strictly take precedence over the PDK primitive table.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_import_spice_pdk.py tests/test_v06_measure_and_import.py tests/test_v13_specs_and_ledger.py
  ```
  - 100% polarity accuracy on SKY130 / GF180MCU / IHP SG13G2 MOSFETs, `complete == True` on real PDK `.lib` netlists, `/etc/passwd` still `refused`, and motif detection active on imported `XM*` diff pairs & mirrors.

### PR-E2 (`v3.1.1`): Onboard Curated Open-PDK External Corpus & 4-Gate Regression Suite
- **Fixes Gap:** `E3`
- **Target Files:**
  - `benchmarks/external_pdk/manifest.json`
  - `benchmarks/external_pdk/ATTRIBUTION.md`
  - `benchmarks/external_pdk/<circuit>/*.spice`
  - `tests/test_external_pdk_corpus.py`
- **Interface & Schema Contracts:**
  - `benchmarks/external_pdk/manifest.json` (`$schema: "cktir/external_pdk_manifest/v1"`).
- **Concrete Implementation Steps:**
  1. Snapshot the 8 curated open-PDK SPICE netlists into `benchmarks/external_pdk/` (`< 500 KB` total) and document upstream URL, commit SHA, and license in `ATTRIBUTION.md`.
  2. Implement 4-gate regression suite in `tests/test_external_pdk_corpus.py`: lossless SPICE import + strict ERC, SPICE emit/re-import 1-WL SVS roundtrip, schematic compilation hard gates (`decompose_flat_spice_module` if `> 40` devices), and ALIGN `.const.json` export + `SKY130_OpAmp` Pre/Dummy/RC-PEX binding verification.
- **Non-Goals & Compatibility Guardrails:**
  - Zero runtime code added to `src/cktir/`; zero network calls or heavy PDK installs in PR CI; test runtime `< 15s`.
- **Risk & Mitigation:**
  - **Risk:** Large flat external netlists (`> 40` devices) could exceed single-sheet schematic density limits.
  - **Mitigation:** Automatically partition via `decompose_flat_spice_module(..., preserve_motifs=True)` and assert `split_motif_count == 0`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_external_pdk_corpus.py
  ```
  - 8/8 external PDK circuits pass all 4 gates in `< 15s`.

### PR-E3 (`v3.1.2`): Integrate `external_pdk` into `cktir bench` & Nightly Signoff CI
- **Fixes Gap:** `E4`
- **Target Files:**
  - `src/cktir/bench.py`
  - `src/cktir/cli.py`
  - `.github/workflows/nightly-signoff.yml`
  - `tests/test_v31_external_pdk_bench.py`
- **Interface & Schema Contracts:**
  - `run_benchmark_suite(suite="analog_ip" | "sar_adc" | "external_pdk" | "all", ...)`
  - `cktir bench --suite external_pdk --format md|json`
- **Concrete Implementation Steps:**
  1. Add `external_pdk` manifest runner to `src/cktir/bench.py` with 4-gate metrics (`spice_import_complete_rate`, `hard_gate_pass_rate`, `svs_clean_rate`, `pass_at_1`).
  2. Add `nightly-external-pdk-signoff` job in `.github/workflows/nightly-signoff.yml` and refresh `benchmarks/catalog.index.json`.
- **Non-Goals & Compatibility Guardrails:**
  - Preserve existing `analog_ip` and `sar_adc` report schemas and default CLI behavior unchanged.
- **Risk & Mitigation:**
  - **Risk:** Missing external manifest in custom `benchmarks_root` could raise uncaught errors.
  - **Mitigation:** Handle absent `external_pdk/manifest.json` cleanly with zero tasks and explicit diagnostic metadata.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  cktir bench --suite external_pdk --format md
  cktir bench --suite all --format json
  ```
  - `external_pdk` achieves `pass_at_1 == 1.0`, `hard_gate_pass_rate == 1.0`, `svs_clean_rate == 1.0`.

## 5. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@20cb842`) | Target After Plan (`v3.1.2`) |
|---|---|---|
| Total non-TB benchmark circuits | 22 (`analog_ip` + `sar_adc`) | **30** (+8 external open-PDK) |
| Covered open PDKs | 0 | **3** (SKY130, IHP SG13G2, GF180MCU) |
| SKY130 `XM*` polarity accuracy | 0% (`nfet` misclassified as `pmos`) | **100%** |
| Real Magic RC PEX + Dummy 3-way check | 0 | **1** (`SKY130_OpAmp`) |
| `cktir bench --suite all` pass@1 | 22/22 in-house only | **30/30 (100%)** |
| `src/cktir/` non-blank LOC / runtime deps | `15,008` LOC / 0 deps | **`<= 15,400` LOC / 0 deps** |

## 6. Roadmap Handoff & LOC Budget Check
- Unblocks `v3.2+` PDK-exact multi-foundry signoff and real-world agent evaluation on tapeout-grade circuits.
- Projected steady-state `src/cktir/` non-blank LOC: `15,008 + ~320 = ~15,328` LOC (`<= 15.5k LOC` cap), maintaining zero third-party runtime dependencies.
