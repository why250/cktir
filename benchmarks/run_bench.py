"""CktIR v3.0 standardized AI-agent evaluation harness and verified subcircuit catalog."""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import tempfile
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from cktir.backend import emit_netlist
from cktir.import_spice import decompose_flat_spice_module, import_spice_file, import_spice_with_ledger

try:
    from cktir_eda.layout_constraints import export_align_constraints
except ImportError:
    export_align_constraints = None  # type: ignore[assignment]
from cktir.model import Design
from cktir.motifs import detect_motifs
from cktir.parser import load_design, parse_design_dict
from cktir.schematic import compile_schematic
from cktir.svs import check_svs


def _default_benchmarks_root() -> Path:
    return Path(__file__).resolve().parent


def _file_merkle_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def build_subcircuit_catalog(benchmarks_root: str | Path | None = None) -> dict[str, Any]:
    """Build a compact, Merkle-hashed catalog of verified reusable CktIR subcircuits."""
    root = Path(benchmarks_root) if benchmarks_root else _default_benchmarks_root()
    entries: list[dict[str, Any]] = []
    for suite in ("analog_ip", "sar_adc"):
        suite_dir = root / suite
        if not suite_dir.is_dir():
            continue
        for jf in sorted(suite_dir.glob("*.ckt.json")):
            if jf.name.endswith("_tb.ckt.json"):
                continue
            design = load_design(jf)
            if not design.ok or design.root is None:
                continue
            mod = design.root
            motifs = sorted({m.kind for m in detect_motifs(mod)})
            rel_path = jf.relative_to(root).as_posix()
            entries.append(
                {
                    "id": f"{suite}/{jf.stem.replace('.ckt', '')}", "module": mod.name, "suite": suite,
                    "path": rel_path, "merkle": _file_merkle_sha256(jf), "ports": list(mod.ports.keys()),
                    "params": list(mod.params.keys()), "devices": len(mod.devices), "instances": len(mod.instances),
                    "motifs": motifs,
                }
            )
    ext_manifest = root / "external_pdk" / "manifest.json"
    if ext_manifest.is_file():
        mdata = json.loads(ext_manifest.read_text(encoding="utf-8"))
        for item in mdata.get("circuits", []):
            sp_file = ext_manifest.parent / item["spice_path"]
            if not sp_file.is_file():
                continue
            entries.append(
                {
                    "id": item["id"], "module": item["top_module"], "suite": "external_pdk",
                    "pdk": item.get("pdk", ""), "upstream_repo": item.get("upstream_repo", ""),
                    "path": f"external_pdk/{item['spice_path']}", "merkle": _file_merkle_sha256(sp_file), "ports": [],
                    "params": [], "devices": 0, "instances": 0, "motifs": list(item.get("expected_motifs", [])),
                }
            )
    return {"$schema": "cktir/catalog/v1", "count": len(entries), "entries": entries}


def query_subcircuit_catalog(
    catalog_path: str | Path | None = None, *, query: str = "", motif: str = "", suite: str = "", limit: int = 8,
    benchmarks_root: str | Path | None = None,
) -> dict[str, Any]:
    """Query the verified subcircuit catalog in < 500 tokens for hierarchical agent composition."""
    if catalog_path is not None:
        cat_target = Path(catalog_path)
        cat_file = (cat_target / "catalog.index.json") if cat_target.is_dir() else cat_target
        broot = cat_target if cat_target.is_dir() else cat_target.parent
    else:
        broot = Path(benchmarks_root) if benchmarks_root else _default_benchmarks_root()
        cat_file = broot / "catalog.index.json"
    if cat_file.is_file():
        data = json.loads(cat_file.read_text(encoding="utf-8"))
    elif broot.is_dir():
        data = build_subcircuit_catalog(broot)
    else:
        raise FileNotFoundError(
            f"Benchmarks catalog directory not found: '{broot}'. Pass --benchmarks-root DIR pointing to the corpus."
        )

    q = query.strip().lower()
    m_filter = motif.strip().lower()
    s_filter = suite.strip().lower()
    matched: list[dict[str, Any]] = []
    for item in data.get("entries", []):
        if s_filter and item.get("suite", "").lower() != s_filter:
            continue
        if m_filter and m_filter not in [m.lower() for m in item.get("motifs", [])]:
            continue
        if q:
            hay = " ".join(
                [
                    str(item.get("id", "")), str(item.get("module", "")), " ".join(item.get("motifs", [])),
                    " ".join(item.get("ports", [])),
                ]
            ).lower()
            if q not in hay:
                continue
        matched.append(
            {
                "id": item["id"], "module": item["module"], "path": item["path"], "merkle": item["merkle"],
                "ports": item["ports"], "motifs": item["motifs"],
            }
        )
        if len(matched) >= max(1, int(limit)):
            break

    return {
        "total_catalog": int(data.get("count", len(data.get("entries", [])))),
        "returned": len(matched),
        "entries": matched,
    }


