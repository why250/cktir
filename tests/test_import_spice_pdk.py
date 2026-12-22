"""PR-E1 tests: Open-PDK SPICE dialect & X-prefixed primitive import hardening."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from cktir.backend import emit_netlist
from cktir.import_spice import import_spice_with_ledger
from cktir.motifs import detect_motifs
from cktir.parser import parse_design_dict
from cktir.schematic import compile_schematic
from cktir.svs import check_svs

SKY130_OTA_SPICE = """** sch_path: /work/sky130_ota.sch
.lib /usr/local/share/pdk/sky130A/libs.tech/ngspice/sky130.lib.spice tt
.subckt SKY130_OTA VINP VINN VOUT IBIAS VDD VSS
*.ipin VINP
*.ipin VINN
*.opin VOUT
*.ipin IBIAS
*.iopin VDD
*.iopin VSS
XM1 n_d1 VINP n_tail VSS sky130_fd_pr__nfet_01v8 L = 0.5 W = 4 nf=2 mult=1 $ diff pair left
XM2 VOUT VINN n_tail VSS sky130_fd_pr__nfet_01v8 L = 0.5 W = 4 nf=2 mult=1 ; diff pair right
XM3 n_d1 n_d1 VDD VDD sky130_fd_pr__pfet_01v8 L=0.5 W=6 nf=2 mult=1
XM4 VOUT n_d1 VDD VDD sky130_fd_pr__pfet_01v8 L=0.5 W=6 nf=2 mult=1
XM5 n_tail IBIAS VSS VSS sky130_fd_pr__nfet_01v8 L=1.0 W=4 nf=2 mult=1
XM6 IBIAS IBIAS VSS VSS sky130_fd_pr__nfet_01v8 L=1.0 W=4 nf=2 mult=1
XR1 VOUT n_rc VSS sky130_fd_pr__res_high_po_0p35 L=10 mult=1
XC1 n_rc VSS sky130_fd_pr__cap_mim_m3_1 W=10 L=10 MF=1
XQ1 VSS IBIAS VDD sky130_fd_pr__pnp_05v5_W3p40L3p40
XD1 VSS VINP sky130_fd_pr__diode_pw2nd_05v5 area=1e11
.ends SKY130_OTA
.end
"""


def test_sky130_x_primitives_polarity_motifs_svs_and_schematic() -> None:
    mods, ledger = import_spice_with_ledger(SKY130_OTA_SPICE, top_name="TOP", pdk_profile="auto")
    cov = ledger.coverage_report()
    assert cov["complete"] is True
    assert cov["counts"]["pdk_lib_ref"] == 1
    assert cov["counts"]["refused"] == 0
    assert cov["counts"]["unresolved"] == 0

    ota = mods["SKY130_OTA"]
    # Xschem *.ipin / *.opin / *.iopin port direction hints applied
    assert ota["ports"]["VINP"] == "in signal"
    assert ota["ports"]["VOUT"] == "out signal"
    assert ota["ports"]["VDD"] == "inout power"

    devs = ota["devices"]
    assert "instances" not in ota
    assert devs["XM1"].startswith("nmos (n_d1 VINP n_tail B=VSS)")
    assert "md=sky130_fd_pr__nfet_01v8" in devs["XM1"]
    assert devs["XM3"].startswith("pmos (n_d1 n_d1 VDD B=VDD)")
    assert devs["XR1"].startswith("res (VOUT n_rc SUB=VSS)")
    assert "md=sky130_fd_pr__res_high_po_0p35" in devs["XR1"]
    assert devs["XC1"].startswith("cap (n_rc VSS)")
    assert devs["XQ1"].startswith("pnp (VSS IBIAS VDD)")
    assert devs["XD1"].startswith("diode (VSS VINP)")

    design = parse_design_dict(ota, resolve_imports=False)
    assert design.ok, [d.to_dict() for d in design.diagnostics]

    motif_kinds = {m.kind for m in detect_motifs(design.root)}
    assert "diff_pair" in motif_kinds
    assert "current_mirror" in motif_kinds

    # Roundtrip emit -> re-import -> 1-WL SVS equivalence (including 3-term PDK resistor)
    emitted_spice = emit_netlist(design, backend="spice")
    re_mods, re_ledger = import_spice_with_ledger(emitted_spice, top_name="RE_TOP", pdk_profile="auto")
    assert re_ledger.coverage_report()["complete"] is True
    re_design = parse_design_dict(re_mods["SKY130_OTA"], resolve_imports=False)
    assert re_design.ok, [d.to_dict() for d in re_design.diagnostics]
    svs_res = check_svs(design, re_design)
    assert svs_res.equivalent, svs_res.mismatches

    # Schematic compiler hard gates (when plugin installed) & ALIGN constraints work on imported PDK OTA
    from cktir import list_schematic_compilers

    if list_schematic_compilers():
        cs = compile_schematic(design.root)
        assert cs.metrics.hard_gates_passed, cs.metrics
    try:
        from cktir import export_align_constraints
    except ImportError:
        export_align_constraints = None
    if export_align_constraints is not None:
        align = export_align_constraints(design)
        assert len(align) >= 1


def test_mos_polarity_bugfix_even_without_pdk_profile() -> None:
    spice = """* Ensure 'fd_pr' substring 'p' never flips nfet to pmos
