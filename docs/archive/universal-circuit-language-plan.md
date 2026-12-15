# Universal Circuit Language & Bidirectional EDA Interoperability Plan (`v5.0.0 -> v5.1.0`)

> **Baseline:** `main@fe546c5` (`47` Python files in `src/cktir/`, `10,399` non-blank/non-comment LOC against the `10,450` guardrail, largest module `src/cktir/sim.py` at `537 / 600` LOC, CLI modules `<= 167 / 250` LOC, `cktir==5.0.0` + `cktir-flow==0.9.1` + `cktir-eda==0.1.0` live on PyPI, `8` registered backends, `0` pluggable frontends).
> **Objective:** Evolve `cktir` from a single-input (`SPICE`) / multi-output IR into a true bidirectional universal circuit language by adding a symmetric `cktir.frontends` plugin protocol (`U1`), a 3-tier interoperability fidelity contract & automated `L1/L2/L3` compatibility matrix (`U2`), and lossless namespaced `extensions` + declarative `TargetProfile` bindings (`U3`), paired with `why250/cktir-eda` (`v0.2.0` L3 Xschem golden path -> `v0.3.0` symmetric Xschem/KiCad/LTspice frontends).
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/architecture.md`](architecture.md) · [`docs/spec-v0.2.md`](spec-v0.2.md) · Companion plugin plan [`why250/cktir-eda:docs/xschem-project-materialization-plan.md`](https://github.com/why250/cktir-eda/pull/1).

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | Asymmetric import side (no `cktir.frontends` plugin protocol) | `src/cktir/backend.py:BackendPlugin` (`L13–24`) and `pyproject.toml:[project.entry-points."cktir.backends"]` support pluggable export backends, while import is hardcoded to `src/cktir/import_spice.py:import_spice_file` (`cktir import-spice`); third-party or `cktir-eda` importers (`xschem`, `kicad`, `ltspice`, `virtuoso-json`) have no discovery contract. | Add `src/cktir/frontend.py` (`FrontendPlugin`, `register_frontend`, `discover_frontends`, `get_frontend`, `list_frontends`, built-in `SpiceFrontend` under `cktir.frontends` entry points), `cktir import-project <path> [--frontend auto|<name>]`, and `Registered frontends:` in `cktir info`. |
| **G2** | No formal multi-EDA roundtrip fidelity tiers or Compatibility Matrix | `src/cktir/svs.py:check_svs` checks topology equivalence on individual pairs, but there is no standardized `L1` (1-WL SVS topology) / `L2` (`< 1%` electrical parity) / `L3` (native GUI/headless project readiness) runner or machine-generated Compatibility Matrix across `(frontend -> cktir -> backend)` pairs. | Add `src/cktir/interop_matrix.py` (`FidelityReport`, `evaluate_interop_pair()`, `run_interop_matrix()`) + `cktir plugin-check --matrix` outputting JSON & Markdown `L1/L2/L3` tables for CI and `README.md`. |
| **G3** | Lossy roundtrips for tool-specific metadata & hardcoded PDK bindings | `src/cktir/model.py:Device` (`L59–68`), `Instance` (`L71–78`), and `Module` (`L81–98`) have no namespaced passthrough slot (`extensions`), so tool-specific properties (KiCad footprints, Xschem `format=`/`code_shown`, Virtuoso CDF) are dropped on roundtrip; PDK model strings are embedded directly in topology files rather than resolved via swappable target profiles. | Add optional backward-compatible `extensions: dict[str, dict[str, Any]]` on `Module`/`Device`/`Instance` preserved verbatim through `parser.py` and `fmt.py` (ignored by `1-WL SVS`), plus declarative `src/cktir/profiles.py:TargetProfile` (`resolve_target_profile()`, `apply_profile()`) decoupling logical topology from PDK/EDA symbol & parameter bindings. |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Est. Core LOC | Test/CI LOC | Risk | CI Impact |
|---|---|---|---|---|---:|---:|---|---|
| **U1** | `v5.1.0` prep | G1 | None | `cktir-eda` `E1–E4` (`v0.2.0`) | `+135` | `+85` | Low | `< 2s` |
| **U2** | `v5.1.0` prep | G2 | U1 | `cktir-eda` `E3–E4` | `+120` | `+90` | Low | `< 5s` |
| **U3** | `v5.1.0` | G3 | U1 | `cktir-eda` `v0.3.0` frontends | `+125` | `+110` | Medium | `< 3s` |

## 3. Sequenced PR Specifications

### U1 (`v5.1.0` prep): Symmetric `cktir.frontends` Plugin Protocol & Built-In `SpiceFrontend`
- **Fixes Gap:** `G1`
- **Target Files:**
  - `src/cktir/frontend.py` (new, `<= 160` LOC)
  - `src/cktir/__init__.py` (re-export `FrontendPlugin`, `discover_frontends`, `get_frontend`, `list_frontends`, `register_frontend`)
  - `src/cktir/cli/_ir.py` (add `import-project` subcommand & `Registered frontends:` in `_cmd_info`; keep `_ir.py <= 250` LOC)
  - `pyproject.toml` (`[project.entry-points."cktir.frontends"] spice = "cktir.frontend:SpiceFrontend"`)
  - `tests/test_v51_frontends_and_interop.py` (new)
  - `tests/test_v32_architecture_guardrails.py` (update total cap `10,450 -> 10,850` for `v5.1.0` and CLI command count `30 -> 31`)
- **Interface & Protocol Contracts:**
  - `@runtime_checkable class FrontendPlugin(Protocol)`:
    - `name: str`
    - `extensions: tuple[str, ...]` (e.g., `(".sp", ".spice", ".cir", ".net", ".cdl")`)
    - `def can_import(self, path: Path) -> bool: ...`
    - `def import_project(self, path: Path, out_dir: Path, *, pdk: str | None = None, **kwargs: Any) -> list[Path]: ...`
  - `discover_frontends(force: bool = False) -> dict[str, FrontendPlugin]` (defensively wraps broken third-party `ep.load()` with clear `RuntimeError` naming the offending distribution, never crashing `cktir info` silently).
  - `detect_frontend(path: Path) -> FrontendPlugin` matches `can_import(path)` / suffix unambiguously (raises `ValueError` listing candidates on tie or miss).
  - CLI: `cktir import-project <path> -o <out_dir> [--frontend auto|<name>] [--pdk sky130|gf180mcu|ihp_sg13g2]`.
- **Non-Goals & Compatibility Guardrails:**
  - Keep existing `cktir import-spice` 100% unchanged and backward compatible.
  - Zero third-party runtime dependencies; every module `<= 600` LOC; every CLI module `<= 250` LOC.
- **Risk & Mitigation:**
  - **Risk:** Stale or broken third-party `cktir.frontends` / `cktir.backends` entry point breaks `cktir info`.
  - **Mitigation:** Catch `ImportError`/`AttributeError` per entry point during discovery when `strict=False`, surfacing a diagnostic warning while keeping built-in plugins operational.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v51_frontends_and_interop.py tests/test_v32_architecture_guardrails.py
  python -m cktir.cli info
  ```
  - `list_frontends()` includes `"spice"`, `detect_frontend(Path("foo.sp")).name == "spice"`, and `cktir import-project` imports SPICE netlists identically to `cktir import-spice`.

