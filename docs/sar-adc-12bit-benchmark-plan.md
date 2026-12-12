# SKY130 12-bit SAR ADC (`SAR_ADC_12bit`) Benchmark Integration Plan (`v3.4.1 – v3.4.4`)

> **Baseline:** `main@a640c7d` (`44` modules in `src/cktir/`, `14,561` LOC, `235` pytest passing across `35` test files, `9` circuits in `benchmarks/external_pdk/manifest.json`, `3` signoff cases in `benchmarks/external_pdk/run_pdk_signoff.py`).
> **Upstream Benchmark:** `why250/SAR_ADC_12bit@e830a7501b71` (Apache-2.0, original author Ricardo Nunes, SkyWater 130 nm PDK; includes Xschem schematics, hierarchical LVS netlists, flat Magic C-PEX netlists, and 256-pt coherent FFT testbenches).
> **Objective:** Integrate `SAR_ADC_12bit` into `benchmarks/external_pdk/` and `run_pdk_signoff.py` in tiered stages, closing SKY130 mixed-signal standard-cell import, wide-bus/passive-array schematic folding, paired Pre-Layout vs. Magic C-PEX signoff, and 12-bit coherent FFT signoff gaps while preserving zero core runtime dependencies and `<= 15.5k LOC`.
> **Related Docs:** `docs/improvement-plan-template.md`, `docs/external-pdk-corpus-plan.md`, `benchmarks/external_pdk/ATTRIBUTION.md`.

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | SKY130 mixed-signal stdcell ERC failure | `src/cktir/import_spice.py:_PDK_PRIMITIVE_RULES` & `src/cktir/parser.py:_validate_module_links` — `.include .../sky130_fd_sc_hd.spice` is accepted as `pdk_lib_ref`, but `sky130_fd_sc_hd__*` instances emit no stub module, causing all 5 pre-layout subcells (`bootstrap_sch`, `latched_comparator_sch`, `preamplifier_sch`, `offset_calibration_sch`, `break_before_make_sch`) to fail ERC with `UNRESOLVED_MODULE`. | Emit `kind: "module"` blackbox stub modules (`hints.pdk_stdcell = true`) on PDK stdcell calls; skip empty `.subckt` emission in `SpiceBackend.emit_netlist`; all 5 subcells pass ERC and 1-WL SVS roundtrip. |
| **G2** | Hardcoded upstream includes & empty CDAC stub | `src/cktir/import_spice.py:_is_sandbox_safe_include` & `import_spice_file` — `SAR_ADC_12bit_sch.spice` line 4 has `.include /Users/ricardonunes/Desktop/...` (refused by sandbox) and an empty `.subckt CDAC_12bit ... .ends` stub whose real cap array lives in `CDAC_mim_12bit_flat.spice`. | Keep sandbox include security strict; vendor cleaned, self-contained snapshots under `benchmarks/external_pdk/netlists/` with full `ATTRIBUTION.md` tracking. |
| **G3** | Wide-bus & passive-array layout score cliff | `src/cktir/schematic/` (`compile_schematic`) — `CDAC_12bit` (40 caps, 14 ports) produces `aspect_ratio=21.62, layout_score=0.0`; `switches` (13 instances, 55 ports) produces `aspect_ratio=5.36, total_wire_length=17916.0, distant_net_stubs=39, layout_score=0.0`. | 2D grid folding for passive arrays and dual-column port grouping for high-port hierarchical blocks: `CDAC_12bit` `aspect_ratio <= 4.0, layout_score >= 75.0`; `switches` `aspect_ratio <= 3.5, layout_score >= 60.0` with `0` hard-gate violations. |
| **G4** | Corpus coverage & paired SKY130 Pre/C-PEX regression | `benchmarks/external_pdk/manifest.json` & `tests/test_external_pdk_corpus.py:test_external_pdk_manifest_and_attribution_integrity` — hardcoded `circuit_count == 9`, no SKY130 paired pre-layout + Magic C-PEX analog subcells or 12-bit SAR ADC hierarchy. | Expand `manifest.json` to `15` circuits (`v3.4.2`) including 6 tiered `SAR_ADC_12bit` entries and 3 paired Pre/C-PEX `bind_pex_netlist` regression checks. |
| **G5** | Electrical signoff missing SKY130 paired PEX & `sar_fft` | `benchmarks/external_pdk/run_pdk_signoff.py:SIGNOFF_CASES` & `evaluate_raw_case` — only 3 cases (`tran`, `ac`), no SKY130 paired Pre/C-PEX analog block and no `kind="sar_fft"` wiring to `src/cktir/measure_fft.py:measure_transient_adc`. | Add `sky130_sar12_preamp` (`paired_pre_and_pex`, `ac`) and `sky130_sar12_adc` (`sar_fft`, 256-pt coherent FFT with 6-bit dual-edge bus mux support) to `run_pdk_signoff.py` (`5` total cases). |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. Core `+LOC` | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-S1** | `v3.4.1` | G1 | None | PR-S3 | `+110` | Medium | `+2s` |
| **PR-S2** | `v3.4.2` | G2, G4 | PR-S1 | PR-S3 | `+40` | Low | `+8s` |
| **PR-S3** | `v3.4.3` | G3 | None | PR-S1, PR-S2 | `+140` | Medium | `+3s` |
| **PR-S4** | `v3.4.4` | G5 | PR-S2 | None | `+90` (outside `src/cktir/`) | Medium-High | `+4s` (offline); live-PDK nightly |

## 3. Sequenced PR Specifications