M1 d g s b sky130_fd_pr__nfet_01v8 w=1u l=0.15u
M2 d g s b sky130_fd_pr__pfet_01v8 w=2u l=0.15u
.end
"""
    mods, _ledger = import_spice_with_ledger(spice, top_name="POL", pdk_profile="none")
    devs = mods["POL"]["devices"]
    assert devs["M1"].startswith("nmos ")
    assert devs["M2"].startswith("pmos ")


def test_gf180mcu_and_ihp_sg13g2_primitives() -> None:
    gf_spice = """* GF180MCU differential pair
.lib /opt/pdk/gf180mcuD/libs.tech/ngspice/sm141064.ngspice typical
.subckt GF_DP INP INN OUTP OUTN TAIL VDD VSS
XM1 OUTP INP TAIL VSS nfet_03v3 W=2u L=0.5u m=2
XM2 OUTN INN TAIL VSS nfet_03v3 W=2u L=0.5u m=2
XM3 OUTP OUTP VDD VDD pfet_03v3 W=4u L=0.5u m=2
XR1 OUTP OUTN VSS ppolyf_u r_width=1u r_length=10u
XC1 OUTP VSS cap_mim_2f0fF c_width=5u c_length=5u
XQ1 VSS TAIL VDD pnp_10p00x10p00
.ends GF_DP
.end
"""
    gf_mods, gf_ledger = import_spice_with_ledger(gf_spice, pdk_profile="gf180mcu")
    assert gf_ledger.coverage_report()["complete"] is True
    gf_devs = gf_mods["GF_DP"]["devices"]
    assert gf_devs["XM1"].startswith("nmos ")
    assert gf_devs["XM3"].startswith("pmos ")
    assert gf_devs["XR1"].startswith("res ")
    assert gf_devs["XC1"].startswith("cap ")
    assert gf_devs["XQ1"].startswith("pnp ")

    ihp_spice = """* IHP SG13G2 PSP-model stage
.lib /opt/pdk/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.subckt IHP_STAGE INP INN OUT VDD VSS
XM1 OUT INP VSS VSS sg13_lv_nmos w=1u l=0.13u ng=2 m=1
XM2 OUT INN VDD VDD sg13_lv_pmos w=2u l=0.13u ng=2 m=1
XR1 OUT VDD VSS rhigh w=0.5u l=5u
XC1 OUT VSS cmim w=5u l=5u
XQ1 VDD INP VSS npn13g2 Nx=1
XD1 VSS INP dantenna
.ends IHP_STAGE
.end
"""
    ihp_mods, ihp_ledger = import_spice_with_ledger(ihp_spice, pdk_profile="ihp_sg13g2")
    assert ihp_ledger.coverage_report()["complete"] is True
    ihp_devs = ihp_mods["IHP_STAGE"]["devices"]
    assert ihp_devs["XM1"].startswith("nmos ")
    assert ihp_devs["XM2"].startswith("pmos ")
    assert ihp_devs["XR1"].startswith("res ")
    assert ihp_devs["XC1"].startswith("cap ")
    assert ihp_devs["XQ1"].startswith("npn ")
    assert ihp_devs["XD1"].startswith("diode ")


def test_local_subckt_precedence_and_sandbox_security() -> None:
    spice = """* Local subckt must beat PDK primitive table; path traversal still refused
