"""Measurement CLI commands (measure, measure-adc, measure-serdes)."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from ..measure import measure_raw_file, write_metrics_report
from ._common import _add_args, _emit_json, _fail


def _cmd_measure(args: argparse.Namespace) -> int:
    kind = getattr(args, "kind", "ac").strip().lower()
    if kind == "ac":
        fn = write_metrics_report if args.output else measure_raw_file
        kw = {"out_node": args.out_node, "in_node": args.in_node, "supply_source": args.supply, "supply_node": args.supply_node}
        report = fn(args.raw_file, args.output, **kw) if args.output else fn(args.raw_file, **kw)
        if args.json:
            return _emit_json(report)
        ac = report["ac"]
        print(f"[METRICS] out={ac['out_node']} | A0={ac['dc_gain_db']:.2f} dB | BW_3dB={ac['bw_3db_hz']} Hz | UGBW={ac['ugbw_hz']} Hz | PM={ac['phase_margin_deg']} deg | P_dc={report['dc_power_w']} W")
        return 0

    from ..workbench import WorkbenchKernel

    specs = (json.loads(Path(args.spec_file).read_text(encoding="utf-8")).get("specs") or []) if getattr(args, "spec_file", "") else None
    report = WorkbenchKernel().measure(
        args.raw_file, out_node=args.out_node or "", in_node=args.in_node, kind=kind, settle_tol=args.settle_tol,
        step_time=args.step_time, spot_freq_hz=args.spot_freq if args.spot_freq > 0 else None, gain_db=args.gain_db,
        f_band_hz=args.f_band, specs=specs,
    )
    _emit_json(report, args.output or None)
    return 0 if (not specs or "spec_report" not in report or report["spec_report"].get("all_passed", False)) else 1


def _cmd_measure_adc(args: argparse.Namespace) -> int:
    from ..measure import evaluate_specs, measure_transient_adc

    metrics = measure_transient_adc(
        args.raw_file, signal_node=args.signal, clk_node=args.clk, fs_hz=args.fs, threshold=args.threshold,
        edge=args.edge, window=args.window, full_scale_vpp=args.full_scale if args.full_scale > 0 else None,
    )
    payload: dict[str, object] = {"ok": metrics.n_fft > 0, "metrics": metrics.to_dict()}
    if args.spec_file:
        specs = json.loads(Path(args.spec_file).read_text(encoding="utf-8")).get("specs") or []
        verdict = evaluate_specs(specs, metrics.to_spec_measurements(), run_complete=metrics.n_fft > 0)
        payload["spec_report"], payload["ok"] = verdict, bool(verdict.get("all_passed", False))
    _emit_json(payload, args.output or None)
    return 0 if payload["ok"] else 1


def _cmd_measure_serdes(args: argparse.Namespace) -> int:
    from ..measure import read_transient_series
    from ..measure_serdes import extract_rising_edges, measure_nrz_eye, measure_pll_lock, measure_tone_nonuniform, prbs7
    from ..raw_parser import parse_raw_file

    try:
        sigs = [args.signal, args.ref_signal] if args.mode == "pll-lock" else [args.signal]
        if args.mode == "pll-lock" and not args.ref_signal:
            raise ValueError("--ref-signal is required for pll-lock mode.")
        t, data = read_transient_series(parse_raw_file(Path(args.raw_file)), sigs)
        y = data[args.signal]
        if args.mode == "eye":
            res = measure_nrz_eye(t, y, prbs7(args.prbs_bits), ui=args.ui, t0=args.t0, first_bit=args.first_bit, phases=args.phases).to_dict()
        elif args.mode == "pll-lock":
            start, stop = (t[0] if args.start is None else args.start), (t[-1] if args.stop is None else args.stop)
            if not (math.isfinite(start) and math.isfinite(stop) and t[0] <= start < stop <= t[-1]):
                raise ValueError("Invalid PLL observation window: require finite t[0] <= start < stop <= t[-1].")
            res = measure_pll_lock(
                extract_rising_edges(t, data[args.ref_signal], args.threshold), extract_rising_edges(t, y, args.threshold),
                period=args.period, start=start, stop=stop, freq_tol_ppm=args.freq_tol_ppm, hold_s=args.hold,
            ).to_dict()
        else:
            start, stop = (0.0 if args.start is None else args.start), (t[-1] if args.stop is None else args.stop)
            res = measure_tone_nonuniform(t, y, freq_hz=args.freq_hz, start=start, stop=stop).to_dict()
    except (FileNotFoundError, KeyError, OSError, ValueError) as exc:
        return _fail(f"error: {exc}", code=2)
    return _emit_json(res, ensure_ascii=True)


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_meas = sub.add_parser("measure", help="Extract AC, transient step, noise, or PSRR/CMRR metrics from a .raw file")
    _add_args(p_meas, (("raw_file", {}), ("--kind", {"choices": ["ac", "tran", "noise", "psrr", "cmrr"], "default": "ac"}), ("--out", {"dest": "out_node", "default": ""}), ("--in", {"dest": "in_node", "default": ""}), ("--supply", {"default": "v_dd"}), ("--supply-node", {"default": "vdd"}), ("--settle-tol", {"type": float, "default": 0.01}), ("--step-time", {"type": float, "default": 0.0}), ("--spot-freq", {"type": float, "default": 0.0}), ("--gain-db", {"type": float, "default": 0.0}), ("--f-band", {"type": float, "default": 1e6}), ("--spec-file", {"default": ""}), ("-o", "--output", {"default": ""}), ("--json", {"action": "store_true"})))
    p_meas.set_defaults(func=_cmd_measure)

    p_madc = sub.add_parser("measure-adc", help="Compute pure-stdlib Radix-2 FFT ADC dynamic metrics (ENOB/SNDR/SFDR) from a transient .raw file")
    _add_args(p_madc, (("raw_file", {}), ("--signal", {"required": True}), ("--clk", {"default": ""}), ("--fs", {"type": float, "default": 1.0}), ("--threshold", {"type": float, "default": 0.9}), ("--edge", {"choices": ["rising", "falling"], "default": "rising"}), ("--window", {"choices": ["hann", "blackman_harris", "rect"], "default": "hann"}), ("--full-scale", {"type": float, "default": 0.0}), ("--spec-file", {"default": ""}), ("-o", "--output", {"default": ""})))
    p_madc.set_defaults(func=_cmd_measure_adc)

    p_ms = sub.add_parser("measure-serdes", help="Compute pure-stdlib SerDes eye, PLL lock, or non-uniform tone metrics from .raw")
    _add_args(p_ms, (("raw_file", {}), ("--mode", {"choices": ["eye", "pll-lock", "tone"], "required": True}), ("--signal", {"required": True}), ("--ref-signal", {"default": ""})))
    for flag, typ, dflt in (("--ui", float, 200e-12), ("--t0", float, 0.0), ("--prbs-bits", int, 127), ("--first-bit", int, 16), ("--phases", int, 64), ("--threshold", float, 0.9), ("--period", float, 4e-9), ("--freq-tol-ppm", float, 100.0), ("--hold", float, 320e-9), ("--freq-hz", float, 1e9), ("--start", float, None), ("--stop", float, None)):
        p_ms.add_argument(flag, type=typ, default=dflt)
    p_ms.set_defaults(func=_cmd_measure_serdes)
