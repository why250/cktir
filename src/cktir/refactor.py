"""Guarded AST refactoring primitives with automatic constraints.match synchronization."""
from __future__ import annotations

import copy
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fmt import format_ckt_dict
from .index import build_design_index
from .parser import _LINE_WITH_PARENS_RE, _tokenize_args, load_design, parse_design_dict


@dataclass(frozen=True)
class EditResult:
    """Structured summary of a guarded AST edit transaction."""

    file: Path
    operation: str
    updated_targets: list[str] = field(default_factory=list)
    synced_match_devices: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": str(self.file), "operation": self.operation, "updated_targets": self.updated_targets,
            "synced_match_devices": self.synced_match_devices,
        }


@dataclass(frozen=True)
class TransactIssue:
    """Single aggregated validation error within a batch transaction."""

    op_index: int
    op_kind: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {"op_index": self.op_index, "op_kind": self.op_kind, "message": self.message}


@dataclass(frozen=True)
class TransactResult:
    """Structured receipt for an atomic, optimistic-locked batch transaction."""

    file: Path
    ok: bool
    applied: bool
    dry_run: bool
    previous_merkle: str
    new_merkle: str
    error_code: str = ""
    issues: list[TransactIssue] = field(default_factory=list)
    updated_targets: list[str] = field(default_factory=list)
    synced_match_devices: list[str] = field(default_factory=list)
    diff: dict[str, dict[str, Any]] = field(default_factory=dict)
    diagnostics: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "file": str(self.file), "ok": self.ok, "applied": self.applied, "dry_run": self.dry_run,
            "previous_merkle": self.previous_merkle, "new_merkle": self.new_merkle,
            "updated_targets": self.updated_targets, "synced_match_devices": self.synced_match_devices,
            "diff": self.diff, "diagnostics": self.diagnostics,
        }
        if self.error_code:
            payload["error_code"] = self.error_code
        if self.issues:
            payload["issues"] = [i.to_dict() for i in self.issues]
        return payload


def _find_matched_peers(data: dict[str, Any], ref: str) -> list[str]:
    match_groups = (data.get("constraints") or {}).get("match") or []
    peers: list[str] = []
    for group in match_groups:
        if isinstance(group, list) and ref in group:
            for item in group:
                if str(item) != ref and str(item) not in peers:
                    peers.append(str(item))
    return peers


def _update_device_line_params(raw_line: str, updates: dict[str, str]) -> str:
    m = _LINE_WITH_PARENS_RE.match(raw_line.strip())
    if not m:
        raise ValueError(f"Invalid device line syntax: '{raw_line}'")
    head = m.group("head").strip()
    pins = " ".join(m.group("pins").strip().split())
    tail_tokens = _tokenize_args(m.group("tail").strip())

    remaining = dict(updates)
    out_tokens: list[str] = []
    has_value = False

    for idx, tok in enumerate(tail_tokens):
        if "=" in tok and not tok.startswith("{"):
            k, _ = tok.split("=", 1)
            if k in remaining:
                out_tokens.append(f"{k}={remaining.pop(k)}")
            else:
                out_tokens.append(tok)
        elif idx == 0:
            has_value = True
            if "value" in remaining:
                out_tokens.append(remaining.pop("value"))
            else:
                out_tokens.append(tok)
        else:
            out_tokens.append(tok)

    if "value" in remaining and not has_value:
        out_tokens.insert(0, remaining.pop("value"))
    for k, v in remaining.items():
        out_tokens.append(f"{k}={v}")

    tail_str = " ".join(out_tokens)
    return f"{head} ({pins}) {tail_str}".rstrip()


def _apply_set_device_in_dict(
    data: dict[str, Any], ref: str, updates: dict[str, str], *, sync_match: bool = True,
) -> tuple[list[str], list[str]]:
    devices = data.get("devices")
    if not isinstance(devices, dict) or ref not in devices:
        raise KeyError(f"Device '{ref}' not found.")
    if not updates:
        raise ValueError(f"No parameter updates provided for device '{ref}'.")

    peers = _find_matched_peers(data, ref) if sync_match else []
    targets = [ref] + [p for p in peers if p in devices]

    for dev_ref in targets:
        devices[dev_ref] = _update_device_line_params(str(devices[dev_ref]), updates)

    return targets, [p for p in peers if p in devices]


