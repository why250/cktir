# SAR12 verification and differential interfaces (proposed v3.7 series)

**Objective** — Make a passing result useful to an engineer deciding whether to accept a circuit edit. Check the excitation, the external pin identities, the actual simulation deck and the saved drawing separately. Keep the 12-bit SAR top visible even when the six component benchmarks pass.

**Measured baseline** — [CktIR main at 9f98602](https://github.com/why250/cktir/tree/9f98602274cc82eca113ba4a1c364ea3af73a7d9) and [Flow main at 8a29600](https://github.com/why250/cktir-flow/tree/8a296007d41c43840f89ff9daa22716e540c381b), Python 3.12. The host has 47 Python files, 13,440 nonblank, non-comment lines and a maximum of 699 per file by `tests/test_v32_architecture_guardrails.py:_nonblank_loc`. Joint local installation gave 246 host passes and 20 skips without ngspice, 54 Flow passes and two isolated bridge passes. [Standalone CI with ngspice](https://github.com/why250/cktir/actions/runs/48981742365/job/150655975303) gave 264 passes and one skip. Both compilers passed 37/37 with zero reported host hard-gate failures.

**Related work** — [Planning standard](improvement-plan-template.md) · [Roadmap through v3.0](roadmap-v2.4-v3.0.md) · [v3.1–v3.3](roadmap-v3.1-v3.3.md) · [SAR12 integration](sar-adc-12bit-benchmark-plan.md) · [RF/PLL corpus](external-rf-pll-benchmark-plan.md) · [Compiler split](schematic-rendering-and-plugin-plan.md). The [Flow repository](https://github.com/why250/cktir-flow) companion proposal is `docs/sar12-routing-and-compatibility-plan.md`. The versions below describe intended milestones. This document implements no changes.

## 1. Code-audited gaps

| ID | Evidence at the pinned revisions | Required outcome |
|---|---|---|
| G1 | `benchmarks/external_pdk/run_pdk_signoff.py:run_signoff` applies edge and swing checks to every paired case. `src/cktir/sim_pex.py:_extract_pex_metrics` produces those fields only for pulsed transients. A test double with two passing AC reports, gain 36 dB and UGBW 150 MHz on both sides failed. Adding irrelevant edge and swing values made it pass. | Judge AC and transient runs by their own measurements. |
| G2 | `run_signoff` in the same file starts with `all_ok=True` and filters out unknown IDs. `_measure_mux_sar_fft` independently indexes rising and falling edges, takes the shorter length and uses configured sample rate. `evaluate_raw_case` requires only eight points plus the spectral bounds. | Reject empty selections, invalid timing and the wrong record before evaluating performance. |
| G3 | `benchmarks/external_pdk/testbenches/sar12/sar_adc_12bit.ckt.json:SAR_ADC_12bit` is an empty macro. `src/cktir/sim.py:run_simulation` receives no DUT replacement from `run_signoff`. The FFT deck contains an empty subcircuit. Even `benchmarks/external_pdk/netlists/sky130_sar12_top_sch.spice:state_machine` is a port-only stub. | Resolve both levels or report the missing implementation. |
| G4 | `src/cktir/import_spice.py:_parse_source_terms` captures `ac_phase`. `src/cktir/backend.py:_format_spice_device` emits only the magnitude. Voltage 180° and current 90° both lost phase in local roundtrips. | Preserve complex excitation including sources with transient terms. |
| G5 | `src/cktir/backend_xschem.py:verify_xschem_extraction` passes `allow_port_rename=True` on both paths. Swapping only INP/INM labels or VBN/VCM_REF in the saved OTA passed geometric extraction. Both failed with fixed port names. | Require port identity on accepted revisions and record the extraction method. |
| G6 | `tests/test_external_pdk_corpus.py:test_external_pdk_sky130_sar12_top_hierarchy_import_svs_and_align` covers import, reimport and ALIGN. `benchmarks/external_pdk/manifest.json:circuits` contains six SAR12 components. Neither exercises the complete top drawing. `src/cktir/schematic/_audit.py:audit_svg_connectivity` reports errors on both SVGs. | Audit the 11-instance top independently and retain failing net names. |
| G7 | `src/cktir/__init__.py:__version__` and `pyproject.toml:project.version` still say 3.3.0, as at e914fce. Only the new revision has `src/cktir/schematic/api.py:API_VERSION`. Flow 0.6.0 fails to import with the earlier host. | Give API v1 a unique, tested package lower bound. |

### Reproduce current behavior

Run from this checkout with `python -m pip install -e ".[dev]" -e ../cktir-flow`. These probes describe the baseline. The modified FFT records below are synthetic. Local probes used neither live foundry models nor native Xschem.

```bash
out=$(mktemp -d)
p=benchmarks/external_pdk
cktir netlist "$p/testbenches/sky130_sar12_adc_fft_tb.ckt.json" -o "$out/sar.sp"
head -n 5 "$out/sar.sp"
python "$p/run_pdk_signoff.py" --live-pdk --strict-live --case sky130_sar12_adcc --out "$out/typo"
echo "Unknown case exit code $?"
printf '%s\n' '* differential input' 'VIN a 0 DC 0.9 AC 1 180' 'R1 a 0 1k' '.ac dec 10 1 1Meg' '.end' > "$out/phase.sp"
cktir import-spice "$out/phase.sp" -o "$out/back"
cktir netlist "$out/back/phase.ckt.json" -o "$out/emitted.sp"
grep '^VIN ' "$out/emitted.sp"
```

Observe the adjacent `.subckt` and `.ends`, the misspelled ID returning an empty array and exit 0, and the missing `180`. For G2 vary the local constants in `tests/test_v33_pdk_electrical_signoff.py:test_v344_sky130_sar12_dual_edge_mux_fft_signoff_verdict` while keeping the case configuration fixed.

| Samples | Tone bin | Generated sample rate | Current verdict | Required verdict |
|---:|---:|---:|---|---|
| 256 | 67 | 1.25 MHz | Pass | Pass as a synthetic control |
| 128 | 13 | 1.25 MHz | Pass | Reject record length |
| 256 | 11 | 1.25 MHz | Pass | Reject frequency |
| 256 | 67 | 625 kHz | Pass | Reject clock period |

### Independent top drawing probe

```bash
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from cktir import compile_schematic, import_spice_file, load_design
from cktir.schematic import audit_svg_connectivity

source = Path("benchmarks/external_pdk/netlists/sky130_sar12_top_sch.spice")
with TemporaryDirectory() as tmp:
    import_spice_file(source, Path(tmp), pdk_profile="sky130")
    design = load_design(Path(tmp) / "sar_adc_12bit.ckt.json")
    assert design.ok and len(design.root.instances) == 11
    for compiler in ("builtin", "flow"):
        page = compile_schematic(design.root, compiler=compiler, solver="grid")
        report = audit_svg_connectivity(page, design.root)
        print(compiler, page.metrics.hard_gates_passed, page.metrics.distant_net_stubs)
        print(report.opens, report.shorts, report.floating_ports)
PY
```

Builtin reported two opens (`C1_P_btm`, `VIN_N`), four short pairs and a floating `RST_Z`. Flow reported four opens and four short pairs including `C2_N_btm` with `VDAC_N`. These observations come from SVG reconstruction. Inspect the actual paths, pin anchors and labels before attributing a fault to the source circuit.

## 2. Execution matrix

Estimates are net additions to production code under `src/cktir`, additional benchmark/test lines and incremental job times. Implementation PRs can be reviewed separately.

| PR | Milestone | Gaps | Depends on | Can overlap | Core LOC | Bench/tests | Risk | CI estimate |
|---|---|---|---|---|---:|---:|---|---|
| V1 | 3.7.0 | G1–G3 | — | V2, V3 | 0 | +180 | High | +3 s |
| V2 | 3.7.0 | G4, G5 | — | V1, V3 | +8 | +95 | High | +2 s, native +60 s |
| V3 | 3.7.0 | G6 | — | V1, V2, Flow F1 | 0 | +85 | Medium | +8 s |
| V4 | 3.7.0 | G6 | V3 | Flow F2 | +30 | +65 | High | +6 s |
| V5 | 3.7.0 | G7 | V1–V4 | V6 development | 0 | +40 | Medium | separate wheel job +45 s |
| V6 | 3.7.1 | G3 | V1, V2 | V3–V5 | 0 | +160 | High | +3 s, live job ≤30 min |

## 3. Sequenced PR specifications

All PRs preserve v0.1/v0.2, 22 MCP tool names, the stdlib-only core, the 37-task denominator and zero existing hard-gate failures. Keep regular jobs under a proposed 120 s after setup. Isolate native and live PDK checks from ordinary CI. Keep private PDKs and vendor tools outside the repository. Entries below specify future tests and options. Run each block from the host root in the paired environment above.

### V1 · Reject invalid records and select checks by analysis

- **Contract (G1–G3)** — In `benchmarks/external_pdk/run_pdk_signoff.py` add `_paired_passes(kind: str, delta: PexDeltaReport) -> bool`. Validate all `--case` IDs before execution. Reject unknown, mixed known/unknown and empty selections with CLI exit 2. An omitted filter selects all cases. Add `required_samples=256`, `expected_bin=67` and `fs_rel_tol=0.001` to the SAR12 case. Keep these settings local to the fixture.
- **Steps** — Require successful simulations and both evaluated spec reports. For AC require finite gain ≥10 dB and UGBW ≥10 MHz for this preamp, sourced from its testbench specs. For the pulsed inverter retain both edges and ≥80% swing. Pair each rising edge with its following falling edge. After startup select the last 256 complete contiguous codes, verify each measured period against 800 ns within the proposed tolerance and compare the detected dominant bin with 67. Never force the bin in the FFT calculation.
- **Limits and risk** — Keep the generic FFT helper usable at other lengths. Do not infer success from an empty result. For an unbound ADC set `live_status="unbound-dut"`, `simulation_ok=false` and `passed=false`. Fail strict live runs. Keep offline structural checks labeled separately. Until V6 supplies a controller, isolate this strict check from the four other cases in the nightly report. Keep the missing binding visible and block a full-suite signoff claim. Preserve failure reports even on a nonzero exit.
- **Done** — All four table verdicts match. Reject a missing interior falling edge, each independently failing pre/PEX report and missing required metrics. Passing AC requires zero synthetic edge fields. Keep the existing transient negative controls.

```bash
ruff check src tests benchmarks/external_pdk/run_pdk_signoff.py
python -m pytest -q tests/test_v26_pex_loop.py tests/test_v33_pdk_electrical_signoff.py
cktir validate --strict benchmarks/external_pdk/testbenches/sky130_sar12_adc_fft_tb.ckt.json
rc=0
python benchmarks/external_pdk/run_pdk_signoff.py --case unknown --out "$(mktemp -d)" || rc=$?
test "$rc" -eq 2
```

### V2 · Preserve phase and pin identity

- **Contract (G4, G5)** — Emit `AC magnitude [phase]` from `dev.params["ac_phase"]` for both V and I in `src/cktir/backend.py`. Extend `verify_xschem_extraction(design: Design, schematic: Path, work_dir: Path, *, require_native: bool = False, allow_port_rename: bool = False) -> SvsResult`. Apply the same flag on both extraction paths. Document the stricter default. Keep the explicit relaxed option for topology exploration.
- **Steps** — Compare phasors after reimport with and without SIN/PULSE terms. Test the original OTA, a removed wire, a width change, INP/INM reversal and VBN/VCM_REF reversal in independent directories. Pin the strict setting in `benchmarks/engineering/run_ota.py:run_ota_workflow` before and after the 20→22 µm matched edit. Use the extraction of that exact revision.
- **Limits and risk** — Preserve omitted phase and internal net renaming. Reject ambiguous external aliases. A missing native binary fails the required native job. Keep geometric tests deterministic without Xschem.
- **Done** — Zero phasor changes for 0°, 90°, 180° and −90° on both source types. Each extractor accepts the original and rejects all four mutations. Both approved revisions pass and the restored Merkle hash matches. Run the last command in the Xschem/ngspice job.

```bash
ruff check src tests benchmarks/engineering/run_ota.py
python -m pytest -q tests/test_cktir_core.py tests/test_v13_specs_and_ledger.py tests/test_v17_dual_track_d4_xschem.py
cktir validate --strict benchmarks/engineering/ota_cmfb_tb.ckt.json
python benchmarks/engineering/run_ota.py --require-native --out "$(mktemp -d)"
```

### V3 · Publish an independent top-level audit

- **Contract (G6)** — Add `benchmarks/external_pdk/audit_sar12_top.py` with `audit_top(source: Path, compiler: str, out_dir: Path) -> dict[str, object]` and CLI `--compiler builtin|flow --out DIR [--strict]`. Write `top.svg` and `audit.json` containing `source_sha256`, `module`, `instances`, `compiler`, `solver`, `opens`, `shorts`, `floating_ports`, `stubs`, `bends`, `hard_gates_passed` and `svg_sha256`. Preserve sorted net names and pairs. Strict mode exits 1 on any violation. Invalid input or missing compiler exits 2 in both modes.
- **Steps** — Use the probe above with grid placement. Require 11 instances, one root and the requested compiler. Record unmeasured checks as unavailable. Test one broken path and a bridge between two known distinct nets in `tests/test_external_pdk_corpus.py`.
- **Limits and risk** — Keep failures observable while V4 and Flow F2 proceed independently. Never count the diagnostic as a 38th passing task. Never let a missing plugin silently select builtin.
- **Done** — Repeated input produces identical SVG bytes and sorted findings for each compiler. Both mutations are detected on a known-good fixture. Archive both reports even when the top fails.

```bash
ruff check src tests benchmarks/external_pdk/audit_sar12_top.py
python -m pytest -q tests/test_external_pdk_corpus.py
cktir bench --suite all --compiler builtin
python benchmarks/external_pdk/audit_sar12_top.py --compiler builtin --out "$(mktemp -d)"
python benchmarks/external_pdk/audit_sar12_top.py --compiler flow --out "$(mktemp -d)"
```

### V4 · Repair builtin routing against the final SVG

- **Contract (G6)** — Preserve `src/cktir/schematic/_compiler.py:compile_schematic` and `ConnectivityAuditReport`. In its routing pass add a private `_candidate_key(report: ConnectivityAuditReport, stubs: int, bends: int) -> tuple[int, int, int]` ordered by total connectivity failures, stubs and bends. Only a candidate with zero violations and passing existing hard gates can be promoted.
- **Steps** — Trace `RST_Z` and `VIN_N` through pin anchors, labels and actual wire segments. Check unrelated pin contacts in `src/cktir/schematic/_routing.py:_route_net_orthogonal`. Evaluate a bounded second route order for conflicted nets. For suspected audit false positives require a minimal reproducer in `tests/test_schematic_compiler.py` with a contrasting true short.
- **Limits and risk** — Reuse existing routing passes and preserve visible terminals. No net-name exceptions or relaxed geometric tolerances. Report the best remaining failure explicitly if both attempts fail.
- **Done** — Zero opens, shorts and floating ports on the top in two identical renders. Make the builtin strict probe required in CI. The paired job adds the Flow strict probe when F2 passes. Retain all 37 existing passes.

```bash
ruff check src tests
python -m pytest -q tests/test_schematic_compiler.py tests/test_external_pdk_corpus.py tests/test_v32_architecture_guardrails.py
cktir bench --suite all --compiler builtin
python benchmarks/external_pdk/audit_sar12_top.py --compiler builtin --strict --out "$(mktemp -d)"
```

### V5 · Publish a tested host version for the plugin

- **Contract (G7)** — Align `pyproject.toml:project.version`, `src/cktir/__init__.py:__version__` and the release tag. Publish `cktir.schematic.api.API_VERSION == 1` under a distinct host version, proposed 3.7.0. Coordinate the actual minimum with Flow F4 before its release.
- **Steps and risk** — In `.github/workflows/ci.yml` build a wheel and install it outside the source tree in a fresh environment. Assert the SDK imports, CLI version, package metadata and both bridge backends with the candidate plugin. Test the host separately with no plugin. Keep the core dependency list empty. Preserve the current development-pair job.
- **Done** — Both bridge tests execute without skips. Each compiler passes 37/37 with the explicit corpus path. A real installation from the wheel resolves API v1 without importing a checkout.

```bash
ruff check src tests
python -m pytest -q tests/test_v32_architecture_guardrails.py tests/test_flow_bridge_integration.py
root=$PWD
tmp=$(mktemp -d)
python -m pip wheel --no-deps . -w "$tmp"
python -m venv "$tmp/env"
"$tmp/env/bin/python" -m pip install "$tmp"/cktir-*.whl
(cd "$tmp" && env -u PYTHONPATH env/bin/python -c 'import cktir, importlib.metadata as md; from cktir.schematic.api import API_VERSION; assert API_VERSION == 1 and cktir.__version__ == md.version("cktir")')
(cd "$tmp" && env -u PYTHONPATH env/bin/cktir bench --suite all --compiler builtin --benchmarks-root "$root/benchmarks")
```

### V6 · Establish a reproducible live SAR12 baseline

- **Contract (G3)** — In the benchmark runner add `--sar12-top PATH` and `--sar12-controller PATH` for approved local implementations. Add `prepare_sar12_deck(tb: str, top: Path, controller: Path) -> str` in `benchmarks/external_pdk/sar12_deck.py`. Record `model_kind`, `unresolved_instances`, `controller_sha256`, final `deck_sha256`, `raw_sha256`, measured clock rate, edge pairs, code vector, spectrum and spec report. Preserve the existing snapshot API.
- **Steps** — Check port order and arity, replace the DUT and controller exactly once, resolve reachable children and confirm the standard-cell model sources. Remove stale absolute includes in the staged copy. Hash the actual deck after directive injection. Require a successful live preamp pre/PEX comparison before the full run. In `.github/workflows/nightly-signoff.yml:nightly-sar-signoff` also persist the existing 16-point generic transistor measurements and verdicts from `tests/test_v21_sar_tran_and_pdk_ci.py:test_live_ngspice_pillar2_sar_adc_transistor_transient_fft`.
- **Limits and risk** — Use pinned open models. Keep behavioral controllers on `functional_equiv`. A missing, empty or duplicate binding, nonconvergence, timeout or invalid clock prevents a passing result. Preserve diagnostic logs. Never adjust specifications to match a run.
- **Done** — Offline tests reject both missing bindings and swapped bus pins. Live evidence requires an implemented controller, 256 valid codes at bin 67 and evaluated ENOB ≥10.5 bits, SNDR ≥65 dB and SFDR ≥72 dB. Report any real miss. Run the final commands only in the pinned PDK environment with the two resolved implementation paths.

```bash
ruff check src tests benchmarks/external_pdk
python -m pytest -q tests/test_v33_pdk_electrical_signoff.py tests/test_v21_sar_tran_and_pdk_ci.py
cktir validate --strict benchmarks/external_pdk/testbenches/sky130_sar12_adc_fft_tb.ckt.json
runner=benchmarks/external_pdk/run_pdk_signoff.py
python "$runner" --live-pdk --strict-live --case sky130_sar12_preamp --out "$(mktemp -d)" &&
python "$runner" --live-pdk --strict-live --case sky130_sar12_adc --out "$(mktemp -d)" \
  --sar12-top "${SAR12_TOP:?set the top deck path}" --sar12-controller "${SAR12_CONTROLLER:?set the controller path}"
```

## 4. Quantitative acceptance dashboard

| Measurement | Baseline | Proposed gate |
|---|---|---|
| Known-good synthetic AC pair / invalid FFT records accepted | 0/1 and 3/3 | 1/1 and 0/3 |
| Unknown ID | Exit 0, no cases | Exit 2 |
| 8-bit SAR and other internal roundtrips | SPICE and Flow RNL each 23/23, five TB waveforms and five options preserved | Keep both 23/23 plus phase tests |
| Swapped OTA interfaces accepted by geometric extraction | 2/2 | 0/2 on each extractor |
| SAR12 top opens / shorts / floating ports | Builtin 2/4/1, Flow 4/4/0 | 0/0/0 each |
| Live ADC evidence | Port-only DUT and controller | Resolved implementations and measured verdict |
| Existing benchmark suite | 37/37 per compiler | 37/37 plus separate strict top checks |

## 5. Roadmap handoff and LOC budget

Start V1 and V2 alongside V3. Flow F1 can reproduce the input immediately. V3 supplies the shared top report for V4 and F2. V5 establishes the version required by F4. Require V6 evidence before claiming live SAR12 performance.

Estimated steady state is **13,440 + 38 = 13,478 core LOC**, leaving 22 lines below the executable 13,500 limit. Every file must stay ≤750 lines. These limits in `tests/test_v32_architecture_guardrails.py:test_core_loc_budget_and_all_module_caps` are stricter than the 15.5k planning ceiling. Reuse existing helpers, measure after every change and remove duplication before expanding core scope. Keep fixture-specific logic in benchmarks. Do not compress code or relax the guardrail to fit an estimate.

## 6. Live container verification notes (`iic-osic-tools` + real PDKs)

Post-merge verification inside `hpretl/iic-osic-tools` (`ngspice-47`, native `xschem`, `/foss/pdks`) established the following environment contracts:

- **Native Xschem extraction**: `XschemBackend` aligns to the upstream `devices/*.sym` `±30` grid, `nmos4.sym`/`pmos4.sym` 4-terminal MOSFETs, `ipin`/`opin`/`iopin` port symbols, wire-endpoint collision avoidance, and `--tcl "set lvs_netlist 1"` extraction.
- **Open-PDK `char_pdk` & live signoff**: Real `$PDK_ROOT` `sky130.lib.spice` characterization requires `.lib ... tt`, micron scaling (`option scale=1u`), and `set skywaterpdk` in `.spiceinit` to avoid >60s model-parsing timeouts; `gf180mcuD` requires `.include design.ngspice` before `.lib sm141064.ngspice typical`.
- **SKY130 `combined` vs `ngspice` discrete bin gap (`SAR_ADC_12bit`)**: Upstream `rnunes2311/SAR_ADC_12bit` (`simulations/simulation/top_level_enob_sim.spice`) targets `libs.tech/combined/sky130.lib.spice` (continuous BSIM4), whereas `iic-osic-tools` ships `libs.tech/ngspice/sky130.lib.spice` (discrete bins). Consequently, untouched upstream snapshots fail `ngspice` bin lookup on `preamplifier` (`sky130_fd_pr__nfet_03v3_nvt` `W=0.5`, gap between `0.42` and `0.70`) and `bootstrap` (`sky130_fd_pr__nfet_05v0_nvt` `W=8 L=0.9 nf=2`). Upstream snapshots are preserved unmodified; additionally, upstream `state_machine_openlane_generated.spice` assembles cleanly via `prepare_sar12_deck` (17 subcircuits, 0 unresolved) and requires `sky130_ef_sc_hd__decap_12.spice` alongside `sky130_fd_sc_hd.spice`.
