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


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_multi_param_optimize_specs_two_stage_miller_ota(tmp_path: Path) -> None:
    """PR-4 (v2.4.4): Multi-parameter coordinate descent converges on a 2-stage Miller OTA (W_IN, W_OUT, C_COMP)."""
    from cktir.erc import lint_design

    ota_tb = tmp_path / "tb_miller_ota.ckt.json"
    ota_tb.write_text(
        json.dumps(
            {
                "$schema": "cktir/v0.2",
                "module": "TB_MILLER_OTA_OPT",
                "kind": "testbench",
                "params": {
                    "W_IN": "4u",
                    "W_OUT": "8u",
                    "C_COMP": "0.1p",
                    "R_COMP": "1k",
                },
                "devices": {
                    "V_DD": "vsrc.dc (VDD 0) 1.8",
                    "V_BIAS": "vsrc.dc (VBIAS 0) 0.65",
                    "V_CM": "vsrc.dc (VCM 0) 0.9",
                    "V_INP": "vsrc.ac (INP VCM) dc=0 ac=0.5",
                    "V_INM": "vsrc.ac (INM_SRC VCM) dc=0 ac=-0.5",
                    "C_INM": "cap (INM INM_SRC) 1",
                    "R_FB": "res (VOUT INM) 1G",
                    "M1": "nmos (N1 INM TAIL B=0) w={W_IN} l=180n",
                    "M2": "nmos (STG1 INP TAIL B=0) w={W_IN} l=180n",
                    "M3": "pmos (N1 N1 VDD B=VDD) w=10u l=300n",
                    "M4": "pmos (STG1 N1 VDD B=VDD) w=10u l=300n",
                    "M5": "nmos (TAIL VBIAS 0 B=0) w=30u l=500n m=2",
                    "M6": "pmos (VOUT STG1 VDD B=VDD) w={2 * W_OUT} l=180n nf=4",
                    "M7": "nmos (VOUT VBIAS 0 B=0) w={W_OUT} l=500n m=2",
                    "R_C": "res (STG1 N_M) {R_COMP}",
                    "C_C": "cap (N_M VOUT) {C_COMP}",
                    "C_L": "cap (VOUT 0) 2p",
                },
                "constraints": {
                    "match": [["M1", "M2"], ["M3", "M4"]],
                },
                "sim": {
                    "models": [
                        "nmos nmos level=14 toxe=3.0e-9 vth0=0.45 u0=0.045 ndep=1e17",
                        "pmos pmos level=14 toxe=3.0e-9 vth0=-0.48 u0=0.015 ndep=1e17",
                    ],
                    "analyses": [
                        {"type": "op"},
                        {"type": "ac", "start": "1", "stop": "1G", "ppd": 20},
                    ],
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    kernel = WorkbenchKernel(state_dir=tmp_path / "wb_ota")
    req = {
        "jsonrpc": "2.0",
        "id": 104,
        "method": "tools/call",
        "params": {
            "name": "cktir_optimize_specs",
            "arguments": {
                "file": str(ota_tb),
                "param_specs": [
                    {"name": "W_IN", "lo": 4e-6, "hi": 60e-6, "log_space": True, "rel_step": 0.35},
                    {"name": "W_OUT", "lo": 8e-6, "hi": 120e-6, "log_space": True, "rel_step": 0.35},
                    {"name": "C_COMP", "lo": 0.1e-12, "hi": 5e-12, "log_space": True, "rel_step": 0.35},
                ],
                "method": "coordinate",
                "max_evals": 12,
                "out_node": "vout",
                "specs": [
                    {"name": "dc_gain_db", "condition": ">= 35", "unit": "dB"},
                    {"name": "ugbw_hz", "condition": ">= 2meg", "unit": "Hz"},
                    {"name": "phase_margin_deg", "condition": ">= 50", "unit": "deg"},
                ],
                "work_dir": str(tmp_path / "ota_opt_sim"),
            },
        },
    }
    resp = handle_jsonrpc_request(req, kernel=kernel)
    assert resp is not None
    raw_text = resp["result"]["content"][0]["text"]
    assert len(raw_text) < 6000  # Compact MCP receipt (< 1.5k tokens)
    payload = json.loads(raw_text)
    assert payload["ok"] is True, payload
    assert payload["converged"] is True
    assert payload["method"] == "coordinate"
    assert payload["evals"] <= 12
    assert set(payload["best_params"].keys()) == {"W_IN", "W_OUT", "C_COMP"}
    assert all(s["judgment"] == "pass" for s in payload["spec_summary"])

    # Verify constraints.match and static ERC invariants hold after transact_edits updates
    final_design = load_design(ota_tb)
    assert final_design.ok, final_design.diagnostics
    erc_errs = [d for d in lint_design(final_design) if d.severity == "error"]
    assert erc_errs == [], erc_errs

    # Also exercise nelder_mead method on a 2-parameter RC filter
    rc_nm = tmp_path / "rc_nm.ckt.json"
    rc_nm.write_text(
        json.dumps(
            {
                "$schema": "cktir/v0.2",
                "module": "TB_RC_NM",
                "kind": "testbench",
                "params": {"R1_VAL": "1k", "C1_VAL": "10p"},
                "devices": {
                    "V_IN": "vsrc.ac (IN 0) dc=1.0 ac=1",
                    "R1": "res (IN OUT) {R1_VAL}",
                    "C1": "cap (OUT 0) {C1_VAL}",
                },
                "sim": {"analyses": [{"type": "op"}, {"type": "ac", "start": "1k", "stop": "100meg", "ppd": 15}]},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    nm_res = kernel.optimize_specs(
        rc_nm,
        param_specs=[
            {"name": "R1_VAL", "lo": 500.0, "hi": 20000.0, "log_space": True, "rel_step": 0.3},
            {"name": "C1_VAL", "lo": 10e-12, "hi": 500e-12, "log_space": True, "rel_step": 0.3},
        ],
        method="nelder_mead",
        max_evals=12,
        out_node="out",
        in_node="in",
        specs=[
            {"name": "bw_3db_hz", "condition": "<= 500k", "unit": "Hz"},
            {"name": "dc_gain_db", "condition": ">= -0.5", "unit": "dB"},
        ],
        work_dir=tmp_path / "rc_nm_sim",
    )
    assert nm_res["converged"] is True, nm_res
    assert nm_res["method"] == "nelder_mead"
    assert nm_res["evals"] <= 12
