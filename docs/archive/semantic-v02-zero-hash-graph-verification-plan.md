# Zero-Hash Semantic Source & Compile-Time Graph Verification Plan (`v5.5.x`)

- **Status**: `Done` (Implemented in `why250/cktir` `PR #123` & `PR #124`, paired with `why250/cktir-flow` `PR #124`)
- **Baseline**:
  - `why250/cktir`: `main@806bdf3` (`v5.4.1` + `Unreleased` semantics `v0.1`, verified `2026-12-21`): `52` modules in `src/cktir/`, `11,355 / 11,500` non-blank/non-comment code LOC per `tests/test_v32_architecture_guardrails.py:_nonblank_loc` (`145` LOC hard-cap headroom; `5` LOC above the `11,350` steady-state plugin extraction trigger in `docs/architecture.md` Section 5), `src/cktir/semantics.py` at `286 / 600` code LOC, `src/cktir/cli/_ir.py` at `225 / 250` code LOC, `10` tests in `tests/test_semantics.py`, `22` internal benchmark circuits with `0` hard-gate violations, `dependencies = []`
  - `why250/cktir-flow`: `main` (`PR #122`–`#123` merged): `src/cktir_flow/layer_b/semantics_bridge.py:seed_plan_from_semantics`
- **Workflow revision**: `why250/cktir@806bdf3` (`docs/development-workflow.md`)
- **Target repositories and compatibility constraints**:
  - `why250/cktir`: `cktir/v0.2` additive schema convergence (`cktir/v0.1` and `cktir-semantics/v0.1` 100% read-compatible, `API_VERSION == 2` unchanged, `dependencies = []`, `<= 11,500` total code LOC, `<= 600` code LOC/module, `<= 250` code LOC/CLI module)
  - `why250/cktir-flow`: out-of-the-box `Mapping`-HIR compatibility with existing `semantics_bridge.py`, plus optional `~12`-LOC companion `PR-3`
- **Objective**: Refactor `cktir`'s optional semantic layer from verbose hash-stamped JSON (`cktir-semantics/v0.1`) to a unified, zero-hash universal-circuit-language architecture (`cktir-semantics/v0.2`) featuring a single non-overlapping IR ontology, compact surface syntax (with `<start:end>` bus slices) desugaring into a canonical `Mapping`-based Semantic HIR, two-tier compile-time verification over the universal signal graph `G_sig`, `rename_net` refactoring closure, and LSP-style 3-tier progressive context projection.
- **Related Docs**: [`docs/architecture.md`](../architecture.md), [`docs/development-workflow.md`](../development-workflow.md), [`docs/spec-v0.2.md`](../spec-v0.2.md), [`docs/archive/semantic-ir-to-flow-pipeline-plan.md`](semantic-ir-to-flow-pipeline-plan.md), [`schemas/cktir-v0.2.schema.json`](../../schemas/cktir-v0.2.schema.json)

---

## 0. Architectural First Principles (Universal Circuit Language)

