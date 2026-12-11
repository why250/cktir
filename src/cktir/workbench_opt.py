"""Multi-objective PVT/MC Pareto specification optimizer for WorkbenchKernel."""
from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .measure import evaluate_specs
from .refactor import transact_edits


def run_optimize_specs(
    kernel: Any,
    file_path: str | Path,
    *,
    param_name: str = "",
    lo: float | None = None,
    hi: float | None = None,
    out_node: str,
    specs: Sequence[dict[str, Any]],
    in_node: str = "",
    max_iters: int = 6,
    log_space: bool = True,
    work_dir: str | Path | None = None,
    param_specs: Sequence[dict[str, Any]] | None = None,
    method: str = "coordinate",
    max_evals: int = 24,
    corners: Sequence[dict[str, Any]] | None = None,
    mc_spreads: Sequence[dict[str, Any]] | None = None,
    mc_runs: int = 0,
    min_yield_pct: float = 0.0,
    pareto: bool = False,
) -> dict[str, Any]:
    """Closed-loop single- or multi-parameter search via transact_edits -> ngspice -> measure -> @spec."""
    import re

    from .fmt import normalize_eng_number, parse_eng_number
    from .measure import measure_raw_file

    target = Path(file_path)
    legacy_single = param_specs is None
    if legacy_single:
        if not param_name or lo is None or hi is None:
            raise ValueError("Provide either 'param_specs' or ('param_name', 'lo', 'hi').")
        p_specs = [
            {
                "name": str(param_name),
                "lo": float(lo),
                "hi": float(hi),
                "log_space": bool(log_space),
                "rel_step": 0.25,
            }
        ]
        eff_method = "grid" if method == "coordinate" else str(method).strip().lower()
        eval_budget = max(2, min(int(max_iters), 20)) if eff_method == "grid" else max(2, min(int(max_evals), 64))
    else:
        p_specs = []
        for entry in param_specs:
            p_lo = float(entry["lo"])
            p_hi = float(entry["hi"])
            p_log = bool(entry.get("log_space", True)) and p_lo > 0.0 and p_hi > 0.0
            p_specs.append(
                {
                    "name": str(entry["name"]).strip(),
                    "lo": p_lo,
                    "hi": p_hi,
                    "log_space": p_log,
                    "rel_step": max(0.05, min(0.5, float(entry.get("rel_step", 0.25)))),
                }
            )
        if not p_specs:
            raise ValueError("param_specs must contain at least one parameter specification.")
        eff_method = str(method or "coordinate").strip().lower()
        eval_budget = max(2, min(int(max_evals), 64))

    if eff_method not in ("grid", "coordinate", "nelder_mead"):
        raise ValueError(f"Unsupported optimization method '{eff_method}'. Use 'grid', 'coordinate', or 'nelder_mead'.")

    dim = len(p_specs)
    for ps in p_specs:
        if ps["lo"] <= 0.0:
            ps["log_space"] = False

    def _u_to_val(j: int, u: float) -> float:
        ps = p_specs[j]
        u_c = max(0.0, min(1.0, float(u)))
        if ps["log_space"]:
            return 10.0 ** (math.log10(ps["lo"]) + (math.log10(ps["hi"]) - math.log10(ps["lo"])) * u_c)
        return ps["lo"] + (ps["hi"] - ps["lo"]) * u_c

    def _val_to_u(j: int, val: float) -> float:
        ps = p_specs[j]
        lo_v, hi_v = ps["lo"], ps["hi"]
        if hi_v <= lo_v:
            return 0.5
        v_c = max(lo_v, min(hi_v, float(val)))
        if ps["log_space"]:
            return (math.log10(v_c) - math.log10(lo_v)) / (math.log10(hi_v) - math.log10(lo_v))
        return (v_c - lo_v) / (hi_v - lo_v)

    def _spec_deficit(verdict: dict[str, Any], meas: dict[str, float | None], run_ok: bool) -> float:
        if not run_ok:
            return 1e4
        cond_re = re.compile(r"^(>=|<=|>|<|==)\s*([0-9.eE+-]+[a-zA-Z]*)$")
        total = 0.0
        for v in verdict.get("verdicts", []):
            if v.get("judgment") == "pass" or v.get("judgment") == "unconstrained":
                continue
            val = v.get("value")
            cond = str(v.get("condition") or "").strip()
            m = cond_re.match(cond)
            if val is None or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or not m:
                total += 10.0
                continue
            op, thr_tok = m.group(1), m.group(2)
            thr = parse_eng_number(thr_tok)
            if thr is None:
                total += 10.0
                continue
            scale = max(abs(thr), 1.0)
            fv = float(val)
            if op in (">=", ">"):
                total += max(0.0, (thr - fv) / scale)
            elif op in ("<=", "<"):
                total += max(0.0, (fv - thr) / scale)
            else:
                total += abs(fv - thr) / scale
        # Tiny power tie-breaker so equal-deficit points prefer lower power
        pwr = meas.get("dc_power_w")
        if isinstance(pwr, (int, float)) and math.isfinite(float(pwr)) and float(pwr) > 0.0:
            total += 1e-4 * min(float(pwr), 1.0)
        return total

    def _build_transact_ops(param_vals: dict[str, str]) -> list[dict[str, Any]]:
        ops: list[dict[str, Any]] = []
        for pname, vstr in param_vals.items():
            if "." in pname:
                ref, attr = pname.split(".", 1)
                ops.append({"op": "set_device", "ref": ref, "updates": {attr: vstr}, "sync_match": True})
            else:
                ops.append({"op": "set_param", "name": pname, "value": vstr})
        return ops

    base_work = Path(work_dir) if work_dir else kernel.cache_dir / f"opt_{target.stem}"
    history: list[dict[str, Any]] = []
    eval_cache: dict[tuple[float, ...], dict[str, Any]] = {}
    best_rec: dict[str, Any] | None = None
    converged = False

    def _evaluate(u_vec: list[float]) -> dict[str, Any]:
        nonlocal best_rec, converged
        key = tuple(round(max(0.0, min(1.0, float(x))), 4) for x in u_vec)
        if key in eval_cache:
            return eval_cache[key]

        idx = len(history)
        param_vals = {
            p_specs[j]["name"]: normalize_eng_number(f"{_u_to_val(j, key[j]):.6g}")
            for j in range(dim)
        }
        tx = transact_edits(target, _build_transact_ops(param_vals))
        meas: dict[str, float | None] = {}
        corner_list = list(corners) if corners else [{"name": "nom", "temp_c": None}]
        worst_deficit = -1.0
        worst_verdict: dict[str, Any] | None = None
        worst_meas: dict[str, float | None] = {}
        all_corners_ok = bool(tx.ok)
        if tx.ok:
            for c_idx, corner in enumerate(corner_list):
                c_name = str(corner.get("name", f"c{c_idx}"))
                c_temp = corner.get("temp_c")
                sim_res = kernel.sim(
                    target,
                    mode="full",
                    work_dir=base_work / f"iter_{idx:02d}_{c_name}",
                    temp_c=float(c_temp) if c_temp is not None else None,
                )
                c_ok = bool(sim_res.get("ok"))
                c_meas: dict[str, float | None] = {}
                if c_ok and sim_res.get("raw_path"):
                    rep = measure_raw_file(sim_res["raw_path"], out_node=out_node, in_node=in_node)
                    ac = rep.get("ac") or {}
                    c_meas["dc_gain_db"] = ac.get("dc_gain_db")
                    c_meas["bw_3db_hz"] = ac.get("bw_3db_hz")
                    c_meas["ugbw_hz"] = ac.get("ugbw_hz")
                    c_meas["phase_margin_deg"] = ac.get("phase_margin_deg")
                    c_meas["dc_power_w"] = rep.get("dc_power_w")
                c_verd = evaluate_specs(specs, c_meas, run_complete=c_ok)
                c_def = _spec_deficit(c_verd, c_meas, c_ok)
                all_corners_ok = all_corners_ok and c_ok and bool(c_verd.get("all_passed", False))
                if c_def > worst_deficit:
                    worst_deficit = c_def
                    worst_verdict = c_verd
                    worst_meas = c_meas
        meas = worst_meas
        verdict = worst_verdict or evaluate_specs(specs, meas, run_complete=False)
        passed_cnt = sum(1 for v in verdict.get("verdicts", []) if v.get("judgment") == "pass")
        all_ok = bool(all_corners_ok and verdict.get("all_passed", False))
        cost = worst_deficit if worst_deficit >= 0.0 else _spec_deficit(verdict, meas, False)

        mc_yield_pct: float | None = None
        if mc_spreads and mc_runs > 0 and all_ok:
            mc_res = kernel.monte_carlo(
                target,
                mc_spreads,
                n_runs=int(mc_runs),
                out_node=out_node,
                in_node=in_node,
                specs=specs,
                work_dir=base_work / f"iter_{idx:02d}_mc",
            )
            mc_yield_pct = float(mc_res.get("yield_pct", 0.0))
            if mc_yield_pct < float(min_yield_pct):
                all_ok = False
                cost += (float(min_yield_pct) - mc_yield_pct) / 100.0
        spec_summary = [
            {
                "name": v.get("name"),
                "judgment": v.get("judgment"),
                "value": round(float(v["value"]), 4) if isinstance(v.get("value"), (int, float)) else None,
                "condition": v.get("condition"),
            }
            for v in verdict.get("verdicts", [])
        ]
        rec: dict[str, Any] = {
            "iter": idx,
            "params": param_vals,
            "cost": round(cost, 6),
            "passed_count": passed_cnt,
            "all_passed": all_ok,
            "spec_summary": spec_summary,
            "u": list(key),
            "area_proxy": round(sum(key) / max(1, dim), 4),
            "power_w": meas.get("dc_power_w"),
            "worst_case_pvt_margin": round(-cost, 6),
            "mc_yield_pct": mc_yield_pct,
        }
        if legacy_single:
            rec["param"] = p_specs[0]["name"]
            rec["value"] = param_vals[p_specs[0]["name"]]
            rec["metrics"] = meas

        history.append(rec)
        eval_cache[key] = rec

        if best_rec is None or (
            (all_ok and not best_rec["all_passed"])
            or (all_ok == best_rec["all_passed"] and (passed_cnt > best_rec["passed_count"] or (passed_cnt == best_rec["passed_count"] and cost < best_rec["cost"])))
        ):
            best_rec = rec
        if all_ok and not pareto:
            converged = True
        return rec

    # Determine starting point from current file params (fallback midpoint 0.5)
    init_doc = json.loads(target.read_text(encoding="utf-8"))
    init_params = dict(init_doc.get("params") or {})
    u_start: list[float] = []
    for j, ps in enumerate(p_specs):
        raw_v = init_params.get(ps["name"])
        parsed = parse_eng_number(str(raw_v)) if raw_v is not None else None
        u_start.append(_val_to_u(j, parsed) if parsed is not None else 0.5)

    if eff_method == "grid":
        if dim == 1:
            for i in range(eval_budget):
                u_pt = [i / max(1, eval_budget - 1)]
                _evaluate(u_pt)
                if converged:
                    break
        else:
            pts_per_axis = max(2, int(round(eval_budget ** (1.0 / dim))))
            from itertools import product

            axes = [[i / (pts_per_axis - 1) for i in range(pts_per_axis)] for _ in range(dim)]
            for combo in product(*axes):
                if len(history) >= eval_budget or converged:
                    break
                _evaluate(list(combo))

    elif eff_method == "coordinate":
        cur = _evaluate(u_start)
        steps = [float(ps["rel_step"]) for ps in p_specs]
        while len(history) < eval_budget and not converged and max(steps) >= 0.02:
            improved = False
            for j in range(dim):
                if len(history) >= eval_budget or converged:
                    break
                for sign in (1.0, -1.0):
                    if len(history) >= eval_budget or converged:
                        break
                    cand_u = list(cur["u"])
                    cand_u[j] = max(0.0, min(1.0, cand_u[j] + sign * steps[j]))
                    if abs(cand_u[j] - cur["u"][j]) < 1e-4:
                        continue
                    cand = _evaluate(cand_u)
                    if cand["cost"] < cur["cost"] - 1e-9 or (cand["all_passed"] and not cur["all_passed"]):
                        cur = cand
                        improved = True
                        break
            if not improved:
                steps = [s * 0.5 for s in steps]

    elif eff_method == "nelder_mead":
        simplex: list[dict[str, Any]] = [_evaluate(u_start)]
        for j in range(dim):
            if len(history) >= eval_budget or converged:
                break
            v = list(u_start)
            step_j = float(p_specs[j]["rel_step"])
            v[j] = v[j] + step_j if v[j] + step_j <= 1.0 else max(0.0, v[j] - step_j)
            simplex.append(_evaluate(v))

        while len(history) < eval_budget and not converged and len(simplex) == dim + 1:
            simplex.sort(key=lambda r: (0 if r["all_passed"] else 1, r["cost"]))
            centroid = [sum(s["u"][j] for s in simplex[:-1]) / dim for j in range(dim)]
            worst = simplex[-1]

            # Reflection
            xr = [max(0.0, min(1.0, centroid[j] + (centroid[j] - worst["u"][j]))) for j in range(dim)]
            fr = _evaluate(xr)
            if converged or len(history) >= eval_budget:
                break
            if simplex[0]["cost"] <= fr["cost"] < simplex[-2]["cost"]:
                simplex[-1] = fr
                continue
            if fr["cost"] < simplex[0]["cost"]:
                xe = [max(0.0, min(1.0, centroid[j] + 2.0 * (xr[j] - centroid[j]))) for j in range(dim)]
                fe = _evaluate(xe)
                simplex[-1] = fe if fe["cost"] < fr["cost"] else fr
                continue
            # Contraction
            xc = [max(0.0, min(1.0, centroid[j] + 0.5 * (worst["u"][j] - centroid[j]))) for j in range(dim)]
            fc = _evaluate(xc)
            if fc["cost"] < worst["cost"]:
                simplex[-1] = fc
                continue
            # Shrink toward best
            best_u = simplex[0]["u"]
            new_simplex = [simplex[0]]
            for s in simplex[1:]:
                if len(history) >= eval_budget or converged:
                    break
                xs = [max(0.0, min(1.0, best_u[j] + 0.5 * (s["u"][j] - best_u[j]))) for j in range(dim)]
                new_simplex.append(_evaluate(xs))
            simplex = new_simplex

    # Ensure the file on disk holds the best evaluated parameter vector
    if best_rec is not None and history and history[-1]["params"] != best_rec["params"]:
        transact_edits(target, _build_transact_ops(best_rec["params"]))

    best_params = dict(best_rec["params"]) if best_rec is not None else {}
    first_name = p_specs[0]["name"]
    kernel._record_ledger(
        "optimize_specs",
        {
            "file": str(target),
            "params": [ps["name"] for ps in p_specs],
            "method": eff_method,
            "converged": converged,
            "evals": len(history),
        },
    )
    any_passed = any(bool(h.get("all_passed")) for h in history)
    pareto_frontier: list[dict[str, Any]] = []
    pool = [h for h in history if h.get("all_passed")] or history
    for cand in pool:
        c_pwr = float(cand["power_w"]) if isinstance(cand.get("power_w"), (int, float)) else 1e9
        c_area = float(cand.get("area_proxy", 1.0))
        c_cost = float(cand.get("cost", 1e9))
        c_yld = -(float(cand["mc_yield_pct"]) if isinstance(cand.get("mc_yield_pct"), (int, float)) else 0.0)
        c_vec = (c_pwr, c_area, c_cost, c_yld)
        dominated = False
        for other in pool:
            if other is cand:
                continue
            o_pwr = float(other["power_w"]) if isinstance(other.get("power_w"), (int, float)) else 1e9
            o_vec = (
                o_pwr,
                float(other.get("area_proxy", 1.0)),
                float(other.get("cost", 1e9)),
                -(float(other["mc_yield_pct"]) if isinstance(other.get("mc_yield_pct"), (int, float)) else 0.0),
            )
            if all(o <= c for o, c in zip(o_vec, c_vec, strict=True)) and any(o < c for o, c in zip(o_vec, c_vec, strict=True)):
                dominated = True
                break
        if not dominated:
            pareto_frontier.append({k: v for k, v in cand.items() if k not in ("u", "spec_summary")})

    return {
        "ok": any_passed,
        "converged": any_passed,
        "method": eff_method,
        "param_name": first_name,
        "best_value": best_params.get(first_name),
        "best_params": best_params,
        "iterations": len(history),
        "evals": len(history),
        "pareto_frontier": pareto_frontier,
        "spec_summary": best_rec["spec_summary"] if best_rec is not None else [],
        "history": [
            {k: v for k, v in h.items() if k not in ("u", "spec_summary")}
            for h in history
        ],
    }
