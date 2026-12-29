"""Shared dataclasses, JSON serialization, and token accounting for Exp A / B / C / D."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

try:
    import tiktoken  # type: ignore[import-not-found]

    _ENCODING = tiktoken.get_encoding("cl100k_base")
except Exception:  # pragma: no cover - optional dependency
    _ENCODING = None


def tokenizer_mode() -> str:
    """Return active tokenizer backend name for reproducible JSON metadata."""
    return "tiktoken:cl100k_base" if _ENCODING is not None else "heuristic:char_div_4"


def estimate_tokens(text: str) -> int:
    """Estimate LLM token count using tiktoken if installed, else deterministic char/4."""
    if not text:
        return 0
    if _ENCODING is not None:
        return len(_ENCODING.encode(text))
    return max(1, round(len(text) / 4))


@dataclass(frozen=True)
class CorpusCircuit:
    """Paired CktIR + Raw SPICE representation of one benchmark circuit."""

    circuit_id: str
    suite: str
    module_name: str
    source_path: Path
    raw_ckt_text: str
    raw_spice_text: str


@dataclass(frozen=True)
class FaultCaseResult:
    """Single fault-injection or negative-control check in Experiment A."""

    case_id: str
    fault_class: str
    circuit_id: str
    is_control: bool
    spice_caught: bool
    cktir_caught: bool
    cktir_layer: str
    cktir_ms: float
    spice_ms: float | None = None
    detail: str = ""


@dataclass(frozen=True)
class ExperimentAReport:
    """Aggregate report for Experiment A (Static Analog Fault Interception)."""

    cases: list[FaultCaseResult]
    injected_count: int
    control_count: int
    cktir_recall: float
    cktir_fpr: float
    spice_static_recall: float
    median_cktir_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ContextDiffResult:
    """Per-circuit context compression, refactor SVS, and diff noise metrics in Exp B."""

    circuit_id: str
    suite: str
    raw_spice_tokens: int
    cktir_full_tokens: int
    cktir_tier1_tokens: int
    compression_ratio: float
    refactor_svs_pass: bool
    raw_diff_lines: int
    cktir_delta_e_count: int


@dataclass(frozen=True)
class ExperimentBReport:
    """Aggregate report for Experiment B (Context Compression & Diff Noise Filtering)."""

    tokenizer: str
    circuits: list[ContextDiffResult]
    median_compression_ratio: float
    refactor_svs_pass_rate: float
    cosmetic_diff_clean_rate: float
    median_raw_diff_lines: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LlmArmRun:
    """Single task execution under either the raw_spice or cktir arm in Exp C."""

    task_id: str
    arm: Literal["raw_spice", "cktir"]
    passed: bool
    pass_turn: int | None
    turns_used: int
    prompt_tokens: int
    completion_tokens: int
    sim_calls: int
    erc_pre_sim_catches: int
    failure_reason: str | None = None


@dataclass(frozen=True)
class ExperimentCReport:
    """Aggregate A/B report for Experiment C (LLM Closed-Loop Signoff)."""

    provider: str
    model: str
    max_turns: int
    runs: list[LlmArmRun]
    summary_by_arm: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


ExpDArm = Literal["raw_spice", "annotated_spice", "cktir"]


@dataclass(frozen=True)
class EcoTurnResult:
    """Single turn outcome in Experiment D (Multi-Turn Hierarchical ECO)."""

    circuit_id: str
    turn_index: int
    eco_kind: str
    arm: ExpDArm
    target_module: str
    passed: bool
    erc_clean: bool
    target_check_passed: bool
    cross_module_regressions: int
    constraints_preserved: bool
    comment_drift_detected: bool
    prompt_tokens: int
    completion_tokens: int
    elements_scanned: int
    erc_pre_sim_catches: int
    failure_reason: str | None = None


@dataclass(frozen=True)
class ExperimentDReport:
    """Aggregate three-arm report for Experiment D (Multi-Turn Hierarchical ECO)."""

    provider: str
    model: str
    circuits: list[str]
    turns_per_circuit: int
    turns: list[EcoTurnResult]
    summary_by_arm: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BenchmarkSummary:
    """Top-level versioned summary combining Experiments A, B, optional C, and optional D."""

    schema_version: str
    repo_commit: str
    tokenizer: str
    exp_a: ExperimentAReport | None = None
    exp_b: ExperimentBReport | None = None
    exp_c: ExperimentCReport | None = None
    exp_d: ExperimentDReport | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
