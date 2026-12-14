# AI-Native MCP Showcase & Onboarding Plan (`v4.4.0 -> v4.4.1`)

> **Baseline:** `main@7dca52f` (`48` Python files in `src/cktir/`, `11,298` non-blank/non-comment LOC against the `11,500` ceiling, largest module `src/cktir/backend_xschem.py` at `562 / 600` LOC, `283` pytest tests collected, `ruff check src tests` clean, `examples/` contains `6` raw circuit files and `0` end-to-end walkthroughs, `README.md` has `0` MCP client setup snippets).
> **Objective:** Add a deterministic, CI-verified 5-minute AI-Native MCP end-to-end walkthrough (natural-language spec -> `cktir mcp` JSON-RPC tools -> `gm/Id` sizing -> `ngspice` closed-loop verification -> optional `cktir-flow` SVG) and copy-pasteable MCP client configurations in `README.md`, with **`+0` runtime LOC** in `src/cktir/`.
> **Related Docs:** [`docs/improvement-plan-template.md`](improvement-plan-template.md) · [`docs/archive/cli-modularization-and-core-slimming-plan.md`](archive/cli-modularization-and-core-slimming-plan.md) · Companion plugin plan `why250/cktir-flow:docs/standalone-spice-cli-and-html-export-plan.md`.

## 1. Code-Audited Gaps

| ID | Gap Area | Current Code Evidence (`file:symbol`) | Target Production Standard |
|---|---|---|---|
| **G1** | No runnable AI-Native MCP end-to-end showcase | `examples/` contains only `6` static `.ckt.json`/`.ckt.jsonc`/`.dc_op.json` files (`diff_stage`, `rc_lowpass`, `two_stage_opamp`, and two AC testbenches); `src/cktir/mcp_server.py:handle_jsonrpc_request` exposes `22` tools (`L56–L225`) with no guided walkthrough demonstrating the 3-tier anti-bloat workflow (`index` -> `size` -> `sim` -> `measure` -> `render`). | Add `examples/mcp_5t_ota_walkthrough/README.md` + `examples/mcp_5t_ota_walkthrough/run_walkthrough.py` executing a real multi-step JSON-RPC MCP session (`tools/list`, `cktir_index`, `cktir_validate`, `cktir_size_loop`, `cktir_sim`, `cktir_measure`, and optional `cktir_render`) with measured token/size comparison vs. raw SPICE. |
| **G2** | No copy-pasteable MCP client setup in `README.md` | `README.md` mentions `cktir mcp` on a single line (`L123`) and contains `0` occurrences of `mcpServers`, `Claude`, or `Cursor`; external users evaluating CktIR for AI agents cannot wire it into their IDE/agent in under 60 seconds. | Add a compact **AI Agent / MCP Quickstart** subsection in `README.md` with copy-pasteable `mcpServers` JSON for Claude Desktop / Cursor / Gemini CLI (`command: "cktir", args: ["mcp"]`), linking directly to `examples/mcp_5t_ota_walkthrough/README.md`. |
| **G3** | Walkthrough drift risk | No automated test exercises an example walkthrough script against `handle_jsonrpc_request` in CI. | Add `tests/test_mcp_walkthrough.py` running `examples/mcp_5t_ota_walkthrough/run_walkthrough.py` in CI (`@pytest.mark.sim` for the live `ngspice` step, unconditional unit check for the JSON-RPC protocol & index/validate/size steps). |

## 2. Execution Matrix (Dependencies, Risk & Budget)

| PR | Version | Fixes | Depends On | Parallelizable With | Runtime LOC | Example/Test LOC | Risk | CI Impact |
|---|---|---|---|---|---:|---:|---|---|
| **M1** | `v4.4.1` prep | G1, G3 | None | Companion `cktir-flow` C1, C2 | `0` | `+190` | Low | `+4s` (`ngspice` AC sim) |
| **M2** | `v4.4.1` | G2 | M1 | Companion `cktir-flow` C2 | `0` | `+45` (docs/test) | Low | `< 1s` |

## 3. Sequenced PR Specifications

### M1 (`v4.4.1` prep): Executable 5T OTA MCP Walkthrough & CI Regression Test
- **Fixes Gaps:** `G1`, `G3`
- **Target Files:**
  - `examples/mcp_5t_ota_walkthrough/README.md`
  - `examples/mcp_5t_ota_walkthrough/run_walkthrough.py`
  - `tests/test_mcp_walkthrough.py`