1. **Three-Layer Lossless Schematic ↔ Text Decomposition:** Beyond bare SPICE, a readable schematic carries (1) **Electrical Topology** (`.ckt.json` baseline, `1-WL SVS` invariant), (2) **Analog Semantics** (`constraints.match` + `semantics` for signal flow, supplemental rails, blocks, feedback loops, and intent notes), and (3) **Layout Topology Intent** (`plan.json` relative placement/symmetry without brittle `(x, y)` coordinates).
2. **One Concept, One Canonical Home (Anti-Patch Ontology):** Never maintain parallel duplicate DSLs for the same circuit concept. `ports` owns port categories (`power`, `clock`, `bias`, `digital`, `signal`), `constraints.match` is the sole canonical home for device matching (binding, Merkle-hashed, `@match`-synced, exported to ALIGN/KLayout), and `semantics` owns non-binding mechanism/intent annotations (SVS and Merkle transparent). Legacy `hints.flow` and `semantics.matching` remain read-compatible aliases folded cleanly during normalization.
3. **Surface Syntax Desugars to Canonical Semantic HIR:** Like AST → HIR lowering in modern compilers, `.ckt.json` keeps compact zero-hash surface syntax (supporting `<start:end>` / `[start:end]` bus slices), while in-memory normalization lowers both `v0.2` compact forms and `v0.1` legacy arrays into one canonical `Mapping`-based Semantic HIR consumed uniformly by verifiers, summary renderers, and `cktir-flow`.
4. **Two-Tier Universal `G_sig` Verification Replaces Source Hashes:** Static graph verification runs on the live circuit (stripping rails and uppercase `"B"`, `"SUB"`, `"DNW"`, `"ISO"` substrate/well pins while including hierarchical `instances` and `mutual` inductor couplings). Definite structural errors emit `warning` (enforced by `cktir validate --strict` and filtered out by `filter_fresh_semantics`); heuristic topological advisories emit `info` (reported by `cktir semantics audit` without false-failing differential loads or switched/cross-hierarchy loops).
5. **LSP-Style 3-Tier Progressive Context:** Preserve strict anti-bloat scaling for large hierarchical chips: **Tier-1A** (`cktir index --view summary`, 1 line per module, `<= 220` chars/line), **Tier-1B** (`cktir index --module <M> --view semantic` / `cktir semantics summary`, `<= 600`-char focal module card), and **Tier-2** (full `.ckt.json` source on demand).

---

