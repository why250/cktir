# Lossless Flat-Netlist Hierarchy Refactoring Plan (`v6.1.0`)

> **Baseline:** `origin/main@feefb71` (`52` modules in `src/cktir/`, `Ring-1 = 9,804 / 9,900` [`96` LOC headroom], `Ring-2 = 2,230 / 2,260` [frozen], total `12,034 / 12,160` non-blank LOC, `466` tests collected in `tests/`).
> **Objective:** Enable `why250/cktir` to losslessly refactor large flat transistor-level analog and custom-digital netlists (such as SKY130 SerDes `pfd_5g` [112 devices], `cp_v5` [73], `lf_5g` [43], `oa-gnss-lna`, and `sky130_bias_gen` [890]) into human-auditable, deduplicated hierarchical `Design` trees with mandatory `1-WL SVS` equivalence proof—keeping `cktir-flow` strictly in Maintenance Mode (`<= 10,000` LOC) while unlocking native Xschem `e`-key drill-down and Gate G2 readability sign-off in `cktir-eda`.
> **Related Docs:** [`docs/architecture.md`](../architecture.md), [`docs/improvement-plan-template.md`](../improvement-plan-template.md), [`why250/cktir-eda/docs/ACCEPTANCE_STANDARD.md`](https://github.com/why250/cktir-eda/blob/main/docs/ACCEPTANCE_STANDARD.md).

---

## 0. Motivation & Architectural Placement (Tri-Repo Charter Alignment)

Running `why250/serdes_sky130@a941169` through the unified manifest gate runner (`why250/cktir-eda@54ff68d`, `scripts/verify_project_gates.py --gate g1-g3`) achieved **12/12 G1 PASS** and **12/12 G3 native Xschem `1-WL SVS` PASS**, but blocked **9/12 blocks at Gate G2** (`isolated_device_count > 0` on 7 blocks; `subckt_pin_mismatch_count > 0` on 3 blocks).

Visual inspection of `pfd_5g_prog_pdk` (112 hand-sized SKY130 transistors: mirrored Static-Keeper TSPC UP/DN half-cells, 4-tap programmable reset delay chain, skew-matched complementary output drivers, and 2-to-4 decoder/MUX) revealed why flat rendering fails human review:

1. **Flat single-sheet overload:** Packing 112 custom-digital transistors into 1 flat sheet forced `.sketch.json` (`branches=0, places=112, routes=39, stubs=141`) to replace basic local connections (even inverter PMOS-to-NMOS drain ties) with floating `stubs` labels, producing `27` isolated devices on the rendered schematic.
2. **Hierarchy belongs in `cktir`, not `cktir-flow`:** Native Xschem `.sym`/`.sch` drill-down (`e`-key) and hierarchical SVS both consume `cktir.Design`'s module tree directly. Performing hierarchy extraction as a **lossless IR pass in `why250/cktir`** (verified by `check_svs`) lets `cktir-flow` render clean 4–18 device sheets without exceeding its Post-M18 Maintenance Mode budget (`9,393 / 10,000` LOC) and lets `cktir-eda` automatically emit drillable multi-level Xschem schematics.

---

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Missing custom-digital CMOS primitives in motif recognition | `src/cktir/motifs.py:detect_motifs` recognizes only 7 analog motifs (`cross_coupled_pair`, `diff_pair`, `tail_source`, `current_mirror`, `transmission_gate`, `cascode`, `resistor_ladder`); zero digital/custom-CMOS primitives. | Recognize `cmos_inverter`, `nand2`, `nor2`, and `stacked_pull_network` deterministically with zero third-party deps and zero regressions on analog motifs. |
| **G2** | No isomorphic subgraph deduplication / reusable `.subckt` extraction | `src/cktir/spice_partition.py:decompose_flat_spice_module` (530 non-blank LOC) performs min-cut partitioning into unique `blk_0`, `blk_1`, ... modules; repeated structures (e.g., UP/DN PFD half-cells, delay stages, decoder slices) are never merged into one reusable `.subckt`. | Detect isomorphic candidate subgraphs (`>= 2` occurrences) via canonical 1-WL subgraph signatures and emit one shared `.subckt` instantiated `N` times with deterministic port ordering. |
| **G3** | No declarative `HierarchyPlan` refactoring API with mandatory SVS proof | `src/cktir/refactor.py` exposes only `set_device_params`, `rename_net`, and `transact_edits`; there is no lossless `extract_hierarchy(design, plan)` pass that accepts human/LLM-named functional groups, derives boundary ports, rewrites `Design`, and enforces `check_svs == EQUIVALENT`. | Provide `HierarchyGroup`, `HierarchyPlan`, `HierarchyRefactorResult`, `suggest_hierarchy_plan(design)`, and `extract_hierarchy(design, plan, verify_svs=True)` that raises/fails atomically if flattened `1-WL SVS` is not `EQUIVALENT`. |
| **G4** | Cross-repo guardrails & Gate G2 false positives | `cktir-flow` (`src/cktir_flow/sketch/guard.py`) permits multi-device sheets with zero-wire label-only devices; `cktir-eda` (`src/cktir_eda/fidelity_bridge.py:561-570`) counts single-device port-stub wrappers (`ctle_5g`, 5 `ldo_hv18` resistors) as `isolated_device_count=1`, and `div_ab_5g`/`slicer_5g`/`ldo_hv18` emit 21 `subckt_pin_mismatch_count`. | Add lightweight isolated-device / oversized-flat-sheet guard in `cktir-flow` (`<= +60` LOC); fix port-stub connectivity accounting, 21 pin mismatches, and `hs_esd_5g` top-level `.model` hoisting in `cktir-eda`. |

---

## 2. Wave DAG & Execution Matrix (Dependencies, Write-Set, Quota & Risk)

> **Ring-1 LOC Budget Note:** `origin/main@feefb71` has `Ring-1 = 9,804 / 9,900` (`96` LOC headroom). Wave 0 updates the Ring-1 guardrail cap in `tests/test_v32_architecture_guardrails.py` to `10,500` (`total <= 12,760`, keeping frozen `Ring-2 <= 2,260` and `<= 600` non-blank LOC/module strictly unchanged), preserving `>= 20%` aggregate safety buffer (`+490` planned across `cktir` waves vs. `+696` headroom = `29.6%` buffer).

| Wave | PR | Repo & Branch | Fixes | Depends On | Parallel With | Allowed Write-Set (Disjoint Within Wave) | +LOC Quota | Risk | CI Impact |
|---|---|---|---|---|---|---|---|---|---|
| **Wave 0** | **PR-0** | `cktir` `feat/hierarchy-refactor-contracts` | Contracts & Ring-1 cap | `origin/main` | None (unlocks Wave 1) | `src/cktir/hierarchy_types.py`, `tests/test_v32_architecture_guardrails.py`, `tests/test_hierarchy_contracts.py` | `<= +70` | Low | `+2s` |
| **Wave 1A** | **PR-1A** | `cktir` `feat/hierarchy-digital-motifs` | G1 | PR-0 | PR-1B, PR-1C, PR-1D | `src/cktir/motifs.py`, `tests/test_digital_motifs.py` | `<= +120` | Low | `+5s` |
| **Wave 1B** | **PR-1B** | `cktir` `feat/hierarchy-refactor-engine` | G2, G3 | PR-0 | PR-1A, PR-1C, PR-1D | `src/cktir/hierarchy_refactor.py`, `tests/test_hierarchy_refactor.py` | `<= +240` | Medium | `+10s` |
| **Wave 1C** | **PR-1C** | `cktir-flow` `feat/guard-isolated-and-flat-hint` | G4 (flow) | None | PR-1A, PR-1B, PR-1D | `src/cktir_flow/sketch/guard.py`, `tests/test_sketch_guard_isolated.py` | `<= +60` | Low | `+4s` |
| **Wave 1D** | **PR-1D** | `cktir-eda` `fix/g2-iso-and-pin-align` | G4 (eda) | None | PR-1A, PR-1B, PR-1C | `src/cktir_eda/fidelity_bridge.py`, `src/cktir_eda/gate_execution.py`, `tests/test_g2_single_device_and_pin_align.py` | `<= +120` | Medium | `+8s` |
| **Wave 2** | **PR-2** | `cktir` `feat/hierarchy-refactor-cli-mcp` | Integration | PR-1A, PR-1B | None | `src/cktir/cli/_ir.py`, `src/cktir/mcp_server.py`, `src/cktir/__init__.py`, `docs/architecture.md`, `tests/test_hierarchy_cli_mcp.py` | `<= +60` | Low | `+8s` |

---

## 3. Track PR Specifications

### PR-0 (`Wave 0`): Define `HierarchyPlan` contracts & adjust Ring-1 LOC cap
- **Fixes Gap:** Contract foundation for `G2`, `G3`
- **Branch & Base:** `feat/hierarchy-refactor-contracts` from `origin/main@feefb71`
- **Allowed Write-Set:**
  - `src/cktir/hierarchy_types.py`
  - `tests/test_v32_architecture_guardrails.py`
  - `tests/test_hierarchy_contracts.py`
- **Forbidden Shared Files:** Do NOT edit `src/cktir/motifs.py`, `src/cktir/spice_partition.py`, `src/cktir/refactor.py`, `src/cktir/cli/_ir.py`, `src/cktir/__init__.py`, `docs/architecture.md`.
- **+LOC Quota:** `<= +70` non-blank production LOC (module cap `<= 600`)
- **Interface & Schema Contracts:**
  - `HierarchyGroup(frozen=True)`: `name: str`, `module_type: str | None`, `devices: tuple[str, ...]`, `instance_name: str | None = None`, `port_order: tuple[str, ...] = ()`
  - `HierarchyPlan(frozen=True)`: `schema: str = "cktir/hierarchy-plan/v1"`, `root_module: str`, `groups: tuple[HierarchyGroup, ...]`, `deduplicate_isomorphic: bool = True`, `to_dict() / from_dict()`
  - `HierarchyRefactorResult(frozen=True)`: `design: Design`, `extracted_modules: tuple[str, ...]`, `deduplicated_types: dict[str, tuple[str, ...]]`, `svs_verified: bool`, `svs_summary: str`, `diagnostics: tuple[str, ...]`
- **Concrete Implementation Steps:**
  1. Create `src/cktir/hierarchy_types.py` with strict validation (no duplicate device membership across groups, non-empty module/group names, JSON round-trip serialization).
  2. Update `Ring-1` budget in `tests/test_v32_architecture_guardrails.py` from `9,900` to `10,500` (`total <= 12,760`), keeping `Ring-2 <= 2,260` frozen and `<= 600` LOC/module unchanged.
  3. Add unit tests for contract serialization and validation edge cases.
- **Non-Goals & Compatibility Guardrails:**
  - Zero third-party runtime dependencies in `src/cktir/`.
  - No changes to existing `v0.1`/`v0.2` `.ckt.json` schema.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_hierarchy_contracts.py tests/test_v32_architecture_guardrails.py tests/test_packaging_and_docs_hygiene.py
  ```

### PR-1A (`Wave 1A`): Add custom-digital CMOS primitives to `motifs.py`
- **Fixes Gap:** `G1`
- **Branch & Base:** `feat/hierarchy-digital-motifs` from `origin/main` (after PR-0)
- **Allowed Write-Set:**
  - `src/cktir/motifs.py`
  - `tests/test_digital_motifs.py`
- **Forbidden Shared Files:** Do NOT edit `src/cktir/hierarchy_refactor.py`, `src/cktir/spice_partition.py`, `src/cktir/cli/_ir.py`, `src/cktir/__init__.py`.
- **+LOC Quota:** `<= +120` non-blank production LOC (`motifs.py` stays `<= 421 / 600` LOC)
- **Interface & Schema Contracts:**
  - Extend `detect_motifs(module: Module) -> list[Motif]` to also emit:
    - `Motif(kind="cmos_inverter", devices=(pmos, nmos), nets={"in": ..., "out": ...})`
    - `Motif(kind="nand2", devices=(p1, p2, n1, n2), nets={"a": ..., "b": ..., "out": ...})`
    - `Motif(kind="nor2", devices=(p1, p2, n1, n2), nets={"a": ..., "b": ..., "out": ...})`
    - `Motif(kind="stacked_pull_network", devices=(...), nets={"out": ..., "rail": ...})`
- **Concrete Implementation Steps:**
  1. Reuse `classify_rails(module)` in `src/cktir/motifs.py` to identify VDD/VSS rails.
  2. Detect complementary PMOS/NMOS inverter pairs sharing gate and drain nets (excluding devices already claimed by `diff_pair` or `cross_coupled_pair`).
  3. Detect 2-input static CMOS `nand2` (parallel PMOS to VDD + series NMOS to VSS) and `nor2` (series PMOS to VDD + parallel NMOS to VSS), plus multi-stack pull-up/pull-down chains (`>= 3` series FETs, e.g., TSPC keeper/evaluation stacks).
  4. Add tests covering synthetic gates and real `pfd_5g` sub-structures.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT alter existing analog motif names, device tuples, or ordering for existing `detect_motifs` callers.
- **Risk & Mitigation:**
  - **Risk:** False-positive inverter matches on analog push-pull OTA output stages.
  - **Mitigation:** Require exact shared gate net and direct rail-tied sources (`S` on VDD/VSS), and run analog motifs (`diff_pair`, `cross_coupled_pair`, `current_mirror`, `cascode`) with priority.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_digital_motifs.py tests/test_v32_architecture_guardrails.py
  ```
  - On `pfd_5g_prog_pdk` fixture: detects `>= 14` `cmos_inverter` motifs, `>= 5` `nand2` motifs, and `>= 4` `transmission_gate` motifs with `0` regressions on existing motif tests.

### PR-1B (`Wave 1B`): Implement lossless `hierarchy_refactor.py` with 1-WL deduplication & SVS proof
- **Fixes Gap:** `G2`, `G3`
- **Branch & Base:** `feat/hierarchy-refactor-engine` from `origin/main` (after PR-0)
- **Allowed Write-Set:**
  - `src/cktir/hierarchy_refactor.py`
  - `tests/test_hierarchy_refactor.py`
- **Forbidden Shared Files:** Do NOT edit `src/cktir/motifs.py`, `src/cktir/spice_partition.py`, `src/cktir/svs.py`, `src/cktir/cli/_ir.py`, `src/cktir/__init__.py`.
- **+LOC Quota:** `<= +240` non-blank production LOC (module cap `<= 600`)
- **Interface & Schema Contracts:**
  - `extract_hierarchy(design: Design, plan: HierarchyPlan, *, verify_svs: bool = True) -> HierarchyRefactorResult`
  - `suggest_hierarchy_plan(design: Design, *, target_max_devices: int = 24, min_group_size: int = 2) -> HierarchyPlan`
- **Concrete Implementation Steps:**
  1. **Boundary Port Derivation:** For each `HierarchyGroup` in `plan.groups`, partition nets into strictly internal nets (touched only by group devices and not root ports) vs. boundary ports (touched by outside devices or root ports); order boundary ports deterministically (inputs/gates -> outputs/drains -> supplies).
  2. **Isomorphic Subgraph Deduplication:** When `plan.deduplicate_isomorphic=True` (or when multiple groups share the same `module_type`), compute canonical `1-WL` bipartite signatures on each candidate subcircuit (using `svs.py` primitives). Verify structural isomorphism + parameter parity (or hoist differing device params to subcircuit `params`) and merge identical groups into a single reusable `.subckt` definition instantiated `N` times with aligned port mapping.
  3. **Atomic Rewriting & Mandatory SVS Gate:** Emit new child `Module` definitions and replace grouped devices in the parent module with `subckt` instances. Run `check_svs(original_design, refactored_design, allow_port_rename=False)`. If `not svs.equivalent`, raise `ValueError` with the SVS diff so a non-equivalent refactor can never be returned silently.
  4. **Automatic Candidate Suggestion (`suggest_hierarchy_plan`):** Group connected motif clusters and detect repeated isomorphic clusters (`>= 2` occurrences) to propose a valid `HierarchyPlan` that an LLM/human can rename or refine before applying.
- **Non-Goals & Compatibility Guardrails:**
  - Never mutate the input `Design` in place; return a fresh `Design`.
  - Never invoke an LLM inside `src/cktir/`; LLM agents only supply or rename `HierarchyPlan` JSON externally.
  - Keep `src/cktir/spice_partition.py` untouched and backward-compatible.
- **Risk & Mitigation:**
  - **Risk:** Port permutation mismatch when merging two isomorphic groups (e.g., UP vs. DN half-cells with renamed nets `ref`/`fb`, `qu`/`qd`).
  - **Mitigation:** Solve exact port correspondence via bipartite node-color refinement before instantiating the shared `.subckt`, and enforce `check_svs(original, refactored).equivalent == True` as an unbypassable post-condition.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_hierarchy_refactor.py tests/test_v32_architecture_guardrails.py
  ```
  - Declarative `pfd_5g` refactor test reduces root sheet from `112` flat devices to `<= 12` subcircuit instances (reusing `pfd_halfcell` x2, `pfd_skew_drv` x2, `dly_stage` x3, `reset_mux_slice` x4), max child sheet `<= 20` devices, and `check_svs == EQUIVALENT` (`112` flattened devices, exact net/port parity).

### PR-1C (`Wave 1C`, companion repo `why250/cktir-flow`): Lightweight isolated-device & flat-sheet guard
- **Fixes Gap:** `G4` (`cktir-flow` side)
- **Branch & Base:** `feat/guard-isolated-and-flat-hint` from `why250/cktir-flow@main`
- **Allowed Write-Set:**
  - `src/cktir_flow/sketch/guard.py`
  - `tests/test_sketch_guard_isolated.py`
- **Forbidden Shared Files:** Do NOT touch layout kernel routing (`corridor.py`, `net_router.py`, `compiler.py`).
- **+LOC Quota:** `<= +60` non-blank LOC (`src/cktir_flow/` stays `<= 9,460 / 10,000` LOC)
- **Interface & Schema Contracts:**
  - Emit `ISOLATED_UNWIRED_DEVICE` diagnostic when a sheet has `>= 2` devices and any device has `0` incident routed wires (all pins on `stubs` only).
  - Emit non-fatal `OVERSIZED_FLAT_SHEET` advisory when a flat sheet exceeds `40` devices, recommending `cktir refactor-hierarchy`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_sketch_guard_isolated.py
  ```

### PR-1D (`Wave 1D`, companion repo `why250/cktir-eda`): Fix G2 single-device false positives, pin alignment & `hs_esd_5g` model hoisting
- **Fixes Gap:** `G4` (`cktir-eda` side)
- **Branch & Base:** `fix/g2-iso-and-pin-align` from `why250/cktir-eda@54ff68d`
- **Allowed Write-Set:**
  - `src/cktir_eda/fidelity_bridge.py`
  - `src/cktir_eda/gate_execution.py`
  - `tests/test_g2_single_device_and_pin_align.py`
- **+LOC Quota:** `<= +120` non-blank LOC
- **Concrete Implementation Steps:**
  1. In `fidelity_bridge.py:561-570`, include explicit non-zero port-stub wire segments (`accepted_stub_segs` / `st.anchor != st.tip`) in `wired_pts` for single-device wrapper sheets (`len(placements_list) == 1`), eliminating the `6` false-positive `iso=1` flags (`ctle_5g` + 5 `ldo_hv18` resistor wrappers) while preserving strict detection of floating devices on multi-device sheets.
  2. Audit and resolve the `21` `subckt_pin_mismatch_count` offsets in `div_ab_5g` (4), `slicer_5g` (2), and `ldo_hv18` (15).
  3. In `gate_execution.py:run_block_g4`, preserve top-level `.model` statements (e.g., `.model sw_hbm`) when emitting `golden_mode="ir"` benches so `hs_esd_5g` passes passive G4 parity cleanly.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_g2_single_device_and_pin_align.py tests/test_verify_project_gates.py
  ```

### PR-2 (`Wave 2`): Wire `cktir refactor-hierarchy` CLI, MCP tool & `docs/architecture.md`
- **Fixes Gap:** Integration for `G1`–`G3`
- **Branch & Base:** `feat/hierarchy-refactor-cli-mcp` from `origin/main` (after PR-1A and PR-1B)
- **Allowed Write-Set:**
  - `src/cktir/cli/_ir.py`
  - `src/cktir/mcp_server.py`
  - `src/cktir/__init__.py`
  - `docs/architecture.md`
  - `tests/test_hierarchy_cli_mcp.py`
- **+LOC Quota:** `<= +60` non-blank production LOC (`cli/_ir.py` stays `<= 250` LOC)
- **Interface & Schema Contracts:**
  - CLI: `cktir refactor-hierarchy <design.ckt.json> [--plan plan.json | --suggest] -o <out_dir>`
  - MCP tool: `cktir_refactor_hierarchy(design_path, plan_json=None, suggest_only=False)`
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_hierarchy_cli_mcp.py tests/test_v32_architecture_guardrails.py tests/test_packaging_and_docs_hygiene.py
  ```

---

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`origin/main@feefb71` + `cktir-eda@54ff68d`) | Target After Plan |
|---|---|---|
| `pfd_5g` root sheet device count | `112` flat devices (`1` sheet) | `<= 12` subckt instances (`max child <= 20` devices) |
| `pfd_5g` Gate G2 `isolated_device_count` | `27` (FAIL) | `0` (PASS) |
| `pfd_5g` Gate G3 native Xschem `1-WL SVS` | `EQUIVALENT` (112 devs) | `EQUIVALENT` (112 flattened devs, hierarchical drill-down) |
| `ctle_5g` / `ldo_hv18` single-device `iso` false positives | `6` (`ctle_5g` 1 + `ldo_hv18` 5) | `0` |
| `div_ab_5g` / `slicer_5g` / `ldo_hv18` `subckt_pin_mismatch_count` | `21` (`4 + 2 + 15`) | `0` |
| `hs_esd_5g` passive G4 `ir` parity (`tt`) | `FAIL` (missing `.model sw_hbm`) | `PASS` |
| `cktir` `Ring-1` non-blank LOC | `9,804 / 9,900` | `<= 10,294 / 10,500` (`>= 20%` buffer) |
| `cktir-flow` `src/` LOC | `9,393 / 10,000` | `<= 9,460 / 10,000` (Maintenance Mode preserved) |

