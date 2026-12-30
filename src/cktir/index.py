"""Deterministic repository-wide topological index and Merkle hash compiler for CktIR."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any

from .model import Design, Module
from .motifs import detect_motifs
from .parser import load_design

_CKTIR_GLOBS = ("*.ckt.json", "*.ckt.jsonc", "*.ckt.yaml", "*.ckt.yml")


def _compact_motif_tags(mod: Module) -> tuple[str, ...]:
    """Summarize recognized analog motifs into compact role tags (anti-bloat)."""
    if mod.kind in ("testbench", "blackbox") or not mod.devices:
        return ()
    tags: list[str] = []
    for m in detect_motifs(mod):
        devs = ",".join(m.devices)
        tags.append(f"{m.kind}({devs})")
    return tuple(tags)


def _compact_semantic_tags(mod: Module) -> tuple[str, ...]:
    """Summarize verified high-level semantics into compact Tier-1A tags."""
    if not mod.semantics:
        return ()
    from .semantics import filter_fresh_semantics
    fresh = filter_fresh_semantics(mod)
    tags: list[str] = []
    if blocks := [str(b.get("id", "")) for b in fresh.get("blocks") or () if b.get("id")]:
        tags.append(f"blocks=[{','.join(blocks[:4])}]")
    if flows := [f"{p['path'][0]}->{p['path'][-1]}" for p in fresh.get("signal_paths") or () if len(p.get("path") or ()) >= 2]:
        tags.append(f"flows=[{','.join(flows[:2])}]")
    return tuple(tags)


@dataclass(frozen=True)
class ModuleIndexEntry:
    """Single-module summary entry in a topological index."""

    name: str
    kind: str
    device_count: int
    instance_count: int
    ports: tuple[str, ...]
    deps: tuple[str, ...]
    used_by: tuple[str, ...]
    merkle_hash: str
    desc: str
    source_path: str = ""
    motifs: tuple[str, ...] = ()
    sem_tags: tuple[str, ...] = ()

    def format_line(self) -> str:
        ports_s = ",".join(self.ports) if self.ports else "-"
        deps_s = ",".join(self.deps) if self.deps else "-"
        used_s = ",".join(self.used_by) if self.used_by else "-"
        desc_s = self.desc.replace("\n", " ").strip() or "-"
        motif_part = f" | motifs=[{';'.join(self.motifs)}]" if self.motifs else ""
        sem_part = f" | {' '.join(self.sem_tags)}" if self.sem_tags else ""
        head = (
            f"{self.name} ({self.kind}) | devs={self.device_count} insts={self.instance_count} "
            f"| ports=[{ports_s}] | deps=[{deps_s}] | used_by=[{used_s}] "
            f"| merkle={self.merkle_hash[:12]}"
        )
        base = f"{head}{motif_part}{sem_part}"
        if self.sem_tags and len(base) > 220:
            base = f"{head}{sem_part}"
        line = f"{base} | {desc_s}" if (not self.sem_tags or len(base) + len(desc_s) + 3 <= 220) else base
        return line if not self.sem_tags or len(line) <= 220 else line[:217] + "..."

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "kind": self.kind, "device_count": self.device_count,
            "instance_count": self.instance_count, "ports": list(self.ports), "deps": list(self.deps),
            "used_by": list(self.used_by), "merkle_hash": self.merkle_hash, "desc": self.desc,
            "source_path": self.source_path, "motifs": list(self.motifs),
        }


def _module_canonical_payload(mod: Module, child_hashes: dict[str, str]) -> bytes:
    """Build a deterministic canonical JSON byte payload for Merkle hashing."""
    payload = {
        "name": mod.name,
        "kind": mod.kind,
        "params": dict(sorted(mod.params.items())),
        "ports": {
            k: {"dir": v.direction, "cat": v.category, "attrs": dict(sorted(v.attrs.items()))}
            for k, v in sorted(mod.ports.items())
        },
        "devices": {
            ref: {
                "kind": d.kind, "variant": d.variant, "pins": dict(sorted(d.pins.items())), "value": d.value,
                "params": dict(sorted(d.params.items())),
            }
            for ref, d in sorted(mod.devices.items())
        },
        "instances": {
            iname: {
                "module": inst.module_name,
                "pins": dict(sorted(inst.pin_bindings.items())),
                "params": dict(sorted(inst.param_bindings.items())),
            }
            for iname, inst in sorted(mod.instances.items())
        },
        "constraints": mod.constraints,
        "child_merkle": dict(sorted(child_hashes.items())),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def build_modules_index(modules: dict[str, Module]) -> list[ModuleIndexEntry]:
    """Compile a deterministic bottom-up topological index with Merkle hashes."""
    sorter: TopologicalSorter[str] = TopologicalSorter()
    used_by_map: dict[str, set[str]] = defaultdict(set)
    deps_map: dict[str, list[str]] = {}

    for name in sorted(modules):
        mod = modules[name]
        deps = sorted({inst.module_name for inst in mod.instances.values() if inst.module_name in modules})
        deps_map[name] = deps
        sorter.add(name, *deps)
        for dep in deps:
            used_by_map[dep].add(name)

    order = list(sorter.static_order())
    merkle_hashes: dict[str, str] = {}
    entries: list[ModuleIndexEntry] = []

    for name in order:
        mod = modules[name]
        child_hashes = {dep: merkle_hashes[dep] for dep in deps_map[name]}
        digest = hashlib.sha256(_module_canonical_payload(mod, child_hashes)).hexdigest()
        merkle_hashes[name] = digest
        entries.append(
            ModuleIndexEntry(
                name=mod.name, kind=mod.kind, device_count=len(mod.devices), instance_count=len(mod.instances),
                ports=tuple(mod.ports.keys()), deps=tuple(deps_map[name]), used_by=tuple(sorted(used_by_map[name])),
                merkle_hash=digest, desc=mod.desc, source_path=str(mod.source_path) if mod.source_path else "",
                motifs=_compact_motif_tags(mod), sem_tags=_compact_semantic_tags(mod),
            )
        )
    return entries


def compute_design_merkle_hashes(design: Design) -> dict[str, str]:
    """Compute bottom-up Merkle hashes only for modules reachable from ``design.root``."""
    reachable: dict[str, Module] = {}

    def _visit(mod: Module) -> None:
        if mod.name in reachable:
            return
        reachable[mod.name] = mod
        for inst in mod.instances.values():
            child = design.modules.get(inst.module_name)
            if child is not None:
                _visit(child)

    _visit(design.root)
    sorter: TopologicalSorter[str] = TopologicalSorter()
    deps_map: dict[str, list[str]] = {}
    for name in sorted(reachable):
        mod = reachable[name]
        deps = sorted({inst.module_name for inst in mod.instances.values() if inst.module_name in reachable})
        deps_map[name] = deps
        sorter.add(name, *deps)

    merkle_hashes: dict[str, str] = {}
    for name in sorter.static_order():
        mod = reachable[name]
        child_hashes = {dep: merkle_hashes[dep] for dep in deps_map[name]}
        merkle_hashes[name] = hashlib.sha256(_module_canonical_payload(mod, child_hashes)).hexdigest()
    return merkle_hashes


def build_design_index(design: Design) -> list[ModuleIndexEntry]:
    """Build a topological index for all modules reachable from a loaded Design."""
    return build_modules_index(design.modules)


def build_directory_index(root_dir: str | Path) -> list[ModuleIndexEntry]:
    """Scan a directory tree for all CktIR files and build a combined topological index."""
    base = Path(root_dir).resolve()
    files: list[Path] = []
    for pattern in _CKTIR_GLOBS:
        files.extend(base.rglob(pattern))
    all_modules: dict[str, Module] = {}
    for path in sorted(set(files)):
        design = load_design(path)
        for mname, mod in design.modules.items():
            all_modules[mname] = mod
    return build_modules_index(all_modules)


def format_index_text(entries: list[ModuleIndexEntry]) -> str:
    """Format index entries as compact 1-line-per-module text (cktir.index.txt)."""
    header = [
        "# CktIR Topological Index (1 line per module, bottom-up topological order)",
        f"# Modules: {len(entries)}",
    ]
    lines = header + [e.format_line() for e in entries]
    return "\n".join(lines) + "\n"


def _relativize_path(raw_path: str, base_dir: Path | None) -> str:
    if not raw_path or base_dir is None:
        return raw_path
    try:
        return str(Path(raw_path).resolve().relative_to(base_dir.resolve()))
    except ValueError:
        return Path(raw_path).name


def filter_index_entries(
    entries: list[ModuleIndexEntry],
    *,
    root_module: str = "",
    depth: int | None = None,
    base_dir: Path | None = None,
) -> list[ModuleIndexEntry]:
    """Filter a topological index to a root module and its dependencies up to `depth` hops."""
    if depth is not None and depth < 0:
        raise ValueError(f"depth must be >= 0, got {depth}.")
    if not root_module and depth is None:
        return entries
    by_name = {e.name: e for e in entries}
    if root_module:
        if root_module not in by_name:
            raise ValueError(f"Unknown root module '{root_module}'. Available: {sorted(by_name)}")
        start = root_module
    else:
        if not entries:
            return []
        start = entries[-1].name

    visited: set[str] = {start}
    frontier: list[tuple[str, int]] = [(start, 0)]
    while frontier:
        cur, dist = frontier.pop(0)
        if depth is not None and dist >= depth:
            continue
        for dep in by_name[cur].deps:
            if dep in by_name and dep not in visited:
                visited.add(dep)
                frontier.append((dep, dist + 1))

    out: list[ModuleIndexEntry] = []
    for e in entries:
        if e.name in visited:
            out.append(
                ModuleIndexEntry(
                    name=e.name, kind=e.kind, device_count=e.device_count, instance_count=e.instance_count,
                    ports=e.ports, deps=e.deps, used_by=e.used_by, merkle_hash=e.merkle_hash, desc=e.desc,
                    source_path=_relativize_path(e.source_path, base_dir), motifs=e.motifs,
                )
            )
    return out


@dataclass(frozen=True)
class SubspaceDiff:
    """Four-subspace PR diff separating Delta E (electrical), Delta M (semantics), and Delta T (plan)."""

    electrical_invariant: bool
    base_merkle: str
    head_merkle: str
    svs_equivalent: bool
    added_devices: tuple[str, ...]
    removed_devices: tuple[str, ...]
    modified_devices: dict[str, dict[str, tuple[Any, Any]]]
    net_changes: dict[str, list[str]]
    match_changes: dict[str, Any]
    semantic_changes: dict[str, Any]
    plan_changes: dict[str, Any]
    added_instances: tuple[str, ...] = ()
    removed_instances: tuple[str, ...] = ()
    modified_instances: dict[str, dict[str, tuple[Any, Any]]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "electrical_invariant": self.electrical_invariant,
            "base_merkle": self.base_merkle,
            "head_merkle": self.head_merkle,
            "svs_equivalent": self.svs_equivalent,
            "added_devices": list(self.added_devices),
            "removed_devices": list(self.removed_devices),
            "modified_devices": self.modified_devices,
            "added_instances": list(self.added_instances),
            "removed_instances": list(self.removed_instances),
            "modified_instances": self.modified_instances,
            "net_changes": self.net_changes,
            "match_changes": self.match_changes,
            "semantic_changes": self.semantic_changes,
            "plan_changes": self.plan_changes,
        }


def _diff_mapping(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    old_k, new_k = set(old.keys()), set(new.keys())
    return {
        "added": sorted(new_k - old_k),
        "removed": sorted(old_k - new_k),
        "modified": {k: [old[k], new[k]] for k in sorted(old_k & new_k) if old[k] != new[k]},
    }


def _module_nets(mod: Module) -> set[str]:
    nets = set(mod.ports.keys())
    for dev in mod.devices.values():
        nets.update(dev.pins.values())
    for inst in mod.instances.values():
        nets.update(inst.pin_bindings.values())
    return nets


def _diff_entries(
    old: Mapping[str, Any], new: Mapping[str, Any], attrs: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...], dict[str, dict[str, tuple[Any, Any]]]]:
    added = tuple(sorted(set(new) - set(old)))
    removed = tuple(sorted(set(old) - set(new)))
    modified: dict[str, dict[str, tuple[Any, Any]]] = {}
    for ref in sorted(set(old) & set(new)):
        deltas = {a: (getattr(old[ref], a), getattr(new[ref], a)) for a in attrs if getattr(old[ref], a) != getattr(new[ref], a)}
        if deltas:
            modified[ref] = deltas
    return added, removed, modified


def _format_attr_deltas(modified: Mapping[str, Mapping[str, tuple[Any, Any]]]) -> list[str]:
    out: list[str] = []
    for ref, deltas in sorted(modified.items()):
        for attr, (old_v, new_v) in sorted(deltas.items()):
            if isinstance(old_v, Mapping) and isinstance(new_v, Mapping):
                for k in sorted(set(old_v) | set(new_v)):
                    if old_v.get(k) != new_v.get(k):
                        out.append(f"  - `{ref}.{k}`: `{old_v.get(k, '<unset>')}` -> `{new_v.get(k, '<unset>')}`")
            else:
                out.append(f"  - `{ref}.{attr}`: `{old_v}` -> `{new_v}`")
    return out


def diff_designs(
    base: Design,
    head: Design,
    *,
    base_plan: Mapping[str, Any] | None = None,
    head_plan: Mapping[str, Any] | None = None,
) -> SubspaceDiff:
    """Compute a subspace-stratified diff (Delta E, Delta M, Delta T) between two Designs."""
    from .svs import check_svs

    b_idx = {e.name: e.merkle_hash for e in build_design_index(base)}
    h_idx = {e.name: e.merkle_hash for e in build_design_index(head)}
    base_merkle = b_idx.get(base.root.name, "")
    head_merkle = h_idx.get(head.root.name, "")
    svs_eq = bool(base.ok and head.ok and check_svs(base, head).equivalent)

    added, removed, modified = _diff_entries(
        base.root.devices, head.root.devices, ("kind", "variant", "pins", "value", "params")
    )
    added_i, removed_i, modified_i = _diff_entries(
        base.root.instances, head.root.instances, ("module_name", "pin_bindings", "param_bindings")
    )
    b_nets, h_nets = _module_nets(base.root), _module_nets(head.root)
    net_changes = {"added": sorted(h_nets - b_nets), "removed": sorted(b_nets - h_nets)}
    match_changes = _diff_mapping(base.root.constraints, head.root.constraints)
    semantic_changes = _diff_mapping(base.root.semantics, head.root.semantics)
    plan_changes = _diff_mapping(base_plan or {}, head_plan or {})
    elec_inv = bool(
        svs_eq and base_merkle == head_merkle
        and not (added or removed or modified or added_i or removed_i or modified_i)
        and not (net_changes["added"] or net_changes["removed"])
    )
    return SubspaceDiff(
        electrical_invariant=elec_inv,
        base_merkle=base_merkle,
        head_merkle=head_merkle,
        svs_equivalent=svs_eq,
        added_devices=added,
        removed_devices=removed,
        modified_devices=modified,
        net_changes=net_changes,
        match_changes=match_changes,
        semantic_changes=semantic_changes,
        plan_changes=plan_changes,
        added_instances=added_i,
        removed_instances=removed_i,
        modified_instances=modified_i,
    )


def format_pr_diff_markdown(diff: SubspaceDiff) -> str:
    """Format a SubspaceDiff into a concise 3-channel GitHub PR review comment."""
    badge = "ELECTRICAL INVARIANT" if diff.electrical_invariant else "ELECTRICAL CHANGED"
    lines = [
        f"### CktIR Subspace Diff — `{badge}`",
        f"- **Merkle Hash:** `{diff.base_merkle[:12]}` -> `{diff.head_merkle[:12]}` (`{'unchanged' if diff.base_merkle == diff.head_merkle else 'changed'}`)",
        f"- **1-WL SVS:** `{'EQUIVALENT' if diff.svs_equivalent else 'MISMATCH'}`",
        "",
        "#### ΔE · Electrical",
        f"- Added devices: {', '.join(diff.added_devices) or 'none'}",
        f"- Removed devices: {', '.join(diff.removed_devices) or 'none'}",
        f"- Modified devices: {', '.join(sorted(diff.modified_devices)) or 'none'}",
        *_format_attr_deltas(diff.modified_devices),
        f"- Added instances: {', '.join(diff.added_instances) or 'none'}",
        f"- Removed instances: {', '.join(diff.removed_instances) or 'none'}",
        f"- Modified instances: {', '.join(sorted(diff.modified_instances)) or 'none'}",
        *_format_attr_deltas(diff.modified_instances),
        f"- Net changes: +{len(diff.net_changes.get('added', []))} / -{len(diff.net_changes.get('removed', []))}",
        "",
        "#### ΔM · Semantics & Constraints",
        f"- Match/constraint changes: +{len(diff.match_changes['added'])} -{len(diff.match_changes['removed'])} ~{len(diff.match_changes['modified'])}",
        f"- Semantic changes: +{len(diff.semantic_changes['added'])} -{len(diff.semantic_changes['removed'])} ~{len(diff.semantic_changes['modified'])}",
        "",
        "#### ΔT · Layout Plan",
        f"- Plan changes: +{len(diff.plan_changes['added'])} -{len(diff.plan_changes['removed'])} ~{len(diff.plan_changes['modified'])}",
    ]
    return "\n".join(lines) + "\n"
