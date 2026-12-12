"""Offline regression tests for PR-RF1 (G1 nested .subckt, G2 F/H CCCS/CCVS, G3 RF PDK passives)."""
from __future__ import annotations

from pathlib import Path

from cktir.backend import emit_netlist
from cktir.import_spice import import_spice_file, import_spice_with_ledger
from cktir.parser import load_design, parse_design_dict
from cktir.svs import check_svs


def _roundtrip_svs(spice_text: str, top_name: str, tmp_path: Path, pdk_profile: str = "ihp_sg13g2"):
    sp = tmp_path / f"{top_name}.spice"
    sp.write_text(spice_text, encoding="utf-8")
    out_dir = tmp_path / "out"
    import_spice_file(sp, out_dir, pdk_profile=pdk_profile)
    design = load_design(out_dir / f"{top_name.lower()}.ckt.json")
    assert design.ok and design.root is not None, [d.to_dict() for d in design.diagnostics]

    emitted = emit_netlist(design, backend="spice")
    re_sp = tmp_path / f"{top_name}_re.spice"
    re_sp.write_text(emitted, encoding="utf-8")
    re_dir = tmp_path / "re"
    import_spice_file(re_sp, re_dir, pdk_profile=pdk_profile)
    re_design = load_design(re_dir / f"{top_name.lower()}.ckt.json")
    assert re_design.ok, [d.to_dict() for d in re_design.diagnostics]

    svs = check_svs(design, re_design)
    assert svs.equivalent, f"SVS mismatch for {top_name}: {svs.mismatches}"
    return design, emitted


def test_g1_nested_subckt_preserves_enclosing_and_inner_modules(tmp_path: Path) -> None:
    """Xschem user-architecture-code nested .subckt must not clobber the enclosing .subckt."""
    netlist = """
.subckt RF_TOP VDD VSS OUTP OUTN
x1 OUTP OUTN TANK_IND
MM1 OUTP OUTN VSS VSS sg13_lv_nmos w=10u l=0.13u ng=2
MM2 OUTN OUTP VSS VSS sg13_lv_nmos w=10u l=0.13u ng=2
**** begin user architecture code
.subckt TANK_IND 1 2
R1 1 2 2.5
.ends
**** end user architecture code
.ends
"""
    mods, ledger = import_spice_with_ledger(netlist, top_name="RF_TOP", pdk_profile="ihp_sg13g2")
    assert ledger.coverage_report()["complete"] is True
    assert set(mods.keys()) == {"RF_TOP", "TANK_IND"}
    assert "x1" in mods["RF_TOP"]["instances"]
    assert "MM1" in mods["RF_TOP"]["devices"]
    assert "R1" in mods["TANK_IND"]["devices"]

    design, _emitted = _roundtrip_svs(netlist, "RF_TOP", tmp_path)
    assert len(design.root.devices) == 2
    assert len(design.root.instances) == 1


def test_g1_two_level_nested_subckt_stack(tmp_path: Path) -> None:
    """Multi-level nested .subckt definitions unwind cleanly onto their respective parents."""
    netlist = """
.subckt PLL_TOP CLK_IN CLK_OUT VDD VSS
x1 CLK_IN CLK_OUT VDD VSS VCO_BLK
CC1 VDD VSS 10p
.subckt VCO_BLK IN OUT VDD VSS
x1 OUT IN IND_STUB
MM1 OUT IN VSS VSS sg13_lv_nmos w=4u l=0.13u ng=1
.subckt IND_STUB 1 2
L1 1 2 4n
.ends
.ends
.ends
"""
    mods, ledger = import_spice_with_ledger(netlist, top_name="PLL_TOP", pdk_profile="ihp_sg13g2")
    assert ledger.coverage_report()["complete"] is True
    assert set(mods.keys()) == {"PLL_TOP", "VCO_BLK", "IND_STUB"}
    assert "CC1" in mods["PLL_TOP"]["devices"]
    assert "x1" in mods["PLL_TOP"]["instances"]
    assert "MM1" in mods["VCO_BLK"]["devices"]
    assert "L1" in mods["IND_STUB"]["devices"]

    _roundtrip_svs(netlist, "PLL_TOP", tmp_path)


