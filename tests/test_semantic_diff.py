"""Tests for PR-1A: Four-subspace semantic PR diff (Delta E, Delta M, Delta T)."""
from __future__ import annotations

import copy

import pytest

from cktir.index import SubspaceDiff, diff_designs, format_pr_diff_markdown
from cktir.parser import parse_design_dict


def _base_ota_dict() -> dict:
    return {
        "$schema": "cktir/v0.2",
        "module": "FIVE_T_OTA",
        "kind": "module",
        "ports": {
            "INP": "in signal",
            "INN": "in signal",
            "VBN": "in bias",
            "OUT": "out signal",
            "VDD": "inout power",
            "VSS": "inout power",
        },
        "devices": {
            "M5": "nmos (TAIL VBN VSS B=VSS) w=4u l=360n",
            "M1": "nmos (N1 INP TAIL B=VSS) w=2u l=180n",
            "M2": "nmos (OUT INN TAIL B=VSS) w=2u l=180n",
            "M3": "pmos (N1 N1 VDD B=VDD) w=4u l=360n",
            "M4": "pmos (OUT N1 VDD B=VDD) w=4u l=360n",
        },
        "constraints": {"match": [["M1", "M2"], ["M3", "M4"]]},
    }


@pytest.mark.unit
def test_pure_semantic_and_plan_edit_preserves_electrical_invariance() -> None:
    base_doc = _base_ota_dict()
    head_doc = copy.deepcopy(base_doc)
    head_doc["semantics"] = {
        "schema": "semantics/v0.2",
        "intent_notes": ["5T OTA input stage"],
        "signal_paths": [{"name": "main", "nets": ["INP", "OUT"]}],
    }

    base = parse_design_dict(base_doc)
    head = parse_design_dict(head_doc)
    base_plan = {"schema": "semantic-layout-plan-v3", "columns": [["M3", "M1"], ["M4", "M2"]], "stage_order": [0, 1]}
    head_plan = {"schema": "semantic-layout-plan-v3", "columns": [["M3", "M1"], ["M4", "M2"]], "stage_order": [0, 1], "symmetry_pairs": [["M1", "M2"]]}

    diff = diff_designs(base, head, base_plan=base_plan, head_plan=head_plan)
    assert isinstance(diff, SubspaceDiff)
    assert diff.electrical_invariant is True
    assert diff.base_merkle == diff.head_merkle
    assert diff.svs_equivalent is True
    assert diff.added_devices == ()
    assert diff.removed_devices == ()
    assert diff.modified_devices == {}
    assert diff.net_changes == {"added": [], "removed": []}
    assert "intent_notes" in diff.semantic_changes["added"]
    assert "symmetry_pairs" in diff.plan_changes["added"]

    md = format_pr_diff_markdown(diff)
    assert "ELECTRICAL INVARIANT" in md
    assert "EQUIVALENT" in md
    assert diff.to_dict()["electrical_invariant"] is True


@pytest.mark.unit
def test_device_resize_and_miller_rc_insertion_breaks_electrical_invariance() -> None:
    base_doc = _base_ota_dict()
    head_doc = copy.deepcopy(base_doc)
    head_doc["devices"]["M1"] = "nmos (N1 INP TAIL B=VSS) w=4u l=180n"
    head_doc["devices"]["CC"] = "cap (N1 NZ) 1p"
    head_doc["devices"]["RZ"] = "res (NZ OUT) 2k"

    diff = diff_designs(parse_design_dict(base_doc), parse_design_dict(head_doc))
    assert diff.electrical_invariant is False
    assert diff.svs_equivalent is False
    assert diff.base_merkle != diff.head_merkle
    assert diff.added_devices == ("CC", "RZ")
    assert diff.removed_devices == ()
    assert "M1" in diff.modified_devices
    assert "params" in diff.modified_devices["M1"]
    assert diff.net_changes["added"] == ["NZ"]

    md = format_pr_diff_markdown(diff)
    assert "ELECTRICAL CHANGED" in md
    assert "CC, RZ" in md
    assert "M1" in md


@pytest.mark.unit
def test_match_constraint_change_reported_in_match_changes() -> None:
    base_doc = _base_ota_dict()
    head_doc = copy.deepcopy(base_doc)
    head_doc["constraints"] = {"match": [["M1", "M2"]]}

    diff = diff_designs(parse_design_dict(base_doc), parse_design_dict(head_doc))
    assert "match" in diff.match_changes["modified"]
    assert diff.svs_equivalent is True
    assert diff.base_merkle != diff.head_merkle
    assert diff.electrical_invariant is False


