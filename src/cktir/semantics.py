"""Optional open-world circuit semantics: stale detection, lossless fallback, and LLM summary projection."""
from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .model import Diagnostic, Module
from .motifs import classify_rails, detect_motifs

SEMANTICS_SCHEMA = "cktir-semantics/v0.1"
_RAIL_KEYS = ("power", "ground", "mid")
_LIST_SECTIONS = ("motifs", "blocks", "signal_paths", "feedback_nets", "matching", "intent_notes")


@dataclass(frozen=True)
class SemanticsAuditReport:
    """Non-blocking audit summary for optional Module.semantics metadata."""

    fresh_count: int
    stale_count: int
    dangling_count: int
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def ok(self) -> bool:
        return self.stale_count == 0 and self.dangling_count == 0 and not self.diagnostics

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "fresh_count": self.fresh_count,
            "stale_count": self.stale_count,
            "dangling_count": self.dangling_count,
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }


def _known_refs_and_nets(module: Module) -> tuple[set[str], set[str]]:
    refs = set(module.devices.keys()) | set(module.instances.keys())
    nets = set(module.ports.keys())
    for dev in module.devices.values():
        nets.update(dev.pins.values())
    for inst in module.instances.values():
        nets.update(inst.pin_bindings.values())
    return refs, nets


def compute_local_topo_hash(module: Module, device_refs: Sequence[str]) -> str:
    """Compute a deterministic 12-char SHA-256 fingerprint of local device/instance connectivity."""
    records: list[Any] = []
    for ref in sorted(set(str(r) for r in device_refs)):
        if ref in module.devices:
            d = module.devices[ref]
            records.append(["D", d.ref, d.kind, d.variant, sorted(d.pins.items())])
        elif ref in module.instances:
            inst = module.instances[ref]
            records.append(["I", inst.name, inst.module_name, sorted(inst.pin_bindings.items())])
    payload = json.dumps(records, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def _check_entry(
    module: Module,
    section: str,
    idx: int,
    entry: Mapping[str, Any],
    known_refs: set[str],
    known_nets: set[str],
) -> tuple[str, list[Diagnostic]]:
    """Return (status: 'fresh'|'dangling'|'stale', diagnostics) for one semantic list entry."""
    loc = f"{module.name}.semantics.{section}[{idx}]"
    diags: list[Diagnostic] = []
    hash_refs: list[str] = []

    if section in ("motifs", "blocks", "matching"):
        devs = [str(d) for d in (entry.get("devices") or ())]
        missing = [d for d in devs if d not in known_refs]
        if missing:
            diags.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown device/instance ref(s): {missing}.", loc))
        if section == "motifs" and isinstance(entry.get("nets"), Mapping):
            bad_nets = [str(n) for n in entry["nets"].values() if str(n) not in known_nets]
            if bad_nets:
                diags.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown net ref(s): {bad_nets}.", loc))
        hash_refs = devs
    elif section == "signal_paths":
        tokens = [str(t) for t in (entry.get("path") or ())]
        missing = [t for t in tokens if t not in known_refs and t not in known_nets]
        if missing:
            diags.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown path token(s): {missing}.", loc))
        hash_refs = [t for t in tokens if t in known_refs]
    elif section == "feedback_nets":
        net = str(entry.get("net") or "")
        if not net or net not in known_nets:
            diags.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown feedback net '{net}'.", loc))
        devs = [str(d) for d in (entry.get("devices") or ())]
        missing = [d for d in devs if d not in known_refs]
        if missing:
            diags.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown feedback device(s): {missing}.", loc))
        hash_refs = devs
    elif section == "intent_notes":
        refs = [str(r) for r in (entry.get("refs") or ())]
        missing = [r for r in refs if r not in known_refs and r not in known_nets]
        if missing:
            diags.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown note ref(s): {missing}.", loc))
        hash_refs = [r for r in refs if r in known_refs]

    if diags:
        return "dangling", diags

    recorded_hash = str(entry.get("topo_hash") or "").strip().lower()
    if recorded_hash and hash_refs:
        expected = compute_local_topo_hash(module, hash_refs)
        if recorded_hash != expected:
            diags.append(
                Diagnostic(
                    "SEMANTICS_STALE_HASH",
                    "warning",
                    f"Local topology hash mismatch (recorded={recorded_hash}, current={expected}).",
                    loc,
                )
            )
            return "stale", diags
    return "fresh", []


def audit_semantics(module: Module) -> SemanticsAuditReport:
    """Audit optional module.semantics for dangling refs and stale local topology hashes."""
    sem = module.semantics
    if not isinstance(sem, Mapping) or not sem:
        return SemanticsAuditReport(0, 0, 0, ())

    known_refs, known_nets = _known_refs_and_nets(module)
    diags: list[Diagnostic] = []
    fresh = stale = dangling = 0

    schema = str(sem.get("schema") or "")
    if schema and schema != SEMANTICS_SCHEMA:
        diags.append(
            Diagnostic(
                "SEMANTICS_SCHEMA_UNKNOWN",
                "warning",
                f"Unknown semantics schema '{schema}', expected '{SEMANTICS_SCHEMA}'.",
                f"{module.name}.semantics.schema",
            )
        )

    rails = sem.get("rails")
    if isinstance(rails, Mapping):
        for rkey in _RAIL_KEYS:
            for net in rails.get(rkey) or ():
                if str(net) in known_nets:
                    fresh += 1
                else:
                    dangling += 1
                    diags.append(
                        Diagnostic(
                            "SEMANTICS_DANGLING_REF",
                            "warning",
                            f"Unknown rail net '{net}' in rails.{rkey}.",
                            f"{module.name}.semantics.rails.{rkey}",
                        )
                    )

    for section in _LIST_SECTIONS:
        items = sem.get(section)
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, Mapping):
                continue
            status, item_diags = _check_entry(module, section, idx, item, known_refs, known_nets)
            diags.extend(item_diags)
            if status == "fresh":
                fresh += 1
            elif status == "dangling":
                dangling += 1
            else:
                stale += 1

    return SemanticsAuditReport(fresh, stale, dangling, tuple(diags))


