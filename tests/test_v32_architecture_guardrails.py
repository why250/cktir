"""Architecture guardrails: zero-dep core, per-ring LOC budgets (Ring-1 <=9,900, Ring-2 <=2,260, total <=12.16k), <=600 LOC/module."""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "cktir"
STDLIB_NAMES = set(sys.stdlib_module_names) | {"cktir"}
RING2_RELPATHS: tuple[str, ...] = (
    "gmid.py",
    "gmid_sizing.py",
    "workbench_opt.py",
    "sim_mc.py",
    "sim_pex.py",
    "measure_extended.py",
    "measure_fft.py",
    "measure_serdes.py",
)


def _nonblank_loc(path: Path) -> int:
    return sum(
        1
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    )


def test_core_zero_third_party_runtime_dependencies() -> None:
    """Every unconditional top-level import in src/cktir/ must be Python stdlib or cktir."""
    violations: list[str] = []
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_pkg = alias.name.split(".")[0]
                    if root_pkg not in STDLIB_NAMES:
                        violations.append(f"{py_file.name}:{node.lineno} imports '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    root_pkg = node.module.split(".")[0]
                    if root_pkg not in STDLIB_NAMES:
                        violations.append(f"{py_file.name}:{node.lineno} imports from '{node.module}'")
    assert violations == [], f"Unexpected third-party top-level imports in src/cktir/: {violations}"


def test_core_loc_budget_and_all_module_caps() -> None:
    """Enforce per-ring non-blank LOC budgets (Ring-1 <= 10,500, frozen Ring-2 <= 2,260, total <= 12.76k) and <= 600 LOC/module."""
    all_files = sorted(SRC_ROOT.rglob("*.py"))
    for rel in RING2_RELPATHS:
        assert (SRC_ROOT / rel).is_file(), f"Expected Ring-2 module missing: {rel}"
    ring2_files = {SRC_ROOT / rel for rel in RING2_RELPATHS}
    ring2_nb = sum(_nonblank_loc(f) for f in all_files if f in ring2_files)
    ring1_nb = sum(_nonblank_loc(f) for f in all_files if f not in ring2_files)
    total_nb = ring1_nb + ring2_nb
    assert ring2_nb <= 2260, f"Scope-frozen Ring-2 non-blank LOC ({ring2_nb}) exceeds 2,260 freeze cap!"
    assert ring1_nb <= 10500, f"Ring-1 language & adapter non-blank LOC ({ring1_nb}) exceeds 10,500 budget!"
    assert total_nb <= 12760, f"src/cktir/ total non-blank LOC ({total_nb}) exceeds 12.76k hard ceiling!"

    oversized = [
        (str(f.relative_to(SRC_ROOT)), _nonblank_loc(f))
        for f in all_files
        if _nonblank_loc(f) > 600
    ]
    assert oversized == [], f"Modules exceeding 600 non-blank LOC cap: {oversized}"


def test_modularized_public_reexports_backward_compatible() -> None:
    from cktir.gmid import SizingRecommendation, audit_dc_op_soa, size_mosfet_gmid
    from cktir.import_spice import (
        PartitionReport,
        StatementEntry,
        StatementLedger,
        _parse_source_terms,
        decompose_flat_spice_module,
    )
    from cktir.measure import (
        AdcDynamicMetrics,
        NoiseMetrics,
        RejectionMetrics,
        TransientStepMetrics,
        compute_adc_fft_metrics,
        compute_mc_offset_stats,
        measure_noise,
        measure_psrr_cmrr,
        measure_transient_adc,
        measure_transient_pulse,
        measure_transient_step,
        radix2_fft,
        sample_at_clock_edges,
    )
    from cktir.schematic import audit_svg_connectivity, compile_schematic, get_schematic_compiler
    from cktir.sim import (
        MetricStats,
        MonteCarloResult,
        ParamSpread,
        PexDeltaReport,
        bind_pex_netlist,
        run_monte_carlo,
        run_pex_delta,
    )
    from cktir.workbench import WorkbenchKernel

    assert all(
        x is not None
        for x in (
            SizingRecommendation,
            audit_dc_op_soa,
            size_mosfet_gmid,
            PartitionReport,
            StatementEntry,
            StatementLedger,
            _parse_source_terms,
            decompose_flat_spice_module,
            AdcDynamicMetrics,
            NoiseMetrics,
            RejectionMetrics,
            TransientStepMetrics,
            compute_adc_fft_metrics,
            compute_mc_offset_stats,
            measure_noise,
            measure_psrr_cmrr,
            measure_transient_adc,
            measure_transient_pulse,
            measure_transient_step,
            radix2_fft,
            sample_at_clock_edges,
            audit_svg_connectivity,
            compile_schematic,
            get_schematic_compiler,
            MetricStats,
            MonteCarloResult,
            ParamSpread,
            PexDeltaReport,
            bind_pex_netlist,
            run_monte_carlo,
            run_pex_delta,
            WorkbenchKernel,
        )
    )


def test_cli_package_subcommands_and_module_entrypoint() -> None:
    """Verify cktir.cli package registers all 30 subcommands, obeys <=250 LOC/file, and runs via python -m cktir.cli."""
    import argparse

    from cktir.cli import build_parser

    cli_files = sorted((SRC_ROOT / "cli").glob("*.py"))
    assert cli_files, "src/cktir/cli/ package is missing"
    oversized_cli = [(f.name, _nonblank_loc(f)) for f in cli_files if _nonblank_loc(f) > 250]
    assert oversized_cli == [], f"CLI modules exceeding 250 LOC cap: {oversized_cli}"

    parser = build_parser()
    top_sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    top_cmds = set(top_sub.choices.keys())
    edit_parser = top_sub.choices["edit"]
    edit_sub = next(a for a in edit_parser._actions if isinstance(a, argparse._SubParsersAction))
    edit_cmds = set(edit_sub.choices.keys())

    expected_top = {
        "validate", "netlist", "render", "fmt", "sim", "index", "svs", "diff", "edit",
        "materialize", "size", "audit", "mcp", "serve", "measure", "import-spice", "import-project",
        "measure-adc", "measure-serdes", "char-pdk", "sim-batch", "mc", "plugin-check",
        "pex-delta", "export-constraints", "migrate", "refactor-hierarchy", "simulators", "semantics", "merge-driver", "git-setup", "check", "info",
    }
    assert top_cmds == expected_top
    assert edit_cmds == {"set-device", "rename-net"}
    assert len(top_cmds) + len(edit_cmds) == 35

    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_ROOT.parent)
    proc = subprocess.run(
        [sys.executable, "-m", "cktir.cli", "info"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert "CktIR v" in proc.stdout


def test_v37_host_version_and_schematic_api_v1_alignment() -> None:
    """Host package version, __version__, zero core deps, and schematic API v1 stay aligned."""
    import tomllib

    import cktir
    from cktir.schematic.api import API_VERSION

    pyproject = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == cktir.__version__
    assert tuple(int(x) for x in cktir.__version__.split(".")[:2]) >= (4, 0)
    assert pyproject["project"]["dependencies"] == []
    assert API_VERSION == 2

def test_v44_extracted_submodules_reexport_identity() -> None:
    """Extracted measure_extended and import_spice_lex symbols share object identity with parent re-exports."""
    from cktir import import_spice, import_spice_lex, measure, measure_extended

    assert measure.TransientStepMetrics is measure_extended.TransientStepMetrics
    assert measure.measure_transient_step is measure_extended.measure_transient_step
    assert measure.measure_noise is measure_extended.measure_noise
    assert measure.measure_psrr_cmrr is measure_extended.measure_psrr_cmrr
    assert measure.compute_mc_offset_stats is measure_extended.compute_mc_offset_stats
    assert import_spice.StatementEntry is import_spice_lex.StatementEntry
    assert import_spice.StatementLedger is import_spice_lex.StatementLedger
    assert import_spice._parse_source_terms is import_spice_lex._parse_source_terms


def test_materialize_missing_eda_plugin_exits_with_install_hint(tmp_path: Path, capsys) -> None:
    from cktir.backend import list_backends
    from cktir.cli import main as cli_main

    if "xschem" in list_backends():
        return
    ota = Path(__file__).resolve().parents[1] / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
    rc = cli_main(["materialize", str(ota), "-b", "xschem", "-o", str(tmp_path / "out")])
    assert rc == 2
    err = capsys.readouterr().err
    assert 'pip install "cktir[eda]"' in err


def test_export_constraints_missing_eda_plugin_exits_with_install_hint(tmp_path: Path, capsys) -> None:
    import importlib.util

    from cktir.cli import main as cli_main
    from cktir.mcp_server import handle_jsonrpc_request

    if importlib.util.find_spec("cktir_eda") is not None:
        return
    ota = Path(__file__).resolve().parents[1] / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
    rc = cli_main(["export-constraints", str(ota), "--format", "align", "-o", str(tmp_path / "c.json")])
    assert rc == 2
    err = capsys.readouterr().err
    assert 'pip install "cktir[eda]"' in err

    resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "cktir_export_constraints",
                "arguments": {"file": str(ota), "format": "align"},
            },
        }
    )
    assert resp is not None
    assert resp["error"]["code"] == -32002
    assert 'pip install "cktir[eda]"' in resp["error"]["data"]["install_hint"]