## 1. Problem and Code-Audited Evidence

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Inline motif/hash bloat, `seed` persistence, and missing bus-slice refs | `src/cktir/semantics.py:seed_semantics_from_motifs` & `compute_local_topo_hash` persist deterministic motifs + 6-key envelopes (`id`, `source`, `confidence`, `basis`, `topo_hash`) into `.ckt.json`. Measured prior to refactor on `main@806bdf3`: `FIVE_T_OTA` `2,225` chars (`4.66x` SPICE), `FOLDED_CASCODE_OTA` `3,627` chars (`5.29x` SPICE), `RRIO_OPAMP` `3,792` chars (`5.59x` SPICE). `src/cktir/parser.py:_expand_bus_token` (`L27-37`) is not reused for `semantics` refs, forcing expanded lists on bus arrays (`C<0:7>`). | Never persist `topo_hash` or deterministic motifs into `.ckt.json` by default (`motifs.py` computes them live in `< 1 ms`). Compact zero-hash `v0.2` surface syntax supports `<start:end>` / `[start:end]` slices (`<= 400` chars typical OTA intent). |
| **G2** | Split-brain IR ontology & AST refactoring drift | `constraints.match` is checked by `src/cktir/erc.py:_check_constraints` (`L103-136`), synced by `src/cktir/refactor.py:_find_matched_peers` (`L75-83`), hashed by `src/cktir/index.py:_module_canonical_payload` (`L92`), and exported by `src/cktir/layout_constraints.py:_extract_symmetry_and_groups` (`L60-75`), whereas `semantics.matching` is ignored by all four core modules and read only by `cktir-flow`'s `semantics_bridge.py`. `hints.flow` overlaps `semantics.signal_paths`; `ports` power categories overlap `semantics.rails`. Worse, `src/cktir/refactor.py:_apply_rename_net_in_dict` (`L217-224`) updates `devices`, `instances`, and `hints.flow` but leaves `semantics` net references dangling. | Codify **One Concept, One Canonical Home** (`constraints.match` canonical; `hints.flow` and `semantics.matching` read-compatible aliases folded into Semantic HIR; `ports` merged with supplemental `semantics.rails`). Extend `_apply_rename_net_in_dict` to update `semantics` net references atomically. |
| **G3** | Cross-repo HIR contract mismatch with `cktir-flow` | `why250/cktir-flow:src/cktir_flow/layer_b/semantics_bridge.py:seed_plan_from_semantics` calls `cktir.semantics.filter_fresh_semantics(module)` and guards `blocks`, `signal_paths`, `feedback_nets`, and `matching` with `if not isinstance(..., Mapping): continue`. Returning raw compact `v0.2` surface shapes (`dict` map for `blocks`, `list[list[str]]` for `signal_paths`, `list[str]` for `feedback_nets`) would silently discard 100% of `v0.2` semantics in `cktir-flow`. | Lower compact `v0.2` surface syntax and legacy `v0.1` entries inside `normalize_semantics(module)` / `filter_fresh_semantics(module)` into the canonical `Mapping`-based HIR so existing `cktir-flow` consumes `v0.2` immediately with zero breakage. |
| **G4** | Hash-only check misses electrical truth & universal circuit edge cases | `src/cktir/semantics.py:_check_entry` (`L66-127`) only checks name existence and `topo_hash` equality. Universal graph verification must handle uppercase `"B"`, `"SUB"`, `"DNW"`, `"ISO"` substrate/well pins (`src/cktir/model.py:DEVICE_SPECS`, `L19-24`), explicit `semantics.rails` power domains, pure-instance hierarchical modules (`benchmarks/sar_adc/sar_adc_top.ckt.json`), `mutual` (`K`) inductors with `pins == {}` and `params["l1"|"l2"]` (`model.py:L28`, `erc.py:L145-151`), and reuse directed SCC feedback modeling (`src/cktir/motifs.py:find_symmetry_safe_feedback_nets`, `L218-339`). | Build universal `G_sig` stripping rails (auto-merged with `semantics.rails`) and uppercase `"B"`, `"SUB"`, `"DNW"`, `"ISO"` pins, adding `K <-> l1, l2` mutual edges and hierarchical `instances`. Verify `signal_paths`, `blocks`, matching groups, `feedback_nets` (reusing directed SCC), and `intent_notes`. |
| **G5** | `cktir validate --strict` false-positive escalation hazard | `src/cktir/erc.py:lint_design` (`L213-229`) never invokes `audit_semantics(mod)`. Meanwhile, `src/cktir/cli/_ir.py:_cmd_validate` (`L21`) and `src/cktir/workbench.py:WorkbenchKernel.validate` (`L78-79`) fail `--strict` on ANY `severity == "warning"`. Emitting heuristic checks (`BLOCK_DISCONNECTED` on differential loads `R_P/R_N` or StrongARM precharge pairs; `FEEDBACK_OPEN_LOOP` on unity-gain/clocked/cross-hierarchy loops) as `warning` would break CI on valid analog circuits. | Split diagnostics into **Tier-W** (`severity="warning"`, definite errors wired into `lint_design` and filtered by `filter_fresh_semantics`) and **Tier-I** (`severity="info"`, heuristic advisories shown only in `audit_semantics`, never failing `--strict` and never silently dropping user intent). |
| **G6** | Multi-module Tier-1 index token scaling | `src/cktir/index.py:_compact_motif_tags` (`L19-28`) already emits live `kind(dev1,dev2)` motif tags on 1 line (`~150` chars/module), though it lacks verified high-level `blocks`/`flows` tags. Dumping 600-char multi-line YAML summaries into `cktir index --view summary` across `122`-module projects (`serdes_sky130`) would bloat Tier-1 output to `~73 KB` (`~20k` tokens). | Keep **Tier-1A** (`cktir index --view summary`) strictly 1 line/module (`<= 220` chars/line, adding compact `blocks=[...]` and endpoint `flows=[in->out]`). Provide **Tier-1B** (`view="semantic"` scoped to `--module` or root, plus `cktir semantics summary`) for the `<= 600`-char focal module card. |

---

## 2. Goals, Non-Goals, and Hard Invariants

### Goals
1. Establish a single non-overlapping IR ontology (`ports` / `devices` / `constraints.match` / `semantics` / `extensions`) with zero duplicate DSLs.
2. Eliminate `topo_hash` and persisted deterministic motifs from `.ckt.json` source files while supporting compact zero-hash syntax and `<start:end>` bus slices.
3. Guarantee 100% compatibility with `why250/cktir-flow`'s `semantics_bridge.py` via canonical `Mapping`-based HIR lowering.
4. Catch definite semantic errors at compile time via `cktir validate --strict` with zero false-positive failures on valid analog/RF/hierarchical circuits.
5. Keep Tier-1 repository indexing bounded on 100+ module projects while offering single-call fused semantic cards for focused modules.