def test_g2_cccs_ccvs_em_macromodel_import_and_svs_roundtrip(tmp_path: Path) -> None:
    """F (CCCS) and H (CCVS) in EM rational macromodels import losslessly and roundtrip via vctrl=."""
    netlist = """
.subckt IND_MODEL 1 2
Vam1 1 n2 dc 0
Rport1 n2 0 50
Vam2 2 n4 dc 0
Rport2 n4 0 50
Fi1 0 ni1 Vam1 50
Gi1 0 ni1 1 0 1
Rt1 ni1 0 1
Hi2 nout 0 Vam2 25
Rload nout 0 1k
.ends
"""
    mods, ledger = import_spice_with_ledger(netlist, top_name="IND_MODEL", pdk_profile="ihp_sg13g2")
    cov = ledger.coverage_report()
    assert cov["complete"] is True
    assert cov["counts"]["unresolved"] == 0
    assert "vctrl=Vam1" in mods["IND_MODEL"]["devices"]["Fi1"]
    assert "vctrl=Vam2" in mods["IND_MODEL"]["devices"]["Hi2"]

    design, emitted = _roundtrip_svs(netlist, "IND_MODEL", tmp_path)
    assert len(design.root.devices) == 9
    assert "Fi1 0 ni1 Vam1 50" in emitted
    assert "Hi2 nout 0 Vam2 25" in emitted
    assert "V_SENSE_" not in emitted


def test_g2_cccs_four_pin_compat_and_malformed_two_pin_rejected() -> None:
    """Legacy 4-pin cccs still parses & emits V_SENSE, while 2-pin cccs without vctrl= fails."""
    good_4pin = {
        "$schema": "cktir/v0.1",
        "module": "CC4",
        "kind": "module",
        "ports": {"INP": "in signal", "INN": "in signal", "OUTP": "out signal", "OUTN": "out signal"},
        "devices": {"F1": "cccs (OUTP OUTN INP INN) 10"},
    }
    d_ok = parse_design_dict(good_4pin, resolve_imports=False)
    assert d_ok.ok and d_ok.root is not None
    emitted = emit_netlist(d_ok, backend="spice")
    assert "V_SENSE_F1 INP INN DC 0" in emitted

    bad_2pin = {
        "$schema": "cktir/v0.1",
        "module": "CC_BAD",
        "kind": "module",
        "ports": {"OUTP": "out signal", "OUTN": "out signal"},
        "devices": {"F1": "cccs (OUTP OUTN) 10"},
    }
    d_bad = parse_design_dict(bad_2pin, resolve_imports=False)
    assert not d_bad.ok
    assert any(diag.code == "PIN_COUNT_MISMATCH" for diag in d_bad.diagnostics)


def test_g3_sg13g2_multi_terminal_rf_passives_preserve_model_and_pins(tmp_path: Path) -> None:
    """3-pin rfcmim, 4-pin sg13_hv_svaricap, and 2-pin ntap1/ptap1 preserve exact models & pins."""
    netlist = """
.subckt RF_TANK VDD VCTRL OUTP OUTN GND SUB!
CC1 OUTN OUTP SUB! rfcmim w=21.9e-6 l=21.9e-6 wfeed=10.0e-6
CC2 OUTP VCTRL OUTN SUB! sg13_hv_svaricap w=9.74u l=0.8u Nx=7
XC3 OUTP VCTRL OUTN SUB! sg13_hv_svaricap w=9.74u l=0.8u Nx=7
RR1 VDD NW ntap1 A=9.294e-12 P=6.196e-05
RR2 GND SUB! ptap1 A=8.232e-12 P=5.488e-05
.ends
"""
    mods, ledger = import_spice_with_ledger(netlist, top_name="RF_TANK", pdk_profile="ihp_sg13g2")
    assert ledger.coverage_report()["complete"] is True
    devs = mods["RF_TANK"]["devices"]
    assert devs["CC1"].startswith("cap (OUTN OUTP SUB=SUB!) md=rfcmim")
    assert devs["CC2"].startswith("cap (OUTP OUTN CTRL=VCTRL SUB=SUB!) md=sg13_hv_svaricap")
    assert devs["XC3"].startswith("cap (OUTP OUTN CTRL=VCTRL SUB=SUB!) md=sg13_hv_svaricap")
    assert devs["RR1"].startswith("res (VDD NW) md=ntap1")
    assert devs["RR2"].startswith("res (GND SUB!) md=ptap1")

    _design, emitted = _roundtrip_svs(netlist, "RF_TANK", tmp_path)
    assert "CC1 OUTN OUTP SUB! rfcmim" in emitted
    assert "CC2 OUTP VCTRL OUTN SUB! sg13_hv_svaricap" in emitted
    assert "XC3 OUTP VCTRL OUTN SUB! sg13_hv_svaricap" in emitted
