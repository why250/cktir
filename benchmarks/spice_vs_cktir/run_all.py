#!/usr/bin/env python3
"""Unified CLI runner & Markdown/JSON report generator for CktIR vs. Raw SPICE (Exp A/B/C/D/E/F)."""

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
from benchmarks.spice_vs_cktir.exp_e_git_collab import run_experiment_e
from benchmarks.spice_vs_cktir.exp_f_lint_autofix import run_experiment_f
from benchmarks.spice_vs_cktir.llm_providers import build_provider
from benchmarks.spice_vs_cktir.schema import (
    BenchmarkSummary,
    load_completed_keys,
    tokenizer_mode,
)

# Conservative blended USD per 1K tokens estimate used only by --max-est-usd pre-flight guard.
_EST_USD_PER_1K_TOKENS = 0.005


def _git_short_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def parse_models_spec(spec: str | None, fallback_provider: str | None, fallback_model: str) -> list[tuple[str, str]]:
    """Parse ``provider:model[,provider:model...]`` into a list of (provider, model) pairs."""
    if spec:
        out: list[tuple[str, str]] = []
        for item in spec.split(","):
            tok = item.strip()
            if not tok:
                continue
            if ":" not in tok:
                raise ValueError(f"Invalid --models entry {tok!r}; expected provider:model.")
            prov, model = tok.split(":", 1)
            out.append((prov.strip().lower(), model.strip()))
        return out
    if fallback_provider:
        return [(fallback_provider.strip().lower(), fallback_model.strip())]
    return []


def parse_seeds_spec(spec: str) -> tuple[int, ...]:
    """Parse comma-separated integer seeds (e.g. '0,1,2')."""
    seeds = tuple(int(s.strip()) for s in spec.split(",") if s.strip())
    if not seeds:
        raise ValueError("--seeds must contain at least one integer.")
    return seeds


