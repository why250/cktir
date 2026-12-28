"""CktIR vs. Raw SPICE comparative benchmark suite (Ring-3, zero src/cktir LOC)."""

from .corpus import DEFAULT_CORE_TASK_IDS, load_benchmark_corpus
from .schema import (
    BenchmarkSummary,
    ContextDiffResult,
    CorpusCircuit,
    ExperimentAReport,
    ExperimentBReport,
    ExperimentCReport,
    FaultCaseResult,
    LlmArmRun,
    estimate_tokens,
    tokenizer_mode,
)

__all__ = [
    "BenchmarkSummary",
    "ContextDiffResult",
    "CorpusCircuit",
    "DEFAULT_CORE_TASK_IDS",
    "ExperimentAReport",
    "ExperimentBReport",
    "ExperimentCReport",
    "FaultCaseResult",
    "LlmArmRun",
    "estimate_tokens",
    "load_benchmark_corpus",
    "tokenizer_mode",
]
