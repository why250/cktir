"""Unit tests for CktIR clean routing: zero wire-device crossings, local INP badge, unified VDD rail, shunt C1."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import compile_schematic, load_design, parse_design_dict  # noqa: E402


class TestV15CleanRouting(unittest.TestCase):
    def test_diff_stage_has_zero_wire_device_crossings_and_all_ports_visible(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        compiled = compile_schematic(
            design.root,
            dc_op={"INM": 0.9, "INP": 0.9, "VBIAS": 0.65, "TAIL": 0.32, "N1": 0.9, "OUT": 0.9},
        )
        self.assertEqual(compiled.metrics.device_overlaps, 0)
        self.assertEqual(compiled.metrics.wire_device_crossings, 0)
        self.assertGreaterEqual(compiled.metrics.layout_score, 80.0)

        # Single-path conductors & white textbook background
        self.assertIn('fill="#ffffff"', compiled.svg)
        self.assertIn("<path d=", compiled.svg)
        self.assertNotIn("non-scaling-stroke", compiled.svg)

        # Both INM and INP port badges are present and not overlapping
        badges = re.findall(r'<g class="port-badge">.*?<text[^>]*>([^<]+)</text>', compiled.svg, re.DOTALL)
        self.assertIn("INM", badges)
        self.assertIn("INP", badges)
        self.assertIn("VBIAS", badges)
        self.assertIn("OUT", badges)

        # Unified VDD power rail (single VDD text label instead of two separate flags)
        vdd_labels = re.findall(r">VDD</text>", compiled.svg)
        self.assertEqual(len(vdd_labels), 1)

    def test_port_staggering_and_shunt_load_zero_crossings(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "SHUNT_TEST",
                "ports": {"VDD": "inout power v=1.8", "VSS": "inout power v=0", "IN": "in", "OUT": "out"},
                "devices": {
                    "M1": "nmos (OUT IN VSS B=VSS) w=10u l=180n",
                    "R1": "res (VDD OUT) 2k",
                    "C1": "cap (OUT VSS) 1p",
                },
            }
        )
        compiled = compile_schematic(design.root)
        self.assertEqual(compiled.metrics.device_overlaps, 0)
        self.assertEqual(compiled.metrics.wire_device_crossings, 0)


if __name__ == "__main__":
    unittest.main()
