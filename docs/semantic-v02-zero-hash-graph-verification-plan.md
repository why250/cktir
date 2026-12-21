# Zero-Hash Semantic Source & Compile-Time Graph Verification Plan (`v5.5.x`)

> **Baseline:** `main@806bdf3` (`52` modules in `src/cktir/`, `11,455 / 11,500` non-blank LOC, `semantics.py` `286` non-blank LOC, `10` tests in `tests/test_semantics.py`, `324` non-sim pytest cases passing, `22` internal benchmark circuits with `0` hard-gate violations).
> **Objective:** Refactor `cktir`'s optional semantic layer from verbose hash-stamped JSON (`cktir-semantics/v0.1`) to a **zero-hash declarative source + compile-time signal-graph verification** model (`cktir-semantics/v0.2`), eliminating LLM context bloat on leaf circuits while keeping single-file `.ckt.json` ergonomics and preserving `<= 11,500` core LOC.
> **Related Docs:** [`docs/architecture.md`](architecture.md), [`docs/archive/semantic-ir-to-flow-pipeline-plan.md`](archive/semantic-ir-to-flow-pipeline-plan.md), [`schemas/cktir-v0.2.schema.json`](../schemas/cktir-v0.2.schema.json).

---

## 0. Architectural First Principles

1. **Three-Layer Lossless Schematic ↔ Text Decomposition:** A human-readable analog schematic carries three orthogonal information layers beyond raw SPICE: (1) **Electrical Topology** (`.ckt.json` baseline, 1-WL SVS invariant), (2) **Analog Semantics** (signal flow, power/ground rails, differential pairs, current mirrors, feedback loops, matching intent), and (3) **Layout Topology Intent** (`plan.json` relative placement/symmetry without brittle `(x, y)` coordinates). Separating these three layers enables engineering-lossless bidirectional schematic ↔ text conversion.
2. **Software-Engineering Compiler Analogy (Single-File Source, Zero Hashes):** Like `.ts` or `.rs` source files, `.ckt.json` is declarative source code — it must remain human/LLM-clean with **no machine hashes (`topo_hash`)** and **no 3-file sprawl** (`ckt.json` / `sem.json` / `plan.json`) for simple circuits. Deterministic motifs/rails are derived on the fly (`motifs.py`), `plan.json` and incremental caches belong in derived build directories (`.cktir/build/`), and stale semantic annotations are caught by **compile-time static graph verification** on the live circuit rather than hash matching.

---

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Inline context bloat & machine hash noise in source | `src/cktir/semantics.py:seed_semantics_from_motifs` & `compute_local_topo_hash` persist deterministic motifs + 6-key audit envelopes (`id`, `source`, `confidence`, `basis`, `topo_hash`) into `.ckt.json`. Measured on `main@806bdf3`: `FIVE_T_OTA` bloats to `2,225` chars (`4.66×` SPICE), `FOLDED_CASCODE_OTA` to `3,627` chars (`5.29×` SPICE), `RRIO_OPAMP` to `3,792` chars (`5.59×` SPICE). | Never persist deterministic motifs (`motifs.py` computes them live in `< 1 ms`) or `topo_hash` into `.ckt.json`. High-level author/LLM intent uses compact zero-hash syntax (`<= 400` chars for a typical OTA). |
| **G2** | Hash-only stale check misses real electrical truth | `src/cktir/semantics.py:_check_entry` & `audit_semantics` only validate symbol existence (`SEMANTICS_DANGLING_REF`) and `topo_hash` equality (`SEMANTICS_STALE_HASH`). Unhashed hand-edited semantics are never checked against actual wiring; broken signal paths or mismatched device types pass silently. | Build rail/bulk-stripped signal bipartite graph $G_{\text{sig}}$ (reusing `motifs.py:classify_rails`) and run compile-time graph verification: hop adjacency (`signal_paths`), induced subgraph connectivity (`blocks`), kind/variant/`L` consistency (`matching`), and cycle/loop witness (`feedback_nets`). |
| **G3** | `cktir validate` skips semantic graph checks | `src/cktir/erc.py:lint_design` checks params, constraints, and connectivity but never invokes `audit_semantics(mod)`, allowing broken or dangling semantics to pass `cktir validate --strict`. | Wire non-blocking semantic graph audit warnings into `lint_design()` (and `cktir validate`) so broken paths, mismatched pairs, or dangling intent refs surface immediately on edit. |
| **G4** | Tier-1 `cktir index` does not fuse live motifs + verified intent | `src/cktir/index.py:build_modules_index` & `_compact_motif_tags` emit compact motif counts only, forcing AI agents to either read raw `.ckt.json` or issue a second `cktir_semantics(action="summary")` tool call. | Project live-derived `rails`/`motifs` + verified high-level `semantics` summary directly into `render_semantics_summary()` and optionally into `cktir index --view summary` (`<= 600` chars/module). |
| **G5** | Schema lacks compact zero-hash authoring form | `schemas/cktir-v0.2.schema.json:properties.semantics` only documents verbose `cktir-semantics/v0.1` object arrays; `src/cktir/semantics.py:SEMANTICS_SCHEMA` is pinned to `"cktir-semantics/v0.1"`. | Accept compact `cktir-semantics/v0.2` authoring forms (map-form `blocks`, list-form `signal_paths`, string-form `feedback_nets`, minimal `intent_notes`) while preserving 100% read compatibility with existing `v0.1` files. |