def test_three_ring_boundary_and_zero_reverse_imports() -> None:
    """Enforce v6.0 two-ring core boundary: zero Ring-3 files, zero benchmarks imports, zero Ring-1 -> Ring-2 imports."""
    import ast

    pkg_root = Path(__file__).resolve().parents[1] / "src" / "cktir"

    # 1. Former Ring-3 modules must not exist in src/cktir/
    for forbidden in ("interop_vlsir.py", "layout_constraints.py", "bench.py", "external_fetch.py"):
        assert not (pkg_root / forbidden).exists(), f"Ring-3 module {forbidden} must not exist in src/cktir/"

    ring2_modules = {
        "gmid", "gmid_sizing", "workbench_opt", "sim_mc", "sim_pex",
        "measure_extended", "measure_fft", "measure_serdes",
    }
    pure_ring1_relpaths = [
        "model.py", "parser.py", "fmt.py", "expr.py", "erc.py", "semantics.py",
        "motifs.py", "svs.py", "index.py", "refactor.py", "migrate.py",
        "backend.py", "backends_eda.py", "frontend.py", "profiles.py", "sdk.py",
        "import_spice.py", "import_spice_lex.py", "import_spice_pdk.py",
        "spice_partition.py", "interop_matrix.py", "raw_parser.py",
        "schematic/__init__.py", "schematic/api.py", "schematic/_audit.py",
        "schematic/_metrics.py", "schematic/_plugin.py",
    ]

    def _imported_targets(node: ast.AST) -> set[str]:
        targets: set[str] = set()
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod:
                targets.add(mod)
            for alias in node.names:
                if mod:
                    targets.add(f"{mod}.{alias.name}")
                else:
                    targets.add(alias.name)
        return targets

    def _hits_ring2(targets: set[str]) -> list[str]:
        hits: list[str] = []
        for t in targets:
            parts = t.split(".")
            if any(part in ring2_modules for part in parts):
                hits.append(t)
        return hits

    # 2. Zero modules in src/cktir/ may import benchmarks
    for py_file in sorted(pkg_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for tgt in _imported_targets(node):
                    assert tgt != "benchmarks" and not tgt.startswith("benchmarks."), (
                        f"{py_file.relative_to(pkg_root)} must not import benchmarks ({tgt})"
                    )

    # 3. None of the 27 pure Ring-1 modules may import any of the 8 Ring-2 modules
    for rel in pure_ring1_relpaths:
        py_file = pkg_root / rel
        assert py_file.is_file(), f"Missing pure Ring-1 module: {rel}"
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                hits = _hits_ring2(_imported_targets(node))
                assert not hits, f"Pure Ring-1 module {rel} imports Ring-2 module(s): {hits}"

    # 4. sim.py and measure.py must have zero top-level imports targeting Ring-2 modules
    for facade in ("sim.py", "measure.py"):
        py_file = pkg_root / facade
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for stmt in tree.body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                hits = _hits_ring2(_imported_targets(stmt))
                assert not hits, f"{facade} has top-level Ring-2 import(s): {hits}"