def _check_emitted_spice(design: Design, deck: str, work_dir: Path) -> bool:
    """Re-import an emitted SPICE deck in a fresh directory and verify 1-WL SVS against design."""
    if design.root is None or not deck.strip():
        return False
    work_dir.mkdir(parents=True, exist_ok=True)
    sp_path = work_dir / f"{design.root.name}.sp"
    sp_path.write_text(deck, encoding="utf-8")
    re_dir = work_dir / "reimport"
    try:
        import_spice_file(sp_path, re_dir)
    except Exception:
        return False
    expected = re_dir / f"{design.root.name.lower()}.ckt.json"
    if not expected.is_file():
        return False
    back = load_design(expected)
    if not back.ok or back.root is None or back.root.name != design.root.name:
        return False
    return bool(check_svs(design, back).equivalent)


def _run_external_pdk_tasks(root: Path, *, solver: str, compiler: str = "default", skip_render: bool = False) -> list[dict[str, Any]]:
    """Run 4-gate evaluation over benchmarks/external_pdk/manifest.json circuits."""
    ext_dir = root / "external_pdk"
    manifest_file = ext_dir / "manifest.json"
    if not manifest_file.is_file():
        return []
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    tasks: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        for idx, item in enumerate(manifest.get("circuits", [])):
            sp_path = ext_dir / item["spice_path"]
            pdk = str(item.get("pdk") or "auto")
            top_mod = str(item.get("top_module") or sp_path.stem)
            threshold = int(item.get("decompose_threshold", 40))
            import_ok = erc_ok = svs_ok = False
            hard_gate_ok: bool | None = None
            score: float | None = None
            stubs: int | None = None
            render_status = "not_reached"
            align_cnt = 0
            if sp_path.is_file():
                _mods, ledger = import_spice_with_ledger(
                    sp_path.read_text(encoding="utf-8"), top_name=top_mod.upper(), pdk_profile=pdk,
                )
                import_ok = bool(ledger.coverage_report()["complete"])
                work_dir = td_path / f"c_{idx}"
                import_spice_file(sp_path, work_dir, pdk_profile=pdk)
                target_json = work_dir / f"{top_mod.lower()}.ckt.json"
                if target_json.is_file():
                    design = load_design(target_json)
                    erc_ok = bool(design.ok and design.root is not None)
                    if erc_ok and design.root is not None:
                        emitted = emit_netlist(design, backend="spice")
                        re_sp = work_dir / "_re.spice"
                        re_sp.write_text(emitted, encoding="utf-8")
                        re_dir = work_dir / "_re"
                        import_spice_file(re_sp, re_dir, pdk_profile=pdk)
                        re_design = load_design(re_dir / f"{top_mod.lower()}.ckt.json")
                        svs_ok = bool(re_design.ok and check_svs(design, re_design).equivalent)
                        root_mod = design.root
                        if skip_render:
                            render_status = "skipped_by_flag"
                        elif len(root_mod.devices) > threshold and not root_mod.instances:
                            raw_doc = json.loads(target_json.read_text(encoding="utf-8"))
                            sub_mods, rep = decompose_flat_spice_module(
                                raw_doc, max_devices_per_block=threshold, preserve_motifs=True
                            )
                            scores: list[float] = []
                            hg_ok, stubs_acc = rep.split_motif_count == 0, 0
                            for sm in sub_mods.values():
                                sd = parse_design_dict(sm, resolve_imports=False)
                                if sd.root is not None:
                                    cs = compile_schematic(sd.root, solver=solver, compiler=compiler)
                                    hg_ok = hg_ok and bool(cs.metrics.hard_gates_passed)
                                    scores.append(float(cs.metrics.layout_score))
                                    stubs_acc += int(cs.metrics.distant_net_stubs)
                            hard_gate_ok, score, stubs = hg_ok, round(sum(scores) / max(1, len(scores)), 1), stubs_acc
                            render_status = "passed" if hard_gate_ok else "failed"
                        else:
                            cs = compile_schematic(root_mod, solver=solver, compiler=compiler)
                            hard_gate_ok = bool(cs.metrics.hard_gates_passed)
                            score, stubs = round(float(cs.metrics.layout_score), 1), int(cs.metrics.distant_net_stubs)
                            render_status = "passed" if hard_gate_ok else "failed"
                        align_cnt = len(export_align_constraints(design)) if export_align_constraints is not None else 0
            passed = bool(import_ok and erc_ok and svs_ok and (hard_gate_ok is not False))
            tasks.append(
                {
                    "task_id": item["id"], "module": top_mod, "suite": "external_pdk", "pdk": pdk,
                    "import_complete": import_ok, "erc_ok": erc_ok, "render_status": render_status,
                    "hard_gates_passed": hard_gate_ok, "svs_clean": svs_ok, "align_constraints": align_cnt,
                    "layout_score": score, "distant_net_stubs": stubs, "iterations": 1, "passed": passed,
                }
            )
    return tasks


