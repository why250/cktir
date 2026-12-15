"""E1 tests: complete, finite DC reference coverage in cktir.interop_matrix._compare_dc."""
from __future__ import annotations

import math

import pytest

from cktir.interop_matrix import _compare_dc

REF = {"out": 1.0, "bias": 0.5}


def test_dashboard_positive_control_and_negative_fixtures() -> None:
    assert _compare_dc(REF, {"out": 1.0, "bias": 0.5}) == (True, "match")
    assert _compare_dc(REF, {"out": 1.0}) == (False, "missing_node")
    assert _compare_dc(REF, {"out": math.nan, "bias": 0.5}) == (False, "nonfinite")
    assert _compare_dc(REF, {"out": 1.02, "bias": 0.5}) == (False, "mismatch")


def test_empty_maps_rejected_first() -> None:
    assert _compare_dc({}, {"out": 1.0}) == (False, "empty_dc")
    assert _compare_dc(REF, {}) == (False, "empty_dc")
    assert _compare_dc({}, {}) == (False, "empty_dc")


def test_extra_candidate_node_allowed() -> None:
    assert _compare_dc(REF, {"out": 1.0, "bias": 0.5, "internal_probe": 1.8}) == (True, "match")
    # Uncompared extra candidate node does not trigger nonfinite
    assert _compare_dc(REF, {"out": 1.0, "bias": 0.5, "extra_nan": math.nan}) == (True, "match")


@pytest.mark.parametrize(
    ("ref", "cand"),
    [
        ({"out": math.nan}, {"out": 1.0}),
        ({"out": 1.0}, {"out": math.nan}),
        ({"out": math.inf}, {"out": 1.0}),
        ({"out": -math.inf}, {"out": 1.0}),
        ({"out": 1.0}, {"out": math.inf}),
        ({"out": 1.0}, {"out": -math.inf}),
        # Precedence: nonfinite checked before mismatch even when an earlier key mismatches
        ({"a": 1.0, "b": 0.5}, {"a": 2.0, "b": math.nan}),
    ],
)
def test_nonfinite_rejected_on_either_side(ref: dict[str, float], cand: dict[str, float]) -> None:
    assert _compare_dc(ref, cand) == (False, "nonfinite")


def test_zero_reference_and_exact_one_percent_boundary() -> None:
    # Zero reference uses 1e-6 denominator floor: 1% of 1e-6 is 1e-8
    assert _compare_dc({"gnd": 0.0}, {"gnd": 0.0}) == (True, "match")
    assert _compare_dc({"gnd": 0.0}, {"gnd": 5e-9}) == (True, "match")
    assert _compare_dc({"gnd": 0.0}, {"gnd": 1e-8}) == (False, "mismatch")

    # Strict < 0.01: exactly 1% error (100 -> 101) must be rejected
    assert _compare_dc({"v": 100.0}, {"v": 101.0}) == (False, "mismatch")
    assert _compare_dc({"v": 100.0}, {"v": 100.99}) == (True, "match")
