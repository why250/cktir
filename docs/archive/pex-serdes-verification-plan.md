# PEX interfaces, SerDes measurements and benchmark evidence (proposed v4.2)

**Objective** — Protect an engineer from simulating a replacement with the wrong pin order, accepting an eye measurement over the wrong bits or treating an unrendered page as verified. This is an implementation plan. The commands in section 1 reproduce current behavior. Section 3 defines acceptance checks for follow-up PRs.

**Measured baseline** — [CktIR 4.1.0 at baf0c41](https://github.com/why250/cktir/tree/baf0c41b1d46405c7f9c4927d84d5a5acd272483) with [Flow 0.8.0 at 8b69637](https://github.com/why250/cktir-flow/tree/8b69637ab99610194577dfe6e65426bc79c4c4c0), Python 3.12. The host has 40 Python files, 11,279 nonblank, non-comment lines and a largest module of 739 lines (`cli.py`). Local paired run without ngspice gave 246 passes and 20 skips. [Standalone CI with ngspice](https://github.com/why250/cktir/actions/runs/49193527836/job/151334044957) gave 238 passes and 27 skips. The rendered suite passed 37/37 with Flow. The separate SAR12 top audit found zero opens, short pairs and floating ports, with 53 stubs.

**Related plans** — [Authoring standard](improvement-plan-template.md) · [Earlier roadmap](roadmap-v2.4-v3.0.md) · [RF/PLL corpus](external-rf-pll-benchmark-plan.md) · [SKY130 SerDes](serdes-sky130-benchmark-and-metrics-plan.md) · [SAR12 verification](sar12-verification-and-interface-plan.md) · [API v2 handoff](v4-schematic-handoff-and-core-slimming-plan.md). Flow owns the paired test migration in `why250/cktir-flow/docs/api-v2-regression-plan.md`. The host owns electrical binding, measurements and the meaning of benchmark results.

## 1. Code-audited gaps

| ID | Exact evidence | Consequence |
|---|---|---|
| G1 | `src/cktir/sim_pex.py:bind_pex_netlist` replaces a block by name. `src/cktir/external_fetch.py:run_external_rf_tasks` infers binding success from a comment. Its SVS check uses the deck before binding. | A changed positional interface can still earn `pex_bound=true` and `passed=true`. |
| G2 | `src/cktir/cli.py:_cmd_measure_serdes` calls `raw.values(raw.scale_name())`. `src/cktir/raw_parser.py:RawFile` exposes `plots` and `find_plot`. Data belongs to `RawPlot.data`. | All three CLI modes exited 1 on parseable transient files. `tests/test_serdes_primitives_and_metrics.py` exercises Python functions directly. |
| G3 | `src/cktir/measure_serdes.py:measure_nrz_eye` shortens the bit count to reserve latency. With no covered candidate it can still evaluate at zero latency. `_interp_sorted` repeats endpoints outside the record. | A requested 40-bit check evaluated 24 bits and missed the last eight inverted bits. A four-UI capture also passed as eight bits. |
| G4 | `src/cktir/bench.py:run_benchmark_suite`, `_run_external_pdk_tasks` and `src/cktir/external_fetch.py:run_external_rf_tasks` set the gate true when rendering is bypassed. `src/cktir/bench.py:format_bench_markdown` prints the resulting rate. | All 12 SerDes entries skip schematic compilation yet the reported hard-gate rate is 100%. |

### PEX interface inventory

Measured using [the pinned manifest](../benchmarks/external_rf/sources.json), SG13G2 `dd4be9d800bd` and SKY130 `6b55602d6bdc`. All 22 structural tasks passed, including 15 bindings. For each binding, compare the ordered formal terminals of the **emitted** target and the **returned** replacement after joining continuation lines, folding case and removing parameter declarations. No live PEX simulation was performed.

| Cases | Observed interface change | Classification |
|---|---|---|
| SG13G2 charge pump, loop filter, bandgap | 7→6, 4→3, 4→3. Each drops `sub!`. | Missing terminal |
| SKY130 CTLE | 9→11. The extracted active core adds `lp_mid` and `ln_mid`. | Different boundary |
| SKY130 LDO | 15→13. The probe wrapper exposes `fb_return` and `fb_input`. | Different boundary |
| SG13G2 LC VCO without inductor | `fout vctrl vbgr vdd gnd outn outp` becomes `outp outn fout vctrl vbgr gnd vdd`. | Same set, different order |
| SG13G2 phase-frequency detector | Fourth terminal changes from `gnd` to `vss`. | Possible alias, requires evidence |
| Other eight SKY130 bindings | Same names in the same order | Header match only |

The counts describe interface evidence. They cannot establish layout equivalence, physical correctness or signoff. Reproduce the smallest failure without fetching the external corpus.

```bash
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from cktir.sim_pex import bind_pex_netlist

original = ".subckt DUT p n\nR1 p n 1k\n.ends DUT\nX1 a b DUT\n.end\n"
with TemporaryDirectory() as tmp:
    p = Path(tmp) / "dut.spice"
    for pins in ("p n", "n p", "p n tap"):
        p.write_text(f".subckt DUT {pins}\nR1 p n 1k\n.ends DUT\n")
        deck, _ = bind_pex_netlist(original, p, target_subckt="DUT")
        print(next(s for s in deck.splitlines() if s.startswith(".subckt")),
              "X1 a b DUT" in deck, "[cktir-pex]" in deck)
PY
```

### Measurement controls

Use a Python 3.12 environment at the host root with `python -m pip install -e ".[dev]" -e ../cktir-flow`. The following synthetic examples require no simulator.

```bash
python - <<'PY'
import math, subprocess, tempfile
from pathlib import Path
from cktir.measure_serdes import measure_nrz_eye, prbs7

ui = 200e-12
bits = prbs7(40)
t = [i * ui / 16 for i in range(641)]
y = [(bits[min(i // 16, 39)] - 0.5) * (-1 if i // 16 >= 32 else 1) for i in range(len(t))]
for opts in ({}, {"max_latency": 0.0}):
    print(measure_nrz_eye(t, y, bits, ui=ui, t0=0, n_bits=40, **opts).to_dict())

with tempfile.TemporaryDirectory() as tmp:
    raw = Path(tmp) / "tone.raw"
    lines = ["Title: tone", "Date: test", "Plotname: Transient Analysis", "Flags: real",
             "No. Variables: 2", "No. Points: 513", "Variables:",
             "\t0\ttime\ttime", "\t1\tv(out)\tvoltage", "Values:"]
    for i in range(513):
        lines.extend([f" {i}\t{i * 125e-12:.15e}", f"\t{0.4 * math.cos(math.pi*i/16):.15e}"])
    raw.write_text("\n".join(lines) + "\n")
    cp = subprocess.run(["cktir", "measure-serdes", str(raw), "--mode", "tone",
                         "--signal", "v(out)", "--freq-hz", "250000000"], capture_output=True, text=True)
    print(cp.returncode, (cp.stderr or cp.stdout).strip().splitlines()[-1])
PY
```

At the baseline the eye returns `(24, true)` with default search and `(40, false)` for zero latency. The tone CLI reports `AttributeError` on `RawFile.values`. Separate valid eye, PLL and tone controls returned an open eye, lock and 0.4 V amplitude through the Python APIs.

## 2. Execution matrix

Budgets estimate net nonblank host lines and extra CI time after setup. Version labels are proposed.

| PR | Target | Gaps | Depends on | Parallel work | Core LOC | Risk | CI impact |
|---|---|---|---|---|---:|---|---|
| E1 | 4.2.0 | G1 | — | E2, E3 | +80 | High | +3 s, external +30 s |
| E2 | 4.2.0 | G2 | — | E1, E3 | +26 | High | +5 s |
| E3 | 4.2.0 | G3 | — | E1, E2 | +25 | High | +2 s |
| E4 | 4.2.0 | G4 | E1 receipt fields | Flow T1–T2 | +42 | Medium | +4 s |

## 3. Sequenced PR specifications

All four PRs keep the v0.1/v0.2 input grammar, API v2, the zero-dependency core and Flow ownership of rendering. Require 37/37 on the rendered suite with no reported hard-gate violations. Keep the SAR12 strict audit clean. Target ≤120 s per regular host job after dependency installation, with external retrieval in a separate job. Keep upstream netlists out of new fixtures. Commands below specify the acceptance environment for each implementation PR.

### E1 · Validate the replacement interface before modifying a deck

- **Contract (G1)** — In `src/cktir/sim_pex.py` extend `bind_pex_netlist(netlist: str, pex_spice_path: str | Path, *, target_subckt: str = "", pex_subckt: str = "", port_map: Mapping[str, str] | None = None) -> tuple[str, str]`. Preserve the success tuple. Define `PexInterfaceError(ValueError)` with `reason`, `expected_ports` and `actual_ports`. Optional `pex_port_map` in `benchmarks/external_rf/sources.json` maps schematic names to extracted names for one task.
- **Steps** — Parse logical headers including continuations and parameters. Reject duplicate definitions, malformed or empty replacements and duplicate terminals. Accept exact ordered matches by default. For any rename or permutation require an explicit, complete bijection. Emit the PEX formals in schematic order using their mapped names, preserving body references and reconciling the closing name. Verify actual positional connectivity with asymmetric loads and a differential-pair reversal. Exercise both `src/cktir/sim.py:run_simulation` and `src/cktir/sim_pex.py:run_pex_delta` before simulation.
- **Boundary and risk** — Never infer substrate ties, drop probe pins or equate GND and VSS globally. A core and its wrapper may have different boundaries. Require an audited adapter or matching subcircuit for each arity mismatch. Keep the original sources unchanged. Report `pex_status` as `not_requested`, `verified`, `interface_mismatch`, `missing` or `invalid`. Preserve `pex_bound` as null for no request and true only after validation. A comment cannot authorize a pass.
- **Done** — All 15 bindings have a recorded disposition. Before approved mappings, the eight matching headers advance to the remaining checks and seven differences are rejected. A mapped permutation must preserve every actual-to-formal connection. No task requiring a rejected binding may pass. Keep all 22 tasks visible. Verify the rejection count separately from the electrical pass rate. Run the last command with the pinned external inputs available in the on-demand job. A nonzero exit is expected while unresolved cases remain.

```bash
ruff check src tests
python -m pytest -q tests/test_v26_pex_loop.py tests/test_external_pdk_corpus.py tests/test_external_rf_runner.py
cktir bench --suite external_pdk --compiler flow
cktir bench --suite external_rf --skip-render --fetch-external --external-cache "$(mktemp -d)" --format json
```

### E2 · Exercise the installed SerDes CLI on transient data

- **Contract (G2)** — Add `read_transient_series(raw: RawFile, signals: Sequence[str]) -> tuple[list[float], dict[str, list[float]]]` in `src/cktir/measure.py`. Select one transient plot using `RawFile.find_plot` and read `time` and the requested signals from the same `RawPlot.data`. Use `_find_var_series` for bare names and `v(name)`. Keep the three existing modes and result dataclass fields.
- **Steps** — Replace the invalid access in `src/cktir/cli.py:_cmd_measure_serdes`. Validate equal lengths, strictly increasing finite times, finite real values, required PLL reference and consistent windows. Use the existing argparse error path for invalid input, with exit 2, stderr diagnostics and no traceback. Emit valid JSON and exit 0 on a completed measurement, even for a valid unlocked PLL. Keep scientific pass/fail explicit in JSON.
- **Limits and risk** — No simulator dependency or new raw format. Never choose an operating point as the transient plot. Reject ambiguous multiple transient plots until the caller can select one. Keep CLI code thin.
- **Done** — In `tests/test_serdes_primitives_and_metrics.py` run the actual CLI in subprocesses against synthetic eye, PLL and 250 MHz tone records. Require three successful, parseable results matching the Python APIs, including 0.4 V tone amplitude within 1 µV. Cover an OP followed by transient, missing signal, missing reference, invalid time order and an uncovered tone window. Repeat on an isolated wheel.

```bash
ruff check src tests
python -m pytest -q tests/test_serdes_primitives_and_metrics.py tests/test_v32_architecture_guardrails.py
cktir measure-serdes --help
```

### E3 · Evaluate exactly the requested eye interval

- **Contract (G3)** — Preserve `measure_nrz_eye` and `EyeMetrics`. For explicit `n_bits` use exactly that many symbols. For `None` use the complete suffix after `first_bit`. Preserve the selected bit IDs across every latency and phase trial. Return `n_bits` equal to the requested count or raise `ValueError` for insufficient coverage.
- **Steps** — Restrict the latency search to fully covered sample grids. Reject uncovered initial times, invalid bit ranges, non-binary symbols, invalid UI and non-finite samples. If no candidate covers the record, fail before interpolation. Use the same checks for the phase sweep. Keep the existing signed-margin definition and document it in `measure_serdes.py`.
- **Limits and risk** — Do not change PLL interpolation or silently discard a tail to reserve the default 16 UI search. Limit the search by available time. Keep the existing nominal 5 Gb/s fixture passing. A legitimate closed eye is a measured failure, distinct from missing data.
- **Done** — The clean 40-bit PRBS7 passes. Inverting the last eight bits fails with both default and zero search latency. Both runs report 40 bits. A four-UI input requested as eight bits raises a coverage error. Retain the inverted-eye, slipping-PLL and non-uniform tone controls.

```bash
ruff check src tests
python -m pytest -q tests/test_serdes_primitives_and_metrics.py
cktir measure-serdes --help
```

### E4 · Separate executed gates from skipped work

- **Contract (G4)** — In `src/cktir/bench.py` and `src/cktir/external_fetch.py` version the changed report as `cktir/bench_report/v2`. Add per-task `render_status` with `passed`, `failed`, `skipped_by_flag`, `skipped_by_manifest` or `not_reached`. Use optional `hard_gates_passed`, `layout_score` and `distant_net_stubs`. Unmeasured fields are null. Keep the overall task outcome separate.
- **Steps** — Compute `render_measured`, `render_passed` and `render_skipped`. A failed attempted render counts as measured. Report `hard_gate_pass_rate = render_passed / render_measured`, null for no measurements. Record upstream failures separately. Make `format_bench_markdown` display the denominator and `N/A`. Test JSON and Markdown in `tests/test_v30_pareto_bench_and_catalog.py` and `tests/test_external_rf_runner.py`. Document the schema migration in `benchmarks/README.md` and update consumers in `.github/workflows/external-rf-bench.yml`.
- **Limits and risk** — Keep structural checks mandatory. Explicitly skipped drawing may coexist with structural success. A missing required renderer or a failed attempted render cannot become a skip. Keep a real zero layout score distinguishable from no measurement. Retain reasons for manifest exclusions when a global flag also applies.
- **Done** — The same 37 tasks produce 37 measured gates with Flow and zero with `--skip-render`. For the pinned external suite without a global skip, expect 8 eligible for rendering and 14 excluded by manifest. Report actual execution and upstream failures independently. All 12 SKY130 SerDes tasks must have no measured layout score.

```bash
ruff check src tests
python -m pytest -q tests/test_v30_pareto_bench_and_catalog.py tests/test_external_rf_runner.py
out=$(mktemp -d)
cktir bench --suite all --compiler flow --format json -o "$out/render.json"
cktir bench --suite all --skip-render --format json -o "$out/structural.json"
cktir bench --suite all --skip-render --format markdown
python benchmarks/external_pdk/audit_sar12_top.py --compiler flow --strict --out "$out/top"
```

## 4. Quantitative acceptance dashboard

| Measure | Baseline | Required evidence |
|---|---|---|
| Differing PEX headers accepted without explicit reconciliation | 7/7 | 0/7 |
| SerDes CLI controls producing valid measurements | 0/3 | 3/3 |
| Inverted-tail record, default search | 24 bits, pass | 40 bits, fail |
| Truncated four-UI capture | Eight-bit pass | Coverage error |
| Hard-gate rate with all rendering skipped | 100% | N/A, 0 measured |
| Flow regression | 37/37, strict SAR12 clean | Preserve both |

## 5. Roadmap handoff and LOC budget

Run E1–E3 in parallel. Complete E4 after the E1 status fields settle. Gate future live SerDes runs on verified interfaces, complete measurement windows and explicit evidence of the checks performed.

Estimated steady state is **11,279 + 173 = 11,452** lines, leaving 48 under the 11,500 limit in `tests/test_v32_architecture_guardrails.py:test_core_loc_budget_and_all_module_caps`. Each file stays ≤750. Keep `cli.py` at or below 739 by moving data access out. Budget `measure_serdes.py` at 262 + 25 = 287. Measure after each PR, remove duplication and keep fixture handling in tests.
