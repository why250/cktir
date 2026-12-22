"""Architecture guardrails: zero-dep core, <=11.5k LOC budget, <=600 LOC per-module cap, and re-export compatibility."""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "cktir"
STDLIB_NAMES = set(sys.stdlib_module_names) | {"cktir"}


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
    """Enforce steady-state <= 11.5k non-blank LOC and <= 600 LOC across every src/cktir/ module."""
    all_files = sorted(SRC_ROOT.rglob("*.py"))
    total_nb = sum(_nonblank_loc(f) for f in all_files)
    assert total_nb <= 11500, f"src/cktir/ non-blank LOC ({total_nb}) exceeds 11.5k hard ceiling!"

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
        "validate", "netlist", "render", "fmt", "sim", "index", "svs", "edit",
        "materialize", "size", "audit", "mcp", "serve", "measure", "import-spice", "import-project",
        "measure-adc", "measure-serdes", "char-pdk", "sim-batch", "mc", "plugin-check",
        "pex-delta", "export-constraints", "migrate", "simulators", "bench", "catalog", "semantics", "info",
    }
    assert top_cmds == expected_top
    assert edit_cmds == {"set-device", "rename-net"}
    assert len(top_cmds) + len(edit_cmds) == 32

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
