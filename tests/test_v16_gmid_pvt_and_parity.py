"""v1.6 tests: PDK lowering, real ngspice gm/Id LUT extraction, parallel PVT pool, and AST parity."""
from __future__ import annotations

import ast
import shutil
from pathlib import Path

import pytest

from cktir.gmid import size_mosfet_gmid
from cktir.mcp_server import MCP_TOOLS, handle_jsonrpc_request
from cktir.model import Device
from cktir.parser import load_design
from cktir.sdk import DomainManifest, ihp_sg13g2_manifest, sky130_manifest
from cktir.sim import run_simulation
from cktir.workbench import WorkbenchKernel

ROOT = Path(__file__).resolve().parent.parent
HAS_NGSPICE = shutil.which("ngspice") is not None


def test_pdk_lowering_folding_grid_and_ihp_manifest() -> None:
    sky = sky130_manifest()
    ihp = ihp_sg13g2_manifest()
    assert ihp.name == "ihp_sg13g2"
    assert ihp.contract.track == "process_exact"

    # Multi-finger folding: 45u / 10u -> nf=5, w_finger=9u
    dev_big = Device(
        ref="M1",
        kind="nmos",
        variant="svt",
        pins={"D": "OUT", "G": "IN", "S": "VSS"},
        params={"w": "45u", "l": "180n", "m": "2"},
    )
    lowered = sky.lower_device(dev_big)
    assert lowered["nf"] == 5
    assert abs(lowered["w_finger"] - 9e-6) < 1e-12
    assert lowered["m"] == 2
    assert lowered["bulk"] == "VSS"
    assert lowered["grid_warnings"] == []

    # Off-grid warning: 1.003u is not a multiple of 5nm
    dev_offgrid = Device(
        ref="M2",
        kind="pmos",
        variant="svt",
        pins={"D": "OUT", "G": "IN", "S": "VDD"},
        params={"w": "1.003u", "l": "180n"},
    )
    lowered_bad = ihp.lower_device(dev_offgrid)
    assert lowered_bad["bulk"] == "VDD"
    assert len(lowered_bad["grid_warnings"]) == 1

    # Manifest serialization roundtrip preserves lowering rules
    rt = DomainManifest.from_dict(sky.to_dict())
    rule = rt.resolve_device(dev_big)
    assert rule is not None and rule.lowering is not None
    assert rule.lowering.max_finger_w == 10e-6


def test_sim_directive_injection_save_ic_uic_and_temp(tmp_path: Path) -> None:
    design = load_design(ROOT / "examples" / "rc_lowpass.ckt.jsonc")
    res = run_simulation(
        design,
        mode="dry-run",
        work_dir=tmp_path,
        save_nodes=["out", "in"],
        uic=True,
        initial_conditions={"out": 0.0},
        temp_c=85.0,
    )
    assert res.ok
    sp = res.netlist_path.read_text(encoding="utf-8")
    assert ".temp 85" in sp
    assert ".save v(out) v(in)" in sp
    assert ".ic v(out)=0" in sp


@pytest.mark.skipif(not HAS_NGSPICE, reason="ngspice binary not installed")
def test_real_ngspice_gmid_lut_characterization_and_sizing(tmp_path: Path) -> None:
    kern = WorkbenchKernel(state_dir=tmp_path)

    # Without cached LUT, sizing falls back explicitly to empirical_fallback
    emp = kern.size_gmid(kind="nmos", gm_over_id=12.0, id_str="100u", l_str="270n", pdk="sky130")
    assert emp["source"] == "empirical_fallback"

    # Extract real ngspice BSIM4 gm/Id LUT and cache it
    char_res = kern.char_pdk(pdk="sky130", corner="tt", temp_c=27.0, l_grid=("180n", "360n"))
    assert char_res["lut_path"] and Path(char_res["lut_path"]).is_file()
    assert all(cnt >= 5 for cnt in char_res["nmos_points"].values())
    assert all(cnt >= 5 for cnt in char_res["pmos_points"].values())

    # Now sizing uses the characterized LUT via 2D log-linear interpolation at L=270n
    lut_sized = kern.size_gmid(kind="nmos", gm_over_id=12.0, id_str="100u", l_str="270n", pdk="sky130")
    assert lut_sized["source"] == "pdk_lut"
    assert lut_sized["w_m"] > 0

    # Direct ihp_sg13g2 preset sizing works cleanly
    ihp_rec = size_mosfet_gmid(kind="pmos", gm_over_id=10.0, id_a=50e-6, l_m=130e-9, pdk="ihp_sg13g2")
    assert ihp_rec.pdk == "ihp_sg13g2"
    assert ihp_rec.w_m > 0


@pytest.mark.skipif(not HAS_NGSPICE, reason="ngspice binary not installed")
def test_parallel_pvt_batch_pool_real_ngspice(tmp_path: Path) -> None:
    kern = WorkbenchKernel(state_dir=tmp_path)
    corners = [
        {"name": "cold_m40", "temp_c": -40.0},
        {"name": "nom_27", "temp_c": 27.0},
        {"name": "hot_125", "temp_c": 125.0},
    ]
    res = kern.sim_batch(
        ROOT / "examples" / "rc_lowpass.ckt.jsonc",
        corners,
        mode="full",
        work_dir=tmp_path / "pvt",
        max_workers=3,
        timeout_sec=30.0,
    )
    assert res["ok"] is True
    assert res["total_corners"] == 3
    assert res["passed_corners"] == 3
    for cname in ("cold_m40", "nom_27", "hot_125"):
        assert res["corners"][cname]["ok"] is True


def test_workbench_mcp_cli_ast_parity(tmp_path: Path) -> None:
    """AST parity check ensuring every MCP tool maps cleanly to a WorkbenchKernel method."""
    wb_tree = ast.parse((ROOT / "src" / "cktir" / "workbench.py").read_text(encoding="utf-8"))
    wb_methods: set[str] = set()
    for node in wb_tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "WorkbenchKernel":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and not item.name.startswith("_"):
                    wb_methods.add(item.name)

    mcp_names = {t["name"] for t in MCP_TOOLS}
    for name in mcp_names:
        assert name.startswith("cktir_")
        kernel_method = name.removeprefix("cktir_")
        assert kernel_method in wb_methods, f"MCP tool '{name}' has no matching WorkbenchKernel.{kernel_method}"

    # Smoke-test MCP dispatch for cktir_sim (dry-run)
    kern = WorkbenchKernel(state_dir=tmp_path)
    resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "cktir_sim",
                "arguments": {"file": str(ROOT / "examples" / "rc_lowpass.ckt.jsonc"), "mode": "dry-run", "work_dir": str(tmp_path / "mcp_sim")},
            },
        },
        kernel=kern,
    )
    assert resp is not None and "result" in resp and resp["result"]["isError"] is False
