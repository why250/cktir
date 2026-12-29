"""Tests for INVERTED_BULK_TIE and MATCH_PARAM_DRIFT static ERC checks."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from cktir.erc import lint_design
from cktir.parser import parse_design_dict

FIVE_T_OTA = Path("benchmarks/analog_ip/01_five_t_ota.ckt.json")


def test_inverted_bulk_tie_caught_for_nmos_and_pmos() -> None:
    raw = json.loads(FIVE_T_OTA.read_text(encoding="utf-8"))
    # Clean baseline has zero warnings
    assert lint_design(parse_design_dict(raw)) == []

    # NMOS bulk tied to VDD
    nmos_bad = copy.deepcopy(raw)
    nmos_bad["devices"]["M1"] = nmos_bad["devices"]["M1"].replace("B=VSS", "B=VDD")
    codes_n = [d.code for d in lint_design(parse_design_dict(nmos_bad))]
    assert "INVERTED_BULK_TIE" in codes_n

    # PMOS bulk tied to VSS
    pmos_bad = copy.deepcopy(raw)
    pmos_bad["devices"]["M3"] = pmos_bad["devices"]["M3"].replace("B=VDD", "B=VSS")
    codes_p = [d.code for d in lint_design(parse_design_dict(pmos_bad))]
    assert "INVERTED_BULK_TIE" in codes_p


def test_match_param_drift_caught_for_w_and_l() -> None:
    raw = json.loads(FIVE_T_OTA.read_text(encoding="utf-8"))

    # Drift W on M1 while M2 keeps {W_IN}
    w_bad = copy.deepcopy(raw)
    w_bad["devices"]["M1"] = w_bad["devices"]["M1"].replace("w={W_IN}", "w=99u")
    codes_w = [d.code for d in lint_design(parse_design_dict(w_bad))]
    assert "MATCH_PARAM_DRIFT" in codes_w

    # Drift L on M3 while M4 keeps {L_LD}
    l_bad = copy.deepcopy(raw)
    l_bad["devices"]["M3"] = l_bad["devices"]["M3"].replace("l={L_LD}", "l=2u")
    codes_l = [d.code for d in lint_design(parse_design_dict(l_bad))]
    assert "MATCH_PARAM_DRIFT" in codes_l
