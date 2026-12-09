# Changelog

All notable changes to **CktIR** are documented in this file.

## [1.4.1] - 2026-12-08
- Aligned package version metadata (`pyproject.toml` and `cktir.__version__`) to `1.4.1` following `v1.1–v1.4` agent hardening (`transact_edits`, quantified layout metrics, 4-state `@spec` verdicts, lossless SPICE statement ledger, and cold-path `RNLBackend`).
- Registered `rnl = "cktir.backends_eda:RNLBackend"` under `[project.entry-points."cktir.backends"]` and configured `pytest` markers (`unit`, `sim`, `pdk`).
- Consolidated roadmap documentation onto `docs/implementation-blueprint.md` as the single active source of truth and archived historical plans under `docs/archive/`.

## [0.7.0b1] - 2026-12-08
- Added array/bus expansion syntax (`C<0:3>`, `BIT<3:0>`, `R<0:2> (N<0:2> N<1:3>)`) with `BUS_WIDTH_MISMATCH` validation in `src/cktir/parser.py`.
- Added package-mode leaf device-count lint warning (`MODULE_TOO_LARGE`) in `src/cktir/erc.py`.
- Upgraded `src/cktir/web_viewer.py` into an interactive local Web Workbench with device click-to-inspect, zoom controls, tabbed panels, and `/api/netlist` & `/api/index` endpoints.
- Added real `ngspice`-annotated SVG schematic preview (`docs/assets/diff_stage_preview.svg`) embedded in `README.md`.

## [0.6.0b1] - 2026-12-08
- Added `cktir measure` (`src/cktir/measure.py`) for automated AC gain ($A_0$), $-3\text{ dB}$ bandwidth, UGBW, phase margin, and DC supply power extraction from SPICE `.raw` files.
- Added `cktir import-spice` (`src/cktir/import_spice.py`) for bidirectional SPICE-to-CktIR conversion verified via 1-WL SVS roundtrip.

## [0.5.0b1] - 2026-12-08
- Added real `ngspice` closed-loop CI verification (`sim --mode full` -> `.dc_op.json` -> `audit --instance` -> `render --dc-op`).
- Added pin-aligned orthogonal wire export for both **LTspice** (`.asc` `WIRE` + `FLAG`) and **KiCad** (`.kicad_sch` `(wire ...)` + `(junction ...)`).
- Upgraded SVS with Individualization-Refinement symmetry breaking and `--ignore-port-names` root-port bijection discovery.
- Added declarative Backend Plugin SDK (`src/cktir/sdk.py`), SKY130 alignment preset, `WorkbenchKernel`, zero-dependency MCP server (`cktir mcp`), and open-PDK `gm/Id` + SOA margin audit (`cktir size`, `cktir audit`).

## [0.1.0 – 0.4.0] - 2026-12-08
- Established `cktir/v0.1` coordinate-free IR, brace-aware parser, static ERC (`--strict`), `cktir fmt`, Draft 2020-12 JSON Schema, progressive `ngspice` runner + `.raw` parser, JSONC/YAML loaders, topology-aware SVG schematic compiler, `cktir index`, `cktir svs`, and `cktir edit`.
