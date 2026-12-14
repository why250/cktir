# 5-Minute AI-Native MCP Walkthrough: 5-Transistor OTA

This walkthrough shows how an AI agent (Claude Desktop, Cursor, Gemini CLI, or any Model Context Protocol client) inspects, sizes, simulates, measures, and optionally renders a 5-transistor differential OTA (`DIFF_STAGE` inside `TB_DIFF_AC`) using CktIR's built-in JSON-RPC 2.0 MCP server (`cktir mcp`).

Everything runs locally with **zero LLM API keys**, **zero external PDK downloads**, and **zero mutations to tracked files**.

## Quick Run

```bash
# Full closed loop (JSON-RPC handshake -> index -> validate -> gm/Id size -> netlist -> ngspice AC sim -> measure)
python examples/mcp_5t_ota_walkthrough/run_walkthrough.py

# Pure-stdlib mode (no ngspice required)
python examples/mcp_5t_ota_walkthrough/run_walkthrough.py --no-sim

# Also render schematic SVG via optional cktir-flow plugin (and keep generated files under ./out_walkthrough)
python examples/mcp_5t_ota_walkthrough/run_walkthrough.py --render --work-dir ./out_walkthrough
```

## 3-Tier Anti-Bloat MCP Session Transcript

| Step | JSON-RPC Call | Purpose | Measured Output |
|---|---|---|---|
| 1 | `initialize` + `tools/list` | Handshake & discover tools | `22` tools registered (`protocolVersion: 2024-11-05`) |
| 2 | `cktir_index` (`view="summary"`) | Tier-1 structural overview with Merkle hashes & motifs | `2` modules (`DIFF_STAGE`, `TB_DIFF_AC`), `543` bytes JSON (`diff_pair`, `tail_source`, `current_mirror`) |
| 3 | `cktir_validate` (`strict=true`) | ERC/LVS-lite static check before edits | `ok: true` |
| 4 | `cktir_size_loop` (`ref="M3"`, `gm_over_id=10`, `id="50u"`, `l="300n"`) | `gm/Id` sizing on PMOS mirror load `M3` with `@match` sync to `M4` | `w="7.24638u"`, `l="300n"`, `gm=0.5 mS` |
| 5 | `cktir_netlist` (`backend="spice"`) | Compile updated hierarchy to SPICE | `708` bytes raw SPICE netlist vs. `543` bytes Tier-1 index |
| 6 | `cktir_sim` + `cktir_measure` (`kind="ac"`, `out_node="OUT"`) | Closed-loop `ngspice` OP + AC verification | DC gain `43.77 dB`, `f_3dB = 7.41 MHz`, `P_dc = 0.878 mW` (`181` AC points) |
| 7 | `cktir_render_svg` (`compiler="flow"`, optional) | Publication-grade schematic SVG via [`cktir-flow`](https://github.com/why250/cktir-flow) | `svg_written: true` when `cktir[schematic]` is installed |

## Visual Results (Closed-Loop Sizing + `ngspice` + `cktir-flow`)

### Auto-Compiled Schematic with Live DC Operating-Point Overlay
Compiled deterministically via `cktir-flow` (`score=98.3`, `0` overlaps/opens/shorts) after `gm/Id` sizing and `ngspice` OP extraction (`--instance X_DUT`):

![DIFF_STAGE Schematic with DC Operating-Point Overlay](assets/diff_stage.svg)

### Closed-Loop `ngspice` AC Frequency Response
Extracted directly from `TB_DIFF_AC.full.raw` (`181` AC frequency points, `DC Gain = 43.77 dB`, `f_-3dB = 7.41 MHz`):

![5T OTA AC Bode Plot](assets/ac_bode.svg)

## Why Tier-1 Index Beats Raw SPICE for Agents

Even on a small 2-module hierarchy (`TB_DIFF_AC` + `DIFF_STAGE`), the Tier-1 `cktir_index` summary (`543` bytes JSON) is smaller than the compiled SPICE netlist (`708` bytes) while giving the agent information raw SPICE never surfaces:

- **Topological order & dependency graph** (`DIFF_STAGE -> TB_DIFF_AC`)
- **Detected analog motifs** (`diff_pair(M1,M2)`, `tail_source(M5)`, `current_mirror(M3,M4)`)
- **Per-module Merkle hashes** for safe optimistic concurrency (`cktir_transact`)

On hierarchical mixed-signal designs with dozens of subcircuits, Tier-1 indexing keeps agent context compact (`O(modules)` lines) instead of dumping thousands of lines of flattened SPICE.

## Related Files

- Executable driver: [`run_walkthrough.py`](run_walkthrough.py)
- Generated visual assets: [`assets/diff_stage.svg`](assets/diff_stage.svg) · [`assets/ac_bode.svg`](assets/ac_bode.svg)
- Source circuits: [`../tb_diff_ac.ckt.json`](../tb_diff_ac.ckt.json) · [`../diff_stage.ckt.json`](../diff_stage.ckt.json)
- CI regression test: [`../../tests/test_mcp_walkthrough.py`](../../tests/test_mcp_walkthrough.py)
- Root onboarding guide: [`../../README.md`](../../README.md)
