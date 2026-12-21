# Universal Circuit Language Core Focus, Unified Target Lowering, Instance Bus Grammar & MCP Context Tiering Plan (`v5.6.x`)

- **Status**: `Completed` (`v5.6.0`, archived `2026-12-21` — `PR #128` `fc2e4c4`, `PR #129` `c56f188`, `PR #130` `65ca409`, `PR #131` `181b8de`; final `11,405 / 11,500` LOC, `parser.py` `478 / 600`, `cli/_eda.py` `201 / 250`, MCP `core` payload `-58.1%`)
- **Baseline**: `why250/cktir` `main@402c1cf` (`v5.4.1` + `Unreleased` `cktir-semantics/v0.2` & Pages portal, verified `2026-12-21`): `52` Python modules in `src/cktir/`, `11,441 / 11,500` non-blank/non-comment code LOC per `tests/test_v32_architecture_guardrails.py:_nonblank_loc` (`59` LOC hard-cap headroom), max module `src/cktir/sim.py` at `537 / 600` LOC, `src/cktir/parser.py` at `465 / 600` LOC, `src/cktir/sdk.py` at `435 / 600` LOC, `src/cktir/interop_vlsir.py` at `291 / 600` LOC, `src/cktir/profiles.py` at `117 / 600` LOC, `src/cktir/cli/_ir.py` at `225 / 250` LOC, `src/cktir/cli/_eda.py` at `199 / 250` LOC, `23` MCP tools unconditionally listed by `cktir mcp`, `dependencies = []`
- **Workflow revision**: `why250/cktir@402c1cf` (`docs/development-workflow.md`)
- **Target repositories and compatibility constraints**: `why250/cktir` only (`cktir/v0.1` and `cktir/v0.2` 100% backward-compatible, `API_VERSION == 2` unchanged, `dependencies = []`, `<= 11,500` total code LOC, `<= 600` code LOC/module, `<= 250` code LOC/CLI module; zero 4th GitHub repository created; zero breaking changes to `why250/cktir-flow` or `why250/cktir-eda`)
- **Objective**: Keep CktIR laser-focused on its primary role as a minimal, orthogonal **Universal Circuit Language & `@spec` Verification Kernel** by codifying a Three-Ring in-repo boundary with a vertical domain-expansion freeze, unifying duplicate target/PDK lowering abstractions (`TargetProfile` ↔ `DomainManifest`) with internal boilerplate slimming, completing HDL-grade `instances` bus-slice/array grammar plus first-class `"kind": "blackbox"` modules, and adding MCP context tiering (`cktir mcp --profile core|full`) to cut default agent tool-schema tokens by `>= 55%`.
- **Related Docs**: [`docs/architecture.md`](../architecture.md), [`docs/development-workflow.md`](../development-workflow.md), [`docs/spec-v0.2.md`](../spec-v0.2.md), [`docs/archive/semantic-v02-zero-hash-graph-verification-plan.md`](./semantic-v02-zero-hash-graph-verification-plan.md), [`schemas/cktir-v0.2.schema.json`](../../schemas/cktir-v0.2.schema.json)

---

## 0. Architectural First Principles (Three-Ring In-Repo Boundary & Domain-Expansion Freeze)

AST import analysis on `main@402c1cf` confirms that CktIR's lower-level language, interop, and basic `@spec` simulation kernel has **zero** reverse imports into its higher-level sizing/optimization/benchmark modules. Rather than fragmenting into a 4th GitHub repository, `src/cktir/` is explicitly governed as **three concentric rings**:

