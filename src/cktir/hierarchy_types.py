"""Pure-stdlib contracts for flat-to-hierarchical IR refactoring."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .model import Design

HIERARCHY_PLAN_SCHEMA = "cktir/hierarchy-plan/v1"


def _req(val: Any, label: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return val.strip()


def _tup(val: Any, label: str, req: bool = False) -> tuple[str, ...]:
    if not isinstance(val, list | tuple) or (req and not val):
        raise ValueError(f"{label} must be a {'non-empty ' if req else ''}list of strings.")
    return tuple(_req(x, f"{label} item") for x in val)


@dataclass(frozen=True)
class HierarchyGroup:
    """Device cluster to extract into a hierarchical submodule."""
    name: str
    module_type: str | None = None
    devices: tuple[str, ...] = ()
    instance_name: str | None = None
    port_order: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "module_type": self.module_type, "devices": list(self.devices), "instance_name": self.instance_name, "port_order": list(self.port_order)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HierarchyGroup:
        if not isinstance(data, Mapping):
            raise ValueError("HierarchyGroup must be a mapping.")
        n = _req(data.get("name"), "HierarchyGroup.name")
        mt = None if data.get("module_type") is None else _req(data["module_type"], f"{n}.module_type")
        inst = None if data.get("instance_name") is None else _req(data["instance_name"], f"{n}.instance_name")
        return cls(n, mt, _tup(data.get("devices"), f"{n}.devices", True), inst, _tup(data.get("port_order", ()), f"{n}.port_order"))


@dataclass(frozen=True)
class HierarchyPlan:
    """Validated flat-to-hierarchical extraction plan."""
    schema: str = HIERARCHY_PLAN_SCHEMA
    root_module: str = ""
    groups: tuple[HierarchyGroup, ...] = ()
    deduplicate_isomorphic: bool = True

    def __post_init__(self) -> None:
        if self.schema != HIERARCHY_PLAN_SCHEMA:
            raise ValueError(f"Unsupported schema '{self.schema}'.")
        _req(self.root_module, "HierarchyPlan.root_module")
        if any(not _req(g.name, "HierarchyGroup.name") or not g.devices for g in self.groups):
            raise ValueError("Every group requires a non-empty name and at least one device.")
        names, insts, devs = [g.name for g in self.groups], [g.instance_name or g.name for g in self.groups], [d for g in self.groups for d in g.devices]
        if len(names) != len(set(names)) or len(insts) != len(set(insts)):
            raise ValueError("Duplicate group or instance name in HierarchyPlan.")
        if len(devs) != len(set(devs)):
            raise ValueError("Duplicate device membership across groups in HierarchyPlan.")

    def to_dict(self) -> dict[str, Any]:
        return {"schema": self.schema, "root_module": self.root_module, "groups": [g.to_dict() for g in self.groups], "deduplicate_isomorphic": self.deduplicate_isomorphic}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HierarchyPlan:
        if not isinstance(data, Mapping) or not isinstance(data.get("groups"), list | tuple):
            raise ValueError("HierarchyPlan must be a mapping with a 'groups' list.")
        dedup = data.get("deduplicate_isomorphic", True)
        if not isinstance(dedup, bool):
            raise ValueError("HierarchyPlan.deduplicate_isomorphic must be a boolean.")
        return cls(str(data.get("schema", "")), _req(data.get("root_module"), "HierarchyPlan.root_module"), tuple(HierarchyGroup.from_dict(g) for g in data["groups"]), dedup)


@dataclass(frozen=True)
class HierarchyRefactorResult:
    """Result receipt returned by flat-to-hierarchical refactoring."""
    design: Design
    extracted_modules: tuple[str, ...]
    deduplicated_types: dict[str, tuple[str, ...]]
    svs_verified: bool
    svs_summary: str
    diagnostics: tuple[str, ...]
