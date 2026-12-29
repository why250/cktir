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
_ERC_ERROR_CODES = frozenset({
    "MATCH_UNKNOWN_DEVICE",
    "UNDEFINED_PARAM",
    "NONEMPTY_BLACKBOX",
    "MUTUAL_MISSING_INDUCTOR",
})
_UNRESOLVED_IMPORT_CODES = frozenset({"UNKNOWN_MODULE", "MISSING_IMPORT", "IMPORT_NOT_FOUND"})


@dataclass(frozen=True)
class MergeConflict:
    """Single key-level semantic conflict between ours and theirs relative to base."""

    path: str
    base: Any
    ours: Any
    theirs: Any


@dataclass(frozen=True)
class MergeResult:
    """Outcome of a 3-way semantic merge over CktIR dictionaries."""

    ok: bool
    merged_doc: dict[str, Any]
    conflicts: tuple[MergeConflict, ...]
    erc_error_count: int
    erc_codes: tuple[str, ...]


def _merge_values(
    path: str,
    base: Any,
    ours: Any,
    theirs: Any,
    conflicts: list[MergeConflict],
) -> Any:
    """Recursively 3-way merge JSON values with deterministic key ordering."""
    if ours == theirs:
        return _MISSING if ours is _MISSING else copy.deepcopy(ours)
    if ours == base:
        return _MISSING if theirs is _MISSING else copy.deepcopy(theirs)
    if theirs == base:
        return _MISSING if ours is _MISSING else copy.deepcopy(ours)

    if isinstance(ours, Mapping) and isinstance(theirs, Mapping) and (base is _MISSING or isinstance(base, Mapping)):
        base_map: Mapping[str, Any] = base if isinstance(base, Mapping) else {}
        ordered_keys: list[str] = []
        seen: set[str] = set()
        for src in (base_map, ours, theirs):
            for k in src:
                ks = str(k)
                if ks not in seen:
                    seen.add(ks)
                    ordered_keys.append(ks)

        out: dict[str, Any] = {}
        for k in ordered_keys:
            sub_path = f"{path}.{k}" if path else k
            b_val = base_map.get(k, _MISSING)
            o_val = ours.get(k, _MISSING)
            t_val = theirs.get(k, _MISSING)
            merged_v = _merge_values(sub_path, b_val, o_val, t_val, conflicts)
            if merged_v is not _MISSING:
                out[k] = merged_v
        return out

    conflicts.append(
        MergeConflict(
            path=path,
            base=None if base is _MISSING else copy.deepcopy(base),
            ours=None if ours is _MISSING else copy.deepcopy(ours),
            theirs=None if theirs is _MISSING else copy.deepcopy(theirs),
        )
    )
    return _MISSING if ours is _MISSING else copy.deepcopy(ours)


def _filter_standalone_parse_errors(diags: list[Any], has_imports: bool) -> list[Any]:
    """Keep only structural parse errors, excluding ERC errors and unresolved imports."""
    out = []
    for d in diags:
        if d.severity != "error" or d.code in _ERC_ERROR_CODES:
            continue
        if has_imports and d.code in _UNRESOLVED_IMPORT_CODES:
            continue
        out.append(d)
    return out


def merge_ckt_dicts(
    base: Mapping[str, Any],
    ours: Mapping[str, Any],
    theirs: Mapping[str, Any],
    *,
    run_erc: bool = True,
) -> MergeResult:
    """Perform a 3-way semantic JSON merge on CktIR dictionaries with optional post-merge ERC."""
    conflicts: list[MergeConflict] = []
    merged_raw = _merge_values("", base, ours, theirs, conflicts)
    merged_dict = merged_raw if isinstance(merged_raw, dict) else {}
    formatted = format_ckt_dict(merged_dict) if merged_dict else {}

    parse_errors: list[Any] = []
    erc_codes: tuple[str, ...] = ()
    erc_error_count = 0

    if not conflicts and formatted:
        has_imports = bool(formatted.get("imports"))
        try:
            design = parse_design_dict(formatted, resolve_imports=False)
            parse_errors = _filter_standalone_parse_errors(design.diagnostics, has_imports)
            if run_erc and not parse_errors:
                erc_diags = lint_design(design)
                erc_codes = tuple(sorted({d.code for d in erc_diags}))
                erc_error_count = sum(1 for d in erc_diags if d.severity == "error")
        except Exception:
            parse_errors = [object()]

    ok = len(conflicts) == 0 and len(parse_errors) == 0
    return MergeResult(
        ok=ok,
        merged_doc=formatted,
        conflicts=tuple(conflicts),
        erc_error_count=erc_error_count,
        erc_codes=erc_codes,
    )


def _format_conflict_file(ours_text: str, theirs_text: str, result: MergeResult) -> str:
    """Render standard Git conflict markers annotated with CktIR conflict paths."""
    paths = ", ".join(c.path for c in result.conflicts) if result.conflicts else "parse/erc error"
    return (
        f"<<<<<<< ours (cktir merge-driver conflict: {paths})\n"
        f"{ours_text.rstrip()}\n"
        "=======\n"
        f"{theirs_text.rstrip()}\n"
        ">>>>>>> theirs\n"
    )


def run_git_merge_driver(
    base_path: Path,
    ours_path: Path,
    theirs_path: Path,
    *,
    check_erc: bool = True,
) -> int:
    """Git custom merge driver (%O %A %B). Writes formatted merged JSON into ours_path.

    Returns 0 on clean semantic merge, 1 on true key-level conflict or post-merge error.
    """
    base_p, ours_p, theirs_p = Path(base_path), Path(ours_path), Path(theirs_path)
    try:
        base_text = base_p.read_text(encoding="utf-8")
        ours_text = ours_p.read_text(encoding="utf-8")
        theirs_text = theirs_p.read_text(encoding="utf-8")
        base_doc = json.loads(base_text)
        ours_doc = json.loads(ours_text)
        theirs_doc = json.loads(theirs_text)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cktir merge-driver: failed to read JSON inputs: {exc}", file=sys.stderr)
        return 1

    if not (isinstance(base_doc, dict) and isinstance(ours_doc, dict) and isinstance(theirs_doc, dict)):
        print("cktir merge-driver: all three inputs must be JSON objects.", file=sys.stderr)
        return 1

    result = merge_ckt_dicts(base_doc, ours_doc, theirs_doc, run_erc=check_erc)
    if not result.ok:
        ours_p.write_text(_format_conflict_file(ours_text, theirs_text, result), encoding="utf-8")
        return 1

    if check_erc and result.erc_error_count > 0:
        base_res = merge_ckt_dicts(base_doc, base_doc, base_doc, run_erc=True)
        if result.erc_error_count > base_res.erc_error_count:
            print(
                f"cktir merge-driver: merge introduced ERC error(s): {', '.join(result.erc_codes)}",
                file=sys.stderr,
            )
            ours_p.write_text(_format_conflict_file(ours_text, theirs_text, result), encoding="utf-8")
            return 1

    if check_erc and result.erc_codes:
        print(
            f"cktir merge-driver: post-merge ERC diagnostics: {', '.join(result.erc_codes)}",
            file=sys.stderr,
        )

    ours_p.write_text(json.dumps(result.merged_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0
