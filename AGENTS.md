# AGENTS.md — `why250/cktir`

## Shared development workflow

Follow the canonical ecosystem workflow in [`docs/development-workflow.md`](docs/development-workflow.md). Do not duplicate policy rules here.

- All in-repository docs, plans, code comments, commit messages, and PR descriptions must be written in English only.
- Classify every PR (`Docs`, `Patch`, `Milestone`, `Release`, or `P0 Hotfix`) before editing.
- Never use `--no-verify`, never force-push shared branches, and never consider a PR complete until all required GitHub Actions CI jobs pass green on the pushed head.

## Repository scope & hard guardrails

- **Role**: Core analog circuit IR, public contracts (`API_VERSION`), SPICE/simulation kernel, and host compatibility.
- **Runtime dependencies**: Core `dependencies = []` (zero third-party runtime dependencies; Python `>= 3.11`).
- **Module size**: Keep `src/cktir/**/*.py` within the `<= 600` LOC/module cap and respect the repository LOC budget.
- **License**: Apache-2.0 clean repository. Do not vendor external datasets or non-Apache assets.
- **Strategic positioning & anti-wheel-reinvention gate**: Follow [`docs/architecture.md#strategic-positioning-differentiation-and-anti-wheel-reinvention`](docs/architecture.md#strategic-positioning-differentiation-and-anti-wheel-reinvention). Prioritize Semantic IR, static analog ERC, deterministic electrical verification, and LLM Level-1 vs Level-0 signoff gains; do not duplicate simulators or interactive schematic canvas editors.
- **Code evidence**: Ground every gap, plan item, and review claim in exact `file:symbol` references.

## Contract-bearing non-code files

Changes to the following paths are never Docs-only and must run their contract and CI checks:

- `schemas/**`
- `pyproject.toml` (version, entry points, dependency bounds)
- `.github/workflows/**`
- `examples/*.ckt.json`

## Local verification commands

- **L1 (lint, unit, packaging & docs hygiene)**:
  - `ruff check src tests`
  - `PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py`
  - `pytest -v`
- **L2 / L3 (CLI contracts, strict validation & plugin bridges)**:
  - `cktir validate --strict benchmarks/sar_adc/sar_adc_top.ckt.json`
  - `cktir plugin-check all examples/diff_stage.ckt.json --matrix --format json`
  - `pytest -v -rs tests/test_flow_bridge_integration.py`
  - `python benchmarks/external_pdk/audit_sar12_top.py --compiler flow --strict --out /tmp/sar12_top_flow`
- **L5 (release wheel smoke)**:
  - Build wheel with `python -m pip wheel --no-deps . -w /tmp/cktir_wheels`, install into a clean venv, run `pip check` and `pytest -v -rs tests/test_flow_bridge_integration.py`.
