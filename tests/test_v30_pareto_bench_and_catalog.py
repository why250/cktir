"""v3.0 regression tests: PVT+MC Pareto optimizer, cktir bench agent harness, and subcircuit catalog."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from cktir import (
    WorkbenchKernel,
    format_bench_markdown,
    handle_jsonrpc_request,
    query_subcircuit_catalog,
    run_benchmark_suite,
)
from cktir.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"


@pytest.mark.unit
def test_verified_subcircuit_catalog_and_low_token_query(capsys: pytest.CaptureFixture[str]) -> None:
    cat_path = REPO_ROOT / "benchmarks" / "catalog.index.json"
    assert cat_path.is_file()
    raw = json.loads(cat_path.read_text(encoding="utf-8"))
    assert raw["count"] >= 22

    res = query_subcircuit_catalog(cat_path, motif="diff_pair", limit=5)
    assert res["total_catalog"] >= 22
    assert res["returned"] >= 1
    # Verify compact < 500 token budget (~4 chars/token)
    assert len(json.dumps(res)) / 4.0 < 500.0

    rc = cli_main(["catalog", "--suite", "sar_adc", "--limit", "4"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["returned"] == 4

    mcp_resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "cktir_catalog", "arguments": {"query": "strongarm", "limit": 3}},
        }
    )
    payload = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert any("strongarm" in e["id"] for e in payload["entries"])


@pytest.mark.unit
def test_cktir_bench_analog_ip_scoreboard_cli_and_mcp(tmp_path: Path) -> None:
    from cktir import list_schematic_compilers

    skip_render = not bool(list_schematic_compilers())
    report = run_benchmark_suite(suite="analog_ip", k=3, skip_render=skip_render)
    assert report["task_count"] == 12
    assert report["metrics"]["pass_at_1"] == 1.0
    assert report["metrics"]["pass_at_k"] == 1.0
    assert report["$schema"] == "cktir/bench_report/v2"
    assert report["metrics"]["hard_gate_pass_rate"] == (None if skip_render else 1.0)
    assert report["metrics"]["svs_clean_rate"] == 1.0
    assert report["metrics"]["mcp_token_budget"] < 1500.0

    md = format_bench_markdown(report)
    assert "# CktIR Benchmark Scoreboard" in md
    assert "Pass@1:** 100.0%" in md

    out_md = tmp_path / "scoreboard.md"
    cli_args = ["bench", "--suite", "analog_ip", "--format", "markdown", "-o", str(out_md)]
    if skip_render:
        cli_args.append("--skip-render")
    rc = cli_main(cli_args)
    assert rc == 0
    assert out_md.is_file()

    mcp_resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "cktir_bench", "arguments": {"suite": "analog_ip", "k": 1, "skip_render": skip_render}},
        }
    )
    payload = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert payload["metrics"]["pass_at_1"] == 1.0


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_multi_objective_pvt_and_mc_pareto_optimize_specs(tmp_path: Path) -> None:
    dst = tmp_path / "rc_opt.ckt.json"
    rc_doc = {
        "$schema": "cktir/v0.2",
        "module": "TB_RC_OPT",
        "kind": "testbench",
        "params": {"R_LOAD": "1k", "C_LOAD": "1n"},
        "devices": {
            "V1": "vsrc.ac (IN 0) dc=1.0 ac=1",
            "R1": "res (IN OUT) {R_LOAD}",
            "C1": "cap (OUT 0) {C_LOAD}",
        },
        "sim": {"analyses": [{"type": "op"}, {"type": "ac", "start": "1k", "stop": "10meg", "ppd": 10}]},
    }
    dst.write_text(json.dumps(rc_doc, indent=2), encoding="utf-8")

    wb = WorkbenchKernel(state_dir=tmp_path / "state")
    res = wb.optimize_specs(
        dst,
        param_specs=[{"name": "R_LOAD", "lo": 500.0, "hi": 5000.0, "log_space": True, "rel_step": 0.3}],
        out_node="out",
        in_node="in",
        specs=[{"name": "bw_3db_hz", "condition": ">= 50k", "unit": "Hz"}],
        method="grid",
        max_evals=3,
        corners=[{"name": "tt_27", "temp_c": 27.0}, {"name": "hot_85", "temp_c": 85.0}],
        mc_spreads=[{"name": "C_LOAD", "nominal": 1e-9, "rel_sigma": 0.05}],
        mc_runs=2,
        min_yield_pct=50.0,
        pareto=True,
        work_dir=tmp_path / "opt_work",
    )
    assert res["ok"] is True
    assert res["evals"] == 3
    assert len(res["pareto_frontier"]) >= 1
    assert any(h.get("mc_yield_pct") is not None and h["mc_yield_pct"] >= 50.0 for h in res["history"])


@pytest.mark.unit
def test_h2_check_emitted_spice_rejects_injected_faults_and_cli_benchmarks_root(tmp_path: Path) -> None:
    from cktir import emit_netlist, load_design
    from cktir.bench import _check_emitted_spice, query_subcircuit_catalog, run_benchmark_suite

    ota_path = Path(__file__).resolve().parents[1] / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
    design = load_design(ota_path)
    assert design.ok and design.root is not None
    good_deck = emit_netlist(design, backend="spice")
    assert _check_emitted_spice(design, good_deck, tmp_path / "good") is True

    # Fault 1: empty / comment-only deck
    assert _check_emitted_spice(design, "* empty\n.end\n", tmp_path / "empty") is False
    # Fault 2: changed device parameter
    bad_param = good_deck.replace("W_IN=16u", "W_IN=99u", 1)
    assert bad_param != good_deck
    assert _check_emitted_spice(design, bad_param, tmp_path / "param") is False
    # Fault 3: disconnected pin (net rename on one device pin)
    bad_pin = good_deck.replace(" INP ", " FLOATING_IN ", 1)
    assert bad_pin != good_deck
    assert _check_emitted_spice(design, bad_pin, tmp_path / "pin") is False

    # Missing / empty corpus fails with actionable FileNotFoundError
    with pytest.raises(FileNotFoundError, match="--benchmarks-root"):
        run_benchmark_suite(suite="analog_ip", benchmarks_root=tmp_path / "missing_corpus")
    with pytest.raises(FileNotFoundError, match="--benchmarks-root"):
        query_subcircuit_catalog(benchmarks_root=tmp_path / "missing_corpus")

    # Explicit --benchmarks-root CLI flags
    broot = Path(__file__).resolve().parents[1] / "benchmarks"
    out_json = tmp_path / "bench_root.json"
    from cktir import list_schematic_compilers

    bench_cli = ["bench", "--suite", "analog_ip", "--benchmarks-root", str(broot), "--format", "json", "-o", str(out_json)]
    if not list_schematic_compilers():
        bench_cli.append("--skip-render")
    assert cli_main(bench_cli) == 0
    rep = json.loads(out_json.read_text(encoding="utf-8"))
    assert all(t.get("svs_method") == "spice_reimport" for t in rep["tasks"])
    assert cli_main(["catalog", "--benchmarks-root", str(broot), "--limit", "3"]) == 0


def test_h5_bench_labels_estimates_and_observed_attempts() -> None:
    from cktir import list_schematic_compilers

    rep = run_benchmark_suite("analog_ip", k=3, skip_render=not bool(list_schematic_compilers()))
    m = rep["metrics"]
    assert m["observed_attempts"] == rep["task_count"]
    assert m["pass_at_k_estimate"] == m["pass_at_k"]
    assert m["pass_at_k_method"] == "extrapolated_from_deterministic_single_run"
    assert m["mcp_token_budget_estimate"] == m["mcp_token_budget"]
    assert m["avg_task_receipt_bytes"] > 0
    md = format_bench_markdown(rep)
    assert "Pass@3 (est.)" in md


def test_h2_bench_skip_render_and_missing_compiler_cli_mcp() -> None:
    """cktir bench --skip-render runs without a schematic compiler; render/bench exit 2 and MCP returns -32002."""
    from unittest.mock import patch

    from cktir.bench import run_benchmark_suite
    from cktir.cli import main as cli_main
    from cktir.mcp_server import handle_jsonrpc_request
    from cktir.schematic import _plugin as plugin_mod

    with (
        patch.dict(plugin_mod._COMPILERS, {}, clear=True),
        patch.object(plugin_mod, "_DISCOVERED", True),
    ):
        report = run_benchmark_suite("analog_ip", skip_render=True)
        assert report["skip_render"] is True
        assert report["task_count"] >= 12
        assert report["metrics"]["pass_at_1"] == 1.0

        assert cli_main(["bench", "--suite", "analog_ip", "--skip-render"]) == 0
        assert cli_main(["bench", "--suite", "analog_ip"]) == 2
        assert cli_main(["render", str(Path(__file__).resolve().parents[1] / "examples" / "diff_stage.ckt.json")]) == 2

        mcp_resp = handle_jsonrpc_request(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {
                    "name": "cktir_render_svg",
                    "arguments": {"file": str(Path(__file__).resolve().parents[1] / "examples" / "diff_stage.ckt.json")},
                },
            }
        )
        assert mcp_resp is not None
        assert mcp_resp["error"]["code"] == -32002
        assert "cktir[schematic]" in mcp_resp["error"]["message"]


@pytest.mark.unit
def test_e4_bench_report_v2_separates_measured_and_skipped_gates() -> None:
    """E4: --skip-render yields render_measured=0, null rate/score, and N/A (0/0) Markdown; failed renders count as measured."""
    from types import SimpleNamespace
    from unittest.mock import patch

    from cktir import list_schematic_compilers
    from cktir.schematic import LayoutMetrics

    skip_rep = run_benchmark_suite("analog_ip", skip_render=True)
    assert skip_rep["$schema"] == "cktir/bench_report/v2"
    sm = skip_rep["metrics"]
    assert sm["render_measured"] == 0
    assert sm["render_passed"] == 0
    assert sm["render_skipped"] == skip_rep["task_count"]
    assert sm["hard_gate_pass_rate"] is None
    assert all(
        t["render_status"] == "skipped_by_flag"
        and t["hard_gates_passed"] is None
        and t["layout_score"] is None
        and t["distant_net_stubs"] is None
        for t in skip_rep["tasks"]
    )
    md_skip = format_bench_markdown(skip_rep)
    assert "N/A (0/0)" in md_skip
    assert "SKIP (flag)" in md_skip

    # Simulated failed render with real 0.0 layout score must be counted as measured and keep 0.0 (not None)
    fake_metrics = LayoutMetrics(device_count=2, instance_count=0, motif_count=0, total_wire_length=10.0, wire_bends=1, device_overlaps=1, layout_score=0.0, distant_net_stubs=3)
    fake_compiled = SimpleNamespace(metrics=fake_metrics)
    with patch("cktir.bench.compile_schematic", return_value=fake_compiled):
        fail_rep = run_benchmark_suite("analog_ip", skip_render=False)
    fm = fail_rep["metrics"]
    assert fm["render_measured"] == fail_rep["task_count"]
    assert fm["render_passed"] == 0
    assert fm["render_skipped"] == 0
    assert fm["hard_gate_pass_rate"] == 0.0
    assert fm["pass_at_1"] == 0.0
    assert all(
        t["render_status"] == "failed"
        and t["hard_gates_passed"] is False
        and t["layout_score"] == 0.0
        and t["distant_net_stubs"] == 3
        for t in fail_rep["tasks"]
    )
    assert "0.0% (0/12)" in format_bench_markdown(fail_rep)

    if list_schematic_compilers():
        rend_rep = run_benchmark_suite("analog_ip", skip_render=False)
        rm = rend_rep["metrics"]
        assert rm["render_measured"] == 12 and rm["render_passed"] == 12 and rm["render_skipped"] == 0
        assert rm["hard_gate_pass_rate"] == 1.0
        assert "100.0% (12/12)" in format_bench_markdown(rend_rep)
