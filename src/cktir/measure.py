"""Analog performance metric extractor and 4-state declarative @spec verifier."""
from __future__ import annotations

import cmath
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .raw_parser import RawFile, extract_dc_op, parse_raw_file

_SPICE_SCALE: dict[str, float] = {
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "meg": 1e6,
    "g": 1e9,
    "t": 1e12,
}
_NUM_WITH_SUFFIX_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)([A-Za-z]*)\s*$")


@dataclass(frozen=True)
class AcMetrics:
    """Extracted small-signal AC performance metrics."""

    out_node: str
    in_node: str
    dc_gain_db: float
    bw_3db_hz: float | None
    ugbw_hz: float | None
    phase_margin_deg: float | None
    num_points: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "out_node": self.out_node,
            "in_node": self.in_node,
            "dc_gain_db": round(self.dc_gain_db, 4),
            "bw_3db_hz": round(self.bw_3db_hz, 3) if self.bw_3db_hz is not None else None,
            "ugbw_hz": round(self.ugbw_hz, 3) if self.ugbw_hz is not None else None,
            "phase_margin_deg": round(self.phase_margin_deg, 3) if self.phase_margin_deg is not None else None,
            "num_points": self.num_points,
        }


@dataclass(frozen=True)
class SpecVerdict:
    """Immutable 4-state verdict for a single declarative simulation spec."""

    name: str
    judgment: str  # "pass" | "failed" | "not-evaluated" | "unconstrained"
    reason: str
    value: float | None = None
    unit: str = ""
    condition: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "judgment": self.judgment,
            "reason": self.reason,
            "value": self.value,
            "unit": self.unit,
            "condition": self.condition,
        }
        if self.detail:
            out["detail"] = self.detail
        return out


