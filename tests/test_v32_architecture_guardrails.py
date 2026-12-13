"""Architecture guardrails: zero-dep core, <=13.5k LOC budget, <=750 LOC per-module cap, and re-export compatibility."""
from __future__ import annotations

import ast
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
    """Enforce steady-state <= 13.5k non-blank LOC and <= 750 LOC across every src/cktir/ module."""
    all_files = sorted(SRC_ROOT.rglob("*.py"))
    total_nb = sum(_nonblank_loc(f) for f in all_files)
    assert total_nb <= 13500, f"src/cktir/ non-blank LOC ({total_nb}) exceeds 13.5k hard ceiling!"

    oversized = [
        (str(f.relative_to(SRC_ROOT)), _nonblank_loc(f))
        for f in all_files
        if _nonblank_loc(f) > 750
    ]
    assert oversized == [], f"Modules exceeding 750 non-blank LOC cap: {oversized}"


def test_modularized_public_reexports_backward_compatible() -> None:
    from cktir.backends_eda import (
        D4_ORIENTS,
        XschemBackend,
        apply_d4,
        solve_d4_zero_jog_origin,
        verify_eda_roundtrip_svs,
    )
    from cktir.gmid import SizingRecommendation, audit_dc_op_soa, size_mosfet_gmid
    from cktir.import_spice import PartitionReport, decompose_flat_spice_module
    from cktir.measure import (
        AdcDynamicMetrics,
        compute_adc_fft_metrics,
        measure_transient_adc,
        radix2_fft,
        sample_at_clock_edges,
    )
    from cktir.schematic._placement import (
        HighsMilpPlacementSolver,
        SimulatedAnnealingPlacementSolver,
    )
    from cktir.schematic._routing import _render_distant_stubs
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
            D4_ORIENTS,
            XschemBackend,
            apply_d4,
            solve_d4_zero_jog_origin,
            verify_eda_roundtrip_svs,
            SizingRecommendation,
            audit_dc_op_soa,
            size_mosfet_gmid,
            PartitionReport,
            decompose_flat_spice_module,
            AdcDynamicMetrics,
            compute_adc_fft_metrics,
            measure_transient_adc,
            radix2_fft,
            sample_at_clock_edges,
            HighsMilpPlacementSolver,
            SimulatedAnnealingPlacementSolver,
            _render_distant_stubs,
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


def test_v37_host_version_and_schematic_api_v1_alignment() -> None:
    """Host package version, __version__, zero core deps, and schematic API v1 stay aligned."""
    import tomllib

    import cktir
    from cktir.schematic.api import API_VERSION

    pyproject = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == cktir.__version__
    assert tuple(int(x) for x in cktir.__version__.split(".")[:2]) >= (3, 7)
    assert pyproject["project"]["dependencies"] == []
    assert API_VERSION == 1
