"""Unit tests for CktIR v0.2 expression evaluator, JSONC/YAML loader, .raw parser, and ngspice runner."""
from __future__ import annotations

import builtins
import json
import math
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    SimulatorNotFoundError,
    eval_param_expr,
    extract_dc_op,
    load_design,
    parse_raw_bytes,
    resolve_module_params,
    run_simulation,
)
from cktir.cli import main as cli_main  # noqa: E402


def _build_binary_op_raw(nodes: dict[str, float], currents: dict[str, float]) -> bytes:
    variables = [(f"v({k})", "voltage", v) for k, v in nodes.items()] + [
        (k, "current", v) for k, v in currents.items()
    ]
    header = [
        "Title: * test op",
        "Date: Tue Dec  8 10:00:00 2026",
        "Plotname: Operating Point",
        "Flags: real",
        f"No. Variables: {len(variables)}",
        "No. Points: 1",
        "Variables:",
    ]
    for idx, (name, unit, _) in enumerate(variables):
        header.append(f"\t{idx}\t{name}\t{unit}")
    header.append("Binary:")
    payload = ("\n".join(header) + "\n").encode("latin-1")
    for _, _, val in variables:
        payload += struct.pack("<d", val)
    return payload


def _build_binary_ac_raw(freqs: list[float], vout: list[complex]) -> bytes:
    header = [
        "Title: * test ac",
        "Date: Tue Dec  8 10:00:00 2026",
        "Plotname: AC Analysis",
        "Flags: complex",
        "No. Variables: 2",
        f"No. Points: {len(freqs)}",
        "Variables:",
        "\t0\tfrequency\tfrequency",
        "\t1\tv(out)\tvoltage",
        "Binary:",
    ]
    payload = ("\n".join(header) + "\n").encode("latin-1")
    for f_hz, v_c in zip(freqs, vout, strict=True):
        payload += struct.pack("<2d", f_hz, 0.0)
        payload += struct.pack("<2d", v_c.real, v_c.imag)
    return payload


