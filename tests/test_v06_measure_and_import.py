"""Unit & live ngspice tests for CktIR v0.6 AC/DC performance metrics and SPICE netlist importer."""
from __future__ import annotations

import json
import math
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    check_svs,
    emit_netlist,
    import_spice_file,
    import_spice_text,
    load_design,
    measure_raw_file,
    parse_design_dict,
    run_simulation,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestV06MeasureAndImport(unittest.TestCase):
    def test_spice_import_roundtrip_proves_svs_equivalence(self) -> None:
        orig_design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        spice_text = emit_netlist(orig_design, backend="spice")

        imported_mods = import_spice_text(spice_text)
        self.assertIn("DIFF_STAGE", imported_mods)
        imported_design = parse_design_dict(imported_mods["DIFF_STAGE"])
        self.assertTrue(imported_design.ok, [d.to_dict() for d in imported_design.diagnostics])

        svs = check_svs(orig_design, imported_design, allow_port_rename=False)
        self.assertTrue(svs.equivalent, svs.mismatches)

    def test_import_spice_file_hierarchical_testbench(self) -> None:
        tb_design = load_design(ROOT / "examples" / "tb_diff_ac.ckt.json")
        spice_text = emit_netlist(tb_design, backend="spice")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sp_path = tmp / "tb_diff.sp"
            sp_path.write_text(spice_text, encoding="utf-8")
            out_dir = tmp / "out"
            written = import_spice_file(sp_path, out_dir)
            names = {p.name for p in written}
            self.assertIn("diff_stage.ckt.json", names)
            self.assertIn("tb_diff.ckt.json", names)

            reloaded = load_design(out_dir / "tb_diff.ckt.json")
            self.assertTrue(reloaded.ok, [d.to_dict() for d in reloaded.diagnostics])
            self.assertEqual(cli_main(["fmt", "--check", str(out_dir / "diff_stage.ckt.json")]), 0)

    @unittest.skipUnless(shutil.which("ngspice"), "ngspice not installed")
    def test_real_ngspice_measure_rc_bandwidth_and_diff_stage_ac_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # 1. Analytical check: RC low-pass filter f_-3dB = 1 / (2*pi*2k*100p) = 795.77 kHz
            rc_design = load_design(ROOT / "examples" / "rc_lowpass.ckt.jsonc")
            rc_sim = run_simulation(rc_design, mode="full", work_dir=tmp / "rc", dc_op_out=tmp / "rc.dc_op.json")
            self.assertTrue(rc_sim.ok and rc_sim.raw_path is not None)
            rc_metrics = measure_raw_file(rc_sim.raw_path, out_node="out", in_node="in", supply_source="v_in", supply_node="in")
            expected_fc = 1.0 / (2.0 * math.pi * 2000.0 * 100e-12)
            bw = rc_metrics["ac"]["bw_3db_hz"]
            self.assertIsNotNone(bw)
            self.assertAlmostEqual(bw, expected_fc, delta=expected_fc * 0.03)

            # 2. Diff stage AC gain, -3dB BW, UGBW (~1.15 GHz), phase margin & static DC power
            tb_design = load_design(ROOT / "examples" / "tb_diff_ac.ckt.json")
            tb_design.root.sim["analyses"][1]["stop"] = "10G"
            diff_sim = run_simulation(tb_design, mode="full", work_dir=tmp / "diff", dc_op_out=tmp / "diff.dc_op.json")
            self.assertTrue(diff_sim.ok and diff_sim.raw_path is not None)
            metrics_out = tmp / "diff.metrics.json"
            rc = cli_main(["measure", str(diff_sim.raw_path), "--out", "out", "-o", str(metrics_out), "--json"])
            self.assertEqual(rc, 0)
            mdata = json.loads(metrics_out.read_text(encoding="utf-8"))
            self.assertGreater(mdata["ac"]["dc_gain_db"], 20.0)
            self.assertIsNotNone(mdata["ac"]["ugbw_hz"])
            self.assertGreater(mdata["ac"]["phase_margin_deg"], 45.0)
            self.assertIsNotNone(mdata["dc_power_w"])
            self.assertGreater(mdata["dc_power_w"], 0.0)


if __name__ == "__main__":
    unittest.main()
