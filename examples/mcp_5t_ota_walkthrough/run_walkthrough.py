"""Executable 5-minute AI-Native MCP walkthrough for a 5-transistor OTA.

Drives ``cktir.mcp_server.handle_jsonrpc_request`` strictly over JSON-RPC 2.0
on a temporary copy of ``examples/tb_diff_ac.ckt.json`` and
``examples/diff_stage.ckt.json`` (never mutating tracked repository files).
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from cktir.mcp_server import handle_jsonrpc_request
from cktir.workbench import WorkbenchKernel

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "examples"


def _rpc(
    kernel: WorkbenchKernel,
    req_id: int,
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    req: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        req["params"] = params
    resp = handle_jsonrpc_request(req, kernel)
    if resp is None:
        raise RuntimeError(f"Unexpected empty JSON-RPC response for {method}")
    return resp


def _call_tool(
    kernel: WorkbenchKernel,
    req_id: int,
    name: str,
    arguments: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    resp = _rpc(kernel, req_id, "tools/call", {"name": name, "arguments": arguments})
    if "error" in resp:
        raise RuntimeError(f"MCP tool {name} failed: {resp['error']}")
    result = resp["result"]
    if result.get("isError"):
        raise RuntimeError(f"MCP tool {name} returned isError=True: {result}")
    raw_text = result["content"][0]["text"]
    return json.loads(raw_text), raw_text


def run_walkthrough(
    work_dir: Path,
    *,
    with_sim: bool = True,
    with_render: bool = False,
) -> dict[str, Any]:
    """Run the 5T OTA MCP JSON-RPC walkthrough inside *work_dir*."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    tb_copy = work_dir / "tb_diff_ac.ckt.json"
    dut_copy = work_dir / "diff_stage.ckt.json"
    shutil.copy2(EXAMPLES_DIR / "tb_diff_ac.ckt.json", tb_copy)
    shutil.copy2(EXAMPLES_DIR / "diff_stage.ckt.json", dut_copy)

    kernel = WorkbenchKernel()
    steps: list[str] = []

    # 1. MCP Handshake & tool discovery
    init_resp = _rpc(kernel, 1, "initialize", {"protocolVersion": "2024-11-05"})
    init_result = init_resp["result"]
    steps.append("initialize")

    list_resp = _rpc(kernel, 2, "tools/list", {})
    tools = list_resp["result"]["tools"]
    tool_count = len(tools)
    steps.append("tools/list")

    # 2. Tier-1 structural index (compact topology summary)
    index_payload, index_text = _call_tool(
        kernel, 3, "cktir_index", {"path": str(tb_copy), "view": "summary"}
    )
    index_bytes = len(index_text.encode("utf-8"))
    steps.append("cktir_index")

    # 3. Strict validation before edits
    val_payload, _ = _call_tool(
        kernel, 4, "cktir_validate", {"file": str(tb_copy), "strict": True}
    )
    validation_ok = bool(val_payload.get("ok"))
    steps.append("cktir_validate")

    # 4. gm/Id sizing on PMOS current-mirror load M3 (auto-syncs matched M4)
    size_payload, _ = _call_tool(
        kernel,
        5,
        "cktir_size_loop",
        {
            "file": str(dut_copy),
            "ref": "M3",
            "kind": "pmos",
            "gm_over_id": 10.0,
            "id": "50u",
            "l": "300n",
            "pdk": "sky130",
            "sync_match": True,
            "run_sim": False,
        },
    )
    steps.append("cktir_size_loop")

    # 5. Re-validate and compile SPICE netlist to compare raw SPICE size vs. Tier-1 index
    reval_payload, _ = _call_tool(
        kernel, 6, "cktir_validate", {"file": str(tb_copy), "strict": True}
    )
    validation_ok = validation_ok and bool(reval_payload.get("ok"))

    spice_out = work_dir / "tb_diff_ac.sp"
    netlist_payload, _ = _call_tool(
        kernel,
        7,
        "cktir_netlist",
        {"file": str(tb_copy), "backend": "spice", "output_path": str(spice_out)},
    )
    spice_text = (
        spice_out.read_text(encoding="utf-8")
        if spice_out.exists()
        else str(netlist_payload.get("netlist", ""))
    )
    netlist_bytes = len(spice_text.encode("utf-8"))
    steps.append("cktir_netlist")

    # 6. Optional live ngspice AC simulation & measurement
    sim_metrics: dict[str, Any] | None = None
    if with_sim:
        sim_dir = work_dir / "sim"
        sim_payload, _ = _call_tool(
            kernel,
            8,
            "cktir_sim",
            {"file": str(tb_copy), "mode": "full", "work_dir": str(sim_dir)},
        )
        steps.append("cktir_sim")
        raw_file = sim_payload.get("raw_file") or ""
        if not raw_file:
            raw_candidates = sorted(sim_dir.glob("*.raw"))
            raw_file = str(raw_candidates[0]) if raw_candidates else ""
        if not raw_file:
            raise RuntimeError(f"cktir_sim did not produce a .raw file: {sim_payload}")
        meas_payload, _ = _call_tool(
            kernel,
            9,
            "cktir_measure",
            {"raw_file": raw_file, "kind": "ac", "out_node": "OUT"},
        )
        steps.append("cktir_measure")
        sim_metrics = meas_payload

    # 7. Optional schematic SVG render via cktir-flow plugin (graceful skip if absent)
    svg_written = False
    if with_render:
        svg_out = work_dir / "diff_stage.svg"
        render_resp = _rpc(
            kernel,
            10,
            "tools/call",
            {
                "name": "cktir_render_svg",
                "arguments": {
                    "file": str(dut_copy),
                    "output_path": str(svg_out),
                    "compiler": "flow",
                },
            },
        )
        if "error" not in render_resp and not render_resp["result"].get("isError"):
            svg_written = svg_out.exists() and svg_out.stat().st_size > 0
            steps.append("cktir_render_svg")

    return {
        "protocol_version": init_result.get("protocolVersion"),
        "server_version": init_result.get("serverInfo", {}).get("version"),
        "tool_count": tool_count,
        "index_modules": int(index_payload.get("count", 0)),
        "index_bytes": index_bytes,
        "netlist_bytes": netlist_bytes,
        "validation_ok": validation_ok,
        "sized_updates": size_payload.get("updates") or size_payload.get("sizing") or size_payload,
        "sim_metrics": sim_metrics,
        "svg_written": svg_written,
        "steps": steps,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the 5T OTA MCP JSON-RPC walkthrough.")
    parser.add_argument("--no-sim", action="store_true", help="Skip live ngspice simulation and measurement.")
    parser.add_argument("--render", action="store_true", help="Render diff_stage.svg via cktir-flow if installed.")
    parser.add_argument("--work-dir", type=Path, default=None, help="Optional working directory (default: temp dir).")
    args = parser.parse_args(argv)

    if args.work_dir is not None:
        summary = run_walkthrough(args.work_dir, with_sim=not args.no_sim, with_render=args.render)
    else:
        with tempfile.TemporaryDirectory(prefix="cktir_mcp_walkthrough_") as tmp:
            summary = run_walkthrough(Path(tmp), with_sim=not args.no_sim, with_render=args.render)

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["validation_ok"] and summary["tool_count"] >= 21 else 1


if __name__ == "__main__":
    raise SystemExit(main())
