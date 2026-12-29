"""Experiment B: LLM context compression, safe refactoring, and PR diff noise filtering."""

from __future__ import annotations

import copy
import difflib
import json
import shutil
import statistics
import tempfile
from pathlib import Path
from typing import Any

from cktir.index import build_modules_index, diff_designs, format_index_text
from cktir.parser import load_design, parse_design_dict
from cktir.refactor import rename_net
from cktir.svs import check_svs

from .schema import ContextDiffResult, CorpusCircuit, ExperimentBReport, estimate_tokens, tokenizer_mode

_GROUND_NETS = {"0", "GND", "VSS", "AVSS", "DVSS", "GND!"}


def _get_mod_container(doc: dict[str, Any]) -> dict[str, Any]:
    if "modules" in doc and isinstance(doc["modules"], dict):
        return doc["modules"][next(iter(doc["modules"]))]
    return doc


def _pick_internal_net(design: Any, module_name: str) -> str | None:
    mod = design.modules.get(module_name) or next(iter(design.modules.values()))
    ports = set(mod.ports.keys())
    candidates: list[str] = []
    for dev in mod.devices.values():
        for net in dev.pins.values():
            if net not in ports and net.upper() not in _GROUND_NETS:
                candidates.append(net)
    return sorted(set(candidates))[0] if candidates else None


def _count_unified_diff_lines(text_a: str, text_b: str) -> int:
    diff = difflib.unified_diff(text_a.splitlines(), text_b.splitlines(), lineterm="")
    return sum(
        1
        for ln in diff
        if (ln.startswith("+") or ln.startswith("-"))
        and not ln.startswith("+++")
        and not ln.startswith("---")
    )


def _permute_raw_spice(spice_text: str) -> str:
    """Apply a cosmetic line reordering + comment to raw SPICE without changing topology."""
    lines = spice_text.splitlines()
    out: list[str] = ["* cosmetic review comment"]
    body_start = None
    body_end = None
    for idx, ln in enumerate(lines):
        low = ln.strip().lower()
        if low.startswith(".subckt ") and body_start is None:
            body_start = idx + 1
        elif low.startswith(".ends") and body_start is not None and body_end is None:
            body_end = idx
    if body_start is not None and body_end is not None and body_end - body_start > 1:
        middle = list(reversed(lines[body_start:body_end]))
        out.extend(lines[:body_start] + middle + lines[body_end:])
    else:
        out.extend(lines)
    return "\n".join(out) + "\n"


def _permute_ckt_doc(doc: dict[str, Any]) -> dict[str, Any]:
    mut = copy.deepcopy(doc)
    mod = _get_mod_container(mut)
    devs = mod.get("devices")
    if isinstance(devs, dict) and len(devs) > 1:
        mod["devices"] = dict(reversed(list(devs.items())))
    sem = dict(mod.get("semantics") or {})
    notes = list(sem.get("intent_notes") or [])
    notes.append("Cosmetic review comment.")
    sem["intent_notes"] = notes
    mod["semantics"] = sem
    return mut


def _check_atomic_refactor(item: CorpusCircuit, base_design: Any) -> bool:
    internal_net = _pick_internal_net(base_design, item.module_name)
    if internal_net is None:
        return True
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_dir = Path(tmpdir)
        # Copy sibling .ckt.json files so relative imports resolve cleanly
        for sib in item.source_path.parent.glob("*.ckt.json"):
            shutil.copy2(sib, tmp_dir / sib.name)
        target = tmp_dir / item.source_path.name
        if not target.is_file():
            target.write_text(item.raw_ckt_text, encoding="utf-8")
        res = rename_net(target, internal_net, f"{internal_net}_REFACTORED", write=True)
        if not res.updated_targets:
            return False
        renamed_design = load_design(target)
        return check_svs(base_design, renamed_design).equivalent


def run_experiment_b(corpus: list[CorpusCircuit]) -> ExperimentBReport:
    """Run Experiment B context compression, refactor SVS, and PR diff noise benchmark."""
    results: list[ContextDiffResult] = []

    for item in corpus:
        base_doc = json.loads(item.raw_ckt_text)
        base_design = parse_design_dict(base_doc, source_path=item.source_path, resolve_imports=True)

        # 1. Token budget comparison: Raw SPICE vs CktIR full vs CktIR Tier-1 progressive index
        raw_spice_tokens = estimate_tokens(item.raw_spice_text)
        cktir_full_tokens = estimate_tokens(item.raw_ckt_text)
        tier1_text = format_index_text(build_modules_index(base_design.modules))
        cktir_tier1_tokens = estimate_tokens(tier1_text)
        compression_ratio = round(raw_spice_tokens / max(1, cktir_tier1_tokens), 3)

        # 2. Atomic rename_net + 1-WL SVS invariance
        refactor_svs_pass = _check_atomic_refactor(item, base_design)

        # 3. Cosmetic PR diff noise: Raw SPICE unified diff lines vs CktIR ΔE count
        perm_spice = _permute_raw_spice(item.raw_spice_text)
        raw_diff_lines = _count_unified_diff_lines(item.raw_spice_text, perm_spice)
        perm_doc = _permute_ckt_doc(base_doc)
        perm_design = parse_design_dict(perm_doc, source_path=item.source_path, resolve_imports=True)
        subspace_diff = diff_designs(base_design, perm_design)
        delta_e_count = (
            0
            if subspace_diff.electrical_invariant
            else (
                len(subspace_diff.added_devices)
                + len(subspace_diff.removed_devices)
                + len(subspace_diff.modified_devices)
                + len(subspace_diff.added_instances)
                + len(subspace_diff.removed_instances)
                + len(subspace_diff.modified_instances)
                + 1
            )
        )

        results.append(
            ContextDiffResult(
                circuit_id=item.circuit_id,
                suite=item.suite,
                raw_spice_tokens=raw_spice_tokens,
                cktir_full_tokens=cktir_full_tokens,
                cktir_tier1_tokens=cktir_tier1_tokens,
                compression_ratio=compression_ratio,
                refactor_svs_pass=refactor_svs_pass,
                raw_diff_lines=raw_diff_lines,
                cktir_delta_e_count=delta_e_count,
            )
        )

    med_comp = statistics.median(r.compression_ratio for r in results) if results else 0.0
    svs_rate = sum(1 for r in results if r.refactor_svs_pass) / len(results) if results else 0.0
    clean_rate = sum(1 for r in results if r.cktir_delta_e_count == 0) / len(results) if results else 0.0
    med_raw_diff = statistics.median(r.raw_diff_lines for r in results) if results else 0.0

    return ExperimentBReport(
        tokenizer=tokenizer_mode(),
        circuits=results,
        median_compression_ratio=round(med_comp, 3),
        refactor_svs_pass_rate=round(svs_rate, 4),
        cosmetic_diff_clean_rate=round(clean_rate, 4),
        median_raw_diff_lines=round(med_raw_diff, 1),
    )
