# External RF/PLL On-Demand Benchmark & SPICE Importer Hardening Plan (`v3.3.2 – v3.3.4`)

> **Baseline:** `main@626b478` (`44` modules in `src/cktir/`, `14,415` raw lines / `12,679` non-blank LOC against the `13,500` non-blank LOC hard ceiling and `750` non-blank LOC per-module cap, `232` pytest passing, `22` in-house non-TB circuits + `9` vendored `external_pdk` circuits = `31` benchmark circuits with `0` hard-gate violations).
> **Objective:** Onboard [`why250/SG13G2_2.4GHz_LC_VCO_FPLL`](https://github.com/why250/SG13G2_2.4GHz_LC_VCO_FPLL) (fork of `Manimohan05/SG13G2_2.4GHz_LC_VCO_FPLL`, pinned at `dd4be9d800bd`) as a **non-vendored, on-demand / local-directory external RF & Fractional-N PLL benchmark** (respecting its undeclared upstream license), while fixing the real IHP SG13G2 SPICE dialect, nested `.subckt`, EM macromodel (`F`/`H`), and RF passive pin-parsing bugs uncovered by auditing its 10 SPICE netlists and 5 `magic_RC` PEX extractions.
> **Related Docs:** `docs/improvement-plan-template.md`, `docs/external-pdk-corpus-plan.md`, `docs/hardening-improvement-plan.md`, `docs/roadmap-v3.1-v3.3.md`.

## 1. Code-Audited Gaps

Empirical audit performed by running `cktir`'s 4-gate pipeline (`import_spice_with_ledger` → `load_design` / ERC → `emit_netlist` + `check_svs` → `compile_schematic` + `export_align_constraints`) against all 10 `spice/*.spice` files in `why250/SG13G2_2.4GHz_LC_VCO_FPLL@dd4be9d800bd`:

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Nested `.subckt` silently clobbers enclosing module | `src/cktir/import_spice.py:import_spice_with_ledger` (L558–591) stores the active subcircuit in a single scalar `cur_subckt` instead of a stack. Xschem emits `**** begin user architecture code` containing nested `.subckt` definitions (e.g., `.subckt 4nH_INDUCTOR` inside `.subckt LC_VCO` in `LC_VCO.spice`, and `.subckt DSM_N_FREQ_DIV` + stdcells inside `.subckt LC_VCO_FPLL` in `LC_VCO_FPLL.spice`). Entering the inner `.subckt` overwrites `cur_subckt`: `LC_VCO.spice` silently drops `lc_vco.ckt.json` (emitting only `4nh_inductor.ckt.json`), and `LC_VCO_FPLL.spice` drops its 6-block top hierarchy and fails G2 re-import with `IMPORT_NOT_FOUND`. | Replace scalar `cur_subckt` with a `subckt_stack: list[dict[str, Any]]` (matching `.ends [name]` properly) so both outer and nested `.subckt` modules are emitted losslessly and pass 1-WL SVS roundtrip (`100%` module preservation). |
| **G2** | Missing `F`/`H` (CCCS/CCVS) import & `vctrl` roundtrip for EM rational macromodels | `src/cktir/import_spice.py:_PREFIX_TO_KIND` (L15) and `_parse_spice_element_line` (L462–465) parse `E`/`G` (`vcvs`/`vccs`) only. `4nH_INDUCTOR.spice` (OpenEMS FDTD vector-fitted macromodel) fails import with `ValueError` on `Fi1 0 ni1 Vam1 50` and `Fi2 0 ni2 Vam2 50`. Meanwhile `src/cktir/backend.py:_format_spice_device` (L121–124) always synthesizes a new `V_SENSE_<ref>` voltage source instead of referencing an existing `vctrl=<vsrc>` when present, which would break 1-WL SVS roundtrip on `4nH_INDUCTOR.spice`. | Map `"F": "cccs"` and `"H": "ccvs"` in `import_spice.py` (`F<name> <n+> <n-> <vname> <gain>` → `cccs (n+ n-) <gain> vctrl=<vname>` or 4-pin sense form), and update `backend.py:_format_spice_device` to emit `<name> <n+> <n-> <vctrl> <gain>` directly when `vctrl` is set, achieving `complete=True` and `SVS equivalent=True` on `4nH_INDUCTOR.spice`. |
| **G3** | 3/4-terminal `R`/`C`/`L` RF PDK passive pin & model corruption | `src/cktir/import_spice.py:_parse_spice_element_line` (L421–441) hardcodes 2 nets (`p, n = tokens[1], tokens[2]`) for `R`/`C`/`L` elements and assigns `val_toks[0]` to `md=` and `val_toks[1]` to `val`. On IHP SG13G2 `LC_VCO_NOIND.spice`, `CC1 OUTn OUTp sub! rfcmim w=21.9e-6 ...` is corrupted to `cap (OUTn OUTp) rfcmim md=sub!`, and 4-terminal varactor `CC2 OUTp VCTRL OUTn sub! sg13_hv_svaricap w=9.74u l=0.8u Nx=7` is corrupted to `cap (OUTp VCTRL) sub! md=OUTn` (silently dropping `sg13_hv_svaricap` and losing pins `OUTn`/`sub!`). | Recognize multi-terminal `R`/`C`/`L` PDK passives (`rfcmim`, `cap_cmim`, `sg13_hv_svaricap`, `rppd`, `rhigh`, `ntap1`, `ptap1`) via `_resolve_pdk_primitive`: preserve the real model in `md=<model>`, bind 3rd/4th substrate/control pins cleanly (e.g., `SUB=sub!` / `CTRL=VCTRL` or multi-pin passive form), and preserve exact SPICE re-emission + SVS equivalence. |
| **G4** | No non-vendored / on-demand external benchmark runner for unlicensed or private repos | `src/cktir/bench.py:_run_external_pdk_tasks` (L148) and `src/cktir/cli.py:_cmd_bench` (L493) only read vendored netlists committed under `benchmarks/external_pdk/`. Because `Manimohan05/SG13G2_2.4GHz_LC_VCO_FPLL` has `license: null` on GitHub, its `.spice` files **must not** be committed into Apache-2.0 `cktir`. | Add a metadata-only manifest (`benchmarks/external_rf/sources.json`, `$schema: "cktir/external_sources/v1"`) and zero-dep `src/cktir/external_fetch.py` supporting `--external-dir DIR` (local/private clone) and opt-in `--fetch-external --external-cache DIR` (pinned commit SHA + SHA-256 check), integrated into `cktir bench --suite external_rf` with Kpex/Magic RC PEX binding checks (`pex/*/magic_RC/*.pex.spice`). |
| **G5** | Tap-heavy RF block schematic aspect-ratio cliff & missing opt-in external RF CI | Running `compile_schematic` on `BANDGAP_REF.spice` (53 devices, 29 `res` incl. `ntap1`/`ptap1`) scores `6.0` with `aspect_ratio=13.62`; `LC_VCO_NOIND.spice` (26 devices, 12 `ntap1`/`ptap1` substrate taps) scores `49.2` with `aspect_ratio=8.11`. No workflow exists to run on-demand `external_rf` verification without polluting PR CI. | Group/fold substrate tap resistors (`ntap1`/`ptap1`) cleanly during schematic compilation (or auto-decompose when `> 40` devices), lifting `LC_VCO_NOIND` `layout_score >= 70.0` (`AR <= 4.5`) and `BANDGAP_REF` decomposed blocks `>= 70.0`; add a `workflow_dispatch` + weekly `.github/workflows/external-rf-bench.yml` workflow. |

## 2. Target External RF/PLL Benchmark Scope (Non-Vendored)

All files below are fetched **on-demand** from `why250/SG13G2_2.4GHz_LC_VCO_FPLL` at pinned commit `dd4be9d800bd5c466d709e9b814459eb9a9308cf` (or read from a user-supplied `--external-dir`), and are **never committed** to `why250/cktir`:

| Task ID | Upstream Path | PEX Pair (`magic_RC`) | Verification Focus |
|---|---|---|---|
| `sg13g2_charge_pump` | `spice/CHARGE_PUMP.spice` | `pex/CHARGE_PUMP_V2__CHARGE_PUMP/magic_RC/CHARGE_PUMP.pex.spice` | Cascode current-steering CP, `ntap1`/`ptap1` taps, `-5.8%` UP/DN mismatch MC signoff target |
| `sg13g2_loop_filter` | `spice/LOOP_FILTER.spice` | `pex/LOOP_FILTER__LOOP_FILTER/magic_RC/LOOP_FILTER.pex.spice` | 3rd-order passive on-chip loop filter (`rppd` + `cap_cmim`, `m=16`/`m=4`) |
| `sg13g2_phase_freq_det` | `spice/PHASE_FREQ_DET.spice` | `pex/PHASE_FREQ_DET__PHASE_FREQ_DET/magic_RC/PHASE_FREQ_DET.pex.spice` | SG13G2 stdcell PFD (`sg13g2_dfrbp_2`, `sg13g2_nand2_2`) hierarchy + PEX binding |
| `sg13g2_bandgap_ref` | `spice/BANDGAP_REF.spice` | `pex/BANDGAP_REF__BANDGAP_REF/magic_RC/BANDGAP_REF.pex.spice` | 53-device BGR with `current_mirror`, `diff_pair`, `resistor_ladder`, `tail_source` |
| `sg13g2_lc_vco_noind` | `spice/LC_VCO_NOIND.spice` | `pex/LC_VCO_NOIND__LC_VCO_NOIND/magic_RC/LC_VCO_NOIND.pex.spice` | Cross-coupled LC-VCO core + `rfcmim` (3-pin) + `sg13_hv_svaricap` (4-pin) + PEX freq-shift check |
| `sg13g2_lc_vco` | `spice/LC_VCO.spice` | — | Nested `.subckt 4nH_INDUCTOR` inside `LC_VCO` (G1 regression) |
| `sg13g2_4nh_inductor` | `spice/4nH_INDUCTOR.spice` | — | OpenEMS rational macromodel with `Fi1`/`Fi2` CCCS + `Gi`/`Ga` VCCS (G2 regression) |
| `sg13g2_pfd_cp_lf` | `spice/PFD_CP_LF.spice` | — | 3-block analog/mixed-signal PLL forward path hierarchy |
| `sg13g2_dsm_freq_div` | `spice/DSM_N_FREQ_DIV.spice` | — | 542-instance synthesized digital stdcell divider stress test (`sg13g2_decap_8`, `_200_/Y` nets) |
| `sg13g2_lc_vco_fpll` | `spice/LC_VCO_FPLL.spice` | — | Full 2,491-line mixed-signal 2.4 GHz Fractional-N PLL top-level with nested `.subckt` blocks |

## 3. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. `src/` Non-Blank LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-RF1** | `v3.3.2` | G1, G2, G3 | None | None | `+180` (with helper split to keep `import_spice.py <= 750`) | Medium | `+2s` (offline unit tests) |
| **PR-RF2** | `v3.3.3` | G4 | PR-RF1 | None | `+210` (`external_fetch.py` + `bench.py`/`cli.py` wiring) | Low | PR `+2s` (offline mock); opt-in net `~15s` |
| **PR-RF3** | `v3.3.4` | G5 | PR-RF2 | None | `+70` (tap-resistor folding / layout tuning) | Low | PR `+1s`; Nightly/Manual `+30s` |

> **Per-Module Cap Notice:** `tests/test_v32_architecture_guardrails.py` enforces `total_nb <= 13,500` non-blank LOC and `<= 750` non-blank LOC per module. Currently `src/cktir/import_spice.py` is `667` non-blank LOC (`83` LOC headroom) and `src/cktir/cli.py` is `672` non-blank LOC (`78` LOC headroom). PR-RF1 will extract PDK passive/controlled-source helper tables into `src/cktir/import_spice_pdk.py` (~120 non-blank LOC) so `import_spice.py` stays comfortably `< 650` non-blank LOC.

## 4. Sequenced PR Specifications

### PR-RF1 (`v3.3.2`): Fix Nested `.subckt` Stack, `F`/`H` (CCCS/CCVS) Import & Multi-Terminal RF Passives
- **Fixes Gaps:** `G1`, `G2`, `G3`
- **Target Files:**
  - `src/cktir/import_spice.py`
  - `src/cktir/import_spice_pdk.py` (new focused helper module for PDK primitive tables & multi-pin passive parsing)
  - `src/cktir/backend.py`
  - `tests/test_import_spice_rf_pll.py`
- **Interface & Schema Contracts:**
  - Preserve existing public signatures of `import_spice_with_ledger`, `import_spice_text`, `import_spice_file`, and `emit_netlist`.
  - Controlled-source IR contract:
    - `Fi1 0 ni1 Vam1 50` → `cccs (0 ni1) 50 vctrl=Vam1` (and `H` → `ccvs (n+ n-) <gain> vctrl=<vname>`).
    - `backend.py:_format_spice_device` emits `Fi1 0 ni1 Vam1 50` directly when `dev.params.get("vctrl")` is present (falling back to existing 4-pin `V_SENSE_<ref>` synthesis when `vctrl` is absent).
  - Multi-terminal `R`/`C`/`L` PDK passive IR contract:
    - `CC1 OUTn OUTp sub! rfcmim w=21.9e-6 l=21.9e-6 wfeed=10.0e-6` → `cap (OUTn OUTp SUB=sub!) md=rfcmim w=21.9u l=21.9u wfeed=10.0e-6`.
    - `CC2 OUTp VCTRL OUTn sub! sg13_hv_svaricap w=9.74u l=0.8u Nx=7` → `cap (OUTp OUTn CTRL=VCTRL SUB=sub!) md=sg13_hv_svaricap w=9.74u l=800n Nx=7` (preserving pin order on SPICE re-emission so `check_svs` roundtrip is exact).
- **Concrete Implementation Steps:**
  1. Refactor `import_spice_with_ledger` (L558–591) from scalar `cur_subckt` to `subckt_stack: list[dict[str, Any]]`. On `.subckt <name>`, push a new frame; on `.ends [name]`, pop and finalize the top frame (emitting it into `modules`) while resuming the parent frame if `subckt_stack` is non-empty. Also update Pass 1 (`subckt_ports` collection, L513–530) to collect nested `.subckt` signatures accurately.
  2. Add `"F": "cccs"` and `"H": "ccvs"` to `_PREFIX_TO_KIND` and parse `F`/`H` lines (`<ref> <p> <n> <vname> <gain>`) in `_parse_spice_element_line`; update `backend.py:_format_spice_device` (L121–124) and `model.py`/`parser.py` validation (if `cccs`/`ccvs` allows 2-pin + `vctrl=<vsrc>` form alongside 4-pin form) so `emit_netlist` → re-import → `check_svs` is strictly lossless.
  3. Extract PDK primitive registry into `src/cktir/import_spice_pdk.py` and add SG13G2 RF passive definitions (`rfcmim`: 3-pin `P N SUB`, `sg13_hv_svaricap`: 4-pin `G1 CTRL G2 SUB`, `ntap1`/`ptap1`: 2-pin `P N` with `md=ntap1`/`ptap1`). Update `prefix in ("R", "C", "L")` in `_parse_spice_element_line` (L421–441) to inspect trailing non-`=` tokens against `_resolve_pdk_primitive` before assuming a 2-pin scalar value.
  4. Add offline unit tests in `tests/test_import_spice_rf_pll.py` using minimal synthetic SPICE fixtures (nested `.subckt`, `Fi`/`Gi` 2-port rational network, `rfcmim` + `sg13_hv_svaricap` + `ntap1`/`ptap1`) verifying lossless ledger, ERC, SPICE re-emission, and 1-WL `check_svs`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT copy any files from `SG13G2_2.4GHz_LC_VCO_FPLL` into `cktir`.
  - Do NOT add third-party runtime dependencies; keep all `src/cktir/*.py` modules `<= 750` non-blank LOC and total `<= 13,500` non-blank LOC.
  - Preserve 100% backward compatibility with existing 4-pin `cccs`/`ccvs` declarations and all `232` existing pytest cases.
- **Risk & Mitigation:**
  - **Risk:** Relaxing `cccs`/`ccvs` pin count for 2-pin `vctrl=` form could accidentally weaken pin-count validation on malformed 4-pin `cccs`/`ccvs` devices.
  - **Mitigation:** Require either `4` positional pins `(P N CP CN)` OR `2` positional pins `(P N)` **plus** explicit `vctrl=<ref>` referencing an existing `vsrc` in the same module (checked in ERC).
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_import_spice_rf_pll.py tests/test_import_spice_pdk.py tests/test_external_pdk_corpus.py tests/test_v32_architecture_guardrails.py
  ```
  - `100%` of synthetic nested `.subckt`, `F`/`H` CCCS/CCVS, and 3/4-pin SG13G2 RF passive fixtures pass `complete == True`, `ERC errors == 0`, and `check_svs().equivalent == True`.
  - `test_v32_architecture_guardrails.py` passes (`total_nb <= 13,500`, max module `<= 750`).

---

### PR-RF2 (`v3.3.3`): Add On-Demand / Local External Benchmark Fetcher & `external_rf` Suite
- **Fixes Gap:** `G4`
- **Target Files:**
  - `benchmarks/external_rf/sources.json` (metadata-only manifest; zero upstream SPICE files)
  - `src/cktir/external_fetch.py` (new stdlib-only on-demand fetcher & local-dir resolver)
  - `src/cktir/bench.py`
  - `src/cktir/cli.py`
  - `tests/test_external_rf_runner.py`
- **Interface & Schema Contracts:**
  - `benchmarks/external_rf/sources.json` (`$schema: "cktir/external_sources/v1"`):
    ```json
    {
      "$schema": "cktir/external_sources/v1",
      "sources": [
        {
          "id": "sg13g2_2p4ghz_lc_vco_fpll",
          "repo": "https://github.com/why250/SG13G2_2.4GHz_LC_VCO_FPLL",
          "upstream": "https://github.com/Manimohan05/SG13G2_2.4GHz_LC_VCO_FPLL",
          "commit": "dd4be9d800bd5c466d709e9b814459eb9a9308cf",
          "license": "UNSPECIFIED_DO_NOT_VENDOR",
          "pdk": "ihp_sg13g2",
          "tasks": [
            {
              "id": "sg13g2_charge_pump",
              "spice_path": "spice/CHARGE_PUMP.spice",
              "top_module": "CHARGE_PUMP",
              "pex_path": "pex/CHARGE_PUMP_V2__CHARGE_PUMP/magic_RC/CHARGE_PUMP.pex.spice",
              "expected_motifs": ["cascode"]
            }
          ]
        }
      ]
    }
    ```
  - `src/cktir/external_fetch.py`:
    - `resolve_external_source(source: Mapping[str, Any], *, external_dir: Path | None = None, cache_dir: Path | None = None, fetch: bool = False, timeout_s: float = 15.0) -> Path | None`
    - Security invariants: only `https://raw.githubusercontent.com/` (or explicitly allowed HTTPS host) when `fetch=True`; reject `..` path traversal in manifest paths; optional `sha256` verification per file; return `None` cleanly (never fail offline CI) when `external_dir` is absent and `fetch=False`.
  - `src/cktir/bench.py` & CLI:
    - `run_benchmark_suite(suite: str = "all", ..., external_dir: str | Path | None = None, external_cache: str | Path | None = None, fetch_external: bool = False)`
    - `cktir bench --suite external_rf [--external-dir DIR | --fetch-external --external-cache DIR] --format md|json`
- **Concrete Implementation Steps:**
  1. Create metadata-only `benchmarks/external_rf/sources.json` enumerating all 10 SPICE modules + 5 `magic_RC` PEX pairs from `why250/SG13G2_2.4GHz_LC_VCO_FPLL@dd4be9d800bd` with `"license": "UNSPECIFIED_DO_NOT_VENDOR"`.
  2. Implement `src/cktir/external_fetch.py` using stdlib `urllib.request`, `hashlib`, and `pathlib`:
     - If `external_dir` is provided, read directly from `external_dir/<rel_path>` (supports private/local clones with zero network access).
     - Else if `fetch=True`, download pinned files from `raw.githubusercontent.com/<owner>/<repo>/<commit>/<rel_path>` into `<cache_dir>/<source_id>/<commit[:12]>/` with atomic writes and SHA-256 verification.
     - Else skip gracefully with `skipped_reason="external_source_not_fetched"`.
  3. Wire `suite="external_rf"` into `src/cktir/bench.py` (running the 4-gate check + `bind_pex_netlist` check whenever `pex_path` is present, and skipping single-sheet schematic on `> 60`-instance synthesized digital blocks like `DSM_N_FREQ_DIV` while still gating import + ERC + SVS + ALIGN).
  4. Expose `--external-dir`, `--external-cache`, and `--fetch-external` on `cktir bench` in `src/cktir/cli.py` (keeping `cli.py <= 750` non-blank LOC).
  5. Add offline tests in `tests/test_external_rf_runner.py` (mock local directory, path-traversal rejection, SHA-256 mismatch rejection, graceful offline skip) plus an `@pytest.mark.external_net` opt-in test for live on-demand fetch.
- **Non-Goals & Compatibility Guardrails:**
  - Default `pytest -q` and `cktir bench --suite all` remain **100% offline** (zero network calls unless `--fetch-external` or `-m external_net` is explicitly passed).
  - Zero upstream `.spice` or `.sch` files committed to `why250/cktir`.
- **Risk & Mitigation:**
  - **Risk:** GitHub rate-limiting or transient network errors during on-demand fetch.
  - **Mitigation:** Cache downloaded files by `<source_id>/<commit[:12]>/` so repeated runs are 100% offline after the first fetch, and support `--external-dir` for pre-cloned local directories.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_external_rf_runner.py tests/test_v32_architecture_guardrails.py
  # Live on-demand verification (local/manual):
  cktir bench --suite external_rf --fetch-external --format md
  ```
  - Offline suite passes `100%` in `< 2s` with zero network traffic.
  - Live `cktir bench --suite external_rf --fetch-external` achieves `10/10` lossless SPICE import (`complete == True`), `10/10` ERC clean, `10/10` 1-WL SVS roundtrip (`svs_clean_rate == 1.0`), and `5/5` `magic_RC` PEX bindings green.

---

### PR-RF3 (`v3.3.4`): RF Substrate-Tap Schematic Folding & Opt-In Nightly/Manual `external_rf` CI
- **Fixes Gap:** `G5`
- **Target Files:**
  - `src/cktir/schematic.py` (or `src/cktir/schematic_layout.py`, whichever owns passive/tap row placement)
  - `.github/workflows/external-rf-bench.yml` (manual `workflow_dispatch` + weekly cron; never runs on PRs)
  - `tests/test_schematic_rf_taps.py`
- **Interface & Schema Contracts:**
  - Preserve `compile_schematic(mod: Module, ...) -> CompiledSchematic` signature and all existing hard-gate thresholds.
  - Workflow inputs: `workflow_dispatch` with optional `ref` override, running `cktir bench --suite external_rf --fetch-external --format md` and uploading the markdown/JSON report as a workflow artifact (zero upstream files committed).
- **Concrete Implementation Steps:**
  1. In schematic placement, detect rail-tied substrate tap resistors (`res` with `md` in `{"ntap1", "ptap1", "subc"}` connected strictly between power/substrate rails) and fold them into a compact dedicated bottom/rail-strip row instead of stretching the horizontal signal chain.
  2. Add offline regression tests in `tests/test_schematic_rf_taps.py` verifying that a synthetic 12-tap LC-VCO topology achieves `hard_gates_passed == True`, `aspect_ratio <= 4.5`, and `layout_score >= 70.0` (up from `49.2` / `AR 8.11`), and that a 53-device tap-heavy BGR partitions cleanly (`split_motif_count == 0`, block scores `>= 70.0`).
  3. Add `.github/workflows/external-rf-bench.yml` (`workflow_dispatch` + weekly schedule) running `cktir bench --suite external_rf --fetch-external` and asserting `svs_clean_rate == 1.0` and `spice_import_complete_rate == 1.0`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT degrade any of the `31` existing `analog_ip` + `sar_adc` + `external_pdk` benchmark scores (`0` hard-gate violations preserved).
  - Do NOT trigger network fetches during regular PR CI (`ci.yml`).
- **Risk & Mitigation:**
  - **Risk:** Moving tap resistors to a dedicated rail strip could cause wire crossings with main signal nets if a tap shares an internal well net (e.g., `NW` / `NWa`).
  - **Mitigation:** Only fold taps whose terminals are exclusively supply/well/substrate rails (degree-1 well nets or supply nets), and verify `connectivity_shorts == 0` on every test.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  ```
  - All existing `232+` tests stay green, `LC_VCO_NOIND` `layout_score >= 70.0` (`AR <= 4.5`), `BANDGAP_REF` decomposed blocks `>= 70.0`, and `test_v32_architecture_guardrails.py` passes.

## 5. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@626b478`) | Target After Plan (`v3.3.4`) |
|---|---|---|
| `SG13G2_2.4GHz_LC_VCO_FPLL` lossless SPICE import (`10` files) | `7/10` (`4nH_INDUCTOR` fails `F`; `LC_VCO` & `LC_VCO_FPLL` clobbered) | **`10/10` (`100%`)** |
| `SG13G2_2.4GHz_LC_VCO_FPLL` 1-WL SVS roundtrip (`10` files) | `6/10` (`LC_VCO_FPLL` fails `IMPORT_NOT_FOUND`) | **`10/10` (`100%`)** |
| `LC_VCO_NOIND` `rfcmim` / `sg13_hv_svaricap` pin & model fidelity | Corrupted (`md=sub!`, `sg13_hv_svaricap` dropped) | **100% lossless (`md=rfcmim`, `md=sg13_hv_svaricap`, 3/4 pins intact)** |
| `magic_RC` PEX binding checks (`5` blocks) | `0/5` (not wired) | **`5/5` (`100%`)** |
| `LC_VCO_NOIND` single-sheet schematic score / AR | `49.2` / `AR 8.11` | **`>= 70.0` / `AR <= 4.5`** |
| Vendored unlicensed upstream files in `cktir` | `0` | **`0` (strictly non-vendored)** |
| `src/cktir/` non-blank LOC / max module / runtime deps | `12,679` / `672` / `0 deps` | **`<= 13,150` (`<= 13.5k` cap) / `<= 750` / `0 deps`** |

## 6. Roadmap Handoff & LOC Budget Check
- **Downstream Unlocks:**
  - Enables a clean `cktir` + `iic-osic-tools` RF signoff showcase (running `cktir`'s multi-objective PVT+MC Pareto optimizer on `CHARGE_PUMP`'s `-5.8%` UP/DN mismatch and `LC_VCO_NOIND`'s post-layout frequency shift without vendoring upstream files).
  - Unblocks `cktir-flow` SVG / `RNL 0.4` side-by-side comparison against hand-drawn Xschem RF schematics (`LC_VCO`, `CHARGE_PUMP`, `PFD_CP_LF`).
- **LOC Budget Check:**
  - Current `src/cktir/` non-blank LOC: `12,679`.
  - Projected steady-state after PR-RF1 (`+180`) + PR-RF2 (`+210`) + PR-RF3 (`+70`): **`~13,139` non-blank LOC** (`361` LOC below the `13,500` hard ceiling), with every module `<= 750` non-blank LOC and **zero** third-party Python runtime dependencies.