### U2 (`v5.1.0` prep): 3-Tier Interoperability Fidelity Contract (`L1`/`L2`/`L3`) & Matrix Runner
- **Fixes Gap:** `G2`
- **Target Files:**
  - `src/cktir/interop_matrix.py` (new, `<= 180` LOC)
  - `src/cktir/cli/_eda.py` (add `--matrix` mode to `cktir plugin-check`, keeping `_eda.py <= 250` LOC)
  - `tests/test_v51_frontends_and_interop.py`
- **Interface & Fidelity Contracts:**
  - `@dataclass(frozen=True) class FidelityReport`:
    - `source_frontend: str`, `target_backend: str`, `design_name: str`
    - `l1_topology_svs: bool` (`1-WL check_svs` after `frontend -> cktir -> backend -> re-import`)
    - `l2_electrical_parity: bool | None` (`None` if no testbench/simulator, else max relative error `< 1.0%` on DC OP / AC Gain / UGBW)
    - `l3_project_ready: bool | None` (`True` when native project artifacts + symbol/headless check pass)
    - `tier: str` (`"FAIL" | "L1" | "L2" | "L3"`)
  - `evaluate_interop_pair(design: Design, backend_name: str, work_dir: Path, *, frontend_name: str = "spice", run_l2: bool = False) -> FidelityReport`
  - `format_matrix_markdown(reports: list[FidelityReport]) -> str` renders a clean Markdown Compatibility Matrix suitable for CI artifacts and `README.md`.