### PR-S1 (`v3.4.1`): Emit Blackbox Stub Modules for Open-PDK Standard Cells During SPICE Import
- **Fixes Gap:** `G1`
- **Target Files:**
  - `src/cktir/import_spice.py`
  - `src/cktir/backend.py`
  - `src/cktir/erc.py`
  - `tests/test_import_spice_pdk.py`
- **Interface & Schema Contracts:**
  - `_PDK_STDCELL_RULES: dict[str, tuple[re.Pattern[str], ...]]` and `_is_pdk_stdcell_model(model: str, pdk_profile: str = "auto") -> bool` in `src/cktir/import_spice.py`.
  - `import_spice_with_ledger(..., emit_pdk_stdcell_stubs: bool = True)`, `import_spice_text(..., emit_pdk_stdcell_stubs: bool = True)`, and `import_spice_file(..., emit_pdk_stdcell_stubs: bool = True)`.
  - Emitted stub modules use valid `cktir/v0.1` `kind: "module"`, `ports: {"P1": "inout signal", ...}`, `devices: {}`, `hints: {"pdk_stdcell": true, "blackbox": true}` (plus `params` for any `$k=v` overrides seen).
  - `SpiceBackend.emit_netlist` omits `.subckt ... .ends` definitions for empty `hints.pdk_stdcell == True` modules (emitting a comment only) so live ngspice simulations never collide with `.include sky130_fd_sc_hd.spice`.
  - `erc.py:_check_connectivity` suppresses `UNUSED_PORT` warnings on empty `pdk_stdcell`/`blackbox` stub modules.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT relax `_is_sandbox_safe_include`.
  - Do NOT add third-party runtime dependencies or break `v0.1`/`v0.2` schema validation (`kind` remains `"module"`).
- **Risk & Mitigation:**
  - **Risk:** Conflicting pin counts across multiple calls to the same external standard cell could corrupt port arity.
  - **Mitigation:** Record `SPICE_STDCELL_ARITY_MISMATCH` warning and refuse stub emission on arity conflict.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_import_spice_pdk.py tests/test_external_pdk_corpus.py
  ```
  - All 5 pre-layout mixed-signal subcells from `SAR_ADC_12bit` import with `cov["complete"] is True`, `design.ok is True`, and `check_svs(...).equivalent is True`.

### PR-S2 (`v3.4.2`): Vendor Tiered `SAR_ADC_12bit` Netlists into `benchmarks/external_pdk/`
- **Fixes Gap:** `G2`, `G4`
- **Target Files:**
  - `benchmarks/external_pdk/netlists/sky130_sar12_*.spice`
  - `benchmarks/external_pdk/manifest.json`
  - `benchmarks/external_pdk/ATTRIBUTION.md`
  - `tests/test_external_pdk_corpus.py`
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_external_pdk_corpus.py
  ```
  - `MANIFEST["circuit_count"] == 15` and all 15 circuits pass the 4-gate regression suite.

### PR-S3 (`v3.4.3`): Fix Passive-Array & Wide-Bus Schematic Layout Score Cliffs
- **Fixes Gap:** `G3`
- **Target Files:**
  - `src/cktir/schematic/`
  - `tests/test_external_pdk_corpus.py`
  - `tests/test_v12_schematic_quality.py`
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v12_schematic_quality.py tests/test_external_pdk_corpus.py
  ```
  - `CDAC_12bit`: `aspect_ratio <= 4.0`, `layout_score >= 75.0`, `0` hard-gate violations.
  - `switches`: `aspect_ratio <= 3.5`, `layout_score >= 60.0`, `0` hard-gate violations.

### PR-S4 (`v3.4.4`): Add SKY130 Paired Pre/C-PEX & `sar_fft` Cases to `run_pdk_signoff.py`
- **Fixes Gap:** `G5`
- **Target Files:**
  - `benchmarks/external_pdk/testbenches/sky130_sar12_preamp_signoff_tb.ckt.json`
  - `benchmarks/external_pdk/testbenches/sky130_sar12_adc_fft_tb.ckt.json`
  - `benchmarks/external_pdk/run_pdk_signoff.py`
  - `tests/test_v33_pdk_electrical_signoff.py`
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests benchmarks/external_pdk/run_pdk_signoff.py
  PYTHONPATH=src pytest -q tests/test_v33_pdk_electrical_signoff.py
  PYTHONPATH=src python3 benchmarks/external_pdk/run_pdk_signoff.py --out /tmp/cktir_pdk_signoff_verify
  ```
  - Offline signoff report has `all_ok is True`, `len(cases) == 5`, and `sky130_sar12_preamp.pex_bound is True`.

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@a640c7d`) | Target After Plan (`v3.4.4`) |
|---|---|---|
| `benchmarks/external_pdk/manifest.json` circuits | `9` | `15` |
| `SAR_ADC_12bit` pre-layout stdcell subcells passing ERC | `0 / 5` | `5 / 5` |
| `CDAC_12bit` schematic (`aspect_ratio` / `layout_score`) | `21.62` / `0.0` | `<= 4.0` / `>= 75.0` |
| `switches` schematic (`aspect_ratio` / `layout_score`) | `5.36` / `0.0` | `<= 3.5` / `>= 60.0` |
| `run_pdk_signoff.py` cases | `3` | `5` (incl. SKY130 paired PEX + `sar_fft`) |
| Total pytest passing | `235` | `>= 250` |

## 5. Roadmap Handoff & LOC Budget Check
- Projected steady-state `src/cktir/` LOC: `14,561 + ~290 = ~14,851 LOC` (`<= 15,500 LOC` budget, ~650 LOC headroom).
- Zero third-party Python runtime dependency invariant in `src/cktir/` preserved.
