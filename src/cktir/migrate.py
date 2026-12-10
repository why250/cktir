"""Deterministic cktir/v0.1 -> cktir/v0.2 migration engine with 1-WL SVS verification."""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fmt import format_ckt_dict
from .parser import _strip_jsonc, load_design, parse_design_dict
from .svs import check_svs

TARGET_SCHEMA = "cktir/v0.2"
SUPPORTED_SOURCE_SCHEMAS = frozenset({"cktir/v0.1", "cktir/v0.2"})
_JSONC_SCHEMA_RE = re.compile(r'("\$schema"\s*:\s*)"cktir/v0\.1"')


@dataclass
class MigrationEntry:
    """Migration result for a single CktIR file."""

    path: Path
    from_schema: str
    to_schema: str
    changed: bool
    written: bool = False
    svs_verified: bool = False
    svs_equivalent: bool | None = None
    changes: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "from_schema": self.from_schema,
            "to_schema": self.to_schema,
            "changed": self.changed,
            "written": self.written,
            "svs_verified": self.svs_verified,
            "svs_equivalent": self.svs_equivalent,
            "changes": self.changes,
            "error": self.error,
        }


@dataclass
class MigrationReport:
    """Aggregated outcome of migrating a CktIR file or directory tree."""

    ok: bool
    check_only: bool
    total_files: int
    changed_files: int
    already_v02: int
    failed_files: int
    entries: list[MigrationEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "check_only": self.check_only,
            "total_files": self.total_files,
            "changed_files": self.changed_files,
            "already_v02": self.already_v02,
            "failed_files": self.failed_files,
            "entries": [e.to_dict() for e in self.entries],
        }


def migrate_doc_v01_to_v02(
    doc: Mapping[str, Any],
    *,
    normalize: bool = True,
) -> tuple[dict[str, Any], list[str]]:
    """Deterministically upgrade an in-memory CktIR dict from v0.1 to v0.2."""
    raw = copy.deepcopy(dict(doc))
    changes: list[str] = []

    src_schema = str(raw.get("$schema") or "")
    if src_schema not in SUPPORTED_SOURCE_SCHEMAS:
        raise ValueError(f"Unsupported $schema '{src_schema}'. Expected one of {sorted(SUPPORTED_SOURCE_SCHEMAS)}.")

    if src_schema != TARGET_SCHEMA:
        raw["$schema"] = TARGET_SCHEMA
        changes.append(f"schema: {src_schema} -> {TARGET_SCHEMA}")

    if "kind" not in raw:
        inferred_kind = "testbench" if "sim" in raw else "module"
        raw["kind"] = inferred_kind
        changes.append(f"kind: added explicit '{inferred_kind}'")

    formatted = format_ckt_dict(raw, normalize_numbers=normalize)
    if formatted != dict(doc) and not changes:
        changes.append("format: canonicalized key order / engineering suffixes")
    return formatted, changes


