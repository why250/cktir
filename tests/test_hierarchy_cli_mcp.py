"""Tests for Wave 2 (PR-2): cktir refactor-hierarchy CLI, MCP tool, and top-level exports."""
from __future__ import annotations

import json
from pathlib import Path

import cktir
from cktir.cli import main as cli_main
from cktir.mcp_server import handle_jsonrpc_request


def _write_two_inv_chain(path: Path) -> Path:
    doc = {
        "$schema": "cktir/v0.2",
        "module": "INV_CHAIN",
        "kind": "module",
        "ports": {"IN": "in", "OUT": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "MP1": "pmos.lv (MID IN VDD B=VDD) W=2u L=150n",
            "MN1": "nmos.lv (MID IN VSS B=VSS) W=1u L=150n",
            "MP2": "pmos.lv (OUT MID VDD B=VDD) W=2u L=150n",
            "MN2": "nmos.lv (OUT MID VSS B=VSS) W=1u L=150n",
        },
        "constraints": {"match": [["MP1", "MN1"]]},
    }
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return path


def test_top_level_hierarchy_exports() -> None:
    for sym in (
        "HIERARCHY_PLAN_SCHEMA",
        "HierarchyGroup",
        "HierarchyPlan",
        "HierarchyRefactorResult",
        "extract_hierarchy",
        "suggest_hierarchy_plan",
    ):
        assert hasattr(cktir, sym), f"Missing top-level export: {sym}"
        assert sym in cktir.__all__


def test_cli_refactor_hierarchy_suggest_and_execute_with_svs(tmp_path: Path, capsys) -> None:
    src = _write_two_inv_chain(tmp_path / "inv_chain.ckt.json")
    plan_file = tmp_path / "plan.json"

    rc_sug = cli_main(["refactor-hierarchy", str(src), "--suggest", "-o", str(plan_file)])
    assert rc_sug == 0
    capsys.readouterr()
    plan_dict = json.loads(plan_file.read_text(encoding="utf-8"))
    assert plan_dict["schema"] == cktir.HIERARCHY_PLAN_SCHEMA
    assert plan_dict["root_module"] == "INV_CHAIN"
    assert len(plan_dict["groups"]) >= 1

    # Explicit deduplicated plan: 2 identical inverters -> 1 child module + 2 instances
    explicit_plan = {
        "schema": cktir.HIERARCHY_PLAN_SCHEMA,
        "root_module": "INV_CHAIN",
        "deduplicate_isomorphic": True,
        "groups": [
            {"name": "inv_a", "module_type": "INV_CELL", "devices": ["MP1", "MN1"], "instance_name": "XINV1"},
            {"name": "inv_b", "module_type": "INV_CELL", "devices": ["MP2", "MN2"], "instance_name": "XINV2"},
        ],
    }
    explicit_path = tmp_path / "explicit_plan.json"
    explicit_path.write_text(json.dumps(explicit_plan, indent=2), encoding="utf-8")
    out_dir = tmp_path / "out_cli"

    rc = cli_main(["refactor-hierarchy", str(src), "--plan", str(explicit_path), "-o", str(out_dir), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["svs_verified"] is True
    assert payload["extracted_modules"] == ["INV_CELL"]
    assert payload["deduplicated_types"] == {"INV_CELL": ["XINV1", "XINV2"]}

    reloaded = cktir.load_design(out_dir / "inv_chain.ckt.json")
    assert reloaded.ok, [d.to_dict() for d in reloaded.diagnostics]
    assert len(reloaded.root.devices) == 0
    assert sorted(reloaded.root.instances) == ["XINV1", "XINV2"]
    assert "INV_CELL" in reloaded.modules
    svs = cktir.check_svs(cktir.load_design(src), reloaded, allow_port_rename=False)
    assert svs.equivalent, svs.mismatches


def test_mcp_refactor_hierarchy_suggest_execute_and_error(tmp_path: Path) -> None:
    src = _write_two_inv_chain(tmp_path / "inv_chain.ckt.json")

    # 1. suggest_only=True
    resp_sug = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "cktir_refactor_hierarchy",
                "arguments": {"design_path": str(src), "suggest_only": True},
            },
        }
    )
    assert resp_sug is not None and "result" in resp_sug
    sug_payload = json.loads(resp_sug["result"]["content"][0]["text"])
    assert sug_payload["ok"] is True
    assert sug_payload["plan"]["root_module"] == "INV_CHAIN"

    # 2. Inline JSON plan + output_dir
    plan_str = json.dumps(
        {
            "schema": cktir.HIERARCHY_PLAN_SCHEMA,
            "root_module": "INV_CHAIN",
            "deduplicate_isomorphic": True,
            "groups": [
                {"name": "inv1", "devices": ["MP1", "MN1"], "instance_name": "XI1"},
                {"name": "inv2", "devices": ["MP2", "MN2"], "instance_name": "XI2"},
            ],
        }
    )
    out_dir = tmp_path / "out_mcp"
    resp_run = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cktir_refactor_hierarchy",
                "arguments": {"design_path": str(src), "plan_json": plan_str, "output_dir": str(out_dir)},
            },
        }
    )
    assert resp_run is not None and "result" in resp_run
    run_payload = json.loads(resp_run["result"]["content"][0]["text"])
    assert run_payload["svs_verified"] is True
    assert len(run_payload["extracted_modules"]) == 1
    assert len(run_payload["written_files"]) == 2
    reloaded = cktir.load_design(out_dir / "inv_chain.ckt.json")
    assert reloaded.ok
    assert cktir.check_svs(cktir.load_design(src), reloaded, allow_port_rename=False).equivalent

    # 3. Invalid plan returns JSON-RPC error
    bad_plan = json.dumps(
        {
            "schema": cktir.HIERARCHY_PLAN_SCHEMA,
            "root_module": "INV_CHAIN",
            "groups": [{"name": "bad", "devices": ["M_NONEXISTENT"]}],
        }
    )
    resp_err = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "cktir_refactor_hierarchy",
                "arguments": {"design_path": str(src), "plan_json": bad_plan},
            },
        }
    )
    assert resp_err is not None and "error" in resp_err
    assert resp_err["error"]["code"] == -32000
