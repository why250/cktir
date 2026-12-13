"""Unit tests for CktIR v1.1 transactional edit kernel, compact motif index, and anti-bloat MCP."""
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
    build_design_index,
    format_index_text,
    handle_jsonrpc_request,
    load_design,
    transact_edits,
)


class TestV11TransactAndAntiBloat(unittest.TestCase):
    def test_index_includes_compact_motif_tags(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        entries = build_design_index(design)
        self.assertEqual(len(entries), 1)
        self.assertTrue(any(tag.startswith("diff_pair(") for tag in entries[0].motifs))
        self.assertTrue(any(tag.startswith("current_mirror(") for tag in entries[0].motifs))
        text = format_index_text(entries)
        self.assertIn("motifs=[", text)

    def test_transact_dry_run_commit_and_stale_merkle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "diff_stage.ckt.json"
            shutil.copy(ROOT / "examples" / "diff_stage.ckt.json", target)

            initial_merkle = build_design_index(load_design(target))[0].merkle_hash
            ops = [
                {"op": "set_device", "ref": "M3", "updates": {"w": "12u"}},
                {"op": "rename_net", "old_net": "N1", "new_net": "MID_MIRROR"},
            ]

            # 1. Dry run previews diff and new Merkle without modifying file
            dry = transact_edits(target, ops, expected_merkle=initial_merkle[:12], dry_run=True)
            self.assertTrue(dry.ok, dry.to_dict())
            self.assertFalse(dry.applied)
            self.assertTrue(dry.dry_run)
            self.assertIn("M4", dry.synced_match_devices)
            self.assertNotEqual(dry.new_merkle, initial_merkle)
            self.assertIn("N1", target.read_text(encoding="utf-8"))

            # 2. Commit applies atomically and updates Merkle
            committed = transact_edits(target, ops, expected_merkle=initial_merkle[:12], dry_run=False)
            self.assertTrue(committed.ok, committed.to_dict())
            self.assertTrue(committed.applied)
            self.assertEqual(committed.new_merkle, dry.new_merkle)
            updated_text = target.read_text(encoding="utf-8")
            self.assertIn("MID_MIRROR", updated_text)
            self.assertNotIn("(N1 ", updated_text)

            # 3. Replaying with stale Merkle hash is rejected atomically
            stale = transact_edits(target, ops, expected_merkle=initial_merkle[:12])
            self.assertFalse(stale.ok)
            self.assertFalse(stale.applied)
            self.assertEqual(stale.error_code, "STALE_REVISION")

    def test_transact_aggregates_op_errors_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "diff_stage.ckt.json"
            shutil.copy(ROOT / "examples" / "diff_stage.ckt.json", target)
            before = target.read_text(encoding="utf-8")

            bad_ops = [
                {"op": "set_device", "ref": "M_MISSING", "updates": {"w": "10u"}},
                {"op": "rename_net", "old_net": "VDD", "new_net": "VDD2"},
                {"op": "unknown_op"},
            ]
            res = transact_edits(target, bad_ops)
            self.assertFalse(res.ok)
            self.assertFalse(res.applied)
            self.assertEqual(res.error_code, "OP_VALIDATION_FAILED")
            self.assertEqual(len(res.issues), 3)
            self.assertEqual([i.op_index for i in res.issues], [0, 1, 2])
            self.assertEqual(target.read_text(encoding="utf-8"), before)

    def test_mcp_transact_and_antibloat_output_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            target = tmp / "diff_stage.ckt.json"
            shutil.copy(ROOT / "examples" / "diff_stage.ckt.json", target)
            kernel = WorkbenchKernel(state_dir=tmp / ".cktir_state")

            merkle = build_design_index(load_design(target))[0].merkle_hash
            resp = handle_jsonrpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "cktir_transact",
                        "arguments": {
                            "file": str(target),
                            "expected_merkle": merkle[:12],
                            "ops": [{"op": "set_device", "ref": "M5", "updates": {"w": "40u"}}],
                        },
                    },
                },
                kernel,
            )
            assert resp is not None
            payload = json.loads(resp["result"]["content"][0]["text"])
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["applied"])
            self.assertTrue(kernel.ledger_path.is_file())

            # Anti-bloat: netlist and render_svg write to output_path and omit raw text/svg
            net_out = tmp / "out" / "diff.sp"
            net_resp = handle_jsonrpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {
                        "name": "cktir_netlist",
                        "arguments": {"file": str(target), "output_path": str(net_out)},
                    },
                },
                kernel,
            )
            assert net_resp is not None
            net_payload = json.loads(net_resp["result"]["content"][0]["text"])
            self.assertNotIn("netlist", net_payload)
            self.assertTrue(net_out.is_file())
            self.assertGreater(net_payload["bytes"], 0)

            svg_out = tmp / "out" / "diff.svg"
            svg_resp = handle_jsonrpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {
                        "name": "cktir_render_svg",
                        "arguments": {"file": str(target), "output_path": str(svg_out)},
                    },
                },
                kernel,
            )
            from cktir import list_schematic_compilers

            assert svg_resp is not None
            if list_schematic_compilers():
                svg_payload = json.loads(svg_resp["result"]["content"][0]["text"])
                self.assertNotIn("svg", svg_payload)
                self.assertTrue(svg_out.is_file())
                self.assertIn("<svg ", svg_out.read_text(encoding="utf-8"))
            else:
                self.assertEqual(svg_resp["error"]["code"], -32002)

    def test_transact_and_rename_net_work_on_hierarchical_imported_module(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            shutil.copy(ROOT / "examples" / "diff_stage.ckt.json", tmp / "diff_stage.ckt.json")
            opamp_path = tmp / "two_stage_opamp.ckt.json"
            shutil.copy(ROOT / "examples" / "two_stage_opamp.ckt.json", opamp_path)

            res = transact_edits(
                opamp_path,
                [
                    {"op": "set_device", "ref": "R_C", "updates": {"value": "2k"}},
                    {"op": "rename_net", "old_net": "STG1_OUT", "new_net": "V_INT"},
                ],
            )
            self.assertTrue(res.ok, res.to_dict())
            self.assertTrue(res.applied)
            reloaded = load_design(opamp_path)
            self.assertTrue(reloaded.ok)
            self.assertEqual(reloaded.root.instances["X_STG1"].pin_bindings["OUT"], "V_INT")


if __name__ == "__main__":
    unittest.main()
