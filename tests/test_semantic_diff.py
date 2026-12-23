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
