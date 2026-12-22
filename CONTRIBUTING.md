# Contributing to CktIR

Thank you for helping build an open, AI-native circuit IR and schematic toolchain!

Follow the canonical ecosystem PR and review workflow in [`docs/development-workflow.md`](docs/development-workflow.md) and [`AGENTS.md`](AGENTS.md).

## Three-Repository Scope & Clean-Room Policy

- **Where changes belong:**
  - `why250/cktir` *(this repo)*: Ring-1 language kernel, zero-hash semantics, `@spec` verification, `1-WL SVS`, MCP server, and plugin protocols (`dependencies = []`, per-ring LOC budgets enforced by CI).
  - [`why250/cktir-flow`](https://github.com/why250/cktir-flow): Deterministic schematic placement/routing compiler, Layer D auditor, and interactive Web Viewer.
  - [`why250/cktir-eda`](https://github.com/why250/cktir-eda): Bidirectional `Xschem` / `KiCad` / `LTspice` bridges, `VLSIR`, `layout_constraints`, and `flow-rnl` / `flow-canvas` exporters.
- **No Proprietary Code**: Do not submit code copied from commercial or closed-source internal tools.
- **No NDA PDK Assets**: Never commit confidential foundry PDK model cards, encrypted netlists, or proprietary callback scripts. Use open-source models (generic SPICE levels, SkyWater `sky130`, IHP `sg13g2`, GF180MCU) in examples and tests.
- **Keep Core EDA-Neutral**: EDA-specific netlist dialects, schematic adapters, or vendor integrations belong in pluggable backends (`why250/cktir-eda`) rather than `cktir.parser` or `cktir.model`.

## Development Setup

```bash
pip install -e ".[dev]"
ruff check src tests
PYTHONPATH=src pytest -q
```

## Pull Request Checklist

- Write all in-repository docs, plans, comments, commit messages, and PR descriptions in English.
- Include unit tests for any grammar, parser, backend, or contract change.
- Keep `src/cktir/**/*.py` modules small (`<= 600` LOC), typed, and zero-dependency.
- Update [`docs/spec-v0.2.md`](docs/spec-v0.2.md) if IR syntax or schema behavior changes.
- Run `PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py` when editing documentation or packaging metadata.
