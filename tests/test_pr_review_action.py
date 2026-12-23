"""Tests for Touchstone 4: `cktir diff` CLI hook and reusable `.github/workflows/cktir-pr-review.yml`."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from cktir.cli import main as cli_main
from cktir.refactor import set_device_params

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "cktir-pr-review.yml"
SAMPLE_OTA = REPO_ROOT / "benchmarks" / "analog_ip" / "02_two_stage_miller_ota.ckt.json"


def _write_json(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def test_pr_review_workflow_contract() -> None:
    assert WORKFLOW_PATH.is_file(), "Missing .github/workflows/cktir-pr-review.yml"
    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    for required in (
        "workflow_call:",
        "pull_request:",
        "**/*.ckt.json",
        "cktir.cli",
        "diff",
        "--fail-on-electrical",
        "<!-- cktir-subspace-diff -->",
    ):
        assert required in text, f"Expected '{required}' in cktir-pr-review.yml"


def test_cli_diff_pure_semantic_and_plan_pr_is_electrical_invariant(tmp_path: Path, capsys) -> None:
    raw = json.loads(SAMPLE_OTA.read_text(encoding="utf-8"))
    base_file = _write_json(tmp_path / "base.ckt.json", raw)

    head_raw = copy.deepcopy(raw)
    sem = copy.deepcopy(head_raw.get("semantics") or {})
    notes = list(sem.get("intent_notes") or [])
    notes.append("PR review note: keep Miller stage symmetry intact")
    sem["intent_notes"] = notes
    head_raw["semantics"] = sem
    head_file = _write_json(tmp_path / "head.ckt.json", head_raw)

    base_plan = _write_json(tmp_path / "base.plan.json", {"schema": "semantic-layout-plan-v3", "stage_order": [["M1", "M2"]]})
    head_plan = _write_json(tmp_path / "head.plan.json", {"schema": "semantic-layout-plan-v3", "stage_order": [["M1", "M2"], ["M5"]]})

    rc = cli_main([
        "diff", str(base_file), str(head_file),
        "--base-plan", str(base_plan), "--head-plan", str(head_plan),
        "--fail-on-electrical", "--json",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["electrical_invariant"] is True
    assert payload["svs_equivalent"] is True
    assert payload["base_merkle"] == payload["head_merkle"]
    assert payload["added_devices"] == []
    assert payload["modified_devices"] == {}
    assert payload["semantic_changes"]["added"] or payload["semantic_changes"]["modified"]
    assert payload["plan_changes"]["modified"]


def test_cli_diff_circuit_mutation_pr_flags_electrical_delta(tmp_path: Path, capsys) -> None:
    raw = json.loads(SAMPLE_OTA.read_text(encoding="utf-8"))
    base_file = _write_json(tmp_path / "base.ckt.json", raw)
    head_file = _write_json(tmp_path / "head.ckt.json", raw)

    first_mos = next(r for r in raw["devices"] if r.upper().startswith("M"))
    set_device_params(head_file, first_mos, {"W": "42u"}, sync_match=False)

    out_md = tmp_path / "review.md"
    rc = cli_main(["diff", str(base_file), str(head_file), "--fail-on-electrical", "-o", str(out_md)])
    assert rc == 2
    _ = capsys.readouterr()
    md = out_md.read_text(encoding="utf-8")
    assert "ELECTRICAL CHANGED" in md
    assert first_mos in md