def run_benchmark_suite(
    suite: str = "analog_ip", *, benchmarks_root: str | Path | None = None, k: int = 1, solver: str = "grid",
    compiler: str = "default", external_dir: str | Path | None = None,
    external_cache: str | Path | None = None, fetch_external: bool = False, skip_render: bool = False,
    external_sources: list[str] | None = None,
) -> dict[str, Any]:
    """Run the deterministic CktIR v3.0+ evaluation harness over Pillar 1/2 & external PDK/RF suites."""
    root = Path(benchmarks_root) if benchmarks_root else _default_benchmarks_root()
    suite_key = suite.strip().lower()
    if suite_key not in ("analog_ip", "sar_adc", "external_pdk", "external_rf", "all"):
        raise ValueError(
            f"Unknown benchmark suite '{suite}'. Expected 'analog_ip', 'sar_adc', 'external_pdk', 'external_rf', or 'all'."
        )

    suites = ("analog_ip", "sar_adc", "external_pdk") if suite_key == "all" else (suite_key,)
    tasks: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        for s_name in suites:
            if s_name == "external_pdk":
                tasks.extend(_run_external_pdk_tasks(root, solver=solver, compiler=compiler, skip_render=skip_render))
                continue
            if s_name == "external_rf":
                from benchmarks.external_fetch import run_external_rf_tasks

                tasks.extend(
                    run_external_rf_tasks(
                        root, solver=solver, compiler=compiler,
                        external_dir=Path(external_dir) if external_dir else None,
                        cache_dir=Path(external_cache) if external_cache else None,
                        fetch=bool(fetch_external),
                        skip_render=skip_render, source_ids=external_sources,
                    )
                )
                continue
            s_dir = root / s_name
            if not s_dir.is_dir():
                continue
            for idx, jf in enumerate(sorted(s_dir.glob("*.ckt.json"))):
                if jf.name.endswith("_tb.ckt.json"):
                    continue
                design = load_design(jf)
                erc_ok = bool(design.ok and design.root is not None)
                hard_gate_ok: bool | None = None
                svs_ok = False
                score: float | None = None
                stubs: int | None = None
                render_status = "not_reached"
                if erc_ok and design.root is not None:
                    if skip_render:
                        render_status = "skipped_by_flag"
                    else:
                        cs = compile_schematic(design.root, solver=solver, compiler=compiler)
                        hard_gate_ok = bool(cs.metrics.hard_gates_passed)
                        score, stubs = round(float(cs.metrics.layout_score), 1), int(cs.metrics.distant_net_stubs)
                        render_status = "passed" if hard_gate_ok else "failed"
                    emitted = emit_netlist(design, backend="spice")
                    svs_ok = _check_emitted_spice(design, emitted, td_path / f"{s_name}_{idx}")

                passed = bool(erc_ok and svs_ok and (hard_gate_ok is not False))
                rec = {
                    "task_id": f"{s_name}/{jf.stem.replace('.ckt', '')}",
                    "module": design.root.name if design.root is not None else jf.stem, "suite": s_name,
                    "erc_ok": erc_ok, "render_status": render_status, "hard_gates_passed": hard_gate_ok,
                    "svs_clean": svs_ok, "svs_method": "spice_reimport", "layout_score": score,
                    "distant_net_stubs": stubs, "iterations": 1, "passed": passed,
                }
                tasks.append(rec)

    if not tasks and not root.is_dir():
        raise FileNotFoundError(
            f"No benchmark tasks found for suite '{suite_key}' under '{root}'. "
            "Pass --benchmarks-root DIR pointing to the CktIR benchmarks directory."
        )

    n = len(tasks)
    pass_cnt = sum(1 for t in tasks if t["passed"])
    render_measured = sum(1 for t in tasks if t.get("render_status") in ("passed", "failed"))
    render_passed = sum(1 for t in tasks if t.get("render_status") == "passed")
    render_skipped = sum(1 for t in tasks if t.get("render_status") in ("skipped_by_flag", "skipped_by_manifest"))
    hg_rate = round(render_passed / render_measured, 4) if render_measured > 0 else None
    svs_cnt = sum(1 for t in tasks if t["svs_clean"])
    pass_at_1 = round(pass_cnt / n, 4) if n else 0.0
    pass_at_k = round(1.0 - (1.0 - pass_at_1) ** max(1, int(k)), 4) if n else 0.0
    med_iters = float(statistics.median([t["iterations"] for t in tasks])) if n else 0.0
    avg_receipt_bytes = round(sum(len(json.dumps(t).encode("utf-8")) for t in tasks) / max(1, n), 1) if n else 0.0
    avg_tokens = round(avg_receipt_bytes / 4.0, 1)
    observed_attempts = int(sum(int(t.get("iterations", 1)) for t in tasks))
    return {
        "$schema": "cktir/bench_report/v2",
        "suite": suite_key, "solver": solver, "compiler": compiler, "skip_render": bool(skip_render),
        "k": max(1, int(k)), "task_count": n,
        "metrics": {
            "pass_at_1": pass_at_1, "pass_at_k": pass_at_k, "pass_at_k_estimate": pass_at_k,
            "pass_at_k_method": "extrapolated_from_deterministic_single_run",
            "observed_attempts": observed_attempts, "median_iterations": med_iters,
            "render_measured": render_measured, "render_passed": render_passed, "render_skipped": render_skipped,
            "hard_gate_pass_rate": hg_rate,
            "svs_clean_rate": round(svs_cnt / n, 4) if n else 0.0,
            "spice_import_complete_rate": round(sum(1 for t in tasks if t.get("import_complete", True)) / n, 4) if n else 0.0,
            "mcp_token_budget": avg_tokens, "mcp_token_budget_estimate": avg_tokens,
            "avg_task_receipt_bytes": avg_receipt_bytes,
        },
        "tasks": tasks,
    }


