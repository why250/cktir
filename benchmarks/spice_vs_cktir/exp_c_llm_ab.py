"""Experiment C: Controlled-variable LLM closed-loop A/B harness (Raw SPICE vs. CktIR)."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from cktir.backend import SpiceBackend
from cktir.erc import lint_design
from cktir.import_spice import import_spice_text
from cktir.index import build_modules_index, format_index_text
from cktir.parser import parse_design_dict
from cktir.svs import check_svs

from .llm_providers import LlmProvider
from .schema import (
    CorpusCircuit,
    ExperimentCReport,
    LlmArmRun,
    LlmTranscriptRecord,
    TranscriptKey,
    append_transcript_jsonl,
    tokenizer_mode,
)

_CODE_FENCE_RE = re.compile(r"```(?:json|spice|sp|cir)?\s*\n(.*?)```", re.S)
_FIRST_NET_RE = re.compile(r"\(([^)]+)\)")


@dataclass(frozen=True)
class EvalTask:
    """Paired faulty circuit + golden target for controlled A/B repair evaluation."""

    task_id: str
    circuit: CorpusCircuit
    faulty_ckt_text: str
    faulty_spice_text: str
    objective: str


def _extract_payload(text: str) -> str:
    m = _CODE_FENCE_RE.search(text)
    return m.group(1).strip() if m else text.strip()


def _prompt_sha256(system: str, messages: list[dict[str, str]]) -> str:
    blob = system + "\n" + json.dumps(messages, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_repair_tasks(corpus: list[CorpusCircuit]) -> list[EvalTask]:
    """Create paired faulty (.ckt.json + .sp) repair tasks with identical underlying defect."""
    backend = SpiceBackend()
    tasks: list[EvalTask] = []
    for item in corpus:
        doc = json.loads(item.raw_ckt_text)
        mod = doc["modules"][next(iter(doc["modules"]))] if "modules" in doc else doc
        devs = mod.get("devices")
        if not isinstance(devs, dict) or not devs:
            continue
        first_ref = next(iter(devs))
        spec = devs[first_ref]
        if not isinstance(spec, str):
            continue
        m = _FIRST_NET_RE.search(spec)
        if not m:
            continue
        toks = m.group(1).split()
        if len(toks) < 2:
            continue
        orig_net = toks[1]
        faulty_doc = copy.deepcopy(doc)
        fmod = faulty_doc["modules"][next(iter(faulty_doc["modules"]))] if "modules" in faulty_doc else faulty_doc
        toks[1] = f"{orig_net}_BROKEN_TYPO"
        fmod["devices"][first_ref] = spec[: m.start(1)] + " ".join(toks) + spec[m.end(1) :]
        faulty_ckt_text = json.dumps(faulty_doc, indent=2)
        faulty_design = parse_design_dict(faulty_doc, source_path=item.source_path, resolve_imports=True)
        faulty_spice_text = backend.emit_netlist(faulty_design)
        tasks.append(
            EvalTask(
                task_id=item.circuit_id,
                circuit=item,
                faulty_ckt_text=faulty_ckt_text,
                faulty_spice_text=faulty_spice_text,
                objective=(
                    f"Fix the disconnected/typo net on device {first_ref} in module {item.module_name} "
                    f"so electrical connectivity matches the clean reference topology with zero floating nodes."
                ),
            )
        )
    return tasks


def _verify_candidate_design(golden_design: Any, candidate_design: Any) -> tuple[bool, str]:
    """Unified oracle checking zero ERC errors + 1-WL SVS equivalence to golden reference."""
    diags = lint_design(candidate_design)
    if diags:
        return False, "; ".join(f"{d.code}: {d.message}" for d in diags[:5])
    svs = check_svs(golden_design, candidate_design)
    if not svs.equivalent:
        return False, f"SVS mismatch: {svs.reason or 'topology differs from golden reference'}"
    return True, "PASS"


def _run_single_arm(
    task: EvalTask,
    arm: Literal["raw_spice", "cktir"],
    provider: LlmProvider,
    *,
    max_turns: int,
    seed: int = 0,
    temperature: float = 0.0,
    transcript_path: Path | None = None,
) -> LlmArmRun:
    golden_doc = json.loads(task.circuit.raw_ckt_text)
    golden_design = parse_design_dict(golden_doc, source_path=task.circuit.source_path, resolve_imports=True)

    if arm == "raw_spice":
        system = (
            "You are an analog IC engineer. Repair the SPICE netlist and return ONLY the complete "
            "repaired SPICE netlist inside a ```spice code block."
        )
        initial_user = f"Task: {task.objective}\n\nFaulty SPICE netlist:\n```spice\n{task.faulty_spice_text}\n```"
    else:
        faulty_design = parse_design_dict(
            json.loads(task.faulty_ckt_text), source_path=task.circuit.source_path, resolve_imports=True
        )
        tier1 = format_index_text(build_modules_index(faulty_design.modules))
        init_erc = "; ".join(f"{d.code}: {d.message}" for d in lint_design(faulty_design))
        system = (
            "You are an analog IC engineer using CktIR. Repair the .ckt.json circuit and return ONLY "
            "the complete repaired JSON inside a ```json code block."
        )
        initial_user = (
            f"Task: {task.objective}\n\nCktIR Tier-1 Index:\n{tier1}\n"
            f"Pre-sim ERC diagnostics: {init_erc or 'none'}\n\n"
            f"Faulty .ckt.json:\n```json\n{task.faulty_ckt_text}\n```"
        )

    messages: list[dict[str, str]] = [{"role": "user", "content": initial_user}]
    total_prompt = 0
    total_completion = 0
    sim_calls = 0
    erc_catches = 0
    last_error: str | None = None
    tok_mode = tokenizer_mode()

    for turn in range(1, max_turns + 1):
        prompt_hash = _prompt_sha256(system, messages)
        try:
            resp = provider.complete(system, messages, temperature=temperature, seed=seed)
        except TypeError:
            resp = provider.complete(system, messages, temperature=temperature)
        total_prompt += resp.prompt_tokens
        total_completion += resp.completion_tokens
        payload = _extract_payload(resp.text)
        messages.append({"role": "assistant", "content": resp.text})

        turn_passed = False
        turn_feedback = ""

        if arm == "raw_spice":
            sim_calls += 1
            try:
                imported = import_spice_text(payload)
                if not imported:
                    raise ValueError("empty SPICE netlist")
                cand_doc = next(iter(imported.values())) if len(imported) == 1 else {"modules": imported}
                cand_design = parse_design_dict(cand_doc, source_path=task.circuit.source_path, resolve_imports=True)
            except Exception as exc:
                last_error = f"SPICE parse error: {exc}"
                turn_feedback = last_error
                messages.append({"role": "user", "content": f"Simulator rejected netlist: {last_error}. Fix and retry."})
            else:
                ok, feedback = _verify_candidate_design(golden_design, cand_design)
                turn_passed = ok
                turn_feedback = feedback
                if not ok:
                    last_error = feedback
                    messages.append({"role": "user", "content": f"Verification failed: {feedback}. Fix and retry."})
        else:
            try:
                cand_doc = json.loads(payload)
                cand_design = parse_design_dict(cand_doc, source_path=task.circuit.source_path, resolve_imports=True)
            except Exception as exc:
                erc_catches += 1
                last_error = f"CktIR schema/JSON error: {exc}"
                turn_feedback = last_error
                messages.append({"role": "user", "content": f"Pre-sim validation error: {last_error}. Fix and retry."})
            else:
                pre_diags = lint_design(cand_design)
                if pre_diags:
                    erc_catches += 1
                    last_error = "; ".join(f"{d.code}: {d.message}" for d in pre_diags[:5])
                    turn_feedback = last_error
                    messages.append(
                        {"role": "user", "content": f"Pre-sim ERC caught issues (simulator skipped): {last_error}. Fix and retry."}
                    )
                else:
                    sim_calls += 1
                    ok, feedback = _verify_candidate_design(golden_design, cand_design)
                    turn_passed = ok
                    turn_feedback = feedback
                    if not ok:
                        last_error = feedback
                        messages.append({"role": "user", "content": f"Structured verifier failed: {feedback}. Fix and retry."})

        if transcript_path is not None:
            append_transcript_jsonl(
                transcript_path,
                LlmTranscriptRecord(
                    exp_id="exp_c",
                    case_id=task.task_id,
                    circuit_id=task.circuit.circuit_id,
                    arm=arm,
                    turn_index=turn,
                    seed=seed,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    temperature=temperature,
                    tokenizer_mode=tok_mode,
                    prompt_sha256=prompt_hash,
                    prompt_tokens=resp.prompt_tokens,
                    completion_tokens=resp.completion_tokens,
                    token_source=resp.token_source,
                    latency_ms=resp.latency_ms,
                    raw_model_output=resp.text,
                    grading={"passed": turn_passed, "feedback": turn_feedback},
                ),
            )

        if turn_passed:
            return LlmArmRun(
                task_id=task.task_id,
                arm=arm,
                passed=True,
                pass_turn=turn,
                turns_used=turn,
                prompt_tokens=total_prompt,
                completion_tokens=total_completion,
                sim_calls=sim_calls,
                erc_pre_sim_catches=erc_catches,
            )

    return LlmArmRun(
        task_id=task.task_id,
        arm=arm,
        passed=False,
        pass_turn=None,
        turns_used=max_turns,
        prompt_tokens=total_prompt,
        completion_tokens=total_completion,
        sim_calls=sim_calls,
        erc_pre_sim_catches=erc_catches,
        failure_reason=last_error,
    )


def _summarize_arm(runs: list[LlmArmRun]) -> dict[str, Any]:
    if not runs:
        return {}
    n = len(runs)
    passed = [r for r in runs if r.passed]
    pass_at_1 = sum(1 for r in runs if r.pass_turn == 1) / n
    pass_at_k = len(passed) / n
    med_turns = statistics.median(r.turns_used for r in runs)
    return {
        "tasks": n,
        "pass_at_1": round(pass_at_1, 4),
        "pass_at_k": round(pass_at_k, 4),
        "median_turns": float(med_turns),
        "total_prompt_tokens": sum(r.prompt_tokens for r in runs),
        "total_completion_tokens": sum(r.completion_tokens for r in runs),
        "total_sim_calls": sum(r.sim_calls for r in runs),
        "total_erc_pre_sim_catches": sum(r.erc_pre_sim_catches for r in runs),
    }


def run_experiment_c(
    tasks: list[EvalTask],
    provider: LlmProvider,
    *,
    max_turns: int = 5,
    arms: tuple[Literal["raw_spice", "cktir"], ...] = ("raw_spice", "cktir"),
    seeds: Sequence[int] = (0,),
    temperature: float = 0.0,
    transcript_path: Path | None = None,
    resume_keys: set[TranscriptKey] | None = None,
) -> ExperimentCReport:
    """Execute controlled-variable LLM A/B evaluation across paired Raw SPICE vs. CktIR arms."""
    runs: list[LlmArmRun] = []
    completed_triples = (
        {(k[1], k[2], k[4]) for k in resume_keys if k[0] == "exp_c"}
        if resume_keys
        else set()
    )
    for seed in seeds:
        for task in tasks:
            for arm in arms:
                if (task.task_id, arm, seed) in completed_triples:
                    continue
                runs.append(
                    _run_single_arm(
                        task,
                        arm,
                        provider,
                        max_turns=max_turns,
                        seed=seed,
                        temperature=temperature,
                        transcript_path=transcript_path,
                    )
                )

    summary_by_arm = {arm: _summarize_arm([r for r in runs if r.arm == arm]) for arm in arms}
    return ExperimentCReport(
        provider=provider.provider_name,
        model=provider.model_name,
        max_turns=max_turns,
        runs=runs,
        summary_by_arm=summary_by_arm,
    )
