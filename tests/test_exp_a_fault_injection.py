"""Tests for Experiment A (Static Analog Fault-Injection Interception)."""

from __future__ import annotations

from benchmarks.spice_vs_cktir import DEFAULT_CORE_TASK_IDS, load_benchmark_corpus
from benchmarks.spice_vs_cktir.exp_a_fault_injection import run_experiment_a


def test_experiment_a_recall_and_zero_fpr_on_core_corpus() -> None:
    corpus = load_benchmark_corpus(only_task_ids=set(DEFAULT_CORE_TASK_IDS))
    report = run_experiment_a(corpus)
    assert report.injected_count >= 25
    assert report.control_count >= 5
    assert report.cktir_recall >= 0.90
    assert report.cktir_fpr == 0.0
    assert report.spice_static_recall < report.cktir_recall
    assert report.median_cktir_ms < 50.0


def test_experiment_a_covers_erc_and_semantics_layers() -> None:
    corpus = load_benchmark_corpus(only_task_ids={"analog_ip/01_five_t_ota"})
    report = run_experiment_a(corpus)
    layers = {c.cktir_layer for c in report.cases if not c.is_control and c.cktir_caught}
    assert "erc" in layers
    assert "semantics_gsig" in layers