_RENDER_CELL = {"passed": "OK", "failed": "FAIL", "skipped_by_flag": "SKIP (flag)", "skipped_by_manifest": "SKIP (manifest)", "not_reached": "N/A"}


def format_bench_markdown(report: dict[str, Any]) -> str:
    """Format a run_benchmark_suite report as a deterministic Markdown scoreboard."""
    m = report["metrics"]
    hg_rate, rm, rp, rs = m.get("hard_gate_pass_rate"), int(m.get("render_measured", 0)), int(m.get("render_passed", 0)), int(m.get("render_skipped", 0))
    hg_str = (f"{hg_rate * 100:.1f}% ({rp}/{rm})" if hg_rate is not None else f"N/A ({rp}/{rm})") + (f", {rs} skipped" if rs else "")
    lines = [
        f"# CktIR Benchmark Scoreboard (`{report['suite']}`, solver=`{report['solver']}`)", "",
        f"- **Tasks:** {report['task_count']}",
        f"- **Pass@1:** {m['pass_at_1'] * 100:.1f}% | **Pass@{report['k']} (est.):** {m['pass_at_k'] * 100:.1f}%",
        f"- **Hard Gate Pass Rate:** {hg_str} | **SVS Clean Rate:** {m['svs_clean_rate'] * 100:.1f}%",
        f"- **Median Iterations:** {m['median_iterations']:.1f} | **Est. MCP Token Budget/Task:** {m['mcp_token_budget']:.1f}",
        "", "| Task | Module | ERC | Hard Gates | SVS | Score | Stubs | Status |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for t in report.get("tasks", []):
        hg_cell = _RENDER_CELL.get(str(t.get("render_status") or ""), "OK" if t.get("hard_gates_passed") else "FAIL")
        sc_cell = f"{t['layout_score']:.1f}" if t.get("layout_score") is not None else "N/A"
        st_cell = str(t["distant_net_stubs"]) if t.get("distant_net_stubs") is not None else "N/A"
        lines.append(
            f"| `{t['task_id']}` | `{t['module']}` | {'OK' if t['erc_ok'] else 'FAIL'} "
            f"| {hg_cell} | {'OK' if t['svs_clean'] else 'FAIL'} "
            f"| {sc_cell} | {st_cell} | **{'PASS' if t['passed'] else 'FAIL'}** |"
        )
    return "\n".join(lines) + "\n"


def _build_bench_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="benchmarks/run_bench.py",
        description="Run standardized CktIR benchmark evaluation harness across Pillar 1/2 suites.",
    )
    p.add_argument("--suite", choices=["analog_ip", "sar_adc", "external_pdk", "external_rf", "all"], default="analog_ip")
    p.add_argument("--external-dir", default="")
    p.add_argument("--external-source", default="")
    p.add_argument("--external-cache", default="")
    p.add_argument("--fetch-external", action="store_true")
    p.add_argument("--k", type=int, default=1)
    p.add_argument("--solver", choices=["grid", "sa", "milp"], default="grid")
    p.add_argument("--compiler", default="default")
    p.add_argument("--skip-render", action="store_true")
    p.add_argument("--format", choices=["json", "markdown"], default="markdown")
    p.add_argument("--benchmarks-root", default="")
    p.add_argument("-o", "--output", default="")
    return p