| Ring | Scope & Modules (`src/cktir/`) | Code LOC | Policy |
|---|---|---:|---|
| **Ring 1 — Universal Language & `@spec` Verification Kernel** | `model`, `parser`, `fmt`, `expr`, `erc`, `semantics`, `motifs`, `svs`, `index`, `refactor`, `migrate`, `backend`, `backends_eda`, `frontend`, unified `profiles`/`sdk` target lowering, `import_spice*`, `spice_partition`, `interop_matrix`, `schematic/*`, plus core `sim` + `raw_parser` + `measure` (`@spec` 4-state verdict engine — CktIR's built-in `cargo test`) | `~6,611` (`57.8%`) | **Active evolution.** Primary focus for syntax completeness, formal invariants, and cross-EDA lowering. |
| **Ring 2 — Optional Analog Design Stdlib** | `gmid*` (`583`), `workbench_opt` (`322`), `sim_mc` (`161`), `sim_pex` (`330`), `measure_fft` (`205`), `measure_extended` (`347`), `measure_serdes` (`282`), `layout_constraints` (`181`) | `2,411` (`21.1%`) | **Scope-frozen.** Maintain existing zero-dep stdlib modules in place; accept **no** new vertical circuit-category `measure-*` commands (no `measure-lna`, `measure-dcdc`, `measure-pam4`) and **no** new black-box optimizers. Future `numpy`/`scipy`/Bayesian agent stacks belong in a separate upper-layer application once external deps are warranted. |
| **Ring 3 — Repository Evaluation Harness & External Format Bridges** | `bench` (`331`), `external_fetch` (`218`), `interop_vlsir` (`291`) | `840` (`7.3%`) | **Isolated.** Excluded from default `cktir mcp --profile core`. `bench`/`external_fetch` are slated for `benchmarks/` script relocation at the `v6.0` major boundary; `interop_vlsir` (and `layout_constraints`) migrate into existing `why250/cktir-eda` if core LOC headroom is ever needed. |
| *(Thin Interface Shell)* | `workbench`, `mcp_server`, `cli/*`, `__init__`, `__main__` | `1,579` (`13.8%`) | Stateless adapters delegating to Rings 1–3. |

**Hard Scope-Freeze Rule:** Do **not** create a 4th single-format or premature agent repository, and do **not** add new vertical measurement domains or heuristic sizing algorithms to `src/cktir/`.

---

## 1. Problem and Code-Audited Evidence

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Duplicate target/PDK lowering abstractions & `59`-LOC core headroom bottleneck | `src/cktir/sdk.py:DomainManifest` / `DeviceAlignment` (`435` LOC: `sky130_manifest`, `ihp_sg13g2_manifest`, `gf180mcu_manifest`) and `src/cktir/profiles.py:TargetProfile` / `DeviceBindingRule` (`117` LOC: `_BUILTIN_PROFILES`) maintain two disconnected `(kind, variant) -> target_model` mechanisms. `apply_target_profile()` (`profiles.py:L110`) cannot call `DomainManifest.lower_device()` (`W/nf` folding, `max_bin_w`, default bulk, grid/envelope checks), while `DomainManifest` lacks symbol/pin/param retargeting. Meanwhile `src/cktir/interop_vlsir.py:vlsir_dict_to_design` (`L213–240`) re-formats and manually re-splits instance strings, leaving `src/cktir/` at `11,441 / 11,500` LOC (`59` LOC headroom). *Compat pitfall:* `tests/test_v51_frontends_and_interop.py:L108` asserts `load_target_profile("gf180mcu")` returns `"gf180mcu_fd_pr__nfet_03v3"` / `"gf180mcu_fd_pr__pfet_03v3"`, whereas `sdk.py:gf180mcu_manifest` (`L337`) uses `"nfet_03v3"` / `"pfet_03v3"` for `sm141064.ngspice`. | Slim `interop_vlsir.py` + duplicated preset boilerplate in `sdk.py` (`-50` to `-80` net LOC). Bridge `TargetProfile` ↔ `DomainManifest` with optional `fold_geometry=True` lowering and `validate_target_profile()`, preserving both GF180MCU default model strings cleanly. |
| **G2** | Missing HDL-grade `instances` bus-slice bindings, instance arrays & first-class `"blackbox"` modules | `src/cktir/parser.py:_expand_bus_token` (`L27–37`) expands `ports` (`L292–295`) and `devices` (`L298–302`), but `_parse_instance` (`L242–273`) and `_parse_module_object` (`L304–308`) perform zero slice expansion on `instances`. Consequently, `benchmarks/sar_adc/sar_adc_top.ckt.json:L27,L30` repeats 24–32 scalar bindings on 340-char lines (`B_P0=B_P0 ... B_P7=B_P7`). External PDK standard cells, Verilog-A models, and `.lib` macros rely on informal `hints.pdk_stdcell` / `hints.blackbox` flags (`src/cktir/erc.py:L162–167`, `src/cktir/backend.py:L245`, `src/cktir/parser.py:L285–289`). | Support port-slice bindings (`B_P<0:7>=B_P<0:7>`, scalar broadcast `EN<0:1>=VDD`), arrayed instances (`X<0:3>: SLICE (...)`), and strict `BUS_WIDTH_MISMATCH` / `DUPLICATE_INSTANCE_PIN` checks in `parser.py`. Promote `"kind": "blackbox"` to a first-class IR kind in schema, parser, ERC, index, and `SpiceBackend` while preserving `hints.*` compatibility. |
| **G3** | Unfiltered 23-tool MCP schema context bloat on live agent sessions | `src/cktir/mcp_server.py:MCP_TOOLS` (`L30–54`) and `src/cktir/cli/_eda.py:_cmd_mcp` (`L198–199`, `L236`) expose all `23` tool schemas on every `tools/list` call, mixing `11` everyday Language & Basic Verification tools with `12` Ring-2/Ring-3 tools (`cktir_bench`, `cktir_catalog`, `cktir_optimize_specs`, `cktir_char_pdk`, `cktir_measure_adc`, etc.). *Compat pitfall:* `tests/test_ai_infra.py:L211` asserts `len(MCP_TOOLS) == 23`, `tests/test_v10_workbench_gmid_mcp.py:L88–90` asserts `handle_jsonrpc_request` lists `cktir_audit_soa` and `cktir_size_gmid`, and `examples/mcp_5t_ota_walkthrough/run_walkthrough.py:L212` asserts `tool_count >= 22`. | Add `CORE_MCP_TOOL_NAMES` (`11` Ring-1 tools) and `get_mcp_tools(profile)` + `cktir mcp --profile {core,full}` (`core` default for CLI stdio sessions, `>= 55%` fewer `tools/list` JSON bytes). Default direct Python `handle_jsonrpc_request()` to `os.environ.get("CKTIR_MCP_PROFILE", "full")` so `MCP_TOOLS` and existing tests remain 100% unbroken. |
| **G4** | `README.md` milestone log clutter & stale layout entry | `README.md:L182–220` carries 18 historical version paragraphs duplicating `CHANGELOG.md`, and `README.md:L234` lists `docs/serdes-xschem-community-launch-plan.md` at root `docs/` although it resides in `docs/archive/`. | Replace verbose history with a concise Three-Repository Ecosystem table, active plan link, and 3 recent highlights linking `CHANGELOG.md` / `docs/archive/`. Fix the stale `docs/` layout tree. *(Addressed in this PR-0.)* |

---

## 2. Goals, Non-Goals, and Hard Invariants

### Goals
1. Codify the Three-Ring boundary and vertical domain-expansion freeze inside `docs/architecture.md` without opening a 4th GitHub repository.
2. Reclaim `50–80` LOC of internal redundancy and unify `TargetProfile` ↔ `DomainManifest` lowering so one coordinate-free `.ckt.json` retargets cleanly across PDKs and EDA symbols with optional geometry folding and envelope validation.
3. Add HDL-grade `instances` bus-slice bindings, instance arrays (`X<0:N>`), and first-class `"kind": "blackbox"` modules to eliminate verbose port-binding bloat in hierarchical mixed-signal designs.
4. Cut default `cktir mcp` tool-schema payload by `>= 55%` via `--profile core` while keeping `--profile full` and Python `handle_jsonrpc_request()` 100% backward-compatible.
5. Keep `README.md` focused on language value, real SerDes evidence, and quickstart ergonomics.

### Non-Goals
- Do **NOT** create a 4th repository (`cktir-vlsir`, `cktir-design`, etc.) during `v5.6.x`.
- Do **NOT** add new vertical `measure-*` CLI subcommands or new optimization algorithms to `src/cktir/`.
- Do **NOT** break `cktir/v0.1` files, existing `cktir/v0.2` files, `API_VERSION == 2`, `MCP_TOOLS` (`len == 23`), or `why250/cktir-flow` / `why250/cktir-eda` compatibility.
- Do **NOT** alter `1-WL SVS` semantics, electrical Merkle hashes for equivalent expanded topologies, or `dependencies = []`.

### Hard Invariants & Guardrails
- **Zero Core Runtime Dependencies**: `pyproject.toml` `dependencies = []`, Python `>= 3.11`, Apache-2.0 clean repository.
- **LOC Guardrails** (`tests/test_v32_architecture_guardrails.py`): `src/cktir/**/*.py` total non-blank/comment LOC `<= 11,500`, per-module `<= 600` LOC, CLI per-module `<= 250` LOC.
- **Roundtrip & SVS Invariance**: Upgrading `benchmarks/sar_adc/sar_adc_top.ckt.json` to bus-slice bindings MUST yield `check_svs == True` and byte-identical `emit_netlist` output.
- **Full CI Green**: Every implementation PR must pass all required GitHub Actions jobs (`docs-and-changes`, `test-and-lint` 3.11–3.13, `plugin-matrix-cktir-flow`, `wheel-install-check`) on the pushed head before review/merge.

---

## 3. Execution Matrix & Sequenced PR Specifications

| PR | Target / Path | Fixes | Depends On | Est. Net Code LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|
| **PR-0 (this PR)** | `why250/cktir` (`Docs`) | Plan Gate, G4 | None | `0` (docs only) | Low | `0s` |
| **PR-1** | `why250/cktir` (`v5.6.0-a`, `Milestone`) | G1 | PR-0 approval | `-50` to `-80` (`~11,360–11,390 / 11,500`) | Medium | `+0.5s` |
| **PR-2** | `why250/cktir` (`v5.6.0-b`, `Milestone`) | G2 | PR-1 *(recommended for headroom)* | `+45` to `+65` (`~11,410–11,440 / 11,500`) | Medium | `+1s` |
| **PR-3** | `why250/cktir` (`v5.6.0-c`, `Patch`/`Milestone`) | G3 | PR-0 approval *(parallelizable with PR-1)* | `+12` to `+20` (`<= 11,455 / 11,500`) | Low | `+0.5s` |

### PR-1 (`v5.6.0-a`): Unified Target/PDK Lowering (`TargetProfile` ↔ `DomainManifest`) & Internal Boilerplate Slimming
- **Fixes Gap:** `G1`
- **Target Files:**
  - `src/cktir/interop_vlsir.py`
  - `src/cktir/sdk.py`
  - `src/cktir/profiles.py`
  - `src/cktir/__init__.py`
  - `tests/test_v51_frontends_and_interop.py`
  - `tests/test_v25_migrate_and_vlsir.py`
- **Internal Slice Commits:**
  - **S1.1**: Slim `src/cktir/interop_vlsir.py:vlsir_dict_to_design` (`L213–240`) by constructing `Device`/`Instance` AST objects directly (or reusing `parser._parse_instance`) instead of formatting strings and manually splitting on `"("` / `")"`. Target `~35–45` LOC reduction with 100% `design_to_vlsir_dict` / `vlsir_dict_to_design` / Protobuf SVS roundtrip parity.
  - **S1.2**: Compact duplicated open-PDK alignment definitions in `src/cktir/sdk.py` (`~25–40` LOC reduction) and bridge `TargetProfile` ↔ `DomainManifest` in `src/cktir/profiles.py`:
    - Add optional `pdk_manifest: str = ""` to `TargetProfile` and helper `resolve_manifest(profile: TargetProfile) -> DomainManifest | None` (resolving explicit `pdk_manifest` or `profile.pdk` via `sdk.get_builtin_manifest`).
    - Extend `apply_target_profile(design: Design, profile: TargetProfile, *, fold_geometry: bool = False) -> Design` so `fold_geometry=True` applies `DomainManifest.lower_device` (`w`/`nf`/`m`/default-bulk folding) non-destructively without mutating source IR.
    - Add `validate_target_profile(design: Design, profile: TargetProfile) -> list[Diagnostic]` delegating to `DomainManifest.validate_design`.
    - Preserve exact default `target_model` strings for both `load_target_profile("gf180mcu")` (`"gf180mcu_fd_pr__nfet_03v3"` / `"gf180mcu_fd_pr__pfet_03v3"`) and `gf180mcu_manifest()` (`"nfet_03v3"` / `"pfet_03v3"`).
- **Non-Goals & Compatibility Guardrails:**
  - Do **NOT** delete `DomainManifest`, `sky130_manifest`, `gf180mcu_manifest`, or `ihp_sg13g2_manifest` public symbols.
  - Do **NOT** alter `FrozenRunSnapshot` hash schemas (`schemas/frozen-run-snapshot-v0.2.schema.json`).
- **Risk & Mitigation:**
  - **Risk:** Accidentally unifying `gf180mcu` `target_model` breaks `test_v51_frontends_and_interop.py:L108` or `test_v24_open_pdk_and_extended_metrics.py`.
  - **Mitigation:** Keep profile symbol/Xschem model names separate from `DomainManifest`'s `sm141064.ngspice` subcircuit names; cover both in unit tests.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v05_sdk_and_backends.py tests/test_v24_open_pdk_and_extended_metrics.py tests/test_v25_migrate_and_vlsir.py tests/test_v51_frontends_and_interop.py tests/test_v32_architecture_guardrails.py
  ```
  - Net `src/cktir/` LOC drops by `>= 50` lines (`<= 11,391 / 11,500`).
  - `apply_target_profile(..., fold_geometry=True)` folds a `w=240u` NMOS to `m=3, nf=8, w_finger=10u` on `sky130` and reports `PDK_ENVELOPE_VIOLATION` via `validate_target_profile()` for below-minimum `L`.

### PR-2 (`v5.6.0-b`): HDL-Grade `instances` Bus-Slice Bindings, Instance Arrays (`X<0:N>`) & First-Class `"kind": "blackbox"`
- **Fixes Gap:** `G2`
- **Target Files:**
  - `src/cktir/parser.py` (keep `<= 520 / 600` LOC)
  - `src/cktir/erc.py`
  - `src/cktir/backend.py`
  - `src/cktir/index.py`
  - `schemas/cktir-v0.2.schema.json`
  - `docs/spec-v0.2.md`
  - `benchmarks/sar_adc/sar_adc_top.ckt.json`
  - `tests/test_v56_instance_buses_and_blackbox.py` (new)
- **Internal Slice Commits:**
  - **S2.1 (First-Class `"blackbox"`):** Add `"blackbox"` to `schemas/cktir-v0.2.schema.json` `kind.enum` (`["module", "testbench", "blackbox"]`), accept it in `parser.py` (`L285–289`), skip `UNUSED_PORT` and emit `NONEMPTY_BLACKBOX` error if `devices` or `instances` are non-empty in `erc.py` (`L162–167`), skip motif detection in `index.py:_compact_motif_tags`, and omit empty `.subckt` bodies in `backend.py:SpiceBackend` (`L245`, retaining `hints.pdk_stdcell` / `hints.blackbox` compatibility).
  - **S2.2 (Instance Bus Slices & Arrays):** Add `_expand_instance_array()` and port-slice binding expansion in `src/cktir/parser.py`:
    - **Scalar instance** (`"X1": "MOD (P<0:7>=N<0:7> EN<0:1>=VDD)"`): for each `PORT_TOK=NET_TOK`, expand `P = _expand_bus_token(PORT_TOK) or [PORT_TOK]` (`k = len(P)`) and `N = _expand_bus_token(NET_TOK) or [NET_TOK]` (`m = len(N)`). Valid when `m == k` (`1-to-1` zip) or `m == 1` (scalar broadcast to all `k` ports); otherwise emit `BUS_WIDTH_MISMATCH` error. Emit `DUPLICATE_INSTANCE_PIN` error if two bindings expand to the same scalar port name.
    - **Arrayed instance** (`"X<0:3>": "SLICE (IN=D<0:3> B<0:1>=CODE<0:7> VREF<0:1>=VREF<0:1> VDD=VDD)"`, width `W = 4`): for each binding with port width `k >= 1` and net width `m >= 1`, accept `m == 1` (broadcast to all `W * k` pins), `m == k` when `k > 1` or `W == 1` (shared `k`-bit bus across all `W` instances), or `m == W * k` (slice contiguous `k`-bit chunk `N[i*k : (i+1)*k]` into instance `i`); any other `m` emits `BUS_WIDTH_MISMATCH` error. Parameter overrides `$PARAM=VAL` broadcast cleanly (and `$PARAM=V<0:3>` slices per element when width equals `W`).
  - **S2.3 (Benchmark Upgrade & Spec Sync):** Upgrade `benchmarks/sar_adc/sar_adc_top.ckt.json` (`XCDAC` and `XLOGIC` bindings) to `B_P<0:7>=B_P<0:7> B_N<0:7>=B_N<0:7> D<0:7>=D<0:7>` and document Section `3.3` in `docs/spec-v0.2.md`.
- **Non-Goals & Compatibility Guardrails:**
  - Do **NOT** break scalar-port instance syntax or alter expanded AST representation (`Instance.pin_bindings` remains flat `dict[str, str]`, so `svs.py`, `backend.py`, `cktir-flow`, and `cktir-eda` work seamlessly with zero downstream edits).
- **Risk & Mitigation:**
  - **Risk:** Ambiguity between broadcast and sliced array bindings when `W == k`.
  - **Mitigation:** For `W == k > 1`, `m == k` binds the shared `k`-bit bus identically to each instance, while `m == W * k` slices distinct per-instance buses (`N[i*k : (i+1)*k]`); document this rule explicitly in `docs/spec-v0.2.md` and test both cases plus negative mismatch cases.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v56_instance_buses_and_blackbox.py tests/test_v32_architecture_guardrails.py
  PYTHONPATH=src python3 -m cktir.cli validate --strict benchmarks/sar_adc/sar_adc_top.ckt.json
  PYTHONPATH=src python3 -m cktir.cli svs <old_sar_adc_top.ckt.json> benchmarks/sar_adc/sar_adc_top.ckt.json
  PYTHONPATH=src python3 -m cktir.cli bench --suite all --skip-render
  ```
  - `sar_adc_top.ckt.json` byte-identical SPICE netlist and `check_svs.equivalent == True` vs. pre-PR scalar form, with `XCDAC`/`XLOGIC` line length reduced by `>= 50%`.
  - `src/cktir/parser.py` `<= 520 / 600` LOC; `src/cktir/` total `<= 11,450 / 11,500` LOC.

### PR-3 (`v5.6.0-c`): MCP Context Tiering (`cktir mcp --profile core|full`)
- **Fixes Gap:** `G3`
- **Target Files:**
  - `src/cktir/mcp_server.py`
  - `src/cktir/cli/_eda.py` (keep `<= 210 / 250` LOC)
  - `README.md` (document `--profile full` in MCP Quickstart)
  - `tests/test_ai_infra.py` (or `tests/test_mcp_profiles.py`)
- **Interface & CLI Contracts:**
  - `CORE_MCP_TOOL_NAMES: frozenset[str]` (`11` Ring-1 tools): `cktir_validate`, `cktir_index`, `cktir_semantics`, `cktir_netlist`, `cktir_svs`, `cktir_set_device`, `cktir_rename_net`, `cktir_transact`, `cktir_sim`, `cktir_measure`, `cktir_render_svg`.
  - `get_mcp_tools(profile: str = "core") -> list[dict[str, Any]]`: returns the `11` Ring-1 tools for `"core"` and all `23` `MCP_TOOLS` for `"full"`; raises `ValueError` on unknown profile.
  - `handle_jsonrpc_request(request, kernel=None, *, profile: str | None = None)`: resolves `profile or os.environ.get("CKTIR_MCP_PROFILE", "full")` for `tools/list` (keeping `MCP_TOOLS` length `23`, `test_v10_workbench_gmid_mcp.py`, and `examples/mcp_5t_ota_walkthrough/run_walkthrough.py` 100% intact); `_dispatch_tool` continues executing any of the `23` tools regardless of profile.
  - `serve_mcp_stdio(kernel=None, *, profile: str | None = None)` and CLI `cktir mcp [--profile {core,full}]`: default CLI stdio server to `os.environ.get("CKTIR_MCP_PROFILE", "core")` so live AI coding agents get lean `11`-tool context by default.
- **Risk & Mitigation:**
  - **Risk:** Existing MCP walkthrough or client scripts expect `cktir_size_loop` in `tools/list` via CLI stdio.
  - **Mitigation:** Support both `--profile full` CLI flag and `CKTIR_MCP_PROFILE=full` env var, document clearly in `README.md` MCP Quickstart, and leave `tools/call` dispatching enabled for all `23` tools.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_ai_infra.py tests/test_v10_workbench_gmid_mcp.py tests/test_mcp_walkthrough.py tests/test_v32_architecture_guardrails.py
  ```
  - `len(get_mcp_tools("core")) == 11`, `len(get_mcp_tools("full")) == 23`, and serialized `tools/list` byte size under `"core"` is `<= 45%` of `"full"` (`>= 55%` reduction).
  - `src/cktir/cli/_eda.py` `<= 210 / 250` LOC.

---

## 4. Quantitative Acceptance Dashboard

| Metric / Criterion | Baseline (`main@402c1cf`) | Target After Plan (`PR-1`–`PR-3`) |
|---|---|---|
| `src/cktir/` total non-blank LOC | `11,441 / 11,500` (`59` headroom) | `<= 11,455 / 11,500` (`>= 45` headroom) |
| `src/cktir/interop_vlsir.py` + `sdk.py` redundancy | `291 + 435` LOC, disconnected from `profiles.py` | `-50` to `-80` LOC, bridged via `resolve_manifest` / `fold_geometry` |
| `sar_adc_top.ckt.json` `XLOGIC` binding line length | `340+` chars (scalar expansion) | `<= 170` chars (`>= 50%` shorter, `1-WL SVS` & SPICE identical) |
| First-class `"kind": "blackbox"` support | Informal `hints.*` only | Schema + parser + ERC + index + `SpiceBackend` native |
| Default `cktir mcp` `tools/list` tool count | `23` tools (mixed Rings 1–3) | `11` Ring-1 tools (`--profile core` default, `>= 55%` byte reduction) |
| GitHub repository count | `3` (`cktir`, `cktir-flow`, `cktir-eda`) | `3` (unchanged — zero 4th repo) |
| Third-party runtime dependencies | `0` | `0` |

---

## 5. Risks, Rollback, and Stop Conditions

- **LOC Budget Management:** Executing `PR-1` before `PR-2` restores `~50–80` LOC of headroom first (`~11,360–11,390 / 11,500`), keeping the stack safely below `11,500` without moving `interop_vlsir.py` out of `cktir` yet. If a later milestone ever needs additional headroom, migrate `interop_vlsir.py` / `layout_constraints.py` into existing **`why250/cktir-eda`** (no 4th repository).
- **Rollback:** `PR-3`, `PR-2`, and `PR-1` revert independently in reverse order (`PR-3` → `PR-2` → `PR-1`) with zero migration cost for existing `cktir/v0.1` and `cktir/v0.2` files.
- **Stop Conditions:** Halt and return to the Plan Gate if (a) projected `src/cktir/` total non-blank LOC exceeds `11,500`, (b) any module exceeds `600` LOC (or CLI module `250` LOC), (c) `sar_adc_top.ckt.json` bus-slice upgrade alters emitted SPICE or fails `1-WL SVS`, or (d) any required CI job (`plugin-matrix-cktir-flow`, `wheel-install-check`) regresses.
