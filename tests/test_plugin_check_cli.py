"""R1 tests: honest plugin-check CLI exit codes, no tracebacks, and explicit SKIP matrix rows."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cktir.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[1]
DIFF_STAGE = REPO_ROOT / "examples" / "diff_stage.ckt.json"

EXPECTED_KEYS = {
    "source_frontend",
    "target_backend",
    "design_name",
    "l1_topology_svs",
    "l2_electrical_parity",
    "l3_project_ready",
    "tier",
    "details",
}


def test_plugin_check_uninstalled_and_unknown_backend_exit_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    def _missing_backend(name: str) -> object:
        raise KeyError(f"Unknown backend '{name}'.")

    monkeypatch.setattr("cktir.cli._eda.get_backend", _missing_backend)

    rc = cli_main(["plugin-check", "xschem", str(DIFF_STAGE)])
    captured = capsys.readouterr()
    assert rc == 2
    assert "cktir-eda" in captured.err and 'pip install "cktir[eda]"' in captured.err
    assert "Traceback" not in captured.err

    rc_unk = cli_main(["plugin-check", "nonexistent_tool", str(DIFF_STAGE)])
    captured_unk = capsys.readouterr()
    assert rc_unk == 2
    assert "Unknown backend" in captured_unk.err
    assert "Traceback" not in captured_unk.err


def test_plugin_check_matrix_all_emits_explicit_skip_rows_without_plugins(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("cktir.backend.list_backends", lambda: ["rnl", "sky130", "spice"])

    rc = cli_main(["plugin-check", "all", str(DIFF_STAGE), "--matrix", "--format", "json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    reports = payload["reports"]
    assert len(reports) == 4
    by_backend = {r["target_backend"]: r for r in reports}
    assert set(by_backend) == {"spice", "xschem", "kicad", "ltspice"}
    for r in reports:
        assert set(r.keys()) == EXPECTED_KEYS

    assert by_backend["spice"]["tier"] == "L1"
    assert by_backend["spice"]["l1_topology_svs"] is True
    for missing in ("xschem", "kicad", "ltspice"):
        row = by_backend[missing]
        assert row["tier"] == "SKIP"
        assert row["l1_topology_svs"] is None
        assert row["l2_electrical_parity"] is None
        assert row["l3_project_ready"] is None
        assert 'pip install "cktir[eda]"' in row["details"]

    # Markdown matrix also includes explicit SKIP rows
    rc_md = cli_main(["plugin-check", "all", str(DIFF_STAGE), "--matrix", "--format", "markdown"])
    assert rc_md == 0
    md = capsys.readouterr().out
    assert "**SKIP**" in md and "`xschem`" in md and "`kicad`" in md and "`ltspice`" in md