- **Interface & Execution Contract:**
  - `run_walkthrough.py` exposes `run_walkthrough(work_dir: Path, *, with_sim: bool = True, with_render: bool = False) -> dict[str, Any]` and a CLI `python examples/mcp_5t_ota_walkthrough/run_walkthrough.py [--no-sim] [--render]`.
  - Drives `cktir.mcp_server:handle_jsonrpc_request` strictly over standard JSON-RPC 2.0 payloads (`initialize`, `tools/list`, `tools/call` for `cktir_index`, `cktir_validate`, `cktir_size_loop` / `cktir_netlist`, `cktir_sim`, `cktir_measure`, and optional `cktir_render`).
  - Operates on a temporary copy of `examples/tb_diff_ac.ckt.json` / `benchmarks/analog_ip/01_five_t_ota.ckt.json` inside `work_dir` (never mutating tracked repo files).
  - Returns a structured JSON summary including `tool_count`, `index_bytes`, `netlist_bytes`, `validation_ok`, `sim_metrics` (when `with_sim=True`), and `svg_written` (when `with_render=True` and `cktir-flow` is installed).
- **Non-Goals & Compatibility Guardrails:**
  - **`+0` LOC to `src/cktir/`** (`11,298 / 11,500` LOC and `<= 600` LOC/module cap unchanged; zero third-party runtime deps).
  - Do NOT require an external LLM API key, network access, or installed PDK to run `run_walkthrough.py` or `tests/test_mcp_walkthrough.py`.
- **Risk & Mitigation:**
  - **Risk:** `run_walkthrough.py` fails in environments without `ngspice` or `cktir-flow`.
  - **Mitigation:** Support `--no-sim` for pure-stdlib environments and gracefully skip `cktir_render` unless `--render` is requested and `flow` is registered; mark the live `ngspice` test with `@pytest.mark.sim` while keeping the JSON-RPC protocol test unconditional.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests examples/mcp_5t_ota_walkthrough/run_walkthrough.py
  PYTHONPATH=src python examples/mcp_5t_ota_walkthrough/run_walkthrough.py
  PYTHONPATH=src pytest -q tests/test_mcp_walkthrough.py
  ```
  - `run_walkthrough.py` exits `0` with `validation_ok == True` and `tool_count >= 22`.
  - `tests/test_mcp_walkthrough.py` passes with `0` failures and `0` skipped unit checks.

### M2 (`v4.4.1` release): README AI-Agent Quickstart & Release Sync
- **Fixes Gap:** `G2`
- **Target Files:**
  - `README.md`
  - `tests/test_packaging_and_docs_hygiene.py`
  - `pyproject.toml`, `src/cktir/__init__.py`, `CHANGELOG.md` (bump `v4.4.1`)
- **Concrete Implementation Steps:**
  1. Add a concise **AI Agent / MCP Quickstart** block in `README.md` containing a copy-pasteable `mcpServers` JSON snippet (`"command": "cktir", "args": ["mcp"]`) and a link to `examples/mcp_5t_ota_walkthrough/README.md`.
  2. Verify `examples/mcp_5t_ota_walkthrough/README.md` passes the existing relative-link check in `tests/test_packaging_and_docs_hygiene.py`.
  3. Bump to `v4.4.1` and publish via GitHub Release -> `publish.yml` (OIDC Trusted Publishing).
- **Non-Goals & Compatibility Guardrails:**
  - Keep `README.md` concise; put the detailed multi-turn transcript inside `examples/mcp_5t_ota_walkthrough/README.md`.
  - `+0` runtime LOC in `src/cktir/`.
- **Verification Commands & Definition of Done:**
  ```bash
  ruff check src tests
  PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py tests/test_v32_architecture_guardrails.py tests/test_mcp_walkthrough.py
  ```
  - `README.md` contains the `mcpServers` JSON block and resolves all internal links with `0` errors.
  - `src/cktir/` remains `11,298 <= 11,500` LOC and every module `<= 600` LOC.

## 4. Quantitative Acceptance Dashboard

| Metric / Gate | Current Baseline (`main@7dca52f`) | Target After Plan (`v4.4.1`) |
|---|---|---|
| `src/cktir/` non-blank/comment LOC | `11,298 / 11,500` (max `562 / 600`) | `11,298 / 11,500` (`+0` runtime LOC) |
| Executable MCP end-to-end walkthroughs | `0` | `1` (`examples/mcp_5t_ota_walkthrough/`, CI-tested) |
| Copy-pasteable `mcpServers` config in `README.md` | `0` | `1` (Claude Desktop / Cursor / Gemini CLI) |
| `pytest` tests collected | `283` | `>= 285` (`0` failures) |
| Third-party runtime dependencies | `0` | `0` |

## 5. Roadmap Handoff & LOC Budget Check

- **Downstream Unblock:** Pairs with `cktir-flow v0.9.0` (standalone SPICE-to-SVG/HTML CLI) to provide a complete external-user onboarding funnel for open-source IC/EDA community launch (Tiny Tapeout, OpenLane/SKY130, r/chipdesign, Show HN).
- **LOC Budget:** Projected `src/cktir/` LOC remains **`11,298 + 0 = 11,298 <= 11,500`**, max module unchanged at `562 <= 600`.