def set_device_params(
    path: str | Path, ref: str, updates: dict[str, str], *, sync_match: bool = True, write: bool = True,
) -> EditResult:
    """Safely update device parameter(s), automatically syncing matched peers in constraints.match."""
    target = Path(path)
    data = json.loads(target.read_text(encoding="utf-8"))
    targets, synced_peers = _apply_set_device_in_dict(data, ref, updates, sync_match=sync_match)

    formatted = format_ckt_dict(data, normalize_numbers=True)
    # Guard: validate updated module (with external imports if present) before writing
    check = parse_design_dict(formatted, source_path=target, resolve_imports=True)
    if not check.ok:
        errs = "; ".join(f"{d.code}: {d.message}" for d in check.diagnostics if d.severity == "error")
        raise ValueError(f"Guarded edit rejected (invalid resulting IR): {errs}")

    if write:
        target.write_text(json.dumps(formatted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return EditResult(file=target, operation="set-device", updated_targets=targets, synced_match_devices=synced_peers)


def _replace_pin_net(raw_line: str, old_net: str, new_net: str, *, is_instance: bool) -> tuple[str, bool]:
    m = _LINE_WITH_PARENS_RE.match(raw_line.strip())
    if not m:
        return raw_line, False
    head = m.group("head").strip()
    pin_tokens = _tokenize_args(m.group("pins").strip())
    tail = m.group("tail").strip()
    changed = False
    new_pins: list[str] = []

    for tok in pin_tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            if v == old_net:
                new_pins.append(f"{k}={new_net}")
                changed = True
            else:
                new_pins.append(tok)
        elif not is_instance and tok == old_net:
            new_pins.append(new_net)
            changed = True
        else:
            new_pins.append(tok)

    rebuilt = f"{head} ({' '.join(new_pins)})"
    if tail:
        rebuilt = f"{rebuilt} {tail}"
    return rebuilt, changed


def _apply_rename_net_in_dict(data: dict[str, Any], old_net: str, new_net: str) -> list[str]:
    ports = data.get("ports") or {}
    if old_net in ports:
        raise ValueError(f"'{old_net}' is a module port; use port-level rename instead of rename-net.")
    if new_net in ports:
        raise ValueError(f"Target net '{new_net}' collides with an existing port.")

    updated: list[str] = []
    devices = data.get("devices") or {}
    for ref, line in list(devices.items()):
        new_line, changed = _replace_pin_net(str(line), old_net, new_net, is_instance=False)
        if changed:
            devices[ref] = new_line
            updated.append(f"devices.{ref}")

    instances = data.get("instances") or {}
    for iname, line in list(instances.items()):
        new_line, changed = _replace_pin_net(str(line), old_net, new_net, is_instance=True)
        if changed:
            instances[iname] = new_line
            updated.append(f"instances.{iname}")

    if not updated:
        raise KeyError(f"Net '{old_net}' not found.")

    hints = data.get("hints")
    if isinstance(hints, dict) and isinstance(hints.get("flow"), list):
        hints["flow"] = [
            [new_net if item == old_net else item for item in path_list]
            if isinstance(path_list, list)
            else path_list
            for path_list in hints["flow"]
        ]
    sem = data.get("semantics")
    if isinstance(sem, dict):
        if isinstance(sem.get("rails"), dict):
            for rk, rlist in sem["rails"].items():
                if isinstance(rlist, list):
                    sem["rails"][rk] = [new_net if n == old_net else n for n in rlist]
        for sk, fk in (("signal_paths", "path"), ("intent_notes", "refs")):
            if isinstance(sem.get(sk), list):
                for idx, entry in enumerate(sem[sk]):
                    if isinstance(entry, list):
                        sem[sk][idx] = [new_net if x == old_net else x for x in entry]
                    elif isinstance(entry, dict) and isinstance(entry.get(fk), list):
                        entry[fk] = [new_net if x == old_net else x for x in entry[fk]]
        if isinstance(sem.get("feedback_nets"), list):
            sem["feedback_nets"] = [
                new_net if fb == old_net else ({**fb, "net": new_net} if isinstance(fb, dict) and fb.get("net") == old_net else fb)
                for fb in sem["feedback_nets"]
            ]
        if isinstance(sem.get("motifs"), list):
            for m in sem["motifs"]:
                if isinstance(m, dict) and isinstance(m.get("nets"), dict):
                    m["nets"] = {k: (new_net if v == old_net else v) for k, v in m["nets"].items()}
    return updated


def rename_net(path: str | Path, old_net: str, new_net: str, *, write: bool = True) -> EditResult:
    """Safely rename an internal net across all devices, instances, and hints.flow."""
    target = Path(path)
    data = json.loads(target.read_text(encoding="utf-8"))
    updated = _apply_rename_net_in_dict(data, old_net, new_net)

    formatted = format_ckt_dict(data, normalize_numbers=False)
    check = parse_design_dict(formatted, source_path=target, resolve_imports=True)
    if not check.ok:
        errs = "; ".join(f"{d.code}: {d.message}" for d in check.diagnostics if d.severity == "error")
        raise ValueError(f"Guarded rename-net rejected (invalid resulting IR): {errs}")
    if write:
        target.write_text(json.dumps(formatted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return EditResult(file=target, operation="rename-net", updated_targets=updated)


def _compute_compact_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Compute a minimal key-level diff across devices, instances, and hints."""
    diff: dict[str, dict[str, Any]] = {}
    for section in ("devices", "instances"):
        b_sec = before.get(section) or {}
        a_sec = after.get(section) or {}
        for key in sorted(set(b_sec) | set(a_sec)):
            if b_sec.get(key) != a_sec.get(key):
                diff[f"{section}.{key}"] = {"before": b_sec.get(key), "after": a_sec.get(key)}
    if before.get("hints") != after.get("hints"):
        diff["hints"] = {"before": before.get("hints"), "after": after.get("hints")}
    return diff


def _root_merkle_hash(file_path: Path) -> str:
    design = load_design(file_path)
    entries = build_design_index(design)
    for entry in entries:
        if entry.name == design.root.name:
            return entry.merkle_hash
    return entries[-1].merkle_hash if entries else ""


def transact_edits(
    path: str | Path, ops: Sequence[dict[str, Any]], *, expected_merkle: str = "", dry_run: bool = False,
) -> TransactResult:
    """Execute an atomic, optimistic-locked batch of guarded IR edits."""
    target = Path(path)
    current_merkle = _root_merkle_hash(target)

    if expected_merkle:
        expected = expected_merkle.strip()
        if len(expected) < 8 or not current_merkle.startswith(expected):
            return TransactResult(
                file=target,
                ok=False,
                applied=False,
                dry_run=dry_run,
                previous_merkle=current_merkle,
                new_merkle=current_merkle,
                error_code="STALE_REVISION",
                issues=[
                    TransactIssue(
                        op_index=-1,
                        op_kind="transaction",
                        message=(f"Expected Merkle '{expected}' does not match current '{current_merkle[:12]}'."),
                    )
                ],
            )

    if not ops:
        return TransactResult(
            file=target, ok=False, applied=False, dry_run=dry_run, previous_merkle=current_merkle,
            new_merkle=current_merkle, error_code="EMPTY_TRANSACTION",
            issues=[TransactIssue(op_index=-1, op_kind="transaction", message="Transaction 'ops' list is empty.")],
        )

    original = json.loads(target.read_text(encoding="utf-8"))
    candidate = copy.deepcopy(original)

    issues: list[TransactIssue] = []
    updated_targets: list[str] = []
    synced_peers: list[str] = []

    for idx, op in enumerate(ops):
        op_kind = str((op or {}).get("op") or "")
        try:
            if op_kind == "set_device":
                ref = str(op["ref"])
                updates = {str(k): str(v) for k, v in (op.get("updates") or {}).items()}
                sync_match = bool(op.get("sync_match", True))
                targets, peers = _apply_set_device_in_dict(candidate, ref, updates, sync_match=sync_match)
                for t in targets:
                    if t not in updated_targets:
                        updated_targets.append(t)
                for p in peers:
                    if p not in synced_peers:
                        synced_peers.append(p)
            elif op_kind == "rename_net":
                old_net = str(op["old_net"])
                new_net = str(op["new_net"])
                renamed = _apply_rename_net_in_dict(candidate, old_net, new_net)
                for t in renamed:
                    if t not in updated_targets:
                        updated_targets.append(t)
            elif op_kind == "set_param":
                pname = str(op["name"]).strip()
                if not pname:
                    raise ValueError("set_param requires a non-empty 'name'.")
                pval = str(op["value"])
                params_dict = dict(candidate.get("params") or {})
                params_dict[pname] = pval
                candidate["params"] = params_dict
                target_tag = f"params.{pname}"
                if target_tag not in updated_targets:
                    updated_targets.append(target_tag)
            else:
                issues.append(
                    TransactIssue(
                        op_index=idx,
                        op_kind=op_kind or "<missing>",
                        message=f"Unsupported transaction op '{op_kind}'. Expected 'set_device', 'rename_net', or 'set_param'.",
                    )
                )
        except Exception as exc:
            issues.append(TransactIssue(op_index=idx, op_kind=op_kind, message=str(exc)))

    if issues:
        return TransactResult(
            file=target, ok=False, applied=False, dry_run=dry_run, previous_merkle=current_merkle,
            new_merkle=current_merkle, error_code="OP_VALIDATION_FAILED", issues=issues,
        )

    has_num_edit = any(str((op or {}).get("op") or "") in ("set_device", "set_param") for op in ops)
    formatted = format_ckt_dict(candidate, normalize_numbers=has_num_edit)
    check = parse_design_dict(formatted, source_path=target, resolve_imports=True)
    diags = [d.to_dict() for d in check.diagnostics]
    if not check.ok:
        return TransactResult(
            file=target,
            ok=False,
            applied=False,
            dry_run=dry_run,
            previous_merkle=current_merkle,
            new_merkle=current_merkle,
            error_code="INVALID_RESULT",
            issues=[
                TransactIssue(
                    op_index=-1,
                    op_kind="validation",
                    message="; ".join(f"{d.code}: {d.message}" for d in check.diagnostics if d.severity == "error"),
                )
            ],
            diagnostics=diags,
        )

    new_entries = build_design_index(check)
    new_merkle = next((e.merkle_hash for e in new_entries if e.name == check.root.name), current_merkle)
    diff = _compute_compact_diff(original, formatted)

    applied = False
    if not dry_run:
        target.write_text(json.dumps(formatted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        applied = True

    return TransactResult(
        file=target, ok=True, applied=applied, dry_run=dry_run, previous_merkle=current_merkle, new_merkle=new_merkle,
        updated_targets=updated_targets, synced_match_devices=synced_peers, diff=diff, diagnostics=diags,
    )
