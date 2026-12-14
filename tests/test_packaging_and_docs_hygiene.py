"""Packaging metadata and documentation hygiene tests (v4.3.2 plan P1/P2)."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import cktir

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_version_matches_package_and_readme_badge() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = pyproject["project"]["version"]
    assert version == cktir.__version__

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    badge_match = re.search(r"img\.shields\.io/badge/version-([0-9]+\.[0-9]+\.[0-9]+)-blue\.svg", readme)
    assert badge_match is not None, "README.md is missing a version badge"
    assert badge_match.group(1) == version

    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{version}]" in changelog, f"CHANGELOG.md missing section for {version}"


def test_no_unused_optional_dependencies_in_pyproject() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    assert project.get("dependencies") == []
    assert "schematic renderer" not in project.get("description", "").lower()

    extras = project.get("optional-dependencies", {})
    assert "milp" not in extras
    assert extras.get("schematic") == ["cktir-flow>=0.8.0"]
    for extra_name, deps in extras.items():
        for dep in deps:
            assert "highspy" not in dep.lower(), f"Unused highspy dependency found in extra {extra_name}"
