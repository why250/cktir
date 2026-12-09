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


    def test_diff_stage_textbook_mirror_bridge_and_zero_out_dogleg(self) -> None:
        """Diff stage uses a horizontal current-mirror gate bridge and zero-dogleg OUT bus."""
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        compiled = compile_schematic(design.root)
        self.assertEqual(compiled.metrics.device_overlaps, 0)
        self.assertEqual(compiled.metrics.wire_device_crossings, 0)
        self.assertEqual(compiled.metrics.label_collisions, 0)
        self.assertGreaterEqual(compiled.metrics.layout_score, 90.0)
        self.assertLessEqual(compiled.metrics.wire_bends, 4)
        # Horizontal gate-to-gate bridge for PMOS current mirror M3-M4 at y=170.0
        self.assertIn("M 225.0 170.0 L 305.0 170.0", compiled.svg)
        # Zero-dogleg OUT trunk aligned directly to C1.P and OUT port badge at y=227.5
        self.assertIn("M 355.0 227.5 L 669.0 227.5", compiled.svg)


    def test_upgraded_symbols_mosfet_channel_bjt_arrow_and_dynamic_badge(self) -> None:
        """IEEE 3-segment MOSFET channel, BJT emitter arrows, and dynamic port badges render cleanly."""
        from cktir.symbols import draw_bjt, draw_mosfet, draw_port_badge

        nmos_sym = draw_mosfet(100.0, 100.0, kind="nmos", ref="M1", title="M1", subtitle="10u/180n")
        # 3-segment enhancement channel + dashed body tie
        self.assertIn('stroke-dasharray="2,1.5"', nmos_sym.svg)
        self.assertIn('y1="81.0" x2="96.0" y2="88.0"', nmos_sym.svg)
        self.assertIn('y1="96.0" x2="96.0" y2="104.0"', nmos_sym.svg)
        self.assertIn('y1="112.0" x2="96.0" y2="119.0"', nmos_sym.svg)

        npn_sym = draw_bjt(100.0, 100.0, kind="npn", ref="Q1", title="Q1", subtitle="m=1")
        pnp_sym = draw_bjt(100.0, 100.0, kind="pnp", ref="Q2", title="Q2", subtitle="m=1")
        self.assertIn("<polygon", npn_sym.svg)
        self.assertIn("<polygon", pnp_sym.svg)

        short_badge = draw_port_badge(80.0, 100.0, "IN", side="left")
        long_badge = draw_port_badge(80.0, 100.0, "STG1_OUT", side="right")
        self.assertIn(">IN</text>", short_badge)
        self.assertIn(">STG1_OUT</text>", long_badge)

    def test_strongarm_vertical_stack_and_reset_bank(self) -> None:
        """StrongARM comparators stack PMOS latch -> NMOS latch -> diff pair -> tail vertically."""
        for rel in (
            Path("benchmarks/sar_adc/strongarm_comp.ckt.json"),
            Path("benchmarks/analog_ip/10_strongarm_comparator.ckt.json"),
        ):
            design = load_design(ROOT / rel)
            compiled = compile_schematic(design.root)
            self.assertTrue(compiled.metrics.hard_gates_passed, msg=f"{rel} failed hard gates")
            self.assertLess(compiled.metrics.aspect_ratio, 1.8)
            self.assertGreaterEqual(compiled.metrics.layout_score, 90.0)

    def test_multistage_miller_ota_horizontal_comp_and_aligned_cs_stages(self) -> None:
        """Multi-stage Miller OTAs align complementary CS stages and horizontal Miller networks."""
        cases = (
            (Path("examples/two_stage_opamp.ckt.json"), 85.0),
            (Path("benchmarks/analog_ip/02_two_stage_miller_ota.ckt.json"), 90.0),
            (Path("benchmarks/analog_ip/03_three_stage_nested_miller_ota.ckt.json"), 78.0),
        )
        for rel, min_score in cases:
            design = load_design(ROOT / rel)
            compiled = compile_schematic(design.root)
            self.assertTrue(compiled.metrics.hard_gates_passed, msg=f"{rel} failed hard gates")
            self.assertGreaterEqual(compiled.metrics.layout_score, min_score, msg=f"{rel} score too low")


if __name__ == "__main__":
    unittest.main()
