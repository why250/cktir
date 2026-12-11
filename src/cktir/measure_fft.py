"""Pure-stdlib Radix-2 FFT and dynamic ADC performance metrics (ENOB/SNDR/SFDR/SNR/THD)."""
from __future__ import annotations

import cmath
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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
    from .measure import _find_var_series, parse_raw_file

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


