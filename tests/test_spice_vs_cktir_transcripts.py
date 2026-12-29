"""Tests for PR-B multi-model transcript archival, retry/backoff, resume idempotency, and comment drift."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from benchmarks.spice_vs_cktir.corpus import load_benchmark_corpus
from benchmarks.spice_vs_cktir.exp_c_llm_ab import build_repair_tasks, run_experiment_c
from benchmarks.spice_vs_cktir.exp_d_multiturn_hier import (
    build_serdes_eco_suites,
    run_experiment_d,
)
from benchmarks.spice_vs_cktir.llm_providers import (
    MockLlmProvider,
    OpenAICompatibleProvider,
    _post_json,
)
from benchmarks.spice_vs_cktir.schema import load_completed_keys


class _FakeHttpResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_post_json_retries_on_429_and_503_with_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[int] = []
    sleeps: list[float] = []

    def fake_urlopen(req: Any, timeout: int = 90) -> _FakeHttpResponse:
        _ = (req, timeout)
        attempts.append(1)
        if len(attempts) == 1:
            raise urllib.error.HTTPError("https://api.example/v1", 429, "Too Many Requests", {}, io.BytesIO(b""))
        if len(attempts) == 2:
            raise urllib.error.HTTPError("https://api.example/v1", 503, "Service Unavailable", {}, io.BytesIO(b""))
        return _FakeHttpResponse({"ok": True})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = _post_json(
        "https://api.example/v1",
        {},
        {"hello": "world"},
        max_retries=3,
        base_backoff_s=0.5,
        sleep_fn=sleeps.append,
    )
    assert out == {"ok": True}
    assert len(attempts) == 3
    assert sleeps == [0.5, 1.0]


def test_openai_provider_passes_seed_and_records_usage_and_latency(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_post(url: str, headers: dict[str, str], body: dict[str, Any], timeout: int = 90) -> dict[str, Any]:
        _ = (url, headers, timeout)
        captured.update(body)
        return {
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 42, "completion_tokens": 7},
        }

    monkeypatch.setattr("benchmarks.spice_vs_cktir.llm_providers._post_json", fake_post)
    prov = OpenAICompatibleProvider("gpt-4o-mini", api_key="sk-test")
    resp = prov.complete("sys", [{"role": "user", "content": "hi"}], temperature=0.0, seed=7)
    assert captured["seed"] == 7
    assert resp.token_source == "usage"
    assert resp.prompt_tokens == 42
    assert resp.completion_tokens == 7
    assert resp.latency_ms >= 0.0


def test_exp_c_multi_seed_transcript_and_resume_idempotency(tmp_path: Path) -> None:
    corpus = load_benchmark_corpus(only_task_ids={"analog_ip/01_five_t_ota"})
    tasks = build_repair_tasks(corpus)
    assert len(tasks) == 1
    task = tasks[0]

    call_count = 0

    def responder(system: str, messages: list[dict[str, str]], call_idx: int) -> str:
        nonlocal call_count
        _ = (messages, call_idx)
        call_count += 1
        if "CktIR" in system:
            return f"```json\n{task.circuit.raw_ckt_text}\n```"
        return f"```spice\n{task.circuit.raw_spice_text}\n```"

    prov = MockLlmProvider(responder)
    jsonl_path = tmp_path / "exp_c_transcripts.jsonl"
    rep = run_experiment_c(
        tasks,
        prov,
        max_turns=2,
        arms=("cktir",),
        seeds=(0, 1),
        transcript_path=jsonl_path,
    )
    assert len(rep.runs) == 2
    assert all(r.passed for r in rep.runs)
    assert call_count == 2

    lines = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert all(len(row["prompt_sha256"]) == 64 for row in lines)
    assert all(row["token_source"] == "heuristic:char_div_4" for row in lines)
    assert {row["seed"] for row in lines} == {0, 1}

    # Resume with completed keys must make 0 additional provider calls
    completed = load_completed_keys(jsonl_path)
    calls_before = call_count
    rep_resumed = run_experiment_c(
        tasks,
        prov,
        max_turns=2,
        arms=("cktir",),
        seeds=(0, 1),
        transcript_path=jsonl_path,
        resume_keys=completed,
    )
    assert call_count == calls_before
    assert rep_resumed.runs == []


def test_exp_d_comment_drift_detected_and_resume_idempotency(tmp_path: Path) -> None:
    """Mock end-to-end Exp D test asserting comment_drift_detected=True on stale @match comment."""
    bias_suite = [s for s in build_serdes_eco_suites() if s.circuit_id == "serdes_bias_v2"][0]
    # Use Turn 1 only (scale Xdn/Xmn w=5 -> w=8)
    mini_suite = type(bias_suite)(
        circuit_id=bias_suite.circuit_id,
        spice_path=bias_suite.spice_path,
        top_module=bias_suite.top_module,
        constraints=bias_suite.constraints,
        tracked_nets=bias_suite.tracked_nets,
        steps=(bias_suite.steps[0],),
    )

    calls = 0

    def drift_responder(system: str, messages: list[dict[str, str]], call_idx: int) -> str:
        nonlocal calls
        _ = (system, call_idx)
        calls += 1
        user_txt = messages[-1]["content"]
        # Extract current Xdn and Xmn lines from serdes_bias_cp_v2 and update w=5 -> w=8 WITHOUT comment_updates
        in_mod = False
        edits: dict[str, str] = {}
        for ln in user_txt.splitlines():
            s = ln.strip()
            if s.lower().startswith(".subckt serdes_bias_cp_v2"):
                in_mod = True
                continue
            if in_mod and s.lower().startswith(".ends"):
                break
            if in_mod and (s.startswith("Xdn ") or s.startswith("Xmn ")):
                ref = s.split()[0]
                edits[ref] = s.replace("w=5", "w=8", 1)
        return "```json\n" + json.dumps({"edits": {"serdes_bias_cp_v2": edits}}) + "\n```"

    prov = MockLlmProvider(drift_responder)
    jsonl_path = tmp_path / "exp_d_transcripts.jsonl"
    rep = run_experiment_d(
        [mini_suite],
        prov,
        arms=("annotated_spice",),
        seeds=(0,),
        transcript_path=jsonl_path,
    )
    assert len(rep.turns) == 1
    turn = rep.turns[0]
    assert turn.passed is True
    assert turn.comment_drift_detected is True
    assert rep.summary_by_arm["annotated_spice"]["comment_drift_events"] == 1

    rows = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["grading"]["comment_drift_detected"] is True
    assert len(rows[0]["prompt_sha256"]) == 64

    # Resume must skip already-completed turn with 0 new calls
    completed = load_completed_keys(jsonl_path)
    calls_before = calls
    rep2 = run_experiment_d(
        [mini_suite],
        prov,
        arms=("annotated_spice",),
        seeds=(0,),
        transcript_path=jsonl_path,
        resume_keys=completed,
    )
    assert calls == calls_before
    assert rep2.turns == []
