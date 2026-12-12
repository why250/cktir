"""Unit tests for CktIR v1.3 4-state @spec verification and lossless SPICE statement ledger."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir.import_spice import import_spice_with_ledger  # noqa: E402
from cktir.measure import evaluate_specs, parse_spec_number  # noqa: E402


class TestV13SpecsAndLedger(unittest.TestCase):
    def test_spec_number_rejects_ambiguous_bare_M(self) -> None:
        val, err = parse_spec_number("1.5meg")
        self.assertEqual(val, 1.5e6)
        self.assertEqual(err, "")

        bad_val, bad_err = parse_spec_number("1.5M")
        self.assertIsNone(bad_val)
        self.assertIn("Ambiguous suffix 'M'", bad_err)

    def test_evaluate_specs_four_states_and_anti_coercion(self) -> None:
        specs = [
            {"name": "gain", "condition": ">= 40", "unit": "dB"},
            {"name": "ugbw", "condition": "range 1meg 10meg", "unit": "Hz"},
            {"name": "pm", "condition": "target 60 tol 5", "unit": "deg"},
            {"name": "power", "unit": "W"},  # unconstrained
            {"name": "missing_metric", "condition": ">= 1", "unit": "V"},
            {"name": "nan_metric", "condition": "<= 1", "unit": "V"},
            {"name": "gain", "condition": ">= 30", "unit": "dB"},  # duplicate
        ]
        meas = {
            "gain": 45.2,
            "ugbw": 5.0e5,  # failed
            "pm": 62.0,
            "power": 1.2e-3,
            "nan_metric": math.nan,
        }
        report = evaluate_specs(specs, meas, run_complete=True, source_sha256="abc123")
        self.assertFalse(report["all_passed"])
        self.assertEqual(report["counts"]["pass"], 2)
        self.assertEqual(report["counts"]["failed"], 1)
        self.assertEqual(report["counts"]["unconstrained"], 1)
        self.assertEqual(report["counts"]["not-evaluated"], 3)

        by_name = [(v["name"], v["judgment"], v["reason"]) for v in report["verdicts"]]
        self.assertIn(("missing_metric", "not-evaluated", "measurement-missing"), by_name)
        self.assertIn(("nan_metric", "not-evaluated", "measurement-missing"), by_name)
        self.assertIn(("gain", "not-evaluated", "duplicate-spec"), by_name)

        # Incomplete run forces all valid specs to not-evaluated (run-incomplete)
        inc_report = evaluate_specs([{"name": "gain", "condition": ">= 40", "unit": "dB"}], meas, run_complete=False)
        self.assertFalse(inc_report["all_passed"])
        self.assertEqual(inc_report["verdicts"][0]["judgment"], "not-evaluated")
        self.assertEqual(inc_report["verdicts"][0]["reason"], "run-incomplete")

    def test_import_spice_statement_ledger_and_sandbox(self) -> None:
        spice = """* Test netlist with control block, model card, and unsafe include
.include /etc/passwd
.include ./local_bias.sp
.model my_custom_n nmos (level=1)
.model my_custom_p pmos (level=1)
M1 out in 0 0 my_custom_n w=10u l=180n
M2 out in vdd vdd my_custom_p w=20u l=180n
M3 out in 0 0 unknown_model w=5u l=180n
.control
op
print all
.endc
.end
"""
        mods, ledger = import_spice_with_ledger(spice, top_name="LEDGER_TEST")
        cov = ledger.coverage_report()
        self.assertEqual(cov["code"], "SPICE_IMPORT_COVERAGE")
        self.assertEqual(cov["counts"]["refused"], 1)  # /etc/passwd
        self.assertGreaterEqual(cov["counts"]["preserved"], 5)  # ./local_bias.sp + .control..endc
        self.assertEqual(cov["counts"]["instance"], 3)
        self.assertFalse(cov["complete"])

        warn_codes = {w["code"] for w in cov["warnings"]}
        self.assertIn("SPICE_INCLUDE_SANDBOX_VIOLATION", warn_codes)
        self.assertIn("SPICE_IMPORT_UNTYPED_DEVICE", warn_codes)

        # Declared .model cards resolved M1/M2 accurately
        devs = mods["LEDGER_TEST"]["devices"]
        self.assertTrue(devs["M1"].startswith("nmos"))
        self.assertTrue(devs["M2"].startswith("pmos"))


    def test_h1_unsupported_and_malformed_sources_recorded_unresolved_and_abort_file_import(self) -> None:
        import tempfile
        from pathlib import Path

        from cktir.import_spice import import_spice_file

        bad_spice = """* Unsupported and malformed waveforms
V1 in 0 EXP(0 1.8 1n 2n 10n 2n)
V2 clk 0 PULSE(0)
V3 sine 0 SIN(0.9 0.85 1meg
V4 pwl 0 PWL(0 0 10n)
R1 in 0 1k
.end
"""
        _mods, ledger = import_spice_with_ledger(bad_spice, top_name="BAD_SRC")
        cov = ledger.coverage_report()
        self.assertFalse(cov["complete"])
        self.assertEqual(cov["counts"]["unresolved"], 4)
        self.assertEqual(cov["counts"]["instance"], 1)
        unresolved_lines = [e.line_no for e in ledger.entries if e.fate == "unresolved"]
        self.assertEqual(len(unresolved_lines), 4)

        with tempfile.TemporaryDirectory() as td:
            sp_path = Path(td) / "bad_src.sp"
            sp_path.write_text(bad_spice, encoding="utf-8")
            out_dir = Path(td) / "out"
            with self.assertRaises(ValueError):
                import_spice_file(sp_path, out_dir)
            self.assertFalse(out_dir.exists(), "import_spice_file must not write partial outputs on failure")


if __name__ == "__main__":
    unittest.main()