def _is_cktir_file(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith(".ckt.json") or name.endswith(".ckt.jsonc")


def migrate_file(
    file_path: str | Path,
    *,
    check: bool = False,
    verify_svs: bool = True,
    normalize: bool = True,
) -> MigrationEntry:
    """Migrate a single .ckt.json or .ckt.jsonc file from cktir/v0.1 to cktir/v0.2."""
    path = Path(file_path)
    if not path.is_file():
        return MigrationEntry(
            path=path,
            from_schema="",
            to_schema=TARGET_SCHEMA,
            changed=False,
            error=f"File not found: {path}",
        )

    raw_text = path.read_text(encoding="utf-8")
    is_jsonc = path.name.lower().endswith(".ckt.jsonc")
    try:
        parsed = json.loads(_strip_jsonc(raw_text) if is_jsonc else raw_text)
    except Exception as exc:
        return MigrationEntry(
            path=path,
            from_schema="",
            to_schema=TARGET_SCHEMA,
            changed=False,
            error=f"Failed to parse JSON: {exc}",
        )

    if not isinstance(parsed, dict):
        return MigrationEntry(
            path=path,
            from_schema="",
            to_schema=TARGET_SCHEMA,
            changed=False,
            error="Top-level CktIR document must be a JSON object.",
        )

    from_schema = str(parsed.get("$schema") or "")
    try:
        migrated_doc, changes = migrate_doc_v01_to_v02(parsed, normalize=normalize)
    except ValueError as exc:
        return MigrationEntry(
            path=path,
            from_schema=from_schema,
            to_schema=TARGET_SCHEMA,
            changed=False,
            error=str(exc),
        )

    if is_jsonc:
        # Preserve comments in .ckt.jsonc by only rewriting the $schema literal
        new_text = _JSONC_SCHEMA_RE.sub(rf'\1"{TARGET_SCHEMA}"', raw_text, count=1)
        changed = new_text != raw_text
        if not changed:
            changes = []
        else:
            changes = [f"schema: {from_schema} -> {TARGET_SCHEMA}"]
    else:
        new_text = json.dumps(migrated_doc, indent=2, ensure_ascii=False) + "\n"
        changed = new_text != raw_text

    svs_verified = False
    svs_eq: bool | None = None
    if verify_svs and changed:
        orig_design = load_design(path)
        if orig_design.ok:
            # Parse migrated root with same base_dir for cross-file imports
            mig_parsed = json.loads(_strip_jsonc(new_text) if is_jsonc else new_text)
            mig_design = parse_design_dict(mig_parsed, source_path=path, resolve_imports=True)
            if not mig_design.ok:
                errs = "; ".join(f"{d.code}: {d.message}" for d in mig_design.diagnostics if d.severity == "error")
                return MigrationEntry(
                    path=path,
                    from_schema=from_schema,
                    to_schema=TARGET_SCHEMA,
                    changed=changed,
                    changes=changes,
                    error=f"Migrated document failed validation: {errs}",
                )
            svs_res = check_svs(orig_design, mig_design)
            svs_verified = True
            svs_eq = svs_res.equivalent
            if not svs_eq:
                return MigrationEntry(
                    path=path,
                    from_schema=from_schema,
                    to_schema=TARGET_SCHEMA,
                    changed=changed,
                    svs_verified=True,
                    svs_equivalent=False,
                    changes=changes,
                    error=f"1-WL SVS equivalence check failed: {svs_res.summary}",
                )

    written = False
    if changed and not check:
        path.write_text(new_text, encoding="utf-8")
        written = True

    return MigrationEntry(
        path=path,
        from_schema=from_schema,
        to_schema=TARGET_SCHEMA,
        changed=changed,
        written=written,
        svs_verified=svs_verified,
        svs_equivalent=svs_eq,
        changes=changes,
    )


def migrate_path(
    target: str | Path,
    *,
    check: bool = False,
    verify_svs: bool = True,
    normalize: bool = True,
) -> MigrationReport:
    """Migrate a single CktIR file or recursively migrate all CktIR files under a directory."""
    root = Path(target)
    if root.is_file():
        files = [root]
    elif root.is_dir():
        files = sorted(p for p in root.rglob("*") if p.is_file() and _is_cktir_file(p))
    else:
        return MigrationReport(
            ok=False,
            check_only=check,
            total_files=0,
            changed_files=0,
            already_v02=0,
            failed_files=1,
            entries=[
                MigrationEntry(
                    path=root,
                    from_schema="",
                    to_schema=TARGET_SCHEMA,
                    changed=False,
                    error=f"Path not found: {root}",
                )
            ],
        )

    entries = [migrate_file(f, check=check, verify_svs=verify_svs, normalize=normalize) for f in files]
    failed = sum(1 for e in entries if e.error)
    changed = sum(1 for e in entries if e.changed and not e.error)
    already = sum(1 for e in entries if not e.changed and not e.error)
    ok = (failed == 0) and (changed == 0 if check else True)
    return MigrationReport(
        ok=ok,
        check_only=check,
        total_files=len(entries),
        changed_files=changed,
        already_v02=already,
        failed_files=failed,
        entries=entries,
    )
