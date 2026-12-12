# CktIR verification and agent workflow plan (v3.4–v3.6)

**Status** — Proposed. Versions, interfaces and budgets below are targets. This plan changes no runtime behavior.

**Objective** — Let an engineer review a matched transistor edit, reproduce its simulation and check the circuit that an editor actually saved. First make the pipeline detect a lost input waveform.

**Baseline** — [main at e914fce](https://github.com/why250/cktir/tree/e914fce905760ae3c6a131b520d48e1b185b09b1) with [Flow at d2f939d](https://github.com/why250/cktir-flow/tree/d2f939da2f2e1dd272fc951c2cfaa534a131b7b8). CktIR 3.3.0 has 44 Python files in `src/cktir`, 12,353 nonblank, non-comment lines and a largest file of 662 lines, counted by `tests/test_v32_architecture_guardrails.py:_nonblank_loc`. Both compilers passed the 31-task suite with zero reported host hard-gate violations. Local Python 3.12 with Flow installed gave 207 passes and 22 skips (20 simulator cases and two bridge cases). [Standalone CI with ngspice](https://github.com/why250/cktir/actions/runs/48773204284/job/149942360779) gave 227 passes and one skip. The environments exercise different paths.

**Related work** — [Planning standard](improvement-plan-template.md) · [v2.4–v3.0](roadmap-v2.4-v3.0.md) · [v3.1–v3.3](roadmap-v3.1-v3.3.md) · [Plugin split](schematic-rendering-and-plugin-plan.md) · [Flow](https://github.com/why250/cktir-flow) companion plan `docs/schematic-quality-plan-v0.6.md`. The host owns circuit semantics and verification. Flow owns advanced drawing, routing and export geometry.

## 1. Code-audited gaps

| ID | Observed behavior and code evidence | Acceptance target |
|---|---|---|
| G1 | `src/cktir/import_spice.py:_parse_spice_element_line` selects AC or DC for V/I sources. In `benchmarks/sar_adc/sar_adc_tb.ckt.json` the two sine sources and three pulses return as DC. `import_spice_with_ledger` records `.options` as preserved but drops it from `sim.options`. All 188 statements are accounted for. | Preserve all five waveforms and simulator options. Reject unsupported waveforms explicitly. |
| G2 | `src/cktir/bench.py:run_benchmark_suite` discards the internal SPICE text and compares `check_svs(design, design)`. A test double returning only a comment and `.end` still passed all 22 internal tasks. `_run_external_pdk_tasks` already reimports nine external cases. | Detect an empty deck, a changed parameter and a disconnected pin. Keep the nine external checks. |
| G3 | `tests/test_cktir_core.py:TestCktIRCore.test_entry_point_backend_discovery` leaves the fake registry cached. In isolation `tests/test_flow_bridge_integration.py:test_flow_rnl_materialize_roundtrips_svs` passes modules to `check_svs`, and `test_flow_canvas_materialize_valid_json_and_deterministic` misses `components`. The plugin job in `.github/workflows/ci.yml` omits this file. | Two bridge tests pass alone and after discovery, with zero skips in the plugin job. |
| G4 | `benchmarks/external_pdk/run_pdk_signoff.py:run_signoff` uses run status for SKY130 and IHP. `src/cktir/sim_pex.py:run_pex_delta` looks for `root.specs` while the three fixtures use `sim.specs`. Both inverter fixtures drive `V_IN` with DC 0. The [GF180 log](https://github.com/why250/cktir/actions/runs/48854203172/job/150227441600) has null pre/PEX spec reports. | Distinguish completed simulation, valid measurement and passing specs. Require real transitions and evaluated reports. |
| G5 | `tests/test_v27_nightly_and_web_v2.py:test_nightly_256pt_sar_adc_coherent_fft_signoff` uses an ideal B source. `tests/test_v21_sar_tran_and_pdk_ci.py:test_live_ngspice_pillar2_sar_adc_transistor_transient_fft` uses a 16-point generic BSIM4 run. `.github/workflows/nightly-signoff.yml:nightly-sar-signoff` writes fixed verdicts, manifest and simulator version. | Trace every verdict to the actual deck, model, simulator, raw data and measurement. |
| G6 | `src/cktir/schematic/_solvers.py:_load_flow_solver` reaches into Flow and silently falls back to Grid. `src/cktir/schematic/_metrics.py:LayoutMetrics.hard_gates_passed` lacks Flow's clipping and above-rail checks. | Publish the shared interface, record solver choice and carry plugin violations through the host. |
| G7 | `src/cktir/workbench.py:WorkbenchKernel.index` returns text and entries together. `src/cktir/mcp_server.py:handle_jsonrpc_request` pretty-prints both. `src/cktir/bench.py:run_benchmark_suite` estimates tokens from a task record and extrapolates Pass@k from one pass. | Measure actual response sizes and distinguish deterministic checks from sampled agent outcomes. |
| G8 | `src/cktir/backend_xschem.py:verify_eda_roundtrip_svs` checks a companion netlist. `benchmarks/analog_ip/06_fully_diff_ota_cmfb.ckt.json:constraints.match` pairs M1/M2 but the cell lacks a closed-loop acceptance bench. | Re-extract a saved schematic and demonstrate one reversible, measured OTA edit. |

### Reproduce the electrical failure

Run from this repository in an environment with both checkouts installed editable. Use the module name for the SPICE filename because `import_spice_file` derives the testbench name from the stem. The RNL check covers the electrical deck only.

```bash
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from cktir import check_svs, emit_netlist, import_spice_file, load_design

paths = sorted(p for s in ("analog_ip", "sar_adc")
               for p in (Path("benchmarks") / s).glob("*.ckt.json"))
assert len(paths) == 23
for backend in ("spice", "flow-rnl"):
    failures = []
    for path in paths:
        original = load_design(path)
        assert original.ok
        with TemporaryDirectory() as tmp:
            name = original.root.name
            deck = Path(tmp) / (name + ".sp")
            deck.write_text(emit_netlist(original, backend=backend), encoding="utf-8")
            out = Path(tmp) / "back"
            import_spice_file(deck, out)
            back = load_design(out / (name.lower() + ".ckt.json"))
            if not back.ok or not check_svs(original, back).equivalent:
                failures.append(path.name)
    print(backend, len(paths) - len(failures), "of", len(paths), failures)
PY
```

Both backends produced 22/23. The 450-device DUT passed. With the testbench both sides have 468 devices and 193 nets, yet `VINP_SRC` becomes 0.85 V DC and `VCLK_SRC` becomes 1.8 V DC. This isolates the problem to stimulus handling. Inventory coverage, electrical equivalence and testbench fidelity need separate assertions.

### Check the benchmark data location

In a locally built wheel, `src/cktir/bench.py:_default_benchmarks_root` resolved outside the checkout. Both `run_benchmark_suite("all")` and `query_subcircuit_catalog()` returned zero entries. H2 should expose `--benchmarks-root DIR` on `cktir bench` and `cktir catalog`, passing the directory to the suite and using its `catalog.index.json` or rebuilding from that directory. Preserve editable discovery. Fail with an actionable diagnostic if the requested suite is absent or empty. Cover the wheel in a clean environment with an explicit corpus and verify all 31 tasks.

## 2. Execution matrix

Estimates are net additions to `src/cktir` and extra time per affected CI job. The identifiers refer to future implementation PRs.

| PR | Target | Gaps | Depends on | Can overlap | Core LOC | Risk | CI impact |
|---|---|---|---|---|---:|---|---|
| H1 | v3.4.0 | G1 | — | H3, H4 | +150 | High | +2 s |
| H2 | v3.4.0 | G2, G3 | H1 for full TB | H4 | +95 | Medium | +10 s |
| H3 | v3.4.0 | G4, G5 | — | H1, H4 | +95 | High | +3 s, nightly +180 s |
| H4 | v3.4.1 | G6 | — | H1–H3 | +100 | Medium | +3 s |
| H5 | v3.5.0 | G7 | H2 | H4 | +105 | Low | +2 s |
| H6 | v3.6.0 | G8 | H2, H3, H5 | Flow routing | +90 | High | +2 s, nightly +300 s |

## 3. Sequenced PR specifications

The following guardrails apply to every PR. Keep the core stdlib-only, preserve v0.1/v0.2 and existing CLI/MCP defaults, keep both compilers at 31/31 on the existing suite with zero host hard-gate violations, and budget 120 s per regular CI test job after setup. Use the stricter executable limits of 13,500 total lines and 750 per file. Update the relevant IR specs if syntax changes. Keep third-party tools and PDK data outside the core.

Commands below are acceptance checks for the named implementation PR. New test files and flags are proposed. Use the repository root, Python 3.12 and `pip install -e ".[dev]"`. Use a second environment with `pip install -e ../cktir-flow` for the plugin checks.

### H1 · Preserve transient source semantics

- **Scope and contract (G1)** — In `src/cktir/import_spice.py` add `_parse_source_terms(tokens: list[str]) -> tuple[str, dict[str, str]]` returning a variant and its attributes. Keep `import_spice_with_ledger` and `StatementLedger.coverage_report` compatible. Extend `tests/test_cktir_core.py` and `tests/test_v13_specs_and_ledger.py`.
- **Steps** — Parse balanced SIN, PULSE and PWL arguments for V and I, including DC/AC prefixes. Round-trip the fields emitted by `src/cktir/backend.py:_format_spice_device` and parse `.options` into `sim.options`. Compare normalized waveforms, models, analyses and options separately from SVS.
- **Limits and risk** — Keep existing include restrictions. Never guess a numeric DC value from an unknown waveform. Record it as `unresolved` with a location and ensure file import surfaces the failure before writing a partial circuit. Preserve ledger coverage as a statement count.
- **Done** — Both backends pass the 23-file probe. All five stimuli and five simulator options survive. A malformed source fails the import test.

```bash
ruff check src tests
python -m pytest -q tests/test_cktir_core.py tests/test_v13_specs_and_ledger.py
out=$(mktemp -d)
tb=benchmarks/sar_adc/sar_adc_tb.ckt.json
cktir netlist "$tb" -o "$out/SAR_ADC_8B_TB.sp"
cktir import-spice "$out/SAR_ADC_8B_TB.sp" -o "$out/back"
cktir svs "$tb" "$out/back/sar_adc_8b_tb.ckt.json" --json
```

### H2 · Exercise the emitted deck and both installed bridges

- **Scope and contract (G2, G3)** — Add `_check_emitted_spice(design: Design, deck: str, work_dir: Path) -> bool` in `src/cktir/bench.py`. Keep `svs_clean` and the 31-task denominator. Add `svs_method="spice_reimport"` to each task. Host tests live in `tests/test_v30_pareto_bench_and_catalog.py` and the two G3 files. Exercise the explicit corpus path in `src/cktir/cli.py:_cmd_bench` and `_cmd_catalog`.
- **Steps** — Reimport each exact emission in a fresh directory, select the expected root, validate it and compare two `Design` objects. Add three fault injections. Restore both `_BACKENDS` and `_DISCOVERED` after the fake entry point. Compare Canvas `components[].pins` and RNL designs. Run the bridge file explicitly in `plugin-matrix-cktir-flow`.
- **Limits and risk** — Keep plugin-free CI independent of Flow. In the plugin job require both backends before pytest and fail on bridge skips. Test the TB separately, preserving the public task list. Missing output or the wrong root must fail.
- **Done** — 31/31 per compiler, 3/3 injected defects rejected, 2/2 bridge tests in both orders. Run in the plugin environment.

```bash
ruff check src tests
b=tests/test_flow_bridge_integration.py
python -m pytest -q -rs "$b"
python -m pytest -q -rs tests/test_cktir_core.py "$b" tests/test_v30_pareto_bench_and_catalog.py
cktir bench --suite all --compiler builtin
cktir bench --suite all --compiler flow
cktir bench --suite all --benchmarks-root benchmarks
cktir catalog --benchmarks-root benchmarks
```

### H3 · Make nightly verdicts depend on measurements

- **Scope and contract (G4, G5)** — Add `resolve_specs(module: Module, explicit: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]` in `src/cktir/measure.py`. Preserve top-level `specs` in `src/cktir/model.py:Module` and `src/cktir/parser.py:_parse_module_object`. Explicit overrides win. Accept either document location and reject conflicting declarations. Support `t_settle_s` as an alias for `settling_time_s`.
- **Steps** — Use the resolver in `src/cktir/sim_pex.py` and `benchmarks/external_pdk/run_pdk_signoff.py`. Give both inverter fixtures a pulse, require both output transitions and at least 80% of the supply swing, and measure settling against a defined edge. Evaluate the SKY130 gain, UGBW and phase-margin bounds. Require both GF180 spec reports. Label IHP as extracted-only and SKY130 as schematic-only until paired decks exist.
- **Evidence** — Emit `case_id`, `model_kind`, `simulation_ok`, `measurements`, `spec_report` and `passed`. Generate nightly snapshots from the actual IR, deck, model identifiers, raw-file hash, solver options, simulator version and verdicts. Keep generic and behavioral fixtures on the `functional_equiv` track. Archive the 16-point and 256-point results separately in `.github/workflows/nightly-signoff.yml`.
- **Limits and risk** — Preserve the four-state spec API. Required missing measurements, invalid swing, nonconvergence and missing models fail strict runs. Save diagnostics and the last valid operating point. Do not relax specs to force a pass. Keep live PDK jobs nightly.
- **Done** — All three cases have evaluated specs, both GF180 reports are populated, and deliberately impossible bounds fail. The last command requires the pinned nightly container with its PDKs.

```bash
ruff check src tests
python -m pytest -q tests/test_v26_pex_loop.py tests/test_v33_pdk_electrical_signoff.py
cktir validate --strict benchmarks/sar_adc/sar_adc_tb.ckt.json
python -m pytest -q -rs tests/test_v21_sar_tran_and_pdk_ci.py tests/test_v27_nightly_and_web_v2.py
PYTHONPATH=src python benchmarks/external_pdk/run_pdk_signoff.py --live-pdk --strict-live --out "$(mktemp -d)"
```

### H4 · Publish the compiler boundary before moving Flow

- **Scope and contract (G6)** — Add `src/cktir/schematic/api.py` with `API_VERSION = 1`. Re-export `CompiledSchematic`, `LayoutMetrics`, `PlacementResult`, `GridSlotPlacementSolver` and `HighsMilpPlacementSolver`. Publish aliases for `render_device_symbol`, `parse_svg_path_segments`, `compute_compactness_metrics`, `count_overlaps`, `ground_flag_bbox`, `power_flag_bbox`, `port_badge_bbox`, `count_wire_crossings`, `segment_hits_box`, `route_net_orthogonal`, `stagger_y` and `ASTAR_MAX_EXPANSIONS`. Freeze the corresponding underscored signatures at e914fce with tests.
- **Steps** — Extend `LayoutMetrics` with defaulted `viewbox_clipping: int = 0` and `inverted_above_vdd: int = 0`. Count both in hard gates when reported. Include `audited_metrics: tuple[str, ...] = ()` to distinguish a missing audit from a measured zero. Preserve legacy gates for older plugins. Extend `CompiledSchematic` with `solver_used: str = ""` and `fallback_reason: str = ""`. In `_solvers.py` discover factories under `cktir.placement_solvers` with keys `sa` and `milp` and the current constructor signatures. Test failed plugin imports separately from absent plugins.
- **Limits and risk** — No new solver implementation in core. Retain old imports and the legacy Flow lookup during migration. A missing optional solver may select Grid with a visible reason. A broken installed plugin must report its error. Test host-only, released pair and both development branches.
- **Done** — Preserve standalone renders. Two forced violations independently fail hard gates. Both solver factories and their fallback paths have coverage. Run the last command with Flow installed.

```bash
ruff check src tests
python -m pytest -q tests/test_v32_architecture_guardrails.py tests/test_schematic_compiler.py
cktir bench --suite all --compiler builtin
cktir bench --suite all --compiler flow
```

### H5 · Make context cost measurable and controllable

- **Scope and contract (G7)** — Extend `WorkbenchKernel.index(path: str | Path, *, module: str = "", depth: int | None = None, view: str = "full") -> dict[str, Any]`. Mirror these optional fields in `cktir_index` and add `--module`, `--depth` and `--view full|summary|entries` to `cktir index`. Keep old calls and `--json` working.
- **Steps** — Select the requested module or file root, visit dependencies once and return only `count` and `text` in summary mode, or `count` and `entries` in entries mode. Depth 0 returns one module with its interface, direct dependency names and hash. Reject negative depth and unknown roots. Use relative paths in filtered views. Measure the UTF-8 bytes of `result.content[0].text`. In `bench.py` label the legacy budget and extrapolated Pass@k as estimates. Count observed attempts only from recorded runs.
- **Limits and risk** — Preserve all 22 tool names and current unfiltered output. Do not drop dependencies silently or report bytes as tokens. Offer the compact option to agents before considering any default change.
- **Done** — On `sar_adc_top` the depth-0 MCP response is at most 1,024 bytes with `count=1` for the root module. Its text reports seven instance occurrences. Expanding to depth 1 returns seven unique modules including the root. Full mode still returns all ten.

```bash
ruff check src tests
python -m pytest -q tests/test_ai_infra.py tests/test_v10_workbench_gmid_mcp.py tests/test_v30_pareto_bench_and_catalog.py
cktir index benchmarks/sar_adc/sar_adc_top.ckt.json --module SAR_ADC_8B_TOP --depth 0 --view summary
```

### H6 · Prove a reversible OTA edit in a native editor

- **Scope and contract (G8)** — Add `benchmarks/engineering/ota_cmfb_tb.ckt.json` and `benchmarks/engineering/run_ota.py`. Add `verify_xschem_extraction(design: Design, schematic: Path, work_dir: Path) -> SvsResult` in `src/cktir/backend_xschem.py`. The runner accepts `--out DIR --require-native` and writes `comparison.json` with `before`, `after`, `changed_refs`, `native_svs` and `restored_hash`.
- **Steps** — In a disposable copy use `transact_edits` with `expected_merkle` to preview M1 width 20→22 µm. Check M2 synchronizes and apply only the approved diff. Record the bias, load, process corner and temperature. Measure differential gain, output common mode and supply power before and after. Specify both differential and CM feedback networks, injection points and independent return-ratio sweeps. Keep DC bias intact and record each unity crossing and phase margin.
- **Limits and risk** — Keep companion-netlist checks labeled separately. Run Xschem in a clean directory on the saved schematic, compare with the matching IR revision and reject missing extraction in strict mode. Break one wire as a negative control. Roll back a deliberately failed spec in the copy. No proprietary data or commercial adapter dependency.
- **Done** — Exactly two width edits, two independently verified revisions, five finite metrics per revision including both margins, one broken wire rejected and the original hash restored. Missing unity crossings leave the relevant margin unevaluated. Run native checks nightly with Xschem, ngspice and a pinned open PDK.

```bash
ruff check src tests
python -m pytest -q tests/test_v11_transact_and_antibloat.py tests/test_v17_dual_track_d4_xschem.py
cktir validate --strict benchmarks/engineering/ota_cmfb_tb.ckt.json
python benchmarks/engineering/run_ota.py --out "$(mktemp -d)" --require-native
```

## 4. Quantitative acceptance dashboard

| Measurement | Baseline at e914fce | Proposed gate |
|---|---|---|
| Existing internal + external tasks | 22 + 9 pass per compiler | Preserve 31/31 and reimport all 22 internal emissions |
| Independent SPICE and Flow RNL checks including TB | 22/23 each | 23/23 each, plus waveform assertions |
| Isolated installed bridge tests | 2 failed, both skipped in the full local run | 2 passed, zero skipped |
| Nightly PDK evidence | 3 runs, 1 paired comparison, 0 populated GF180 spec reports | 3 evaluated cases, 2 populated GF180 reports |
| SAR MCP responses | Index 11,829 B, netlist 7,677 B, root text alone 317 B | Depth-0 summary ≤1,024 B including its JSON wrapper |
| Native OTA acceptance | No native re-extraction in the current verifier | 2 matching revisions and 1 caught disconnection |

Payload sizes depend on checkout paths. Reproduce from the repository root, comparing the same MCP text field in both calls.

```bash
python - <<'PY'
from cktir import handle_jsonrpc_request
path = "benchmarks/sar_adc/sar_adc_top.ckt.json"
for name, args in [("cktir_index", {"path": path}), ("cktir_netlist", {"file": path})]:
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": args}}
    result = handle_jsonrpc_request(request)["result"]
    assert not result["isError"]
    print(name, len(result["content"][0]["text"].encode("utf-8")))
PY
```

## 5. Roadmap handoff and LOC budget

H1–H3 establish the v3.4 evidence required for unattended runs. H4 publishes the host API before Flow moves its imports. H5 enables focused inspection in v3.5. H6 uses those receipts in v3.6. Keep the engineering fixture outside the existing 31-task benchmark. Reconcile the README's capability claims with measured results in each implementation PR.

Estimated steady state is **12,353 + 635 = 12,988 core LOC**, leaving 512 lines under the enforced cap. Put source parsing helpers in a separate module if needed. Keep test harnesses in `tests/` or `benchmarks/`, with no new core dependencies. Run the guardrail tests after every PR. Measure CI time before widening the matrix.
