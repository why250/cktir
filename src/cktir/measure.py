"""Analog performance metric extractor and 4-state declarative @spec verifier."""
from __future__ import annotations

import cmath
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .raw_parser import RawFile, extract_dc_op, parse_raw_file

if TYPE_CHECKING:
    from .model import Module

_SPICE_SCALE: dict[str, float] = {
    "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9, "t": 1e12,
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
            "out_node": self.out_node, "in_node": self.in_node, "dc_gain_db": round(self.dc_gain_db, 4),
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
            "name": self.name, "judgment": self.judgment, "reason": self.reason, "value": self.value,
            "unit": self.unit, "condition": self.condition,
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


_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "t_settle_s": ("settling_time_s",),
    "settling_time_s": ("t_settle_s",),
}


def _canonical_specs(specs: Sequence[Mapping[str, Any]]) -> list[tuple[str, str, str]]:
    return [
        (
            str(s.get("name") or "").strip().lower(),
            " ".join(str(s.get("condition") or "").strip().split()),
            str(s.get("unit") or "").strip(),
        )
        for s in specs
    ]


def resolve_specs(module: Module, explicit: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Resolve specs with precedence: explicit > module.specs / sim.specs (rejecting conflicts)."""
    if explicit is not None:
        return [dict(s) for s in explicit]
    top_specs = [dict(s) for s in (getattr(module, "specs", None) or ()) if isinstance(s, Mapping)]
    sim_obj = getattr(module, "sim", None)
    raw_sim_specs = sim_obj.get("specs") if isinstance(sim_obj, Mapping) else None
    sim_specs = [dict(s) for s in (raw_sim_specs or ()) if isinstance(s, Mapping)]
    if top_specs and sim_specs:
        if _canonical_specs(top_specs) != _canonical_specs(sim_specs):
            raise ValueError(
                f"Conflicting spec declarations in module '{module.name}': "
                "top-level 'specs' and 'sim.specs' disagree."
            )
        return top_specs
    return top_specs or sim_specs


def evaluate_specs(
    specs: Sequence[Mapping[str, Any]], measurements: Mapping[str, float | None], *, run_complete: bool = True,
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
                    name="<unnamed>", judgment="not-evaluated", reason="invalid-spec", unit=unit, condition=cond,
                    detail="Spec entry is missing a 'name'.",
                )
            )
            continue

        if key in seen_names:
            verdicts.append(
                SpecVerdict(
                    name=name, judgment="not-evaluated", reason="duplicate-spec", unit=unit, condition=cond,
                    detail=f"Duplicate spec declaration for '{name}'.",
                )
            )
            continue
        seen_names.add(key)

        if not run_complete:
            verdicts.append(
                SpecVerdict(
                    name=name, judgment="not-evaluated", reason="run-incomplete", unit=unit, condition=cond,
                    detail="Simulation run did not complete; no spec can pass.",
                )
            )
            continue

        raw_val = norm_meas.get(key)
        if raw_val is None:
            for alias in _METRIC_ALIASES.get(key, ()):
                if norm_meas.get(alias) is not None:
                    raw_val = norm_meas[alias]
                    break
        if raw_val is None or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
            verdicts.append(
                SpecVerdict(
                    name=name, judgment="not-evaluated", reason="measurement-missing", unit=unit, condition=cond,
                    detail=f"Measurement '{name}' is missing or non-finite.",
                )
            )
            continue

        val = float(raw_val)
        if not cond:
            verdicts.append(
                SpecVerdict(name=name, judgment="unconstrained", reason="no-condition", value=val, unit=unit)
            )
            continue

        passed, err = _evaluate_condition(cond, val)
        if passed is None:
            verdicts.append(
                SpecVerdict(
                    name=name, judgment="not-evaluated", reason="invalid-spec", value=val, unit=unit, condition=cond,
                    detail=err,
                )
            )
        elif passed:
            verdicts.append(
                SpecVerdict(name=name, judgment="pass", reason="satisfied", value=val, unit=unit, condition=cond)
            )
        else:
            verdicts.append(
                SpecVerdict(name=name, judgment="failed", reason="outside-spec", value=val, unit=unit, condition=cond)
            )

    counts = {
        "pass": sum(1 for v in verdicts if v.judgment == "pass"),
        "failed": sum(1 for v in verdicts if v.judgment == "failed"),
        "not-evaluated": sum(1 for v in verdicts if v.judgment == "not-evaluated"),
        "unconstrained": sum(1 for v in verdicts if v.judgment == "unconstrained"),
    }
    return {
        "$schema": "cktir/specs/v0.1", "source_sha256": source_sha256, "run_complete": run_complete,
        "all_passed": counts["failed"] == 0 and counts["not-evaluated"] == 0 and counts["pass"] > 0, "counts": counts,
        "verdicts": [v.to_dict() for v in verdicts],
    }


def _find_var_series(data: dict[str, list[Any]], node: str) -> list[Any]:
    target = node.strip().lower()
    candidates = (target, f"v({target})")
    for k, vals in data.items():
        if k.lower() in candidates:
            return vals
    raise KeyError(f"Node '{node}' not found in .raw plot. Available: {sorted(data.keys())}")


def _as_real_series(vals: Sequence[Any], label: str) -> list[float]:
    out: list[float] = []
    for v in vals:
        if isinstance(v, complex):
            if abs(v.imag) > 1e-15 or not math.isfinite(v.real):
                raise ValueError(f"Transient series '{label}' contains non-real or non-finite values.")
            f = float(v.real)
        else:
            f = float(v)
            if not math.isfinite(f):
                raise ValueError(f"Transient series '{label}' contains non-finite values.")
        out.append(f)
    return out


def read_transient_series(raw: RawFile, signals: Sequence[str]) -> tuple[list[float], dict[str, list[float]]]:
    """Select the single transient plot from ``raw`` and return strictly increasing time plus real signal series."""
    tran_plots = [p for p in raw.plots if "transient" in p.plotname.lower()]
    if not tran_plots:
        raise ValueError("No transient plot found in .raw file.")
    if len(tran_plots) > 1:
        raise ValueError(f"Ambiguous .raw file with {len(tran_plots)} transient plots.")
    plot = raw.find_plot("transient")
    assert plot is not None
    t = _as_real_series(_find_var_series(plot.data, "time"), "time")
    if len(t) < 2 or any(t[i] <= t[i - 1] for i in range(1, len(t))):
        raise ValueError("Transient time axis must have >=2 strictly increasing finite samples.")
    series: dict[str, list[float]] = {}
    for sig in signals:
        vals = _as_real_series(_find_var_series(plot.data, sig), sig)
        if len(vals) != len(t):
            raise ValueError(f"Signal '{sig}' length {len(vals)} does not match time length {len(t)}.")
        series[sig] = vals
    return t, series


def _log_interp_x(f0: float, y0: float, f1: float, y1: float, target_y: float) -> float:
    """Interpolate frequency on a log-frequency axis between (f0, y0) and (f1, y1)."""
    if f0 <= 0 or f1 <= 0 or y1 == y0:
        return f0
    t = (target_y - y0) / (y1 - y0)
    return math.exp(math.log(f0) * (1.0 - t) + math.log(f1) * t)


def measure_ac_response(raw_file: RawFile, out_node: str, *, in_node: str = "") -> AcMetrics:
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
        out_node=out_node, in_node=in_node, dc_gain_db=dc_gain_db, bw_3db_hz=bw_3db, ugbw_hz=ugbw,
        phase_margin_deg=pm_deg, num_points=len(freqs),
    )


def measure_dc_power(raw_file: RawFile, *, supply_source: str = "v_dd", supply_node: str = "vdd") -> float | None:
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
    raw_path: str | Path, *, out_node: str, in_node: str = "", supply_source: str = "v_dd", supply_node: str = "vdd",
) -> dict[str, Any]:
    """Extract combined AC & DC power metrics from a SPICE .raw file."""
    rf = parse_raw_file(raw_path)
    ac = measure_ac_response(rf, out_node, in_node=in_node)
    p_dc = measure_dc_power(rf, supply_source=supply_source, supply_node=supply_node)
    return {
        "$schema": "cktir/metrics/v0.1", "raw_file": str(raw_path), "ac": ac.to_dict(),
        "dc_power_w": round(p_dc, 9) if p_dc is not None else None,
    }


def write_metrics_report(
    raw_path: str | Path, out_json_path: str | Path, *, out_node: str, in_node: str = "", supply_source: str = "v_dd",
    supply_node: str = "vdd",
) -> dict[str, Any]:
    """Measure a .raw file and write a non-invasive .metrics.json report."""
    report = measure_raw_file(
        raw_path, out_node=out_node, in_node=in_node, supply_source=supply_source, supply_node=supply_node,
    )
    target = Path(out_json_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


_RING2_FORWARD: dict[str, str] = {
    "NoiseMetrics": "cktir.measure_extended",
    "RejectionMetrics": "cktir.measure_extended",
    "TransientStepMetrics": "cktir.measure_extended",
    "_integrate_noise_spectrum": "cktir.measure_extended",
    "_interp_at_freq": "cktir.measure_extended",
    "_interp_crossing_time": "cktir.measure_extended",
    "compute_mc_offset_stats": "cktir.measure_extended",
    "measure_noise": "cktir.measure_extended",
    "measure_psrr_cmrr": "cktir.measure_extended",
    "measure_transient_pulse": "cktir.measure_extended",
    "measure_transient_step": "cktir.measure_extended",
    "AdcDynamicMetrics": "cktir.measure_fft",
    "compute_adc_fft_metrics": "cktir.measure_fft",
    "measure_transient_adc": "cktir.measure_fft",
    "radix2_fft": "cktir.measure_fft",
    "sample_at_clock_edges": "cktir.measure_fft",
    "EyeMetrics": "cktir.measure_serdes",
    "PllLockMetrics": "cktir.measure_serdes",
    "ToneMetrics": "cktir.measure_serdes",
    "extract_rising_edges": "cktir.measure_serdes",
    "measure_nrz_eye": "cktir.measure_serdes",
    "measure_pll_lock": "cktir.measure_serdes",
    "measure_tone_nonuniform": "cktir.measure_serdes",
    "prbs7": "cktir.measure_serdes",
}


def __getattr__(name: str) -> Any:
    mod_name = _RING2_FORWARD.get(name)
    if mod_name is not None:
        import importlib

        val = getattr(importlib.import_module(mod_name), name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_RING2_FORWARD))
