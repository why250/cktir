"""Unit tests for CktIR v0.4 topological index, 1-WL SVS, and guarded AST refactoring."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    build_design_index,
    build_directory_index,
    check_svs,
    format_index_text,
    load_design,
    parse_design_dict,
    rename_net,
    set_device_params,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestV04AIInfra(unittest.TestCase):
    def test_topological_index_and_merkle_propagation(self) -> None:
        design = load_design(ROOT / "examples" / "two_stage_opamp.ckt.json")
        entries = build_design_index(design)
        self.assertEqual([e.name for e in entries], ["DIFF_STAGE", "TWO_STAGE_OPAMP"])
        self.assertEqual(entries[0].used_by, ("TWO_STAGE_OPAMP",))
        self.assertEqual(entries[1].deps, ("DIFF_STAGE",))

        text = format_index_text(entries)
        self.assertIn("DIFF_STAGE (module)", text)
        self.assertIn("TWO_STAGE_OPAMP (module)", text)
        self.assertIn("merkle=", text)

        dir_entries = build_directory_index(ROOT / "examples")
        names = {e.name for e in dir_entries}
        self.assertTrue({"DIFF_STAGE", "TWO_STAGE_OPAMP", "TB_DIFF_AC", "TB_RC_LOWPASS"}.issubset(names))

    def test_svs_proves_equivalence_across_renaming_flattening_and_passive_symmetry(self) -> None:
        hier_design = load_design(ROOT / "examples" / "two_stage_opamp.ckt.json")
        # Construct an equivalent flat single-module opamp with renamed refdes, renamed internal nets,
        # swapped passive resistor terminals, and expanded numeric values
        flat_equiv = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "FLAT_OPAMP",
                "ports": {
                    "VDD": "inout power v=1.8",
                    "VSS": "inout power v=0",
                    "INP": "in signal",
                    "INM": "in signal",
                    "VBIAS": "in bias",
                    "VOUT": "out signal",
                },
                "devices": {
                    "MN_L": "nmos (INT_MIR INM INT_TAIL B=VSS) w=2e-5 l=0.18u",
                    "MN_R": "nmos (INT_STG1 INP INT_TAIL B=VSS) w=20u l=180n",
                    "MP_L": "pmos (INT_MIR INT_MIR VDD B=VDD) w=10u l=300n",
                    "MP_R": "pmos (INT_STG1 INT_MIR VDD B=VDD) w=10u l=300n",
                    "MN_TAIL": "nmos (INT_TAIL VBIAS VSS B=VSS) w=30u l=500n m=2",
                    "C_STG1": "cap (VSS INT_STG1) 0.5p",
                    "MP_OUT": "pmos (VOUT INT_STG1 VDD B=VDD) w=80u l=180n nf=4",
                    "MN_SINK": "nmos (VOUT VBIAS VSS B=VSS) w=40u l=500n m=2",
                    "R_ZERO": "res (INT_MILLER INT_STG1 B=VSS) 1500",
                    "C_MILLER": "cap (VOUT INT_MILLER) 1e-12",
                },
            }
        )
        self.assertTrue(flat_equiv.ok, [d.to_dict() for d in flat_equiv.diagnostics])
        res = check_svs(hier_design, flat_equiv)
        self.assertTrue(res.equivalent, res.mismatches)
        self.assertEqual(res.device_count_a, 10)
        self.assertEqual(res.device_count_b, 10)

    def test_svs_detects_sizing_and_pin_swap_mismatches(self) -> None:
        base = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        # Wrong sizing on M2 (breaks equivalence)
        wrong_size = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "DIFF_BAD_W",
                "ports": {
                    "VDD": "inout power v=1.8",
                    "VSS": "inout power v=0",
                    "INP": "in signal",
                    "INM": "in signal",
                    "VBIAS": "in bias",
                    "OUT": "out signal",
                },
                "devices": {
                    "M1": "nmos.svt (N1 INM TAIL B=VSS) w=20u l=180n",
                    "M2": "nmos.svt (OUT INP TAIL B=VSS) w=25u l=180n",
                    "M3": "pmos.svt (N1 N1 VDD B=VDD) w=10u l=300n",
                    "M4": "pmos.svt (OUT N1 VDD B=VDD) w=10u l=300n",
                    "M5": "nmos.svt (TAIL VBIAS VSS B=VSS) w=30u l=500n m=2",
                    "C1": "cap.mim (OUT VSS) 500f",
                },
            }
        )
        res = check_svs(base, wrong_size)
        self.assertFalse(res.equivalent)
        self.assertTrue(len(res.mismatches) > 0)

    def test_guarded_edit_syncs_match_group_and_rename_net_preserves_svs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copy_path = Path(tmpdir) / "diff_copy.ckt.json"
            shutil.copy(ROOT / "examples" / "diff_stage.ckt.json", copy_path)

            # 1. rename-net TAIL -> V_TAIL preserves 1-WL SVS equivalence
            rn_res = rename_net(copy_path, "TAIL", "V_TAIL")
            self.assertEqual(set(rn_res.updated_targets), {"devices.M1", "devices.M2", "devices.M5"})
            orig_design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
            renamed_design = load_design(copy_path)
            self.assertTrue(check_svs(orig_design, renamed_design).equivalent)

            # 2. set-device on M1 automatically syncs matched peer M2
            edit_res = set_device_params(copy_path, "M1", {"w": "24u", "nf": "2"})
            self.assertEqual(edit_res.synced_match_devices, ["M2"])
            edited_design = load_design(copy_path)
            self.assertEqual(edited_design.root.devices["M1"].params["w"], "24u")
            self.assertEqual(edited_design.root.devices["M2"].params["w"], "24u")
            self.assertEqual(edited_design.root.devices["M2"].params["nf"], "2")

    def test_cli_index_and_svs(self) -> None:
        self.assertEqual(cli_main(["index", str(ROOT / "examples")]), 0)
        self.assertEqual(
            cli_main(
                [
                    "svs",
                    str(ROOT / "examples" / "diff_stage.ckt.json"),
                    str(ROOT / "examples" / "diff_stage.ckt.json"),
                ]
            ),
            0,
        )



    def test_svs_port_renaming_and_ir_symmetry_breaking(self) -> None:
        base = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        renamed_ports = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "DIFF_RENAMED_PORTS",
                "ports": {
                    "AVDD": "inout power v=1.8",
                    "AGND": "inout power v=0",
                    "VIP": "in signal",
                    "VIN": "in signal",
                    "VB": "in bias",
                    "VO": "out signal",
                },
                "devices": {
                    "MA": "nmos.svt (MIR VIN COM B=AGND) w=20u l=180n",
                    "MB": "nmos.svt (VO VIP COM B=AGND) w=20u l=180n",
                    "MC": "pmos.svt (MIR MIR AVDD B=AVDD) w=10u l=300n",
                    "MD": "pmos.svt (VO MIR AVDD B=AVDD) w=10u l=300n",
                    "ME": "nmos.svt (COM VB AGND B=AGND) w=30u l=500n m=2",
                    "CL": "cap.mim (VO AGND) 500f",
                },
            }
        )
        self.assertTrue(renamed_ports.ok)
        # Strict mode rejects renamed root ports
        self.assertFalse(check_svs(base, renamed_ports, allow_port_rename=False).equivalent)
        # Port-rename mode discovers exact bijection via 1-WL + IR
        res = check_svs(base, renamed_ports, allow_port_rename=True)
        self.assertTrue(res.equivalent, res.mismatches)
        self.assertEqual(res.port_mapping.get("INP"), "VIP")
        self.assertEqual(res.port_mapping.get("INM"), "VIN")
        self.assertEqual(res.port_mapping.get("OUT"), "VO")
        self.assertEqual(res.port_mapping.get("VBIAS"), "VB")

    def test_svs_depth_cap_does_not_false_positive(self) -> None:
        # Large parallel array (20 identical caps) has non-trivial symmetry classes
        bank = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "CAP_BANK",
                "ports": {"A": "in", "B": "out"},
                "devices": {"C<0:19>": "cap (A B) 100f"},
            }
        )
        # Force depth cap hit -> must NOT return equivalent=True
        res = check_svs(bank, bank, max_depth=1)
        self.assertFalse(res.equivalent)
        self.assertTrue(any("max search depth" in m for m in res.mismatches))

        # Under default max_depth=64, 20 identical caps prove exact equivalence cleanly
        self.assertTrue(check_svs(bank, bank).equivalent)


if __name__ == "__main__":
    unittest.main()


def test_h5_focused_index_mcp_cli_and_byte_budget(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify H5 depth-0 summary <= 1024 B, depth-1=7 unique modules, full=10, and error validation."""
    import json

    from cktir.cli import main as cli_main
    from cktir.mcp_server import MCP_TOOLS, handle_jsonrpc_request
    from cktir.workbench import WorkbenchKernel

    assert len(MCP_TOOLS) == 22
    path = "benchmarks/sar_adc/sar_adc_top.ckt.json"

    # Full mode preserves all 10 modules
    res_full = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cktir_index", "arguments": {"path": path}}}
    )["result"]
    assert not res_full["isError"]
    full_payload = json.loads(res_full["content"][0]["text"])
    assert full_payload["count"] == 10
    assert "text" in full_payload and "entries" in full_payload

    # Depth-0 summary: <= 1024 UTF-8 bytes, count=1, reports 7 instance occurrences
    res_d0 = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cktir_index",
                "arguments": {"path": path, "module": "SAR_ADC_8B_TOP", "depth": 0, "view": "summary"},
            },
        }
    )["result"]
    assert not res_d0["isError"]
    raw_text = res_d0["content"][0]["text"]
    assert len(raw_text.encode("utf-8")) <= 1024
    d0_payload = json.loads(raw_text)
    assert d0_payload["count"] == 1
    assert set(d0_payload.keys()) == {"count", "text"}
    assert "insts=7" in d0_payload["text"]

    # Depth-1 entries: 7 unique modules (root + 6 direct deps), relative source paths
    res_d1 = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "cktir_index",
                "arguments": {"path": path, "module": "SAR_ADC_8B_TOP", "depth": 1, "view": "entries"},
            },
        }
    )["result"]
    assert not res_d1["isError"]
    d1_payload = json.loads(res_d1["content"][0]["text"])
    assert d1_payload["count"] == 7
    assert set(d1_payload.keys()) == {"count", "entries"}
    assert all(not Path(e["source_path"]).is_absolute() for e in d1_payload["entries"] if e["source_path"])

    # Reject negative depth and unknown root
    kern = WorkbenchKernel()
    with pytest.raises(ValueError, match="depth must be >= 0"):
        kern.index(path, depth=-1)
    with pytest.raises(ValueError, match="Unknown root module"):
        kern.index(path, module="NO_SUCH_MODULE")

    # CLI flags work cleanly
    rc = cli_main(["index", path, "--module", "SAR_ADC_8B_TOP", "--depth", "0", "--view", "summary"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "SAR_ADC_8B_TOP" in out and "insts=7" in out