.include /etc/passwd
.lib ../sky130A/sky130.lib.spice tt
.subckt sky130_fd_pr__nfet_01v8 D G S B
R1 D S 1k
.ends sky130_fd_pr__nfet_01v8
X1 n1 n2 n3 n4 sky130_fd_pr__nfet_01v8
.end
"""
    mods, ledger = import_spice_with_ledger(spice, top_name="PREC", pdk_profile="auto")
    cov = ledger.coverage_report()
    assert cov["complete"] is False
    assert cov["counts"]["refused"] == 2
    assert "X1" in mods["PREC"]["instances"]


def test_square_bracket_bus_and_pex_slash_nets() -> None:
    doc = {
        "$schema": "cktir/v0.2",
        "module": "BUS_TEST",
        "kind": "module",
        "ports": {"IBPS_1U[3]": "out signal", "VSS": "inout power"},
        "devices": {
            "C[3:0]": "cap (IBPS_1U[3:0] VSS) 100f",
            "R_PEX": "res (x1/net_a IBPS_1U[3]) 50",
        },
    }
    design = parse_design_dict(doc, resolve_imports=False)
    assert design.ok, [d.to_dict() for d in design.diagnostics]
    assert set(design.root.devices.keys()) == {"C3", "C2", "C1", "C0", "R_PEX"}
    assert design.root.devices["C3"].pins["P"] == "IBPS_1U3"
    assert design.root.devices["R_PEX"].pins["P"] == "x1/net_a"


def test_cli_import_spice_pdk_flag(tmp_path: Path) -> None:
    sp = tmp_path / "ota.spice"
    sp.write_text(SKY130_OTA_SPICE, encoding="utf-8")
    out_dir = tmp_path / "out"
    res = subprocess.run(
        [sys.executable, "-m", "cktir.cli", "import-spice", str(sp), "-o", str(out_dir), "--pdk", "sky130"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert (out_dir / "sky130_ota.ckt.json").is_file()


def test_invalid_pdk_profile_raises() -> None:
    with pytest.raises(ValueError, match="Unknown pdk_profile"):
        import_spice_with_ledger("R1 a b 1k\n.end\n", pdk_profile="unknown_fab")


def test_sky130_mixed_signal_stdcell_blackbox_stubs_and_roundtrip(tmp_path: Path) -> None:
    from cktir.backend import emit_netlist
    from cktir.import_spice import import_spice_file
    from cktir.parser import load_design
    from cktir.svs import check_svs

    spice = """* SKY130 mixed-signal block with standard cells
.include /opt/pdk/share/pdk/sky130A/libs.ref/sky130_fd_sc_hd/spice/sky130_fd_sc_hd.spice
.subckt hybrid_bootstrap VDD VSS VIN CLK VOUT
x1 CLK VSS VSS VDD VDD clkb sky130_fd_sc_hd__inv_4
x2 clkb CLK VSS VSS VDD VDD en_n sky130_fd_sc_hd__nand2_1
XM1 VOUT en_n VIN VSS sky130_fd_pr__nfet_01v8 L=0.15 W=2 nf=1
.ends hybrid_bootstrap
.end
"""
    mods, ledger = import_spice_with_ledger(spice, top_name="TOP", pdk_profile="sky130")
    cov = ledger.coverage_report()
    assert cov["complete"] is True
    assert cov["counts"]["pdk_lib_ref"] == 1
    assert "sky130_fd_sc_hd__inv_4" in mods
    assert "sky130_fd_sc_hd__nand2_1" in mods
    assert mods["sky130_fd_sc_hd__inv_4"]["kind"] == "module"
    assert mods["sky130_fd_sc_hd__inv_4"]["hints"]["pdk_stdcell"] is True

    sp = tmp_path / "hybrid.spice"
    sp.write_text(spice, encoding="utf-8")
    out_dir = tmp_path / "out"
    import_spice_file(sp, out_dir, pdk_profile="sky130")
    design = load_design(out_dir / "hybrid_bootstrap.ckt.json")
    assert design.ok, [d.to_dict() for d in design.diagnostics]
    assert not any(d.code == "UNUSED_PORT" for d in design.diagnostics)

    emitted = emit_netlist(design, backend="spice")
    assert ".subckt sky130_fd_sc_hd__" not in emitted.lower()
    assert "sky130_fd_sc_hd__inv_4" in emitted

    re_sp = tmp_path / "rt.spice"
    re_sp.write_text(emitted, encoding="utf-8")
    re_dir = tmp_path / "rt"
    import_spice_file(re_sp, re_dir, pdk_profile="sky130")
    re_design = load_design(re_dir / "hybrid_bootstrap.ckt.json")
    assert re_design.ok, [d.to_dict() for d in re_design.diagnostics]
    assert check_svs(design, re_design).equivalent is True


def test_pdk_stdcell_arity_mismatch_warns_and_refuses_stub() -> None:
    spice = """.subckt bad_cell VDD VSS A Y
x1 A VSS VSS VDD VDD Y sky130_fd_sc_hd__inv_1
x2 A VSS VDD Y sky130_fd_sc_hd__inv_1
.ends bad_cell
.end
"""
    mods, ledger = import_spice_with_ledger(spice, top_name="TOP", pdk_profile="sky130")
    assert "sky130_fd_sc_hd__inv_1" not in mods
    assert any(w["code"] == "SPICE_STDCELL_ARITY_MISMATCH" for w in ledger.warnings)


def test_pdk_stdcell_stub_opt_out_preserves_legacy_behavior() -> None:
    spice = """.subckt opt_out VDD VSS A Y
x1 A VSS VSS VDD VDD Y sky130_fd_sc_hd__inv_1
.ends opt_out
.end
"""
    mods, _ledger = import_spice_with_ledger(
        spice, top_name="TOP", pdk_profile="sky130", emit_pdk_stdcell_stubs=False
    )
    assert "sky130_fd_sc_hd__inv_1" not in mods
