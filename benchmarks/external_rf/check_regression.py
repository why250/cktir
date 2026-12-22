"""Per-case regression checker for the non-vendored external_rf no-render benchmark job (R3)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from benchmarks.run_bench import format_bench_markdown

ROOT = Path(__file__).resolve().parent
DEFAULT_MANIFEST = ROOT / "sources.json"
DEFAULT_BASELINE = ROOT / "regression-baseline.json"


def check(report: dict[str, Any], baseline: dict[str, Any], manifest: dict[str, Any], bench_exit: int) -> list[str]:
    """Compare a bench_report/v2 external_rf JSON report against the pinned regression baseline."""
    errors: list[str] = []
    if baseline.get("schema_version") != 1:
        return [f"Unsupported baseline schema_version: {baseline.get('schema_version')!r}"]
    if report.get("$schema") != "cktir/bench_report/v2":
        errors.append(f"Expected $schema 'cktir/bench_report/v2', got {report.get('$schema')!r}.")
    if report.get("suite") != "external_rf":
        errors.append(f"Expected suite 'external_rf', got {report.get('suite')!r}.")
    if bench_exit not in (0, 1):
        errors.append(f"Unexpected cktir bench exit code {bench_exit} (only 0 or 1 allowed).")

    # Verify pinned source revisions in manifest match baseline
    manifest_sources = {str(s.get("id")): str(s.get("commit")) for s in manifest.get("sources", [])}
    base_sources = {str(k): str(v) for k, v in baseline.get("sources", {}).items()}
    if manifest_sources != base_sources:
        errors.append(f"Manifest source revisions {manifest_sources} differ from baseline {base_sources}.")

    expected_tasks: dict[str, dict[str, Any]] = dict(baseline.get("tasks", {}))
    tasks = report.get("tasks")
    if not isinstance(tasks, list):
        return [*errors, "Report 'tasks' must be a list."]

    seen_ids: set[str] = set()
    dup_ids: list[str] = []
    by_id: dict[str, dict[str, Any]] = {}
    for t in tasks:
        tid = str(t.get("task_id", ""))
        if tid in seen_ids:
            dup_ids.append(tid)
        seen_ids.add(tid)
        by_id[tid] = t
    if dup_ids:
        errors.append(f"Duplicate task IDs in report: {sorted(set(dup_ids))}.")
    if len(tasks) != len(expected_tasks) or seen_ids != set(expected_tasks):
        missing = sorted(set(expected_tasks) - seen_ids)
        extra = sorted(seen_ids - set(expected_tasks))
        errors.append(f"Task ID set mismatch (got {len(tasks)}, expected {len(expected_tasks)}): missing={missing}, extra={extra}.")

    manifest_skips = 0
    flag_skips = 0
    failing_ids: list[str] = []

    for tid, exp in expected_tasks.items():
        t = by_id.get(tid)
        if t is None:
            continue
        if t.get("skipped") is True:
            errors.append(f"{tid}: task was skipped ({t.get('skipped_reason')}).")
            continue
        for gate in ("import_complete", "erc_ok", "motifs_ok", "svs_clean"):
            if t.get(gate) is not True:
                errors.append(f"{tid}: structural gate {gate}={t.get(gate)!r} failed.")

        exp_render = exp["render_status"]
        act_render = t.get("render_status")
        if act_render != exp_render:
            errors.append(f"{tid}: render_status={act_render!r}, expected {exp_render!r}.")
        if act_render == "skipped_by_manifest":
            manifest_skips += 1
        elif act_render == "skipped_by_flag":
            flag_skips += 1
        if t.get("hard_gates_passed") is not None or t.get("layout_score") is not None or t.get("distant_net_stubs") is not None:
            errors.append(f"{tid}: unrendered task must have null hard_gates_passed/layout_score/distant_net_stubs.")

        exp_pex = exp["pex_status"]
        exp_reason = exp["pex_reason"]
        act_pex = t.get("pex_status")
        act_reason = t.get("pex_reason")
        act_bound = t.get("pex_bound")
        passed = bool(t.get("passed"))

        if not passed:
            failing_ids.append(tid)

        if exp_pex == "not_requested":
            if act_pex != "not_requested" or act_bound is not None or act_reason is not None or not passed:
                errors.append(f"{tid}: expected not_requested/passed, got pex_status={act_pex!r}, pex_bound={act_bound!r}, passed={passed}.")
        elif exp_pex == "verified":
            if act_pex != "verified" or act_bound is not True or act_reason is not None or not passed:
                errors.append(f"{tid}: regression on verified PEX task (pex_status={act_pex!r}, pex_reason={act_reason!r}, passed={passed}).")
        elif exp_pex == "interface_mismatch":
            # Allowed either to remain the exact documented mismatch (failing) OR to recover to verified+passing
            if act_pex == "verified" and act_bound is True and act_reason is None and passed:
                pass
            elif act_pex == "interface_mismatch" and act_bound is False and act_reason == exp_reason and not passed:
                pass
            else:
                errors.append(
                    f"{tid}: expected allowed mismatch ({exp_reason!r}) or verified recovery, "
                    f"got pex_status={act_pex!r}, pex_reason={act_reason!r}, pex_bound={act_bound!r}, passed={passed}."
                )
        else:
            errors.append(f"{tid}: unsupported baseline pex_status={exp_pex!r}.")

    # Recompute aggregate counts & check exit code consistency
    m = report.get("metrics", {})
    if manifest_skips != 14 or flag_skips != 8:
        errors.append(f"Expected 14 manifest skips and 8 flag skips, got manifest={manifest_skips}, flag={flag_skips}.")
    if m.get("render_measured") != 0 or m.get("render_passed") != 0 or m.get("render_skipped") != 22:
        errors.append(f"Unexpected render counts in metrics: {m.get('render_measured')}/{m.get('render_passed')}/{m.get('render_skipped')}.")
    if m.get("hard_gate_pass_rate") is not None:
        errors.append(f"Expected null hard_gate_pass_rate for no-render run, got {m.get('hard_gate_pass_rate')!r}.")

    if not failing_ids and bench_exit != 0:
        errors.append(f"All 22/22 tasks passed, expected bench_exit=0, got {bench_exit}.")
    if failing_ids and bench_exit != 1:
        errors.append(f"{len(failing_ids)} failing tasks ({failing_ids}), expected bench_exit=1, got {bench_exit}.")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gate external_rf no-render benchmark report against named regression baseline.")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--bench-exit", type=int, required=True)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--markdown", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"INVALID INPUT: {exc}", file=sys.stderr)
        return 2

    if not isinstance(report, dict) or not isinstance(baseline, dict) or not isinstance(manifest, dict):
        print("INVALID INPUT: report, baseline, and manifest must be JSON objects.", file=sys.stderr)
        return 2

    if args.markdown is not None and isinstance(report.get("metrics"), dict) and isinstance(report.get("tasks"), list):
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(format_bench_markdown(report), encoding="utf-8")

    errors = check(report, baseline, manifest, args.bench_exit)
    tasks = report.get("tasks", [])
    pass_cnt = sum(1 for t in tasks if isinstance(t, dict) and t.get("passed"))
    total_cnt = len(tasks) if isinstance(tasks, list) else 0
    if errors:
        print(f"REGRESSION FAILED ({pass_cnt}/{total_cnt} passing):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"REGRESSION CHECK PASSED ({pass_cnt}/{total_cnt} passing; bench_exit={args.bench_exit}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
