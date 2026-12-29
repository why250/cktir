"""Semantic 3-way JSON merge driver for canonical CktIR (.ckt.json) files."""
from __future__ import annotations

import copy
import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .erc import lint_design
from .fmt import format_ckt_dict
from .parser import parse_design_dict

_MISSING = object()
_ERC_ERR_CODES = frozenset({"MATCH_UNKNOWN_DEVICE", "UNDEFINED_PARAM", "NONEMPTY_BLACKBOX", "MUTUAL_MISSING_INDUCTOR"})
_IMPORT_ERR_CODES = frozenset({"UNKNOWN_MODULE", "MISSING_IMPORT", "IMPORT_NOT_FOUND"})


@dataclass(frozen=True)
class MergeConflict:
    path: str
    base: Any
    ours: Any
    theirs: Any


@dataclass(frozen=True)
class MergeResult:
    ok: bool
    merged_doc: dict[str, Any]
    conflicts: tuple[MergeConflict, ...]
    erc_error_count: int
    erc_codes: tuple[str, ...]


def _cp(val: Any) -> Any:
    return _MISSING if val is _MISSING else copy.deepcopy(val)


def _merge_values(path: str, base: Any, ours: Any, theirs: Any, conflicts: list[MergeConflict]) -> Any:
    if ours == theirs or theirs == base:
        return _cp(ours)
    if ours == base:
        return _cp(theirs)
    if isinstance(ours, Mapping) and isinstance(theirs, Mapping) and (base is _MISSING or isinstance(base, Mapping)):
        bmap: Mapping[str, Any] = base if isinstance(base, Mapping) else {}
        out: dict[str, Any] = {}
        for k in dict.fromkeys(str(k) for src in (bmap, ours, theirs) for k in src):
            sub = f"{path}.{k}" if path else k
            mv = _merge_values(sub, bmap.get(k, _MISSING), ours.get(k, _MISSING), theirs.get(k, _MISSING), conflicts)
            if mv is not _MISSING:
                out[k] = mv
        return out
    conflicts.append(MergeConflict(path, None if base is _MISSING else _cp(base), None if ours is _MISSING else _cp(ours), None if theirs is _MISSING else _cp(theirs)))
    return _cp(ours)


def merge_ckt_dicts(
    base: Mapping[str, Any], ours: Mapping[str, Any], theirs: Mapping[str, Any], *, run_erc: bool = True,
) -> MergeResult:
    """Perform a 3-way semantic JSON merge on CktIR dictionaries with optional post-merge ERC."""
    conflicts: list[MergeConflict] = []
    merged_raw = _merge_values("", base, ours, theirs, conflicts)
    formatted = format_ckt_dict(merged_raw) if isinstance(merged_raw, dict) and merged_raw else {}
    parse_errors: list[Any] = []
    erc_codes: tuple[str, ...] = ()
    erc_error_count = 0
    if not conflicts and formatted:
        has_imp = bool(formatted.get("imports"))
        try:
            design = parse_design_dict(formatted, resolve_imports=False)
            parse_errors = [d for d in design.diagnostics if d.severity == "error" and d.code not in _ERC_ERR_CODES and not (has_imp and d.code in _IMPORT_ERR_CODES)]
            if run_erc and not parse_errors:
                erc_diags = lint_design(design)
                erc_codes = tuple(sorted({d.code for d in erc_diags}))
                erc_error_count = sum(1 for d in erc_diags if d.severity == "error")
        except Exception:
            parse_errors = [object()]
    return MergeResult(not conflicts and not parse_errors, formatted, tuple(conflicts), erc_error_count, erc_codes)


def _conflict_text(ours_text: str, theirs_text: str, res: MergeResult) -> str:
    paths = ", ".join(c.path for c in res.conflicts) if res.conflicts else "parse/erc error"
    return f"<<<<<<< ours (cktir merge-driver conflict: {paths})\n{ours_text.rstrip()}\n=======\n{theirs_text.rstrip()}\n>>>>>>> theirs\n"


def run_git_merge_driver(base_path: Path, ours_path: Path, theirs_path: Path, *, check_erc: bool = True) -> int:
    """Git custom merge driver (%O %A %B). Writes formatted merged JSON into ours_path."""
    base_p, ours_p, theirs_p = Path(base_path), Path(ours_path), Path(theirs_path)
    try:
        ours_text, theirs_text = ours_p.read_text(encoding="utf-8"), theirs_p.read_text(encoding="utf-8")
        base_doc, ours_doc, theirs_doc = json.loads(base_p.read_text(encoding="utf-8")), json.loads(ours_text), json.loads(theirs_text)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cktir merge-driver: failed to read JSON inputs: {exc}", file=sys.stderr)
        return 1
    if not all(isinstance(d, dict) for d in (base_doc, ours_doc, theirs_doc)):
        print("cktir merge-driver: all three inputs must be JSON objects.", file=sys.stderr)
        return 1
    res = merge_ckt_dicts(base_doc, ours_doc, theirs_doc, run_erc=check_erc)
    if not res.ok or (check_erc and res.erc_error_count > 0 and res.erc_error_count > merge_ckt_dicts(base_doc, base_doc, base_doc, run_erc=True).erc_error_count):
        ours_p.write_text(_conflict_text(ours_text, theirs_text, res), encoding="utf-8")
        return 1
    if check_erc and res.erc_codes:
        print(f"cktir merge-driver: post-merge ERC diagnostics: {', '.join(res.erc_codes)}", file=sys.stderr)
    ours_p.write_text(json.dumps(res.merged_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0
