"""Tests for Slice S4: Opt-in SVS-guarded SPICE array folding (--fold-arrays)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cktir.backend import emit_netlist
from cktir.cli import main as cli_main
from cktir.import_spice import import_spice_file, import_spice_text
from cktir.index import build_design_index
from cktir.parser import load_design, parse_design_dict
from cktir.svs import check_svs


@pytest.mark.unit
def test_fold_arrays_binary_weighted_cap_bank_and_instance_bank_svs_parity() -> None:
    spice = """
.subckt INV IN OUT VDD VSS
MP OUT IN VDD VDD pmos w=2u l=180n
MN OUT IN VSS VSS nmos w=1u l=180n
.ends INV

.subckt CDAC_AND_BUF VTOP B0 B1 B2 B3 B4 B5 B6 B7 Y0 Y1 Y2 Y3 VDD VSS
C_P0 VTOP B0 10f
C_P1 VTOP B1 20f
C_P2 VTOP B2 40f
C_P3 VTOP B3 80f
C_P4 VTOP B4 160f
C_P5 VTOP B5 320f
C_P6 VTOP B6 640f
C_P7 VTOP B7 1.28p
C_DUMMY VTOP VSS 10f
X_BUF0 B0 Y0 VDD VSS INV
X_BUF1 B1 Y1 VDD VSS INV
X_BUF2 B2 Y2 VDD VSS INV
X_BUF3 B3 Y3 VDD VSS INV
.ends CDAC_AND_BUF
.end
"""
    unfolded = import_spice_text(spice, fold_arrays=False)
    folded = import_spice_text(spice, fold_arrays=True)

    # Default fold_arrays=False keeps scalar entries
    assert "C_P0" in unfolded["CDAC_AND_BUF"]["devices"]
    assert "C_P<0:7>" not in unfolded["CDAC_AND_BUF"]["devices"]

    # fold_arrays=True collapses C_P0..C_P7 and X_BUF0..X_BUF3
    f_doc = folded["CDAC_AND_BUF"]
    assert "C_P<0:7>" in f_doc["devices"]
    assert "C_DUMMY" in f_doc["devices"]
    assert len(f_doc["devices"]) == 2
    assert "X_BUF<0:3>" in f_doc["instances"]
    assert len(f_doc["instances"]) == 1

    # Verify full SVS + Merkle + SPICE parity via temp files
    u_des = parse_design_dict(unfolded["CDAC_AND_BUF"])
    f_des = parse_design_dict(f_doc)
    assert len(f_des.root.device_arrays) == 1
    assert f_des.root.device_arrays[0].weight_mode == "binary_weighted"
    assert len(f_des.root.instance_arrays) == 1
    assert f_des.root.instance_arrays[0].raw_name == "X_BUF<0:3>"
    assert len(u_des.root.devices) == len(f_des.root.devices)
    assert len(u_des.root.instances) == len(f_des.root.instances)


@pytest.mark.unit
def test_fold_arrays_non_isomorphic_and_gapped_banks_stay_unfolded(tmp_path: Path) -> None:
    spice = """
.subckt MIXED_BANKS VTOP A0 A1 A2 A3 G0 G1 G3 VSS
* Non-linear pin permutation -> must stay unfolded
C_PERM0 VTOP A0 10f
C_PERM1 VTOP A2 10f
C_PERM2 VTOP A1 10f
C_PERM3 VTOP A3 10f
* Missing index 2 -> must stay unfolded
C_GAP0 VTOP G0 10f
C_GAP1 VTOP G1 10f
C_GAP3 VTOP G3 10f
* Clean uniform descending bank -> folds cleanly
C_DESC3 VTOP A3 20f
C_DESC2 VTOP A2 20f
C_DESC1 VTOP A1 20f
C_DESC0 VTOP A0 20f
.ends MIXED_BANKS
.end
"""
    sp_path = tmp_path / "mixed.spice"
    sp_path.write_text(spice, encoding="utf-8")

    out_u = tmp_path / "unfolded"
    out_f = tmp_path / "folded"
    import_spice_file(sp_path, out_u, fold_arrays=False)
    import_spice_file(sp_path, out_f, fold_arrays=True)

    f_doc = json.loads((out_f / "mixed_banks.ckt.json").read_text(encoding="utf-8"))
    assert "C_PERM0" in f_doc["devices"] and "C_PERM<0:3>" not in f_doc["devices"]
    assert "C_GAP0" in f_doc["devices"] and "C_GAP<0:3>" not in f_doc["devices"]
    assert "C_DESC<3:0>" in f_doc["devices"]

    u_des = load_design(out_u / "mixed_banks.ckt.json")
    f_des = load_design(out_f / "mixed_banks.ckt.json")
    assert u_des.ok and f_des.ok
    assert check_svs(u_des, f_des).equivalent is True
    assert build_design_index(u_des)[0].merkle_hash == build_design_index(f_des)[0].merkle_hash
    assert emit_netlist(u_des, backend="spice") == emit_netlist(f_des, backend="spice")


@pytest.mark.unit
def test_cli_import_spice_fold_arrays_flag(tmp_path: Path) -> None:
    sp = tmp_path / "bank.spice"
    sp.write_text(
        ".subckt BANK VTOP B0 B1 B2 B3\n"
        "C0 VTOP B0 10f\n"
        "C1 VTOP B1 20f\n"
        "C2 VTOP B2 40f\n"
        "C3 VTOP B3 80f\n"
        ".ends BANK\n.end\n",
        encoding="utf-8",
    )
    out_u = tmp_path / "u"
    out_f = tmp_path / "f"
    assert cli_main(["import-spice", str(sp), "-o", str(out_u)]) == 0
    assert cli_main(["import-spice", str(sp), "-o", str(out_f), "--fold-arrays"]) == 0

    f_doc = json.loads((out_f / "bank.ckt.json").read_text(encoding="utf-8"))
    assert "C<0:3>" in f_doc["devices"]

    u_des = load_design(out_u / "bank.ckt.json")
    f_des = load_design(out_f / "bank.ckt.json")
    assert check_svs(u_des, f_des).equivalent is True
    assert emit_netlist(u_des, backend="spice") == emit_netlist(f_des, backend="spice")
