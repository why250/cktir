"""Unit tests for CktIR v1.0 gm/Id sizing, SOA audit, WorkbenchKernel, MCP server, and Web Viewer."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    WorkbenchKernel,
    audit_dc_op_soa,
    handle_jsonrpc_request,
    load_design,
    size_mosfet_gmid,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestV10WorkbenchGmidMcp(unittest.TestCase):
    def test_gmid_sizing_helper_and_cli(self) -> None:
        r_strong = size_mosfet_gmid(kind="nmos", gm_over_id=8.0, id_a=100e-6, l_m=180e-9, pdk="sky130")
        r_weak = size_mosfet_gmid(kind="nmos", gm_over_id=16.0, id_a=100e-6, l_m=180e-9, pdk="sky130")
        # Higher gm/Id -> lower J_D -> larger required width W
        self.assertGreater(r_weak.w_m, r_strong.w_m)
        self.assertGreaterEqual(r_weak.recommended_nf, 1)
        self.assertAlmostEqual(r_strong.gm_s, 8.0 * 100e-6)

        rc = cli_main(["size", "--kind", "nmos", "--gmid", "12", "--id", "100u", "--l", "180n", "--json"])
        self.assertEqual(rc, 0)

    def test_soa_and_saturation_margin_audit(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        # Healthy bias point: all 5 MOSFETs in saturation within 1.8V SOA
        healthy_op = {"VDD": 1.8, "VSS": 0.0, "INP": 0.9, "INM": 0.9, "VBIAS": 0.7, "TAIL": 0.35, "N1": 1.15, "OUT": 1.15}
        rep_ok = audit_dc_op_soa(design.root, healthy_op, pdk="sky130")
        self.assertTrue(rep_ok.ok, rep_ok.to_dict())
        self.assertEqual(len(rep_ok.rows), 5)
        self.assertTrue(all(r.region == "saturation" for r in rep_ok.rows))

        # Faulty bias point: VDD=2.5V (SOA violation) & TAIL=0.05V (M5 in triode)
        bad_op = {"VDD": 2.5, "VSS": 0.0, "INP": 0.9, "INM": 0.9, "VBIAS": 0.85, "TAIL": 0.05, "N1": 1.5, "OUT": 2.2}
        rep_bad = audit_dc_op_soa(design.root, bad_op, pdk="sky130")
        self.assertFalse(rep_bad.ok)
        all_issues = " ".join(issue for r in rep_bad.rows for issue in r.issues)
        self.assertIn("SOA_OVER_VOLTAGE", all_issues)
        self.assertIn("LOW_SAT_MARGIN", all_issues)

        with tempfile.TemporaryDirectory() as tmpdir:
            op_file = Path(tmpdir) / "diff.dc_op.json"
            op_file.write_text(json.dumps({"nodes": healthy_op}), encoding="utf-8")
            self.assertEqual(cli_main(["audit", str(ROOT / "examples" / "diff_stage.ckt.json"), "--dc-op", str(op_file)]), 0)

    def test_workbench_kernel_three_zone_trash_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            proj_file = tmp / "project" / "diff.ckt.json"
            proj_file.parent.mkdir(parents=True)
            shutil.copy(ROOT / "examples" / "diff_stage.ckt.json", proj_file)

            kernel = WorkbenchKernel(state_dir=tmp / ".cktir_state")
            trashed = kernel.soft_delete(proj_file)
            self.assertFalse(proj_file.exists())
            self.assertTrue(trashed.is_file())

            restored = kernel.restore_from_trash(trashed)
            self.assertEqual(restored, proj_file.resolve())
            self.assertTrue(proj_file.is_file())
            self.assertTrue(kernel.ledger_path.is_file())

    def test_mcp_server_jsonrpc_and_web_viewer_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            kernel = WorkbenchKernel(state_dir=Path(tmpdir) / ".cktir_state")

            init_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, kernel)
            assert init_resp is not None
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "cktir-mcp")

            list_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, kernel)
            assert list_resp is not None
            tool_names = {t["name"] for t in list_resp["result"]["tools"]}
            self.assertIn("cktir_validate", tool_names)
            self.assertIn("cktir_svs", tool_names)
            self.assertIn("cktir_audit_soa", tool_names)
            self.assertIn("cktir_render_svg", tool_names)
            self.assertIn("cktir_size_gmid", tool_names)

            call_resp = handle_jsonrpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "cktir_validate",
                        "arguments": {"file": str(ROOT / "examples" / "diff_stage.ckt.json"), "strict": True},
                    },
                },
                kernel,
            )
            assert call_resp is not None
            payload = json.loads(call_resp["result"]["content"][0]["text"])
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["root"], "DIFF_STAGE")

            from cktir import list_schematic_compilers
            if list_schematic_compilers():
                from cktir_flow.viewer import build_viewer_html
                html = build_viewer_html(ROOT / "examples" / "diff_stage.ckt.json", kernel)
                self.assertIn("<svg ", html)
                self.assertIn("CktIR Workbench", html)
                self.assertIn("DIFF_STAGE", html)


if __name__ == "__main__":
    unittest.main()