### Non-Goals
- Do **NOT** store 2D schematic `(x, y)` coordinates, corridors, or `plan.json` layout directives in `cktir`.
- Do **NOT** create mandatory sidecar `.sem.json` files or write hashes into `.ckt.json`.
- Do **NOT** add third-party runtime dependencies (`src/cktir/` remains 100% pure Python stdlib).
- Do **NOT** alter electrical Merkle hashes (`src/cktir/index.py:_module_canonical_payload`) or `1-WL SVS` (`src/cktir/svs.py`) based on `semantics`.
- Do **NOT** silently drop user intent entries in `filter_fresh_semantics()` due to heuristic `Tier-I` (`info`) advisories.

### Hard Invariants & Guardrails
- **Dependencies & License**: `pyproject.toml` `dependencies = []`, Python `>= 3.11`, Apache-2.0 clean repository.
- **LOC Guardrails** (`tests/test_v32_architecture_guardrails.py`): Total `src/cktir/**/*.py` non-blank/non-comment LOC `<= 11,500` (baseline `11,355`, headroom `145` LOC), per-module `<= 600` LOC, CLI per-module `<= 250` LOC (`src/cktir/cli/_ir.py` baseline `225 / 250`, hard target `<= 245`).
- **Electrical & SVS Invariance**: For any circuit `C`, `emit_netlist(C) == emit_netlist(enrich(C))` and `check_svs(C, strip_semantics(enrich(C))).equivalent == True`.
- **Determinism**: Identical IR + semantics produce byte-identical `normalize_semantics`, `synthesize_semantics`, `audit_semantics`, and `render_semantics_summary` output.
- **Full CI Green**: Every implementation PR must pass all required GitHub Actions CI jobs on the pushed head before review/merge.

---

## 3. Execution Matrix & Sequenced PR Specifications

| PR | Repo / Version | Fixes | Depends On | Est. Net Code LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|
| **PR-0 (this PR)** | `why250/cktir` (`Docs`) | Plan Gate | None | `0` (docs only) | Low | `0s` |
| **PR-1** | `why250/cktir` (`v5.5.1`, `Milestone`) | G1, G2, G3, G4 | PR-0 approval | `-5` to `+20` (`semantics.py` `~290–305` LOC) | Medium | `+0.5s` (unit) |
| **PR-2** | `why250/cktir` (`v5.5.2`, `Milestone`) | G5, G6 | PR-1 | `+10` to `+20` (`_ir.py <= 245 / 250` LOC) | Low | `+0.5s` (unit) |
| **PR-3 (companion)** | `why250/cktir-flow` (`Patch`) | G2/G3 auto-synth | PR-1 | `~12` LOC | Low | `+1s` (bridge) |

### PR-1 (`v5.5.1`): Surface-to-Canonical Semantic HIR, Bus-Slice Expansion, Universal Two-Tier `G_sig` Verification & `rename_net` Closure
- **Fixes Gaps:** `G1`, `G2`, `G3`, `G4`
- **Target Files:**
  - `src/cktir/semantics.py`
  - `src/cktir/refactor.py`
  - `src/cktir/__init__.py`
  - `schemas/cktir-v0.2.schema.json`
  - `docs/spec-v0.2.md`
  - `tests/test_semantics.py`
- **Internal Slice Commits:**
  - **S1.1**: Update `schemas/cktir-v0.2.schema.json` and `docs/spec-v0.2.md` to accept compact zero-hash `v0.2` alongside `v0.1`; implement `normalize_semantics(module)` desugaring + `parser._expand_bus_token` slice expansion.
  - **S1.2**: Implement `build_signal_graph(module)` (uppercase `B`/`SUB`/`DNW`/`ISO` + rail stripping, `mutual` `K <-> l1, l2` edges, hierarchical `instances`), Tier-W / Tier-I verifiers (reusing `motifs.py:find_symmetry_safe_feedback_nets` SCC model for feedback loops), and `synthesize_semantics(module)` fusing `ports` + `motifs.py` + `constraints.match` + legacy `hints.flow` + `filter_fresh_semantics(module)`.
  - **S1.3**: Extend `src/cktir/refactor.py:_apply_rename_net_in_dict` to update `semantics` net references atomically (`rails`, `signal_paths`, `feedback_nets`, `intent_notes.refs`, and `v0.1` `motifs[].nets`), update `seed_semantics_from_motifs` to zero-hash minimal default, and expand `tests/test_semantics.py` with positive/negative counterexample tests.
