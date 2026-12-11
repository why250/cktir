# CktIR × Analog Canvas Loose-Coupled Interoperability Plan (`v3.0.1 – v3.1.0`)

> **Baseline:** `main@94946af` (`35` Python files in `src/cktir/`, `14,974` non-blank/non-comment LOC under `<= 15.5k LOC` cap, `0` third-party runtime deps, `194 passed` in `pytest -q`, `22` verified dual-pillar benchmark modules).
> **Objective:** Enable lossless, license-clean, out-of-process interoperability between **`cktir`** (`Apache-2.0`, coordinate-free IR & signoff engine), **`cktir-flow`** (`Apache-2.0`, deterministic heavy layout compiler), and **`cascode-ai/analog-canvas`** (`AGPL-3.0-only`, interactive human-in-the-loop schematic editor) via open **SPICE + RNL (`0.4`/`0.6`)** data exchange and dual-MCP workflows — without embedding any AGPL code, Node.js runtime, or GUI editor into `cktir`.
> **Related Docs:** Companion to [`why250/cktir-flow`](https://github.com/why250/cktir-flow) (`docs/analog-canvas-bridge-plan.md`), [`docs/architecture.md`](architecture.md), and [`docs/improvement-plan-template.md`](improvement-plan-template.md).

---

## 1. Tri-Repo Role Separation & License Boundary

| Repository | License | Stack | Primary Responsibility | Explicit Non-Goal |
|---|---|---|---|---|
| **`why250/cktir`** | `Apache-2.0` | Python 3.11+ (stdlib-only) | Coordinate-free IR, ERC, 1-WL SVS, multi-sim (`ngspice`/`Xyce`), PVT+MC Pareto sizing, PEX/LVS export, `cktir bench`, low-token MCP kernel | Interactive drag-and-drop canvas editor, Node.js build chain, or any `AGPL-3.0` dependency |
| **`why250/cktir-flow`** | `Apache-2.0` | Python + `highspy`/`scipy` | Deterministic automatic placement & routing (`50–300+` device pages) emitting audited SVG and geometry-rich RNL / Portable JSON | Manual GUI editing or browser hosting |
| **`cascode-ai/analog-canvas`** | `AGPL-3.0-only` | TypeScript / Node 24 / pnpm | Interactive human-in-the-loop schematic editing, Razavi-style manual polish, PowerPoint embedding, public circuit Gallery | Replacing `cktir` as the AI Agent's primary coordinate-free IR or replacing `cktir-flow` as `cktir`'s headless `SchematicCompilerPlugin` |

### Mandatory Legal & Architectural Guardrails
1. **Strict Out-of-Process Data Boundary**: Never copy, vendor, statically link, or bundle any `cascode-ai/analog-canvas` source code or npm package into `src/cktir/`. Interoperability occurs strictly via **plain-text/JSON interchange files** (SPICE+RNL, standard SPICE, or independently documented JSON formats) or independent user-configured MCP servers.
2. **No Duplicate Headless Rendering Plugin**: Do **not** wrap `analog-canvas`'s headless CLI as a `cktir.schematic_compilers` plugin; automated deterministic compilation remains owned by `cktir` (`builtin`) and `cktir-flow` (`flow`).
3. **Core LOC Cap (`<= 15.5k LOC`)**: Current `src/cktir/` sits at `14,974 LOC` (`526 LOC` headroom). All `cktir`-side interoperability hardening must stay under **`+160 LOC` net**.

---

## 2. Code-Audited Gaps (`main@94946af`)

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **AC1** | **RNL Exporter Hardcodes Coarse Grid & Omits Instances/Ports** | `src/cktir/backends_eda.py:RNLBackend._module_rnl_comments` (L543–566): uses legacy `_compute_grid_positions(mod)` (`120px` stride), emits `@PLACE` only for `mod.devices`, and omits hierarchical `mod.instances` (`X*`), module ports, and optional external placement injection from `cktir-flow`. | `RNLBackend` supports optional geometry hook injection (falling back to deterministic stdlib grid), emits `@PLACE` for both devices and instances plus `@PORT` metadata in clean `RNL 0.4` comments readable by `analog-canvas` (`rnl core 0.6.0` backward-compatible with `0.4`). |
| **AC2** | **Unverified SPICE+RNL Import Roundtrip & SVS Gate** | `src/cktir/import_spice.py:import_spice_text` (L78): skips `*` comment lines (including `*# @...` RNL directives), so structural netlists survive import in principle, but there is no regression test verifying `cktir -> RNLBackend -> (simulated Analog Canvas edit/re-export with XM1/comment header changes) -> import_spice_text -> check_svs` roundtrip equivalence. | Dedicated `tests/test_analog_canvas_rnl_roundtrip.py` verifies lossless 1-WL SVS roundtrip (`svs.equivalent is True`) across `analog_ip` and `sar_adc` cells, including `analog-canvas` conventions (`*# @VERSION("0.4")`, `XM1` vs `M1` handling, and opaque comment preservation). |
| **AC3** | **Missing Dual-MCP & Human-in-the-Loop Workflow Contract** | `docs/architecture.md`: documents `BackendPlugin` and `SchematicCompilerPlugin`, but does not document the recommended `cktir` (IR/sim/sizing) → `cktir-flow` (auto-layout + RNL export) → `analog-canvas` (interactive polish) → `cktir svs` (verification) loop or dual-MCP agent split. | `docs/architecture.md` documents the clean tri-repo dataflow and dual-MCP separation so AI agents (Claude Code / Codex) never confuse coordinate-free IR edits with canvas geometry edits. |

---

## 3. Execution Matrix (Dependencies, Risk & Budget)

| PR | Target Ver. | Fixes | Depends On | Parallelizable With | Est. Net LOC in `src/cktir/` | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-AC1** | `v3.0.1` | AC1, AC2 | None | `cktir-flow` PR-F1 | `+90` | Low (additive RNL metadata + pure unit tests) | `< +1s` |
| **PR-AC2** | `v3.0.2` | AC3 | PR-AC1 | `cktir-flow` PR-F2 | `+30` (CLI `--rnl` / doc sync) | Low (docs + CLI convenience flag) | `< +1s` |

*Projected `src/cktir/` total after `PR-AC1 – PR-AC2`: **`~15,094 LOC`** (`~406 LOC` remaining headroom under `<= 15.5k LOC`, `0` third-party runtime dependencies).*

---

## 4. Sequenced PR Specifications

### PR-AC1 (`v3.0.1`): Geometry-Aware `RNLBackend` Hook & SPICE+RNL Roundtrip SVS Gate
- **Fixes Gaps:** `AC1`, `AC2`
- **Target Files:**
  - `src/cktir/backends_eda.py`
  - `tests/test_analog_canvas_rnl_roundtrip.py`
- **Interface & Schema Contracts:**
  - `RNLBackend.emit_netlist(self, design: Design, *, placements: Mapping[str, Mapping[str, tuple[float, float, str]]] | None = None) -> str`
    - Optional `placements[module_name][ref] = (x, y, orient)` allows `cktir-flow` (or any layout plugin) to inject exact solved coordinates without duplicating SPICE netlist formatting.
    - When `placements` is `None`, falls back deterministically to `_compute_grid_positions(mod)` (100% backward compatible).
  - Emit `*# @PLACE("<inst>", x=..., y=..., orient="R0", role="instance")` for `mod.instances` in addition to `mod.devices`.
- **Concrete Implementation Steps:**
  1. Extend `RNLBackend._module_rnl_comments()` to accept optional `module_placements` and emit `@PLACE` entries for both `mod.devices` and `mod.instances` in canonical sorted order.
  2. Keep `*# @VERSION("0.4")` header compatible with `analog-canvas`'s `rnl core 0.6.0` reader.
  3. Add `tests/test_analog_canvas_rnl_roundtrip.py` verifying:
     - `cktir` → `RNLBackend.emit_netlist()` → `import_spice_text()` → `check_svs()` passes (`equivalent=True`) on representative Pillar 1 (`01_five_t_ota`, `04_folded_cascode_ota`, `08_bandgap_ref`) and Pillar 2 (`strongarm_comp`, `sar_adc_top`) designs.
     - Re-importing an `analog-canvas`-style modified SPICE+RNL file (with extra `*# @WIRE` / `*# @LABEL` comments) strips layout comments cleanly and detects intentional topology edits via `check_svs()`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT add `analog-canvas` Portable Project JSON serialization inside `src/cktir/` (that belongs in `cktir-flow`, which owns exact routed geometry).
  - Do NOT break existing `RNLBackend.emit_netlist(design)` 1-argument call signature.
- **Risk & Mitigation:**
  - **Risk:** `analog-canvas` may export MOSFETs as `XM1` when bound to a PDK subcircuit model, causing naive ref-name mismatch during re-import.
  - **Mitigation:** Document and test `check_svs()` structural 1-WL isomorphism (which is invariant to instance renaming) alongside `import_spice_text()` subcircuit call handling.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_analog_canvas_rnl_roundtrip.py
  PYTHONPATH=src pytest -q
  ```
  - `100%` of tested Pillar 1/2 designs pass `RNLBackend` export → `import_spice_text` → `check_svs` (`equivalent is True`).
  - `src/cktir/` non-blank/non-comment LOC remains `<= 15.2k`.

---

### PR-AC2 (`v3.0.2`): Tri-Repo Human-in-the-Loop & Dual-MCP Workflow Documentation
- **Fixes Gap:** `AC3`
- **Target Files:**
  - `docs/architecture.md`
  - `src/cktir/cli.py` *(optional `--with-flow` hint or doc note only if `<= 30 LOC`)*
- **Concrete Implementation Steps:**
  1. Document the complete end-to-end human-in-the-loop workflow in `docs/architecture.md`:
     - Step 1 (`cktir`): Topology authoring, `gm/Id` sizing, PVT+MC Pareto optimization, `@spec` signoff.
     - Step 2 (`cktir-flow`): Automatic deterministic layout compilation → SVG + geometry-rich SPICE+RNL (`.rnl.sp`) export.
     - Step 3 (`analog-canvas`, external): Interactive human drag-and-drop polish, Razavi figure styling, or PowerPoint export.
     - Step 4 (`cktir`): Re-import modified SPICE+RNL via `cktir import-spice` and verify zero unintended electrical drift via `cktir svs`.
  2. Document dual-MCP server separation guidelines (when an agent should invoke `cktir` MCP vs. `analog-canvas` MCP).
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  ```
  - All docs cross-link cleanly; `0` broken references; CI green across Python `3.11 / 3.12 / 3.13`.

---

## 5. Quantitative Acceptance Dashboard

| Metric | Current Baseline (`main@94946af`) | Target After `PR-AC1 – PR-AC2` |
|---|---|---|
| **RNL Export → Re-Import → 1-WL SVS Roundtrip** | Untested (`0` automated tests) | `100%` pass across tested Pillar 1 & Pillar 2 modules |
| **External Geometry Injection in `RNLBackend`** | Unsupported (hardcoded `120px` grid) | Supported via optional `placements` mapping |
| **License Purity (`src/cktir/`)** | `Apache-2.0`, `0` runtime deps | Unchanged (`Apache-2.0`, `0` runtime deps, `0` AGPL code) |
| **Core Package Size (`src/cktir/`)** | `14,974` LOC (`<= 15.5k` cap) | `<= 15,150` LOC (`>= 350` LOC headroom preserved) |
