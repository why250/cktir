"""v2.3 regression tests: parallel Monte Carlo yield analysis and closed-loop multi-iteration spec optimizer."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from cktir.cli import main as cli_main
from cktir.mcp_server import handle_jsonrpc_request
from cktir.parser import load_design
from cktir.sim import ParamSpread, run_monte_carlo
from cktir.workbench import WorkbenchKernel

REPO_ROOT = Path(__file__).resolve().parents[1]
RC_LP_PATH = REPO_ROOT / "examples" / "rc_lowpass.ckt.jsonc"


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_parallel_monte_carlo_reproducibility_and_yield(tmp_path: Path) -> None:
    design = load_design(RC_LP_PATH)
    assert design.ok

    spreads = [ParamSpread(name="R_BASE", nominal=1000.0, rel_sigma=0.10)]
    specs = [{"name": "bw_3db_hz", "condition": ">= 500k", "unit": "Hz"}]

    res1 = run_monte_carlo(
        design,
        spreads,
        n_runs=6,
        seed=42,
        out_node="out",
        in_node="in",
        specs=specs,
        work_dir=tmp_path / "mc1",
        max_workers=3,
    )
    res2 = run_monte_carlo(
        design,
        spreads,
        n_runs=6,
        seed=42,
        out_node="out",
        in_node="in",
        specs=specs,
        work_dir=tmp_path / "mc2",
        max_workers=3,
    )
    assert res1.ok is True
    assert res1.completed_runs == 6
    assert res1.to_dict() == res2.to_dict()
    assert "bw_3db_hz" in res1.metric_stats
    bw = res1.metric_stats["bw_3db_hz"]
    assert bw.count == 6
    assert bw.std > 0.0
    assert bw.min_val <= bw.p05 <= bw.p50 <= bw.p95 <= bw.max_val
    assert 0.0 <= res1.yield_pct <= 100.0


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_cli_mc_smoke(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = cli_main(
        [
            "mc",
            str(RC_LP_PATH),
            "--spread",
            "R_BASE=1k:0.08",
            "--runs",
            "4",
            "--seed",
            "7",
            "--out",
            "out",
            "--in",
            "in",
            "--work-dir",
            str(tmp_path / "cli_mc"),
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["completed_runs"] == 4
    assert payload["metric_stats"]["bw_3db_hz"]["std"] > 0.0


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_mcp_closed_loop_optimize_specs(tmp_path: Path) -> None:
    rc_json = tmp_path / "rc_opt.ckt.json"
    rc_json.write_text(
        json.dumps(
            {
                "$schema": "cktir/v0.2",
                "module": "TB_RC_OPT",
                "kind": "testbench",
                "params": {"R_BASE": "1k", "R_EFF": "{2 * R_BASE}", "C_VAL": "100p"},
                "devices": {
                    "V_IN": "vsrc.ac (IN 0) dc=1.0 ac=1",
                    "R1": "res (IN OUT) {R_EFF}",
                    "C1": "cap (OUT 0) {C_VAL}",
                },
                "sim": {
                    "analyses": [
                        {"type": "op"},
                        {"type": "ac", "start": "1k", "stop": "100meg", "ppd": 20},
                    ]
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    kernel = WorkbenchKernel(state_dir=tmp_path / "wb")
    req = {
        "jsonrpc": "2.0",
        "id": 99,
        "method": "tools/call",
        "params": {
            "name": "cktir_optimize_specs",
            "arguments": {
                "file": str(rc_json),
                "param_name": "R_BASE",
                "lo": 500.0,
                "hi": 10000.0,
                "out_node": "out",
                "in_node": "in",
                "specs": [
                    {"name": "bw_3db_hz", "condition": ">= 150k", "unit": "Hz"},
                    {"name": "bw_3db_hz", "condition": "<= 450k", "unit": "Hz"},
                ],
                "max_iters": 6,
                "work_dir": str(tmp_path / "opt_sim"),
            },
        },
    }
    # Note: distinct spec names in evaluate_specs; use bw_3db_hz <= 450k + dc_gain_db >= -1
    req["params"]["arguments"]["specs"] = [
        {"name": "bw_3db_hz", "condition": "<= 400k", "unit": "Hz"},
        {"name": "dc_gain_db", "condition": ">= -0.5", "unit": "dB"},
    ]
    resp = handle_jsonrpc_request(req, kernel=kernel)
    assert resp is not None
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["ok"] is True, payload
    assert payload["converged"] is True
    assert payload["iterations"] <= 6
    assert payload["best_value"] is not None
