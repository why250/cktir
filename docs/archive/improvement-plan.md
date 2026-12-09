# CktIR Improvement Plan (v1.1 – v1.4)

> **Status: Historical / Superseded** — Retained for design history. See [`docs/implementation-blueprint.md`](../implementation-blueprint.md) for the single active roadmap, engineering blueprint, and benchmark verification plan.

> **Guiding Principle:** Preserve CktIR's **coordinate-free, pure-topology IR** while adopting proven engineering contracts for transactional Agent editing, quantified schematic layout, declarative simulation verification, and lossless SPICE ingestion—with strict **anti-context-bloat isolation**.

---

## Core Guardrail: Three-Tier Context Isolation

Verbose interchange formats such as Rich Netlist (`SPICE+RNL`) carry per-device roles, layout intent, and routing geometry directly inside netlist comments. Feeding such formats into an LLM's primary context window causes severe token bloat. CktIR enforces a strict three-tier boundary:

| Tier | Artifact | Purpose | LLM Context Policy |
|---|---|---|---|
| **1. Index Layer** | `cktir.index.txt` (`index.py`) | 1-line-per-module topological map + Merkle hash + compact motif tags (`diff_pair(M1,M2)`) | **Always read first** (~15 tokens/module for device roles) |
| **2. Source Layer** | `*.ckt.json` / `.ckt.jsonc` / `.ckt.yaml` | Coordinate-free topology, expressions, `constraints.match`, optional short `role=` token | **Read/edit on demand** for target leaf module only |
| **3. Materialization Layer** | `.svg`, `.kicad_sch`, `.asc`, `SPICE+RNL` | Visual schematics, native EDA projects, downstream interchange | **Write-only cold path**; MCP returns file path + metrics by default |

---

## Phased Execution Plan

### Phase 1 (`v1.1`): Transactional Edit Kernel & Anti-Bloat MCP
- **Optimistic-Locked Batch Transactions (`refactor.py`, `workbench.py`)**:
  - Introduce `transact_edits(path, ops, expected_merkle="", dry_run=False)` and `WorkbenchKernel.transact(...)`.
  - Verify `expected_merkle` (full SHA-256 or >= 8-char prefix from `cktir.index.txt`) before applying any edit; reject stale revisions with `STALE_REVISION`.
  - Apply multiple operations (`set_device`, `rename_net`) atomically with `constraints.match` synchronization, full IR + ERC validation, and aggregated per-op error reporting.
  - Support `dry_run=True` to return proposed Merkle hash, structured diff, and diagnostics without touching disk.
- **Anti-Bloat MCP Surface (`mcp_server.py`)**:
  - Expose `cktir_transact` alongside existing tools.
  - Add optional `output_path` to `cktir_netlist` and `cktir_render_svg` so large netlists/SVGs are written to disk and summarized as compact receipts rather than dumped into Agent context.
  - Enrich `ModuleIndexEntry` (`index.py`) with compact motif summaries from `motifs.py` so Agents see transistor roles at index time without reading full modules or RNL comments.

### Phase 2 (`v1.2`): Quantified Schematic Layout & SVG Polish
- **Pitch & Compactness Targets (`render_svg.py`)**:
  - Standardize device pitch baselines (MOS height 40, unit pitch 60: stacked 60, row 60–80, diff-pair halves 80–120, stage-to-stage 100–140, facing labeled gates 120).
  - Add area utilization (target 36%–45%) and aspect ratio (<= 3.5) to `LayoutMetrics` and `layout_score`.
- **Distant Wire & SVG Rendering Rules (`render_svg.py`, `symbols.py`)**:
  - Auto-convert long cross-block routes (> ~4 pitches) into labeled local net stubs instead of perimeter detours.
  - Merge same-paint conductors into single multi-subpath `<path>` elements, avoid `non-scaling-stroke`, draw junction dots only on confirmed branch contacts (not crossings or power-rail taps), and reserve full subscript-aware label bounding boxes.

### Phase 3 (`v1.3`): Declarative `@spec` Verdicts & Lossless SPICE Frontend
- **4-State Simulation Spec Engine (`measure.py`, `schemas/cktir-v0.1.schema.json`)**:
  - Support declarative `specs` (`>=`, `<=`, `range`, `target ... tol`, explicit `unit`, rejecting ambiguous bare `M`).
  - Decouple measurement extraction from acceptance with strict 4-state verdicts (`pass`, `failed`, `not-evaluated`, `unconstrained`) and explicit reasons (`measurement-missing`, `run-incomplete`, `outside-spec`). Missing/NaN values never coerce to `0` or `pass`.
- **Lossless SPICE Statement Ledger (`import_spice.py`)**:
  - Track every logical statement's fate (`instance`, `definition`, `declaration`, `preserved`, `unresolved`, `refused`) and emit `SPICE_IMPORT_COVERAGE` diagnostics.
  - Flag unresolved MOSFET models explicitly in the ledger (`unresolved` + warning) until bound by a `.model` card or PDK alignment table, keeping safe provisional polarity fallback only when explicitly needed.
  - Sandbox `.include`/`.lib` resolution against path escapes and maintain dialect fixtures (`ngspice`, `LTspice`, `Xyce`).

### Phase 4 (`v1.4`): Cold-Path RNL Interchange
- **Write-Only RNL Materializer (`backends_eda.py`)**:
  - Add `RNLBackend` (`cktir materialize --format rnl`) to emit `SPICE+RNL` combining netlist connectivity, `compile_schematic` coordinates, and `motifs.py` roles for downstream interactive editors.
  - When importing external RNL files via `import_spice.py`, strip RNL comments from the core `.ckt.json` (optionally saving a non-invasive `.layout_hint.json` sidecar) to keep CktIR pure.
