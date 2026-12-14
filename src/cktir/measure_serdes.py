"""Zero-dependency pure-Python SerDes eye, PLL lock screen, and non-uniform tone metrics.

Ported from the MIT-licensed ``serdes_flow`` reference algorithms (``eye.py``,
``pll_lock.py``, ``spectral.py``) using Python's standard library only.
"""
from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EyeMetrics:
    """Signed NRZ eye-opening metrics extracted against a known bit sequence."""

    eye_height: float
    eye_width_ui: float
    best_phase_ui: float
    latency_s: float
    n_bits: int
    passed_mask: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "eye_height": round(self.eye_height, 6), "eye_width_ui": round(self.eye_width_ui, 4),
            "best_phase_ui": round(self.best_phase_ui, 4), "latency_s": round(self.latency_s, 15),
            "n_bits": self.n_bits, "passed_mask": self.passed_mask,
        }


@dataclass(frozen=True)
class PllLockMetrics:
    """Windowed unwrapped phase-error PLL lock screen metrics."""

    locked: bool
    assessed: bool
    status: str
    hold_s: float
    hold_start_s: float | None
    max_freq_err_ppm: float
    max_phase_span_s: float
    windows_tested: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "locked": self.locked, "assessed": self.assessed, "status": self.status,
            "hold_s": round(self.hold_s, 15),
            "hold_start_s": round(self.hold_start_s, 15) if self.hold_start_s is not None else None,
            "max_freq_err_ppm": round(self.max_freq_err_ppm, 3),
            "max_phase_span_s": round(self.max_phase_span_s, 15), "windows_tested": self.windows_tested,
        }


@dataclass(frozen=True)
class ToneMetrics:
    """Single-tone phasor extracted on an adaptive (non-uniform) transient grid."""

    freq_hz: float
    amplitude: float
    phase_rad: float
    dc_offset: float
    trend: float
    residual_rms: float
    window_cycles: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "freq_hz": self.freq_hz, "amplitude": round(self.amplitude, 6),
            "phase_rad": round(self.phase_rad, 6), "dc_offset": round(self.dc_offset, 6),
            "trend": round(self.trend, 6), "residual_rms": round(self.residual_rms, 6),
            "window_cycles": round(self.window_cycles, 4),
        }


def prbs7(n: int, seed: int = 0x7F) -> list[int]:
    """Generate an ``n``-bit PRBS-7 sequence (``x^7 + x^6 + 1``, period 127)."""
    s, out = seed & 0x7F, []
    for _ in range(n):
        b = ((s >> 6) ^ (s >> 5)) & 1
        s = ((s << 1) | b) & 0x7F
        out.append(b)
    return out


def extract_rising_edges(t: Sequence[float], y: Sequence[float], threshold: float = 0.9) -> list[float]:
    """Return linearly interpolated rising-edge crossing times across ``threshold``."""
    edges: list[float] = []
    for i in range(1, min(len(t), len(y))):
        y0, y1 = float(y[i - 1]), float(y[i])
        if y0 < threshold <= y1 and y1 > y0:
            frac = (threshold - y0) / (y1 - y0)
            edges.append(float(t[i - 1]) + frac * (float(t[i]) - float(t[i - 1])))
    return edges


def _interp_sorted(t: Sequence[float], y: Sequence[float], times: Sequence[float]) -> list[float]:
    """O(N + M) piecewise-linear interpolation on ascending ``t`` and ``times``."""
    n = len(t)
    if n == 0:
        return []
    out: list[float] = []
    j = 0
    t0, tn = float(t[0]), float(t[-1])
    y0, yn = float(y[0]), float(y[-1])
    for x in times:
        if x <= t0:
            out.append(y0)
        elif x >= tn:
            out.append(yn)
        else:
            while j + 1 < n - 1 and float(t[j + 1]) < x:
                j += 1
            ta, tb = float(t[j]), float(t[j + 1])
            ya, yb = float(y[j]), float(y[j + 1])
            out.append(ya if tb == ta else ya + (yb - ya) * ((x - ta) / (tb - ta)))
    return out