---

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. Net LOC (`src/cktir/`) | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-1** | `v5.5.1` | G1, G2, G5 | None | None | `-10` to `+15` (`semantics.py` `~290–305` LOC) | Medium | `+0.5s` (pure unit tests) |
| **PR-2** | `v5.5.2` | G3, G4 | PR-1 | None | `+10` to `+20` (`erc.py` + `index.py` + `cli/_ir.py`) | Low | `+0.5s` (pure unit tests) |

---

## 3. Sequenced PR Specifications

### PR-1 (`v5.5.1`): Zero-Hash Compact Semantics & Compile-Time Signal-Graph Verification
- **Fixes Gap:** `G1`, `G2`, `G5`
- **Target Files:**
  - `src/cktir/semantics.py`
  - `schemas/cktir-v0.2.schema.json`
  - `tests/test_semantics.py`
- **Interface & Schema Contracts:**
  - `SEMANTICS_SCHEMA = "cktir-semantics/v0.2"` (accepts both `v0.1` and `v0.2` on read; `schema` key optional in `.ckt.json`).
  - Compact zero-hash authoring forms accepted alongside `v0.1` arrays:
    - `blocks`: `dict[str, list[str]]` (e.g. `{"input_stage": ["M1", "M2", "M5"]}`) or legacy list of dicts.
    - `signal_paths`: `list[list[str]]` (e.g. `[["VINP", "M1", "M3", "VOUT"]]`) or legacy list of dicts.
    - `feedback_nets`: `list[str | dict[str, Any]]` (e.g. `["VOUT"]` or `{"net": "VOUT", "devices": ["C_C", "R_Z"]}`).
    - `matching`: `list[list[str] | dict[str, Any]]` (e.g. `[["M1", "M2"]]`).
    - `intent_notes`: `list[dict[str, Any]]` (`{"refs": ["M1", "M2"], "text": "..."}`).
  - `build_signal_graph(module: Module) -> SignalGraph`: constructs rail/bulk-stripped bipartite adjacency (`pins_sig` excluding `classify_rails()` power/ground nets and MOSFET bulk pin `b`).
  - `audit_semantics(module: Module) -> SemanticsAuditReport`: replaces `topo_hash` checks with graph verification diagnostics:
    - `SEMANTICS_DANGLING_REF` (unknown device/instance/net ref)
    - `SEMANTICS_PATH_BROKEN` / `SEMANTICS_PATH_SUSPECT` (non-adjacent hop in $G_{\text{sig}}$ or bulk/self-loop hop)
    - `SEMANTICS_BLOCK_DISCONNECTED` (warning when induced subgraph in $G_{\text{sig}}$ has `> 1` connected component)
    - `SEMANTICS_MATCH_MISMATCH` (heterogeneous device `kind` or `variant`, plus warning on differing MOSFET `L`)
    - `SEMANTICS_FEEDBACK_NO_LOOP` (no cycle/loop witness in $G_{\text{sig}}$ after removing feedback branch devices, or rail/degree-1 net)
  - `synthesize_semantics(module: Module) -> dict[str, Any]`: in-memory fusion of live `motifs.py` (`rails` + `motifs`) with verified inline high-level semantics (`filter_fresh_semantics(module)`).
  - `render_semantics_summary(module: Module, *, include_stale: bool = False, include_live_motifs: bool = True) -> str`.
  - Keep `strip_semantics()` unchanged; deprecate/remove `topo_hash` generation from default output (retain a thin compatibility shim if external callers import `compute_local_topo_hash`, or remove after confirming `cktir-flow` does not import it).
