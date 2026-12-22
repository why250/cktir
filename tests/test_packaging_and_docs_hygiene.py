"""Packaging metadata and documentation hygiene tests (v4.3.2 plan P1/P2)."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import cktir
from cktir.mcp_server import CORE_MCP_TOOL_NAMES, MCP_TOOLS

REPO_ROOT = Path(__file__).resolve().parent.parent

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.MULTILINE)


def _github_slug(heading: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"\s+", "-", text)
    return text


def _heading_anchors(md_path: Path) -> set[str]:
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    for line in md_path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(line)
        if not m:
            continue
        base = _github_slug(m.group(1))
        idx = counts.get(base, 0)
        counts[base] = idx + 1
        anchors.add(base if idx == 0 else f"{base}-{idx}")
    return anchors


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
    assert extras.get("schematic") in (["cktir-flow>=0.8.0"], ["cktir-flow>=0.9.0"])
    assert extras.get("eda") == ["cktir-eda>=0.5.0"]
    for extra_name, deps in extras.items():
        for dep in deps:
            assert "highspy" not in dep.lower(), f"Unused highspy dependency found in extra {extra_name}"


def test_internal_markdown_links_resolve() -> None:
    root_docs = sorted((REPO_ROOT / "docs").glob("*.md"))
    assert len(root_docs) <= 6, f"Root docs/ has {len(root_docs)} markdown files (max 6): {[p.name for p in root_docs]}"

    walkthrough_readme = REPO_ROOT / "examples" / "mcp_5t_ota_walkthrough" / "README.md"
    checked_files = [REPO_ROOT / "README.md", REPO_ROOT / "CONTRIBUTING.md", walkthrough_readme, *root_docs]
    broken: list[str] = []
    anchor_cache: dict[Path, set[str]] = {}

    for src in checked_files:
        text = src.read_text(encoding="utf-8")
        # Strip fenced code blocks before scanning links.
        stripped = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for match in _MD_LINK_RE.finditer(stripped):
            raw_target = match.group(1).strip().split()[0]
            if raw_target.startswith(("http://", "https://", "mailto:")):
                continue
            path_part, _, frag = raw_target.partition("#")
            target = (src.parent / path_part).resolve() if path_part else src.resolve()
            if not target.exists():
                broken.append(f"{src.relative_to(REPO_ROOT)} -> {raw_target} (missing target)")
                continue
            if frag and target.is_file() and target.suffix.lower() == ".md":
                if target not in anchor_cache:
                    anchor_cache[target] = _heading_anchors(target)
                if frag.lower() not in anchor_cache[target]:
                    broken.append(f"{src.relative_to(REPO_ROOT)} -> {raw_target} (missing anchor #{frag})")

    assert not broken, "Broken internal markdown links:\n" + "\n".join(broken)


def test_readme_includes_mcp_quickstart_and_walkthrough_link() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert '"mcpServers"' in readme
    assert '"command": "cktir"' in readme
    assert "examples/mcp_5t_ota_walkthrough/README.md" in readme


def test_readme_builtin_backends_and_mcp_counts_match_code() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    builtin_backends = sorted(pyproject["project"]["entry-points"]["cktir.backends"].keys())
    assert builtin_backends == ["rnl", "sky130", "spice"]

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    for line in readme.splitlines():
        if "Built-in:" in line:
            for external in ("kicad", "xschem", "ltspice"):
                assert external not in line.lower(), (
                    f"README.md lists external cktir-eda backend {external!r} as Built-in: {line}"
                )

    core_count = len(CORE_MCP_TOOL_NAMES)
    full_count = len(MCP_TOOLS)
    assert f"`{core_count}` core / `{full_count}` full" in readme, (
        f"README.md missing exact MCP tool count '`{core_count}` core / `{full_count}` full'"
    )
