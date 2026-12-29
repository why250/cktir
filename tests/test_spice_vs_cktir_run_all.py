"""Tests for Wave 2 / PR-C unified run_all.py CLI (Exp F, --models, --seeds, --transcript-out, --resume, --max-est-usd)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks.spice_vs_cktir.run_all import (
    estimate_live_cost_usd,
    main,
    parse_models_spec,
    parse_seeds_spec,
)


def test_parse_models_and_seeds_specs() -> None:
    assert parse_models_spec("openai:gpt-4o-mini,anthropic:claude-sonnet-4", None, "unused") == [
        ("openai", "gpt-4o-mini"),
        ("anthropic", "claude-sonnet-4"),
    ]
    assert parse_models_spec(None, "gemini", "gemini-2.5-flash") == [("gemini", "gemini-2.5-flash")]
    assert parse_models_spec(None, None, "gpt-4o") == []
    with pytest.raises(ValueError, match="provider:model"):
        parse_models_spec("bad-entry", None, "gpt-4o")

    assert parse_seeds_spec("0,1,2") == (0, 1, 2)
    with pytest.raises(ValueError, match="at least one integer"):
        parse_seeds_spec(" , ")


def test_run_all_exp_f_outputs_json_and_markdown(tmp_path: Path) -> None:
    out_md = tmp_path / "exp_f.md"
    out_json = tmp_path / "exp_f.json"
    rc = main(["--exp", "f", "--out-md", str(out_md), "--out-json", str(out_json)])
    assert rc == 0
    assert out_md.is_file()
    assert out_json.is_file()

    md = out_md.read_text(encoding="utf-8")
    assert "Experiment F" in md
    assert "F3 — Batch CI / Pre-Commit Scaling" in md

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["exp_f"] is not None
    assert data["exp_f"]["summary_by_suite_arm"]["f1_safe:cktir_check_safe"]["svs_invariance_rate"] == 1.0
    assert data["exp_f"]["summary_by_suite_arm"]["f2_unsafe:cktir_check_unsafe"]["control_fpr"] == 0.0


def test_run_all_live_requires_transcript_out() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--exp", "c", "--models", "openai:gpt-4o-mini", "--seeds", "0,1"])
    assert exc.value.code == 2


def test_run_all_max_est_usd_aborts_before_api_call(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    transcript = tmp_path / "t.jsonl"
    assert estimate_live_cost_usd(100) > 0.0
    rc = main(
        [
            "--exp",
            "d",
            "--models",
            "openai:gpt-4o-mini",
            "--seeds",
            "0,1,2",
            "--transcript-out",
            str(transcript),
            "--max-est-usd",
            "0.01",
        ]
    )
    assert rc == 2
    assert "exceeds --max-est-usd" in capsys.readouterr().err
