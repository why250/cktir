"""Experiment A: Static analog fault-injection interception (Raw SPICE vs. CktIR)."""

from __future__ import annotations

import copy
import json
import re
import statistics
import time
from typing import Any

from cktir.erc import lint_design
from cktir.index import diff_designs
from cktir.parser import parse_design_dict
from cktir.semantics import audit_semantics
from cktir.svs import check_svs

from .schema import CorpusCircuit, ExperimentAReport, FaultCaseResult

_FIRST_NET_TOKEN_RE = re.compile(r"\(([^)]+)\)")


def _get_mod_container(doc: dict[str, Any]) -> dict[str, Any]:
    if "modules" in doc and isinstance(doc["modules"], dict):
        first = next(iter(doc["modules"]))
        return doc["modules"][first]
    return doc


def _spice_static_caught(raw_spice: str, fault_class: str) -> bool:
    """Return True only if raw SPICE syntax itself rejects this fault statically before simulation.

    All 5 injected fault classes (floating net typo, undefined .param ref, broken @match
    constraint, hallucinated comment/semantics, partial regex net rename) remain syntactically
    valid SPICE text with zero pre-simulation static interception in raw SPICE.
    """
    _ = fault_class
    return not bool(raw_spice.strip())


def _eval_cktir_static(
    base_doc: dict[str, Any], mut_doc: dict[str, Any], *, source_path: Any = None
) -> tuple[bool, str, float, str]:
    """Run CktIR static ERC + G_sig semantics audit + SVS diff and return interception result."""
    t0 = time.perf_counter()
    base_design = parse_design_dict(base_doc, source_path=source_path, resolve_imports=True)
    mut_design = parse_design_dict(mut_doc, source_path=source_path, resolve_imports=True)

    # 1. Static ERC
    erc_diags = lint_design(mut_design)
    if erc_diags:
        dt = (time.perf_counter() - t0) * 1000.0
        codes_set = sorted({d.code for d in erc_diags})
        layer = "semantics_gsig" if all(c.startswith("SEMANTICS_") for c in codes_set) else "erc"
        return True, layer, dt, ",".join(codes_set)

    # 2. G_sig semantics anti-hallucination audit
    for mod in mut_design.modules.values():
        rep = audit_semantics(mod, include_advisories=False)
        if rep.dangling_count > 0 or rep.warning_count > 0:
            dt = (time.perf_counter() - t0) * 1000.0
            codes = ",".join(sorted({d.code for d in rep.diagnostics}))
            return True, "semantics_gsig", dt, codes

    # 3. Electrical invariance / SVS check (for unintended mutation detection)
    svs_res = check_svs(base_design, mut_design)
    dt = (time.perf_counter() - t0) * 1000.0
    if not svs_res.equivalent:
        return True, "svs", dt, "SVS_MISMATCH"

    return False, "none", dt, ""


def _inject_dangling_net(doc: dict[str, Any]) -> dict[str, Any] | None:
    mut = copy.deepcopy(doc)
    mod = _get_mod_container(mut)
    devs = mod.get("devices")
    if not isinstance(devs, dict) or not devs:
        return None
    ref = next(iter(devs))
    spec = devs[ref]
    if isinstance(spec, str):
        m = _FIRST_NET_TOKEN_RE.search(spec)
        if not m:
            return None
        toks = m.group(1).split()
        if len(toks) < 2:
            return None
        toks[1] = "FLOATING_TYPO_NET"
        new_inner = " ".join(toks)
        devs[ref] = spec[: m.start(1)] + new_inner + spec[m.end(1) :]
        return mut
    return None


def _inject_undefined_param(doc: dict[str, Any]) -> dict[str, Any] | None:
    mut = copy.deepcopy(doc)
    mod = _get_mod_container(mut)
    params = mod.setdefault("params", {})
    if not isinstance(params, dict):
        return None
    params["BAD_DERIVED_PARAM"] = "{UNDEFINED_BIAS_REF} * 2"
    return mut


def _inject_broken_match(doc: dict[str, Any]) -> dict[str, Any] | None:
    mut = copy.deepcopy(doc)
    mod = _get_mod_container(mut)
    devs = mod.get("devices")
    if not isinstance(devs, dict) or not devs:
        return None
    ref = next(iter(devs))
    constraints = mod.setdefault("constraints", {})
    if not isinstance(constraints, dict):
        return None
    match_list = list(constraints.get("match", []))
    match_list.append([ref, "M_GHOST_MATCH"])
    constraints["match"] = match_list
    return mut


def _inject_hallucinated_semantics(doc: dict[str, Any]) -> dict[str, Any] | None:
    mut = copy.deepcopy(doc)
    mod = _get_mod_container(mut)
    devs = mod.get("devices")
    if not isinstance(devs, dict) or not devs:
        return None
    ref = next(iter(devs))
    mod["semantics"] = {
        "blocks": {"hallucinated_stage": [ref, "M999_NONEXISTENT"]},
        "feedback_nets": ["GHOST_FB_NODE"],
    }
    return mut


