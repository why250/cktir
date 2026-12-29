"""Tests for Experiment F (cktir check --fix vs. Raw SPICE regex benchmark)."""

from __future__ import annotations

from benchmarks.spice_vs_cktir.exp_f_lint_autofix import (
    render_exp_f_markdown,
    run_experiment_f,
)


def test_experiment_f_invariants_and_scaling() -> None:
    report = run_experiment_f(max_circuits=6, batch_scales=(10, 25))
    s = report.summary_by_suite_arm

    # F1: Safe formatting + dedup must achieve 100% fix rate and 100% 1-WL SVS invariance
    f1_ckt = s["f1_safe:cktir_check_safe"]
    assert f1_ckt["fixed_rate"] == 1.0
    assert f1_ckt["svs_invariance_rate"] == 1.0
    assert f1_ckt["silent_regression_rate"] == 0.0

    # F2: Unsafe electrical repair achieves 100% recall, 0% control FPR, 100% exact rail preservation
    f2_unsafe = s["f2_unsafe:cktir_check_unsafe"]
    assert f2_unsafe["fixed_rate"] == 1.0
    assert f2_unsafe["control_fpr"] == 0.0
    assert f2_unsafe["exact_rail_preserved_rate"] == 1.0
    assert f2_unsafe["silent_regression_rate"] == 0.0

    # F2: Safe mode must NOT mutate E002/M001 (0% repair recall, 0% control FPR)
    f2_safe = s["f2_unsafe:cktir_check_safe"]
    assert f2_safe["fixed_rate"] == 0.0
    assert f2_safe["control_fpr"] == 0.0

    # F2: Raw SPICE regex loses exact rail preservation on custom/mixed-case rails and cannot fix M001
    f2_sp = s["f2_unsafe:raw_spice_regex"]
    assert f2_sp["fixed_rate"] <= 0.5
    assert f2_sp["exact_rail_preserved_rate"] < 1.0
    assert f2_sp["control_fpr"] == 0.0

    # F3: Batch scaling determinism
    assert len(report.batch_scaling) == 2
    assert all(row["deterministic"] for row in report.batch_scaling)
    assert report.batch_scaling[0]["files_checked"] == 10
    assert report.batch_scaling[1]["files_checked"] == 25

    md = render_exp_f_markdown(report, repo_commit="testsha")
    assert "Experiment F" in md
    assert "Negative Findings & Scope Disclosures" in md
