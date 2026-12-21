"""PR-2 (v5.6.0-b) tests: HDL-grade instance bus slices, instance arrays, and first-class blackbox modules."""
from __future__ import annotations

import json
from pathlib import Path

from cktir import (
    SpiceBackend,
    build_design_index,
    check_svs,
    load_design,
    parse_design_dict,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SAR_TOP = REPO_ROOT / "benchmarks" / "sar_adc" / "sar_adc_top.ckt.json"


def test_first_class_blackbox_module_erc_index_and_spice(tmp_path: Path) -> None:
    bb_path = tmp_path / "ext_pll.ckt.json"
    bb_path.write_text(
        json.dumps({
            "$schema": "cktir/v0.2",
            "module": "EXT_PLL_MACRO",
            "kind": "blackbox",
            "desc": "External Verilog-A / .lib PLL macro",
            "ports": {"REF": "in", "CLK_OUT": "out", "VDD": "inout", "VSS": "inout"},
        }),
        encoding="utf-8",
    )
    top_path = tmp_path / "top_sys.ckt.json"
    top_path.write_text(
        json.dumps({
            "$schema": "cktir/v0.2",
            "module": "TOP_SYS",
            "imports": {"EXT_PLL_MACRO": "./ext_pll.ckt.json"},
            "ports": {"REF": "in", "CLK": "out", "VDD": "inout", "VSS": "inout"},
            "instances": {"XPLL": "EXT_PLL_MACRO (REF=REF CLK_OUT=CLK VDD=VDD VSS=VSS)"},
        }),
        encoding="utf-8",
    )

    design = load_design(top_path)
    assert design.ok, design.diagnostics
    assert not any(d.code == "UNUSED_PORT" for d in design.diagnostics)

    idx = {e.name: e for e in build_design_index(design)}
    assert idx["EXT_PLL_MACRO"].kind == "blackbox"
    assert idx["EXT_PLL_MACRO"].motifs == ()

    spice = SpiceBackend().emit_netlist(design)
    assert "* External blackbox: EXT_PLL_MACRO" in spice
    assert ".subckt EXT_PLL_MACRO" not in spice
    assert "XPLL REF CLK VDD VSS EXT_PLL_MACRO" in spice

    # Non-empty blackbox must emit NONEMPTY_BLACKBOX error
    bad_bb = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "BAD_BB",
        "kind": "blackbox",
        "ports": {"A": "in", "B": "out"},
        "devices": {"R1": "res (A B) 1k"},
    })
    assert not bad_bb.ok
    assert any(d.code == "NONEMPTY_BLACKBOX" and d.severity == "error" for d in bad_bb.diagnostics)


def test_scalar_instance_bus_slice_bindings_broadcast_and_errors() -> None:
    design = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "TOP_SLICE",
        "ports": {"A<0:3>": "in", "Y<0:3>": "out", "VDD": "inout"},
        "instances": {
            "X1": "BUS_BLOCK (IN<0:3>=A<0:3> OUT<3:0>=Y<3:0> EN<0:1>=VDD)",
        },
    })
    # Missing import is expected in parse_design_dict without files, so check parsed pin_bindings directly
    inst = design.root.instances["X1"]
    assert inst.pin_bindings == {
        "IN0": "A0", "IN1": "A1", "IN2": "A2", "IN3": "A3",
        "OUT3": "Y3", "OUT2": "Y2", "OUT1": "Y1", "OUT0": "Y0",
        "EN0": "VDD", "EN1": "VDD",
    }

    # Width mismatch
    bad_w = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "BAD_W",
        "instances": {"X1": "M (P<0:3>=N<0:1>)"},
    })
    assert any(d.code == "BUS_WIDTH_MISMATCH" and d.severity == "error" for d in bad_w.diagnostics)

    # Duplicate expanded pin
    dup = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "DUP_PIN",
        "instances": {"X1": "M (P<0:1>=N<0:1> P1=N2)"},
    })
    assert any(d.code == "DUPLICATE_INSTANCE_PIN" and d.severity == "error" for d in dup.diagnostics)