def measure_nrz_eye(
    t: Sequence[float], y: Sequence[float], bits: Sequence[int], *, ui: float, t0: float,
    first_bit: int = 0, n_bits: int | None = None, max_latency: float | None = None,
    phases: int = 64, width_threshold: float = 0.0,
) -> EyeMetrics:
    """Compute signed NRZ eye height (min over selected bits of y*sign), width (UI), best phase, and latency."""
    if (
        len(t) < 2 or len(t) != len(y) or phases < 2
        or not (math.isfinite(ui) and ui > 0.0) or not math.isfinite(t0) or not math.isfinite(width_threshold)
    ):
        raise ValueError("Invalid waveform, UI, t0, threshold, or phase count for NRZ eye measurement.")
    t_vals = [float(v) for v in t]
    y_vals = [float(v) for v in y]
    if any(not math.isfinite(v) for v in t_vals) or any(not math.isfinite(v) for v in y_vals):
        raise ValueError("Non-finite waveform sample in NRZ eye measurement.")
    if any(t_vals[i] <= t_vals[i - 1] for i in range(1, len(t_vals))):
        raise ValueError("Waveform time axis must be strictly increasing.")

    nb = (len(bits) - first_bit) if n_bits is None else n_bits
    if first_bit < 0 or nb <= 0 or first_bit + nb > len(bits):
        raise ValueError("Invalid bit range for NRZ eye measurement.")
    max_lat = (16.0 * ui) if max_latency is None else float(max_latency)
    if not math.isfinite(max_lat) or max_lat < 0.0:
        raise ValueError("Invalid max_latency for NRZ eye measurement.")

    sel_bits = bits[first_bit : first_bit + nb]
    if any(isinstance(b, bool) or b not in (0, 1) for b in sel_bits):
        raise ValueError("NRZ eye bits must be binary integers (0 or 1).")
    signs = [1.0 if int(b) == 1 else -1.0 for b in sel_bits]

    t_start, t_end = t_vals[0], t_vals[-1]
    ph = [(idx + 0.5) / phases - 0.5 for idx in range(phases)]
    eps = 1e-12 * max(1.0, abs(t_end - t_start), ui)
    first_off = (first_bit + 0.5 + ph[0]) * ui
    last_off = (first_bit + nb - 0.5 + ph[-1]) * ui

    cands: list[tuple[float, float]] = []
    step = ui / 20.0
    n_steps = max(1, int(math.floor(max_lat / step)) + 1)
    for s_idx in range(n_steps):
        cand_lat = min(s_idx * step, max_lat)
        lo_t, hi_t = t0 + cand_lat + first_off, t0 + cand_lat + last_off
        if hi_t > t_end + eps:
            break
        if lo_t < t_start - eps:
            continue
        tk = [t0 + cand_lat + (first_bit + k + 0.5) * ui for k in range(nb)]
        vals = _interp_sorted(t_vals, y_vals, tk)
        cands.append((cand_lat, sum(v * s for v, s in zip(vals, signs, strict=True))))
    if not cands:
        raise ValueError("Waveform does not cover the requested NRZ eye bit interval.")

    best_corr = max(c for _, c in cands)
    peak_lats = [cl for cl, c in cands if c >= best_corr - 1e-9 * max(1.0, abs(best_corr))]
    lat = (peak_lats[0] + peak_lats[-1]) * 0.5

    margins: list[float] = []
    for p in ph:
        tk = [t0 + lat + (first_bit + k + 0.5 + p) * ui for k in range(nb)]
        if tk[0] < t_start - eps or tk[-1] > t_end + eps:
            raise ValueError("Phase sweep exceeds covered waveform interval.")
        vals = _interp_sorted(t_vals, y_vals, tk)
        margins.append(min(v * s for v, s in zip(vals, signs, strict=True)))

    best_i = max(range(phases), key=lambda idx: margins[idx])
    lo, hi = best_i, best_i
    while lo > 0 and margins[lo - 1] > width_threshold:
        lo -= 1
    while hi < phases - 1 and margins[hi + 1] > width_threshold:
        hi += 1
    height = margins[best_i]
    width_ui = (hi - lo + 1) / phases if height > width_threshold else 0.0
    return EyeMetrics(
        eye_height=height, eye_width_ui=width_ui, best_phase_ui=ph[best_i],
        latency_s=lat + ph[best_i] * ui, n_bits=nb, passed_mask=bool(height > width_threshold and width_ui > 0.0),
    )