def _build_catalog_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="benchmarks/run_bench.py catalog",
        description="Query the verified Merkle-hashed subcircuit skill catalog.",
    )
    p.add_argument("--query", default="")
    p.add_argument("--motif", default="")
    p.add_argument("--suite", default="")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--benchmarks-root", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    from cktir.schematic import SchematicCompilerUnavailableError

    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "catalog":
        args = _build_catalog_parser().parse_args(args_list[1:])
        res = query_subcircuit_catalog(
            benchmarks_root=args.benchmarks_root or None,
            query=args.query,
            motif=args.motif,
            suite=args.suite,
            limit=args.limit,
        )
        print(json.dumps(res, indent=2, ensure_ascii=True))
        return 0

    args = _build_bench_parser().parse_args(args_list)
    try:
        report = run_benchmark_suite(
            suite=args.suite,
            benchmarks_root=args.benchmarks_root or None,
            k=args.k,
            solver=args.solver,
            compiler=args.compiler,
            external_dir=args.external_dir or None,
            external_cache=args.external_cache or None,
            fetch_external=bool(args.fetch_external),
            skip_render=bool(args.skip_render),
            external_sources=[args.external_source] if args.external_source else None,
        )
    except SchematicCompilerUnavailableError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if report["task_count"] == 0:
        print(
            f"ERROR: Suite '{args.suite}' has 0 tasks under benchmarks root. Pass --benchmarks-root DIR.",
            file=sys.stderr,
        )
        return 1
    text = format_bench_markdown(report) if args.format == "markdown" else json.dumps(report, indent=2) + "\n"
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"Wrote benchmark report to {out_path}")
    else:
        print(text, end="")
    return 0 if report["metrics"]["pass_at_1"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
