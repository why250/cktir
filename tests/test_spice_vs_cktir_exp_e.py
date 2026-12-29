"""Deterministic unit and integration tests for Experiment E (Real-Git Collaborative Management)."""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.spice_vs_cktir.corpus import DEFAULT_CORE_TASK_IDS, load_benchmark_corpus
from benchmarks.spice_vs_cktir.exp_e_git_collab import (
    _load_serdes_hierarchies,
    _parse_xschem_components,
    emit_xschem_sch,
    run_e1_parallel_merge,
    run_e2_pr_hidden_bug,
    run_e3_merkle_reuse,
)
from benchmarks.spice_vs_cktir.run_all import main as run_all_main


def test_xschem_emitter_and_balanced_brace_parser_roundtrip() -> None:
    mod_doc = {
        "module": "demo_cell",
        "ports": {"in": "in", "out": "out", "vss": "gnd"},
        "devices": {
            "Xr0": "res (in out SUB=vss) md=sky130_fd_pr__res_high_po w=1 l={l_r0}",
            "C1": "cap (out vss) 2p",
        },
    }
    sch = emit_xschem_sch(mod_doc, pan_dx=20, pan_dy=40)
    ok, comps = _parse_xschem_components(sch)
    assert ok is True
    assert comps["Xr0"]["w"] == "1"
    assert comps["Xr0"]["l"] == "{l_r0}"
    assert comps["C1"]["value"] == "2p"


def test_exp_e1_parallel_merge_disjoint_vs_adjacent() -> None:
    core = load_benchmark_corpus(include_sar=True, only_task_ids=set(DEFAULT_CORE_TASK_IDS))
    # Use a single fast SerDes hierarchy for unit-test speed
    serdes = [h for h in _load_serdes_hierarchies() if h[0] == "serdes_monitor"]
    _, summary = run_e1_parallel_merge(core, serdes)

    # Disjoint same-module edits merge cleanly in canonical CktIR with 0 silent corruptions
    ckt_disj = summary["same_module_disjoint:cktir"]
    assert ckt_disj["trials"] >= 4
    assert ckt_disj["conflict_rate"] == 0.0
    assert ckt_disj["both_edits_preserved_rate"] == 1.0
    assert ckt_disj["silent_corruptions"] == 0

    # Honest stress case: adjacent single-line edits still conflict in plain line-based git merge
    ckt_adj = summary["same_module_adjacent:cktir"]
    assert ckt_adj["conflict_rate"] == 1.0

    # Multi-module disjoint: modular CktIR and per-module Xschem both merge cleanly; monolithic SPICE conflicts
    assert summary["multi_module_disjoint:cktir"]["conflict_rate"] == 0.0
    assert summary["multi_module_disjoint:cktir"]["both_edits_preserved_rate"] == 1.0
    assert summary["multi_module_disjoint:xschem_sch"]["conflict_rate"] == 0.0
    assert summary["multi_module_disjoint:xschem_sch"]["both_edits_preserved_rate"] == 1.0
    assert summary["multi_module_disjoint:raw_spice"]["conflict_rate"] == 1.0


def test_exp_e2_pr_hidden_bug_recall_and_zero_control_fpr() -> None:
    core = load_benchmark_corpus(include_sar=False, only_task_ids={"analog_ip/01_five_t_ota", "analog_ip/08_bandgap_ref"})
    serdes = [h for h in _load_serdes_hierarchies() if h[0] == "serdes_monitor"]
    cases, summary = run_e2_pr_hidden_bug(core, serdes)

    assert len(cases) == 6  # 3 circuits x (1 hidden_bug + 1 pure-cosmetic control)
    assert summary["cktir_bug_recall"] == 1.0
    assert summary["cktir_control_fpr"] == 0.0
    assert summary["cktir_median_delta_e_bug"] == 1.0
    assert summary["xschem_raw_git_control_noisy_rate"] == 1.0
    assert summary["spice_raw_git_control_noisy_rate"] == 1.0


def test_exp_e3_merkle_reuse_cosmetic_and_electrical() -> None:
    serdes = [h for h in _load_serdes_hierarchies() if h[0] in ("serdes_monitor", "serdes_bias_v2")]
    commits, summary = run_e3_merkle_reuse(serdes)

    assert len(commits) == 12  # 2 hierarchies x 6 commits
    assert summary["overall_spice_mono_reuse_rate"] == 0.0
    assert summary["cosmetic_cktir_merkle_reuse_rate"] == 1.0
    assert summary["cosmetic_xschem_file_reuse_rate"] < 1.0
    assert summary["overall_cktir_merkle_reuse_rate"] > summary["overall_xschem_file_reuse_rate"]


def test_run_all_cli_exp_e_core_json_and_md(tmp_path: Path) -> None:
    out_md = tmp_path / "exp_e.md"
    out_json = tmp_path / "exp_e.json"
    rc = run_all_main(["--exp", "e", "--suite", "core", "--out-md", str(out_md), "--out-json", str(out_json)])
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["exp_e"] is not None
    assert payload["exp_e"]["pr_bug_summary"]["cktir_bug_recall"] == 1.0
    assert payload["exp_e"]["pr_bug_summary"]["cktir_control_fpr"] == 0.0
    assert payload["exp_e"]["merkle_summary"]["cosmetic_cktir_merkle_reuse_rate"] == 1.0
    assert "Experiment E" in out_md.read_text(encoding="utf-8")
