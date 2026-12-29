"""Tests for Wave 0 CktIR vs. Raw SPICE benchmark contracts, corpus loader, and Exp F / transcript schema."""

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
from benchmarks.spice_vs_cktir.schema import (
    ExperimentFReport,
    LintFixCaseResult,
    LlmTranscriptRecord,
    append_transcript_jsonl,
    load_completed_keys,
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
    assert decoded["exp_f"] is None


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


def _sample_record(
    *,
    exp_id: str = "exp_d",
    case_id: str = "serdes_bias_v2:t1",
    arm: str = "cktir",
    turn_index: int = 1,
    seed: int = 0,
) -> LlmTranscriptRecord:
    return LlmTranscriptRecord(
        exp_id=exp_id,
        case_id=case_id,
        circuit_id="serdes_bias_v2",
        arm=arm,
        turn_index=turn_index,
        seed=seed,
        provider="openai",
        model="gpt-4o-mini",
        temperature=0.0,
        tokenizer_mode="tiktoken:cl100k_base",
        prompt_sha256="a" * 64,
        prompt_tokens=420,
        completion_tokens=115,
        token_source="usage",
        latency_ms=812.4,
        raw_model_output='{"cktir": "0.2"}',
        grading={"passed": True, "erc_clean": True},
    )


def test_transcript_jsonl_append_and_load_completed_keys(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "nested" / "transcripts.jsonl"
    assert load_completed_keys(jsonl_path) == set()

    rec1 = _sample_record(turn_index=1, seed=0)
    rec2 = _sample_record(exp_id="exp_c", case_id="ota_5t", arm="raw_spice", turn_index=2, seed=1)
    append_transcript_jsonl(jsonl_path, rec1)
    append_transcript_jsonl(jsonl_path, rec2)

    lines = jsonl_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    parsed_first = json.loads(lines[0])
    assert parsed_first["prompt_sha256"] == "a" * 64
    assert parsed_first["token_source"] == "usage"
    assert parsed_first["grading"] == {"passed": True, "erc_clean": True}

    keys = load_completed_keys(jsonl_path)
    assert keys == {rec1.resume_key(), rec2.resume_key()}
    assert ("exp_d", "serdes_bias_v2:t1", "cktir", 1, 0) in keys
    assert ("exp_c", "ota_5t", "raw_spice", 2, 1) in keys


def test_load_completed_keys_skips_blank_and_truncated_lines(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "partial.jsonl"
    rec = _sample_record()
    append_transcript_jsonl(jsonl_path, rec)
    with jsonl_path.open("a", encoding="utf-8") as fh:
        fh.write("\n")
        fh.write('{"exp_id": "exp_d", "truncated": \n')
        fh.write('{"unrelated": 1}\n')

    assert load_completed_keys(jsonl_path) == {rec.resume_key()}


def test_experiment_f_report_and_benchmark_summary_serialization() -> None:
    case = LintFixCaseResult(
        case_id="f2_bulk_ota",
        circuit_id="ota_5t",
        suite="f2_unsafe",
        rule_codes=["E002"],
        arm="cktir_check_unsafe",
        is_control=False,
        initial_findings=1,
        fixed_count=1,
        remaining_count=0,
        svs_equivalent=False,
        silent_regression=False,
        exact_rail_preserved=True,
        latency_ms=3.45,
    )
    report = ExperimentFReport(
        cases=[case],
        summary_by_suite_arm={"f2_unsafe:cktir_check_unsafe": {"repair_recall": 1.0}},
        batch_scaling=[{"file_count": 10, "wall_ms": 42.1}],
    )
    rep_dict = report.to_dict()
    assert rep_dict["cases"][0]["case_id"] == "f2_bulk_ota"
    assert rep_dict["summary_by_suite_arm"]["f2_unsafe:cktir_check_unsafe"]["repair_recall"] == 1.0

    summary_with_f = BenchmarkSummary(
        schema_version="1.0",
        repo_commit="ac058cf",
        tokenizer="heuristic:char_div_4",
        exp_f=report,
    )
    assert summary_with_f.to_dict()["exp_f"]["cases"][0]["exact_rail_preserved"] is True
