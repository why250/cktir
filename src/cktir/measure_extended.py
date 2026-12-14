"""Extended analog metrics: transient step/pulse, noise, PSRR/CMRR, and MC offset."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .measure import _find_var_series
from .raw_parser import RawFile, parse_raw_file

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
            "out_node": self.out_node, "v_init": round(self.v_init, 6), "v_final": round(self.v_final, 6),
            "slew_rate_v_us": round(self.slew_rate_v_us, 4) if self.slew_rate_v_us is not None else None,
            "slew_rate_pos_v_us": round(self.slew_rate_pos_v_us, 4) if self.slew_rate_pos_v_us is not None else None,
            "slew_rate_neg_v_us": round(self.slew_rate_neg_v_us, 4) if self.slew_rate_neg_v_us is not None else None,
            "settling_time_ns": round(self.settling_time_ns, 4) if self.settling_time_ns is not None else None,
            "overshoot_pct": round(self.overshoot_pct, 4) if self.overshoot_pct is not None else None,
            "settle_tol": self.settle_tol, "step_time_s": self.step_time_s, "n_samples": self.n_samples,
        }

    def to_spec_measurements(self) -> dict[str, float | None]:
        t_settle_s = (self.settling_time_ns * 1e-9) if self.settling_time_ns is not None else None
        return {
            "slew_rate_v_us": self.slew_rate_v_us, "slew_rate_pos_v_us": self.slew_rate_pos_v_us,
            "slew_rate_neg_v_us": self.slew_rate_neg_v_us, "settling_time_ns": self.settling_time_ns,
            "settling_time_s": t_settle_s, "t_settle_s": t_settle_s, "overshoot_pct": self.overshoot_pct,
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
    raw_or_path: RawFile | str | Path, out_node: str, *, v_init: float | None = None, v_final: float | None = None,
    settle_tol: float = 0.01, step_time: float = 0.0, end_time: float | None = None,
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

    # Slice within [step_time, end_time]
    start_idx = 0
    for i, t in enumerate(t_series):
        if t >= step_time:
            start_idx = i
            break
    end_idx = len(t_series)
    if end_time is not None:
        for i in range(start_idx, len(t_series)):
            if t_series[i] > end_time:
                end_idx = i
                break
    ts = t_series[start_idx:end_idx]
    vs = v_series[start_idx:end_idx]
    if len(ts) < 2:
        raise ValueError("Transient window contains fewer than 2 samples.")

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
        out_node=out_node, v_init=v0, v_final=vf, slew_rate_v_us=sr_mag, slew_rate_pos_v_us=sr_pos,
        slew_rate_neg_v_us=sr_neg, settling_time_ns=settle_ns, overshoot_pct=overshoot, settle_tol=settle_tol,
        step_time_s=step_time, n_samples=len(ts),
    )



def measure_transient_pulse(
    raw_or_path: RawFile | str | Path, out_node: str, *, vdd_v: float, td: float, tr: float, pw: float,
    min_swing_ratio: float = 0.8, settle_tol: float = 0.01,
) -> dict[str, Any]:
    """Measure pulse-driven transient output swing, both transitions, and edge settling."""
    raw = raw_or_path if isinstance(raw_or_path, RawFile) else parse_raw_file(raw_or_path)
    tran_plot = next(
        (pl for pl in raw.plots if "transient" in pl.plotname.lower() or "time" in {k.lower() for k in pl.data}),
        None,
    )
    if tran_plot is None:
        raise ValueError("No transient plot found in .raw file.")
    vs_all = [float(x.real) for x in _find_var_series(tran_plot.data, out_node)]
    v_min, v_max = min(vs_all), max(vs_all)
    swing_v = v_max - v_min
    swing_ratio = (swing_v / vdd_v) if vdd_v > 0 else 0.0
    if vdd_v > 0 and v_min < 0.2 * vdd_v and v_max > 0.8 * vdd_v:
        v_lo, v_hi = 0.2 * vdd_v, 0.8 * vdd_v
    else:
        v_lo, v_hi = v_min + 0.2 * swing_v, v_min + 0.8 * swing_v
    rising_edges = falling_edges = 0
    state = 0
    if swing_v > 1e-6:
        for v in vs_all:
            if v >= v_hi:
                if state == -1:
                    rising_edges += 1
                state = 1
            elif v <= v_lo:
                if state == 1:
                    falling_edges += 1
                state = -1
    has_both_edges = rising_edges > 0 and falling_edges > 0
    swing_ok = swing_ratio >= min_swing_ratio
    edge2_t = td + tr + pw
    e1 = measure_transient_step(raw, out_node, step_time=td, end_time=edge2_t, settle_tol=settle_tol)
    e2 = measure_transient_step(raw, out_node, step_time=edge2_t, settle_tol=settle_tol)
    valid_edges = has_both_edges and swing_ok and e1.settling_time_ns is not None and e2.settling_time_ns is not None
    t_settle_s = (max(e1.settling_time_ns, e2.settling_time_ns) * 1e-9) if valid_edges else None
    srs = [s for s in (e1.slew_rate_v_us, e2.slew_rate_v_us) if s is not None]
    sr_min = min(srs) if (valid_edges and srs) else None
    ovs = [o for o in (e1.overshoot_pct, e2.overshoot_pct) if o is not None]
    return {
        "v_min_v": round(v_min, 6), "v_max_v": round(v_max, 6), "swing_v": round(swing_v, 6),
        "swing_ratio": round(swing_ratio, 4), "swing_ok": swing_ok,
        "rising_edges": rising_edges, "falling_edges": falling_edges, "has_both_edges": has_both_edges,
        "settling_time_s": t_settle_s, "t_settle_s": t_settle_s,
        "slew_rate_v_us": sr_min,
        "slew_rate_pos_v_us": e1.slew_rate_pos_v_us or e2.slew_rate_pos_v_us,
        "slew_rate_neg_v_us": e1.slew_rate_neg_v_us or e2.slew_rate_neg_v_us,
        "overshoot_pct": max(ovs) if (valid_edges and ovs) else None,
    }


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
            "inoise_uv_rms": self.integrated_inoise_uv_rms, "onoise_uv_rms": self.integrated_onoise_uv_rms,
            "spot_inoise_nv_rthz": self.spot_inoise_nv_rthz, "spot_onoise_nv_rthz": self.spot_onoise_nv_rthz,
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
    raw_or_path: RawFile | str | Path, *, f_min: float | None = None, f_max: float | None = None,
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
        f_min_hz=freqs[0], f_max_hz=freqs[-1], integrated_inoise_uv_rms=in_uv, integrated_onoise_uv_rms=out_uv,
        spot_freq_hz=f_spot, spot_inoise_nv_rthz=spot_in_nv, spot_onoise_nv_rthz=spot_out_nv, n_points=len(freqs),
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
            "kind": self.kind, "out_node": self.out_node, "dc_rejection_db": round(self.dc_rejection_db, 4),
            "band_rejection_db": round(self.band_rejection_db, 4), "f_band_hz": round(self.f_band_hz, 4),
            "gain_db": round(self.gain_db, 4), "n_points": self.n_points,
        }

    def to_spec_measurements(self) -> dict[str, float | None]:
        prefix = "cmrr" if self.kind.lower() == "cmrr" else "psrr"
        return {f"{prefix}_dc_db": self.dc_rejection_db, f"{prefix}_band_db": self.band_rejection_db}


def measure_psrr_cmrr(
    raw_or_path: RawFile | str | Path, out_node: str, *, in_node: str = "", gain_db: float = 0.0,
    f_dc_max_hz: float = 100.0, f_band_hz: float = 1e6, kind: str = "psrr",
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
        kind="cmrr" if kind.strip().lower() == "cmrr" else "psrr", out_node=out_node, dc_rejection_db=dc_rej,
        band_rejection_db=band_rej, f_band_hz=f_band_hz, gain_db=gain_db, n_points=len(rej_vals),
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
        "n": float(n), "mean_mv": round(mean, 6), "std_mv": round(std, 6), "sigma3_mv": round(sigma3, 6),
        "max_abs_mv": round(max_abs, 6), "vos_mean_mv": round(mean, 6), "vos_sigma_mv": round(std, 6),
        "vos_3sigma_mv": round(sigma3, 6),
    }

