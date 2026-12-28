"""Tests for Wave 0 CktIR vs. Raw SPICE benchmark contracts and corpus loader."""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.spice_vs_cktir import (
    DEFAULT_CORE_TASK_IDS,
    BenchmarkSummary,
    ContextDiffResult,
    ExperimentAReport,
    ExperimentBReport,
    ExperimentCReport,
    FaultCaseResult,
    LlmArmRun,
    estimate_tokens,
    load_benchmark_corpus,
    tokenizer_mode,
)


def test_estimate_tokens_and_mode() -> None:
    assert tokenizer_mode() in {"tiktoken:cl100k_base", "heuristic:char_div_4"}
    assert estimate_tokens("") == 0
    assert estimate_tokens("M1 d g s b nmos w=1u l=0.18u") > 0


def test_schema_serialization_roundtrip() -> None:
    exp_a = ExperimentAReport(
        cases=[
            FaultCaseResult(
                case_id="c1",
                fault_class="bulk_tie_inversion",
                circuit_id="analog_ip/01_five_t_ota",
                is_control=False,
                spice_caught=False,
                cktir_caught=True,
                cktir_layer="erc",
                cktir_ms=1.2,
            )
        ],
        injected_count=1,
        control_count=0,
        cktir_recall=1.0,
        cktir_fpr=0.0,
        spice_static_recall=0.0,
        median_cktir_ms=1.2,
    )
    exp_b = ExperimentBReport(
        tokenizer=tokenizer_mode(),
        circuits=[
            ContextDiffResult(
                circuit_id="analog_ip/01_five_t_ota",
                suite="analog_ip",
                raw_spice_tokens=200,
                cktir_full_tokens=450,
                cktir_tier1_tokens=80,
                compression_ratio=2.5,
                refactor_svs_pass=True,
                raw_diff_lines=14,
                cktir_delta_e_count=0,
            )
        ],
        median_compression_ratio=2.5,
        refactor_svs_pass_rate=1.0,
        cosmetic_diff_clean_rate=1.0,
        median_raw_diff_lines=14.0,
    )
    exp_c = ExperimentCReport(
        provider="mock",
        model="mock-v1",
        max_turns=5,
        runs=[
            LlmArmRun(
                task_id="analog_ip/01_five_t_ota",
                arm="cktir",
                passed=True,
                pass_turn=1,
                turns_used=1,
                prompt_tokens=300,
                completion_tokens=120,
                sim_calls=1,
                erc_pre_sim_catches=0,
            )
        ],
        summary_by_arm={"cktir": {"pass_at_1": 1.0}},
    )
    summary = BenchmarkSummary(
        schema_version="1.0",
        repo_commit="a30f0fb",
        tokenizer=tokenizer_mode(),
        exp_a=exp_a,
        exp_b=exp_b,
        exp_c=exp_c,
    )
    encoded = json.dumps(summary.to_dict())
    decoded = json.loads(encoded)
    assert decoded["schema_version"] == "1.0"
    assert decoded["exp_a"]["cktir_recall"] == 1.0
    assert decoded["exp_b"]["refactor_svs_pass_rate"] == 1.0
    assert decoded["exp_c"]["runs"][0]["arm"] == "cktir"


def test_load_benchmark_corpus_matches_agent_eval_manifest() -> None:
    corpus = load_benchmark_corpus(include_sar=True)
    assert len(corpus) == 22
    ids = {c.circuit_id for c in corpus}
    assert set(DEFAULT_CORE_TASK_IDS).issubset(ids)
    for item in corpus:
        assert item.source_path.is_file()
        assert len(item.raw_ckt_text) > 50
        assert ".subckt" in item.raw_spice_text.lower() or len(item.raw_spice_text) > 30


def test_load_benchmark_corpus_only_filter() -> None:
    core = load_benchmark_corpus(only_task_ids=set(DEFAULT_CORE_TASK_IDS))
    assert len(core) == len(DEFAULT_CORE_TASK_IDS)
    assert all(c.source_path.suffix == ".json" for c in core)
    assert Path(core[0].source_path).exists()
