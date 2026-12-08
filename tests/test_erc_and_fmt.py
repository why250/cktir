"""Unit tests for CktIR static ERC checks, engineering-suffix formatter, and JSON schema."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    format_ckt_json,
    normalize_eng_number,
    parse_design_dict,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestERCAndFormatter(unittest.TestCase):
    def test_erc_catches_undefined_param_and_unknown_instance_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sub_path = tmp / "sub.ckt.json"
            top_path = tmp / "top.ckt.json"
            sub_path.write_text(
                json.dumps(
                    {
                        "$schema": "cktir/v0.1",
                        "module": "SUB",
                        "params": {"RVAL": "1k"},
                        "ports": {"A": "in", "B": "out"},
                        "devices": {"R1": "res (A B) {RVAL}"},
                    }
                ),
                encoding="utf-8",
            )
            top_path.write_text(
                json.dumps(
                    {
                        "$schema": "cktir/v0.1",
                        "module": "TOP",
                        "imports": {"SUB": "./sub.ckt.json"},
                        "params": {"R_OK": "2k"},
                        "ports": {"IN": "in", "OUT": "out"},
                        "devices": {"R_BAD": "res (IN OUT) {R_TYPO}"},
                        "instances": {"X1": "SUB (A=IN B=OUT) $NO_SUCH={R_OK}"},
                    }
                ),
                encoding="utf-8",
            )
            from cktir import load_design

            design = load_design(top_path)
            codes = {d.code for d in design.diagnostics}
            self.assertFalse(design.ok)
            self.assertIn("UNDEFINED_PARAM", codes)
            self.assertIn("UNKNOWN_INSTANCE_PARAM", codes)

    def test_erc_catches_dangling_net_unused_port_and_implicit_bulk_rail(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "LINT_ME",
                "ports": {"IN": "in", "OUT": "out", "UNUSED_P": "in"},
                "devices": {
                    "M1": "nmos (OUT IN TYPO_NET) w=10u l=180n",
                },
            }
        )
        # Warnings should not mark design.ok as False
        self.assertTrue(design.ok)
        codes = {d.code for d in design.diagnostics}
        self.assertIn("DANGLING_NET", codes)
        self.assertIn("UNUSED_PORT", codes)
        self.assertIn("IMPLICIT_BULK_RAIL", codes)

    def test_erc_catches_match_constraint_issues(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "MATCH_TEST",
                "ports": {"A": "inout", "B": "inout"},
                "devices": {
                    "M1": "nmos (A B B B=B) w=10u l=180n",
                    "M2": "pmos (A B B B=B) w=10u l=180n",
                },
                "constraints": {
                    "match": [
                        ["M1", "M2"],
                        ["M1", "M_MISSING"],
                    ]
                },
            }
        )
        codes = {d.code for d in design.diagnostics}
        self.assertIn("MATCH_KIND_MISMATCH", codes)
        self.assertIn("MATCH_UNKNOWN_DEVICE", codes)

    def test_validate_strict_fails_on_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "warn.ckt.json"
            p.write_text(
                json.dumps(
                    {
                        "$schema": "cktir/v0.1",
                        "module": "WARN_MOD",
                        "ports": {"IN": "in", "UNUSED": "out"},
                        "devices": {"R1": "res (IN 0) 1k"},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(cli_main(["validate", str(p)]), 0)
            self.assertEqual(cli_main(["validate", "--strict", str(p)]), 1)

    def test_normalize_eng_number_spice_safe(self) -> None:
        cases = {
            "1e3": "1k",
            "2e-12": "2p",
            "0.00002": "20u",
            "180e-9": "180n",
            "1.5e6": "1.5meg",
            "1e9": "1G",
            "500e-15": "500f",
            "0.9": "0.9",
            "0": "0",
            "-1.5e-3": "-1.5m",
            "{2 * W_IN}": "{2 * W_IN}",
        }
        for raw, expected in cases.items():
            self.assertEqual(normalize_eng_number(raw), expected, msg=f"raw={raw}")

    def test_fmt_cli_check_and_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "messy.ckt.json"
            p.write_text(
                json.dumps(
                    {
                        "devices": {"R1": "res (IN OUT) 1e3", "M1": "nmos (OUT IN 0 B=0) w=0.00002 l=180e-9"},
                        "instances": {"X1": "SUB (A=IN B=OUT) $W_IN=1e-5 $L_IN={C_LOAD}"},
                        "params": {"C_LOAD": "2e-12"},
                        "module": "MESSY",
                        "$schema": "cktir/v0.1",
                        "ports": {"IN": "in", "OUT": "out"},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(cli_main(["fmt", "--check", str(p)]), 1)
            self.assertEqual(cli_main(["fmt", "--write", str(p)]), 0)
            self.assertEqual(cli_main(["fmt", "--check", str(p)]), 0)

            formatted_text = format_ckt_json(p)
            data = json.loads(formatted_text)
            self.assertEqual(list(data.keys())[:3], ["$schema", "module", "params"])
            self.assertEqual(data["params"]["C_LOAD"], "2p")
            self.assertEqual(data["devices"]["R1"], "res (IN OUT) 1k")
            self.assertEqual(data["devices"]["M1"], "nmos (OUT IN 0 B=0) w=20u l=180n")
            self.assertEqual(data["instances"]["X1"], "SUB (A=IN B=OUT) $W_IN=10u $L_IN={C_LOAD}")

    def test_json_schema_is_valid_json(self) -> None:
        schema_path = ROOT / "schemas" / "cktir-v0.1.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["$schema"]["const"], "cktir/v0.1")



    def test_erc_catches_internal_param_undef_and_cycles(self) -> None:
        design_undef = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "PARAM_UNDEF",
                "params": {"W1": "10u", "W2": "{2 * W_MISSING}"},
                "ports": {"A": "in", "B": "out"},
                "devices": {"R1": "res (A B) 1k"},
            }
        )
        self.assertFalse(design_undef.ok)
        self.assertTrue(
            any(d.code == "UNDEFINED_PARAM" and d.location == "PARAM_UNDEF.params.W2" for d in design_undef.diagnostics)
        )

        design_cycle = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "PARAM_CYCLE",
                "params": {"A": "{2 * B}", "B": "{A + 1u}"},
                "ports": {"IN": "in", "OUT": "out"},
                "devices": {"R1": "res (IN OUT) 1k"},
            }
        )
        self.assertFalse(design_cycle.ok)
        self.assertTrue(any(d.code == "CYCLIC_PARAM" for d in design_cycle.diagnostics))

    def test_bundled_examples_pass_fmt_check(self) -> None:
        for example in sorted((ROOT / "examples").glob("*.ckt.json")):
            self.assertEqual(cli_main(["fmt", "--check", str(example)]), 0, msg=str(example))


if __name__ == "__main__":
    unittest.main()
