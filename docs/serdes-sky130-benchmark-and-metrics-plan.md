# SKY130 5G SerDes Benchmark Onboarding, SPICE Primitive Hardening & High-Speed Metrics Plan (`v4.1.0 – v4.1.3`)

> **Baseline:** `main@dc668e8` (`v4.0.1`, `39` modules in `src/cktir/`, `10,847` non-blank non-comment LOC against the `11,500` LOC hard ceiling — `653` LOC headroom — and `<= 750` LOC per-module cap, `API_VERSION == 2`, `259` pytest passing, `ruff check src tests` clean, `37` entries in `benchmarks/catalog.index.json`, `15` vendored circuits in `benchmarks/external_pdk/manifest.json`, `1` external source / `10` tasks in `benchmarks/external_rf/sources.json`).
> **Objective:** Onboard [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) (MIT license, pinned at `6b55602d6bdc8d7dd6eb177af5ca24cd5ce87e57`) as an on-demand SKY130A 5 Gb/s NRZ SerDes benchmark suite with paired Pre-layout / Magic PEX verification, close the 3 remaining SPICE primitive gaps (`K` mutual inductance, `S` voltage-controlled switch, `B` behavioral source) plus modular primitive-library loading, and port zero-dependency pure-Python NRZ eye, PLL lock screen, and non-uniform tone metrics from `serdes_flow` into `cktir` while staying within the `<= 11,500` LOC ceiling.
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/external-rf-pll-benchmark-plan.md`](external-rf-pll-benchmark-plan.md) · [`docs/sar-adc-12bit-benchmark-plan.md`](sar-adc-12bit-benchmark-plan.md) · [`docs/v4-schematic-handoff-and-core-slimming-plan.md`](v4-schematic-handoff-and-core-slimming-plan.md).

---

## 1. Code-Audited Gaps

Empirical audit executed on `main@dc668e8` against all `118` SKY130A `.spice` netlists in `why250/serdes_sky130@6b55602d6bdc` (`71` pre-layout files under `analog/**/spice/*.spice` and `47` Magic-extracted PEX files under `analog/**/layout/variants/*/*_pex.spice`):
- **Magic PEX (`47` files, `93,564` device/parasitic instances):** `47/47` import cleanly, `0` unresolved statements, `0` ERC errors, and **`47/47` pass 1-WL `check_svs` SPICE → CKT-IR → SPICE roundtrip**.
- **Pre-layout (`71` files):** `71/71` import with `0` ERC errors, with exactly **`42` unresolved statements** (`37× B`, `3× K`, `2× S`) and cross-file references to shared SKY130 wrapper primitives under `analog/common/devices/spice/`.

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Missing `K` (mutual inductor), `S` (voltage-controlled switch), and `B` (behavioral source) SPICE primitives | `src/cktir/model.py:DEVICE_SPECS` (L19–27) defines `res`/`cap`/`ind`/`diode`/`nmos`/`pmos`/`vcvs`/`vccs`/`ccvs`/`cccs` only; `src/cktir/import_spice.py:_parse_spice_element_line` (L331–460) and `src/cktir/backend.py:_format_spice_device` (L68–138) have no handlers for `K`, `S`, or `B`. Across `serdes_sky130` pre-layout netlists this produces all `42` `unresolved` ledger entries: `3× K` (`K_ab La Lb 0.56550` in `hs_tcoil_m5m4_em.spice`, `K12 L1 L2 0.25` in `lc_5g_div2_oct_pdk.spice`, `Kab La Lb {kmut}` in `rx_ctle_shunt_5g_pdk.spice`), `2× S` (`Ssw n_cap n_sw n_ctrl ref sw_hbm` in `hs_io_esd_5g.spice` and `padring_5g_cells.spice`), and `37× B` (`Bg4`/`Bs0` trim/code decoders in `bandgap.spice` and `bias_dist.spice`). | Support `mutual` (`K`), `vswitch` (`S`), and `bsrc` (`B`) in `DEVICE_SPECS`, `import_spice_pdk.py` / `import_spice.py`, `backend.py`, `erc.py`, and `svs.py`, achieving **`0/71` unresolved statements** (`complete=True`) and `100%` 1-WL SVS roundtrip across `K`/`S`/`B` circuits. |
| **G2** | No multi-file primitive-library prepending in `external_rf` runner | `src/cktir/external_fetch.py:run_external_rf_tasks` (L96–199) resolves a single `spice_path` per task and passes it directly to `import_spice_with_ledger`. Modular `serdes_sky130` pre-layout blocks instantiate wrappers (`serdes_nfet`, `serdes_pfet_lvt`, `serdes_cmos_inv`, etc.) defined in `analog/common/devices/spice/{sky130_primitives,sky130_pfet_lvt,cmos_logic,cmos_dff_reset}.spice`, causing `UNRESOLVED_MODULE` on single-file `emit_netlist` / SVS roundtrip. | Add optional `lib_paths: list[str]` at source/task level in `benchmarks/external_rf/sources.json` and concatenate resolved library files before the target netlist in `external_fetch.py:run_external_rf_tasks` so modular pre-layout blocks pass `load_design`, ERC, and 1-WL SVS roundtrip cleanly. |
| **G3** | No SKY130 5G SerDes wireline corpus in `benchmarks/external_rf/sources.json` | `benchmarks/external_rf/sources.json` currently contains only `1` source (`sg13g2_2p4ghz_lc_vco_fpll`, `10` tasks). `cktir` has no wireline SerDes topologies (5G LC-VCO+÷2, SSPD, dual-rate A/B divider, shunt-peaked CTLE, `4→8` PI, Double-Tail slicer, HV18 Kelvin LDO, T-Coil/ESD HS I/O) in its benchmark or PEX-binding corpus. | Onboard `sky130_serdes_5g` (`why250/serdes_sky130@6b55602d6bdc`, MIT, on-demand via `--external-dir` or `--fetch-external` to avoid repo bloat) with `12` curated tasks (`10` paired Pre/Magic-PEX + `2` EM/ESD pre-layout blocks) passing `12/12` import/ERC/SVS and `10/10` PEX binding. |
| **G4** | No high-speed SerDes or PLL lock/tone metrics in `cktir.measure` | `src/cktir/measure.py` (`664` non-blank LOC, `86` LOC below the `750` cap) and `src/cktir/measure_fft.py` (`243` lines) cover AC, DC, Noise, PSRR/CMRR, Step/Pulse, MC Offset, and ADC FFT, but have no NRZ eye diagram (`eye_height`, `eye_width_ui`, `best_phase_ui`), PLL lock screening (`pll_lock_screen`), or adaptive-grid tone extraction (`tone`). `serdes_flow/{eye,pll_lock,spectral}.py` are MIT-licensed and concise (`77`/`64`/`28` lines) but depend on `numpy`/`scipy`. | Add zero-dependency pure-Python `src/cktir/measure_serdes.py` implementing `EyeMetrics`, `PllLockMetrics`, `ToneMetrics`, `measure_nrz_eye`, `measure_pll_lock`, and `measure_tone_nonuniform`, wired via thin CLI/re-export entry points without breaking the `<= 750` LOC/module cap or zero-dep core guardrail. |
| **G5** | No multi-source `external_rf` CI / offline SerDes metric regression gate | `.github/workflows/external-rf-bench.yml` and `tests/test_external_rf_runner.py` only exercise the single SG13G2 source and lack offline unit/regression coverage for `K`/`S`/`B` roundtrip, `lib_paths` assembly, and SerDes eye/PLL-lock measurements. | Extend `test_external_rf_runner.py`, add `tests/test_serdes_primitives_and_metrics.py`, and update `.github/workflows/external-rf-bench.yml` to run both `sg13g2_2p4ghz_lc_vco_fpll` and `sky130_serdes_5g` with `--skip-render` and paired PEX checks. |

---

## 2. Target External SKY130 5G SerDes Benchmark Scope (On-Demand)

All `12` tasks below are resolved from `why250/serdes_sky130` at pinned commit `6b55602d6bdc8d7dd6eb177af5ca24cd5ce87e57` via `--external-dir` or `--fetch-external` (keeping `why250/cktir` free of large upstream netlist trees while respecting `MIT` attribution in `sources.json`):

Shared `lib_paths` for modular pre-layout tasks:
- `analog/common/devices/spice/sky130_primitives.spice`
- `analog/common/devices/spice/sky130_pfet_lvt.spice`
- `analog/common/devices/spice/cmos_logic.spice`
- `analog/common/devices/spice/cmos_dff_reset.spice`

| Task ID | Pre-Layout `spice_path` (`top_module`) | Paired Magic PEX `pex_path` (`pex_module`) | Verification Focus |
|---|---|---|---|
| `sky130_serdes_lc_vco_5g` | `analog/pll/vco_5g/spice/lc_5g_div2_oct_pdk.spice` (`vco5g_lc_div2_oct_pdk`) | `analog/pll/vco_5g/layout/variants/lc_vco_5g_oct_pdk/vco5g_lc_active_div2_oct_pdk_pex.spice` | 5 GHz LC-VCO + quadrature ÷2, `K12` mutual inductor (G1) + PEX binding |
| `sky130_serdes_sspd_5g` | `analog/pll/sspd/spice/sspd_5g_pdk.spice` (`sspd_5g_pdk`) | `analog/pll/sspd/layout/variants/sspd_5g_pdk/sspd_5g_pdk_pex.spice` | `< 80 fs` sub-sampling phase detector Pre/PEX pair |
| `sky130_serdes_div_ab_5g` | `analog/pll/divider/spice/pll_div_ab_5g_v2.spice` (`pll_div_ab_5g_v2`) | `analog/pll/divider/layout/variants/div_ab_5g_v2_pdk/pll_div_ab_5g_v2_pdk_pex.spice` | Dual-rate ÷10 A/B divider hierarchy (12 subckts) + PEX |
| `sky130_serdes_pfd_5g` | `analog/pll/pfd/spice/pfd_sc_prog.spice` (`pfd_5g_prog_pdk`) | `analog/pll/pfd/layout/variants/prog_5g_pdk/pfd_5g_prog_pdk_pex.spice` | Programmable SKY130 stdcell PFD + PEX |
| `sky130_serdes_cp_v5` | `analog/pll/cp/spice/charge_pump_steer_v5_prog.spice` (`cp_5g_prog_pdk`) | `analog/pll/cp/layout/variants/v5_prog_pdk/cp_5g_prog_pdk_pex.spice` | Programmable current-steering CP v5 + PEX |
| `sky130_serdes_lf_5g` | `analog/pll/loop_filter/spice/passive_rc_5g_prog.spice` (`lf_5g_prog_pdk`) | `analog/pll/loop_filter/layout/variants/prog_5g_pdk/lf_5g_prog_pdk_pex.spice` | 3rd-order programmable passive RC loop filter + PEX |
| `sky130_serdes_ctle_5g` | `analog/rx/cmos_rx/spice/rx_ctle_shunt_5g_pdk.spice` (`serdes_rx_ctle_shunt_5g_w3_pdk`) | `analog/rx/cmos_rx/layout/variants/ctle_shunt_5g_w3_pdk/serdes_rx_ctle_active_5g_w3_pdk_pex.spice` | Shunt-peaked CTLE with `Kab` mutual inductor (G1) + PEX |
| `sky130_serdes_pi_v4_5g` | `analog/rx/cmos_rx/spice/rx_pi_4ph_iq_5g_v4.spice` (`serdes_rx_pi_4ph_iq_8ph`) | `analog/rx/cmos_rx/layout/variants/v5g_4ph_v4_pdk/serdes_rx_pi_4ph_5g_pdk_pex.spice` | 2.5 GHz `4→8` I/Q phase interpolator (24 subckts) + PEX |
| `sky130_serdes_slicer_5g` | `analog/rx/cmos_rx/spice/rx_dt_sampler_5g.spice` (`serdes_rx_dt_slicer_5g`) | `analog/rx/cmos_rx/layout/variants/slicer_5g_pdk/serdes_rx_dt_slicer_5g_pdk_pex.spice` | Quarter-rate Double-Tail dynamic sampler + PEX |
| `sky130_serdes_ldo_hv18` | `analog/ldo/spice/pll_supply_hv18_v2_cur.spice` (`serdes_pll_supply_hv18_v2_cur_probe`) | `analog/ldo/layout/variants/v2_cur_kelvin_pdk/serdes_pll_supply_hv18_v2_cur_pdk_pex.spice` | HV18 native-NMOS Kelvin quiet LDO + PEX |
| `sky130_serdes_tcoil_5g` | `analog/io/hs_5g/spice/hs_tcoil_m5m4_em.spice` (`hs_tcoil_m5m4_em`) | — | OpenEMS-extracted `M5/(M4\|\|M3)` bridged T-Coil with `K_ab` (G1) |
| `sky130_serdes_hs_esd_5g` | `analog/io/hs_5g/spice/hs_io_esd_5g.spice` (`hbm_source_2kv`) | — | 2.0 kV HBM ESD testbench & clamp with `Ssw` voltage-controlled switch (G1) |

---

## 3. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. `src/cktir/` Non-Blank LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **S1** | `v4.1.0` | G1 | None | S3 | `+160` (helpers in `import_spice_pdk.py`) | Medium | `+2s` (offline unit tests) |
| **S2** | `v4.1.1` | G2, G3 | S1 | S3 | `+90` (`external_fetch.py` + manifest) | Low | `+2s` offline; `+20s` opt-in fetch |
| **S3** | `v4.1.2` | G4 | None | S1, S2 | `+260` (new `measure_serdes.py` + CLI) | Medium | `+3s` (synthetic waveform tests) |
| **S4** | `v4.1.3` | G5 | S1, S2, S3 | None | `+40` (wiring + workflow/docs) | Low | `+5s` offline; `+35s` opt-in CI |

> **Per-Module Cap Notice:** `tests/test_v32_architecture_guardrails.py` enforces `total_nb <= 11,500` non-blank LOC and `<= 750` non-blank LOC per file. Currently `cli.py` is `706` LOC (`44` headroom), `import_spice.py` is `684` LOC (`66` headroom), and `measure.py` is `664` LOC (`86` headroom). All new SPICE primitive parsers (`K`/`S`/`B`) MUST live in `src/cktir/import_spice_pdk.py` (currently `184` LOC), and all SerDes/PLL measurement kernels MUST live in a dedicated `src/cktir/measure_serdes.py` (`~240` LOC) with only minimal dispatch glue (`<= 15` LOC) in `cli.py` / `measure.py`.

---

## 4. Sequenced PR Specifications

### S1 (`v4.1.0`): Add `mutual` (`K`), `vswitch` (`S`), and `bsrc` (`B`) SPICE Primitives
- **Fixes Gap:** `G1`
- **Target Files:**
  - `src/cktir/model.py`
  - `src/cktir/import_spice_pdk.py`
  - `src/cktir/import_spice.py`
  - `src/cktir/backend.py`
  - `src/cktir/erc.py`
  - `src/cktir/svs.py`
  - `tests/test_import_spice_serdes_primitives.py`
- **Interface & Schema Contracts:**
  - Extend `src/cktir/model.py:DEVICE_SPECS`:
    - `"mutual": KindSpec("mutual", "K", (), ())` — parameters `l1`, `l2`, `k` (or `val` for coupling factor `k`).
    - `"vswitch": KindSpec("vswitch", "S", ("P", "N", "CP", "CN"), ())` — `model` holds switch model name (e.g., `sw_hbm`).
    - `"bsrc": KindSpec("bsrc", "B", ("P", "N"), ())` — `params` holds `"V"` or `"I"` behavioral expression string (preserving parentheses/whitespace verbatim).
  - Add `parse_extended_spice_element(prefix: str, ref: str, tokens: list[str], raw_line: str) -> dict[str, Any] | None` in `src/cktir/import_spice_pdk.py`, invoked from `import_spice.py:_parse_spice_element_line`.
  - Extend `src/cktir/backend.py:_format_spice_device(dev: Device) -> list[str]` to emit:
    - `K<ref> <l1> <l2> <k>`
    - `S<ref> <p> <n> <cp> <cn> <model> [params...]`
    - `B<ref> <p> <n> V=<expr>` (or `I=<expr>`)
  - Update `erc.py` / `svs.py`: allow zero-pin `mutual` devices (`l1`/`l2` verified to exist as inductors in the same module by ERC warning/check) and include `l1`/`l2`/`k` (or `V`/`I` expr) in `svs.py` canonical signatures.
- **Concrete Implementation Steps:**
  1. Register `mutual`, `vswitch`, and `bsrc` in `model.py:DEVICE_SPECS`.
  2. Implement `parse_extended_spice_element` in `import_spice_pdk.py` handling `K`, `S`, and `B` (including `V=(...)` / `I=(...)` expressions with nested parentheses and `{param}` braces).
  3. Wire `_format_spice_device` in `backend.py`, ERC inductor-ref validation in `erc.py`, and SVS fingerprinting in `svs.py`.
  4. Add unit + roundtrip SVS tests covering `hs_tcoil_m5m4_em` (`K`), `lc_5g_div2_oct_pdk` (`K`), `hs_io_esd_5g` (`S`), and `bandgap` (`B`) snippets.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT evaluate arbitrary SPICE `B`-source behavioral expressions inside `cktir/expr.py`; treat them as opaque preserved expression strings.
  - Keep `v0.1` and `v0.2` schemas backward-compatible (all existing circuits remain valid with zero migration required).
  - Keep `src/cktir/import_spice.py <= 720` non-blank LOC.
- **Risk & Mitigation:**
  - **Risk:** `B`-source expressions with spaces inside `V=(floor(trim/16) - ...)` may be split prematurely by whitespace tokenizers.
  - **Mitigation:** Parse `B`-source RHS directly from `raw_line` after the 3rd token (`ref n+ n-`), preserving everything after `V=` / `I=` verbatim.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_import_spice_serdes_primitives.py tests/test_import_spice_rf_pll.py tests/test_v32_architecture_guardrails.py
  ```
  - `K`, `S`, and `B` elements import with `ledger.summary()["unresolved"] == 0` and `check_svs(...).equivalent is True`.
  - All `71` pre-layout `serdes_sky130` files import with `0` unresolved statements (down from `42`).

### S2 (`v4.1.1`): Multi-File `lib_paths` Loader & `sky130_serdes_5g` On-Demand Benchmark Suite
- **Fixes Gap:** `G2`, `G3`
- **Target Files:**
  - `src/cktir/external_fetch.py`
  - `benchmarks/external_rf/sources.json`
  - `tests/test_external_rf_runner.py`
- **Interface & Schema Contracts:**
  - Extend `benchmarks/external_rf/sources.json` (`$schema: "cktir/external_sources/v1"`) with optional `lib_paths: list[str]` on both source and task objects, and optional `pex_top_module: str` when PEX subcircuit name differs from pre-layout `top_module`.
  - Update `run_external_rf_tasks(..., source_ids: Sequence[str] | None = None)` in `src/cktir/external_fetch.py`:
    - Resolve and concatenate each `lib_path` before `spice_path` when invoking `import_spice_with_ledger`.
    - Support selecting a specific source (`--external-source sky130_serdes_5g` or running all sources by default).
  - Add source `"id": "sky130_serdes_5g"` pointing to `https://github.com/why250/serdes_sky130` at commit `6b55602d6bdc8d7dd6eb177af5ca24cd5ce87e57`, `"license": "MIT"`, `"vendoring_allowed": true` (kept on-demand to preserve repo slimness), with the `12` tasks in Section 2.
- **Concrete Implementation Steps:**
  1. Add `lib_paths` resolution and text concatenation in `external_fetch.py:run_external_rf_tasks` while preserving `safe_rel_path` traversal protection.
  2. Add `pex_top_module` support for PEX binding checks where Magic extracts a renamed `_pdk` subcircuit.
  3. Register `sky130_serdes_5g` (`12` tasks, `10` PEX pairs) in `benchmarks/external_rf/sources.json`.
  4. Add offline mock tests in `tests/test_external_rf_runner.py` verifying `lib_paths` concatenation and multi-source filtering.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT commit raw `serdes_sky130` `.spice`, `.gds`, `.mag`, or waveform files into `why250/cktir`.
  - Keep `sg13g2_2p4ghz_lc_vco_fpll` (`10/10` Pass@1) 100% unchanged and passing.
- **Risk & Mitigation:**
  - **Risk:** Concatenating shared `lib_paths` could introduce duplicate `.subckt` names if a netlist already defines a local copy.
  - **Mitigation:** Prepend `lib_paths` before `spice_path` so local definitions override or deduplicate deterministically, and assert `unresolved == 0` and `SVS equivalent == True` per task.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_external_rf_runner.py tests/test_v32_architecture_guardrails.py
  PYTHONPATH=src python -m cktir.cli bench --suite external_rf --skip-render --external-dir /path/to/serdes_sky130
  ```
  - `sky130_serdes_5g` achieves `12/12` import + ERC + 1-WL SVS roundtrip Pass@1 and `10/10` paired Magic PEX binding Pass@1.

### S3 (`v4.1.2`): Zero-Dependency Pure-Python SerDes Eye, PLL Lock & Tone Metrics (`measure_serdes.py`)
- **Fixes Gap:** `G4`
- **Target Files:**
  - `src/cktir/measure_serdes.py` (new, `<= 260` non-blank LOC)
  - `src/cktir/measure.py` (re-export only, `+6` LOC)
  - `src/cktir/cli.py` (thin `measure-serdes` subcommand, `+25` LOC)
  - `tests/test_serdes_primitives_and_metrics.py`
- **Interface & Schema Contracts:**
  - Dataclasses in `src/cktir/measure_serdes.py` (pure Python stdlib `math`/`bisect`/`statistics` only — zero `numpy`/`scipy`):
    - `EyeMetrics(eye_height: float, eye_width_ui: float, best_phase_ui: float, latency_s: float, n_bits: int, passed_mask: bool)`
    - `PllLockMetrics(locked: bool, hold_cycles: int, max_freq_err_ppm: float, max_phase_rms_rad: float, lock_time_s: float | None)`
    - `ToneMetrics(freq_hz: float, amplitude: float, phase_rad: float, dc_offset: float, window_cycles: float)`
  - Public functions:
    - `prbs7(n: int, seed: int = 0x7F) -> list[int]`
    - `measure_nrz_eye(t: Sequence[float], y: Sequence[float], bits: Sequence[int], *, ui: float, t0: float, first_bit: int = 0, n_bits: int | None = None, phases: int = 64, width_threshold: float = 0.0) -> EyeMetrics`
    - `measure_pll_lock(ref_edges: Sequence[float], fb_edges: Sequence[float], *, period: float, window_cycles: int = 32, stride_cycles: int = 8, freq_tol_ppm: float = 500.0, hold_windows: int = 3) -> PllLockMetrics`
    - `measure_tone_nonuniform(t: Sequence[float], y: Sequence[float], *, freq_hz: float, start: float, stop: float) -> ToneMetrics`
  - CLI: `cktir measure-serdes <raw_file> --mode eye|pll-lock|tone --signal <node> [--ui ... --t0 ... --period ... --freq-hz ...] [--json]`
- **Concrete Implementation Steps:**
  1. Port the core signed-eye algorithm from `serdes_flow/eye.py` (MIT) using linear interpolation via `bisect` over sorted time vectors.
  2. Port windowed unwrapped phase-error lock screening from `serdes_flow/pll_lock.py` (MIT) and trapezoid-weighted DFT tone extraction from `serdes_flow/spectral.py` (MIT) using `math.cos`/`math.sin`/`math.atan2`.
  3. Wire re-exports in `measure.py` and thin CLI handler in `cli.py` (keeping `cli.py <= 740` LOC and `measure.py <= 680` LOC).
  4. Add deterministic unit tests in `tests/test_serdes_primitives_and_metrics.py` verifying synthetic 5 Gb/s (`ui=200e-12`) clean & ISI-degraded NRZ eyes, locked vs. slipping PLL edge trains, and non-uniform-grid tone recovery (`<= 1%` error).
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT add `numpy`, `scipy`, or `matplotlib` to `pyproject.toml` core dependencies.
  - Do NOT port `serdes_flow/pnoise.py` full impulse-response fitting or layout `cap_fusion.py` in `v4.1.x` (keep LOC within `<= 11,500` ceiling).
- **Risk & Mitigation:**
  - **Risk:** Pure-Python `bisect` resampling across `> 100k` transient points could be slow if called naively inside a `100`-phase nested loop.
  - **Mitigation:** Pre-sort sample times and use a single linear two-pointer sweep (`O(N + M)` instead of `O(M log N)`), keeping 128-bit × 64-phase eye extraction `< 50 ms` in pure Python.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_serdes_primitives_and_metrics.py tests/test_v32_architecture_guardrails.py
  ```
  - `test_zero_third_party_deps` passes; `cli.py <= 750` LOC; `measure.py <= 750` LOC; `measure_serdes.py <= 300` LOC.
  - Clean 5 Gb/s synthetic NRZ eye (`1.0 Vpp`) reports `eye_height >= 0.95`, `eye_width_ui >= 0.85`; slipping PLL reports `locked is False`.

### S4 (`v4.1.3`): Multi-Source `external_rf` CI & Documentation Closure
- **Fixes Gap:** `G5`
- **Target Files:**
  - `.github/workflows/external-rf-bench.yml`
  - `benchmarks/README.md`
  - `README.md`
  - `CHANGELOG.md`
- **Interface & Schema Contracts:**
  - Add `sky130_serdes_5g` matrix job (or sequential step) in `.github/workflows/external-rf-bench.yml` running `cktir bench --suite external_rf --skip-render --fetch-external` for both `sg13g2_2p4ghz_lc_vco_fpll` and `sky130_serdes_5g`.
- **Concrete Implementation Steps:**
  1. Update `.github/workflows/external-rf-bench.yml` to verify both external sources on `workflow_dispatch` and weekly schedule.
  2. Document `sky130_serdes_5g` benchmark tasks, `K`/`S`/`B` SPICE support, and `cktir measure-serdes` in `benchmarks/README.md`, `README.md`, and `CHANGELOG.md`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT add network-dependent fetches to default PR CI (`pytest -q` must remain 100% offline).
  - Do NOT import Magic, OpenROAD, OpenEMS, or layout-generation scripts from `serdes_sky130`.
- **Risk & Mitigation:**
  - **Risk:** GitHub raw fetch rate limits during weekly CI runs across 22 external tasks.
  - **Mitigation:** Use `--external-cache` directory caching across steps and pinned commit SHAs so repeated files (`lib_paths`) are fetched once per run.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  ```
  - Full offline suite passes (`>= 275` tests, `0` failures); `src/cktir/` total non-blank LOC `<= 11,500`.

---

## 5. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@dc668e8`) | Target After Plan (`v4.1.3`) |
|---|---|---|
| `src/cktir/` non-blank non-comment LOC | `10,847` (`<= 11,500` ceiling) | `~11,397` (`<= 11,500` ceiling, `0` third-party deps) |
| Max non-blank LOC per module | `706` (`cli.py`, cap `<= 750`) | `<= 740` (every module `<= 750`) |
| `serdes_sky130` pre-layout unresolved SPICE statements (`71` files) | `42` (`37× B`, `3× K`, `2× S`) | `0` (`71/71` `complete=True`) |
| `serdes_sky130` Magic PEX 1-WL SVS roundtrip (`47` files, `93,564` inst) | `47/47` (`100%`) | `47/47` (`100%`, regression-locked) |
| `external_rf` benchmark sources / tasks | `1` source / `10` tasks (SG13G2) | `2` sources / `22` tasks (SG13G2 + SKY130 5G SerDes) |
| Paired Pre/PEX external bindings | `5` (SG13G2) | `15` (`5` SG13G2 + `10` SKY130 SerDes) |
| Pure-Python SerDes / PLL signoff metrics | `0` | `3` (`measure_nrz_eye`, `measure_pll_lock`, `measure_tone_nonuniform`) |
| Offline `pytest -q` pass count | `259` | `>= 275` (`0` failures, `ruff` clean) |

---

## 6. Roadmap Handoff & LOC Budget Check

- **Projected LOC Budget:** `10,847` (baseline) `+ 160` (S1) `+ 90` (S2) `+ 260` (S3) `+ 40` (S4) = **`11,397` non-blank LOC**, remaining **`103` LOC below** the `11,500` hard ceiling in `tests/test_v32_architecture_guardrails.py` with **zero** third-party runtime dependencies.
- **Architecture Boundary Preserved:** Physical layout generation (`analog/layout/`, `verification/layout/`), OpenROAD digital PnR (`digital/pnr/`), OpenEMS 3D EM (`verification/em/`), and 2D FVM IR/EM remain strictly inside `why250/serdes_sky130`; `why250/cktir` consumes only SPICE/PEX netlists and pure-Python waveform signoff algorithms.
- **Downstream Unlock:** S1 (`K`/`S`/`B`) and S3 (`measure_serdes.py`) directly unblock future `v4.2+` live `ngspice` closed-loop SerDes CTLE/TX-FFE eye-opening optimization via `workbench_opt.py` and `cktir-flow` schematic rendering of mutual-inductor RF/SerDes blocks.
