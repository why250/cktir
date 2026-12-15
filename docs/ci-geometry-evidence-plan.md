# CI recovery, geometry handoff contract, and evidence completeness (`v5.2.0 → proposed v5.2.1/v5.3.0`)

> **Baseline:** `main@6da88ba` (51 modules in `src/cktir/`, 10,807 non-blank/non-comment LOC, largest module `sim.py` at 537 LOC; 2026-12-15 joint review measured the preceding `a52cf53` at 230 pytest passed / 31 skipped without `cktir-flow`/`cktir-eda`, ruff clean, Flow bench 37/37 rendered hard gates, and a real ngspice-42 `tb_diff_ac` full simulation pass).
> **Objective:** Restore a green, honest main/nightly gate after the E3 plugin extraction, and make the host side of the `cktir-flow` geometry handoff fail loudly instead of silently degrading, so an analog designer can tell which layout engine and which backends actually ran.
> **Related Docs:** [Architecture](architecture.md) · [Improvement-plan template](improvement-plan-template.md) · Companion Flow plan: [`docs/geometry-handoff-and-compat-ci-plan.md` in why250/cktir-flow](https://github.com/why250/cktir-flow/blob/docs/geometry-handoff-and-compat-ci-plan/docs/geometry-handoff-and-compat-ci-plan.md) (Draft PR linked from this PR) · Completed [interop evidence plan](archive/interop-evidence-plan.md) (PR #106, v5.2.0) — DC-parity gaps there are **not** repeated here.

This is a Tier 3 plan PR (cross-repo contract + CI gate). It changes no runtime code. Implementation PRs follow only after this plan is approved.

## 1. Code-audited gaps

| ID | Gap area | Current code evidence (`file:symbol`) | Target production standard |
|---|---|---|---|
| **G1 (P0)** | Main/nightly CI red after E3 extraction | `.github/workflows/ci.yml` smoke step runs `cktir materialize -b kicad/ltspice/xschem` and `cktir plugin-check xschem` after installing only `.[dev]`; `.github/workflows/nightly-signoff.yml` SAR job does the same three materialize calls. Since v5.0.0 those backends live in optional `cktir-eda`, so the commands exit 2 (`ERROR: Backend 'kicad' requires the optional cktir-eda plugin`, reproduced locally) and `main@6da88ba` CI is failure; nightly had 3 failing jobs at `a52cf53`. | Core CI proves the zero-dependency kernel with no optional plugins; a separate plugin job installs `cktir[eda]` (+ `cktir[schematic]`) and runs every EDA materialize/plugin-check command. Both jobs green on `main`; no command in CI references a backend that is not installed in that job. |
| **G2 (P0)** | Explicit geometry request silently ignored | `src/cktir/cli/_eda.py:_cmd_materialize` only builds `geometry_plan` when `"geometry_plan" in inspect.signature(backend.materialize).parameters`, and only fails for `--layout-compiler flow` when the Flow plugin itself is unavailable. If the backend cannot accept a plan, or the installed Flow lacks `compile_geometry`, the command exits 0 with builtin layout and no message. `auto` fallback is likewise silent. | `--layout-compiler flow` is a hard requirement: missing plugin, missing `compile_geometry`, or a backend that cannot consume `geometry_plan` exits 2 with a named reason and writes no output. `auto` may fall back, but must print one explicit line (`layout: builtin (flow unavailable: <reason>)`) and the chosen engine is recorded in the command output. |
| **G3 (P0)** | Required bridge tests skip instead of failing | `tests/test_flow_bridge_integration.py:test_flow_geometry_handoff_materialize_and_zero_collisions` starts with `pytest.importorskip("cktir_eda")`, before the `CKTIR_REQUIRE_FLOW_BRIDGES=1` check. Reproduced with the flag set and Flow installed: **2 passed, 3 skipped**. The CI `plugin-matrix-cktir-flow` job installs Flow but not `cktir-eda`, so the geometry path has never been gated. | In the required-bridges job, missing `cktir_eda` is a failure, not a skip: 0 skipped in `test_flow_bridge_integration.py`. Skips remain allowed only in the standalone core job, where the flag is unset. |
| **G4 (P1)** | `plugin-check` error surface and matrix completeness | `src/cktir/cli/_eda.py:_cmd_plugin_check` calls `get_backend(args.backend)` unguarded in the non-matrix path — `plugin-check xschem` without the plugin raises a `KeyError` traceback (exit 1) instead of the materialize path's clean exit 2. In matrix mode, `--backend all` filters targets to installed backends, so without plugins it reports only `spice` L1 and exits 0, silently omitting `xschem`/`kicad`/`ltspice`. The function also loads the design twice. | Unknown/uninstalled backend: clean error, exit 2, install hint, no traceback. `all` reports every canonical target; uninstalled ones appear as explicit `SKIP (not installed)` rows (JSON: `l1_topology_svs: null`, `tier: "SKIP"`, `details` naming the missing plugin) and do not count as passes. Exit code stays 0 only if every *installed* target passes and at least one target ran. |
| **G5 (P1)** | No typed/versioned geometry contract on the host side | The host passes whatever `plugin.compile_geometry(mod)` returns (currently a `SimpleNamespace` from Flow) straight into `backend.materialize(..., geometry_plan=...)`. There is no host-side validation that placements cover the module's devices **and instances**, so an empty plan for a hierarchical top (see companion Flow plan G1) is accepted without complaint. | Host validates the plan before materialize: every device ref and instance name of each module has a placement, coordinates are finite, `grid_step > 0`. Violations fail with exit 2 naming module and missing refs. Contract fields are documented in §3 R2 and versioned with the plan (`geometry_plan_version`). |

## 2. Execution matrix (dependencies, risk & budget)

| PR | Version | Fixes | Depends on | Parallelizable with | Est. LOC | Risk | CI impact |
|---|---|---|---|---|---|---|---|
| **R1** | `v5.2.1` | G1, G3, G4 | None | Flow F1 | +40 core, +120 tests/CI | Low (CI + CLI error paths) | Restores green main; plugin job +≤3 min |
| **R2** | `v5.3.0` | G2, G5 | Flow F1 (instances/wires in plan) | — | +90 core, +110 tests | Medium (cross-repo contract) | Bridge job 0 skipped |

Ordering rationale: R1 is independently shippable and unblocks every other gate. R2 must land after (or together with) Flow F1, otherwise host validation would correctly reject every hierarchical design produced by current Flow — that rejection is the point, but it should arrive with the fix, not before it.

## 3. Sequenced PR specifications

### R1 (`v5.2.1`): Restore green CI and honest plugin-check reporting

- **Fixes gaps:** G1, G3, G4
- **Target files:**
  - `.github/workflows/ci.yml`, `.github/workflows/nightly-signoff.yml`
  - `src/cktir/cli/_eda.py` (`_cmd_plugin_check` only)
  - `tests/test_flow_bridge_integration.py`, new `tests/test_plugin_check_cli.py`
- **Interface & schema contracts:**
  - CLI exit codes: `0` success, `1` check ran and failed, `2` requested backend/plugin unavailable or unknown. No traceback for user-level errors.
  - `plugin-check all --matrix --format json`: one report object per canonical target (`spice`, `xschem`, `kicad`, `ltspice`); uninstalled targets use `tier: "SKIP"` with existing keys unchanged (`l1_topology_svs: null`, `l2_electrical_parity: null`, `l3_project_ready: null`, `details: "backend '<name>' not installed; pip install \"cktir[eda]\""`).
  - Markdown matrix gains the same SKIP rows; PASS/FAIL/N/A rendering for installed targets unchanged.
- **Concrete implementation steps:**
  1. Split the CI smoke step: core job keeps validate/fmt/sim/measure/import-spice/svs/netlist/index/size/bench `--skip-render`; move the three EDA `materialize` calls and `plugin-check xschem` into the plugin job, which additionally installs `.[eda]` (pinned to the released `cktir-eda` or a recorded git SHA — not a floating branch).
  2. Apply the same split to the nightly SAR job (install `.[eda]` there, since nightly is the full-signoff gate).
  3. In `test_flow_geometry_handoff_materialize_and_zero_collisions`, check `CKTIR_REQUIRE_FLOW_BRIDGES` before `importorskip`: flag set + `cktir_eda` missing ⇒ `pytest.fail`.
  4. Guard `_cmd_plugin_check` backend lookup with the same exit-2 install hint as `_cmd_materialize`; remove the duplicate design load; emit SKIP rows for uninstalled matrix targets.
- **Non-goals & compatibility guardrails:**
  - Do NOT re-vendor xschem/kicad/ltspice backends into core; zero third-party runtime deps in `src/cktir/` stays.
  - Do NOT change `FidelityReport` fields or default `to_dict()` keys (v5.2.0 evidence contract).
  - Preserve `v0.1`/`v0.2` input compatibility and bench_report/v2 semantics (skipped render ≠ pass).
- **Risk & mitigation:**
  - **Risk:** Plugin job becomes flaky/slow due to extra installs (numpy/scipy/highspy via Flow).
  - **Mitigation:** Keep it a separate job with its own timeout; core job stays dependency-free and fast; pin plugin versions so failures are attributable.
- **Verification commands & definition of done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_plugin_check_cli.py tests/test_packaging_and_docs_hygiene.py
  cktir plugin-check xschem examples/diff_stage.ckt.json; echo "exit=$?"   # no plugin: clean error, exit 2, no traceback
  cktir plugin-check all examples/diff_stage.ckt.json --matrix --format json  # 4 rows, 3 SKIP without plugins
  CKTIR_REQUIRE_FLOW_BRIDGES=1 pytest -q -rs tests/test_flow_bridge_integration.py  # plugin env: 0 skipped
  ```
  - GitHub `main` CI conclusion `success`; nightly SAR job `success` on next scheduled/manual run.
  - Matrix JSON row count == 4 with and without plugins; SKIP rows == number of uninstalled canonical backends.
  - Required-bridges run: `skipped == 0`.

### R2 (`v5.3.0`): Enforce the geometry handoff contract on the host

- **Fixes gaps:** G2, G5
- **Target files:**
  - `src/cktir/cli/_eda.py` (`_cmd_materialize`)
  - `src/cktir/schematic/api.py` (contract dataclasses, `API_VERSION` stays 2 unless fields break)
  - `tests/test_flow_bridge_integration.py`, new `tests/test_geometry_contract.py`
- **Interface & schema contracts:**
  - `PlacedSymbolPlan(ref: str, x: float, y: float, orient: str = "R0")`
  - `ModuleGeometryPlan(module_name: str, grid_step: float, placements: dict[str, PlacedSymbolPlan], wires: dict[str, tuple[tuple[float, float, float, float], ...]], geometry_plan_version: int = 1)`
  - Duck-typed plans (e.g. `SimpleNamespace` from older Flow) are accepted if they expose the same attributes; validation is structural, not `isinstance`.
  - `--layout-compiler flow`: any of {plugin missing, no `compile_geometry`, backend lacks `geometry_plan` parameter, plan fails validation} ⇒ exit 2, named reason, no output files written.
  - `--layout-compiler auto`: fallback allowed, exactly one stdout line naming the engine used and, on fallback, the reason.
- **Concrete implementation steps:**
  1. Add contract dataclasses + `validate_geometry_plan(plan, module) -> list[str]` (missing refs, non-finite coords, bad grid) in `schematic/api.py`.
  2. Rework `_cmd_materialize` resolution order: resolve backend → if `lc == "flow"`, require consumable backend + plugin + valid plans before writing anything; if `lc == "auto"`, try Flow, on any failure fall back with the explicit line.
  3. Negative-control tests: fake plugin returning empty placements for a hierarchical module; backend without `geometry_plan`; plugin without `compile_geometry`. Each must exit 2 under `flow` and fall back loudly under `auto`.
- **Non-goals & compatibility guardrails:**
  - Do NOT change placement/routing algorithms (Flow owns geometry); host only validates and routes.
  - Do NOT break `cktir-flow==0.9.1` for flat (device-only) modules: its plans validate cleanly.
  - Keep `0` schematic hard-gate violations on the 37-case bench; core LOC ≤ 11,500, per-module ≤ 600.
- **Risk & mitigation:**
  - **Risk:** Strict validation rejects legitimate plans from third-party compilers (e.g. intentional partial placement).
  - **Mitigation:** Validation errors name module + refs; partial plans remain possible under `auto`/`builtin`. If a real partial-placement use case appears, add an explicit `partial: bool` field in a follow-up rather than weakening the default.
- **Verification commands & definition of done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_geometry_contract.py
  CKTIR_REQUIRE_FLOW_BRIDGES=1 pytest -q -rs tests/test_flow_bridge_integration.py
  cktir materialize benchmarks/sar_adc/sar_adc_top.ckt.json -b xschem -o /tmp/sar_flow --layout-compiler flow; echo "exit=$?"
  cktir bench --suite all --compiler flow --benchmarks-root benchmarks
  ```
  - Hierarchical top with current Flow F1: placements cover 7/7 instances, exit 0; with a stub empty plan: exit 2, 0 files written.
  - Bridge suite `skipped == 0`; bench hard-gate pass rate == 1.0 on 37 measured cases.

## 4. Quantitative acceptance dashboard

| Metric / circuit | Current baseline (`main@6da88ba`) | Target after plan |
|---|---|---|
| GitHub main CI | failure | success |
| Nightly SAR signoff | failure (3 jobs at `a52cf53`) | success |
| Bridge tests, required mode | 2 passed, 3 skipped | all passed, 0 skipped |
| `plugin-check all --matrix` rows (no plugins) | 1 (spice only), exit 0 | 4 rows, 3 explicit SKIP |
| `plugin-check xschem` (no plugin) | traceback, exit 1 | clean error, exit 2 |
| `--layout-compiler flow`, backend cannot consume plan | silent builtin, exit 0 | exit 2, no output |
| SAR_ADC_8B_TOP geometry placements accepted | 0/7 instances, no complaint | 7/7 required, else exit 2 |
| Core LOC / per-module cap | 10,807 / 537 max | ≤ 11,500 / ≤ 600 |

## 5. Roadmap handoff and LOC budget check

- R1 unblocks trustworthy gating for every subsequent PR (including the Flow companion plan). R2 closes the host half of the geometry contract; Flow F1 closes the producer half, Flow F2 the version-compat CI half.
- Projected core growth: +130 LOC ⇒ ≈10,937 ≤ 11,500. No new runtime dependencies. On completion, fold the contract into `docs/architecture.md` and archive this plan to `docs/archive/`.
