"""Tests for Experiment B (Context Compression, Safe Refactoring & Diff Noise)."""

from __future__ import annotations

from benchmarks.spice_vs_cktir import DEFAULT_CORE_TASK_IDS, load_benchmark_corpus
from benchmarks.spice_vs_cktir.exp_b_context_and_diff import run_experiment_b


def test_experiment_b_svs_refactor_and_cosmetic_diff_clean_rate() -> None:
    corpus = load_benchmark_corpus(only_task_ids=set(DEFAULT_CORE_TASK_IDS))
    report = run_experiment_b(corpus)
    assert len(report.circuits) == len(DEFAULT_CORE_TASK_IDS)
    assert report.refactor_svs_pass_rate == 1.0
    assert report.cosmetic_diff_clean_rate == 1.0
    assert report.median_raw_diff_lines > 0
    assert report.median_compression_ratio > 0


def test_experiment_b_full_22_circuit_corpus() -> None:
    corpus = load_benchmark_corpus(include_sar=True)
    report = run_experiment_b(corpus)
    assert len(report.circuits) == 22
    assert report.refactor_svs_pass_rate == 1.0
    assert report.cosmetic_diff_clean_rate == 1.0
