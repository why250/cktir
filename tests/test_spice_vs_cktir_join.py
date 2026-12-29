"""Integration tests for Wave 2 unified benchmark CLI & Markdown report."""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.spice_vs_cktir.run_all import main


def test_run_all_exp_a_b_generates_md_and_json(tmp_path: Path) -> None:
    out_md = tmp_path / "report.md"
    out_json = tmp_path / "report.json"
    rc = main(["--exp", "a,b", "--suite", "core", "--out-md", str(out_md), "--out-json", str(out_json)])
    assert rc == 0
    md = out_md.read_text(encoding="utf-8")
    assert "# CktIR vs. Raw SPICE Comparative Benchmark Report" in md
    assert "Experiment A" in md
    assert "Experiment B" in md
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["exp_a"]["cktir_recall"] == 1.0
    assert data["exp_a"]["cktir_fpr"] == 0.0
    assert data["exp_b"]["refactor_svs_pass_rate"] == 1.0
    assert data["exp_b"]["cosmetic_diff_clean_rate"] == 1.0