---

## 5. Roadmap Handoff & Aggregate LOC Budget Check

- **`why250/cktir` Aggregate Budget:**
  - Baseline: `Ring-1 = 9,804`, `Ring-2 = 2,230` (frozen `<= 2,260`), `Total = 12,034`.
  - Wave 0 sets `Ring-1 <= 10,500` (`Total <= 12,760`), providing `696` LOC headroom.
  - Sum of all `cktir` track quotas (`PR-0: +70`, `PR-1A: +120`, `PR-1B: +240`, `PR-2: +60`) = **`+490` LOC**, leaving **`206` LOC (`29.6%`) safety buffer** above the `20%` minimum.
  - Every modified/new module stays strictly `<= 600` non-blank LOC (`motifs.py <= 421`, `hierarchy_types.py <= 70`, `hierarchy_refactor.py <= 240`, `cli/_ir.py <= 250`).
- **Downstream Unblocking:**
  - Unblocks **V0 Baseline Freeze** (`why250/serdes_sky130` 12/12 Gate G2 PASS without relaxing isolated-device readability standards).
  - Directly reusable for **V3/V4 flat-netlist benchmarks** (`SKY130_OpAmp`, `sky130_por`, `oa-gnss-lna` flat CDL, `sky130_bias_gen`).

---

