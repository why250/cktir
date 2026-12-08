"""Deterministic repository-wide topological index and Merkle hash compiler for CktIR."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any

from .model import Design, Module
from .motifs import detect_motifs
from .parser import load_design

_CKTIR_GLOBS = ("*.ckt.json", "*.ckt.jsonc", "*.ckt.yaml", "*.ckt.yml")


def _compact_motif_tags(mod: Module) -> tuple[str, ...]:
    """Summarize recognized analog motifs into compact role tags (anti-bloat)."""
    if mod.kind == "testbench" or not mod.devices:
        return ()
    tags: list[str] = []
    for m in detect_motifs(mod):
        devs = ",".join(m.devices)
        tags.append(f"{m.kind}({devs})")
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

    def format_line(self) -> str:
        ports_s = ",".join(self.ports) if self.ports else "-"
        deps_s = ",".join(self.deps) if self.deps else "-"
        used_s = ",".join(self.used_by) if self.used_by else "-"
        desc_s = self.desc.replace("\n", " ").strip() or "-"
        motif_part = f" | motifs=[{';'.join(self.motifs)}]" if self.motifs else ""
        return (
            f"{self.name} ({self.kind}) | devs={self.device_count} insts={self.instance_count} "
            f"| ports=[{ports_s}] | deps=[{deps_s}] | used_by=[{used_s}] "
            f"| merkle={self.merkle_hash[:12]}{motif_part} | {desc_s}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "device_count": self.device_count,
            "instance_count": self.instance_count,
            "ports": list(self.ports),
            "deps": list(self.deps),
            "used_by": list(self.used_by),
            "merkle_hash": self.merkle_hash,
            "desc": self.desc,
            "source_path": self.source_path,
            "motifs": list(self.motifs),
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
                "kind": d.kind,
                "variant": d.variant,
                "pins": dict(sorted(d.pins.items())),
                "value": d.value,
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
                name=mod.name,
                kind=mod.kind,
                device_count=len(mod.devices),
                instance_count=len(mod.instances),
                ports=tuple(mod.ports.keys()),
                deps=tuple(deps_map[name]),
                used_by=tuple(sorted(used_by_map[name])),
                merkle_hash=digest,
                desc=mod.desc,
                source_path=str(mod.source_path) if mod.source_path else "",
                motifs=_compact_motif_tags(mod),
            )
        )
    return entries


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
