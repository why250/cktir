"""Tests for Touchstone 4: `cktir diff` CLI hook and reusable `.github/workflows/cktir-pr-review.yml`."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import textwrap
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
        "*.plan.json",
        "worktree",
        "render_visual_diff:",
        "run_spec_check:",
        "Channel 2",
        "Channel 3",
        "actions/upload-artifact@v4",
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


def _extract_workflow_python() -> str:
    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    m = re.search(r"python - << 'PY'\n(.*?)\n\s+PY", text, re.DOTALL)
    assert m is not None, "Could not locate embedded Python script in cktir-pr-review.yml"
    return textwrap.dedent(m.group(1))


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init")
    _git(repo, "config", "user.email", "ci@cktir.dev")
    _git(repo, "config", "user.name", "CktIR CI")


def _run_workflow_script(
    repo: Path,
    base_sha: str,
    head_sha: str,
    *,
    fail_elec: bool = False,
    render_visual: bool = False,
    run_spec: bool = False,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["BASE_SHA"] = base_sha
    env["HEAD_SHA"] = head_sha
    env["FAIL_ON_ELECTRICAL"] = "true" if fail_elec else "false"
    env["RENDER_VISUAL_DIFF"] = "true" if render_visual else "false"
    env["RUN_SPEC_CHECK"] = "true" if run_spec else "false"
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    return subprocess.run(
        [sys.executable, "-c", _extract_workflow_python()],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_workflow_script_handles_plan_only_pr_and_standalone_plan(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    raw = json.loads(SAMPLE_OTA.read_text(encoding="utf-8"))
    _write_json(tmp_path / "ota.ckt.json", raw)
    _write_json(tmp_path / "ota.plan.json", {"schema": "semantic-layout-plan-v3", "placements": []})
    _write_json(tmp_path / "orphan.plan.json", {"schema": "semantic-layout-plan-v3", "placements": []})
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "base")
    base_sha = _git(tmp_path, "rev-parse", "HEAD")

    _write_json(tmp_path / "ota.plan.json", {"schema": "semantic-layout-plan-v3", "placements": [], "symmetry_pairs": [["M1", "M2"]]})
    _write_json(tmp_path / "orphan.plan.json", {"schema": "semantic-layout-plan-v3", "placements": [], "partial": True})
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "plan only")
    head_sha = _git(tmp_path, "rev-parse", "HEAD")

    proc = _run_workflow_script(tmp_path, base_sha, head_sha, fail_elec=True)
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    md = (tmp_path / "cktir-pr-review.md").read_text(encoding="utf-8")
    assert "ota.ckt.json" in md
    assert "ELECTRICAL INVARIANT" in md
    assert "orphan.plan.json" in md
    assert "No modified" not in md


def test_workflow_script_handles_multifile_relative_imports_and_deleted_design(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    sub_dir = tmp_path / "sub"
    sub_dir.mkdir()
    _write_json(sub_dir / "leaf.ckt.json", {
        "$schema": "cktir/v0.2",
        "module": "LEAF_INV",
        "kind": "module",
        "ports": {"IN": "in signal", "OUT": "out signal", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "MN": "nmos (OUT IN VSS B=VSS) w=1u l=180n",
            "MP": "pmos (OUT IN VDD B=VDD) w=2u l=180n",
        },
    })
    top = {
        "$schema": "cktir/v0.2",
        "module": "TOP_AMP",
        "kind": "module",
        "imports": {"LEAF_INV": "./sub/leaf.ckt.json"},
        "ports": {"IN": "in signal", "OUT": "out signal", "VDD": "inout power", "VSS": "inout power"},
        "devices": {"R1": "res (OUT VDD) 10k"},
        "instances": {"X1": "LEAF_INV (IN=IN OUT=OUT VDD=VDD VSS=VSS)"},
    }
    _write_json(tmp_path / "top.ckt.json", top)
    _write_json(tmp_path / "removed.ckt.json", json.loads(SAMPLE_OTA.read_text(encoding="utf-8")))
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "base")
    base_sha = _git(tmp_path, "rev-parse", "HEAD")

    top_mod = copy.deepcopy(top)
    top_mod["devices"]["R1"] = "res (OUT VDD) 20k"
    _write_json(tmp_path / "top.ckt.json", top_mod)
    (tmp_path / "removed.ckt.json").unlink()
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "modify top and delete removed")
    head_sha = _git(tmp_path, "rev-parse", "HEAD")

    proc = _run_workflow_script(tmp_path, base_sha, head_sha, fail_elec=True)
    assert proc.returncode == 2, f"Expected exit 2, got {proc.returncode}, stderr={proc.stderr}"
    md = (tmp_path / "cktir-pr-review.md").read_text(encoding="utf-8")
    assert "top.ckt.json" in md
    assert "`R1.value`: `10k` -> `20k`" in md
    assert "removed.ckt.json" in md and "DELETED DESIGN" in md


def test_workflow_script_optional_visual_and_spec_channels(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    raw = json.loads(SAMPLE_OTA.read_text(encoding="utf-8"))
    raw["specs"] = {"dc_gain_db": {">=": 60.0}}
    _write_json(tmp_path / "ota.ckt.json", raw)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "base")
    base_sha = _git(tmp_path, "rev-parse", "HEAD")

    head_raw = copy.deepcopy(raw)
    head_raw["specs"] = {"dc_gain_db": {">=": 65.0}}
    _write_json(tmp_path / "ota.ckt.json", head_raw)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "tighten spec")
    head_sha = _git(tmp_path, "rev-parse", "HEAD")

    proc = _run_workflow_script(tmp_path, base_sha, head_sha, render_visual=True, run_spec=True)
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    md = (tmp_path / "cktir-pr-review.md").read_text(encoding="utf-8")
    assert "Channel 2 — Visual Schematic Diff" in md
    assert "Channel 3 — `@spec` Verification Delta" in md
    assert "dc_gain_db" in md
    assert "60.0" in md and "65.0" in md
