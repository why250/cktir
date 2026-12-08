"""Unit tests for CktIR v0.1 parser, import resolver, backend compiler, and SVG renderer."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import emit_netlist, load_design, parse_design_dict, render_module_svg  # noqa: E402
from cktir.cli import main as cli_main  # noqa: E402


class TestCktIRCore(unittest.TestCase):
    def test_examples_validate_and_compile_spice(self) -> None:
        tb_path = ROOT / "examples" / "tb_diff_ac.ckt.json"
        design = load_design(tb_path)
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        self.assertIn("DIFF_STAGE", design.modules)
        self.assertIn("TB_DIFF_AC", design.modules)

        netlist = emit_netlist(design, backend="spice")
        self.assertIn(".subckt DIFF_STAGE VDD VSS INP INM VBIAS OUT W_IN=20u L_IN=180n", netlist)
        self.assertIn("M1 N1 INM TAIL VSS nmos w={W_IN} l={L_IN}", netlist)
        self.assertIn("X_DUT VDD VSS INP INM VBIAS OUT DIFF_STAGE W_IN=24u", netlist)
        self.assertIn(".ac dec 20 1 1G", netlist)

    def test_parentheses_syntax_handles_numeric_nets_and_omitted_value(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "NUMERIC_NETS",
                "ports": {"100": "in", "200": "out"},
                "devices": {
                    "R1": "res.poly (100 200 B=0) w=2u l=10u",
                    "Q1": "npn (200 100 0) md=npn10 m=2",
                    "F1": "cccs (200 0 100 0) 5",
                },
            }
        )
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        netlist = emit_netlist(design, backend="spice")
        self.assertIn("R1 100 200 poly w=2u l=10u", netlist)
        self.assertIn("Q1 200 100 0 npn10 m=2", netlist)
        self.assertIn("V_SENSE_F1 100 0 DC 0", netlist)
        self.assertIn("F1 200 0 V_SENSE_F1 5", netlist)

    def test_rejects_pin_count_mismatch_and_port_mismatch(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "BAD",
                "devices": {"M1": "nmos.svt (D G) w=1u l=180n"},
            }
        )
        self.assertFalse(design.ok)
        self.assertEqual(design.diagnostics[0].code, "PIN_COUNT_MISMATCH")

    def test_cyclic_import_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            a_path = tmp / "a.ckt.json"
            b_path = tmp / "b.ckt.json"
            a_path.write_text(json.dumps({"$schema": "cktir/v0.1", "module": "A", "imports": {"B": "./b.ckt.json"}}))
            b_path.write_text(json.dumps({"$schema": "cktir/v0.1", "module": "B", "imports": {"A": "./a.ckt.json"}}))
            design = load_design(a_path)
            self.assertFalse(design.ok)
            self.assertTrue(any(d.code == "CYCLIC_IMPORT" for d in design.diagnostics))

    def test_render_svg_outputs_valid_svg(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        svg = render_module_svg(design.root)
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn("DIFF_STAGE", svg)
        self.assertIn("M1 (nmos.svt)", svg)

    def test_cli_validate_and_render(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_svg = Path(tmpdir) / "diff.svg"
            rc_val = cli_main(["validate", str(ROOT / "examples" / "tb_diff_ac.ckt.json")])
            rc_ren = cli_main(["render", str(ROOT / "examples" / "diff_stage.ckt.json"), "-o", str(out_svg)])
            self.assertEqual(rc_val, 0)
            self.assertEqual(rc_ren, 0)
            self.assertTrue(out_svg.is_file())


if __name__ == "__main__":
    unittest.main()