def _validate_edges(edges: Sequence[float]) -> list[float]:
    out = [float(x) for x in edges]
    if any(not math.isfinite(x) for x in out):
        raise ValueError("Non-finite edge timestamp in PLL lock screen.")
    for i in range(1, len(out)):
        if out[i] <= out[i - 1]:
            raise ValueError("Edge timestamps must be strictly increasing.")
    return out


def measure_pll_lock(
    ref_edges: Sequence[float], fb_edges: Sequence[float], *, period: float,
    start: float | None = None, stop: float | None = None, window_cycles: int = 32,
    stride_cycles: int = 8, freq_tol_ppm: float = 100.0, phase_span_s: float = 20e-12,
    hold_s: float = 320e-9,
) -> PllLockMetrics:
    """Screen PLL lock via windowed unwrapped phase error and sustained hold duration."""
    ref_all, fb_all = _validate_edges(ref_edges), _validate_edges(fb_edges)
    if not ref_all or period <= 0 or hold_s <= 0 or min(window_cycles, stride_cycles) < 1:
        raise ValueError("Invalid PLL lock screen parameters.")
    t_start = (ref_all[0] - 1e-18) if start is None else float(start)
    t_stop = (max(ref_all[-1], fb_all[-1]) if fb_all else ref_all[-1]) if stop is None else float(stop)
    if not (math.isfinite(t_start) and math.isfinite(t_stop) and t_start < t_stop):
        raise ValueError("PLL lock screen requires start < stop.")

    ref = [x for x in ref_all if t_start < x <= t_stop]
    fb = [x for x in fb_all if (t_start - period) <= x <= t_stop]
    freq_tol = freq_tol_ppm * 1e-6
    if len(ref) <= window_cycles or (ref[-1] - ref[0]) < hold_s * (1.0 - 1e-9):
        return PllLockMetrics(False, False, "insufficient_hold_record", 0.0, None, 0.0, 0.0, 0)
    if (t_stop - ref[-1]) > period * (1.0 + freq_tol):
        return PllLockMetrics(False, True, "missing_reference_tail", 0.0, None, 0.0, 0.0, 0)
    if len(fb) < 2:
        return PllLockMetrics(False, True, "missing_feedback", 0.0, None, 0.0, 0.0, 0)
    if (t_stop - fb[-1]) > period * (1.0 + freq_tol):
        return PllLockMetrics(False, True, "missing_feedback_tail", 0.0, None, 0.0, 0.0, 0)

    fb_idx = [float(i) for i in range(len(fb))]
    counts = _interp_sorted(fb, fb_idx, ref)
    for i, r in enumerate(ref):
        if r < fb[0]:
            counts[i] = (r - fb[0]) / (fb[1] - fb[0])
        elif r > fb[-1]:
            counts[i] = (len(fb) - 1) + (r - fb[-1]) / (fb[-1] - fb[-2])
    phases = [c * period - (r - ref[0]) for c, r in zip(counts, ref, strict=True)]

    pair: list[int] = []
    for r in ref:
        pos = bisect.bisect_left(fb, r)
        ri = min(max(pos, 1), len(fb) - 1)
        pair.append(ri if abs(fb[ri] - r) < abs(fb[ri - 1] - r) else ri - 1)

    windows: list[tuple[float, float, float, bool]] = []
    for first in range(len(ref) - window_cycles - 1, -1, -stride_cycles):
        last = first + window_cycles
        freq_err = (counts[last] - counts[first]) * period / (ref[last] - ref[first]) - 1.0
        seg = phases[first : last + 1]
        span = max(seg) - min(seg)
        missing = sum(1 for k in range(first + 1, last + 1) if pair[k] - pair[k - 1] != 1)
        ok = abs(freq_err) <= freq_tol and span <= phase_span_s and missing == 0
        windows.append((ref[first], abs(freq_err) * 1e6, span, ok))
    windows.reverse()

    hold_start: float | None = None
    for w_start, _fppm, _span, ok in reversed(windows):
        if not ok:
            break
        hold_start = w_start
    dur = (ref[-1] - hold_start) if hold_start is not None else 0.0
    locked = dur >= hold_s * (1.0 - 1e-9)
    max_fppm = max((w[1] for w in windows), default=0.0)
    max_span = max((w[2] for w in windows), default=0.0)
    return PllLockMetrics(locked, True, "locked" if locked else "not_locked", dur, hold_start, max_fppm, max_span, len(windows))


