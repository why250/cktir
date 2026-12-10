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
            self.assertGreaterEqual(compiled.metrics.layout_score, 80.0)
            self.assertLessEqual(compiled.metrics.distant_net_stubs, 2)

    def test_multistage_miller_ota_horizontal_comp_and_aligned_cs_stages(self) -> None:
        """Multi-stage Miller OTAs align complementary CS stages and horizontal Miller networks."""
        cases = (
            (Path("examples/two_stage_opamp.ckt.json"), 82.0),
            (Path("benchmarks/analog_ip/02_two_stage_miller_ota.ckt.json"), 88.0),
            (Path("benchmarks/analog_ip/03_three_stage_nested_miller_ota.ckt.json"), 65.0),
        )
        for rel, min_score in cases:
            design = load_design(ROOT / rel)
            compiled = compile_schematic(design.root)
            self.assertTrue(compiled.metrics.hard_gates_passed, msg=f"{rel} failed hard gates")
            self.assertGreaterEqual(compiled.metrics.layout_score, min_score, msg=f"{rel} score too low")


    def test_zero_trust_connectivity_audit_all_benchmarks_grid_and_sa(self) -> None:
        """Zero-trust SVG connectivity audit proves opens==0 and shorts==0 on all 26 circuits (grid & SA)."""
        from cktir.render_svg import (
            GridSlotPlacementSolver,
            SimulatedAnnealingPlacementSolver,
            audit_svg_connectivity,
        )

        all_files = sorted((ROOT / "benchmarks").rglob("*.ckt.json")) + sorted((ROOT / "examples").glob("*.ckt.json"))
        self.assertGreaterEqual(len(all_files), 26)
        for solver in (GridSlotPlacementSolver(), SimulatedAnnealingPlacementSolver(seed=42, iterations=60)):
            for ckt_file in all_files:
                mod = load_design(ckt_file).root
                compiled = compile_schematic(mod, solver=solver)
                report = audit_svg_connectivity(compiled, mod)
                self.assertTrue(
                    report.passed,
                    msg=f"{ckt_file.name} failed zero-trust audit: opens={report.opens}, shorts={report.shorts}",
                )
                self.assertEqual(compiled.metrics.connectivity_opens, 0)
                self.assertEqual(compiled.metrics.connectivity_shorts, 0)

    def test_zero_trust_connectivity_audit_detects_injected_open_and_short(self) -> None:
        """Zero-trust auditor catches both a deleted conductor (open) and an injected stray bridge (short)."""
        from cktir.render_svg import CompiledSchematic, audit_svg_connectivity

        mod = load_design(ROOT / "examples" / "diff_stage.ckt.json").root
        compiled = compile_schematic(mod)
        self.assertTrue(audit_svg_connectivity(compiled, mod).passed)

        # 1. Inject an open by removing the TAIL wire path
        broken_open_svg = re.sub(r'    <path d="M 175\.0 319\.0[^>]+/>\n?', "", compiled.svg, count=1)
        self.assertNotEqual(broken_open_svg, compiled.svg)
        rep_open = audit_svg_connectivity(
            CompiledSchematic(svg=broken_open_svg, pin_coords=compiled.pin_coords),
            mod,
        )
        self.assertFalse(rep_open.passed)
        self.assertIn("TAIL", rep_open.opens)

        # 2. Inject a short by adding a stray wire bridging M1.G (INM) directly to M2.G (INP)
        g1 = compiled.pin_coords[("M1", "G")]
        g2 = compiled.pin_coords[("M2", "G")]
        stray = f'    <path d="M {g1[0]:.1f} {g1[1]:.1f} L {g2[0]:.1f} {g2[1]:.1f}" fill="none" stroke="#0369a1" stroke-width="1.8"/>\n'
        broken_short_svg = compiled.svg.replace('  <g class="wires">\n', f'  <g class="wires">\n{stray}', 1)
        rep_short = audit_svg_connectivity(
            CompiledSchematic(svg=broken_short_svg, pin_coords=compiled.pin_coords),
            mod,
        )
        self.assertFalse(rep_short.passed)
        self.assertIn(("INM", "INP"), rep_short.shorts)

    def test_symmetry_safe_scc_feedback_preserves_motifs(self) -> None:
        """Tarjan SCC feedback detector identifies feedback nets without splitting symmetric motifs."""
        from cktir.motifs import classify_rails, detect_motifs, find_symmetry_safe_feedback_nets

        mod = load_design(ROOT / "benchmarks" / "analog_ip" / "03_three_stage_nested_miller_ota.ckt.json").root
        pr, gr = classify_rails(mod)
        motifs = detect_motifs(mod)
        fb = find_symmetry_safe_feedback_nets(mod, motifs, pr, gr)
        self.assertIn("OUT", fb)
        # Internal diff-pair/mirror symmetry node N1 is not treated as an external feedback cut
        self.assertNotIn("TAIL", fb)


    def test_floating_port_audit_detects_disconnected_port_badge(self) -> None:
        """Zero-trust auditor catches disconnected port badges and reflects floating_ports in hard_gates_passed."""
        from cktir.render_svg import CompiledSchematic, LayoutMetrics, audit_svg_connectivity

        self.assertFalse(LayoutMetrics(1, 0, 0, 0, 0.0, 0, 100.0, floating_ports=1).hard_gates_passed)

        mod = load_design(ROOT / "examples" / "diff_stage.ckt.json").root
        compiled = compile_schematic(mod)
        self.assertEqual(compiled.metrics.floating_ports, 0)
        self.assertEqual(audit_svg_connectivity(compiled, mod).floating_ports, ())

        # Inject a stray floating port badge for OUT far away from any wire
        floating_badge = (
            '  <g class="port-badge">\n'
            '    <polygon points="600.0,40.0 609.0,31.0 655.0,31.0 655.0,49.0 609.0,49.0" '
            'fill="#f0f9ff" stroke="#0284c7" stroke-width="1.5" stroke-linejoin="round"/>\n'
            '    <text x="632.0" y="43.5" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0369a1">OUT</text>\n'
            "  </g>\n"
        )
        broken_svg = compiled.svg.replace("</svg>", f"{floating_badge}</svg>", 1)
        rep = audit_svg_connectivity(
            CompiledSchematic(svg=broken_svg, pin_coords=compiled.pin_coords),
            mod,
        )
        self.assertFalse(rep.passed)
        self.assertIn("OUT", rep.floating_ports)

    def test_perpendicular_wire_crossing_audit_and_astar_20px_offgrid_snap(self) -> None:
        """20px A* routes off-grid pins across perpendicular foreign wires, and audit distinguishes crossings from junctions."""
        from cktir.render_svg import (
            _ASTAR_GRID,
            _ASTAR_MAX_EXPANSIONS,
            CompiledSchematic,
            _astar_pair_orthogonal,
            _segment_conflicts_prior_wires,
            audit_svg_connectivity,
        )

        self.assertEqual(_ASTAR_GRID, 20.0)
        self.assertEqual(_ASTAR_MAX_EXPANSIONS, 25000)

        # Off-grid endpoints crossing a perpendicular vertical prior wire at x=180
        prior_segs = [(180.0, 40.0, 180.0, 180.0)]
        path = _astar_pair_orthogonal(
            (107.0, 105.0),
            (253.0, 105.0),
            obstacles=[],
            occupancy={},
            bounds=(60.0, 40.0, 300.0, 200.0),
            prior_segs=prior_segs,
        )
        self.assertIsNotNone(path)
        assert path is not None
        self.assertEqual(path[0], (107.0, 105.0))
        self.assertEqual(path[-1], (253.0, 105.0))
        for i in range(len(path) - 1):
            x1, y1 = path[i]
            x2, y2 = path[i + 1]
            self.assertTrue(abs(x1 - x2) < 0.5 or abs(y1 - y2) < 0.5)
            self.assertFalse(_segment_conflicts_prior_wires(x1, y1, x2, y2, prior_segs))

        # Audit: clean perpendicular crossing without junction circle is NOT a short; adding a circle IS a short
        mod = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "CROSS_CHECK",
                "ports": {"A": "in", "B": "in"},
                "devices": {
                    "R1": "res (A B) 1k",
                    "R2": "res (A B) 1k",
                },
            }
        ).root
        pin_coords = {
            ("R1", "P"): (100.0, 100.0),
            ("R2", "P"): (200.0, 100.0),
            ("R1", "N"): (150.0, 60.0),
            ("R2", "N"): (150.0, 140.0),
        }
        clean_cross_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg">\n'
            '  <g class="wires">\n'
            '    <path d="M 100.0 100.0 L 200.0 100.0" fill="none" stroke="#0369a1" stroke-width="1.8"/>\n'
            '    <path d="M 150.0 60.0 L 150.0 140.0" fill="none" stroke="#0369a1" stroke-width="1.8"/>\n'
            "  </g>\n"
            "</svg>\n"
        )
        rep_clean = audit_svg_connectivity(CompiledSchematic(svg=clean_cross_svg, pin_coords=pin_coords), mod)
        self.assertTrue(rep_clean.passed, msg=f"Clean perpendicular crossing flagged: {rep_clean}")

        shorted_cross_svg = clean_cross_svg.replace(
            "  </g>",
            '    <circle cx="150.0" cy="100.0" r="3.2" fill="#0369a1"/>\n  </g>',
        )
        rep_short = audit_svg_connectivity(CompiledSchematic(svg=shorted_cross_svg, pin_coords=pin_coords), mod)
        self.assertFalse(rep_short.passed)
        self.assertIn(("A", "B"), rep_short.shorts)

    def test_flag_and_port_obstacles_zero_crossings_on_key_benchmarks(self) -> None:
        """Ground/power flags and port badges act as routing obstacles across composite analog & SAR benchmarks."""
        for rel in (
            Path("benchmarks/analog_ip/04_folded_cascode_ota.ckt.json"),
            Path("benchmarks/analog_ip/08_bandgap_ref.ckt.json"),
            Path("benchmarks/sar_adc/sar_adc_top.ckt.json"),
            Path("examples/two_stage_opamp.ckt.json"),
        ):
            mod = load_design(ROOT / rel).root
            compiled = compile_schematic(mod)
            self.assertEqual(compiled.metrics.wire_device_crossings, 0, msg=f"{rel} has wire crossing")
            self.assertEqual(compiled.metrics.floating_ports, 0, msg=f"{rel} has floating port")
            self.assertTrue(compiled.metrics.hard_gates_passed, msg=f"{rel} failed hard gates")

    def test_pr_s3_honest_stub_penalty_and_sar_adc_top_stub_reduction(self) -> None:
        """PR-S3 eliminates Pillar 1 stubs, penalizes forced stubs honestly, and reduces sar_adc_top stubs <= 8."""
        fc_mod = load_design(ROOT / "benchmarks" / "analog_ip" / "04_folded_cascode_ota.ckt.json").root
        fc_solid = compile_schematic(fc_mod)
        self.assertEqual(fc_solid.metrics.distant_net_stubs, 0)
        self.assertGreaterEqual(fc_solid.metrics.layout_score, 82.0)
        self.assertTrue(fc_solid.metrics.hard_gates_passed)

        # Forcing legacy 360px stub cutoff must incur explicit stub penalty (cannot cheat > 90)
        fc_stubbed = compile_schematic(fc_mod, max_stub_span_x=360.0)
        self.assertGreater(fc_stubbed.metrics.distant_net_stubs, 0)
        self.assertLess(fc_stubbed.metrics.layout_score, 90.0)

        sar_mod = load_design(ROOT / "benchmarks" / "sar_adc" / "sar_adc_top.ckt.json").root
        sar_compiled = compile_schematic(sar_mod)
        self.assertLessEqual(sar_compiled.metrics.distant_net_stubs, 8)
        self.assertEqual(sar_compiled.metrics.floating_ports, 0)
        self.assertTrue(sar_compiled.metrics.hard_gates_passed)

if __name__ == "__main__":
    unittest.main()
