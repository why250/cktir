"""Deterministic unit and integration tests for Experiment E (Real-Git Collaborative Management) and Wave 2 CLI/hooks."""

from __future__ import annotations

import json
import subprocess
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
from cktir.cli import main as cli_main

_REPO_ROOT = Path(__file__).resolve().parents[1]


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

    # Honest stress case: adjacent single-line edits still conflict in plain line-based git merge...
    ckt_adj = summary["same_module_adjacent:cktir"]
    assert ckt_adj["conflict_rate"] == 1.0

    # ...and drop to 0.0% conflict with 100% SVS-verified preservation under cktir_merge_driver
    drv_adj = summary["same_module_adjacent:cktir_merge_driver"]
    assert drv_adj["trials"] == ckt_adj["trials"]
    assert drv_adj["conflict_rate"] == 0.0
    assert drv_adj["both_edits_preserved_rate"] == 1.0
    assert drv_adj["silent_corruptions"] == 0

    # Multi-module disjoint: modular CktIR (with/without driver) and per-module Xschem merge cleanly; monolithic SPICE conflicts
    assert summary["multi_module_disjoint:cktir"]["conflict_rate"] == 0.0
    assert summary["multi_module_disjoint:cktir"]["both_edits_preserved_rate"] == 1.0
    assert summary["multi_module_disjoint:cktir_merge_driver"]["conflict_rate"] == 0.0
    assert summary["multi_module_disjoint:cktir_merge_driver"]["both_edits_preserved_rate"] == 1.0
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
    assert payload["exp_e"]["merge_summary_by_tier_arm"]["same_module_adjacent:cktir_merge_driver"]["conflict_rate"] == 0.0
    assert payload["exp_e"]["pr_bug_summary"]["cktir_bug_recall"] == 1.0
    assert payload["exp_e"]["pr_bug_summary"]["cktir_control_fpr"] == 0.0
    assert payload["exp_e"]["merkle_summary"]["cosmetic_cktir_merkle_reuse_rate"] == 1.0
    md_text = out_md.read_text(encoding="utf-8")
    assert "Experiment E" in md_text
    assert "cktir_merge_driver" in md_text


def test_cli_git_setup_merge_driver_and_precommit_hooks(tmp_path: Path) -> None:
    # 1) .pre-commit-hooks.yaml exposes the 3 standard CktIR hooks
    hooks_text = (_REPO_ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    for hook_id in ("cktir-fmt", "cktir-validate", "cktir-erc"):
        assert f"id: {hook_id}" in hooks_text

    # 2) cktir git-setup --write-gitattributes configures local repo cleanly
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    rc = cli_main(["git-setup", "--write-gitattributes", "--repo", str(repo)])
    assert rc == 0
    driver = subprocess.check_output(["git", "config", "--get", "merge.cktir.driver"], cwd=repo, text=True).strip()
    assert driver == "cktir merge-driver %O %A %B"
    assert "*.ckt.json merge=cktir" in (repo / ".gitattributes").read_text(encoding="utf-8")

    # 3) cktir merge-driver CLI resolves adjacent-device edits cleanly
    base = json.loads((_REPO_ROOT / "examples" / "diff_stage.ckt.json").read_text(encoding="utf-8"))
    ours = json.loads(json.dumps(base))
    theirs = json.loads(json.dumps(base))
    ours["devices"]["M1"] = ours["devices"]["M1"].replace("w={W_IN}", "w=22u")
    theirs["devices"]["M2"] = theirs["devices"]["M2"].replace("w={W_IN}", "w=24u")
    b_p, o_p, t_p = tmp_path / "b.ckt.json", tmp_path / "o.ckt.json", tmp_path / "t.ckt.json"
    b_p.write_text(json.dumps(base, indent=2), encoding="utf-8")
    o_p.write_text(json.dumps(ours, indent=2), encoding="utf-8")
    t_p.write_text(json.dumps(theirs, indent=2), encoding="utf-8")
    assert cli_main(["merge-driver", str(b_p), str(o_p), str(t_p)]) == 0
    merged = json.loads(o_p.read_text(encoding="utf-8"))
    assert "w=22u" in merged["devices"]["M1"]
    assert "w=24u" in merged["devices"]["M2"]


def test_cli_sim_and_materialize_cache_opt_in(tmp_path: Path, monkeypatch, capsys) -> None:
    cache_dir = tmp_path / "cktir_cache"
    monkeypatch.setenv("CKTIR_CACHE_DIR", str(cache_dir))

    # cktir sim --mode dry-run --cache: first call misses & stores, second call hits cache
    tb = _REPO_ROOT / "examples" / "tb_diff_ac.ckt.json"
    rc1 = cli_main(["sim", str(tb), "--mode", "dry-run", "--work-dir", str(tmp_path / "w1"), "--cache", "--json"])
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["cache_hit"] is False

    rc2 = cli_main(["sim", str(tb), "--mode", "dry-run", "--work-dir", str(tmp_path / "w2"), "--cache", "--json"])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["cache_hit"] is True
    assert out2["cache_key"] == out1["cache_key"]
