"""Tests for Slice S3: Level-0 multi-file SPICE triage (.include sandbox/cycles + port causality)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from cktir.cli import main as cli_main
from cktir.import_spice import import_spice_file, import_spice_with_ledger
from cktir.parser import load_design


@pytest.mark.unit
def test_multifile_include_resolves_exact_subckt_ports_without_synthetic_pins(tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "leaf.spice").write_text(
        ".subckt LEAF_INV IN OUT VDD VSS\n"
        "MP OUT IN VDD VDD pmos w=2u l=180n\n"
        "MN OUT IN VSS VSS nmos w=1u l=180n\n"
        ".ends LEAF_INV\n"
        ".end\n",
        encoding="utf-8",
    )
    top_sp = tmp_path / "top.spice"
    top_sp.write_text(
        '.include "sub/leaf.spice"\n'
        ".subckt TOP_BUF A Y VDD VSS\n"
        "X1 A MID VDD VSS LEAF_INV\n"
        "X2 MID Y VDD VSS LEAF_INV\n"
        ".ends TOP_BUF\n"
        ".end\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    written = import_spice_file(top_sp, out_dir)
    assert len(written) == 2

    top_doc = json.loads((out_dir / "top_buf.ckt.json").read_text(encoding="utf-8"))
    assert "P1=" not in json.dumps(top_doc["instances"])
    assert "IN=A" in top_doc["instances"]["X1"]
    assert "OUT=MID" in top_doc["instances"]["X1"]
    assert top_doc["ports"]["A"] == "in signal"
    assert top_doc["ports"]["Y"] == "out signal"
    assert top_doc["ports"]["VDD"] == "inout power"
    assert top_doc["ports"]["VSS"] == "inout power"

    design = load_design(out_dir / "top_buf.ckt.json")
    assert design.ok, [d.to_dict() for d in design.diagnostics]


@pytest.mark.unit
def test_include_sandbox_rejects_parent_escape_and_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside.spice"
    outside.write_text(".subckt SECRET A B\nR1 A B 1k\n.ends SECRET\n", encoding="utf-8")

    proj = tmp_path / "proj"
    proj.mkdir()

    # 1. Parent traversal ../escape
    top_rel = proj / "top_rel.spice"
    top_rel.write_text('.include "../outside.spice"\nR1 A B 1k\n.end\n', encoding="utf-8")
    _mods, ledger_rel = import_spice_with_ledger(
        top_rel.read_text(encoding="utf-8"),
        top_name="TOP_REL",
        source_path=top_rel,
        resolve_includes=True,
    )
    assert ledger_rel.coverage_report()["complete"] is False
    assert any(w["code"] == "SPICE_INCLUDE_SANDBOX_VIOLATION" for w in ledger_rel.warnings)
    assert any("--sandbox-root" in w["message"] for w in ledger_rel.warnings)

    out_rel = tmp_path / "out_rel"
    with pytest.raises(ValueError, match="SPICE_INCLUDE_SANDBOX_VIOLATION"):
        import_spice_file(top_rel, out_rel)
    assert not out_rel.exists()

    # 2. Explicitly passing sandbox_root=tmp_path allows ../outside.spice
    out_ok = tmp_path / "out_ok"
    written_ok = import_spice_file(top_rel, out_ok, sandbox_root=tmp_path)
    assert any(p.name == "secret.ckt.json" for p in written_ok)

    # 3. Symlink escape inside proj pointing to outside.spice
    link = proj / "sneaky.spice"
    os.symlink(outside, link)
    top_sym = proj / "top_sym.spice"
    top_sym.write_text('.include "sneaky.spice"\nR1 A B 1k\n.end\n', encoding="utf-8")
    _mods_s, ledger_sym = import_spice_with_ledger(
        top_sym.read_text(encoding="utf-8"),
        top_name="TOP_SYM",
        source_path=top_sym,
        resolve_includes=True,
    )
    assert ledger_sym.coverage_report()["complete"] is False
    assert any(w["code"] == "SPICE_INCLUDE_SANDBOX_VIOLATION" for w in ledger_sym.warnings)


@pytest.mark.unit
def test_include_cycle_detected_and_pdk_lib_preserved(tmp_path: Path) -> None:
    a_sp = tmp_path / "a.spice"
    b_sp = tmp_path / "b.spice"
    a_sp.write_text('.include "b.spice"\nR1 IN OUT 1k\n.end\n', encoding="utf-8")
    b_sp.write_text('.include "a.spice"\n.end\n', encoding="utf-8")

    _mods, ledger = import_spice_with_ledger(
        a_sp.read_text(encoding="utf-8"),
        top_name="CYCLE_TOP",
        source_path=a_sp,
        resolve_includes=True,
    )
    assert ledger.coverage_report()["complete"] is False
    assert any(w["code"] == "SPICE_INCLUDE_CYCLE" for w in ledger.warnings)

    pdk_sp = tmp_path / "pdk_top.spice"
    pdk_sp.write_text(
        '.lib "/usr/local/share/pdk/sky130A/libs.tech/ngspice/sky130.lib.spice" tt\n'
        ".subckt CELL IN OUT VDD VSS\n"
        "MN OUT IN VSS VSS nmos w=1u l=180n\n"
        ".ends CELL\n.end\n",
        encoding="utf-8",
    )
    _m2, ledger2 = import_spice_with_ledger(
        pdk_sp.read_text(encoding="utf-8"),
        top_name="PDK_TOP",
        pdk_profile="sky130",
        source_path=pdk_sp,
        resolve_includes=True,
    )
    rep = ledger2.coverage_report()
    assert rep["complete"] is True
    assert rep["counts"]["pdk_lib_ref"] == 1


@pytest.mark.unit
def test_conservative_port_causality_ota_tgate_tcoil_and_xschem_override() -> None:
    spice = """
