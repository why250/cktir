"""PR-M1 architecture guardrails: zero-dep core, LOC ceiling, and re-export compatibility."""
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


def test_core_loc_budget_and_modularized_module_caps() -> None:
    """Enforce steady-state <= 15.5k non-blank LOC and <= 750 LOC on refactored core modules."""
    total_nb = sum(_nonblank_loc(f) for f in SRC_ROOT.rglob("*.py"))
    assert total_nb <= 15500, f"src/cktir/ non-blank LOC ({total_nb}) exceeds 15.5k hard ceiling!"

    for mod_name in (
        "sim.py",
        "sim_mc.py",
        "sim_pex.py",
        "backends_eda.py",
        "backend_xschem.py",
        "import_spice.py",
        "spice_partition.py",
        "measure.py",
        "measure_fft.py",
    ):
        loc = _nonblank_loc(SRC_ROOT / mod_name)
        assert loc <= 750, f"Refactored module {mod_name} ({loc} LOC) exceeds 750 LOC target!"


def test_modularized_public_reexports_backward_compatible() -> None:
    from cktir.backends_eda import (
        D4_ORIENTS,
        XschemBackend,
        apply_d4,
        solve_d4_zero_jog_origin,
        verify_eda_roundtrip_svs,
    )
    from cktir.import_spice import PartitionReport, decompose_flat_spice_module
    from cktir.measure import (
        AdcDynamicMetrics,
        compute_adc_fft_metrics,
        measure_transient_adc,
        radix2_fft,
        sample_at_clock_edges,
    )
    from cktir.sim import (
        MetricStats,
        MonteCarloResult,
        ParamSpread,
        PexDeltaReport,
        bind_pex_netlist,
        run_monte_carlo,
        run_pex_delta,
    )

    assert all(
        x is not None
        for x in (
            D4_ORIENTS,
            XschemBackend,
            apply_d4,
            solve_d4_zero_jog_origin,
            verify_eda_roundtrip_svs,
            PartitionReport,
            decompose_flat_spice_module,
            AdcDynamicMetrics,
            compute_adc_fft_metrics,
            measure_transient_adc,
            radix2_fft,
            sample_at_clock_edges,
            MetricStats,
            MonteCarloResult,
            ParamSpread,
            PexDeltaReport,
            bind_pex_netlist,
            run_monte_carlo,
            run_pex_delta,
        )
    )