class TestV02SimAndLang(unittest.TestCase):
    def test_eval_param_expr_and_resolve_module_params(self) -> None:
        self.assertAlmostEqual(eval_param_expr("20u"), 20e-6)
        self.assertAlmostEqual(eval_param_expr("{2 * W_IN + 10n}", {"W_IN": 20e-6}), 40.01e-6)
        self.assertAlmostEqual(eval_param_expr("{1 / (2 * pi * 1k * 1u)}"), 1.0 / (2.0 * math.pi * 1e-3))
        self.assertAlmostEqual(eval_param_expr("{sqrt(4) * 1.5meg}"), 3e6)

        with self.assertRaises(ValueError):
            eval_param_expr("{__import__('os').system('echo nope')}")

        design = load_design(ROOT / "examples" / "rc_lowpass.ckt.jsonc")
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        resolved = resolve_module_params(design.root)
        self.assertAlmostEqual(resolved["R_BASE"], 1000.0)
        self.assertAlmostEqual(resolved["R_EFF"], 2000.0)
        self.assertAlmostEqual(resolved["C_VAL"], 100e-12)

    def test_jsonc_loader_preserves_strings_and_strips_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "commented.ckt.jsonc"
            p.write_text(
                """
                // Leading comment
                {
                  "$schema": "cktir/v0.1",
                  "module": "URL_TEST",
                  "desc": "Keep // inside string and /* block */ intact",
                  "ports": { "A": "in", "B": "out", },
                  /* Multi-line
                     comment */
                  "devices": {
                    "R1": "res (A B) 10k", // trailing comment
                  },
                }
                """,
                encoding="utf-8",
            )
            design = load_design(p)
            self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
            self.assertEqual(design.root.desc, "Keep // inside string and /* block */ intact")
            self.assertEqual(design.root.devices["R1"].value, "10k")

    def test_yaml_loader_reports_missing_dependency_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "demo.ckt.yaml"
            p.write_text('$schema: "cktir/v0.1"\nmodule: DEMO\n', encoding="utf-8")

            real_import = builtins.__import__

            def _block_yaml(name, *args, **kwargs):
                if name == "yaml":
                    raise ImportError("No module named 'yaml'")
                return real_import(name, *args, **kwargs)

            with patch.dict(sys.modules, {"yaml": None}), patch("builtins.__import__", side_effect=_block_yaml):
                design = load_design(p)
                self.assertFalse(design.ok)
                self.assertTrue(any(d.code == "MISSING_YAML_DEPENDENCY" for d in design.diagnostics))

    def test_raw_parser_ascii_real_and_complex(self) -> None:
        ascii_raw = (
            "Title: * ascii op\n"
            "Date: Tue Dec  8 10:00:00 2026\n"
            "Plotname: Operating Point\n"
            "Flags: real\n"
            "No. Variables: 3\n"
            "No. Points: 1\n"
            "Variables:\n"
            "\t0\tv(in)\tvoltage\n"
            "\t1\tv(out)\tvoltage\n"
            "\t2\tv_in#branch\tcurrent\n"
            "Values:\n"
            " 0\t1.000000e+00\n"
            "\t9.500000e-01\n"
            "\t-5.000000e-04\n"
        ).encode("latin-1")
        rf = parse_raw_bytes(ascii_raw)
        self.assertEqual(len(rf.plots), 1)
        nodes, currents = extract_dc_op(rf)
        self.assertAlmostEqual(nodes["in"], 1.0)
        self.assertAlmostEqual(nodes["out"], 0.95)
        self.assertAlmostEqual(currents["v_in#branch"], -5e-4)

    def test_raw_parser_binary_multi_plot_op_and_ac(self) -> None:
        op_bytes = _build_binary_op_raw({"in": 1.8, "out": 0.9}, {"v_dd#branch": -1.2e-4})
        ac_bytes = _build_binary_ac_raw([1e3, 1e6], [complex(0.99, -0.01), complex(0.5, -0.5)])
        rf = parse_raw_bytes(op_bytes + ac_bytes)
        self.assertEqual(len(rf.plots), 2)
        self.assertEqual(rf.plots[0].plotname, "Operating Point")
        self.assertEqual(rf.plots[1].plotname, "AC Analysis")
        self.assertTrue(rf.plots[1].is_complex)
        self.assertAlmostEqual(rf.plots[1].data["v(out)"][1].real, 0.5)  # type: ignore[union-attr]
        nodes, currents = extract_dc_op(rf)
        self.assertAlmostEqual(nodes["out"], 0.9)
        self.assertAlmostEqual(currents["v_dd#branch"], -1.2e-4)

    def test_sim_dry_run_short_and_full_with_sidecar(self) -> None:
        design = load_design(ROOT / "examples" / "rc_lowpass.ckt.jsonc")
        with tempfile.TemporaryDirectory() as tmpdir:
            work = Path(tmpdir) / "sim_work"
            # 1. dry-run
            res_dry = run_simulation(design, mode="dry-run", work_dir=work)
            self.assertTrue(res_dry.ok)
            self.assertTrue(res_dry.netlist_path.is_file())

            # 2. missing simulator binary raises SimulatorNotFoundError
            with patch("cktir.sim.shutil.which", return_value=None):
                with self.assertRaises(SimulatorNotFoundError):
                    run_simulation(design, mode="full", work_dir=work)

            # 3. mocked ngspice short mode: verify .ac ppd scaled down & .dc_op.json sidecar written
            op_bytes = _build_binary_op_raw({"in": 1.0, "out": 1.0}, {"v_in#branch": 0.0})
            sidecar_out = Path(tmpdir) / "rc_lowpass.dc_op.json"

            def _fake_run(cmd, **_kwargs):
                raw_idx = cmd.index("-r") + 1
                Path(cmd[raw_idx]).write_bytes(op_bytes)

                class _Proc:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return _Proc()

            with (
                patch("cktir.sim.shutil.which", return_value="/usr/bin/ngspice"),
                patch("cktir.sim.subprocess.run", side_effect=_fake_run),
            ):
                res_short = run_simulation(design, mode="short", work_dir=work, dc_op_out=sidecar_out)
                self.assertTrue(res_short.ok)
                self.assertIn(".ac dec 5 1k 100meg", res_short.netlist_path.read_text(encoding="utf-8"))
                self.assertTrue(sidecar_out.is_file())
                sidecar_data = json.loads(sidecar_out.read_text(encoding="utf-8"))
                self.assertEqual(sidecar_data["$schema"], "cktir/dc_op/v0.1")
                self.assertEqual(sidecar_data["module"], "TB_RC_LOWPASS")
                self.assertAlmostEqual(sidecar_data["nodes"]["out"], 1.0)
                self.assertEqual(len(sidecar_data["source_sha256"]), 64)

    def test_cli_sim_dry_run_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            rc = cli_main(
                [
                    "sim",
                    "--mode",
                    "dry-run",
                    "--work-dir",
                    tmpdir,
                    "--json",
                    str(ROOT / "examples" / "rc_lowpass.ckt.jsonc"),
                ]
            )
            self.assertEqual(rc, 0)



    @unittest.skipUnless(shutil.which("ngspice"), "ngspice not installed")
    def test_real_ngspice_closed_loop_sim_audit_and_render(self) -> None:
        from cktir import audit_dc_op_soa, compile_schematic

        tb_design = load_design(ROOT / "examples" / "tb_diff_ac.ckt.json")
        dut_design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            work = Path(tmpdir) / "sim"
            sidecar = Path(tmpdir) / "diff.dc_op.json"
            res = run_simulation(tb_design, mode="full", work_dir=work, dc_op_out=sidecar)
            self.assertTrue(res.ok, res.message)
            self.assertIn("Operating Point", res.plots)
            self.assertIn("AC Analysis", res.plots)
            self.assertTrue(sidecar.is_file())

            # Automatically audit all 5 MOSFETs of DIFF_STAGE using real ngspice DC OP
            report = audit_dc_op_soa(dut_design.root, res.dc_op_nodes, pdk="sky130", instance_prefix="X_DUT")
            self.assertTrue(report.ok, report.to_dict())
            self.assertEqual(len(report.rows), 5)
            self.assertEqual(report.missing_nodes, [])

            # Render annotated SVG using real ngspice DC OP voltages (when schematic plugin installed)
            from cktir import list_schematic_compilers

            if list_schematic_compilers():
                compiled = compile_schematic(dut_design.root, dc_op=res.dc_op_nodes, instance_prefix="X_DUT")
                self.assertEqual(compiled.metrics.device_overlaps, 0)
                self.assertIn("0.32V", compiled.svg)
                self.assertIn("0.90V", compiled.svg)
                self.assertIn("0.65V", compiled.svg)


if __name__ == "__main__":
    unittest.main()