- **Non-Goals & Compatibility Guardrails:**
  - Do NOT require proprietary EDA tools (Virtuoso/ADS) in core CI; `L3` cleanly reports `None` when a native external binary is absent.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_v51_frontends_and_interop.py
  ```
  - Built-in `spice -> cktir -> spice` achieves `tier="L2"` (with `ngspice`) and `tier="L1"` without simulator; paired with `cktir-eda`, `spice -> cktir -> xschem/kicad/ltspice` produces a machine-verified Markdown matrix.

### U3 (`v5.1.0` release): Lossless `extensions` Passthrough & Declarative `TargetProfile`
- **Fixes Gap:** `G3`
- **Target Files:**
  - `src/cktir/model.py` (add optional `extensions: dict[str, dict[str, Any]] = field(default_factory=dict)` on `Device`, `Instance`, `Module`)
  - `src/cktir/parser.py`, `src/cktir/fmt.py` (parse & deterministically emit `extensions` only when non-empty)
  - `src/cktir/profiles.py` (new, `<= 160` LOC: `TargetProfile`, `DeviceBindingRule`, `load_target_profile()`, `apply_target_profile()`)
  - `schemas/cktir-v0.2.schema.json` (allow optional `extensions` object with namespaced tool keys)
  - `tests/test_v51_frontends_and_interop.py`
  - `pyproject.toml`, `src/cktir/__init__.py`, `README.md`, `CHANGELOG.md` (bump `v5.1.0`)
- **Interface & Schema Contracts:**
  - `extensions` JSON shape (omitted when empty so existing `v0.1`/`v0.2` files remain byte-identical under `cktir fmt`):
    ```json
    "extensions": {
      "xschem": {"symbol": "sky130_fd_pr/nfet_01v8.sym"},
      "kicad": {"footprint": "Resistor_SMD:R_0402_1005Metric"}
    }
    ```
  - `TargetProfile` maps logical `(kind, variant)` -> `(target_model, symbol, pin_map, param_map)` so one topology `.ckt.json` can target `sky130`, `gf180mcu`, `ihp_sg13g2`, or `ltspice` without mutating source topology.
  - `1-WL SVS` (`src/cktir/svs.py`) ignores `extensions` by default so tool-specific metadata never breaks cross-EDA topology equivalence.
- **Non-Goals & Compatibility Guardrails:**
  - 100% backward compatibility with all existing `v0.1` and `v0.2` `.ckt.json` / `.ckt.jsonc` files and all `283+` tests.
  - Do NOT embed proprietary PDK files or vendor binaries in `cktir`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q
  ```
  - `extensions` survives `load_design -> fmt_design -> load_design` losslessly while `check_svs` returns `equivalent == True` with or without `extensions`.
  - `apply_target_profile` retargets a generic 5T OTA between `sky130` and `gf180mcu` profiles with `0` ERC errors.
  - Total `src/cktir/` LOC `<= 10,850` (`>= 650` LOC below historical `11.5k` ceiling), every module `<= 600` LOC, every CLI module `<= 250` LOC, `0` third-party runtime dependencies.

## 4. Cross-Repo Phased Roadmap (3-Repo Synergy)

| Milestone | Repo | Deliverable | Interop Level Unlocked |
|---|---|---|---|
| **Phase A** | `why250/cktir-eda` (`v0.2.0`, PR #1) | Submodule `.sym` + PDK/`K`/`S`/`B` symbols + `xschemrc` + `serdes_sky130` headless `xschem -n` check | **L3** (`SPICE -> CktIR -> Xschem` golden path) |
| **Phase B** | `why250/cktir` (`v5.1.0`, `U1–U3`) | `cktir.frontends` protocol + `L1/L2/L3` matrix runner + lossless `extensions` + `TargetProfile` | Universal bidirectional core contract |
| **Phase C** | `why250/cktir-eda` (`v0.3.0`) | Symmetric `XschemFrontend`, `KiCadFrontend`, `LTspiceFrontend` registered via `cktir.frontends` | **4×4 Compatibility Matrix** (`SPICE / Xschem / KiCad / LTspice`) |

## 5. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`main@fe546c5`) | Target After Plan (`v5.1.0`) |
|---|---|---|
| `src/cktir/` non-blank/comment LOC | `10,399 / 10,450` (max `537 / 600`) | `<= 10,800` (guardrail `10,850`, max `<= 600`) |
| Registered pluggable frontends (`cktir.frontends`) | `0` | `>= 1` built-in (`spice`) + plugin discovery |
| Interop fidelity tiers (`L1`/`L2`/`L3`) | Informal SVS only | Machine-verified `FidelityReport` + Markdown matrix |
| Tool-specific metadata roundtrip (`extensions`) | Dropped | 100% lossless passthrough (`fmt` + `parser` + `svs`-transparent) |
| Third-party runtime dependencies | `0` | `0` |