.subckt OTA_5T INP INN VBN OUT VDD VSS
M5 TAIL VBN VSS VSS nmos w=4u l=360n
M1 N1 INP TAIL VSS nmos w=2u l=180n
M2 OUT INN TAIL VSS nmos w=2u l=180n
M3 N1 N1 VDD VDD pmos w=4u l=360n
M4 OUT N1 VDD VDD pmos w=4u l=360n
.ends OTA_5T

.subckt TGATE A B CLK CLKB VDD VSS
MN A CLK B VSS nmos w=1u l=180n
MP A CLKB B VDD pmos w=2u l=180n
.ends TGATE

.subckt TCOIL IN OUT TERM VSS
L1 IN CT 1n
L2 CT OUT 1n
CB IN OUT 50f
R1 CT TERM 50
.ends TCOIL
.end
"""
    mods, ledger = import_spice_with_ledger(spice)
    assert ledger.coverage_report()["complete"] is True

    ota_ports = mods["OTA_5T"]["ports"]
    assert ota_ports["INP"] == "in signal"
    assert ota_ports["INN"] == "in signal"
    assert ota_ports["VBN"] == "in bias"
    assert ota_ports["OUT"] == "out signal"
    assert ota_ports["VDD"] == "inout power"
    assert ota_ports["VSS"] == "inout power"

    tg_ports = mods["TGATE"]["ports"]
    assert tg_ports["A"] == "inout signal"
    assert tg_ports["B"] == "inout signal"
    assert tg_ports["CLK"] == "in clock"
    assert tg_ports["CLKB"] == "in clock"
    assert tg_ports["VDD"] == "inout power"
    assert tg_ports["VSS"] == "inout power"

    tc_ports = mods["TCOIL"]["ports"]
    assert tc_ports["IN"] == "inout signal"
    assert tc_ports["OUT"] == "inout signal"
    assert tc_ports["TERM"] == "inout signal"
    assert tc_ports["VSS"] == "inout power"

    # Explicit Xschem *.opin / *.ipin overrides always win
    xschem_spice = """
*.opin A
*.ipin B
.subckt XSCHEM_TG A B CLK CLKB VDD VSS
MN A CLK B VSS nmos w=1u l=180n
MP A CLKB B VDD pmos w=2u l=180n
.ends XSCHEM_TG
.end
"""
    xmods, _ = import_spice_with_ledger(xschem_spice)
    assert xmods["XSCHEM_TG"]["ports"]["A"] == "out signal"
    assert xmods["XSCHEM_TG"]["ports"]["B"] == "in signal"


@pytest.mark.unit
def test_cli_import_spice_sandbox_root_flag(tmp_path: Path) -> None:
    blocks = tmp_path / "blocks"
    top_dir = tmp_path / "top"
    blocks.mkdir()
    top_dir.mkdir()
    (blocks / "unit.spice").write_text(
        ".subckt UNIT IN OUT VDD VSS\nMN OUT IN VSS VSS nmos w=1u l=180n\n.ends UNIT\n",
        encoding="utf-8",
    )
    top_sp = top_dir / "sys.spice"
    top_sp.write_text(
        '.include "../blocks/unit.spice"\n'
        ".subckt SYS A Y VDD VSS\nX1 A Y VDD VSS UNIT\n.ends SYS\n.end\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "cli_out"
    rc = cli_main(["import-spice", str(top_sp), "-o", str(out_dir), "--sandbox-root", str(tmp_path)])
    assert rc == 0
    sys_doc = json.loads((out_dir / "sys.ckt.json").read_text(encoding="utf-8"))
    assert "IN=A" in sys_doc["instances"]["X1"]
