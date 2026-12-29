"""Tests for Ruff-style CktIR AST/IR linter (`cktir check`), TOML config, and auto-fix."""

from __future__ import annotations

import json
from pathlib import Path

from cktir.cli import main as cli_main
from cktir.linter import RULE_CATALOG, LintConfig, check_paths, load_lint_config
from cktir.parser import load_design
from cktir.svs import check_svs


def _sample_dirty_ckt() -> dict:
    """Return a circuit with F001 (unsorted/1000n), F002 (dup @match), E002 (bulk tie), M001 (match drift)."""
    return {
        "devices": {
            "M2": "nmos (out_n in_n tail B=VDD) w=1000n l=180n",
            "M1": "nmos (out_p in_p tail B=VSS) w=2u l=180n",
            "R2": "res (VDD out_n) 10k",
            "R1": "res (VDD out_p) 10k",
            "Mtail": "nmos (tail vbias VSS B=VSS) w=4u l=180n",
        },
        "constraints": {
            "match": [
                ["M1", "M2"],
                ["M2", "M1"],
            ]
        },
        "ports": {
            "in_p": "in",
            "in_n": "in",
            "out_p": "out",
            "out_n": "out",
            "vbias": "in",
            "VDD": "inout",
            "VSS": "inout",
        },
        "module": "DIFF_LINT_DEMO",
        "kind": "module",
        "$schema": "cktir/v0.2",
    }


def test_rule_catalog_unique_codes_and_cli_list_rules(capsys) -> None:
    codes = [r.code for r in RULE_CATALOG]
    assert len(codes) == len(set(codes))
    rc = cli_main(["check", "--list-rules"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "E002" in out and "INVERTED_BULK_TIE" in out
    assert "M001" in out and "MATCH_PARAM_DRIFT" in out
    assert "F001" in out and "F002" in out


def test_toml_config_discovery_cktir_toml_and_pyproject(tmp_path: Path) -> None:
    # 1. pyproject.toml [tool.cktir.lint]
    (tmp_path / "pyproject.toml").write_text(
        '[tool.cktir.lint]\nselect = ["E", "M"]\nignore = ["M001"]\nmax-devices-per-module = 42\n',
        encoding="utf-8",
    )
    sub = tmp_path / "blocks"
    sub.mkdir()
    cfg = load_lint_config(sub)
    assert cfg.select == ("E", "M")
    assert cfg.ignore == ("M001",)
    assert cfg.max_devices_per_module == 42
    assert cfg.is_enabled("E002", "INVERTED_BULK_TIE") is True
    assert cfg.is_enabled("M001", "MATCH_PARAM_DRIFT") is False
    assert cfg.is_enabled("F001", "UNFORMATTED_IR") is False

    # 2. cktir.toml takes precedence over pyproject.toml
    (tmp_path / "cktir.toml").write_text(
        '[lint]\nselect = ["ALL"]\nignore = ["INVERTED_BULK_TIE"]\n',
        encoding="utf-8",
    )
    cfg2 = load_lint_config(sub)
    assert cfg2.is_enabled("E002", "INVERTED_BULK_TIE") is False
    assert cfg2.is_enabled("F001", "UNFORMATTED_IR") is True


def test_safe_fix_heals_f001_f002_with_svs_and_leaves_electrical_untouched(tmp_path: Path) -> None:
    ckt = tmp_path / "diff_lint_demo.ckt.json"
    ckt.write_text(json.dumps(_sample_dirty_ckt(), indent=4), encoding="utf-8")
    before_design = load_design(ckt)

    # First check detects F001, F002, E002, M001
    rep0 = check_paths([ckt], config=LintConfig())
    codes0 = {f.rule_code for f in rep0.findings}
    assert {"F001", "F002", "E002", "M001"} <= codes0
    assert rep0.ok is False

    # Safe --fix heals F001 & F002, preserves 1-WL SVS, and does NOT touch E002/M001
    rep1 = check_paths([ckt], config=LintConfig(), fix=True, unsafe_fixes=False)
    assert rep1.fixed_count >= 2
    remaining_codes = {f.rule_code for f in rep1.findings if not f.fixed}
    assert "F001" not in remaining_codes
    assert "F002" not in remaining_codes
    assert "E002" in remaining_codes
    assert "M001" in remaining_codes

    after_design = load_design(ckt)
    assert check_svs(before_design, after_design).equivalent is True


def test_unsafe_fix_heals_inverted_bulk_and_match_drift_to_zero_findings(tmp_path: Path) -> None:
    ckt = tmp_path / "diff_lint_demo.ckt.json"
    ckt.write_text(json.dumps(_sample_dirty_ckt(), indent=4), encoding="utf-8")

    # --diff dry-run must not mutate file on disk
    orig_text = ckt.read_text(encoding="utf-8")
    diff_rep = check_paths([ckt], config=LintConfig(), fix=True, unsafe_fixes=True, show_diff=True)
    assert str(ckt.resolve()) in diff_rep.diffs
    assert ckt.read_text(encoding="utf-8") == orig_text

    # Real --fix --unsafe-fixes repairs E002, M001, F001, F002 cleanly
    rep = check_paths([ckt], config=LintConfig(), fix=True, unsafe_fixes=True)
    assert rep.ok is True
    assert rep.remaining_count == 0
    assert rep.fixed_count >= 4

    healed = json.loads(ckt.read_text(encoding="utf-8"))
    assert "B=VSS" in healed["devices"]["M2"]
    assert "w=2u" in healed["devices"]["M2"]
    assert len(healed["constraints"]["match"]) == 1


def test_cli_check_directory_json_and_select_ignore(tmp_path: Path, capsys) -> None:
    sub = tmp_path / "cells"
    sub.mkdir()
    ckt = sub / "dirty.ckt.json"
    ckt.write_text(json.dumps(_sample_dirty_ckt(), indent=2), encoding="utf-8")

    # Failing check with --json
    rc = cli_main(["check", str(sub), "--select", "E,M", "--json"])
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["files_checked"] == 1
    assert {f["rule_code"] for f in payload["findings"]} == {"E002", "M001"}

    # Ignoring E002 and M001 makes --select E,M pass
    rc2 = cli_main(["check", str(sub), "--select", "E,M", "--ignore", "E002,M001", "--json"])
    assert rc2 == 0
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["ok"] is True
    assert payload2["remaining_count"] == 0
