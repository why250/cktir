"""Unit tests for CktIR v0.5 Backend Plugin SDK, SKY130 alignment, KiCad & LTspice materializers."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    DomainManifest,
    emit_netlist,
    list_backends,
    load_design,
    parse_design_dict,
    sky130_manifest,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestV05SdkAndBackends(unittest.TestCase):
    def test_builtin_backends_registered(self) -> None:
        names = set(list_backends())
        self.assertTrue({"spice", "sky130", "rnl"}.issubset(names))

    def test_manifest_roundtrip_and_sky130_envelope_violation(self) -> None:
        manifest = sky130_manifest()
        roundtripped = DomainManifest.from_dict(manifest.to_dict())
        self.assertEqual(roundtripped.name, "sky130")
        self.assertEqual(roundtripped.contract.track, "process_exact")

        # Valid SKY130 sizing on diff_stage
        diff_design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        netlist = emit_netlist(diff_design, backend="sky130")
        self.assertIn("sky130_fd_pr__nfet_01v8", netlist)
        self.assertIn("sky130_fd_pr__pfet_01v8", netlist)
        self.assertIn("sky130_fd_pr__cap_mim_m3_1", netlist)

        # Violation: l=100n < 150n minimum on SKY130
        bad_design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "TOO_SMALL",
                "ports": {"D": "out", "G": "in", "S": "inout"},
                "devices": {"M1": "nmos.svt (D G S B=S) w=1u l=100n"},
            }
        )
        self.assertTrue(bad_design.ok)
        diags = manifest.validate_design(bad_design)
        self.assertTrue(any(d.code == "PDK_ENVELOPE_VIOLATION" for d in diags))
        with self.assertRaises(ValueError):
            emit_netlist(bad_design, backend="sky130")

    def test_kicad_and_ltspice_materializers_via_cli(self) -> None:
        pytest.importorskip("cktir_eda")
        with tempfile.TemporaryDirectory() as tmpdir:
            kicad_dir = Path(tmpdir) / "kicad_out"
            ltspice_dir = Path(tmpdir) / "ltspice_out"

            rc_k = cli_main(["materialize", "-b", "kicad", str(ROOT / "examples" / "diff_stage.ckt.json"), "-o", str(kicad_dir)])
            rc_l = cli_main(["materialize", "-b", "ltspice", str(ROOT / "examples" / "diff_stage.ckt.json"), "-o", str(ltspice_dir)])
            self.assertEqual(rc_k, 0)
            self.assertEqual(rc_l, 0)

            sch_text = (kicad_dir / "DIFF_STAGE.kicad_sch").read_text(encoding="utf-8")
            self.assertIn("(kicad_sch", sch_text)
            self.assertIn("Device:Q_NMOS_DGS", sch_text)
            self.assertIn("(wire (pts", sch_text)
            self.assertIn("(junction (at", sch_text)
            self.assertEqual(sch_text.count("("), sch_text.count(")"))
            self.assertTrue((kicad_dir / "DIFF_STAGE.net").is_file())

            asc_text = (ltspice_dir / "DIFF_STAGE.asc").read_text(encoding="utf-8")
            self.assertTrue(asc_text.startswith("Version 4"))
            self.assertIn("SYMBOL nmos4", asc_text)
            self.assertIn("SYMATTR InstName M1", asc_text)
            self.assertIn("WIRE ", asc_text)
            self.assertTrue((ltspice_dir / "DIFF_STAGE.cir").is_file())

    def test_hierarchical_kicad_and_ltspice_materializers(self) -> None:
        pytest.importorskip("cktir_eda")
        with tempfile.TemporaryDirectory() as tmpdir:
            kicad_dir = Path(tmpdir) / "kicad_hier"
            ltspice_dir = Path(tmpdir) / "ltspice_hier"

            rc_k = cli_main(["materialize", "-b", "kicad", str(ROOT / "examples" / "two_stage_opamp.ckt.json"), "-o", str(kicad_dir)])
            rc_l = cli_main(["materialize", "-b", "ltspice", str(ROOT / "examples" / "two_stage_opamp.ckt.json"), "-o", str(ltspice_dir)])
            self.assertEqual(rc_k, 0)
            self.assertEqual(rc_l, 0)

            top_sch = (kicad_dir / "TWO_STAGE_OPAMP.kicad_sch").read_text(encoding="utf-8")
            self.assertIn('(sheet (at ', top_sch)
            self.assertIn('(property "Sheetname" "X_STG1"', top_sch)
            self.assertIn('(property "Sheetfile" "DIFF_STAGE.kicad_sch"', top_sch)
            self.assertIn('(pin "OUT" output', top_sch)
            self.assertIn("(wire (pts", top_sch)
            self.assertEqual(top_sch.count("("), top_sch.count(")"))
            self.assertTrue((kicad_dir / "DIFF_STAGE.kicad_sch").is_file())

            top_asc = (ltspice_dir / "TWO_STAGE_OPAMP.asc").read_text(encoding="utf-8")
            self.assertIn("SYMBOL DIFF_STAGE", top_asc)
            self.assertIn("SYMATTR InstName X_STG1", top_asc)
            self.assertIn("WIRE ", top_asc)
            self.assertTrue((ltspice_dir / "DIFF_STAGE.asc").is_file())


if __name__ == "__main__":
    unittest.main()