def _solve_4x4(a: list[list[float]], b: list[float]) -> list[float]:
    """Solve a 4x4 linear system via Gaussian elimination with partial pivoting."""
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(4):
        piv = max(range(col, 4), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        diag = m[col][col]
        if abs(diag) < 1e-30:
            raise ValueError("Singular normal matrix in non-uniform tone fit.")
        for r in range(col + 1, 4):
            fac = m[r][col] / diag
            for c in range(col, 5):
                m[r][c] -= fac * m[col][c]
    sol = [0.0] * 4
    for r in range(3, -1, -1):
        sol[r] = (m[r][4] - sum(m[r][c] * sol[c] for c in range(r + 1, 4))) / m[r][r]
    return sol


def measure_tone_nonuniform(
    t: Sequence[float], y: Sequence[float], *, freq_hz: float, start: float, stop: float,
) -> ToneMetrics:
    """Extract complex tone amplitude/phase on a non-uniform transient grid via weighted least squares."""
    if len(t) < 4 or len(t) != len(y) or not math.isfinite(freq_hz) or freq_hz <= 0 or not (float(t[0]) <= start < stop <= float(t[-1])):
        raise ValueError("Invalid or uncovered tone extraction window.")
    x = [float(start)] + [float(v) for v in t if start < float(v) < stop] + [float(stop)]
    vals = _interp_sorted(t, y, x)
    n = len(x)
    dt = [x[i + 1] - x[i] for i in range(n - 1)]
    weights = [dt[0] * 0.5] + [(dt[i - 1] + dt[i]) * 0.5 for i in range(1, n - 1)] + [dt[-1] * 0.5]
    span = stop - start
    two_pi_f = 2.0 * math.pi * freq_hz

    ata = [[0.0] * 4 for _ in range(4)]
    aty = [0.0] * 4
    rows: list[tuple[float, float, float, float]] = []
    for xi, yi, wi in zip(x, vals, weights, strict=True):
        ang = two_pi_f * (xi - start)
        row = (1.0, (xi - start) / span, math.cos(ang), math.sin(ang))
        rows.append(row)
        for r in range(4):
            aty[r] += wi * row[r] * yi
            for c in range(4):
                ata[r][c] += wi * row[r] * row[c]

    c0, c1, c2, c3 = _solve_4x4(ata, aty)
    w_sum = sum(weights)
    err_sq = sum(wi * (yi - (c0 * r[0] + c1 * r[1] + c2 * r[2] + c3 * r[3])) ** 2 for wi, yi, r in zip(weights, vals, rows, strict=True))
    return ToneMetrics(
        freq_hz=freq_hz, amplitude=math.hypot(c2, c3), phase_rad=math.atan2(-c3, c2),
        dc_offset=c0, trend=c1, residual_rms=math.sqrt(err_sq / w_sum), window_cycles=freq_hz * span,
    )