@pytest.mark.unit
def test_instance_add_remove_and_param_pin_binding_deltas() -> None:
    sub = {
        "$schema": "cktir/v0.2",
        "module": "LEAF_INV",
        "kind": "module",
        "ports": {"IN": "in signal", "OUT": "out signal", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "MN": "nmos (OUT IN VSS B=VSS) w=1u l=180n",
            "MP": "pmos (OUT IN VDD B=VDD) w=2u l=180n",
        },
    }
    base_top = {
        "$schema": "cktir/v0.2",
        "module": "TOP_CHAIN",
        "kind": "module",
        "ports": {"A": "in signal", "B": "in signal", "Y": "out signal", "VDD": "inout power", "VSS": "inout power"},
        "instances": {
            "X1": "LEAF_INV (IN=A OUT=MID VDD=VDD VSS=VSS) w=1u",
            "X2": "LEAF_INV (IN=MID OUT=Y VDD=VDD VSS=VSS)",
        },
    }
    head_top = copy.deepcopy(base_top)
    head_top["instances"] = {
        "X1": "LEAF_INV (IN=B OUT=MID VDD=VDD VSS=VSS) w=2u",
        "X3": "LEAF_INV (IN=MID OUT=Y VDD=VDD VSS=VSS)",
    }

    from cktir.model import Design

    base_sub = parse_design_dict(sub).root
    b_root = parse_design_dict(base_top).root
    h_root = parse_design_dict(head_top).root
    base_d = Design(root=b_root, modules={"TOP_CHAIN": b_root, "LEAF_INV": base_sub})
    head_d = Design(root=h_root, modules={"TOP_CHAIN": h_root, "LEAF_INV": base_sub})

    diff = diff_designs(base_d, head_d)
    assert diff.electrical_invariant is False
    assert diff.added_instances == ("X3",)
    assert diff.removed_instances == ("X2",)
    assert "X1" in diff.modified_instances
    assert "param_bindings" in diff.modified_instances["X1"]
    assert "pin_bindings" in diff.modified_instances["X1"]
    d = diff.to_dict()
    assert d["added_instances"] == ["X3"]
    assert d["removed_instances"] == ["X2"]
    assert "X1" in d["modified_instances"]

    md = format_pr_diff_markdown(diff)
    assert "Added instances: X3" in md
    assert "Removed instances: X2" in md
    assert "`X1.w`: `1u` -> `2u`" in md
    assert "`X1.IN`: `A` -> `B`" in md


@pytest.mark.unit
def test_format_markdown_renders_device_param_pin_and_value_old_to_new() -> None:
    base_doc = _base_ota_dict()
    base_doc["devices"]["CC"] = "cap (N1 OUT) 1p"
    head_doc = copy.deepcopy(base_doc)
    head_doc["devices"]["M1"] = "nmos (N1 INP TAIL B=VSS) w=4u l=180n"
    head_doc["devices"]["M2"] = "nmos (OUT2 INN TAIL B=VSS) w=2u l=180n"
    head_doc["devices"]["CC"] = "cap (N1 OUT) 2p"

    diff = diff_designs(parse_design_dict(base_doc), parse_design_dict(head_doc))
    md = format_pr_diff_markdown(diff)
    assert "`M1.w`: `2u` -> `4u`" in md
    assert "`M1.l`" not in md
    assert "`M2.D`: `OUT` -> `OUT2`" in md
    assert "`CC.value`: `1p` -> `2p`" in md


@pytest.mark.unit
def test_subspace_diff_defaults_backward_compatible() -> None:
    diff = SubspaceDiff(
        electrical_invariant=True,
        base_merkle="a" * 16,
        head_merkle="a" * 16,
        svs_equivalent=True,
        added_devices=(),
        removed_devices=(),
        modified_devices={},
        net_changes={"added": [], "removed": []},
        match_changes={"added": [], "removed": [], "modified": {}},
        semantic_changes={"added": [], "removed": [], "modified": {}},
        plan_changes={"added": [], "removed": [], "modified": {}},
    )
    assert diff.added_instances == ()
    assert diff.removed_instances == ()
    assert diff.modified_instances == {}
    assert "Added instances: none" in format_pr_diff_markdown(diff)
