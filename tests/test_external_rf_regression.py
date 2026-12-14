"""Offline positive and negative tests for external_rf per-case regression gate (R3)."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
EXT_RF_DIR = REPO_ROOT / "benchmarks" / "external_rf"
if str(EXT_RF_DIR) not in sys.path:
    sys.path.insert(0, str(EXT_RF_DIR))

from check_regression import check  # noqa: E402
from check_regression import main as reg_main  # noqa: E402


def _make_baseline_report(baseline: dict[str, Any]) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = []
    for tid, spec in baseline["tasks"].items():
        pex_status = spec["pex_status"]
        pex_reason = spec["pex_reason"]
        pex_bound = True if pex_status == "verified" else (False if pex_status == "interface_mismatch" else None)
        passed = pex_status != "interface_mismatch"
        tasks.append(
            {
                "task_id": tid,
                "module": tid.upper(),
                "suite": "external_rf",
                "skipped": False,
                "import_complete": True,
                "erc_ok": True,
                "motifs_ok": True,
                "svs_clean": True,
                "render_status": spec["render_status"],
                "hard_gates_passed": None,
                "layout_score": None,
                "distant_net_stubs": None,
                "pex_bound": pex_bound,
                "pex_status": pex_status,
                "pex_reason": pex_reason,
                "iterations": 1,
                "passed": passed,
            }
        )
    pass_cnt = sum(1 for t in tasks if t["passed"])
    return {
        "$schema": "cktir/bench_report/v2",
        "suite": "external_rf",
        "solver": "grid",
        "compiler": "default",
        "skip_render": True,
        "k": 1,
        "task_count": len(tasks),
        "metrics": {
            "pass_at_1": round(pass_cnt / len(tasks), 4),
            "pass_at_k": round(pass_cnt / len(tasks), 4),
            "median_iterations": 1.0,
            "render_measured": 0,
            "render_passed": 0,
            "render_skipped": len(tasks),
            "hard_gate_pass_rate": None,
            "svs_clean_rate": 1.0,
            "mcp_token_budget": 80.0,
        },
        "tasks": tasks,
    }


def test_r3_regression_gate_accepts_baseline_and_recovery_and_rejects_mutations(tmp_path: Path) -> None:
    baseline = json.loads((EXT_RF_DIR / "regression-baseline.json").read_text(encoding="utf-8"))
    manifest = json.loads((EXT_RF_DIR / "sources.json").read_text(encoding="utf-8"))

    # 1. Exact pinned 15/22 baseline passes with bench_exit=1
    rep = _make_baseline_report(baseline)
    assert check(rep, baseline, manifest, bench_exit=1) == []
    rep_path = tmp_path / "rf.json"
    md_path = tmp_path / "rf.md"
    rep_path.write_text(json.dumps(rep), encoding="utf-8")
    assert reg_main(["--report", str(rep_path), "--bench-exit", "1", "--markdown", str(md_path)]) == 0
    assert md_path.is_file() and "N/A (0/0)" in md_path.read_text(encoding="utf-8")

    # 2. Synthetic 16/22 recovery passes; 22/22 recovery requires bench_exit=0
    rep16 = copy.deepcopy(rep)
    for t in rep16["tasks"]:
        if t["task_id"] == "sg13g2_lc_vco_noind":
            t.update({"pex_status": "verified", "pex_bound": True, "pex_reason": None, "passed": True})
    assert check(rep16, baseline, manifest, bench_exit=1) == []

    rep22 = copy.deepcopy(rep)
    for t in rep22["tasks"]:
        if t["pex_status"] == "interface_mismatch":
            t.update({"pex_status": "verified", "pex_bound": True, "pex_reason": None, "passed": True})
    assert check(rep22, baseline, manifest, bench_exit=0) == []
    assert check(rep22, baseline, manifest, bench_exit=1) != []

    # 3. 14/22 SSPD regression fails
    rep14 = copy.deepcopy(rep)
    for t in rep14["tasks"]:
        if t["task_id"] == "sky130_serdes_sspd_5g":
            t.update({"pex_status": "interface_mismatch", "pex_bound": False, "pex_reason": "port_order_mismatch", "passed": False})
    assert check(rep14, baseline, manifest, bench_exit=1) != []

    # 4. Equal-count 15/22 swap (one allowed recovers, SSPD regresses) fails
    rep_swap = copy.deepcopy(rep16)
    for t in rep_swap["tasks"]:
        if t["task_id"] == "sky130_serdes_sspd_5g":
            t.update({"pex_status": "interface_mismatch", "pex_bound": False, "pex_reason": "port_order_mismatch", "passed": False})
    assert check(rep_swap, baseline, manifest, bench_exit=1) != []

    # 5. Duplicate ID and absent ID fail
    rep_dup = copy.deepcopy(rep)
    rep_dup["tasks"][-1]["task_id"] = rep_dup["tasks"][0]["task_id"]
    assert check(rep_dup, baseline, manifest, bench_exit=1) != []

    rep_missing = copy.deepcopy(rep)
    rep_missing["tasks"].pop()
    assert check(rep_missing, baseline, manifest, bench_exit=1) != []

    # 6. Reason change on an allowed task fails
    rep_reason = copy.deepcopy(rep)
    for t in rep_reason["tasks"]:
        if t["task_id"] == "sg13g2_charge_pump":
            t["pex_reason"] = "port_order_mismatch"
    assert check(rep_reason, baseline, manifest, bench_exit=1) != []

    # 7. Unrelated ERC failure on an allowed task fails
    rep_erc = copy.deepcopy(rep)
    for t in rep_erc["tasks"]:
        if t["task_id"] == "sg13g2_charge_pump":
            t["erc_ok"] = False
    assert check(rep_erc, baseline, manifest, bench_exit=1) != []

    # 8. Simulated crash (bench_exit=2) fails; missing/malformed report returns exit 2
    assert check(rep, baseline, manifest, bench_exit=2) != []
    assert reg_main(["--report", str(tmp_path / "does_not_exist.json"), "--bench-exit", "1"]) == 2
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    assert reg_main(["--report", str(bad_json), "--bench-exit", "1"]) == 2