## 6. Per-Track Handoff Packets (Copy-Paste for Parallel Sessions)

```text
Track / Wave: PR-0 (Wave 0 — unlocks Wave 1A & 1B)
Repository & branch: why250/cktir, feat/hierarchy-refactor-contracts, base origin/main@feefb71
Plan path: docs/plans/flat-hierarchy-refactoring-plan.md
Allowed write-set: src/cktir/hierarchy_types.py, tests/test_v32_architecture_guardrails.py, tests/test_hierarchy_contracts.py
Forbidden shared files: src/cktir/motifs.py, src/cktir/spice_partition.py, src/cktir/refactor.py, src/cktir/cli/_ir.py, src/cktir/__init__.py, docs/architecture.md
+LOC quota & stop conditions: <= +70 net src LOC; stop if any module > 600 LOC or guardrail fails
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_hierarchy_contracts.py tests/test_v32_architecture_guardrails.py tests/test_packaging_and_docs_hygiene.py
```

```text
Track / Wave: PR-1A (Wave 1A — parallel with PR-1B, PR-1C, PR-1D)
Repository & branch: why250/cktir, feat/hierarchy-digital-motifs, base origin/main@<post_wave0_sha>
Plan path: docs/plans/flat-hierarchy-refactoring-plan.md
Allowed write-set: src/cktir/motifs.py, tests/test_digital_motifs.py
Forbidden shared files: src/cktir/hierarchy_refactor.py, src/cktir/spice_partition.py, src/cktir/cli/_ir.py, src/cktir/__init__.py
+LOC quota & stop conditions: <= +120 net src LOC; motifs.py <= 600 LOC; zero regressions on existing analog motif tests
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_digital_motifs.py tests/test_v32_architecture_guardrails.py
```

