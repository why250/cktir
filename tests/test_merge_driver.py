"""Tests for semantic 3-way Git merge driver (src/cktir/merge_driver.py)."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

from cktir.merge_driver import MergeConflict, MergeResult, merge_ckt_dicts, run_git_merge_driver

_BASE_OTA: dict = {
    "$schema": "cktir/v0.2",
    "module": "diff_pair",
    "kind": "module",
    "params": {"wf": "10u", "lf": "180n"},
    "ports": {
        "INP": "in signal",
        "INN": "in signal",
        "OUTP": "out signal",
        "OUTN": "out signal",
        "VDD": "inout power",
        "VSS": "inout power",
    },
    "devices": {
        "M1": "nmos.svt (OUTN INP TAIL B=VSS) w={wf} l={lf}",
        "M2": "nmos.svt (OUTP INN TAIL B=VSS) w={wf} l={lf}",
        "M3": "nmos.svt (TAIL VB VSS B=VSS) w=20u l=360n",
        "R1": "res (VDD OUTN) 10k",
        "R2": "res (VDD OUTP) 10k",
        "R3": "res (VDD VB) 50k",
    },
}


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=check,
    )


def _init_repo_with_driver(tmp_path: Path, base_doc: dict) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "CktIR Test")
    _git(repo, "config", "user.email", "test@cktir.dev")

    driver_cmd = (
        f'"{sys.executable}" -c '
        '"import sys; from pathlib import Path; '
        'from cktir.merge_driver import run_git_merge_driver; '
        'sys.exit(run_git_merge_driver(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])))" '
        "%O %A %B"
    )
    _git(repo, "config", "merge.cktir.name", "CktIR semantic JSON merge driver")
    _git(repo, "config", "merge.cktir.driver", driver_cmd)

    (repo / ".gitattributes").write_text("*.ckt.json merge=cktir\n", encoding="utf-8")
    (repo / "cell.ckt.json").write_text(json.dumps(base_doc, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", ".gitattributes", "cell.ckt.json")
    _git(repo, "commit", "-m", "base")
    return repo


def test_merge_ckt_dicts_adjacent_devices_clean() -> None:
    ours = copy.deepcopy(_BASE_OTA)
    theirs = copy.deepcopy(_BASE_OTA)
    ours["devices"]["M1"] = "nmos.svt (OUTN INP TAIL B=VSS) w=12u l={lf}"
    theirs["devices"]["M2"] = "nmos.svt (OUTP INN TAIL B=VSS) w=14u l={lf}"

    res = merge_ckt_dicts(_BASE_OTA, ours, theirs)
    assert isinstance(res, MergeResult)
    assert res.ok is True
    assert res.conflicts == ()
    assert "w=12u" in res.merged_doc["devices"]["M1"]
    assert "w=14u" in res.merged_doc["devices"]["M2"]
    assert res.erc_error_count == 0


def test_merge_ckt_dicts_same_device_conflict() -> None:
    ours = copy.deepcopy(_BASE_OTA)
    theirs = copy.deepcopy(_BASE_OTA)
    ours["devices"]["M1"] = "nmos.svt (OUTN INP TAIL B=VSS) w=12u l={lf}"
    theirs["devices"]["M1"] = "nmos.svt (OUTN INP TAIL B=VSS) w=16u l={lf}"

    res = merge_ckt_dicts(_BASE_OTA, ours, theirs)
    assert res.ok is False
    assert len(res.conflicts) == 1
    assert isinstance(res.conflicts[0], MergeConflict)
    assert res.conflicts[0].path == "devices.M1"
    assert "w=12u" in res.conflicts[0].ours
    assert "w=16u" in res.conflicts[0].theirs


def test_merge_ckt_dicts_post_merge_erc_catches_dangling_net() -> None:
    """Branch A deletes R3 (leaving VB single-ended on M3.G) while Branch B adds a device on a fresh dangling net."""
    ours = copy.deepcopy(_BASE_OTA)
    theirs = copy.deepcopy(_BASE_OTA)
    del ours["devices"]["R3"]
    theirs["devices"]["C_STRAY"] = "cap (OUTP ORPHAN_NET) 10f"

    res = merge_ckt_dicts(_BASE_OTA, ours, theirs, run_erc=True)
    assert res.ok is True
    assert "DANGLING_NET" in res.erc_codes


def test_real_git_adjacent_device_merge_zero_conflicts(tmp_path: Path) -> None:
    repo = _init_repo_with_driver(tmp_path, _BASE_OTA)

    _git(repo, "checkout", "-b", "branch-a")
    doc_a = json.loads((repo / "cell.ckt.json").read_text(encoding="utf-8"))
    doc_a["devices"]["M1"] = "nmos.svt (OUTN INP TAIL B=VSS) w=15u l={lf}"
    (repo / "cell.ckt.json").write_text(json.dumps(doc_a, indent=2) + "\n", encoding="utf-8")
    _git(repo, "commit", "-am", "resize M1")

    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "branch-b")
    doc_b = json.loads((repo / "cell.ckt.json").read_text(encoding="utf-8"))
    doc_b["devices"]["M2"] = "nmos.svt (OUTP INN TAIL B=VSS) w=18u l={lf}"
    (repo / "cell.ckt.json").write_text(json.dumps(doc_b, indent=2) + "\n", encoding="utf-8")
    _git(repo, "commit", "-am", "resize M2")

    merge_proc = _git(repo, "merge", "--no-edit", "branch-a", check=False)
    assert merge_proc.returncode == 0, merge_proc.stderr + merge_proc.stdout

    merged = json.loads((repo / "cell.ckt.json").read_text(encoding="utf-8"))
    assert "w=15u" in merged["devices"]["M1"]
    assert "w=18u" in merged["devices"]["M2"]


def test_real_git_true_same_device_conflict_exits_nonzero(tmp_path: Path) -> None:
    repo = _init_repo_with_driver(tmp_path, _BASE_OTA)

    _git(repo, "checkout", "-b", "branch-a")
    doc_a = json.loads((repo / "cell.ckt.json").read_text(encoding="utf-8"))
    doc_a["devices"]["M1"] = "nmos.svt (OUTN INP TAIL B=VSS) w=12u l={lf}"
    (repo / "cell.ckt.json").write_text(json.dumps(doc_a, indent=2) + "\n", encoding="utf-8")
    _git(repo, "commit", "-am", "M1 -> 12u")

    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "branch-b")
    doc_b = json.loads((repo / "cell.ckt.json").read_text(encoding="utf-8"))
    doc_b["devices"]["M1"] = "nmos.svt (OUTN INP TAIL B=VSS) w=24u l={lf}"
    (repo / "cell.ckt.json").write_text(json.dumps(doc_b, indent=2) + "\n", encoding="utf-8")
    _git(repo, "commit", "-am", "M1 -> 24u")

    merge_proc = _git(repo, "merge", "--no-edit", "branch-a", check=False)
    assert merge_proc.returncode != 0
    conflict_text = (repo / "cell.ckt.json").read_text(encoding="utf-8")
    assert "<<<<<<< ours" in conflict_text
    assert "devices.M1" in conflict_text


def test_run_git_merge_driver_rejects_new_erc_error(tmp_path: Path) -> None:
    base = copy.deepcopy(_BASE_OTA)
    base["constraints"] = {"match": [["M1", "M2"]]}
    ours = copy.deepcopy(base)
    theirs = copy.deepcopy(base)
    del ours["devices"]["M2"]
    theirs["params"]["wf"] = "12u"

    b_p, o_p, t_p = tmp_path / "base.json", tmp_path / "ours.json", tmp_path / "theirs.json"
    b_p.write_text(json.dumps(base, indent=2), encoding="utf-8")
    o_p.write_text(json.dumps(ours, indent=2), encoding="utf-8")
    t_p.write_text(json.dumps(theirs, indent=2), encoding="utf-8")

    # Deleting M2 while constraints.match still references M2 introduces MATCH_UNKNOWN_DEVICE (severity=error)
    assert run_git_merge_driver(b_p, o_p, t_p, check_erc=True) == 1
    # With check_erc=False, structural merge succeeds
    o_p.write_text(json.dumps(ours, indent=2), encoding="utf-8")
    assert run_git_merge_driver(b_p, o_p, t_p, check_erc=False) == 0
