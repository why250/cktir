"""Deterministic Monte Carlo mismatch & yield analysis built on CktIR simulation."""
from __future__ import annotations

import math
import random
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .model import Design

if TYPE_CHECKING:
    from .sim import SimRunner

from .measure import evaluate_specs, measure_ac_response


@dataclass(frozen=True)
class ParamSpread:
    """Statistical Gaussian spread specification for Monte Carlo parameter perturbation."""

    name: str
    nominal: float
    rel_sigma: float = 0.0
    abs_sigma: float = 0.0


@dataclass(frozen=True)
class MetricStats:
    """Summary statistics across Monte Carlo samples for a single metric."""

    count: int
    mean: float
    std: float
    min_val: float
    max_val: float
    p05: float
    p50: float
    p95: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "mean": round(self.mean, 6),
            "std": round(self.std, 6),
            "min": round(self.min_val, 6),
            "max": round(self.max_val, 6),
            "p05": round(self.p05, 6),
            "p50": round(self.p50, 6),
            "p95": round(self.p95, 6),
        }


@dataclass(frozen=True)
class MonteCarloResult:
    """Aggregated statistical and yield result from parallel Monte Carlo simulator runs."""

    ok: bool
    module: str
    n_runs: int
    completed_runs: int
    seed: int
    yield_passed: int
    yield_pct: float
    metric_stats: dict[str, MetricStats]
    samples: list[dict[str, Any]]
    offset_stats: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.ok,
            "module": self.module,
            "n_runs": self.n_runs,
            "completed_runs": self.completed_runs,
            "seed": self.seed,
            "yield_passed": self.yield_passed,
            "yield_pct": round(self.yield_pct, 2),
            "metric_stats": {k: v.to_dict() for k, v in self.metric_stats.items()},
            "samples": self.samples,
        }
        if self.offset_stats is not None:
            out["offset_stats"] = self.offset_stats
        return out


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _summarize_metric(values: list[float]) -> MetricStats:
    s = sorted(values)
    n = len(s)
    mean = sum(s) / n
    var = sum((x - mean) ** 2 for x in s) / max(1, n - 1) if n > 1 else 0.0
    return MetricStats(
        count=n,
        mean=mean,
        std=math.sqrt(var),
        min_val=s[0],
        max_val=s[-1],
        p05=_percentile(s, 0.05),
        p50=_percentile(s, 0.50),
        p95=_percentile(s, 0.95),
    )


