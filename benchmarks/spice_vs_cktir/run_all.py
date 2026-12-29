#!/usr/bin/env python3
"""Unified CLI runner & Markdown/JSON report generator for CktIR vs. Raw SPICE (Exp A/B/C/D)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from benchmarks.spice_vs_cktir.corpus import DEFAULT_CORE_TASK_IDS, load_benchmark_corpus
from benchmarks.spice_vs_cktir.exp_a_fault_injection import run_experiment_a
from benchmarks.spice_vs_cktir.exp_b_context_and_diff import run_experiment_b
from benchmarks.spice_vs_cktir.exp_c_llm_ab import build_repair_tasks, run_experiment_c
from benchmarks.spice_vs_cktir.exp_d_multiturn_hier import (
    build_serdes_eco_suites,
    run_experiment_d,
    run_experiment_d_dry_run_stats,
)
from benchmarks.spice_vs_cktir.llm_providers import build_provider
from benchmarks.spice_vs_cktir.schema import BenchmarkSummary, tokenizer_mode


def _git_short_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def render_markdown_report(summary: BenchmarkSummary) -> str:
    """Render a clean versioned Markdown comparative report from a BenchmarkSummary."""
    lines = [
        "# CktIR vs. Raw SPICE Comparative Benchmark Report",
        "",
        f"- **Schema Version:** `{summary.schema_version}`",
        f"- **Repo Commit:** `{summary.repo_commit}`",
        f"- **Tokenizer Mode:** `{summary.tokenizer}`",
        "",
    ]

    if summary.exp_a is not None:
        a = summary.exp_a
        lines.extend([
            "## Experiment A — Static Analog Fault-Injection Interception",
            "",
            "| Metric | Raw SPICE (Static) | CktIR (`erc` + `G_sig` + `SVS`) |",
            "|---|---|---|",
            f"| Injected SPICE-Legal Faults (`n={a.injected_count}`) Recall | `{a.spice_static_recall:.1%}` | **`{a.cktir_recall:.1%}`** |",
            f"| Negative Controls (`n={a.control_count}`) False-Positive Rate | `0.0%` | **`{a.cktir_fpr:.1%}`** |",
            f"| Median Pre-Sim Interception Latency | N/A (requires simulation) | **`{a.median_cktir_ms:.3f} ms`** |",
            "",
            "### Breakdown by Fault Class",
            "",
            "| Fault Class | Cases | Raw SPICE Static | CktIR Caught | Primary Layer |",
            "|---|---|---|---|---|",
        ])
        by_cls: dict[str, list] = {}
        for c in a.cases:
            by_cls.setdefault(c.fault_class, []).append(c)
        for cls_name in sorted(by_cls):
            items = by_cls[cls_name]
            sp_cnt = sum(1 for x in items if x.spice_caught)
            ck_cnt = sum(1 for x in items if x.cktir_caught)
            layer = sorted({x.cktir_layer for x in items})[0]
            lines.append(f"| `{cls_name}` | `{len(items)}` | `{sp_cnt}/{len(items)}` | `{ck_cnt}/{len(items)}` | `{layer}` |")
        lines.append("")

    if summary.exp_b is not None:
        b = summary.exp_b
        lines.extend([
            "## Experiment B — LLM Context Compression, Safe Refactoring & PR Diff Noise",
            "",
            "| Metric (`n=" + str(len(b.circuits)) + "` circuits) | Raw SPICE | CktIR |",
            "|---|---|---|",
            f"| Tier-1 Context Token Compression (`raw_spice / cktir_tier1`) | `1.000x` (baseline) | **`{b.median_compression_ratio:.3f}x`** (median) |",
            f"| Atomic `rename_net` + `1-WL SVS` Equivalence | Manual / regex-prone | **`{b.refactor_svs_pass_rate:.1%}`** |",
            f"| Cosmetic Reorder PR Diff Noise | **`{b.median_raw_diff_lines:.1f}`** changed lines (median) | **`{b.cosmetic_diff_clean_rate:.1%}`** `ΔE == 0` clean |",
            "",
        ])

    if summary.exp_c is not None:
        c = summary.exp_c
        lines.extend([
            f"## Experiment C — Controlled-Variable LLM Closed-Loop A/B (`{c.provider}:{c.model}`, `max_turns={c.max_turns}`)",
            "",
            "| Arm | Tasks | `pass@1` | `pass@k` | Median Turns | Prompt Tokens | Sim Calls | Pre-Sim ERC Catches |",
            "|---|---|---|---|---|---|---|---|",
        ])
        for arm_name, stats in c.summary_by_arm.items():
            lines.append(
                f"| `{arm_name}` | `{stats.get('tasks', 0)}` | `{stats.get('pass_at_1', 0.0):.1%}` | "
                f"`{stats.get('pass_at_k', 0.0):.1%}` | `{stats.get('median_turns', 0.0):.1f}` | "
                f"`{stats.get('total_prompt_tokens', 0)}` | `{stats.get('total_sim_calls', 0)}` | "
                f"`{stats.get('total_erc_pre_sim_catches', 0)}` |"
            )
        lines.append("")
    elif summary.exp_a is not None or summary.exp_b is not None:
        lines.extend([
            "## Experiment C — Live LLM Closed-Loop A/B (Run Locally with API Key)",
            "",
            "```bash",
            "# Run controlled-variable Raw SPICE vs. CktIR A/B on the 8-circuit Core Split:",
            "PYTHONPATH=src:. python3 benchmarks/spice_vs_cktir/run_all.py \\",
            "  --exp a,b,c --provider openai --model gpt-4o --max-turns 5 \\",
            "  --out-md docs/reports/spice_vs_cktir_benchmark.md",
            "```",
            "",
        ])

    if summary.exp_d is not None:
        d = summary.exp_d
        lines.extend([
            f"## Experiment D — Multi-Turn Hierarchical ECO & Three-Arm Information Parity (`{d.provider}:{d.model}`, `n={len(d.circuits)}` SerDes hierarchies × `{d.turns_per_circuit}` turns)",
            "",
            "| Arm | Turn Pass Rate | 5-Turn Survival | Cross-Module Regressions | Comment Drift | Total Prompt Tokens | Elements Scanned | Pre-Sim ERC Catches |",
            "|---|---|---|---|---|---|---|---|",
        ])
        for arm_name, stats in d.summary_by_arm.items():
            lines.append(
                f"| `{arm_name}` | `{stats.get('turn_pass_rate', 0.0):.1%}` | "
                f"`{stats.get('cumulative_survival_rate', 0.0):.1%}` | "
                f"`{stats.get('cross_module_regressions', 0)}` | "
                f"`{stats.get('comment_drift_events', 0)}` | "
                f"`{stats.get('total_prompt_tokens', 0)}` | "
                f"`{stats.get('total_elements_scanned', 0)}` | "
                f"`{stats.get('total_erc_pre_sim_catches', 0)}` |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run CktIR vs. Raw SPICE comparative benchmarks (Exp A/B/C/D).")
    ap.add_argument("--exp", default="a,b", help="Comma-separated experiments to run: a,b,c,d (default: a,b)")
    ap.add_argument("--suite", choices=["all", "core"], default="all", help="Corpus split (default: all 22 circuits)")
    ap.add_argument("--golden-root", type=Path, default=None, help="Optional path to cktir-golden-schematics clone")
    ap.add_argument("--provider", default=None, help="LLM provider for Exp C/D: openai, gemini, or anthropic")
    ap.add_argument("--model", default="gpt-4o", help="Model name for Exp C/D")
    ap.add_argument("--max-turns", type=int, default=5, help="Max repair turns per arm in Exp C")
    ap.add_argument("--transcript", type=Path, default=None, help="Optional JSONL transcript path for Exp C/D")
    ap.add_argument("--out-md", type=Path, default=None, help="Optional Markdown report output path")
    ap.add_argument("--out-json", type=Path, default=None, help="Optional JSON report output path")
    args = ap.parse_args(argv)

    exps = {e.strip().lower() for e in args.exp.split(",") if e.strip()}
    corpus = None
    if exps & {"a", "b", "c"}:
        only_ids = set(DEFAULT_CORE_TASK_IDS) if args.suite == "core" else None
        corpus = load_benchmark_corpus(include_sar=True, golden_root=args.golden_root, only_task_ids=only_ids)

    exp_a = run_experiment_a(corpus) if ("a" in exps and corpus is not None) else None
    exp_b = run_experiment_b(corpus) if ("b" in exps and corpus is not None) else None
    exp_c = None
    if "c" in exps:
        if not args.provider:
            ap.error("--provider is required when running Experiment C")
        provider = build_provider(args.provider, args.model)
        c_corpus = load_benchmark_corpus(only_task_ids=set(DEFAULT_CORE_TASK_IDS)) if args.suite == "core" else corpus
        assert c_corpus is not None
        exp_c = run_experiment_c(
            build_repair_tasks(c_corpus),
            provider,
            max_turns=args.max_turns,
            transcript_path=args.transcript,
        )

    exp_d = None
    if "d" in exps:
        suites = build_serdes_eco_suites()
        if args.provider:
            provider = build_provider(args.provider, args.model)
            exp_d = run_experiment_d(suites, provider, transcript_path=args.transcript)
        else:
            exp_d = run_experiment_d_dry_run_stats(suites)

    summary = BenchmarkSummary(
        schema_version="1.0",
        repo_commit=_git_short_sha(),
        tokenizer=tokenizer_mode(),
        exp_a=exp_a,
        exp_b=exp_b,
        exp_c=exp_c,
        exp_d=exp_d,
    )
    md = render_markdown_report(summary)
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md, encoding="utf-8")
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(summary.to_dict(), indent=2) + "\n", encoding="utf-8")
    if args.out_md is None and args.out_json is None:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
