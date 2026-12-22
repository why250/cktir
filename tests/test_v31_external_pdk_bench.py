"""PR-E3 tests: external_pdk suite integration in cktir bench, catalog, CLI, and MCP."""
from __future__ import annotations

from pathlib import Path

from benchmarks.run_bench import (
    build_subcircuit_catalog,
    format_bench_markdown,
    query_subcircuit_catalog,
    run_benchmark_suite,
)
from benchmarks.run_bench import (
    main as bench_main,
)


def test_bench_external_pdk_suite_and_all(tmp_path: Path) -> None:
    from cktir import list_schematic_compilers

    skip_render = not bool(list_schematic_compilers())
    ext_rep = run_benchmark_suite(suite="external_pdk", k=1, skip_render=skip_render)
    assert ext_rep["task_count"] == 15
    assert ext_rep["metrics"]["pass_at_1"] == 1.0
    assert ext_rep["$schema"] == "cktir/bench_report/v2"
    assert ext_rep["metrics"]["hard_gate_pass_rate"] == (None if skip_render else 1.0)
    assert ext_rep["metrics"]["svs_clean_rate"] == 1.0
    assert ext_rep["metrics"]["spice_import_complete_rate"] == 1.0

    pdks = {t["pdk"] for t in ext_rep["tasks"]}
    assert pdks == {"sky130", "ihp_sg13g2", "gf180mcu"}

    md = format_bench_markdown(ext_rep)
    assert "external_pdk" in md
    assert "Pass@1:** 100.0%" in md

    all_rep = run_benchmark_suite(suite="all", k=1, skip_render=skip_render)
    assert all_rep["task_count"] == 37
    assert all_rep["metrics"]["pass_at_1"] == 1.0
    assert all_rep["metrics"]["hard_gate_pass_rate"] == (None if skip_render else 1.0)
    assert all_rep["metrics"]["svs_clean_rate"] == 1.0

    # Graceful empty fallback when custom benchmarks_root lacks external_pdk/manifest.json
    empty_rep = run_benchmark_suite(suite="external_pdk", benchmarks_root=tmp_path, skip_render=skip_render)
    assert empty_rep["task_count"] == 0
    assert empty_rep["metrics"]["pass_at_1"] == 0.0


def test_bench_external_pdk_cli_mcp_and_catalog(tmp_path: Path) -> None:
    from cktir import list_schematic_compilers

    skip_render = not bool(list_schematic_compilers())
    out_md = tmp_path / "ext_scoreboard.md"
    cli_args = ["--suite", "external_pdk", "--format", "markdown", "-o", str(out_md)]
    if skip_render:
        cli_args.append("--skip-render")
    rc = bench_main(cli_args)
    assert rc == 0
    assert out_md.is_file()
    assert "external_pdk/sky130_opamp_cascode" in out_md.read_text(encoding="utf-8")

    cat = build_subcircuit_catalog()
    assert cat["count"] == 37
    q_res = query_subcircuit_catalog(suite="external_pdk", limit=20)
    assert q_res["returned"] == 15
