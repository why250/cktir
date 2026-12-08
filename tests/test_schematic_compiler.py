"""Unit tests for CktIR v0.3 motif recognition and analog schematic SVG compiler."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    compile_schematic,
    detect_motifs,
    load_design,
    parse_design_dict,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestSchematicCompiler(unittest.TestCase):
    def test_detects_diff_pair_current_mirror_and_tail_source(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        motifs = detect_motifs(design.root)
        by_kind = {m.kind: m for m in motifs}
        self.assertIn("diff_pair", by_kind)
        self.assertIn("current_mirror", by_kind)
        self.assertIn("tail_source", by_kind)
        self.assertEqual(set(by_kind["diff_pair"].devices), {"M1", "M2"})
        self.assertEqual(by_kind["current_mirror"].devices, ("M3", "M4"))
        self.assertEqual(by_kind["tail_source"].devices, ("M5",))

    def test_detects_cascode_stack(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "CASCODE",
                "ports": {"VDD": "inout power v=1.8", "VSS": "inout power v=0", "IN": "in", "VB": "in bias", "OUT": "out"},
                "devices": {
                    "M1": "nmos (MID IN VSS B=VSS) w=10u l=180n",
                    "M2": "nmos (OUT VB MID B=VSS) w=10u l=180n",
                    "R1": "res (VDD OUT) 5k",
                },
            }
        )
        motifs = detect_motifs(design.root)
        self.assertTrue(any(m.kind == "cascode" and m.devices == ("M1", "M2") for m in motifs))

    def test_zero_overlap_hard_gate_across_all_examples(self) -> None:
        for example_name in ("diff_stage.ckt.json", "two_stage_opamp.ckt.json", "rc_lowpass.ckt.jsonc"):
            design = load_design(ROOT / "examples" / example_name)
            compiled = compile_schematic(design.root)
            self.assertEqual(compiled.metrics.device_overlaps, 0, msg=f"Overlap detected in {example_name}")
            self.assertGreater(compiled.metrics.layout_score, 50.0, msg=f"Low layout score in {example_name}")
            self.assertIn('<g class="wires">', compiled.svg)

    def test_dc_op_overlay_renders_voltage_badges_via_api_and_cli(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        compiled = compile_schematic(design.root, dc_op={"OUT": 0.92, "TAIL": 0.35})
        self.assertIn("0.92V", compiled.svg)
        self.assertIn("0.35V", compiled.svg)

        with tempfile.TemporaryDirectory() as tmpdir:
            dc_file = Path(tmpdir) / "diff.dc_op.json"
            svg_file = Path(tmpdir) / "diff.svg"
            dc_file.write_text(json.dumps({"nodes": {"OUT": 0.88, "N1": 1.12}}), encoding="utf-8")
            rc = cli_main(
                [
                    "render",
                    str(ROOT / "examples" / "diff_stage.ckt.json"),
                    "--dc-op",
                    str(dc_file),
                    "-o",
                    str(svg_file),
                ]
            )
            self.assertEqual(rc, 0)
            svg_text = svg_file.read_text(encoding="utf-8")
            self.assertIn("0.88V", svg_text)
            self.assertIn("1.12V", svg_text)


if __name__ == "__main__":
    unittest.main()