- **Concrete Implementation Steps:**
  1. Verify `cktir-flow` imports from `cktir.semantics` (`filter_fresh_semantics`, `audit_semantics`, `render_semantics_summary` only) to confirm zero breaking cross-repo imports.
  2. Implement `build_signal_graph(module)` in `src/cktir/semantics.py` reusing `classify_rails(module)` from `motifs.py` (excluding `power | ground` nets and MOSFET `b` pins).
  3. Implement the 4 graph verifiers (`_check_signal_path`, `_check_block_connectivity`, `_check_matching_group`, `_check_feedback_loop`) and normalize both `v0.2` compact and `v0.1` legacy shapes.
  4. Replace disk-persisting `seed_semantics_from_motifs` motif-merge boilerplate with live in-memory `synthesize_semantics()` so `render_semantics_summary()` always reflects current topology without bloating `.ckt.json`.
  5. Update `schemas/cktir-v0.2.schema.json` to validate both compact `v0.2` and legacy `v0.1` `semantics` blocks.
  6. Expand `tests/test_semantics.py` with positive and negative graph-verification cases (broken wire in `signal_paths`, split `blocks`, mismatched `NMOS`/`PMOS` or `L` in `matching`, open-loop `feedback_nets`, Miller `C_C/R_Z` closed loop, and `v0.1` backward compatibility).
- **Non-Goals & Compatibility Guardrails:**
  - Do **NOT** create sidecar `.sem.json` files or write hashes into `.ckt.json`.
  - Do **NOT** add third-party dependencies (`src/cktir/` remains 100% pure Python stdlib).
  - Preserve `1-WL SVS` invariance (`svs.py` and `backend.py` continue to ignore `Module.semantics`).
  - Preserve full read compatibility with existing `cktir-semantics/v0.1` fixtures and `cktir-flow --use-cktir-semantics`.
- **Risk & Mitigation:**
  - **Risk:** False-positive `SEMANTICS_BLOCK_DISCONNECTED` warnings on symmetric rail-referenced loads (e.g., two pull-up resistors `R1`, `R2` sharing only `VDD`).
  - **Mitigation:** Emit `SEMANTICS_BLOCK_DISCONNECTED` as a non-blocking `warning` (never hard error) and do not drop the block in `filter_fresh_semantics()` unless it has `SEMANTICS_DANGLING_REF`; only drop entries with proven structural invalidity (`DANGLING_REF`, `PATH_BROKEN`, `MATCH_MISMATCH`, `FEEDBACK_NO_LOOP`).
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_semantics.py tests/test_v32_architecture_guardrails.py
  ```
  - `tests/test_semantics.py`: `>= 18` tests passing covering all 4 graph verifiers + `v0.1` compat + `1-WL SVS` invariance.
  - `src/cktir/semantics.py` `<= 320` non-blank LOC; total `src/cktir/` `<= 11,480` non-blank LOC (`<= 11,500` hard cap).
  - Zero occurrences of `topo_hash` required in `.ckt.json` source files.

### PR-2 (`v5.5.2`): Wire Compile-Time Semantic Audit into `cktir validate` & Fuse into Tier-1 `cktir index`
- **Fixes Gap:** `G3`, `G4`
- **Target Files:**
  - `src/cktir/erc.py`
  - `src/cktir/index.py`
  - `src/cktir/cli/_ir.py`
  - `src/cktir/workbench.py`
  - `tests/test_semantics.py`
  - `tests/test_index.py` (or existing index test module)
- **Interface & Schema Contracts:**
  - `lint_design(design, *, max_devices_per_module=100)`: appends `audit_semantics(mod).diagnostics` as non-blocking warnings for every module with non-empty `mod.semantics`.
  - `WorkbenchKernel.index(path, *, module="", depth=None, view="full", include_semantics=True)`: when `view == "summary"` and `include_semantics=True`, attaches compact verified `semantics_summary` (live motifs + high-level intent) without reading raw verbose JSON.
  - CLI `cktir semantics audit <file>`: runs compile-time graph verification (no hash required); `cktir semantics summary <file>` fuses live motifs + verified inline intent.
- **Concrete Implementation Steps:**
  1. Call `audit_semantics(mod)` inside `src/cktir/erc.py:lint_design` when `mod.semantics` is non-empty.
  2. Expose optional compact `semantics_summary` projection in `WorkbenchKernel.index(..., view="summary")` while keeping `ModuleIndexEntry` deterministic canonical payload (`_module_canonical_payload`) strictly electrical (SVS/Merkle hash invariant).
  3. Update CLI help text in `src/cktir/cli/_ir.py` to reflect compile-time graph audit instead of hash-based stale detection.
  4. Verify `examples/mcp_5t_ota_walkthrough/run_walkthrough.py` and `cktir bench --suite all --skip-render` pass cleanly.
- **Non-Goals & Compatibility Guardrails:**
  - Do **NOT** alter `_module_canonical_payload` Merkle hashes in `index.py` (electrical identity stays independent of semantics).
  - Do **NOT** fail `cktir validate` (non-strict) on semantic warnings; keep `--strict` behavior consistent with existing ERC warning escalation rules.
  - Keep `src/cktir/cli/_ir.py` `<= 250` non-blank LOC per CLI guardrail.
- **Risk & Mitigation:**
  - **Risk:** `cktir validate --strict` on existing benchmarks fails if any fixture carries legacy malformed semantics.
  - **Mitigation:** Audit all `examples/` and `benchmarks/` files in CI; none currently carry broken semantics, and `lint_design` only audits modules where `mod.semantics` is non-empty.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_semantics.py tests/test_v32_architecture_guardrails.py
  PYTHONPATH=src python3 -m cktir.cli validate --strict examples/diff_stage.ckt.json benchmarks/sar_adc/sar_adc_top.ckt.json
  ```
  - `tests/test_v32_architecture_guardrails.py` passes (`total_nb <= 11,500`, every module `<= 600` LOC, CLI modules `<= 250` LOC).
  - `cktir index --view summary` returns electrical index + live motifs + verified intent in a single call with `<= 600` chars of semantic overhead per leaf module.