```text
Track / Wave: PR-1B (Wave 1B — parallel with PR-1A, PR-1C, PR-1D)
Repository & branch: why250/cktir, feat/hierarchy-refactor-engine, base origin/main@<post_wave0_sha>
Plan path: docs/plans/flat-hierarchy-refactoring-plan.md
Allowed write-set: src/cktir/hierarchy_refactor.py, tests/test_hierarchy_refactor.py
Forbidden shared files: src/cktir/motifs.py, src/cktir/spice_partition.py, src/cktir/svs.py, src/cktir/cli/_ir.py, src/cktir/__init__.py
+LOC quota & stop conditions: <= +240 net src LOC; hierarchy_refactor.py <= 600 LOC; check_svs == EQUIVALENT mandatory on every refactored Design
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_hierarchy_refactor.py tests/test_v32_architecture_guardrails.py
```

```text
Track / Wave: PR-1C (Wave 1C — parallel with PR-1A, PR-1B, PR-1D)
Repository & branch: why250/cktir-flow, feat/guard-isolated-and-flat-hint, base origin/main
Plan path: why250/cktir:docs/plans/flat-hierarchy-refactoring-plan.md
Allowed write-set: src/cktir_flow/sketch/guard.py, tests/test_sketch_guard_isolated.py
Forbidden shared files: src/cktir_flow/corridor.py, src/cktir_flow/net_router.py, src/cktir_flow/compiler.py
+LOC quota & stop conditions: <= +60 net src LOC; total src/cktir_flow/ <= 10,000 LOC
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_sketch_guard_isolated.py
```

```text
Track / Wave: PR-1D (Wave 1D — parallel with PR-1A, PR-1B, PR-1C)
Repository & branch: why250/cktir-eda, fix/g2-iso-and-pin-align, base origin/main@54ff68d
Plan path: why250/cktir:docs/plans/flat-hierarchy-refactoring-plan.md
Allowed write-set: src/cktir_eda/fidelity_bridge.py, src/cktir_eda/gate_execution.py, tests/test_g2_single_device_and_pin_align.py
Forbidden shared files: src/cktir_eda/pdk_profile.py, src/cktir_eda/g2_review_pack.py
+LOC quota & stop conditions: <= +120 net src LOC; zero regressions on verify_project_gates.py tests
Verification commands: ruff check src tests && PYTHONPATH=src pytest -q tests/test_g2_single_device_and_pin_align.py tests/test_verify_project_gates.py
```