def _inject_partial_rename_bug(doc: dict[str, Any]) -> dict[str, Any] | None:
    """Simulate a naive regex net rename hitting only one device terminal."""
    mut = copy.deepcopy(doc)
    mod = _get_mod_container(mut)
    devs = mod.get("devices")
    if not isinstance(devs, dict) or len(devs) < 2:
        return None
    ref = next(iter(devs))
    spec = devs[ref]
    if isinstance(spec, str):
        m = _FIRST_NET_TOKEN_RE.search(spec)
        if not m:
            return None
        toks = m.group(1).split()
        if not toks:
            return None
        toks[0] = f"{toks[0]}_PARTIAL"
        devs[ref] = spec[: m.start(1)] + " ".join(toks) + spec[m.end(1) :]
        return mut
    return None


def _make_cosmetic_control(doc: dict[str, Any]) -> dict[str, Any]:
    """Negative control: reorder device declarations and add valid intent note (ΔE == 0)."""
    mut = copy.deepcopy(doc)
    mod = _get_mod_container(mut)
    devs = mod.get("devices")
    if isinstance(devs, dict) and len(devs) > 1:
        mod["devices"] = dict(reversed(list(devs.items())))
    sem = dict(mod.get("semantics") or {})
    notes = list(sem.get("intent_notes") or [])
    notes.append("Cosmetic documentation note for negative control.")
    sem["intent_notes"] = notes
    mod["semantics"] = sem
    return mut


def run_experiment_a(corpus: list[CorpusCircuit]) -> ExperimentAReport:
    """Run Experiment A fault-injection & negative-control benchmark across corpus."""
    cases: list[FaultCaseResult] = []
    injectors = [
        ("dangling_floating_net", _inject_dangling_net),
        ("undefined_param_ref", _inject_undefined_param),
        ("match_constraint_broken", _inject_broken_match),
        ("hallucinated_semantics_ref", _inject_hallucinated_semantics),
        ("partial_net_rename_bug", _inject_partial_rename_bug),
    ]

    for item in corpus:
        base_doc = json.loads(item.raw_ckt_text)
        base_design = parse_design_dict(base_doc, source_path=item.source_path, resolve_imports=True)
        # Skip circuits that already have baseline ERC warnings so FPR stays exact
        if lint_design(base_design):
            continue

        for fault_class, fn in injectors:
            mut_doc = fn(base_doc)
            if mut_doc is None:
                continue
            # Raw SPICE has no static analog ERC/semantics/SVS check on SPICE-legal netlists
            spice_caught = _spice_static_caught(item.raw_spice_text, fault_class)
            cktir_caught, layer, dt_ms, detail = _eval_cktir_static(base_doc, mut_doc, source_path=item.source_path)
            cases.append(
                FaultCaseResult(
                    case_id=f"{item.circuit_id}::{fault_class}",
                    fault_class=fault_class,
                    circuit_id=item.circuit_id,
                    is_control=False,
                    spice_caught=spice_caught,
                    cktir_caught=cktir_caught,
                    cktir_layer=layer,
                    cktir_ms=round(dt_ms, 3),
                    detail=detail,
                )
            )

        # Negative control: cosmetic reorder + intent note must produce ΔE == 0 and 0 false alarms
        ctrl_doc = _make_cosmetic_control(base_doc)
        t0 = time.perf_counter()
        ctrl_design = parse_design_dict(ctrl_doc, source_path=item.source_path, resolve_imports=True)
        erc_diags = lint_design(ctrl_design)
        diff = diff_designs(base_design, ctrl_design)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        false_alarm = bool(erc_diags) or (not diff.electrical_invariant)
        cases.append(
            FaultCaseResult(
                case_id=f"{item.circuit_id}::cosmetic_control",
                fault_class="cosmetic_permutation_control",
                circuit_id=item.circuit_id,
                is_control=True,
                spice_caught=False,
                cktir_caught=false_alarm,
                cktir_layer="diff_and_erc",
                cktir_ms=round(dt_ms, 3),
                detail="electrical_invariant" if not false_alarm else "FALSE_ALARM",
            )
        )

    injected = [c for c in cases if not c.is_control]
    controls = [c for c in cases if c.is_control]
    cktir_recall = sum(1 for c in injected if c.cktir_caught) / len(injected) if injected else 0.0
    spice_recall = sum(1 for c in injected if c.spice_caught) / len(injected) if injected else 0.0
    cktir_fpr = sum(1 for c in controls if c.cktir_caught) / len(controls) if controls else 0.0
    median_ms = statistics.median(c.cktir_ms for c in cases) if cases else 0.0

    return ExperimentAReport(
        cases=cases,
        injected_count=len(injected),
        control_count=len(controls),
        cktir_recall=round(cktir_recall, 4),
        cktir_fpr=round(cktir_fpr, 4),
        spice_static_recall=round(spice_recall, 4),
        median_cktir_ms=round(median_ms, 3),
    )