def filter_fresh_semantics(module: Module) -> dict[str, Any]:
    """Return a deep copy of module.semantics containing only fresh, verified entries."""
    sem = module.semantics
    if not isinstance(sem, Mapping) or not sem:
        return {}

    known_refs, known_nets = _known_refs_and_nets(module)
    out: dict[str, Any] = {}
    if sem.get("schema"):
        out["schema"] = str(sem["schema"])

    rails = sem.get("rails")
    if isinstance(rails, Mapping):
        clean_rails: dict[str, list[str]] = {}
        for rkey in _RAIL_KEYS:
            valid = [str(n) for n in (rails.get(rkey) or ()) if str(n) in known_nets]
            if valid:
                clean_rails[rkey] = valid
        if clean_rails:
            out["rails"] = clean_rails

    for section in _LIST_SECTIONS:
        items = sem.get(section)
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            continue
        kept = [
            copy.deepcopy(dict(item))
            for idx, item in enumerate(items)
            if isinstance(item, Mapping)
            and _check_entry(module, section, idx, item, known_refs, known_nets)[0] == "fresh"
        ]
        if kept:
            out[section] = kept

    return out if len(out) > (1 if "schema" in out else 0) else {}


def strip_semantics(module_or_dict: Module | Mapping[str, Any]) -> Module | dict[str, Any]:
    """Strip optional semantics cleanly to fall back to the SPICE-equivalent electrical baseline."""
    if isinstance(module_or_dict, Module):
        return replace(module_or_dict, semantics={})
    out = dict(module_or_dict)
    out.pop("semantics", None)
    return out