def run_monte_carlo(
    design: Design,
    spreads: Sequence[ParamSpread],
    *,
    n_runs: int = 10,
    seed: int = 42,
    out_node: str = "",
    in_node: str = "",
    dc_node: str = "",
    offset_nodes: tuple[str, str] | None = None,
    specs: Sequence[dict[str, Any]] | None = None,
    mode: str = "full",
    simulator: str | SimRunner = "ngspice",
    backend: str = "spice",
    work_dir: str | Path | None = None,
    max_workers: int = 4,
    timeout_sec: float = 60.0,
    mpi_ranks: int = 1,
) -> MonteCarloResult:
    """Run seeded parallel Monte Carlo simulations with Gaussian parameter spreads and yield estimation."""
    from .measure import measure_dc_power
    from .sim import _resolve_simulator_runner, run_simulation

    runner, _, _ = _resolve_simulator_runner(simulator)

    rng = random.Random(seed)
    sample_draws: list[dict[str, float]] = []
    for _ in range(n_runs):
        draw: dict[str, float] = {}
        for sp in spreads:
            val = sp.nominal * (1.0 + rng.gauss(0.0, sp.rel_sigma)) + rng.gauss(0.0, sp.abs_sigma)
            if sp.nominal > 0 and val <= 0:
                val = max(sp.nominal * 1e-3, 1e-18)
            draw[sp.name] = val
        sample_draws.append(draw)

    base_dir = Path(work_dir) if work_dir else Path.cwd() / ".cktir_sim" / f"{design.root.name}_mc"
    base_dir.mkdir(parents=True, exist_ok=True)

    def _exec_sample(idx: int, draw: dict[str, float]) -> dict[str, Any]:
        s_dir = base_dir / f"mc_{idx:03d}"
        directives = tuple(f".param {k}={v:.6g}" for k, v in draw.items())
        res = run_simulation(
            design,
            mode=mode,
            simulator=simulator,
            backend=backend,
            work_dir=s_dir,
            timeout_sec=timeout_sec,
            extra_directives=directives,
            corner_name=f"mc_{idx:03d}",
            mpi_ranks=mpi_ranks,
        )
        meas: dict[str, float | None] = {}
        if res.ok and res.raw_path and Path(res.raw_path).is_file():
            rf = runner.parse_raw(Path(res.raw_path))
            if out_node:
                ac = measure_ac_response(rf, out_node, in_node=in_node)
                meas["dc_gain_db"] = ac.dc_gain_db
                meas["bw_3db_hz"] = ac.bw_3db_hz
                meas["ugbw_hz"] = ac.ugbw_hz
                meas["phase_margin_deg"] = ac.phase_margin_deg
            p_dc = measure_dc_power(rf)
            if p_dc is not None:
                meas["dc_power_w"] = p_dc
        if dc_node and res.dc_op_nodes:
            v_dc = res.dc_op_nodes.get(dc_node.strip().lower())
            if v_dc is not None:
                meas[f"v_{dc_node.strip().lower()}"] = float(v_dc)
        if offset_nodes and res.dc_op_nodes:
            vp = res.dc_op_nodes.get(offset_nodes[0].strip().lower())
            vn = res.dc_op_nodes.get(offset_nodes[1].strip().lower())
            if vp is not None and vn is not None:
                meas["v_offset_mv"] = (float(vp) - float(vn)) * 1e3

        passed = res.ok
        if specs:
            verdict = evaluate_specs(specs, meas, run_complete=res.ok)
            passed = bool(verdict.get("all_passed", False))
        return {
            "run": idx,
            "ok": res.ok,
            "passed": passed,
            "params": {k: round(v, 9) for k, v in draw.items()},
            "metrics": {k: round(v, 6) if isinstance(v, (int, float)) else None for k, v in meas.items()},
        }

    workers = max(1, min(max_workers, n_runs or 1))
    samples_by_idx: dict[int, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_exec_sample, i, d): i for i, d in enumerate(sample_draws)}
        for fut in as_completed(futs):
            rec = fut.result()
            samples_by_idx[int(rec["run"])] = rec

    ordered_samples = [samples_by_idx[i] for i in range(n_runs)]
    completed = sum(1 for s in ordered_samples if s["ok"])
    yield_passed = sum(1 for s in ordered_samples if s["passed"])
    yield_pct = (100.0 * yield_passed / n_runs) if n_runs > 0 else 0.0

    metric_buckets: dict[str, list[float]] = {}
    for s in ordered_samples:
        for mk, mv in s["metrics"].items():
            if isinstance(mv, (int, float)) and math.isfinite(mv):
                metric_buckets.setdefault(mk, []).append(float(mv))

    from .measure import compute_mc_offset_stats

    stats = {mk: _summarize_metric(vals) for mk, vals in metric_buckets.items() if vals}
    offset_stats = compute_mc_offset_stats(metric_buckets["v_offset_mv"]) if metric_buckets.get("v_offset_mv") else None
    return MonteCarloResult(
        ok=(completed == n_runs and n_runs > 0),
        module=design.root.name,
        n_runs=n_runs,
        completed_runs=completed,
        seed=seed,
        yield_passed=yield_passed,
        yield_pct=yield_pct,
        metric_stats=stats,
        samples=ordered_samples,
        offset_stats=offset_stats,
    )

