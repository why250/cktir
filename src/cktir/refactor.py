"""Guarded AST refactoring primitives with automatic constraints.match synchronization."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fmt import format_ckt_dict
from .parser import _LINE_WITH_PARENS_RE, _tokenize_args, parse_design_dict


@dataclass(frozen=True)
class EditResult:
    """Structured summary of a guarded AST edit transaction."""

    file: Path
    operation: str
    updated_targets: list[str] = field(default_factory=list)
    synced_match_devices: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": str(self.file),
            "operation": self.operation,
            "updated_targets": self.updated_targets,
            "synced_match_devices": self.synced_match_devices,
        }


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


def set_device_params(
    path: str | Path,
    ref: str,
    updates: dict[str, str],
    *,
    sync_match: bool = True,
    write: bool = True,
) -> EditResult:
    """Safely update device parameter(s), automatically syncing matched peers in constraints.match."""
    target = Path(path)
    data = json.loads(target.read_text(encoding="utf-8"))
    devices = data.get("devices")
    if not isinstance(devices, dict) or ref not in devices:
        raise KeyError(f"Device '{ref}' not found in '{target.name}'.")

    peers = _find_matched_peers(data, ref) if sync_match else []
    targets = [ref] + [p for p in peers if p in devices]

    for dev_ref in targets:
        devices[dev_ref] = _update_device_line_params(str(devices[dev_ref]), updates)

    formatted = format_ckt_dict(data, normalize_numbers=True)
    # Guard: validate updated module before writing
    check = parse_design_dict(formatted)
    if not check.ok:
        errs = "; ".join(f"{d.code}: {d.message}" for d in check.diagnostics if d.severity == "error")
        raise ValueError(f"Guarded edit rejected (invalid resulting IR): {errs}")

    if write:
        target.write_text(json.dumps(formatted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return EditResult(
        file=target,
        operation="set-device",
        updated_targets=targets,
        synced_match_devices=[p for p in peers if p in devices],
    )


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


def rename_net(
    path: str | Path,
    old_net: str,
    new_net: str,
    *,
    write: bool = True,
) -> EditResult:
    """Safely rename an internal net across all devices, instances, and hints.flow."""
    target = Path(path)
    data = json.loads(target.read_text(encoding="utf-8"))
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
        raise KeyError(f"Net '{old_net}' not found in '{target.name}'.")

    hints = data.get("hints")
    if isinstance(hints, dict) and isinstance(hints.get("flow"), list):
        hints["flow"] = [
            [new_net if item == old_net else item for item in path_list]
            if isinstance(path_list, list)
            else path_list
            for path_list in hints["flow"]
        ]

    formatted = format_ckt_dict(data, normalize_numbers=False)
    if write:
        target.write_text(json.dumps(formatted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return EditResult(file=target, operation="rename-net", updated_targets=updated)