def test_arrayed_instance_slicing_shared_bus_and_param_slice() -> None:
    # W=4, k=1 -> m=4 (sliced); k=2 -> m=8 (sliced); k=2 -> m=2 (shared); m=1 (broadcast)
    d = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "ARRAY_TOP",
        "instances": {
            "X<0:3>": "SLICE (IN=D<0:3> B<0:1>=CODE<0:7> VREF<0:1>=VREF<0:1> VDD=VDD) $ID=S<0:3> $L=180n",
        },
    })
    assert sorted(d.root.instances.keys()) == ["X0", "X1", "X2", "X3"]
    for i in range(4):
        inst = d.root.instances[f"X{i}"]
        assert inst.pin_bindings == {
            "IN": f"D{i}",
            "B0": f"CODE{2 * i}",
            "B1": f"CODE{2 * i + 1}",
            "VREF0": "VREF0",
            "VREF1": "VREF1",
            "VDD": "VDD",
        }
        assert inst.param_bindings == {"ID": f"S{i}", "L": "180n"}

    # Disambiguation when W == k == 2: m == k (2) binds shared bus, m == W*k (4) slices per instance
    d_wk = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "WK_TOP",
        "instances": {
            "U<0:1>": "CELL (SH<0:1>=BUS<0:1> SL<0:1>=WIDE<0:3>)",
        },
    })
    assert d_wk.root.instances["U0"].pin_bindings == {"SH0": "BUS0", "SH1": "BUS1", "SL0": "WIDE0", "SL1": "WIDE1"}
    assert d_wk.root.instances["U1"].pin_bindings == {"SH0": "BUS0", "SH1": "BUS1", "SL0": "WIDE2", "SL1": "WIDE3"}

    # Negative mismatch on arrayed instance
    bad_arr = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "BAD_ARR",
        "instances": {"X<0:3>": "SLICE (B<0:1>=CODE<0:5>)"},
    })
    assert any(d.code == "BUS_WIDTH_MISMATCH" and d.severity == "error" for d in bad_arr.diagnostics)


def test_sar_adc_top_bus_slice_upgrade_preserves_svs_and_spice_byte_parity() -> None:
    new_design = load_design(SAR_TOP)
    assert new_design.ok, new_design.diagnostics

    # Verify line length reduction on XCDAC and XLOGIC (>= 50% shorter than 340+ chars)
    raw_lines = SAR_TOP.read_text(encoding="utf-8").splitlines()
    xlogic_line = next(line for line in raw_lines if '"XLOGIC"' in line)
    xcdac_line = next(line for line in raw_lines if '"XCDAC"' in line)
    assert len(xlogic_line) <= 200
    assert len(xcdac_line) <= 120

    # Compare against explicit scalar-expanded form in the same directory for permanent parity verification
    doc = json.loads(SAR_TOP.read_text(encoding="utf-8"))
    bp = " ".join(f"B_P{i}=B_P{i}" for i in range(8))
    bn = " ".join(f"B_N{i}=B_N{i}" for i in range(8))
    dd = " ".join(f"D{i}=D{i}" for i in range(8))
    doc["instances"]["XCDAC"] = f"CDAC_ARRAY_8B (TOP_P=TOP_P TOP_N=TOP_N {bp} {bn} VCM=VCM)"
    doc["instances"]["XLOGIC"] = (
        f"SAR_LOGIC_8B (CLK_COMP=CLK_COMP DONE=RDY RST=CLK_S COMP_P=COMP_P COMP_N=COMP_N "
        f"VREFP=VREFP VREFN=VREFN {dd} {bp} {bn} EOC=EOC VDD=VDD VSS=VSS)"
    )
    cur = json.loads(SAR_TOP.read_text(encoding="utf-8"))["instances"]
    assert len(cur["XLOGIC"]) < 0.55 * len(doc["instances"]["XLOGIC"])
    assert len(cur["XCDAC"]) < 0.50 * len(doc["instances"]["XCDAC"])
    old_path = SAR_TOP.parent / "_tmp_scalar_sar_adc_top.ckt.json"
    try:
        old_path.write_text(json.dumps(doc), encoding="utf-8")
        old_design = load_design(old_path)
        assert old_design.ok
        assert check_svs(old_design, new_design).equivalent is True
        assert SpiceBackend().emit_netlist(old_design) == SpiceBackend().emit_netlist(new_design)
    finally:
        if old_path.exists():
            old_path.unlink()
