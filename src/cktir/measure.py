"""Analog performance metric extractor (AC gain, UGBW, phase margin, -3dB BW, DC power) from SPICE .raw files."""
from __future__ import annotations

import cmath
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .raw_parser import RawFile, extract_dc_op, parse_raw_file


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
            # Normalize phase margin relative to DC phase (handles inverting vs non-inverting stages)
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