---

## 4. Quantitative Acceptance Dashboard

| Metric / Circuit | Current Baseline (`main@806bdf3`) | Target After Plan (`PR-1` + `PR-2`) |
|---|---|---|
| `src/cktir/` total non-blank LOC | `11,455 / 11,500` (`45` headroom) | `<= 11,480 / 11,500` (net `-10` to `+25` LOC) |
| `src/cktir/semantics.py` non-blank LOC | `286 / 600` | `<= 320 / 600` |
| `FOLDED_CASCODE_OTA` inline IR+Sem size | `3,627` chars (`5.29×` SPICE) | `<= 1,900` chars (`~2.7×` SPICE, `~300` chars intent) |
| `topo_hash` / audit envelope in `.ckt.json` | Required per seeded entry | `0` (completely eliminated from source) |
| Structural error detection (`path`/`block`/`match`/`loop`) | `0/4` (name + hash only) | `4/4` verified on live $G_{\text{sig}}$ in `< 1 ms` |
| `tests/test_semantics.py` pass count | `10` passing | `>= 18` passing |
| `cktir-semantics/v0.1` backward compat | Native | `100%` preserved on read |

---

## 5. Roadmap Handoff & LOC Budget Check

- **Downstream Unblocks:**
  - Unblocks clean zero-hash authoring in `why250/cktir-flow` (`--use-cktir-semantics` consumes `synthesize_semantics(module)` = live motifs + graph-verified author intent without requiring `cktir semantics seed` first).
  - Establishes the core narrative ("3-Layer Lossless Schematic ↔ Text + Compiler Paradigm + SPICE vs. CktIR vs. Tier-1 Index") for the upcoming `why250.github.io/cktir/` GitHub Pages ecosystem portal.
- **LOC Budget Check:**
  - Because `main@806bdf3` sits at `11,455 / 11,500` non-blank LOC (`45` LOC headroom), `PR-1` must offset the `~+90` LOC of signal-graph verification by removing `compute_local_topo_hash` hashing and disk-persisted deterministic motif-merge boilerplate (`~-75` to `-85` LOC), targeting **net `<= +15` LOC** in `PR-1` and **net `<= +15` LOC** in `PR-2` so steady-state core LOC stays strictly within `<= 11,500` (`<= 600` LOC/module, `0` third-party runtime deps).