def parse_spec_number(raw: Any) -> tuple[float | None, str]:
    """Parse a spec bound strictly, rejecting bare 'M' (ambiguous milli vs mega)."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        return (val, "") if math.isfinite(val) else (None, "Bound must be finite.")
    s = str(raw).strip()
    m = _NUM_WITH_SUFFIX_RE.match(s)
    if not m:
        return None, f"Invalid spec number '{s}'."
    base_str, suffix = m.group(1), m.group(2)
    if suffix == "M":
        return None, "Ambiguous suffix 'M': write 'm' for milli (1e-3) or 'meg' for mega (1e6)."
    if not suffix:
        return float(base_str), ""
    scale = _SPICE_SCALE.get(suffix.lower())
    if scale is None:
        return None, f"Unsupported suffix '{suffix}' in '{s}'. Use one of f, p, n, u, m, k, meg, g, t."
    return float(base_str) * scale, ""


def _evaluate_condition(cond: str, val: float) -> tuple[bool | None, str]:
    """Evaluate a declarative spec condition string against a finite float."""
    tokens = cond.strip().split()
    if not tokens:
        return None, ""
    op = tokens[0].lower()
    if op in (">=", "<=", ">", "<") and len(tokens) == 2:
        bound, err = parse_spec_number(tokens[1])
        if bound is None:
            return None, err
        if op == ">=":
            return val >= bound, ""
        if op == "<=":
            return val <= bound, ""
        if op == ">":
            return val > bound, ""
        return val < bound, ""
    if op == "range" and len(tokens) == 3:
        lo, err_lo = parse_spec_number(tokens[1])
        hi, err_hi = parse_spec_number(tokens[2])
        if lo is None or hi is None:
            return None, err_lo or err_hi
        if lo > hi:
            return None, f"Invalid range: min ({lo}) > max ({hi})."
        return lo <= val <= hi, ""
    if op == "target" and len(tokens) == 4 and tokens[2].lower() == "tol":
        tgt, err_t = parse_spec_number(tokens[1])
        tol, err_tol = parse_spec_number(tokens[3])
        if tgt is None or tol is None:
            return None, err_t or err_tol
        if tol < 0:
            return None, "Tolerance must be non-negative."
        return abs(val - tgt) <= tol, ""
    return None, f"Unsupported spec condition '{cond}'."


def evaluate_specs(
    specs: Sequence[Mapping[str, Any]],
    measurements: Mapping[str, float | None],
    *,
    run_complete: bool = True,
    source_sha256: str = "",
) -> dict[str, Any]:
    """Evaluate declarative @spec rules into strict 4-state verdicts without coercing missing values."""
    norm_meas = {k.strip().lower(): v for k, v in measurements.items()}
    seen_names: set[str] = set()
    verdicts: list[SpecVerdict] = []

    for spec in specs:
        name = str(spec.get("name") or "").strip()
        cond = str(spec.get("condition") or "").strip()
        unit = str(spec.get("unit") or "").strip()
        key = name.lower()

        if not name:
            verdicts.append(
                SpecVerdict(
                    name="<unnamed>",
                    judgment="not-evaluated",
                    reason="invalid-spec",
                    unit=unit,
                    condition=cond,
                    detail="Spec entry is missing a 'name'.",
                )
            )
            continue

        if key in seen_names:
            verdicts.append(
                SpecVerdict(
                    name=name,
                    judgment="not-evaluated",
                    reason="duplicate-spec",
                    unit=unit,
                    condition=cond,
                    detail=f"Duplicate spec declaration for '{name}'.",
                )
            )
            continue
        seen_names.add(key)

        if not run_complete:
            verdicts.append(
                SpecVerdict(
                    name=name,
                    judgment="not-evaluated",
                    reason="run-incomplete",
                    unit=unit,
                    condition=cond,
                    detail="Simulation run did not complete; no spec can pass.",
                )
            )
            continue

        raw_val = norm_meas.get(key)
        if raw_val is None or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
            verdicts.append(
                SpecVerdict(
                    name=name,
                    judgment="not-evaluated",
                    reason="measurement-missing",
                    unit=unit,
                    condition=cond,
                    detail=f"Measurement '{name}' is missing or non-finite.",
                )
            )
            continue

        val = float(raw_val)
        if not cond:
            verdicts.append(
                SpecVerdict(
                    name=name,
                    judgment="unconstrained",
                    reason="no-condition",
                    value=val,
                    unit=unit,
                )
            )
            continue

        passed, err = _evaluate_condition(cond, val)
        if passed is None:
            verdicts.append(
                SpecVerdict(
                    name=name,
                    judgment="not-evaluated",
                    reason="invalid-spec",
                    value=val,
                    unit=unit,
                    condition=cond,
                    detail=err,
                )
            )
        elif passed:
            verdicts.append(
                SpecVerdict(
                    name=name,
                    judgment="pass",
                    reason="satisfied",
                    value=val,
                    unit=unit,
                    condition=cond,
                )
            )
        else:
            verdicts.append(
                SpecVerdict(
                    name=name,
                    judgment="failed",
                    reason="outside-spec",
                    value=val,
                    unit=unit,
                    condition=cond,
                )
            )

    counts = {
        "pass": sum(1 for v in verdicts if v.judgment == "pass"),
        "failed": sum(1 for v in verdicts if v.judgment == "failed"),
        "not-evaluated": sum(1 for v in verdicts if v.judgment == "not-evaluated"),
        "unconstrained": sum(1 for v in verdicts if v.judgment == "unconstrained"),
    }
    return {
        "$schema": "cktir/specs/v0.1",
        "source_sha256": source_sha256,
        "run_complete": run_complete,
        "all_passed": counts["failed"] == 0 and counts["not-evaluated"] == 0 and counts["pass"] > 0,
        "counts": counts,
        "verdicts": [v.to_dict() for v in verdicts],
    }


def _find_var_series(data: dict[str, list[Any]], node: str) -> list[Any]:
    target = node.strip().lower()
    candidates = (target, f"v({target})")
    for k, vals in data.items():
        if k.lower() in candidates:
            return vals
    raise KeyError(f"Node '{node}' not found in .raw plot. Available: {sorted(data.keys())}")


def _log_interp_x(f0: float, y0: float, f1: float, y1: float, target_y: float) -> float:
    """Interpolate frequency on a log-frequency axis between (f0, y0) and (f1, y1)."""
    if f0 <= 0 or f1 <= 0 or y1 == y0:
        return f0
    t = (target_y - y0) / (y1 - y0)
    return math.exp(math.log(f0) * (1.0 - t) + math.log(f1) * t)


def measure_ac_response(
    raw_file: RawFile,
    out_node: str,
    *,
    in_node: str = "",
) -> AcMetrics:
    """Extract DC gain (dB), -3dB bandwidth, UGBW, and phase margin from an AC .raw plot."""
    ac_plot = raw_file.find_plot("ac")
    if ac_plot is None:
        raise ValueError("No AC Analysis plot found in .raw file.")

    freq_series = _find_var_series(ac_plot.data, "frequency")
    out_series = _find_var_series(ac_plot.data, out_node)
    in_series = _find_var_series(ac_plot.data, in_node) if in_node else None

    freqs: list[float] = []
    gains_db: list[float] = []
    phases_deg: list[float] = []

    for idx, f_raw in enumerate(freq_series):
        f_hz = float(f_raw.real if isinstance(f_raw, complex) else f_raw)
        v_out = complex(out_series[idx])
        if in_series is not None:
            v_in = complex(in_series[idx])
            h_val = v_out / v_in if abs(v_in) > 0 else complex(0.0, 0.0)
        else:
            h_val = v_out
        mag = abs(h_val)
        gain_db = 20.0 * math.log10(max(mag, 1e-30))
        phase_deg = math.degrees(cmath.phase(h_val))
        freqs.append(f_hz)
        gains_db.append(gain_db)
        phases_deg.append(phase_deg)

    if not freqs:
        raise ValueError("AC Analysis plot contains zero frequency points.")

    # Unwrap phase monotonically for accurate phase margin interpolation
    unwrapped: list[float] = [phases_deg[0]]
    for deg in phases_deg[1:]:
        prev = unwrapped[-1]
        delta = ((deg - prev + 180.0) % 360.0) - 180.0
        unwrapped.append(prev + delta)

    dc_gain_db = gains_db[0]
    target_3db = dc_gain_db - 3.0
    bw_3db: float | None = None
    ugbw: float | None = None
    pm_deg: float | None = None

    for i in range(len(freqs) - 1):
        if bw_3db is None and gains_db[i] >= target_3db > gains_db[i + 1]:
            bw_3db = _log_interp_x(freqs[i], gains_db[i], freqs[i + 1], gains_db[i + 1], target_3db)
        if ugbw is None and gains_db[i] >= 0.0 > gains_db[i + 1]:
            ugbw = _log_interp_x(freqs[i], gains_db[i], freqs[i + 1], gains_db[i + 1], 0.0)
            t = (0.0 - gains_db[i]) / (gains_db[i + 1] - gains_db[i]) if gains_db[i + 1] != gains_db[i] else 0.0
            phase_at_ugbw = unwrapped[i] * (1.0 - t) + unwrapped[i + 1] * t
            dc_phase_ref = round(unwrapped[0] / 180.0) * 180.0
            phase_shift = phase_at_ugbw - dc_phase_ref
            pm_deg = 180.0 + phase_shift

    return AcMetrics(
        out_node=out_node,
        in_node=in_node,
        dc_gain_db=dc_gain_db,
        bw_3db_hz=bw_3db,
        ugbw_hz=ugbw,
        phase_margin_deg=pm_deg,
        num_points=len(freqs),
    )


def measure_dc_power(
    raw_file: RawFile,
    *,
    supply_source: str = "v_dd",
    supply_node: str = "vdd",
) -> float | None:
    """Compute static DC power |I(supply_source)| * V(supply_node) from Operating Point plot."""
    nodes, currents = extract_dc_op(raw_file)
    if not nodes and not currents:
        return None
    src_low = supply_source.strip().lower()
    i_val: float | None = None
    for k, val in currents.items():
        kl = k.lower()
        if kl in (src_low, f"i({src_low})", f"{src_low}#branch"):
            i_val = abs(val)
            break
    v_val = nodes.get(supply_node.strip().lower())
    if i_val is None or v_val is None:
        return None
    return abs(i_val * v_val)


def measure_raw_file(
    raw_path: str | Path,
    *,
    out_node: str,
    in_node: str = "",
    supply_source: str = "v_dd",
    supply_node: str = "vdd",
) -> dict[str, Any]:
    """Extract combined AC & DC power metrics from a SPICE .raw file."""
    rf = parse_raw_file(raw_path)
    ac = measure_ac_response(rf, out_node, in_node=in_node)
    p_dc = measure_dc_power(rf, supply_source=supply_source, supply_node=supply_node)
    return {
        "$schema": "cktir/metrics/v0.1",
        "raw_file": str(raw_path),
        "ac": ac.to_dict(),
        "dc_power_w": round(p_dc, 9) if p_dc is not None else None,
    }


def write_metrics_report(
    raw_path: str | Path,
    out_json_path: str | Path,
    *,
    out_node: str,
    in_node: str = "",
    supply_source: str = "v_dd",
    supply_node: str = "vdd",
) -> dict[str, Any]:
    """Measure a .raw file and write a non-invasive .metrics.json report."""
    report = measure_raw_file(
        raw_path,
        out_node=out_node,
        in_node=in_node,
        supply_source=supply_source,
        supply_node=supply_node,
    )
    target = Path(out_json_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


@dataclass(frozen=True)
class AdcDynamicMetrics:
    """Dynamic spectral metrics for ADC / mixed-signal transient outputs."""

    n_fft: int
    fs_hz: float
    window: str
    fin_bin: int | None
    fin_hz: float | None
    sndr_db: float | None
    enob: float | None
    sfdr_db: float | None
    snr_db: float | None
    thd_db: float | None
    fundamental_dbfs: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_fft": self.n_fft,
            "fs_hz": self.fs_hz,
            "window": self.window,
            "fin_bin": self.fin_bin,
            "fin_hz": round(self.fin_hz, 4) if self.fin_hz is not None else None,
            "sndr_db": round(self.sndr_db, 4) if self.sndr_db is not None else None,
            "enob": round(self.enob, 4) if self.enob is not None else None,
            "sfdr_db": round(self.sfdr_db, 4) if self.sfdr_db is not None else None,
            "snr_db": round(self.snr_db, 4) if self.snr_db is not None else None,
            "thd_db": round(self.thd_db, 4) if self.thd_db is not None else None,
            "fundamental_dbfs": round(self.fundamental_dbfs, 4) if self.fundamental_dbfs is not None else None,
        }

    def to_spec_measurements(self) -> dict[str, float | None]:
        """Return flat measurement dict compatible with evaluate_specs()."""
        return {
            "enob": self.enob,
            "sndr_db": self.sndr_db,
            "sfdr_db": self.sfdr_db,
            "snr_db": self.snr_db,
            "thd_db": self.thd_db,
            "fin_hz": self.fin_hz,
        }


def radix2_fft(samples: Sequence[float | complex]) -> list[complex]:
    """Pure Python stdlib iterative Cooley-Tukey Radix-2 FFT (power-of-two length)."""
    n = len(samples)
    if n == 0 or (n & (n - 1)) != 0:
        raise ValueError(f"radix2_fft requires a positive power-of-two length, got {n}.")
    buf = [complex(x) for x in samples]
    bits = n.bit_length() - 1
    for i in range(n):
        j = 0
        x = i
        for _ in range(bits):
            j = (j << 1) | (x & 1)
            x >>= 1
        if j > i:
            buf[i], buf[j] = buf[j], buf[i]

    size = 2
    while size <= n:
        half = size // 2
        w_step = cmath.exp(-2j * math.pi / size)
        for start in range(0, n, size):
            w = 1.0 + 0.0j
            for k in range(half):
                u = buf[start + k]
                t = w * buf[start + k + half]
                buf[start + k] = u + t
                buf[start + k + half] = u - t
                w *= w_step
        size <<= 1
    return buf


def sample_at_clock_edges(
    times: Sequence[float],
    signal: Sequence[float],
    clk: Sequence[float],
    *,
    threshold: float = 0.9,
    edge: str = "rising",
    delay_s: float = 0.0,
) -> list[float]:
    """Sample a non-uniform transient waveform at linearly interpolated clock edge crossings."""
    n = min(len(times), len(signal), len(clk))
    if n < 2:
        return []
    rising = edge.strip().lower() != "falling"
    edge_times: list[float] = []
    for i in range(n - 1):
        c0, c1 = float(clk[i]), float(clk[i + 1])
        crossed = (c0 < threshold <= c1) if rising else (c0 > threshold >= c1)
        if not crossed:
            continue
        dc = c1 - c0
        frac = (threshold - c0) / dc if abs(dc) > 1e-30 else 0.0
        t_cross = float(times[i]) + frac * (float(times[i + 1]) - float(times[i])) + delay_s
        edge_times.append(t_cross)

    sampled: list[float] = []
    idx = 0
    for t_s in edge_times:
        while idx < n - 2 and float(times[idx + 1]) < t_s:
            idx += 1
        t0, t1 = float(times[idx]), float(times[idx + 1])
        if t_s < t0 or t_s > t1:
            continue
        dt = t1 - t0
        frac = (t_s - t0) / dt if abs(dt) > 1e-30 else 0.0
        v = float(signal[idx]) + frac * (float(signal[idx + 1]) - float(signal[idx]))
        sampled.append(v)
    return sampled


def _fold_harmonic_bin(bin_idx: int, n_fft: int) -> int:
    half = n_fft // 2
    rem = bin_idx % n_fft
    return rem if rem <= half else n_fft - rem


def compute_adc_fft_metrics(
    samples: Sequence[float],
    *,
    fs_hz: float = 1.0,
    window: str = "hann",
    fin_bin: int | None = None,
    num_harmonics: int = 5,
    full_scale_vpp: float | None = None,
) -> AdcDynamicMetrics:
    """Compute ENOB, SNDR, SFDR, SNR, and THD from uniformly sampled ADC output using stdlib FFT."""
    n_raw = len(samples)
    if n_raw < 8:
        return AdcDynamicMetrics(0, fs_hz, window, None, None, None, None, None, None, None, None)

    n_fft = 1 << (n_raw.bit_length() - 1)
    xs = [float(v) for v in samples[-n_fft:]]
    mean_v = sum(xs) / n_fft
    xs = [v - mean_v for v in xs]

    win_name = window.strip().lower()
    if win_name == "hann":
        win = [0.5 * (1.0 - math.cos(2.0 * math.pi * k / n_fft)) for k in range(n_fft)]
        side = 2
        dc_guard = 2
    elif win_name in ("blackman_harris", "bh4"):
        win = [
            0.35875
            - 0.48829 * math.cos(2.0 * math.pi * k / n_fft)
            + 0.14128 * math.cos(4.0 * math.pi * k / n_fft)
            - 0.01168 * math.cos(6.0 * math.pi * k / n_fft)
            for k in range(n_fft)
        ]
        side = 4
        dc_guard = 4
    elif win_name in ("rect", "rectangular", "none"):
        win = [1.0] * n_fft
        side = 0
        dc_guard = 0
    else:
        raise ValueError(f"Unsupported FFT window '{window}'. Expected 'hann', 'blackman_harris', or 'rect'.")

    win_sum = sum(win)
    xw = [xs[k] * win[k] for k in range(n_fft)]
    spec = radix2_fft(xw)
    half = n_fft // 2
    # One-sided power spectrum (bins 0..N/2)
    pows = [abs(spec[k]) ** 2 for k in range(half + 1)]
    for k in range(1, half):
        pows[k] *= 2.0

    search_lo = dc_guard + 1
    search_hi = half - 1
    if fin_bin is None:
        if search_lo >= search_hi:
            return AdcDynamicMetrics(n_fft, fs_hz, win_name, None, None, None, None, None, None, None, None)
        fund_bin = max(range(search_lo, search_hi + 1), key=lambda k: pows[k])
    else:
        fund_bin = fin_bin

    sig_bins = {k for k in range(max(1, fund_bin - side), min(half, fund_bin + side) + 1)}
    dc_bins = set(range(0, dc_guard + 1))

    harm_bins: set[int] = set()
    for h in range(2, num_harmonics + 1):
        hb = _fold_harmonic_bin(fund_bin * h, n_fft)
        for k in range(max(1, hb - side), min(half, hb + side) + 1):
            if k not in sig_bins and k not in dc_bins:
                harm_bins.add(k)

    p_sig = sum(pows[k] for k in sig_bins)
    if p_sig <= 0.0:
        return AdcDynamicMetrics(n_fft, fs_hz, win_name, fund_bin, fund_bin * fs_hz / n_fft, None, None, None, None, None, None)

    p_nd = sum(pows[k] for k in range(1, half + 1) if k not in sig_bins and k not in dc_bins)
    p_harm = sum(pows[k] for k in harm_bins)
    p_noise = max(0.0, p_nd - p_harm)

    floor = 1e-30
    sndr_db = 10.0 * math.log10(p_sig / max(p_nd, floor))
    enob = (sndr_db - 1.76) / 6.02
    snr_db = 10.0 * math.log10(p_sig / max(p_noise, floor))
    thd_db = 10.0 * math.log10(max(p_harm, floor) / p_sig)

    spur_cands = [pows[k] for k in range(1, half + 1) if k not in sig_bins and k not in dc_bins]
    max_spur = max(spur_cands) if spur_cands else floor
    sfdr_db = 10.0 * math.log10(p_sig / max(max_spur, floor))

    # Fundamental peak amplitude relative to full scale (if provided) or 1.0V peak
    amp_peak = (2.0 * abs(spec[fund_bin])) / max(win_sum, floor)
    ref_peak = (full_scale_vpp / 2.0) if (full_scale_vpp and full_scale_vpp > 0) else 1.0
    fund_dbfs = 20.0 * math.log10(max(amp_peak / ref_peak, 1e-15))

    return AdcDynamicMetrics(
        n_fft=n_fft,
        fs_hz=fs_hz,
        window=win_name,
        fin_bin=fund_bin,
        fin_hz=fund_bin * fs_hz / n_fft,
        sndr_db=sndr_db,
        enob=enob,
        sfdr_db=sfdr_db,
        snr_db=snr_db,
        thd_db=thd_db,
        fundamental_dbfs=fund_dbfs,
    )


def measure_transient_adc(
    raw_path: str | Path,
    *,
    signal_node: str,
    clk_node: str = "",
    fs_hz: float = 1.0,
    threshold: float = 0.9,
    edge: str = "rising",
    window: str = "hann",
    full_scale_vpp: float | None = None,
) -> AdcDynamicMetrics:
    """Parse a SPICE transient .raw file, sample at clock edges (if given), and compute ADC FFT metrics."""
    rf = parse_raw_file(raw_path)
    tran_plot = None
    for plot in rf.plots:
        if "transient" in plot.plotname.lower() or "time" in plot.data:
            tran_plot = plot
            break
    if tran_plot is None:
        return AdcDynamicMetrics(0, fs_hz, window, None, None, None, None, None, None, None, None)

    times = [float(v.real) if isinstance(v, complex) else float(v) for v in _find_var_series(tran_plot.data, "time")]
    sig = [float(v.real) if isinstance(v, complex) else float(v) for v in _find_var_series(tran_plot.data, signal_node)]
    if not times or not sig:
        return AdcDynamicMetrics(0, fs_hz, window, None, None, None, None, None, None, None, None)

    if clk_node:
        clk = [float(v.real) if isinstance(v, complex) else float(v) for v in _find_var_series(tran_plot.data, clk_node)]
        samples = sample_at_clock_edges(times, sig, clk, threshold=threshold, edge=edge)
    else:
        samples = sig

    return compute_adc_fft_metrics(samples, fs_hz=fs_hz, window=window, full_scale_vpp=full_scale_vpp)


# ---------------------------------------------------------------------------
# v2.4 Extended Analog Metrics: Transient Step, Noise, PSRR/CMRR, MC Offset
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TransientStepMetrics:
    """Transient step-response metrics (slew rate, settling time, overshoot)."""

    out_node: str
    v_init: float
    v_final: float
    slew_rate_v_us: float | None = None
    slew_rate_pos_v_us: float | None = None
    slew_rate_neg_v_us: float | None = None
    settling_time_ns: float | None = None
    overshoot_pct: float | None = None
    settle_tol: float = 0.01
    step_time_s: float = 0.0
    n_samples: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "out_node": self.out_node,
            "v_init": round(self.v_init, 6),
            "v_final": round(self.v_final, 6),
            "slew_rate_v_us": round(self.slew_rate_v_us, 4) if self.slew_rate_v_us is not None else None,
            "slew_rate_pos_v_us": round(self.slew_rate_pos_v_us, 4) if self.slew_rate_pos_v_us is not None else None,
            "slew_rate_neg_v_us": round(self.slew_rate_neg_v_us, 4) if self.slew_rate_neg_v_us is not None else None,
            "settling_time_ns": round(self.settling_time_ns, 4) if self.settling_time_ns is not None else None,
            "overshoot_pct": round(self.overshoot_pct, 4) if self.overshoot_pct is not None else None,
            "settle_tol": self.settle_tol,
            "step_time_s": self.step_time_s,
            "n_samples": self.n_samples,
        }

    def to_spec_measurements(self) -> dict[str, float | None]:
        return {
            "slew_rate_v_us": self.slew_rate_v_us,
            "slew_rate_pos_v_us": self.slew_rate_pos_v_us,
            "slew_rate_neg_v_us": self.slew_rate_neg_v_us,
            "settling_time_ns": self.settling_time_ns,
            "overshoot_pct": self.overshoot_pct,
        }


def _interp_crossing_time(times: Sequence[float], vals: Sequence[float], level: float, *, rising: bool) -> float | None:
    for i in range(len(times) - 1):
        v0, v1 = vals[i], vals[i + 1]
        if rising and v0 <= level <= v1 and v1 > v0:
            frac = (level - v0) / (v1 - v0)
            return times[i] + frac * (times[i + 1] - times[i])
        if (not rising) and v0 >= level >= v1 and v1 < v0:
            frac = (v0 - level) / (v0 - v1)
            return times[i] + frac * (times[i + 1] - times[i])
    return None


def measure_transient_step(
    raw_or_path: RawFile | str | Path,
    out_node: str,
    *,
    v_init: float | None = None,
    v_final: float | None = None,
    settle_tol: float = 0.01,
    step_time: float = 0.0,
) -> TransientStepMetrics:
    """Extract slew rate (10%-90%), settling time, and overshoot from a transient .raw plot."""
    raw = raw_or_path if isinstance(raw_or_path, RawFile) else parse_raw_file(raw_or_path)
    tran_plot = None
    for pl in raw.plots:
        if "transient" in pl.plotname.lower() or "time" in {k.lower() for k in pl.data}:
            tran_plot = pl
            break
    if tran_plot is None:
        raise ValueError("No transient plot found in .raw file.")

    t_series = [float(x.real) for x in _find_var_series(tran_plot.data, "time")]
    v_series = [float(x.real) for x in _find_var_series(tran_plot.data, out_node)]
    if len(t_series) < 3:
        raise ValueError("Transient plot has fewer than 3 samples.")

    # Slice from step_time onward
    start_idx = 0
    for i, t in enumerate(t_series):
        if t >= step_time:
            start_idx = i
            break
    ts = t_series[start_idx:]
    vs = v_series[start_idx:]

    v0 = float(v_init) if v_init is not None else vs[0]
    tail_n = max(1, len(vs) // 20)
    vf = float(v_final) if v_final is not None else (sum(vs[-tail_n:]) / tail_n)
    dv = vf - v0
    abs_dv = abs(dv)

    sr_pos: float | None = None
    sr_neg: float | None = None
    sr_mag: float | None = None
    settle_ns: float | None = None
    overshoot: float | None = None

    if abs_dv > 1e-12:
        rising = dv > 0
        v10 = v0 + 0.1 * dv
        v90 = v0 + 0.9 * dv
        t10 = _interp_crossing_time(ts, vs, v10, rising=rising)
        t90 = _interp_crossing_time(ts, vs, v90, rising=rising)
        if t10 is not None and t90 is not None and t90 > t10:
            # V/s -> V/us (divide by 1e6)
            sr_val = (0.8 * abs_dv) / (t90 - t10) / 1e6
            sr_mag = sr_val
            if rising:
                sr_pos = sr_val
            else:
                sr_neg = sr_val

        # Settling time: last sample outside [vf - tol*|dv|, vf + tol*|dv|]
        tol_band = abs(settle_tol) * abs_dv
        last_out_idx = -1
        for i, v in enumerate(vs):
            if abs(v - vf) > tol_band:
                last_out_idx = i
        if last_out_idx < 0:
            settle_ns = 0.0
        elif last_out_idx < len(ts) - 1:
            settle_ns = max(0.0, (ts[last_out_idx + 1] - step_time) * 1e9)
        else:
            settle_ns = None  # Did not settle within simulation window

        # Overshoot percentage
        if rising:
            peak = max(vs)
            overshoot = max(0.0, (peak - vf) / abs_dv * 100.0)
        else:
            trough = min(vs)
            overshoot = max(0.0, (vf - trough) / abs_dv * 100.0)

    return TransientStepMetrics(
        out_node=out_node,
        v_init=v0,
        v_final=vf,
        slew_rate_v_us=sr_mag,
        slew_rate_pos_v_us=sr_pos,
        slew_rate_neg_v_us=sr_neg,
        settling_time_ns=settle_ns,
        overshoot_pct=overshoot,
        settle_tol=settle_tol,
        step_time_s=step_time,
        n_samples=len(ts),
    )


@dataclass(frozen=True)
class NoiseMetrics:
    """Integrated RMS and spot noise metrics from a SPICE .noise .raw file."""

    f_min_hz: float
    f_max_hz: float
    integrated_inoise_uv_rms: float | None = None
    integrated_onoise_uv_rms: float | None = None
    spot_freq_hz: float | None = None
    spot_inoise_nv_rthz: float | None = None
    spot_onoise_nv_rthz: float | None = None
    n_points: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "f_min_hz": round(self.f_min_hz, 4),
            "f_max_hz": round(self.f_max_hz, 4),
            "integrated_inoise_uv_rms": (
                round(self.integrated_inoise_uv_rms, 6) if self.integrated_inoise_uv_rms is not None else None
            ),
            "integrated_onoise_uv_rms": (
                round(self.integrated_onoise_uv_rms, 6) if self.integrated_onoise_uv_rms is not None else None
            ),
            "spot_freq_hz": round(self.spot_freq_hz, 4) if self.spot_freq_hz is not None else None,
            "spot_inoise_nv_rthz": round(self.spot_inoise_nv_rthz, 4) if self.spot_inoise_nv_rthz is not None else None,
            "spot_onoise_nv_rthz": round(self.spot_onoise_nv_rthz, 4) if self.spot_onoise_nv_rthz is not None else None,
            "n_points": self.n_points,
        }

    def to_spec_measurements(self) -> dict[str, float | None]:
        return {
            "inoise_uv_rms": self.integrated_inoise_uv_rms,
            "onoise_uv_rms": self.integrated_onoise_uv_rms,
            "spot_inoise_nv_rthz": self.spot_inoise_nv_rthz,
            "spot_onoise_nv_rthz": self.spot_onoise_nv_rthz,
        }


def _integrate_noise_spectrum(freqs: Sequence[float], spec_v_rthz: Sequence[float]) -> float:
    """Integrate linear noise voltage density (V/sqrt(Hz)) via trapezoidal rule -> V_rms."""
    acc = 0.0
    for i in range(len(freqs) - 1):
        df = freqs[i + 1] - freqs[i]
        if df <= 0:
            continue
        p0 = spec_v_rthz[i] ** 2
        p1 = spec_v_rthz[i + 1] ** 2
        acc += 0.5 * (p0 + p1) * df
    return math.sqrt(max(acc, 0.0))


def _interp_at_freq(freqs: Sequence[float], vals: Sequence[float], target_f: float) -> float:
    if target_f <= freqs[0]:
        return vals[0]
    if target_f >= freqs[-1]:
        return vals[-1]
    for i in range(len(freqs) - 1):
        if freqs[i] <= target_f <= freqs[i + 1]:
            if freqs[i] > 0 and freqs[i + 1] > 0:
                t = (math.log10(target_f) - math.log10(freqs[i])) / max(
                    math.log10(freqs[i + 1]) - math.log10(freqs[i]), 1e-18
                )
            else:
                t = (target_f - freqs[i]) / max(freqs[i + 1] - freqs[i], 1e-18)
            return vals[i] + t * (vals[i + 1] - vals[i])
    return vals[-1]


def measure_noise(
    raw_or_path: RawFile | str | Path,
    *,
    f_min: float | None = None,
    f_max: float | None = None,
    spot_freq_hz: float | None = None,
) -> NoiseMetrics:
    """Extract integrated RMS noise (uV_rms) and spot noise (nV/rtHz) from a SPICE .noise .raw file."""
    raw = raw_or_path if isinstance(raw_or_path, RawFile) else parse_raw_file(raw_or_path)
    noise_plot = None
    for pl in raw.plots:
        keys = {k.lower() for k in pl.data}
        if "onoise_spectrum" in keys or "inoise_spectrum" in keys:
            noise_plot = pl
            break
    if noise_plot is None:
        raise ValueError("No noise spectral density plot found in .raw file.")

    vmap = {k.lower(): v for k, v in noise_plot.data.items()}
    freqs_all = [float(x.real) for x in vmap["frequency"]]
    in_all = [abs(float(x.real)) for x in vmap["inoise_spectrum"]] if "inoise_spectrum" in vmap else None
    out_all = [abs(float(x.real)) for x in vmap["onoise_spectrum"]] if "onoise_spectrum" in vmap else None

    lo = f_min if f_min is not None else freqs_all[0]
    hi = f_max if f_max is not None else freqs_all[-1]
    idxs = [i for i, f in enumerate(freqs_all) if lo <= f <= hi]
    if len(idxs) < 2:
        raise ValueError(f"Insufficient noise frequency points in [{lo}, {hi}].")

    freqs = [freqs_all[i] for i in idxs]
    f_spot = spot_freq_hz if spot_freq_hz is not None else math.sqrt(max(freqs[0], 1e-6) * max(freqs[-1], 1e-6))

    in_uv: float | None = None
    spot_in_nv: float | None = None
    if in_all is not None:
        in_sub = [in_all[i] for i in idxs]
        in_uv = _integrate_noise_spectrum(freqs, in_sub) * 1e6
        spot_in_nv = _interp_at_freq(freqs, in_sub, f_spot) * 1e9

    out_uv: float | None = None
    spot_out_nv: float | None = None
    if out_all is not None:
        out_sub = [out_all[i] for i in idxs]
        out_uv = _integrate_noise_spectrum(freqs, out_sub) * 1e6
        spot_out_nv = _interp_at_freq(freqs, out_sub, f_spot) * 1e9

    return NoiseMetrics(
        f_min_hz=freqs[0],
        f_max_hz=freqs[-1],
        integrated_inoise_uv_rms=in_uv,
        integrated_onoise_uv_rms=out_uv,
        spot_freq_hz=f_spot,
        spot_inoise_nv_rthz=spot_in_nv,
        spot_onoise_nv_rthz=spot_out_nv,
        n_points=len(freqs),
    )


@dataclass(frozen=True)
class RejectionMetrics:
    """PSRR or CMRR rejection metrics computed from an AC disturbance transfer .raw plot."""

    kind: str  # "psrr" | "cmrr"
    out_node: str
    dc_rejection_db: float
    band_rejection_db: float
    f_band_hz: float
    gain_db: float = 0.0
    n_points: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "out_node": self.out_node,
            "dc_rejection_db": round(self.dc_rejection_db, 4),
            "band_rejection_db": round(self.band_rejection_db, 4),
            "f_band_hz": round(self.f_band_hz, 4),
            "gain_db": round(self.gain_db, 4),
            "n_points": self.n_points,
        }

    def to_spec_measurements(self) -> dict[str, float | None]:
        prefix = "cmrr" if self.kind.lower() == "cmrr" else "psrr"
        return {
            f"{prefix}_dc_db": self.dc_rejection_db,
            f"{prefix}_band_db": self.band_rejection_db,
        }


def measure_psrr_cmrr(
    raw_or_path: RawFile | str | Path,
    out_node: str,
    *,
    in_node: str = "",
    gain_db: float = 0.0,
    f_dc_max_hz: float = 100.0,
    f_band_hz: float = 1e6,
    kind: str = "psrr",
) -> RejectionMetrics:
    """Compute DC and in-band PSRR or CMRR (in dB) from an AC disturbance sweep .raw file."""
    raw = raw_or_path if isinstance(raw_or_path, RawFile) else parse_raw_file(raw_or_path)
    ac_plot = None
    for pl in raw.plots:
        if "ac" in pl.plotname.lower() or "frequency" in {k.lower() for k in pl.data}:
            ac_plot = pl
            break
    if ac_plot is None:
        raise ValueError("No AC plot found in .raw file for PSRR/CMRR extraction.")

    freqs = [float(x.real) for x in _find_var_series(ac_plot.data, "frequency")]
    vout = _find_var_series(ac_plot.data, out_node)
    vin = _find_var_series(ac_plot.data, in_node) if in_node else None

    rej_vals: list[tuple[float, float]] = []
    for i, f in enumerate(freqs):
        mag = abs(complex(vout[i]))
        if vin is not None:
            ref = abs(complex(vin[i]))
            mag = mag / ref if ref > 1e-30 else mag
        dist_db = 20.0 * math.log10(max(mag, 1e-30))
        rej_db = gain_db - dist_db
        rej_vals.append((f, rej_db))

    if not rej_vals:
        raise ValueError("AC plot contains no frequency points.")

    dc_candidates = [r for f, r in rej_vals if f <= f_dc_max_hz]
    dc_rej = dc_candidates[0] if dc_candidates else rej_vals[0][1]
    band_candidates = [r for f, r in rej_vals if f <= f_band_hz]
    band_rej = min(band_candidates) if band_candidates else min(r for _, r in rej_vals)

    return RejectionMetrics(
        kind="cmrr" if kind.strip().lower() == "cmrr" else "psrr",
        out_node=out_node,
        dc_rejection_db=dc_rej,
        band_rejection_db=band_rej,
        f_band_hz=f_band_hz,
        gain_db=gain_db,
        n_points=len(rej_vals),
    )


def compute_mc_offset_stats(offsets_mv: Sequence[float]) -> dict[str, float]:
    """Compute Monte Carlo input/output DC offset statistics (mean, 1-sigma, 3-sigma worst-case)."""
    vals = [float(x) for x in offsets_mv if math.isfinite(float(x))]
    if not vals:
        raise ValueError("No finite offset samples provided.")
    n = len(vals)
    mean = sum(vals) / n
    var = sum((x - mean) ** 2 for x in vals) / max(1, n - 1) if n > 1 else 0.0
    std = math.sqrt(var)
    sigma3 = abs(mean) + 3.0 * std
    max_abs = max(abs(x) for x in vals)
    return {
        "n": float(n),
        "mean_mv": round(mean, 6),
        "std_mv": round(std, 6),
        "sigma3_mv": round(sigma3, 6),
        "max_abs_mv": round(max_abs, 6),
        "vos_mean_mv": round(mean, 6),
        "vos_sigma_mv": round(std, 6),
        "vos_3sigma_mv": round(sigma3, 6),
    }
