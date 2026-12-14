# SerDes PEX simulation, PLL lock windows and RF regression checks (proposed v4.3.0–v4.3.1)

**Objective** — Use the same validated PEX replacement in the benchmark and simulator, evaluate PLL lock over the requested record, and detect new regressions in a partially passing corpus. Exercise the resulting path on one SKY130 loop filter. This proposal defines four follow-up PRs. Section 1 is reproducible today. Section 3 describes future checks.

**Measured baseline** — [CktIR 4.2.0 at 7e9c8f6](https://github.com/why250/cktir/tree/7e9c8f6e64121b355859e7b0e208459962549152) with [Flow 0.8.1 at 38f13e3](https://github.com/why250/cktir-flow/tree/38f13e3906b2802407ad00249cc9e14c285d03b0), Python 3.12. The host has 40 Python files and 11,437 nonblank, non-comment lines. The paired environment without ngspice gave 253 host passes and 20 skips, plus 68 Flow passes. [Standalone host CI with ngspice](https://github.com/why250/cktir/actions/runs/49203057349/job/151364861052) recorded 245 passes and 27 skips. All 37 rendered cases passed. The independent SAR12 top audit found zero opens, short pairs and floating ports, with 53 stubs.

**Related work** — [Authoring standard](improvement-plan-template.md) · [Roadmap](roadmap-v2.4-v3.0.md) · [RF/PLL corpus](external-rf-pll-benchmark-plan.md) · [SKY130 SerDes](serdes-sky130-benchmark-and-metrics-plan.md) · [v4.2 checks](pex-serdes-verification-plan.md) · [SAR12 top audit](sar12-verification-and-interface-plan.md#independent-top-drawing-probe). CktIR owns these four changes. Flow supplies the existing rendering checks.

## 1. Code-audited gaps

| ID | Evidence on `main@7e9c8f6` | Acceptance goal |
|---|---|---|
| G1 | `src/cktir/external_fetch.py:run_external_rf_tasks` passes two names to `src/cktir/sim_pex.py:bind_pex_netlist`. `src/cktir/sim.py:run_simulation` and `src/cktir/sim_pex.py:run_pex_delta` pass only the target. | All eight validated replacements reach a dry-run deck without editing any source. |
| G2 | `src/cktir/cli.py:_cmd_measure_serdes` sends time bounds only to tone measurement. `src/cktir/measure_serdes.py:measure_pll_lock` defaults to the last observed edge. | A quiet tail and a short user window both prevent a false lock. |
| G3 | `.github/workflows/external-rf-bench.yml:external-rf-bench` ignores both CLI exit codes and asserts only the schema. `src/cktir/external_fetch.py:run_external_rf_tasks` drops `PexInterfaceError.reason`. | Detect a new failure even when the total number of passes stays constant. |
| G4 | `src/cktir/external_fetch.py:run_external_rf_tasks` stops at structural checks. `src/cktir/backend.py:_format_spice_device` gives two-terminal modeled capacitors a `C` prefix on the schematic side of the filter. | Verify the intended device calls and capture a reproducible pair of loaded AC responses. |

### Pinned corpus and binding evidence

The 43 input files were cached from the two revisions in the [manifest](../benchmarks/external_rf/sources.json) at SG13G2 `dd4be9d800bd` and SKY130 `6b55602d6bdc`. Both runs returned exit 1 with 15/22 passing. With Flow, eight measured pages passed and 14 were skipped by manifest. With `--skip-render`, zero pages were measured and the hard-gate rate was `null`. Seven tasks request no PEX. Of the 15 that do, eight pass interface checks and seven are correctly rejected.

| Probe | Task IDs | Observation |
|---|---|---|
| Different block names, compatible pins | `sky130_serdes_lc_vco_5g`, `sky130_serdes_div_ab_5g`, `sky130_serdes_pi_v4_5g`, `sky130_serdes_slicer_5g` | All four raise `missing_subckt` in dry-run with auto selection or either name alone. A temporary same-name control recovers all four. |
| Arity mismatch | `sg13g2_charge_pump`, `sg13g2_loop_filter`, `sg13g2_bandgap_ref`, `sky130_serdes_ctle_5g`, `sky130_serdes_ldo_hv18` | 7→6, 4→3, 4→3, 9→11 and 15→13 pins respectively. |
| Name or order mismatch | `sg13g2_phase_freq_det`, `sg13g2_lc_vco_noind` | One possible ground alias and one permutation. The VCO accepts a complete explicit map and rejects an incomplete map. |
| Regression control | `sky130_serdes_sspd_5g` | Swapping `clkp` and `clkn` in a disposable copy reduced passes to 14/22 and verified bindings to seven. The report still satisfied the workflow's schema check. |

Reproduce the name mismatch and the lock-window failure from the repository root with the host installed. Both probes use temporary files and require no PDK.

```bash
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from cktir import emit_netlist, load_design
from cktir.sim import run_simulation
from cktir.sim_pex import PexInterfaceError, bind_pex_netlist

d = load_design("benchmarks/analog_ip/01_five_t_ota.ckt.json")
deck = emit_netlist(d, backend="spice")
target, source = d.root.name, d.root.name + "_layout"
with TemporaryDirectory() as tmp:
    p = Path(tmp) / "layout.spice"
    p.write_text(deck.replace(target, source))
    bind_pex_netlist(deck, p, target_subckt=target, pex_subckt=source)
    try:
        run_simulation(d, mode="dry-run", work_dir=tmp, pex_path=p, pex_subckt=target)
    except PexInterfaceError as exc:
        print(exc.reason)  # missing_subckt
PY
```

```bash
python - <<'PY'
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as tmp:
    p = Path(tmp) / "clock.raw"
    for cutoff, stop in [(3200, "640e-9"), (5121, "200e-9")]:
        with p.open("w") as f:
            print("Title: clocks\nPlotname: Transient Analysis\nFlags: real", file=f)
            print("No. Variables: 3\nNo. Points: 5121\nVariables:", file=f)
            print("0 time time\n1 v(out) voltage\n2 v(ref) voltage\nValues:", file=f)
            for i in range(5121):
                v = 1.8 if i < cutoff and i % 32 >= 16 else 0.0
                print(f"{i}\t{i * 1.25e-10:.15e}\n\t{v}\n\t{v}", file=f)
        r = json.loads(subprocess.check_output([
            "cktir", "measure-serdes", str(p), "--mode", "pll-lock", "--signal", "out",
            "--ref-signal", "ref", "--period", "4e-9", "--hold", "320e-9", "--stop", stop,
        ]))
        print(stop, r["status"], round(r["hold_s"] * 1e9))
PY
```

On v4.2 the two outputs are `locked` for 384 ns and 608 ns respectively. Both clocks stop at 400 ns in the first 640 ns capture. The second clock pair runs continuously, but the requested 200 ns cannot establish a 320 ns hold. Passing the same explicit stops to the Python API gives `missing_reference_tail` and `insufficient_hold_record`.

## 2. Execution matrix

| PR | Target | Gap | Depends on | Can run alongside | Net core LOC | Tests, bench and CI LOC | Risk | Estimated CI impact |
|---|---|---|---|---|---:|---:|---|---|
| R1 | v4.3.0 · P0 | G1 | None | R2, R3 | +15 | +125 | High | +2 s |
| R2 | v4.3.0 · P0 | G2 | None | R1, R3 | +8 | +95 | High | +2 s |
| R3 | v4.3.0 · P1 | G3 | None | R1, R2 | +2 | +175 | Medium | +1 s plus separate RF job |
| R4 | v4.3.1 · P1 | G4 | R1, R3 | R2 and fixture design | +4 | +240 | High | +2 s plus separate live job |

Shared gates for every PR apply to the default suite after dependency setup. Keep the core standard-library-only, preserve v0.1/v0.2 inputs and schematic API v2, and aim for ≤120 s on the paired runner. Preserve 37/37 rendered cases with zero hard-gate violations and the clean SAR12 top audit. Use synthetic data in ordinary CI. Keep external downloads and live simulation in separate jobs with 10 and 30 minute ceilings respectively.

## 3. Sequenced PR specifications

Run these checks from a development install at the repository root. Each PR also runs `PYTHONPATH=src python -m pytest -q` and `cktir bench --suite all --compiler flow` in the paired environment. New files and options below belong to their respective implementation PRs. For the optional corpus checks, set `CKTIR_RF_CACHE` to the populated cache directory. R4 live checks also need `PDK_ROOT` with SKY130A installed.

### R1 · Carry both subcircuit names through simulation

**G1 · v4.3.0.** Extend the keyword-only arguments of `src/cktir/sim.py:run_simulation` (returns `SimResult`), `src/cktir/sim_pex.py:run_pex_delta` (returns `PexDeltaReport`) and `src/cktir/workbench.py:WorkbenchKernel.sim` and `sim_pex` (return dictionaries). Keep `pex_subckt: str = ""` as the schematic target. Add `pex_source_subckt: str = ""` for the extracted block. Leave the low-level binder signature intact.

1. Translate manifest `top_module` to the simulation target and manifest `pex_subckt` to the simulation source. In preflight and post-layout execution call `bind_pex_netlist(deck, pex_path, target_subckt=pex_subckt, pex_subckt=pex_source_subckt, port_map=pex_port_map)`. Keep the pre-layout deck untouched.
2. In `src/cktir/cli.py:_cmd_sim` and `_cmd_pex_delta` add `--pex-source-subckt` and clarify `--pex-subckt` help. Forward the optional string in both MCP schemas and `src/cktir/mcp_server.py:_dispatch_tool` for `cktir_sim` and `cktir_sim_pex`. Reuse the existing Python map semantics. No new mapping syntax.
3. Require an explicit target and file with a nonempty source. Preserve existing auto selection, same-name and `_pex` fallback when the source is omitted. A wrong explicit source must fail before either simulation. Test two candidate blocks with different bodies so choosing the wrong one cannot pass a header-only assertion.

**Risk and boundary** — A valid pin list can still select the wrong circuit. Match the bound body and ordered terminals to the low-level result in both paths. Retain the seven rejections on unchanged inputs. Never guess aliases, edit upstream files or treat a dry-run as electrical evidence.

```bash
ruff check src tests
PYTHONPATH=src python -m pytest -q tests/test_v26_pex_loop.py tests/test_external_rf_runner.py tests/test_v10_workbench_gmid_mcp.py
cktir sim --help | grep -F -- --pex-source-subckt
cktir pex-delta --help | grep -F -- --pex-source-subckt
PYTHONPATH=src python benchmarks/external_rf/check_bindings.py --external-cache "$CKTIR_RF_CACHE"
```

**Done** — Use synthetic fixtures for CLI, MCP and runner-spy tests. The new opt-in `check_bindings.py` replays the 15 binding requests from the pinned cache, compares actual dry-run bodies and reasons, and exits 0 only with 8/8 matching replacements and 7/7 expected rejections at this baseline. Reject a missing cache. Share the inventory with R3 when available.

### R2 · Respect the PLL observation window

**G2 · v4.3.0.** In `src/cktir/cli.py:_cmd_measure_serdes` pass `start` and `stop` in seconds to the existing `measure_pll_lock(ref_edges, fb_edges, *, period, start=None, stop=None, ...) -> PllLockMetrics` in `src/cktir/measure_serdes.py`. Keep the direct edge-only API defaults for callers that lack a waveform.

1. Distinguish omitted bounds from explicit zero. For PLL mode default to `t[0]` and `t[-1]`. Preserve tone's default start of zero and existing eye behavior. Require finite `t[0] <= start < stop <= t[-1]`. Invalid bounds produce exit 2 with a diagnostic.
2. Extract edges on the full record, then apply the existing reference interval `(start, stop]` and feedback lookback. Do not credit time before the requested start. Keep JSON fields `locked`, `assessed`, `status`, `hold_s`, `hold_start_s` and the existing diagnostics. A valid measurement returns exit 0 even when unlocked.
3. Add CLI versus direct-API comparisons to `tests/test_serdes_primitives_and_metrics.py` at 250 MHz, 0.9 V threshold and 320 ns hold. Repeat the stopped-pair test with the stop omitted.

**Risk and boundary** — Cropping samples first loses interpolation context. Preserve the existing edge, tolerance and phase logic. A late common stop must remain visible even if every earlier cycle matched.

```bash
ruff check src tests
PYTHONPATH=src python -m pytest -q tests/test_serdes_primitives_and_metrics.py
cktir measure-serdes --help | grep -F -- --stop
```

**Done** — Rerun the section 1 clock probe. For a 640 ns record, healthy clocks lock, reference-only or dual stop at 400 ns gives `missing_reference_tail` and feedback-only stop gives `missing_feedback_tail`. Both `[0, 200]` ns and `[440, 640]` ns on clean data give `insufficient_hold_record` with `assessed=false`. All six cases must agree with explicit-bound API results. Reject reversed, nonfinite and out-of-record bounds.

### R3 · Gate changes against named RF failures

**G3 · v4.3.0.** Add optional `pex_reason: str | null` to v2 task records in `src/cktir/external_fetch.py:run_external_rf_tasks`, populated from `PexInterfaceError.reason`. Add `benchmarks/external_rf/regression-baseline.json` with `schema_version=1`, source ID → full commit, and task ID → `{pex_status, pex_reason, render_status}` for the no-render job. Use the seven IDs in section 1 with exactly five `arity_mismatch`, one `port_name_mismatch` and one `port_order_mismatch`.

1. Change `.github/workflows/external-rf-bench.yml` to capture one JSON run and its exit code. Render Markdown from that JSON with `src/cktir/bench.py:format_bench_markdown`. Retain artifact upload on failure.
2. Add `benchmarks/external_rf/check_regression.py` with `check(report: dict, baseline: dict, manifest: dict, bench_exit: int) -> list[str]`. Require the pinned sources, v2 schema, exactly 22 distinct expected IDs, zero skipped tasks, and successful import, ERC, motif and SVS checks for each. Verify per-task PEX flags and recompute counts, including 14 manifest skips, eight flag skips, zero measured gates and a null rate.
3. Accept exit 1 only when it matches the actual failing tasks and every failure is an allowed ID/reason pair. Allow a documented mismatch to become verified and passing. Require exit 0 for 22/22. Reject all other exit codes, missing or malformed reports, changed reasons, new mismatches and equal-count substitutions. Return 1 for a regression and 2 for invalid inputs. Print the actual pass count alongside the regression verdict.

**Risk and boundary** — A stale allowance can mask a later relapse. Remove resolved entries in the fixing PR. Require review for any source or allowance change. Never regenerate the baseline inside CI, change `cktir bench` exit semantics or publish a partially passing run as 100%.

```bash
ruff check src tests benchmarks/external_rf
PYTHONPATH=src python -m pytest -q tests/test_external_rf_runner.py tests/test_external_rf_regression.py
out=$(mktemp -d)
rc=0
cktir bench --suite external_rf --skip-render --fetch-external --external-cache "$CKTIR_RF_CACHE" \
  --format json -o "$out/rf.json" || rc=$?
python benchmarks/external_rf/check_regression.py --report "$out/rf.json" --bench-exit "$rc" \
  --baseline benchmarks/external_rf/regression-baseline.json --markdown "$out/rf.md"
```

**Done** — The pinned 15/22 and a synthetic 16/22 recovery pass the comparison. The 14/22 SSPD mutation, an equal-count swap, duplicate or absent IDs, a reason change, an unrelated ERC failure on an allowed task, a missing report and a simulated crash all fail. Run these negative tests offline.

### R4 · Run a loaded SKY130 filter before and after extraction

**G4 · v4.3.1.** Start with `sky130_serdes_lf_5g`. The [programmable RC filter](https://github.com/why250/serdes_sky130/blob/6b55602d6bdc8d7dd6eb177af5ca24cd5ce87e57/analog/pll/loop_filter/spice/passive_rc_5g_prog.spice) has the same `lf_5g_prog_pdk` name and six ordered pins (`vctrl_cp vctrl rz_sel0 rz_sel1 vdd vss`) on both sides. Dry-run produced 49 and 288 lines of standalone SPICE. Neither deck contained a driven testbench. No live result is claimed here.

1. Check all six `sky130_fd_pr__cap_mim_m3_1` instances. The source and extracted deck use `X` calls, while the emitted schematic contains `C_Xci_m0` through `C_Xci_m3`, `C_Xcp` and `C_Xc3`. Verify the selected model definition. Preserve imported subcircuit calls, pins and dimensions in `src/cktir/backend.py:_format_spice_device` when that definition is a subcircuit. Cover ideal capacitors and primitive models separately. Avoid device-name special cases in core.
2. Add `benchmarks/external_rf/run_sky130_lf.py` with `run_case(cache: Path, pdk_root: Path | None, out: Path, *, strict_live: bool) -> dict`. Build a common wrapper around the R1 decks. Use TT, 27 °C, VDD 1.8 V, VSS 0 V, `rz_sel[1:0]=10`, 210 fF on `vctrl` and a 0.9 V DC, AC 1 V ideal source at `vctrl_cp`. Sweep 10 kHz–2 GHz at 100 points/decade. Compare `20 log10 |V(vctrl)/V(vctrl_cp)|` using `src/cktir/raw_parser.py:RawFile.find_plot` on the AC plot. Interpolate in log frequency without extrapolation.
3. Write `report.json` with `$schema=cktir/sky130_lf/v1`, `task_id`, `status`, `reason`, source commit, input and deck SHA-256 values, model revision, simulator version, bias, load and sweep. Include `pre` and `post` records with `gain_10k_db`, `gain_250m_db`, `gain_500m_db`, `f3db_hz` and signed post-minus-pre deltas. Define `f3db_hz` as the first downward crossing 3 dB below each trace's 10 kHz gain. Retain logs and traces in the run directory.
4. Run twice in a designated PDK job separate from default CI. `--dry-run` may emit `prepared` with null measurements. `--strict-live` requires real ngspice and model files. Use `invalid` and exit 2 on missing prerequisites, mismatched model calls, solver failure, missing crossing or nonfinite samples. Use `failed` and exit 1 for a valid measurement outside limits. Only `passed` returns 0 in strict mode.

**Risk and boundary** — An ideal voltage source clamps the charge-pump node. This test isolates the loaded output path. It cannot establish charge-pump transimpedance, PLL stability, spur suppression or full-link signoff. Keep the same wrapper, models and solver options for both runs. Diagnose discrepancies from retained traces before changing any limits. Do not commit fetched decks, models or raw traces.

```bash
ruff check src tests benchmarks/external_rf
PYTHONPATH=src python -m pytest -q tests/test_external_rf_runner.py tests/test_external_pdk_corpus.py tests/test_sky130_lf.py
cktir sim --help | grep -F -- --pex-subckt
out=$(mktemp -d)
python benchmarks/external_rf/run_sky130_lf.py --external-cache "$CKTIR_RF_CACHE" --dry-run --out "$out/preflight"
for run in 1 2; do
  python benchmarks/external_rf/run_sky130_lf.py --external-cache "$CKTIR_RF_CACHE" \
    --pdk-root "$PDK_ROOT" --strict-live --out "$out/live-$run" || exit $?
done
```

**Done** — Require 6/6 intended MIM calls on each side and two successful pre/post pairs. Proposed screening limits for this fixture are ±0.5 dB from unity at 10 kHz on both traces, ≤3 dB absolute pre/post change at each high-frequency probe and ≤20% relative change in `f3db_hz` from pre-layout. Require repeatability within 0.01 dB and 0.1% in frequency on the same setup. Review these proposed limits before the first run. They are independent of upstream PLL specifications.

## 4. Quantitative acceptance dashboard

| Metric | v4.2.0 baseline | Proposed gate |
|---|---|---|
| Verified interfaces reaching a dry-run deck | 4/8 | 8/8, including all four distinct names |
| Original incompatible interfaces blocked | 7/7 | 7/7 on unchanged inputs |
| False locks in the two section 1 probes | 2/2 | 0/2, all six CLI cases agree with Python |
| External RF tasks | 15/22 pass, extra failure escapes schema check | Zero new failing IDs or reasons, zero unexecuted tasks |
| RF hard gates | Flow 8/8, no-render N/A | Preserve both denominators |
| Loaded filter evidence in this audit | Zero live pairs, 0/6 schematic MIM calls retain `X` | 6/6 per side and two repeatable live pairs |
| Paired schematic suite and separate SAR12 audit | 37/37, zero connectivity violations | Preserve both |
| Core size | 11,437 lines, largest file 745 | ≤11,500 total, ≤750 per file |

## 5. Roadmap handoff and LOC budget

R1 makes each verified replacement reproducible in the simulator. R2 lets downstream PLL benches trust the observation interval. R3 protects the pinned corpus while individual mismatches are resolved. R4 supplies a measured reference before broader SerDes simulation work. Keep device fixtures and regression policy in the benchmark tree.

The projected net change is 29 core lines, yielding **11,466** with 34 lines of headroom under `tests/test_v32_architecture_guardrails.py:test_core_loc_budget_and_all_module_caps`. This is stricter than the 15.5k planning ceiling. `cli.py` has five lines free, so share the PEX argument definitions and reclaim duplication before adding flags. Check the guardrail in every PR. Preserve public re-exports and zero third-party runtime dependencies.

```bash
PYTHONPATH=src python -m pytest -q tests/test_v32_architecture_guardrails.py
```
