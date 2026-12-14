"""CI regression tests for the 5T OTA MCP JSON-RPC walkthrough (v4.4.1 M1)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
WALKTHROUGH_SCRIPT = REPO_ROOT / "examples" / "mcp_5t_ota_walkthrough" / "run_walkthrough.py"


def _load_walkthrough_module() -> Any:
    spec = importlib.util.spec_from_file_location("mcp_5t_ota_walkthrough", WALKTHROUGH_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_mcp_walkthrough_protocol_without_sim(tmp_path: Path) -> None:
    mod = _load_walkthrough_module()
    result = mod.run_walkthrough(tmp_path, with_sim=False, with_render=False)

    assert result["protocol_version"] == "2024-11-05"
    assert result["tool_count"] >= 22
    assert result["index_modules"] == 2
    assert result["index_bytes"] > 0
    assert result["netlist_bytes"] > 0
    assert result["validation_ok"] is True
    assert result["sim_metrics"] is None
    assert result["svg_written"] is False
    assert result["steps"] == [
        "initialize",
        "tools/list",
        "cktir_index",
        "cktir_validate",
        "cktir_size_loop",
        "cktir_netlist",
    ]
    # Verify tracked repository example files were not mutated; copies live in tmp_path.
    assert (tmp_path / "tb_diff_ac.sp").exists()
    assert (tmp_path / "diff_stage.ckt.json").exists()


@pytest.mark.sim
def test_mcp_walkthrough_closed_loop_with_ngspice(tmp_path: Path) -> None:
    mod = _load_walkthrough_module()
    result = mod.run_walkthrough(tmp_path, with_sim=True, with_render=False)

    assert result["validation_ok"] is True
    assert result["tool_count"] >= 22
    metrics = result["sim_metrics"]
    assert isinstance(metrics, dict)
    ac = metrics.get("ac") or {}
    assert ac.get("dc_gain_db") is not None and ac["dc_gain_db"] > 20.0
    assert ac.get("bw_3db_hz") is not None and ac["bw_3db_hz"] > 1e5
    assert "cktir_sim" in result["steps"]
    assert "cktir_measure" in result["steps"]
