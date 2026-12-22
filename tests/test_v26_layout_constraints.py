"""v2.6 Part 1 tests: ALIGN .const.json, KLayout constraint manifest, and Netgen LVS bundle export."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("cktir_eda")

from cktir import (
    WorkbenchKernel,
    export_align_constraints,
    export_klayout_constraints,
    export_netgen_lvs_bundle,
    load_design,
    validate_align_constraints,
)
from cktir.cli import main as cli_main
from cktir.mcp_server import handle_jsonrpc_request

ROOT = Path(__file__).resolve().parents[1]
ANALOG_IP_DIR = ROOT / "benchmarks" / "analog_ip"
ALL_PILLAR1_CELLS = sorted(ANALOG_IP_DIR.glob("*.ckt.json"))


def test_align_constraints_schema_valid_on_all_12_pillar1_benchmarks() -> None:
    assert len(ALL_PILLAR1_CELLS) == 12
    sym_cells = 0
    for cell_path in ALL_PILLAR1_CELLS:
        design = load_design(cell_path)
        assert design.ok, f"{cell_path.name} failed to load"
        consts = export_align_constraints(design)
        errors = validate_align_constraints(consts)
        assert errors == [], f"ALIGN schema errors on {cell_path.name}: {errors}"
        kinds = {c["constraint"] for c in consts}
        # Every analog IP cell should declare at least power/ground ports
        assert "PowerPorts" in kinds or "GroundPorts" in kinds, f"No rail ports on {cell_path.name}"
        if "SymmetricBlocks" in kinds:
            sym_cells += 1
    # Differential & mirrored cells (OTA, bandgap, StrongARM, etc.) must yield symmetry constraints
    assert sym_cells >= 8


def test_align_strongarm_has_clock_symmetry_and_groups() -> None:
    design = load_design(ANALOG_IP_DIR / "10_strongarm_comparator.ckt.json")
    assert design.ok
    consts = export_align_constraints(design)
    assert validate_align_constraints(consts) == []
    by_kind = {c["constraint"]: c for c in consts}
    assert "PowerPorts" in by_kind
    assert "GroundPorts" in by_kind
    assert "ClockPorts" in by_kind
    assert "SymmetricBlocks" in by_kind
    assert len(by_kind["SymmetricBlocks"]["pairs"]) >= 3


def test_klayout_and_netgen_lvs_bundle_export(tmp_path: Path) -> None:
    design = load_design(ANALOG_IP_DIR / "02_two_stage_miller_ota.ckt.json")
    assert design.ok

    kl = export_klayout_constraints(design)
    assert kl["$schema"] == "cktir/klayout-constraints/v0.1"
    assert kl["module"] == design.root.name
    assert len(kl["rails"]["power"]) >= 1
    assert len(kl["rails"]["ground"]) >= 1
    assert len(kl["symmetry_pairs"]) >= 1

    lvs_files = export_netgen_lvs_bundle(
        design,
        tmp_path / "lvs_out",
        layout_spice="ota_extracted.spice",
        setup_file="sky130A_setup.tcl",
    )
    assert lvs_files["schematic_spice"].is_file()
    assert lvs_files["tcl"].is_file()
    assert lvs_files["shell"].is_file()
    assert os.access(lvs_files["shell"], os.X_OK)
    tcl_text = lvs_files["tcl"].read_text(encoding="utf-8")
    assert "ota_extracted.spice" in tcl_text
    assert "sky130A_setup.tcl" in tcl_text
    assert "lvs " in tcl_text


def test_cli_and_mcp_export_constraints(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = ANALOG_IP_DIR / "01_five_t_ota.ckt.json"
    out_align = tmp_path / "five_t_ota.const.json"
    rc = cli_main(["export-constraints", str(target), "--format", "align", "-o", str(out_align), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["count"] >= 2
    assert out_align.is_file()
    written = json.loads(out_align.read_text(encoding="utf-8"))
    assert validate_align_constraints(written) == []

    # Netgen CLI export
    out_lvs = tmp_path / "lvs_cli"
    rc_lvs = cli_main(["export-constraints", str(target), "--format", "netgen", "-o", str(out_lvs), "--json"])
    assert rc_lvs == 0
    lvs_payload = json.loads(capsys.readouterr().out)
    assert lvs_payload["ok"] is True
    assert Path(lvs_payload["files"]["shell"]).is_file()

    # MCP cktir_export_constraints
    kernel = WorkbenchKernel(state_dir=tmp_path / "ws")
    resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "cktir_export_constraints",
                "arguments": {
                    "file": str(target),
                    "format": "klayout",
                },
            },
        },
        kernel=kernel,
    )
    assert resp is not None
    mcp_res = json.loads(resp["result"]["content"][0]["text"])
    assert mcp_res["ok"] is True
    assert mcp_res["format"] == "klayout"
    assert mcp_res["manifest"]["module"] == "FIVE_T_OTA"
