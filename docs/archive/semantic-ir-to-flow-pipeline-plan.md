# Semantic CktIR Layer & End-to-End Flow Pipeline Improvement Plan

- **Status**: `Implemented` (`why250/cktir` PR #119/#120; `why250/cktir-flow` PR #122/#123 anchor-free constraint seeding & docs sync)
- **Baseline**:
  - `why250/cktir`: `main@2694afe` (`v5.4.1`, 51 modules in `src/cktir/`, 10,962 non-blank/comment LOC / 11,500 cap, max module `src/cktir/sim.py` at 537 code LOC / 600 cap, 329 pytest tests collected, `dependencies = []`), verified 2026-12-19
  - `why250/cktir-flow`: `main@375f630` (`v0.28.0` in `pyproject.toml`, 105 modules in `src/cktir_flow/`, 28,327 raw LOC, max module `src/cktir_flow/layer_a/subckt_symbol.py` at 540 raw LOC / 560 soft / 600 hard cap, 319 pytest tests collected), verified 2026-12-19
- **Workflow revision**: `why250/cktir@2694afe` (`docs/development-workflow.md`)
- **Target repositories and compatibility constraints**:
  - `why250/cktir`: `cktir/v0.2` backward-compatible additive schema extension (`cktir/v0.1` unchanged, `API_VERSION` unchanged, `dependencies = []`, `<= 11,500` total code LOC, `<= 600` code LOC/module)
  - `why250/cktir-flow`: `cktir>=4.1.0` graceful fallback when `module.semantics` is absent or empty; targets `semantic-layout-plan-v3` (`src/cktir_flow/layer_b/semantic_plan.py`)
- **Objective**: Establish the canonical end-to-end architecture `SPICE <-> cktir (electrical baseline + optional semantic layer) -> plan.json (layout intent) -> schematic` so that `cktir` carries optional, verifiable, open-world circuit analysis semantics (authored by deterministic scripts, humans, or LLMs) with automatic stale detection, lossless SPICE fallback, compact LLM text projection, and deterministic seeding into `cktir-flow` `plan.json`.
- **Related Docs**: [`docs/architecture.md`](../architecture.md), [`docs/development-workflow.md`](../development-workflow.md), [`docs/improvement-plan-template.md`](../improvement-plan-template.md), [`docs/spec-v0.2.md`](../spec-v0.2.md)

## 1. Problem and Code-Audited Evidence

Today, electrical topology (`cktir`), circuit-analysis semantics (diff pairs, current mirrors, signal/feedback flows, design intent), and schematic layout intent (`cktir-flow`'s `plan.json`) are disconnected:

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | **No optional semantic overlay contract in `cktir/v0.2`** | `schemas/cktir-v0.2.schema.json` (`additionalProperties: false`) only provides minimal `constraints.match`, `hints.flow`, and opaque `extensions`; `src/cktir/model.py:Module` has no `semantics` field; `src/cktir/fmt.py:_CANONICAL_TOP_KEYS` has no canonical slot for semantic annotations. | Optional top-level `semantics` block in `cktir/v0.2` with open-world `motifs`, `blocks`, `rails`, `signal_paths`, `feedback_nets`, `matching`, and free-text `intent_notes`, carrying explicit provenance (`source`, `confidence`, `basis`) and `refs`. |
| **G2** | **No stale-metadata circuit breaker on netlist edits** | `src/cktir/parser.py:_parse_module_object` and `_validate_module_links` validate ports/devices/instances, while `src/cktir/cli/_ir.py:_cmd_edit_set_device` and `_cmd_edit_rename_net` mutate netlists with zero check against attached semantic annotations. | Deterministic local topology fingerprinting (`topo_hash`) + weak-reference audit (`audit_semantics`) that emits non-blocking warnings (`SEMANTICS_DANGLING_REF`, `SEMANTICS_STALE_HASH`) and filters stale entries automatically (`filter_fresh_semantics`) so outdated semantics never poison LLM reasoning or layout. |
| **G3** | **No lossless fallback / compact LLM projection** | `src/cktir/svs.py:check_svs` ignores `extensions`, and `src/cktir/motifs.py:detect_motifs` + `classify_rails` only return in-memory Python objects with no serializable overlay, no `strip_semantics` fallback helper, and no token-efficient LLM text projection. | Lossless `strip_semantics` (100% 1-WL SVS equivalent to SPICE baseline), `seed_semantics_from_motifs` deterministic baseline populator reusing `motifs.py`, and `render_semantics_summary` projecting fresh semantics to a compact YAML-like text block meant to accompany (never replace) raw SPICE/CktIR. |
| **G4** | **No CLI / MCP surface for inspecting or authoring semantics** | `src/cktir/cli/_ir.py:register` exposes `validate`, `netlist`, `fmt`, `svs`, `import-spice`, `info`, etc., and `src/cktir/mcp_server.py` exposes IR/sim tools, with no command to seed, audit, summarize, or strip semantics. | Clean `cktir semantics {seed,audit,summary,strip}` CLI subcommands and optional MCP projection helper returning structured JSON/text with explicit stale counts. |
| **G5** | **No `cktir.semantics -> plan.json` bridge in `cktir-flow`** | `cktir-flow`: `src/cktir_flow/layer_b/semantic_plan.py:SemanticLayoutPlan`, `plan_flows.py:parse_semantic_rails` / `parse_signal_paths` / `parse_feedback_nets`, and `plan_export.py:export_semantic_plan` operate purely on standalone `plan.json` files or internal P1–P7 inference, ignoring any semantic annotations attached to `Module`. | Deterministic `seed_plan_from_semantics(module)` in `cktir-flow` translating fresh `module.semantics` (`rails`, `signal_paths`, `feedback_nets`, `blocks`, symmetric pairs) into a valid partial `semantic-layout-plan-v3` seed while preserving higher precedence for explicit user/LLM `plan.json` files. |

## 2. Goals and Non-Goals

### Goals
1. **Progressive Enrichment & Lossless Fallback**: Any SPICE netlist converts cleanly to `cktir` with `semantics` omitted (Level 0). Scripts, humans, or LLMs can incrementally enrich `cktir` with structured analysis + natural-language `intent_notes` (Level 1), and stripping `semantics` always falls back losslessly to the SPICE-equivalent electrical baseline.
2. **Open-World, Non-Constraining Semantics**: Partial coverage is first-class; unrecognized devices stay unclassified instead of being force-labeled into a closed taxonomy. Every semantic claim distinguishes verifiable facts from heuristic hints (`confidence` + `basis`).
3. **Anti-Drift Safety**: Editing devices/nets cannot silently leave misleading semantics active; stale entries are deterministically detected via reference checks and local topology hashes and automatically excluded from LLM summaries and `plan.json` seeding.
4. **End-to-End Pipeline Continuity**: Fresh `cktir` semantics deterministically seed `cktir-flow` `semantic-layout-plan-v3` (`plan.json`) drafts without mixing geometric coordinates (`grid_xy`, `corridors`, `density`) into `cktir`.

### Non-Goals
- Do **NOT** store 2D coordinates, schematic grid positions, wire waypoints, or `cktir-flow` rendering directives (`density`, `corridors`, `align_x`, `grid_xy`, `lock`) inside `cktir`'s `semantics` layer; layout intent stays in `plan.json`.
- Do **NOT** add heavy graph-matching / ML / heuristic topology-recognition algorithms or any third-party runtime dependency into `why250/cktir` core.
- Do **NOT** make `semantics` mandatory or allow invalid/stale semantics to fail `ngspice` simulation, SPICE netlist emission, or 1-WL SVS checks.
- Do **NOT** break `cktir/v0.1` files, existing `cktir/v0.2` files without `semantics`, or `cktir-flow`'s `cktir>=4.1.0` host compatibility.
- Do **NOT** modify `cktir-flow`'s Layer D scorer weights or blind held-out set as part of this milestone.

## 3. Hard Invariants & Guardrails

- **Zero Core Runtime Dependencies (`why250/cktir`)**: `pyproject.toml` `dependencies = []`, Python `>= 3.11`, Apache-2.0 clean repository.
- **LOC Budget (`why250/cktir`)**: Total `src/cktir/**/*.py` non-blank/comment LOC `<= 11,500` (current baseline `10,962`, headroom `538` LOC); every module `<= 600` non-blank/comment LOC.
- **Module Budget (`why250/cktir-flow`)**: Every `src/cktir_flow/**/*.py` `<= 560` soft / `600` hard raw LOC.
- **Electrical & SVS Invariance**: For any circuit $C$, `check_svs(C, strip_semantics(enrich(C)))` MUST pass `equivalent == True` and `emit_netlist(C) == emit_netlist(enrich(C))`.
- **Determinism**: Identical `cktir` input + identical `semantics` MUST produce byte-identical `topo_hash`, `render_semantics_summary`, and `plan.json` seeds.
- **Zero-Regression Schematic Gates (`why250/cktir-flow`)**: `0` overlaps, `0` shorts, `stubbed_nets == ()` on all single-page showcase circuits, and zero regression on non-blind golden calibration metrics when `module.semantics` is absent.
- **CI Gate**: Every implementation PR must finish with all required GitHub Actions CI jobs green on the pushed head before review/merge.

## 4. Execution Matrix (Cross-Repository Dependencies, Risk & Budget)

| PR / Slice | Repo | Fixes | Depends On | Parallelizable With | Est. Code LOC | Risk | CI Impact |
|---|---|---|---|---|---|---|---|
| **PR-0 (this PR)** | `why250/cktir` | Plan Gate | None | None | `0` (docs only) | Low | `0s` |
| **PR-1 (`cktir` Milestone)** | `why250/cktir` | G1, G2, G3, G4 | PR-0 approval | None | `+420` (net `~11,382 / 11,500`) | Medium | `+3s` (L1 unit/contract) |
| **PR-2 (`cktir-flow` Milestone)** | `why250/cktir-flow` | G5 | PR-1 merged (or pinned branch during L2 testing) | None | `+240` | Medium | `+5s` (L1/L2 bridge) |

### Internal Slice Commits within PR-1 (`why250/cktir`)

| Slice | Scope | Depends On | Est. Code LOC | Risk |
|---|---|---|---|---|
| **S1.1** | `schemas/cktir-v0.2.schema.json`, `src/cktir/model.py`, `src/cktir/parser.py`, `src/cktir/fmt.py`: optional `semantics` schema slot, passthrough parsing/formatting, and `v0.1`/`v0.2` backward-compat tests | PR-0 | `+95` | Low |
| **S1.2** | `src/cktir/semantics.py`: dataclasses, `compute_local_topo_hash`, `audit_semantics`, `filter_fresh_semantics`, `strip_semantics`, `seed_semantics_from_motifs`, and `render_semantics_summary` | S1.1 | `+245` | Medium |
| **S1.3** | `src/cktir/cli/_ir.py`, `src/cktir/mcp_server.py`, `src/cktir/__init__.py`: `cktir semantics {seed,audit,summary,strip}` CLI, MCP helper, and end-to-end SVS + SPICE round-trip tests | S1.2 | `+80` | Low |

### Internal Slice Commits within PR-2 (`why250/cktir-flow`)

| Slice | Scope | Depends On | Est. Code LOC | Risk |
|---|---|---|---|---|
| **S2.1** | `src/cktir_flow/layer_b/semantics_bridge.py`: `seed_plan_from_semantics(module)` translating fresh `cktir` semantics into validated partial `semantic-layout-plan-v3` dicts with graceful no-op fallback on `cktir>=4.1.0` | PR-1 | `+160` | Medium |
| **S2.2** | `src/cktir_flow/compiler.py`, `src/cktir_flow/cli.py`, `tests/`: optional `--use-cktir-semantics` / auto-seed hook with explicit `plan.json` precedence + showcase & cross-repo bridge tests | S2.1 | `+80` | Medium |

## 5. Interface & Schema Contracts

### 5.1 Optional `semantics` Block (`schemas/cktir-v0.2.schema.json`)

```json
"semantics": {
  "schema": "cktir-semantics/v0.1",
  "rails": {
    "power": ["VDD"],
    "ground": ["VSS"],
    "mid": ["VCM"]
  },
  "motifs": [
    {
      "id": "dp_in",
      "kind": "diff_pair",
      "devices": ["M1", "M2"],
      "nets": {"in_p": "VIP", "in_n": "VIN", "tail": "N_TAIL"},
      "source": "deterministic",
      "confidence": "fact",
      "basis": "shared_tail_source+matched_type",
      "topo_hash": "a1b2c3d4e5f6"
    }
  ],
  "blocks": [
    {
      "id": "input_stage",
      "role": "differential_input",
      "devices": ["M1", "M2", "M3", "M4", "M0"],
      "source": "llm",
      "confidence": "high",
      "topo_hash": "0f1e2d3c4b5a"
    }
  ],
  "signal_paths": [
    {
      "id": "main_sig",
      "path": ["VIP", "M1", "N_MID", "M5", "VOUT"],
      "source": "human",
      "confidence": "fact"
    }
  ],
  "feedback_nets": [
    {
      "net": "N_FB",
      "kind": "miller_compensation",
      "devices": ["Cc", "Rc"],
      "source": "llm",
      "confidence": "high",
      "topo_hash": "9a8b7c6d5e4f"
    }
  ],
  "intent_notes": [
    {
      "text": "M9/M10 form a startup latch that cuts off in steady state.",
      "refs": ["M9", "M10"],
      "source": "human",
      "confidence": "fact",
      "topo_hash": "112233445566"
    }
  ]
}
```

### 5.2 Public Python & CLI Contracts (`why250/cktir`)

- `src/cktir/model.py:Module`: add `semantics: dict[str, Any] = field(default_factory=dict)` (default empty, omitted on serialization when empty).
- `src/cktir/semantics.py`:
  - `compute_local_topo_hash(module: Module, device_refs: Sequence[str]) -> str` — 12-char lowercase hex SHA-256 over canonical `(ref, kind, variant, tuple(sorted(pins.items())))`.
  - `audit_semantics(module: Module) -> SemanticsAuditReport` — returns `fresh_count`, `stale_count`, `dangling_count`, and `diagnostics: tuple[Diagnostic, ...]` (`severity="warning"`, codes `SEMANTICS_DANGLING_REF`, `SEMANTICS_STALE_HASH`, `SEMANTICS_SCHEMA_UNKNOWN`).
  - `filter_fresh_semantics(module: Module) -> dict[str, Any]` — returns a copy of `module.semantics` with dangling/stale items removed.
  - `strip_semantics(module_or_dict: Module | Mapping[str, Any]) -> dict[str, Any]` — removes `semantics` cleanly for SPICE-baseline fallback.
  - `seed_semantics_from_motifs(module: Module, *, merge: bool = True) -> dict[str, Any]` — wraps `motifs.py:classify_rails` and `detect_motifs` with `source="deterministic"`, `confidence="fact"`, and computed `topo_hash`, preserving existing human/LLM entries when `merge=True`.
  - `render_semantics_summary(module: Module, *, include_stale: bool = False) -> str` — renders compact YAML-like text block for LLM context injection.
- `src/cktir/cli/_ir.py`:
  - `cktir semantics seed <file.ckt.json> [--out <path>] [--merge/--replace]`
  - `cktir semantics audit <file.ckt.json> [--format text|json]`
  - `cktir semantics summary <file.ckt.json> [--include-stale]`
  - `cktir semantics strip <file.ckt.json> [--out <path>]`

### 5.3 Bridge Contract (`why250/cktir-flow`)

- `src/cktir_flow/layer_b/semantics_bridge.py`:
  - `seed_plan_from_semantics(module: Any) -> dict[str, Any] | None` — reads `getattr(module, "semantics", None)`, filters stale entries via `cktir.semantics.filter_fresh_semantics` when available (graceful `None` on older `cktir`), and emits a valid partial `semantic-layout-plan-v3` dict (`rails`, `groups` from `blocks`, `symmetry_pairs` from symmetric `motifs`, `signal_paths`, `net_hints.feedback_nets`, `partial: True`).
  - Precedence rule: **explicit `plan.json` > `cktir.semantics` seed > internal P1–P7 heuristics**.

## 6. Quantitative Acceptance Criteria (Definition of Done)

| Criterion | Baseline (`2694afe` / `375f630`) | Target After Plan | Verification Layer |
|---|---|---|---|
| `cktir` core runtime dependencies | `dependencies = []` | `dependencies = []` (unchanged) | L1 (`test_packaging_and_docs_hygiene.py`) |
| `src/cktir/` total non-blank/comment LOC | `10,962` (`<= 11,500`) | `<= 11,450` (every module `<= 600`) | L1 (LOC gate script) |
| `cktir/v0.1` & existing `v0.2` backward compatibility | 329 tests collected | 100% existing tests pass without modifying existing `.ckt.json` fixtures | L1 (`pytest -v`) |
| Electrical & SVS invariance (`SPICE <-> cktir + semantics`) | N/A | `check_svs == True` and byte-identical `emit_netlist` across `diff_stage`, `strongarm_comp`, `sar_adc_top`, and `tb_serdes_tcoil_ctle_ac` | L1 / L3 |
| Stale-detection precision & recall on mutated netlists | `0%` (not implemented) | `100%` detection on deleted device, renamed net, and swapped pin mutations; `0` false positives on untouched devices | L1 (`tests/test_semantics.py`) |
| LLM summary compactness | N/A | `render_semantics_summary` output `<= 25%` of raw `.ckt.json` byte size on multi-stage OTA / comparator fixtures while preserving 100% fresh motifs/rails/notes | L1 (`tests/test_semantics.py`) |
| `cktir-flow` `semantics -> plan.json` validity | N/A | 100% of seeded `plan.json` dicts pass `parse_semantic_layout_plan` (`semantic-layout-plan-v3`) with `0` overlaps, `0` shorts, and `stubbed_nets == ()` on single-page showcases | L1 / L2 / L3 |
| `cktir-flow` compatibility with `cktir` without `semantics` | 319 tests collected | 100% pass with zero metric regression when `module.semantics` is empty/absent | L1 / L2 |
| GitHub Actions CI | Green | 100% required jobs green on pushed head for PR-1 and PR-2 | CI |

## 7. Verification Plan

### `why250/cktir` (PR-1)
```bash
ruff check src tests
PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py
PYTHONPATH=src pytest -v tests/test_semantics.py
PYTHONPATH=src pytest -v
cktir validate --strict benchmarks/sar_adc/sar_adc_top.ckt.json
cktir semantics seed examples/diff_stage.ckt.json --out /tmp/diff_sem.ckt.json
cktir semantics audit /tmp/diff_sem.ckt.json --format json
cktir semantics summary /tmp/diff_sem.ckt.json
cktir semantics strip /tmp/diff_sem.ckt.json --out /tmp/diff_stripped.ckt.json
cktir svs examples/diff_stage.ckt.json /tmp/diff_stripped.ckt.json
```

### `why250/cktir-flow` (PR-2)
```bash
ruff check src tests scripts
python scripts/build_semantic_prompt.py --check
pytest -n 2 -q -rs
CKTIR_REQUIRE_FLOW_BRIDGES=1 pytest -q -rs ./_cktir_host/tests/test_flow_bridge_integration.py
python ./_cktir_host/benchmarks/external_pdk/audit_sar12_top.py --compiler flow --strict --out /tmp/sar12_top_flow
```
- **Visual sign-off (PR-2)**: If any default schematic rendering changes when `module.semantics` is populated, attach paired SVGs/PNGs for largest gain, worst regression (or smallest gain), and one seeded random non-blind circuit per `docs/development-workflow.md` Section 7.3.

## 8. Risks, Rollback, and Stop Conditions

| Risk | Likelihood | Concrete Mitigation & Catching Test |
|---|---|---|
| **LOC budget overrun in `why250/cktir`** (`10,962` -> `> 11,500`) | Medium | Keep `src/cktir/semantics.py` strictly `<= 280` code LOC; reuse `motifs.py:detect_motifs` and `classify_rails` instead of duplicating recognition logic. Stop and refactor if projected total exceeds `11,450` code LOC. |
| **Stale semantics poisoning LLM or `cktir-flow` layout** | Medium | Bind `topo_hash` to local device pin signatures; automatically drop stale entries in `filter_fresh_semantics` before projection or `plan.json` seeding. Caught by mutation tests in `tests/test_semantics.py`. |
| **Schema rigidity constraining novel analog/RF topologies** | Low | Keep `motifs[].kind`, `blocks[].role`, and `feedback_nets[].kind` open strings (no closed enum), allow partial device coverage, and provide free-text `intent_notes`. |
| **Cross-repo version skew (`cktir-flow` on older `cktir>=4.1.0`)** | Low | Guard `getattr(module, "semantics", None)` and `importlib` lookup of `cktir.semantics` inside `semantics_bridge.py` with a clean `None` fallback. Caught by compatibility unit tests mocking `Module` without `semantics`. |

### Rollback & Stop Conditions
- **Rollback**: PR-2 (`cktir-flow`) reverts independently with zero effect on `cktir`. PR-1 (`cktir`) reverts cleanly as a single merge commit because `semantics` is strictly optional and `cktir/v0.1` + existing `v0.2` files remain untouched.
- **Stop conditions**: Halt implementation and return to the Plan Gate if (a) `src/cktir/` projected non-blank LOC exceeds `11,500`, (b) any existing benchmark circuit fails SVS or `ngspice` parity after `seed -> strip`, or (c) `cktir-flow` seeding introduces any overlap, short, or stub regression on showcase circuits.
