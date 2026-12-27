"""Cross-repo documentation drift & retired-contract guardrails.

Runs in the fast ``docs-and-changes`` CI job (even on docs-only PRs) and in
the nightly cross-repo matrix so retired contracts (``semantic-layout-plan-v3``,
``compile_with_snapshot``, ``highspy``, legacy ``P1-P7``) cannot silently creep
back into active architecture, paper, or README documentation.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

ACTIVE_DOCS: tuple[str, ...] = (
    "README.md",
    "docs/architecture.md",
    "docs/papers/gauge-invariant-analog-schematic-textualization.md",
)

# Retired contract tokens that must not appear in active docs unless the same
# line explicitly marks them as historical/retired/replaced.
RETIRED_TERM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("semantic-layout-plan-v3", re.compile(r"semantic-layout-plan-v3", re.IGNORECASE)),
    ("compile_with_snapshot", re.compile(r"\bcompile_with_snapshot\b")),
    ("highspy", re.compile(r"\bhighspy\b", re.IGNORECASE)),
    ("P1-P7", re.compile(r"\bP1[–-]P7\b")),
    ("rnl core 0.6", re.compile(r"rnl\s+core\s+0\.6", re.IGNORECASE)),
)

HISTORICAL_QUALIFIER_RE = re.compile(
    r"\b(retir(?:ed|ement|ing)|legacy|supersed(?:ed|ing)|historical|removed|replaced|formerly|upgraded\s+from)\b",
    re.IGNORECASE,
)


def test_active_docs_have_no_unguarded_retired_terms() -> None:
    violations: list[str] = []
    for rel_path in ACTIVE_DOCS:
        doc_path = REPO_ROOT / rel_path
        assert doc_path.is_file(), f"Missing active doc: {rel_path}"
        for lineno, line in enumerate(doc_path.read_text(encoding="utf-8").splitlines(), start=1):
            for label, pattern in RETIRED_TERM_PATTERNS:
                if pattern.search(line) and not HISTORICAL_QUALIFIER_RE.search(line):
                    violations.append(f"{rel_path}:{lineno} mentions retired term {label!r} without historical qualifier: {line.strip()}")
    assert not violations, "Documentation drift detected:\n" + "\n".join(violations)


def test_readme_tracks_all_four_touchstones_and_t3_report() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    for idx in range(1, 5):
        assert f"**T{idx} —" in readme, f"README.md missing T{idx} Touchstone status row"
    assert "docs/reports/touchstone3_serdes_level0_vs_level1.md" in readme, (
        "README.md must link to the Touchstone 3 Level-0 vs Level-1 comparison report"
    )
    assert (REPO_ROOT / "docs/reports/touchstone3_serdes_level0_vs_level1.md").is_file()


def test_changelog_keeps_unreleased_section() -> None:
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in changelog, "CHANGELOG.md must keep an '## [Unreleased]' section"


def test_architecture_locks_dual_channel_geometry_and_staged_sequence() -> None:
    arch = (REPO_ROOT / "docs/architecture.md").read_text(encoding="utf-8")
    for required in (
        "### Staged Execution Sequence (Near-Term vs. Long-Term)",
        ".icproj.json",
        "ModuleGeometryPlan",
        "RLVR",
        "ΔE",
        "ΔM",
        "ΔT",
        "gm/Id",
        "Foundational Delivery Principle",
        "FIRRTL",
        "CIRCT",
        "Structural Gap Filled by CktIR",
    ):
        assert required in arch, f"docs/architecture.md missing required strategic contract marker {required!r}"
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "#staged-execution-sequence-near-term-vs-long-term" in agents, (
        "AGENTS.md must link to docs/architecture.md#staged-execution-sequence-near-term-vs-long-term"
    )