def seed_semantics_from_motifs(module: Module, *, merge: bool = True) -> dict[str, Any]:
    """Deterministically seed baseline rails and motifs using motifs.py, preserving human/LLM annotations if merge=True."""
    power, ground = classify_rails(module)
    det_motifs: list[dict[str, Any]] = []
    kind_counts: dict[str, int] = {}
    for m in detect_motifs(module):
        idx = kind_counts.get(m.kind, 0) + 1
        kind_counts[m.kind] = idx
        det_motifs.append(
            {
                "id": f"{m.kind}_{idx}",
                "kind": m.kind,
                "devices": list(m.devices),
                "nets": dict(m.nets),
                "source": "deterministic",
                "confidence": "fact",
                "basis": "topology_pattern_match",
                "topo_hash": compute_local_topo_hash(module, m.devices),
            }
        )

    out: dict[str, Any] = copy.deepcopy(dict(module.semantics)) if (merge and isinstance(module.semantics, Mapping)) else {}
    out["schema"] = SEMANTICS_SCHEMA

    existing_rails = out.get("rails") if isinstance(out.get("rails"), Mapping) else {}
    rails_obj: dict[str, list[str]] = {}
    merged_p = sorted(set(power) | {str(n) for n in (existing_rails.get("power") or ())})
    merged_g = sorted(set(ground) | {str(n) for n in (existing_rails.get("ground") or ())})
    merged_m = sorted({str(n) for n in (existing_rails.get("mid") or ())})
    if merged_p:
        rails_obj["power"] = merged_p
    if merged_g:
        rails_obj["ground"] = merged_g
    if merged_m:
        rails_obj["mid"] = merged_m
    if rails_obj:
        out["rails"] = rails_obj

    preserved_motifs = [
        item for item in (out.get("motifs") or ())
        if isinstance(item, Mapping) and item.get("source") != "deterministic"
    ]
    all_motifs = det_motifs + preserved_motifs
    if all_motifs:
        out["motifs"] = all_motifs
    else:
        out.pop("motifs", None)
    return out


def render_semantics_summary(module: Module, *, include_stale: bool = False) -> str:
    """Render a compact, token-efficient YAML-like summary block for additive LLM context."""
    sem = dict(module.semantics) if include_stale else filter_fresh_semantics(module)
    if not sem:
        return f"module: {module.name}\nsemantics: none\n"

    lines: list[str] = [f"module: {module.name}"]
    rails = sem.get("rails")
    if isinstance(rails, Mapping) and any(rails.get(k) for k in _RAIL_KEYS):
        parts = [f"{k}=[{', '.join(str(n) for n in rails[k])}]" for k in _RAIL_KEYS if rails.get(k)]
        lines.append(f"rails: {{{', '.join(parts)}}}")

    if sem.get("motifs"):
        lines.append("motifs:")
        for m in sem["motifs"]:
            devs = ", ".join(str(d) for d in (m.get("devices") or ()))
            nets = ", ".join(f"{k}={v}" for k, v in (m.get("nets") or {}).items())
            tag = f"{m.get('source', '?')}/{m.get('confidence', '?')}"
            tail = f" | {nets}" if nets else ""
            lines.append(f"  - {m.get('kind', 'motif')}({devs}){tail} [{tag}]")

    if sem.get("blocks"):
        lines.append("blocks:")
        for b in sem["blocks"]:
            role = f" ({b['role']})" if b.get("role") else ""
            devs = ", ".join(str(d) for d in (b.get("devices") or ()))
            lines.append(f"  - {b.get('id', 'blk')}{role}: [{devs}]")

    if sem.get("signal_paths") or sem.get("feedback_nets"):
        lines.append("flows:")
        for sp in sem.get("signal_paths") or ():
            lines.append(f"  - signal: {' -> '.join(str(x) for x in (sp.get('path') or ()))}")
        for fb in sem.get("feedback_nets") or ():
            kind = f" ({fb['kind']})" if fb.get("kind") else ""
            devs = f" via [{', '.join(str(d) for d in fb['devices'])}]" if fb.get("devices") else ""
            lines.append(f"  - feedback: {fb.get('net', '')}{devs}{kind}")

    if sem.get("matching"):
        lines.append("matching:")
        for grp in sem["matching"]:
            devs = ", ".join(str(d) for d in (grp.get("devices") or ()))
            lines.append(f"  - [{devs}]")

    if sem.get("intent_notes"):
        lines.append("intent_notes:")
        for note in sem["intent_notes"]:
            refs = f" [refs: {', '.join(str(r) for r in note['refs'])}]" if note.get("refs") else ""
            lines.append(f"  - \"{note.get('text', '')}\"{refs}")

    return "\n".join(lines) + "\n"
