"""Simulation, PVT/MC, PEX delta, PDK characterization, sizing, and SOA audit CLI commands."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..fmt import parse_eng_number
from ..gmid import audit_dc_op_soa, size_mosfet_gmid
from ..sim import SimulatorNotFoundError, run_simulation
from ._common import _add_args, _add_pex_args, _emit_json, _fail, _load_or_fail


def _cmd_sim(args: argparse.Namespace) -> int:
    design = _load_or_fail(args.file)
    if design is None:
        return 1
    use_cache = bool(getattr(args, "cache", False))
    cache = None
    cache_key = ""
    if use_cache:
        from ..cache import MerkleCache
        from ..index import build_design_index

        merkle = {e.name: e.merkle_hash for e in build_design_index(design)}.get(design.root.name, "")
        cache = MerkleCache()
        cache_key = cache.make_key(
            f"sim:{args.simulator}:{args.backend}", merkle,
            {"mode": args.mode, "pex": args.pex or "", "pex_subckt": args.pex_subckt or ""},
        )
        cached = cache.get_json(cache_key)
        if cached is not None:
            if args.json:
                _emit_json({**cached, "cache_hit": True, "cache_key": cache_key})
            else:
                print(f"[CACHE HIT] sim({cached.get('mode', args.mode)}) {cached.get('module', design.root.name)} ({cache_key})")
            return 0 if cached.get("ok") else 1
    try:
        result = run_simulation(
            design, mode=args.mode, simulator=args.simulator, backend=args.backend, work_dir=args.work_dir or None,
            dc_op_out=args.dc_op_out or None, mpi_ranks=args.mpi_ranks, pex_path=args.pex or None,
            pex_subckt=args.pex_subckt, pex_source_subckt=args.pex_source_subckt,
        )
    except SimulatorNotFoundError as exc:
        return _fail(f"ERROR: {exc}", code=2)
    if cache is not None and result.ok:
        cache.put_json(cache_key, result.to_dict())
    if args.json:
        payload = result.to_dict() if not use_cache else {**result.to_dict(), "cache_hit": False, "cache_key": cache_key}
        _emit_json(payload)
    else:
        tag = " [CACHE MISS]" if use_cache else ""
        print(f"[{'PASS' if result.ok else 'FAIL'}]{tag} sim({result.mode}) {result.module} -> {result.netlist_path}")
        if result.plots:
            print(f"  Plots: {', '.join(result.plots)}")
        if result.dc_op_path:
            print(f"  DC OP sidecar: {result.dc_op_path} ({len(result.dc_op_nodes)} nodes)")
        if result.message:
            print(f"  {result.message}")
    return 0 if result.ok else 1


def _cmd_size(args: argparse.Namespace) -> int:
    id_a, l_m = parse_eng_number(args.id), parse_eng_number(args.length)
    if id_a is None or l_m is None:
        return _fail(f"ERROR: invalid engineering value for --id '{args.id}' or --l '{args.length}'.")
    rec = size_mosfet_gmid(kind=args.kind, gm_over_id=args.gmid, id_a=id_a, l_m=l_m, pdk=args.pdk)
    if args.json:
        return _emit_json(rec.to_dict())
    print(f"[{rec.pdk}] {rec.kind} @ gm/Id={rec.gm_over_id} V^-1, Id={args.id}, L={rec.l_formatted} -> W={rec.w_formatted} (nf={rec.recommended_nf}, gm={rec.gm_s:.3g}S, Vov~={rec.vov_est_v:.3f}V)")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    design = _load_or_fail(args.file)
    if design is None:
        return 1
    dc_payload = json.loads(Path(args.dc_op).read_text(encoding="utf-8"))
    nodes = dc_payload.get("nodes") if isinstance(dc_payload, dict) and "nodes" in dc_payload else dc_payload
    report = audit_dc_op_soa(design.root, nodes, pdk=args.pdk, min_sat_margin=args.min_margin, instance_prefix=args.instance)
    if args.json:
        _emit_json(report.to_dict())
    else:
        print(f"[{'PASS' if report.ok else 'FAIL'}] SOA & Saturation Audit ({report.module}, pdk={report.pdk})")
        for r in report.rows:
            print(f"  - {r.ref} ({r.kind}): {r.region}, |Vds|={r.vds_abs:.3f}V, margin={r.sat_margin:.3f}V -> {'OK' if not r.issues else '; '.join(r.issues)}")
    return 0 if report.ok else 1


def _cmd_char_pdk(args: argparse.Namespace) -> int:
    from ..workbench import WorkbenchKernel

    l_grid = tuple(x.strip() for x in args.l_grid.split(",") if x.strip())
    res = WorkbenchKernel().char_pdk(
        pdk=args.pdk, corner=args.corner, temp_c=args.temp, vbs_v=args.vbs, l_grid=l_grid,
        pdk_root=args.pdk_root or None, simulator=args.simulator,
    )
    return _emit_json(res)


def _cmd_sim_batch(args: argparse.Namespace) -> int:
    from ..workbench import WorkbenchKernel

    corners = [{"name": f"T{int(t)}", "temp_c": t} for t in (float(x.strip()) for x in args.temps.split(",") if x.strip())]
    res = WorkbenchKernel().sim_batch(
        args.file, corners, mode=args.mode, simulator=args.simulator, backend=args.backend,
        max_workers=args.workers, timeout_sec=args.timeout, mpi_ranks=args.mpi_ranks,
    )
    _emit_json(res)
    return 0 if res["ok"] else 1


def _cmd_mc(args: argparse.Namespace) -> int:
    from ..workbench import WorkbenchKernel

    spreads: list[dict[str, object]] = []
    for raw in args.spread:
        k, rest = raw.split("=", 1)
        nom_s, sig_s = rest.split(":", 1)
        nom = parse_eng_number(nom_s)
        if nom is None:
            raise ValueError(f"Invalid nominal value '{nom_s}' in --spread '{raw}'.")
        spreads.append({"name": k.strip(), "nominal": nom, "rel_sigma": float(sig_s)})
    res = WorkbenchKernel().monte_carlo(
        args.file, spreads, n_runs=args.runs, seed=args.seed, out_node=args.out_node, in_node=args.in_node,
        dc_node=args.dc_node, simulator=args.simulator, work_dir=args.work_dir or None, max_workers=args.workers,
    )
    _emit_json(res)
    return 0 if res.get("ok") else 1


def _cmd_pex_delta(args: argparse.Namespace) -> int:
    from ..workbench import WorkbenchKernel

    res = WorkbenchKernel().sim_pex(
        args.file, args.pex, out_node=args.out_node, in_node=args.in_node, kind=args.kind,
        pex_subckt=args.pex_subckt, pex_source_subckt=args.pex_source_subckt,
        simulator=args.simulator, backend=args.backend, pdk=args.pdk, work_dir=args.work_dir or None,
    )
    _emit_json(res)
    return 0 if res.get("ok") else 1


def _cmd_simulators(args: argparse.Namespace) -> int:
    from ..sim import detect_simulators

    info = detect_simulators()
    if args.json:
        return _emit_json(info)
    for name, meta in info.items():
        status = f"available ({meta['binary']})" if meta["available"] else "not found"
        print(f"{name:10s} ext={meta['netlist_ext']:5s} {status}")
    return 0


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_sim = sub.add_parser("sim", help="Run progressive SPICE simulation (dry-run / short / full)")
    _add_args(p_sim, (("file", {}), ("--mode", {"choices": ["dry-run", "short", "full"], "default": "full"}), ("--sim", "--simulator", {"dest": "simulator", "default": "ngspice"}), ("--mpi-ranks", {"type": int, "default": 1}), ("-b", "--backend", {"default": "spice"}), ("--work-dir", {"default": ""}), ("--dc-op-out", {"default": ""}), ("--cache", {"action": "store_true"}), ("--json", {"action": "store_true"})))
    _add_pex_args(p_sim)
    p_sim.set_defaults(func=_cmd_sim)

    p_size = sub.add_parser("size", help="Physics-guided open-PDK gm/Id MOSFET sizing helper")
    _add_args(p_size, (("--kind", {"choices": ["nmos", "pmos"], "required": True}), ("--gmid", {"type": float, "required": True}), ("--id", {"required": True}), ("--l", {"dest": "length", "required": True}), ("--pdk", {"default": "sky130"}), ("--json", {"action": "store_true"})))
    p_size.set_defaults(func=_cmd_size)

    p_aud = sub.add_parser("audit", help="Audit MOSFET SOA voltage ratings and saturation margin against .dc_op.json")
    _add_args(p_aud, (("file", {}), ("--dc-op", {"required": True}), ("--pdk", {"default": "sky130"}), ("--min-margin", {"type": float, "default": 0.05}), ("--instance", {"default": ""}), ("--json", {"action": "store_true"})))
    p_aud.set_defaults(func=_cmd_audit)

    p_cpdk = sub.add_parser("char-pdk", help="Characterize and cache an open-PDK gm/Id LUT via ngspice")
    _add_args(p_cpdk, (("--pdk", {"default": "sky130"}), ("--corner", {"default": "tt"}), ("--temp", {"type": float, "default": 27.0}), ("--vbs", {"type": float, "default": 0.0}), ("--pdk-root", {"default": ""}), ("--l-grid", {"default": "180n,360n,500n"}), ("--sim", "--simulator", {"dest": "simulator", "default": "ngspice"})))
    p_cpdk.set_defaults(func=_cmd_char_pdk)

    p_sb = sub.add_parser("sim-batch", help="Run parallel multi-temperature/PVT SPICE simulations")
    _add_args(p_sb, (("file", {}), ("--temps", {"default": "-40,27,125"}), ("--mode", {"choices": ["dry-run", "short", "full"], "default": "full"}), ("--sim", "--simulator", {"dest": "simulator", "default": "ngspice"}), ("--mpi-ranks", {"type": int, "default": 1}), ("-b", "--backend", {"default": "spice"}), ("--workers", {"type": int, "default": 4}), ("--timeout", {"type": float, "default": 60.0})))
    p_sb.set_defaults(func=_cmd_sim_batch)

    p_mc = sub.add_parser("mc", help="Run seeded parallel Monte Carlo simulations with Gaussian parameter spreads")
    _add_args(p_mc, (("file", {}), ("--spread", {"action": "append", "required": True}), ("--runs", {"type": int, "default": 10}), ("--seed", {"type": int, "default": 42}), ("--out", {"dest": "out_node", "default": ""}), ("--in", {"dest": "in_node", "default": ""}), ("--dc-node", {"default": ""}), ("--sim", "--simulator", {"dest": "simulator", "default": "ngspice"}), ("--workers", {"type": int, "default": 4}), ("--work-dir", {"default": ""})))
    p_mc.set_defaults(func=_cmd_mc)

    p_pex = sub.add_parser("pex-delta", help="Run Pre-Layout vs. Post-Layout PEX simulation and emit FrozenRunSnapshot delta report")
    _add_args(p_pex, (("file", {}), ("--out", {"dest": "out_node", "required": True}), ("--in", {"dest": "in_node", "default": ""}), ("--kind", {"choices": ["ac", "tran", "adc"], "default": "ac"}), ("--sim", "--simulator", {"dest": "simulator", "default": "ngspice"}), ("-b", "--backend", {"default": "spice"}), ("--pdk", {"default": "sky130"}), ("--work-dir", {"default": ""}), ("--json", {"action": "store_true"})))
    _add_pex_args(p_pex, req=True)
    p_pex.set_defaults(func=_cmd_pex_delta)

    p_sims = sub.add_parser("simulators", help="List registered simulator runners and PATH availability")
    p_sims.add_argument("--json", action="store_true")
    p_sims.set_defaults(func=_cmd_simulators)
