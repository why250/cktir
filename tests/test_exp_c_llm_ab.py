"""Offline deterministic tests for Experiment C LLM closed-loop A/B harness."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks.spice_vs_cktir import load_benchmark_corpus
from benchmarks.spice_vs_cktir.exp_c_llm_ab import build_repair_tasks, run_experiment_c
from benchmarks.spice_vs_cktir.llm_providers import MockLlmProvider, build_provider


def test_build_provider_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="Unsupported provider"):
        build_provider("unknown_llm", "m1")


def test_experiment_c_mock_ab_and_erc_pre_sim_catch(tmp_path: Path) -> None:
    corpus = load_benchmark_corpus(only_task_ids={"analog_ip/01_five_t_ota"})
    tasks = build_repair_tasks(corpus)
    assert len(tasks) == 1
    task = tasks[0]

    def scripted_responder(system: str, messages: list[dict[str, str]], call_idx: int) -> str:
        _ = call_idx
        if "CktIR" in system:
            # Turn 1: return faulty JSON so pre-sim ERC catches it (0 sim_calls); Turn 2: return clean JSON
            if len(messages) == 1:
                return f"```json\n{task.faulty_ckt_text}\n```"
            return f"```json\n{task.circuit.raw_ckt_text}\n```"
        # Raw SPICE arm: Turn 1 returns faulty SPICE (wastes 1 sim_call), Turn 2 returns clean SPICE
        if len(messages) == 1:
            return f"```spice\n{task.faulty_spice_text}\n```"
        return f"```spice\n{task.circuit.raw_spice_text}\n```"

    provider = MockLlmProvider(scripted_responder)
    transcript = tmp_path / "exp_c_transcript.jsonl"
    report = run_experiment_c(tasks, provider, max_turns=3, transcript_path=transcript)

    assert transcript.is_file()
    assert len(transcript.read_text(encoding="utf-8").splitlines()) == 4
    by_arm = {r.arm: r for r in report.runs}
    assert by_arm["cktir"].passed is True
    assert by_arm["cktir"].turns_used == 2
    assert by_arm["cktir"].erc_pre_sim_catches == 1
    assert by_arm["cktir"].sim_calls == 1

    assert by_arm["raw_spice"].passed is True
    assert by_arm["raw_spice"].turns_used == 2
    assert by_arm["raw_spice"].erc_pre_sim_catches == 0
    assert by_arm["raw_spice"].sim_calls == 2

    # Summary JSON serializes cleanly
    decoded = json.loads(json.dumps(report.to_dict()))
    assert decoded["summary_by_arm"]["cktir"]["total_erc_pre_sim_catches"] == 1
    assert decoded["summary_by_arm"]["raw_spice"]["total_sim_calls"] == 2


def test_build_repair_tasks_has_zero_lexical_leakage() -> None:
    corpus = load_benchmark_corpus(only_task_ids={"analog_ip/01_five_t_ota"})
    tasks = build_repair_tasks(corpus)
    assert len(tasks) == 1
    task = tasks[0]
    for cue in ("_broken_typo", "_typo", "broken", "typo", "_bug"):
        assert cue not in task.faulty_ckt_text.lower()
        assert cue not in task.faulty_spice_text.lower()
        assert cue not in task.objective.lower()