- **Interface & Schema Contracts:**
  - `SEMANTICS_SCHEMA = "cktir-semantics/v0.2"` (accepts `v0.1` and `v0.2` on read; `schema` key optional on disk).
  - Compact `v0.2` surface syntax on disk:
    - `rails`: `{"power": [...], "ground": [...], "mid": [...]}` (supplemental internal/mid rails only; port categories stay in `ports`)
    - `blocks`: `dict[str, list[str]]` (e.g. `{"cdac": ["C_P<0:7>", "C_N<0:7>"]}`) or legacy list of dicts
    - `signal_paths`: `list[list[str]]` (e.g. `[["VINP", "M1", "M3", "VOUT"]]`) or legacy list of dicts
    - `feedback_nets`: `list[str | dict[str, Any]]` (e.g. `["VOUT"]` or `{"net": "VOUT", "devices": ["C_C", "R_Z"]}`)
    - `intent_notes`: `list[dict[str, Any]]` (e.g. `[{"refs": ["M1", "M2"], "text": "..."}]`)
    - Legacy `v0.1` `matching` and `motifs` arrays remain accepted on read; `constraints.match` is the canonical matching source.
  - `normalize_semantics(module: Module) -> dict[str, Any]`: expands `<start:end>` / `[start:end]` tokens via `parser._expand_bus_token` and lowers surface forms into canonical `Mapping`-based HIR lists (`blocks: [{"id": ..., "devices": [...]}]`, `signal_paths: [{"id": ..., "path": [...]}]`, `feedback_nets: [{"net": ..., ...}]`, `matching: [{"devices": [...]}]`).
  - `filter_fresh_semantics(module: Module) -> dict[str, Any]`: returns canonical HIR with only Tier-W invalid entries removed (100% compatible with `cktir-flow`'s `semantics_bridge.py`); preserves Tier-I (`info`) entries intact.
  - `synthesize_semantics(module: Module) -> dict[str, Any]`: fuses `ports` rails + `motifs.py` (`classify_rails`, `detect_motifs`) + `constraints.match` + legacy `hints.flow` + `filter_fresh_semantics(module)` into a complete in-memory Canonical Semantic HIR.
  - `audit_semantics(module: Module, *, include_advisories: bool = True) -> SemanticsAuditReport`:
    - **Tier-W (`severity="warning"`, blocking under `--strict`, filtered by `filter_fresh_semantics`)**: `SEMANTICS_DANGLING_REF`, `SEMANTICS_RAIL_CONFLICT`, `SEMANTICS_PATH_BROKEN`, `SEMANTICS_MATCH_KIND_MISMATCH`, `SEMANTICS_SCHEMA_UNKNOWN`.
    - **Tier-I (`severity="info"`, advisory only, emitted when `include_advisories=True`, never fails `ok` or `--strict`, never dropped by `filter_fresh_semantics`)**: `SEMANTICS_BLOCK_DISCONNECTED`, `SEMANTICS_MATCH_PARAM_DIFF`, `SEMANTICS_FEEDBACK_OPEN_LOOP`.
    - `SemanticsAuditReport` keeps backward-compatible `fresh_count`, `stale_count`, `dangling_count`, `diagnostics` fields alongside `warning_count` and `advisory_count`; `ok` is `True` when no Tier-W (`warning`) or error diagnostics exist.
  - `seed_semantics_from_motifs(module: Module, *, merge: bool = True, include_motifs: bool = False) -> dict[str, Any]`: defaults to zero-hash minimal skeleton seeding (no `topo_hash`, and `include_motifs=False` by default so `.ckt.json` is never bloated with deterministic motifs unless explicitly requested). Retain thin `compute_local_topo_hash` compatibility shim only if needed to avoid breaking public `cktir.__all__` imports during `v5.x`, while never emitting `topo_hash` in default output.
- **Risk & Mitigation:**
  - **Risk:** `src/cktir/` total code LOC approaches `11,500` (`11,355` baseline, `145` headroom).
  - **Mitigation:** Offset `G_sig` + HIR normalization code by removing persisted motif-merge boilerplate and hash-checking paths inside `semantics.py` and reusing `parser._expand_bus_token` + `motifs.find_symmetry_safe_feedback_nets` (`net -5 to +20` LOC). Stop and apply the `interop_vlsir.py` extraction trigger (`docs/architecture.md` Section 5) only if total projected LOC exceeds `11,480`.
  - **Risk:** False-positive errors on `mutual` (`K`) T-Coil paths, substrate-shared devices, or differential loads.
  - **Mitigation:** Cover all three explicitly as unit counterexamples in `tests/test_semantics.py`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_semantics.py tests/test_v32_architecture_guardrails.py tests/test_packaging_and_docs_hygiene.py
  ```
  - `tests/test_semantics.py`: `>= 20` tests passing (surface-to-HIR lowering, `<0:7>` bus-slice expansion, uppercase `B`/`SUB`/`DNW`/`ISO` stripping, `mutual` `K` coupling edges, pure-instance hierarchy, Tier-W vs. Tier-I separation, `rename_net` sync on `semantics`, `v0.1` compat, `1-WL SVS` invariance).
  - `src/cktir/semantics.py` `<= 320` non-blank LOC; total `src/cktir/` `<= 11,480` non-blank LOC.
  - Zero `topo_hash` keys emitted by default `seed_semantics_from_motifs()`.

### PR-2 (`v5.5.2`): Compile-Time Tier-W Semantic Lint in `cktir validate` & 3-Tier Progressive `cktir index` Projection
- **Fixes Gaps:** `G5`, `G6`
- **Target Files:**
  - `src/cktir/erc.py`
  - `src/cktir/index.py`
  - `src/cktir/workbench.py`
  - `src/cktir/cli/_ir.py` (keep strictly `<= 245 / 250` non-blank LOC — push all logic into `index.py` / `semantics.py`)
  - `src/cktir/mcp_server.py`
  - `tests/test_semantics.py`
- **Interface & Schema Contracts:**
  - `src/cktir/erc.py:lint_design(design, *, max_devices_per_module=100)`: when `mod.semantics` is non-empty, appends `audit_semantics(mod, include_advisories=False).diagnostics` (Tier-W warnings only).
  - **Tier-1A (`src/cktir/index.py`)**: keeps `format_index_text` strictly **1 line per module** (`<= 220` chars/line), appending compact verified semantic tags (`blocks=[...]` and endpoint `flows=[in->out]`) when present, with zero change to `_module_canonical_payload` Merkle hashes.
  - **Tier-1B (`src/cktir/workbench.py`, `src/cktir/cli/_ir.py`, `src/cktir/mcp_server.py`)**: extends `WorkbenchKernel.index(..., view="full" | "summary" | "entries" | "semantic")` so `view="semantic"` (scoped to `--module` or root, defaulting `depth=0` when `--module` is passed) and `cktir semantics summary` emit the `<= 600`-char fused card (ports + `constraints.match` + live `motifs/rails` + verified `semantics`).
- **Risk & Mitigation:**
  - **Risk:** `src/cktir/cli/_ir.py` is already at `225 / 250` non-blank LOC (`25` LOC headroom).
  - **Mitigation:** Only add `"semantic"` to the existing `--view` choices tuple and update concise help strings (`+2` to `+5` LOC net); keep all formatting inside `index.py` and `semantics.py`.
  - **Risk:** `cktir validate --strict` fails on existing examples/benchmarks carrying legacy malformed semantics.
  - **Mitigation:** Tier-I advisories are excluded from `lint_design`, and all `22` internal + `15` external PDK benchmarks are verified under `validate --strict` in CI.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_semantics.py tests/test_v32_architecture_guardrails.py
  PYTHONPATH=src python3 -m cktir.cli validate --strict examples/diff_stage.ckt.json benchmarks/sar_adc/sar_adc_top.ckt.json
  PYTHONPATH=src python3 -m cktir.cli bench --suite all --skip-render
  ```
  - `src/cktir/cli/_ir.py` `<= 245 / 250` non-blank LOC; `src/cktir/` total `<= 11,500` non-blank LOC.
  - `cktir index --view summary` stays `<= 220` chars/line on `122`-module SerDes projects.
  - `cktir index --module <M> --view semantic` returns the fused card in `<= 600` chars of semantic overhead per focal module.
  - `0` `--strict` false positives across all `22` internal and `15` external PDK benchmarks.

### PR-3 (`why250/cktir-flow`, Companion Patch): Auto-Synthesize Canonical Semantic HIR in `semantics_bridge.py`
- **Fixes Gaps:** `G2` / `G3` auto-synthesis
- **Target Files:** `src/cktir_flow/layer_b/semantics_bridge.py`, `tests/`
- **Contract:** Update `_load_fresh_semantics(module)` to prefer `cktir.semantics.synthesize_semantics(module)` (falling back gracefully to `filter_fresh_semantics(module)` on older `cktir`), unlocking `--use-cktir-semantics` even on modules that declare only `ports` / `constraints.match` / `hints.flow` without an explicit `semantics` block.

---

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@806bdf3`) | Target After Plan (`PR-1` + `PR-2`) |
|---|---|---|
| `src/cktir/` total non-blank LOC | `11,355 / 11,500` (`145` headroom) | `<= 11,390 / 11,500` (net `+5` to `+40` LOC) |
| `src/cktir/cli/_ir.py` non-blank LOC | `225 / 250` (`25` headroom) | `<= 245 / 250` |
| `src/cktir/semantics.py` non-blank LOC | `286 / 600` | `<= 320 / 600` |
| `FOLDED_CASCODE_OTA` inline IR+Sem size | `3,627` chars (`5.29x` SPICE) | `<= 1,900` chars (`~2.7x` SPICE, `~300` chars intent) |
| `topo_hash` / audit envelope in `.ckt.json` | Required per seeded entry | `0` (completely eliminated from default output) |
| Universal `G_sig` checks (`path`/`block`/`match`/`loop`/`K`/`bus`) | `0` (name + hash only) | Tier-W + Tier-I active in `< 1 ms` with `0` `--strict` false positives |
| Tier-1A `cktir index --view summary` line length | `~150` chars/line (motifs only) | `<= 220` chars/line (motifs + compact verified `blocks`/`flows`) |
| Tier-1B focal semantic card overhead | Separate `cktir_semantics` call | `<= 600` chars/module in 1 call |
| `cktir-semantics/v0.1` & `cktir-flow` read compat | Native (`v0.1` only) | `100%` preserved via canonical `Mapping`-HIR lowering |
| `tests/test_semantics.py` pass count | `10` passing | `>= 20` passing |

---

## 5. Risks, Rollback, and Stop Conditions

- **LOC Budget Watch:** Because `main@806bdf3` sits at `11,355 / 11,500` code LOC (`5` LOC above the `11,350` extraction trigger noted in `docs/architecture.md` Section 5), any future milestone exceeding `11,480` LOC should execute the documented `interop_vlsir.py` (`291` LOC) extraction rather than raising the hard cap.
- **CLI Ceiling (`_ir.py`):** Keep `_ir.py <= 245 / 250` LOC; place all semantic rendering/indexing helpers in `semantics.py` and `index.py`.
- **Rollback:** `PR-3` (`cktir-flow`), `PR-2`, and `PR-1` revert independently in reverse dependency order (`PR-3` → `PR-2` → `PR-1`) with zero migration cost because `semantics` remains strictly optional and `cktir/v0.1` + `cktir-semantics/v0.1` fixtures stay untouched.
- **Stop Conditions:** Halt and return to the Plan Gate if (a) projected `src/cktir/` total non-blank LOC exceeds `11,500` or `_ir.py` exceeds `250`, (b) any existing benchmark fails `validate --strict` or `1-WL SVS` parity after `seed -> strip`, or (c) `cktir-flow`'s `semantics_bridge.py` drops any `v0.2` semantic field after lowering.