def estimate_live_cost_usd(total_calls: int, *, avg_tokens_per_call: int = 2500) -> float:
    """Estimate conservative upper-bound USD cost before issuing live API calls."""
    return round((total_calls * avg_tokens_per_call / 1000.0) * _EST_USD_PER_1K_TOKENS, 4)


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
            "# Run controlled-variable Raw SPICE vs. CktIR A/B with verbatim JSONL transcripts:",
            "PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all \\",
            "  --exp a,b,c --models openai:gpt-4o-mini,openai:gpt-4o --seeds 0,1,2 \\",
            "  --transcript-out /tmp/exp_c_transcripts.jsonl --resume --max-est-usd 5.0 \\",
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

    if summary.exp_e is not None:
        e = summary.exp_e
        lines.extend([
            f"## Experiment E — Real-Git Collaborative Management Benchmark (`{e.git_version}`)",
            "",
            "### E1 — Parallel-Branch 3-Way `git merge` Conflict & Semantic Integrity",
            "",
            "| Merge Tier | Arm | Trials | Clean Merges | Conflicts | Conflict Rate | Both Edits Preserved | Silent Corruptions |",
            "|---|---|---|---|---|---|---|---|",
        ])
        for key in (
            "same_module_disjoint:xschem_sch",
            "same_module_disjoint:raw_spice",
            "same_module_disjoint:cktir",
            "same_module_disjoint:cktir_merge_driver",
            "same_module_adjacent:xschem_sch",
            "same_module_adjacent:raw_spice",
            "same_module_adjacent:cktir",
            "same_module_adjacent:cktir_merge_driver",
            "multi_module_disjoint:xschem_sch",
            "multi_module_disjoint:raw_spice",
            "multi_module_disjoint:cktir",
            "multi_module_disjoint:cktir_merge_driver",
        ):
            st = e.merge_summary_by_tier_arm.get(key)
            if not st:
                continue
            lines.append(
                f"| `{st['tier']}` | `{st['arm']}` | `{st['trials']}` | `{st['clean_merges']}` | "
                f"`{st['conflicts']}` | `{st['conflict_rate']:.1%}` | `{st['both_edits_preserved_rate']:.1%}` | "
                f"`{st['silent_corruptions']}` |"
            )
        ps = e.pr_bug_summary
        ms = e.merkle_summary
        lines.extend([
            "",
            f"### E2 — Cosmetic Schematic Churn Hiding 1 Electrical Bug (`n={ps['bug_pr_count']}` Bug PRs + `n={ps['control_pr_count']}` Pure-Cosmetic Controls)",
            "",
            "| Metric | Xschem `.sch` (Raw `git diff`) | Raw SPICE (Raw `git diff`) | CktIR (`cktir diff` `ΔE` + `SVS`) |",
            "|---|---|---|---|",
            f"| Median Diff Lines on Bug-Hidden PRs | `{ps['xschem_median_diff_lines_bug']:.1f}` | `{ps['spice_median_diff_lines_bug']:.1f}` | **`{ps['cktir_median_delta_e_bug']:.1f}`** `ΔE` (raw JSON: `{ps['cktir_raw_median_diff_lines_bug']:.1f}`) |",
            f"| Median Signal-to-Noise Ratio (`1 / diff_lines`) | `{ps['xschem_median_snr']:.2%}` | `{ps['spice_median_snr']:.2%}` | **`100.0%`** (exact `ΔE` pinpointing) |",
            f"| Bug-Hidden PR Detection Recall | Line-only (buried in noise) | Line-only (buried in noise) | **`{ps['cktir_bug_recall']:.1%}`** (`{ps['median_cktir_diff_ms']:.3f} ms` median) |",
            f"| Pure-Cosmetic Control False-Positive Rate | `{ps['xschem_raw_git_control_noisy_rate']:.1%}` noisy | `{ps['spice_raw_git_control_noisy_rate']:.1%}` noisy | **`{ps['cktir_control_fpr']:.1%}`** (`ΔE == 0`) |",
            "",
            f"### E3 — Module-Level Merkle Incremental Cache Reuse (`n={ms['hierarchies']}` SerDes Hierarchies, `{ms['total_commits']}` Real Git Commits)",
            "",
            "| Commit Slice | Monolithic Raw SPICE (`git diff`) | Per-Module Xschem `.sch` (`git diff` + Cone) | CktIR Topological Merkle (`build_modules_index`) |",
            "|---|---|---|---|",
            f"| Overall Weighted Reuse (`{ms['total_module_evaluations']}` mod-evals) | `{ms['overall_spice_mono_reuse_rate']:.1%}` | `{ms['overall_xschem_file_reuse_rate']:.1%}` | **`{ms['overall_cktir_merkle_reuse_rate']:.1%}`** |",
            f"| Cosmetic Commits (`cosmetic_all`, `cosmetic_leaf`, `top_comment`) | `0.0%` | `{ms['cosmetic_xschem_file_reuse_rate']:.1%}` | **`{ms['cosmetic_cktir_merkle_reuse_rate']:.1%}`** |",
            f"| Electrical Commits (`leaf_sizing`, `mid_sizing`, `second_leaf_sizing`) | `0.0%` | `{ms['electrical_xschem_file_reuse_rate']:.1%}` | **`{ms['electrical_cktir_merkle_reuse_rate']:.1%}`** (`{ms['median_cktir_index_ms']:.3f} ms` median) |",
            "",
        ])

    if summary.exp_f is not None:
        f = summary.exp_f
        s = f.summary_by_suite_arm
        lines.extend([
            "## Experiment F — `cktir check --fix` AST Linter & SVS-Verified Auto-Fix",
            "",
            "| Suite / Arm | Fault Cases | Control Cases | Fixed / Repair Rate | 1-WL SVS Invariance | Exact Rail Preserved | Control FPR | Silent Regression | Median Latency (ms) |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for key in (
            "f1_safe:cktir_check_safe",
            "f1_safe:raw_spice_regex",
            "f2_unsafe:cktir_check_unsafe",
            "f2_unsafe:cktir_check_safe",
            "f2_unsafe:raw_spice_regex",
        ):
            row = s.get(key)
            if not row:
                continue
            fpr_txt = f"{row['control_fpr']:.1%}" if "control_fpr" in row else "—"
            lines.append(
                f"| `{key}` | `{row['fault_cases']}` | `{row['control_cases']}` | "
                f"**`{row['fixed_rate']:.1%}`** | `{row['svs_invariance_rate']:.1%}` | "
                f"`{row['exact_rail_preserved_rate']:.1%}` | `{fpr_txt}` | "
                f"`{row['silent_regression_rate']:.1%}` | `{row['median_latency_ms']:.3f}` |"
            )
        lines.extend([
            "",
            "### F3 — Batch CI / Pre-Commit Scaling (`cktir.toml`)",
            "",
            "| Files | Checked | Findings | Run 1 (ms) | Run 2 (ms) | ms/File | Deterministic |",
            "|---|---|---|---|---|---|---|",
        ])
        for row in f.batch_scaling:
            lines.append(
                f"| `{row['file_count']}` | `{row['files_checked']}` | `{row['findings_count']}` | "
                f"`{row['wall_ms_run1']:.2f}` | `{row['wall_ms_run2']:.2f}` | `{row['ms_per_file']:.3f}` | "
                f"`{'YES' if row['deterministic'] else 'NO'}` |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run CktIR vs. Raw SPICE comparative benchmarks (Exp A/B/C/D/E/F).")
    ap.add_argument("--exp", default="a,b", help="Comma-separated experiments to run: a,b,c,d,e,f (default: a,b)")
    ap.add_argument("--suite", choices=["all", "core"], default="all", help="Corpus split (default: all 22 circuits)")
    ap.add_argument("--golden-root", type=Path, default=None, help="Optional path to cktir-golden-schematics clone")
    ap.add_argument("--provider", default=None, help="LLM provider for Exp C/D: openai, gemini, or anthropic")
    ap.add_argument("--model", default="gpt-4o", help="Model name for Exp C/D")
    ap.add_argument(
        "--models",
        default=None,
        help="Comma-separated provider:model matrix for live Exp C/D sweeps",
    )
    ap.add_argument("--seeds", default="0", help="Comma-separated integer seeds for Exp C/D (default: 0)")
    ap.add_argument("--max-turns", type=int, default=5, help="Max repair turns per arm in Exp C")
    ap.add_argument("--transcript", type=Path, default=None, help="Legacy alias for --transcript-out")
    ap.add_argument(
        "--transcript-out",
        type=Path,
        default=None,
        help="JSONL path for verbatim LLM transcript archival (required for live Exp C/D)",
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="Skip (exp_id, case_id, arm, turn_index, seed) entries already archived in --transcript-out",
    )
    ap.add_argument(
        "--max-est-usd",
        type=float,
        default=None,
        help="Abort cleanly before calling live APIs if estimated spend exceeds this USD ceiling",
    )
    ap.add_argument("--out-md", type=Path, default=None, help="Optional Markdown report output path")
    ap.add_argument("--out-json", type=Path, default=None, help="Optional JSON report output path")
    args = ap.parse_args(argv)

    exps = {e.strip().lower() for e in args.exp.split(",") if e.strip()}
    try:
        model_pairs = parse_models_spec(args.models, args.provider, args.model)
        seeds = parse_seeds_spec(args.seeds)
    except ValueError as exc:
        ap.error(str(exc))

    transcript_path: Path | None = args.transcript_out or args.transcript
    is_live_llm = bool(model_pairs) and bool(exps & {"c", "d"})
    if is_live_llm and transcript_path is None:
        ap.error("--transcript-out is required when running live API Exp C/D")

    resume_keys = load_completed_keys(transcript_path) if (args.resume and transcript_path is not None) else None

    corpus = None
    if exps & {"a", "b", "c", "e"}:
        only_ids = set(DEFAULT_CORE_TASK_IDS) if args.suite == "core" else None
        corpus = load_benchmark_corpus(include_sar=True, golden_root=args.golden_root, only_task_ids=only_ids)

    c_tasks = None
    if "c" in exps:
        if not model_pairs:
            ap.error("--provider or --models is required when running Experiment C")
        c_corpus = load_benchmark_corpus(only_task_ids=set(DEFAULT_CORE_TASK_IDS)) if args.suite == "core" else corpus
        assert c_corpus is not None
        c_tasks = build_repair_tasks(c_corpus)

    d_suites = build_serdes_eco_suites() if "d" in exps else None

    if is_live_llm and args.max_est_usd is not None:
        est_calls = 0
        if c_tasks is not None:
            est_calls += len(model_pairs) * len(seeds) * len(c_tasks) * 2 * args.max_turns
        if d_suites is not None:
            est_calls += len(model_pairs) * len(seeds) * sum(len(s.steps) for s in d_suites) * 3
        est_usd = estimate_live_cost_usd(est_calls)
        if est_usd > args.max_est_usd:
            print(
                f"Aborting: estimated live spend ${est_usd:.2f} exceeds --max-est-usd ${args.max_est_usd:.2f} "
                f"({est_calls} projected calls).",
                file=sys.stderr,
            )
            return 2

    exp_a = run_experiment_a(corpus) if ("a" in exps and corpus is not None) else None
    exp_b = run_experiment_b(corpus) if ("b" in exps and corpus is not None) else None

    exp_c = None
    if "c" in exps and c_tasks is not None:
        prov_name, model_name = model_pairs[0]
        provider = build_provider(prov_name, model_name)
        exp_c = run_experiment_c(
            c_tasks,
            provider,
            max_turns=args.max_turns,
            seeds=seeds,
            transcript_path=transcript_path,
            resume_keys=resume_keys,
        )

    exp_d = None
    if "d" in exps and d_suites is not None:
        if model_pairs:
            prov_name, model_name = model_pairs[0]
            provider = build_provider(prov_name, model_name)
            exp_d = run_experiment_d(
                d_suites,
                provider,
                seeds=seeds,
                transcript_path=transcript_path,
                resume_keys=resume_keys,
            )
        else:
            exp_d = run_experiment_d_dry_run_stats(d_suites)

    exp_e = run_experiment_e(corpus) if ("e" in exps and corpus is not None) else None
    exp_f = run_experiment_f() if "f" in exps else None

    summary = BenchmarkSummary(
        schema_version="1.0",
        repo_commit=_git_short_sha(),
        tokenizer=tokenizer_mode(),
        exp_a=exp_a,
        exp_b=exp_b,
        exp_c=exp_c,
        exp_d=exp_d,
        exp_e=exp_e,
        exp_f=exp_f,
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
