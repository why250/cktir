"""Contract tests for tiered fast PR CI workflow (.github/workflows/ci.yml)."""
from __future__ import annotations

from pathlib import Path


def test_ci_workflow_enforces_tiered_fast_pr_gate_and_full_matrix() -> None:
    ci_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
    wf = ci_path.read_text(encoding="utf-8")

    assert "cancel-in-progress: true" in wf
    assert "astral-sh/setup-uv@v5" in wf
    assert "pytest -n auto" in wf
    assert "full_matrix:" in wf
    assert "full-ci" in wf
    assert "test-compat:" in wf
    assert "wheel-install-check:" in wf
