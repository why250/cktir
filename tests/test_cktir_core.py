"""Unit tests for CktIR v0.1 parser, import resolver, backend compiler, and SVG renderer."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    discover_backends,
    emit_netlist,
    get_backend,
    load_design,
    parse_design_dict,
    render_module_svg,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestCktIRCore(unittest.TestCase):
    def test_examples_validate_and_compile_spice(self) -> None:
        tb_path = ROOT / "examples" / "tb_diff_ac.ckt.json"
        design = load_design(tb_path)
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        self.assertEqual(design.diagnostics, [], [d.to_dict() for d in design.diagnostics])
        self.assertIn("DIFF_STAGE", design.modules)
        self.assertIn("TB_DIFF_AC", design.modules)

        netlist = emit_netlist(design, backend="spice")
        self.assertIn(".subckt DIFF_STAGE VDD VSS INP INM VBIAS OUT params: W_IN=20u L_IN=180n", netlist)
        self.assertIn("M1 N1 INM TAIL VSS nmos w={W_IN} l={L_IN}", netlist)
        self.assertIn("X_DUT VDD VSS INP INM VBIAS OUT DIFF_STAGE W_IN=24u", netlist)
        self.assertIn(".ac dec 20 1 1G", netlist)

    def test_two_stage_opamp_example_with_spaced_expressions(self) -> None:
        opamp_path = ROOT / "examples" / "two_stage_opamp.ckt.json"
        design = load_design(opamp_path)
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        self.assertEqual(design.diagnostics, [], [d.to_dict() for d in design.diagnostics])
        netlist = emit_netlist(design, backend="spice")
        self.assertIn("M6 VOUT STG1_OUT VDD VDD pmos w={2 * W_OUT} l={L_OUT} nf=4", netlist)
        self.assertIn("X_STG1 VDD VSS INP INM VBIAS STG1_OUT DIFF_STAGE W_IN={W_IN}", netlist)

    def test_unbalanced_braces_in_expression_is_rejected(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "BAD_EXPR",
                "params": {"W": "10u"},
                "ports": {"D": "out", "G": "in", "S": "inout"},
                "devices": {"M1": "nmos (D G S B=S) w={2 * W l=180n"},
            }
        )
        self.assertFalse(design.ok)
        self.assertTrue(any(d.code == "UNBALANCED_BRACES" for d in design.diagnostics))

    def test_parentheses_syntax_handles_numeric_nets_and_omitted_value(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "NUMERIC_NETS",
                "ports": {"100": "in", "200": "out"},
                "devices": {
                    "R1": "res.poly (100 200 B=0) w=2u l=10u",
                    "R2": "res.poly (100 200 B=0) md=rpoly w=2u l=10u",
                    "C1": "cap.mim (200 0) 500f",
                    "Q1": "npn (200 100 0) md=npn10 m=2",
                    "F1": "cccs (200 0 100 0) 5",
                },
            }
        )
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        netlist = emit_netlist(design, backend="spice")
        self.assertIn("R1 100 200 w=2u l=10u", netlist)
        self.assertIn("R2 100 200 rpoly w=2u l=10u", netlist)
        self.assertIn("C1 200 0 500f", netlist)
        self.assertIn("Q1 200 100 0 npn10 m=2", netlist)
        self.assertIn("V_SENSE_F1 100 0 DC 0", netlist)
        self.assertIn("F1 200 0 V_SENSE_F1 5", netlist)

    def test_spice_sin_pwl_and_sim_preamble_directives(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "TB_WAVE",
                "kind": "testbench",
                "devices": {
                    "V_SIN": "vsrc.sin (IN1 0) vo=0.9 va=0.1 freq=1meg td=0 theta=0",
                    "V_PWL": 'vsrc.pwl (IN2 0) points="0 0 10n 1.8 20n 0"',
                    "R1": "res (IN1 0) 10k",
                    "R2": "res (IN2 0) 10k",
                },
                "sim": {
                    "includes": ["./models.sp"],
                    "libs": [{"path": "./sky130.lib.spice", "corner": "tt"}],
                    "models": ["nmos nmos level=1 vto=0.4"],
                    "options": {"reltol": "1e-4", "temp": "27"},
                    "analyses": [{"type": "tran", "step": "1n", "stop": "50n"}],
                },
            }
        )
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        netlist = emit_netlist(design, backend="spice")
        self.assertIn('.include "./models.sp"', netlist)
        self.assertIn('.lib "./sky130.lib.spice" tt', netlist)
        self.assertIn(".model nmos nmos level=1 vto=0.4", netlist)
        self.assertIn(".options reltol=1e-4 temp=27", netlist)
        self.assertIn("V_SIN IN1 0 SIN(0.9 0.1 1meg 0 0)", netlist)
        self.assertIn("V_PWL IN2 0 PWL(0 0 10n 1.8 20n 0)", netlist)
        self.assertIn(".tran 1n 50n", netlist)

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

    def test_entry_point_backend_discovery(self) -> None:
        class DummyBackend:
            name = "dummy_ep"

            def emit_netlist(self, design) -> str:
                return f"* dummy for {design.root.name}\n"

        class FakeEP:
            name = "dummy_ep"

            def load(self):
                return DummyBackend

        import cktir.backend as _bk

        orig_backends = dict(_bk._BACKENDS)
        orig_discovered = _bk._DISCOVERED
        try:
            with patch("cktir.backend.entry_points", return_value=[FakeEP()]):
                names = discover_backends(force=True)
                self.assertIn("dummy_ep", names)
                backend = get_backend("dummy_ep")
                design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
                self.assertEqual(backend.emit_netlist(design), "* dummy for DIFF_STAGE\n")
        finally:
            _bk._BACKENDS.clear()
            _bk._BACKENDS.update(orig_backends)
            _bk._DISCOVERED = orig_discovered

    def test_render_svg_outputs_valid_svg(self) -> None:
        from cktir import list_schematic_compilers

        if not list_schematic_compilers():
            self.skipTest("requires cktir[schematic]")
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        svg = render_module_svg(design.root)
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn("</svg>", svg)
        self.assertIn('data-ref="M1"', svg)
        self.assertIn("M1 (nmos", svg)

    def test_cli_validate_and_render(self) -> None:
        from cktir import list_schematic_compilers

        with tempfile.TemporaryDirectory() as tmpdir:
            out_svg = Path(tmpdir) / "diff.svg"
            rc_val = cli_main(["validate", "--strict", str(ROOT / "examples" / "tb_diff_ac.ckt.json")])
            self.assertEqual(rc_val, 0)
            rc_ren = cli_main(["render", str(ROOT / "examples" / "diff_stage.ckt.json"), "-o", str(out_svg)])
            if list_schematic_compilers():
                self.assertEqual(rc_ren, 0)
                self.assertTrue(out_svg.is_file())
            else:
                self.assertEqual(rc_ren, 2)

    def test_two_stage_opamp_tb_strict_and_hierarchical_spice(self) -> None:
        tb_path = ROOT / "examples" / "tb_two_stage_opamp_ac.ckt.json"
        design = load_design(tb_path)
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        self.assertEqual(design.diagnostics, [])
        self.assertIn("DIFF_STAGE", design.modules)
        self.assertIn("TWO_STAGE_OPAMP", design.modules)
        netlist = emit_netlist(design, backend="spice")
        self.assertIn(".subckt DIFF_STAGE", netlist)
        self.assertIn(".subckt TWO_STAGE_OPAMP", netlist)
        self.assertIn("X_OPAMP VDD VSS INP INM VBIAS VOUT TWO_STAGE_OPAMP", netlist)
        self.assertEqual(cli_main(["fmt", "--check", str(tb_path)]), 0)


    def test_h1_sar_adc_tb_transient_sources_and_options_roundtrip(self) -> None:
        from cktir import check_svs, import_spice_file, normalize_eng_number
        from cktir.import_spice import _parse_source_terms

        self.assertEqual(
            _parse_source_terms(["DC", "0.9", "SIN(0.9", "0.85", "1meg", "0", "0)"]),
            ("sin", {"dc": "0.9", "vo": "0.9", "va": "0.85", "freq": "1meg", "td": "0", "theta": "0"}),
        )
        self.assertEqual(
            _parse_source_terms(["PWL(0", "0", "10n", "1.8", "20n", "0)"]),
            ("pwl", {"points": "0 0 10n 1.8 20n 0"}),
        )

        tb_path = ROOT / "benchmarks" / "sar_adc" / "sar_adc_tb.ckt.json"
        orig = load_design(tb_path)
        self.assertTrue(orig.ok)
        assert orig.root is not None
        with tempfile.TemporaryDirectory() as tmpdir:
            deck = Path(tmpdir) / f"{orig.root.name}.sp"
            deck.write_text(emit_netlist(orig, backend="spice"), encoding="utf-8")
            out_dir = Path(tmpdir) / "back"
            import_spice_file(deck, out_dir)
            back = load_design(out_dir / f"{orig.root.name.lower()}.ckt.json")
            self.assertTrue(back.ok, [d.to_dict() for d in back.diagnostics])
            assert back.root is not None
            self.assertTrue(check_svs(orig, back).equivalent)
            for ref in ("VINP_SRC", "VINN_SRC"):
                self.assertEqual(back.root.devices[ref].variant, "sin")
                self.assertEqual({k: normalize_eng_number(v) for k, v in back.root.devices[ref].params.items()}, {k: normalize_eng_number(v) for k, v in orig.root.devices[ref].params.items()})
            for ref in ("VCLK_SRC", "VCLKB_SRC", "VEOC_SRC"):
                self.assertEqual(back.root.devices[ref].variant, "pulse")
                self.assertEqual({k: normalize_eng_number(v) for k, v in back.root.devices[ref].params.items()}, {k: normalize_eng_number(v) for k, v in orig.root.devices[ref].params.items()})
            self.assertEqual(back.root.sim.get("options"), orig.root.sim.get("options"))
            self.assertEqual(len(back.root.sim.get("models", [])), len(orig.root.sim.get("models", [])))
            self.assertEqual(back.root.sim.get("analyses"), orig.root.sim.get("analyses"))


if __name__ == "__main__":
    unittest.main()


def test_v2_ac_phase_roundtrip_voltage_and_current_sources(tmp_path: Path) -> None:
    from cktir.import_spice import import_spice_file

    # Check 0, 90, 180, -90 deg on both V and I sources, with/without SIN/PULSE, plus omitted phase
    sp_text = "\n".join([
        "* V2 AC phase preservation test",
        "V_0 n0 0 DC 0.9 AC 1 0",
        "V_180 n1 0 DC 0.9 AC 1 180",
        "V_SIN n2 0 DC 0.9 AC 0.5 -90 SIN(0.9 0.1 1k 0 0)",
        "V_NOPH n3 0 DC 0.9 AC 1",
        "I_90 n4 0 DC 10u AC 1u 90",
        "I_PULSE n5 0 DC 0 AC 2u 180 PULSE(0 1u 1n 10p 10p 5n 10n)",
        "R0 n0 0 1k",
        "R1 n1 0 1k",
        "R2 n2 0 1k",
        "R3 n3 0 1k",
        "R4 n4 0 1k",
        "R5 n5 0 1k",
        ".ac dec 10 1 1Meg",
        ".end",
    ]) + "\n"
    src = tmp_path / "phase_rt.sp"
    src.write_text(sp_text, encoding="utf-8")
    out_dir = tmp_path / "imp1"
    files = import_spice_file(src, out_dir)
    design1 = load_design(files[0])
    assert design1.ok
    emitted = emit_netlist(design1, backend="spice")

    # Reimport emitted SPICE and verify exact phasors preserved
    src2 = tmp_path / "emitted.sp"
    src2.write_text(emitted, encoding="utf-8")
    files2 = import_spice_file(src2, tmp_path / "imp2")
    design2 = load_design(files2[0])
    assert design2.ok
    devs = design2.root.devices
    assert devs["V_0"].params.get("ac") == "1" and devs["V_0"].params.get("ac_phase") == "0"
    assert devs["V_180"].params.get("ac") == "1" and devs["V_180"].params.get("ac_phase") == "180"
    assert devs["V_SIN"].params.get("ac") == "0.5" and devs["V_SIN"].params.get("ac_phase") == "-90"
    assert devs["V_SIN"].variant == "sin"
    assert devs["V_NOPH"].params.get("ac") == "1" and "ac_phase" not in devs["V_NOPH"].params
    assert devs["I_90"].params.get("ac") == "1u" and devs["I_90"].params.get("ac_phase") == "90"
    assert devs["I_PULSE"].params.get("ac") == "2u" and devs["I_PULSE"].params.get("ac_phase") == "180"
    assert devs["I_PULSE"].variant == "pulse"
