"""Unit tests for flat-to-hierarchical refactoring contracts (Wave 0 / PR-0)."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from cktir.hierarchy_types import (
    HIERARCHY_PLAN_SCHEMA,
    HierarchyGroup,
    HierarchyPlan,
    HierarchyRefactorResult,
)
from cktir.model import Design, Module


def test_hierarchy_group_positional_and_keyword_construction() -> None:
    grp = HierarchyGroup("up_cell", "pfd_halfcell", ("M1", "M2"), "Xup", ("ref", "q", "vdd", "vss"))
    assert grp.name == "up_cell"
    assert grp.module_type == "pfd_halfcell"
    assert grp.devices == ("M1", "M2")
    assert grp.instance_name == "Xup"
    assert grp.port_order == ("ref", "q", "vdd", "vss")

    minimal = HierarchyGroup("only_name")
    assert minimal.module_type is None
    assert minimal.devices == ()
    assert minimal.instance_name is None
    assert minimal.port_order == ()

    with pytest.raises(dataclasses.FrozenInstanceError):
        grp.name = "mutated"  # type: ignore[misc]


def test_hierarchy_plan_json_roundtrip() -> None:
    plan = HierarchyPlan(
        root_module="pfd_5g_prog_pdk",
        groups=(
            HierarchyGroup("up_half", "pfd_halfcell", ("Xu_mpr", "Xu_mpc"), "Xup", ("ref", "qu", "vdd", "vss")),
            HierarchyGroup("dn_half", "pfd_halfcell", ("Xd_mpr", "Xd_mpc"), "Xdn"),
        ),
        deduplicate_isomorphic=True,
    )
    payload = json.loads(json.dumps(plan.to_dict()))
    assert payload["schema"] == HIERARCHY_PLAN_SCHEMA
    restored = HierarchyPlan.from_dict(payload)
    assert restored == plan


def test_hierarchy_plan_rejects_invalid_schema_and_empty_names() -> None:
    grp = HierarchyGroup("g1", None, ("M1",))
    with pytest.raises(ValueError, match="Unsupported schema"):
        HierarchyPlan(schema="cktir/hierarchy-plan/v99", root_module="top", groups=(grp,))

    with pytest.raises(ValueError, match="root_module"):
        HierarchyPlan(root_module="   ", groups=(grp,))

    with pytest.raises(ValueError, match="HierarchyGroup.name"):
        HierarchyPlan(root_module="top", groups=(HierarchyGroup("  ", None, ("M1",)),))


def test_hierarchy_plan_rejects_empty_and_duplicate_devices() -> None:
    with pytest.raises(ValueError, match="at least one device"):
        HierarchyPlan(root_module="top", groups=(HierarchyGroup("empty", None, ()),))

    with pytest.raises(ValueError, match="Duplicate device membership"):
        HierarchyPlan(
            root_module="top",
            groups=(
                HierarchyGroup("g1", None, ("M1", "M2")),
                HierarchyGroup("g2", None, ("M2", "M3")),
            ),
        )

    with pytest.raises(ValueError, match="Duplicate device membership"):
        HierarchyPlan(
            root_module="top",
            groups=(HierarchyGroup("g1", None, ("M1", "M1")),),
        )


def test_hierarchy_plan_rejects_duplicate_group_or_instance_names() -> None:
    with pytest.raises(ValueError, match="Duplicate group or instance name"):
        HierarchyPlan(
            root_module="top",
            groups=(
                HierarchyGroup("dup", None, ("M1",)),
                HierarchyGroup("dup", None, ("M2",)),
            ),
        )

    with pytest.raises(ValueError, match="Duplicate group or instance name"):
        HierarchyPlan(
            root_module="top",
            groups=(
                HierarchyGroup("g1", None, ("M1",), instance_name="Xblk"),
                HierarchyGroup("g2", None, ("M2",), instance_name="Xblk"),
            ),
        )

    with pytest.raises(ValueError, match="Duplicate group or instance name"):
        HierarchyPlan(
            root_module="top",
            groups=(
                HierarchyGroup("Xblk", None, ("M1",)),
                HierarchyGroup("g2", None, ("M2",), instance_name="Xblk"),
            ),
        )


def test_hierarchy_plan_from_dict_validation_errors() -> None:
    with pytest.raises(ValueError, match="mapping"):
        HierarchyPlan.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="groups"):
        HierarchyPlan.from_dict({"schema": HIERARCHY_PLAN_SCHEMA, "root_module": "top", "groups": "bad"})

    with pytest.raises(ValueError, match="boolean"):
        HierarchyPlan.from_dict(
            {
                "schema": HIERARCHY_PLAN_SCHEMA,
                "root_module": "top",
                "groups": [{"name": "g1", "devices": ["M1"]}],
                "deduplicate_isomorphic": "false",
            }
        )

    with pytest.raises(ValueError, match="non-empty list"):
        HierarchyGroup.from_dict({"name": "g1", "devices": []})

    with pytest.raises(ValueError, match="module_type"):
        HierarchyGroup.from_dict({"name": "g1", "module_type": "   ", "devices": ["M1"]})


def test_hierarchy_refactor_result_contract() -> None:
    design = Design(root=Module(name="top"))
    res = HierarchyRefactorResult(
        design=design,
        extracted_modules=("pfd_halfcell",),
        deduplicated_types={"pfd_halfcell": ("Xup", "Xdn")},
        svs_verified=True,
        svs_summary="EQUIVALENT (112 devices)",
        diagnostics=(),
    )
    assert res.design is design
    assert res.svs_verified is True
    assert res.deduplicated_types == {"pfd_halfcell": ("Xup", "Xdn")}
    with pytest.raises(dataclasses.FrozenInstanceError):
        res.svs_verified = False  # type: ignore[misc]


def test_hierarchy_types_respects_pr0_loc_quota() -> None:
    src = Path(__file__).resolve().parents[1] / "src" / "cktir" / "hierarchy_types.py"
    nb_loc = sum(1 for ln in src.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
    assert nb_loc <= 70, f"hierarchy_types.py non-blank LOC ({nb_loc}) exceeds PR-0 quota of 70"
