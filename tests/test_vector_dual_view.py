"""S1 tests: comma-vector token expansion and dual-view PortBus/DeviceArray/InstanceArray metadata."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cktir import (
    DeviceArray,
    InstanceArray,
    PortBus,
    build_design_index,
    check_svs,
    emit_netlist,
    load_design,
    parse_design_dict,
)
from cktir.parser import _expand_vector_token

REPO_ROOT = Path(__file__).resolve().parents[1]
SAR_DIR = REPO_ROOT / "benchmarks" / "sar_adc"


@pytest.mark.unit
def test_expand_vector_token_ranges_commas_and_brace_safety() -> None:
    assert _expand_vector_token("B_P<0:3>") == ["B_P0", "B_P1", "B_P2", "B_P3"]
    assert _expand_vector_token("Q<3:0>") == ["Q3", "Q2", "Q1", "Q0"]
    assert _expand_vector_token("<16f,32f,64f,128f>") == ["16f", "32f", "64f", "128f"]
    assert _expand_vector_token("NET_<A,B,C>_IN") == ["NET_A_IN", "NET_B_IN", "NET_C_IN"]
    # Single item, empty item, or brace expressions must NOT expand
    assert _expand_vector_token("<onlyone>") is None
    assert _expand_vector_token("<a,,b>") is None
    assert _expand_vector_token("{a<1,2>}") is None
    assert _expand_vector_token("{W*2}") is None


@pytest.mark.unit
def test_device_array_weight_modes_and_width_mismatch() -> None:
    doc = {
        "$schema": "cktir/v0.2",
        "module": "WEIGHT_MODES",
        "ports": {"IN<0:3>": "in", "OUT": "out", "VSS": "inout power"},
        "devices": {
            "C_UNI<0:3>": "cap (OUT IN<0:3>) 10f",
            "C_BIN_ASC<0:3>": "cap (OUT IN<0:3>) <16f,32f,64f,128f>",
            "C_BIN_DESC<3:0>": "cap (OUT IN<3:0>) <128f,64f,32f,16f>",
            "C_HET<0:3>": "cap (OUT IN<0:3>) <10f,25f,40f,90f>",
            "M_BIN<0:3>": "nmos (OUT IN<0:3> VSS B=VSS) w=1u l=180n m=<1,2,4,8>",
        },
    }
    design = parse_design_dict(doc)
    assert design.ok, [d.to_dict() for d in design.diagnostics]
    mod = design.root
    assert len(mod.port_buses) == 1
    assert mod.port_buses[0] == PortBus("IN<0:3>", ("IN0", "IN1", "IN2", "IN3"), "in", "signal")

    arr_by_ref = {a.raw_ref: a for a in mod.device_arrays}
    assert isinstance(arr_by_ref["C_UNI<0:3>"], DeviceArray)
    assert arr_by_ref["C_UNI<0:3>"].weight_mode == "uniform"
    assert arr_by_ref["C_UNI<0:3>"].weights == ()
    assert arr_by_ref["C_BIN_ASC<0:3>"].weight_mode == "binary_weighted"
    assert arr_by_ref["C_BIN_ASC<0:3>"].weights == ("16f", "32f", "64f", "128f")
    assert arr_by_ref["C_BIN_DESC<3:0>"].weight_mode == "binary_weighted"
    assert arr_by_ref["C_HET<0:3>"].weight_mode == "heterogeneous"
    assert arr_by_ref["M_BIN<0:3>"].weight_mode == "binary_weighted"
    assert arr_by_ref["M_BIN<0:3>"].weights == ("1", "2", "4", "8")
    assert arr_by_ref["C_BIN_ASC<0:3>"].pin_bindings == {"P": "OUT", "N": "IN<0:3>"}

    bad_doc = {
        "$schema": "cktir/v0.2",
        "module": "BAD_WIDTH",
        "ports": {"IN<0:3>": "in", "OUT": "out"},
        "devices": {"C<0:3>": "cap (OUT IN<0:3>) <16f,32f>"},
    }
    bad = parse_design_dict(bad_doc)
    assert not bad.ok
    assert any(d.code == "BUS_WIDTH_MISMATCH" for d in bad.diagnostics)


@pytest.mark.unit
def test_cdac_array_8b_folded_dual_view_merkle_spice_svs_parity() -> None:
    orig = load_design(SAR_DIR / "cdac_array_8b.ckt.json")
    assert orig.ok

    folded_doc = {
        "$schema": "cktir/v0.2",
        "module": "CDAC_ARRAY_8B",
        "desc": orig.root.desc,
        "ports": {"TOP_P": "inout", "TOP_N": "inout", "B_P<0:7>": "in", "B_N<0:7>": "in", "VCM": "inout"},
        "devices": {
            "C_P<0:7>": "cap (TOP_P B_P<0:7>) <16f,32f,64f,128f,256f,512f,1024f,2048f>",
            "C_N<0:7>": "cap (TOP_N B_N<0:7>) <16f,32f,64f,128f,256f,512f,1024f,2048f>",
            "C_DUMMY_P": "cap (TOP_P VCM) 16f",
            "C_DUMMY_N": "cap (TOP_N VCM) 16f",
        },
        "constraints": orig.root.constraints,
    }
    folded = parse_design_dict(folded_doc)
    assert folded.ok, [d.to_dict() for d in folded.diagnostics]

    assert list(folded.root.devices.keys()) == list(orig.root.devices.keys())
    assert len(folded.root.device_arrays) == 2
    assert {a.raw_ref for a in folded.root.device_arrays} == {"C_P<0:7>", "C_N<0:7>"}
    assert all(a.weight_mode == "binary_weighted" for a in folded.root.device_arrays)

    orig_idx = {m.name: m.merkle_hash for m in build_design_index(orig)}["CDAC_ARRAY_8B"]
    fold_idx = {m.name: m.merkle_hash for m in build_design_index(folded)}["CDAC_ARRAY_8B"]
    assert fold_idx == orig_idx
    assert emit_netlist(folded, backend="spice") == emit_netlist(orig, backend="spice")
    assert check_svs(orig, folded).equivalent is True


@pytest.mark.unit
def test_sar_logic_8b_folded_dual_view_merkle_spice_svs_parity(tmp_path: Path) -> None:
    orig = load_design(SAR_DIR / "sar_logic_8b.ckt.json")
    assert orig.ok

    folded_doc = {
        "$schema": "cktir/v0.2",
        "module": "SAR_LOGIC_8B",
        "desc": orig.root.desc,
        "imports": {
            "SAR_SEQ_STAGE": str((SAR_DIR / "sar_seq_stage.ckt.json").resolve()),
            "SAR_BIT_SLICE": str((SAR_DIR / "sar_bit_slice.ckt.json").resolve()),
            "SAR_DAC_DRIVER": str((SAR_DIR / "sar_dac_driver.ckt.json").resolve()),
        },
        "ports": {
            "CLK_COMP": "in", "DONE": "in", "RST": "in", "COMP_P": "in", "COMP_N": "in",
            "VREFP": "inout", "VREFN": "inout",
            "D<0:7>": "out", "B_P<0:7>": "out", "B_N<0:7>": "out", "EOC": "out", "VDD": "inout", "VSS": "inout",
        },
        "instances": {
            "XSEQ<7:0>": "SAR_SEQ_STAGE (D_IN=<VDD,Q7,Q6,Q5,Q4,Q3,Q2,Q1> CLK=CLK_COMP RST=RST DONE=DONE Q_OUT=<Q7,Q6,Q5,Q4,Q3,Q2,Q1,EOC> CLK_BIT=CLK_B<7:0> VDD=VDD VSS=VSS)",
            "XBIT<7:0>": "SAR_BIT_SLICE (CLK_BIT=CLK_B<7:0> COMP_P=COMP_P COMP_N=COMP_N RST=RST DOUT=D<7:0> CTRL_P=CP<7:0> CTRL_N=CN<7:0> VDD=VDD VSS=VSS)",
            "XDRVP<7:0>": "SAR_DAC_DRIVER (CTRL=CP<7:0> VREFP=VREFP VREFN=VREFN BOT=B_P<7:0>)",
            "XDRVN<7:0>": "SAR_DAC_DRIVER (CTRL=CN<7:0> VREFP=VREFP VREFN=VREFN BOT=B_N<7:0>)",
        },
    }
    folded_path = tmp_path / "sar_logic_8b_folded.ckt.json"
    folded_path.write_text(json.dumps(folded_doc, indent=2), encoding="utf-8")
    folded = load_design(folded_path)
    assert folded.ok, [d.to_dict() for d in folded.diagnostics]

    assert list(folded.root.instances.keys()) == list(orig.root.instances.keys())
    assert len(folded.root.instance_arrays) == 4
    assert all(isinstance(a, InstanceArray) for a in folded.root.instance_arrays)
    assert {a.raw_name for a in folded.root.instance_arrays} == {"XSEQ<7:0>", "XBIT<7:0>", "XDRVP<7:0>", "XDRVN<7:0>"}

    orig_idx = {m.name: m.merkle_hash for m in build_design_index(orig)}["SAR_LOGIC_8B"]
    fold_idx = {m.name: m.merkle_hash for m in build_design_index(folded)}["SAR_LOGIC_8B"]
    assert fold_idx == orig_idx
    assert emit_netlist(folded, backend="spice") == emit_netlist(orig, backend="spice")
    assert check_svs(orig, folded).equivalent is True
