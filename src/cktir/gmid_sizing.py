"""gm/Id MOSFET sizing recommendations and DC-OP SOA auditing."""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .fmt import normalize_eng_number
from .gmid import TECH_PRESETS, GmidLut
from .model import Module


@dataclass(frozen=True)
class SizingRecommendation:
    """Output of a gm/Id-guided MOSFET sizing calculation."""

    pdk: str
    kind: str
    gm_over_id: float
    id_a: float
    l_m: float
    jd_a_per_m: float
    w_m: float
    w_formatted: str
    l_formatted: str
    recommended_nf: int
    gm_s: float
    vov_est_v: float
    source: str = "empirical_fallback"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pdk": self.pdk,
            "kind": self.kind,
            "gm_over_id": self.gm_over_id,
            "id_a": self.id_a,
            "l_m": self.l_m,
            "jd_a_per_m": round(self.jd_a_per_m, 4),
            "w_m": self.w_m,
            "w_formatted": self.w_formatted,
            "l_formatted": self.l_formatted,
            "recommended_nf": self.recommended_nf,
            "gm_s": self.gm_s,
            "vov_est_v": round(self.vov_est_v, 4),
            "source": self.source,
        }


def _interp_log_jd(lut: tuple[tuple[float, float], ...], gm_id: float) -> float:
    """Log-linear interpolate J_D(gm/Id) from sorted LUT."""
    if gm_id <= lut[0][0]:
        return lut[0][1]
    if gm_id >= lut[-1][0]:
        return lut[-1][1]
    for (x0, y0), (x1, y1) in zip(lut, lut[1:], strict=False):
        if x0 <= gm_id <= x1:
            t = (gm_id - x0) / (x1 - x0)
            return math.exp(math.log(y0) * (1.0 - t) + math.log(y1) * t)
    return lut[-1][1]


def _interp_2d_lut(lut: GmidLut, kind: str, l_m: float, gm_id: float) -> float | None:
    tables = lut.nmos_tables if kind == "nmos" else lut.pmos_tables
    valid = sorted((float(k), v) for k, v in tables.items() if v)
    if not valid:
        return None
    if l_m <= valid[0][0]:
        return _interp_log_jd(valid[0][1], gm_id)
    if l_m >= valid[-1][0]:
        return _interp_log_jd(valid[-1][1], gm_id)
    for (l0, t0), (l1, t1) in zip(valid, valid[1:], strict=False):
        if l0 <= l_m <= l1:
            alpha = (l_m - l0) / (l1 - l0)
            jd0 = _interp_log_jd(t0, gm_id)
            jd1 = _interp_log_jd(t1, gm_id)
            return math.exp(math.log(jd0) * (1.0 - alpha) + math.log(jd1) * alpha)
    return _interp_log_jd(valid[-1][1], gm_id)


def size_mosfet_gmid(
    *,
    kind: str,
    gm_over_id: float,
    id_a: float,
    l_m: float,
    pdk: str = "sky130",
    max_finger_w: float = 10e-6,
    lut: GmidLut | None = None,
) -> SizingRecommendation:
    """Size a MOSFET width and finger count using a characterized PDK LUT or empirical fallback."""
    k = kind.strip().lower()
    if k not in ("nmos", "pmos"):
        raise ValueError(f"gm/Id sizing requires 'nmos' or 'pmos', got '{kind}'.")
    if gm_over_id <= 0 or id_a <= 0 or l_m <= 0:
        raise ValueError("gm_over_id, id_a, and l_m must all be positive.")

    jd: float | None = None
    source = "empirical_fallback"
    pdk_name = pdk.strip().lower()

    if lut is not None:
        jd = _interp_2d_lut(lut, k, l_m, gm_over_id)
        if jd is not None and jd > 0:
            source = lut.source
            pdk_name = lut.pdk

    if jd is None:
        preset = TECH_PRESETS.get(pdk_name)
        if preset is None:
            raise KeyError(f"Unknown PDK preset '{pdk}'. Available: {sorted(TECH_PRESETS)}")
        lut_pts = preset.nmos_lut if k == "nmos" else preset.pmos_lut
        jd_ref = _interp_log_jd(lut_pts, gm_over_id)
        jd = jd_ref * (preset.l_ref / l_m)
        pdk_name = preset.name

    w_m = id_a / jd
    nf = max(1, math.ceil(w_m / max_finger_w))
    gm_s = gm_over_id * id_a
    vov_est = 2.0 / gm_over_id

    return SizingRecommendation(
        pdk=pdk_name,
        kind=k,
        gm_over_id=gm_over_id,
        id_a=id_a,
        l_m=l_m,
        jd_a_per_m=jd,
        w_m=w_m,
        w_formatted=normalize_eng_number(f"{w_m:.6g}"),
        l_formatted=normalize_eng_number(f"{l_m:.6g}"),
        recommended_nf=nf,
        gm_s=gm_s,
        vov_est_v=vov_est,
        source=source,
    )


@dataclass(frozen=True)
class MosfetAuditRow:
    """Post-simulation SOA and saturation-margin audit result for a single MOSFET."""

    ref: str
    kind: str
    vgs_abs: float
    vds_abs: float
    vgd_abs: float
    vov_est: float
    sat_margin: float
    region: str  # "cutoff" | "triode" | "saturation"
    issues: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "kind": self.kind,
            "vgs_abs": round(self.vgs_abs, 4),
            "vds_abs": round(self.vds_abs, 4),
            "vgd_abs": round(self.vgd_abs, 4),
            "vov_est": round(self.vov_est, 4),
            "sat_margin": round(self.sat_margin, 4),
            "region": self.region,
            "issues": list(self.issues),
        }


@dataclass
class SoaAuditReport:
    """Complete module-level SOA & saturation margin audit report."""

    module: str
    pdk: str
    vdd_max: float
    min_sat_margin: float
    rows: list[MosfetAuditRow] = field(default_factory=list)
    missing_nodes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(r.issues for r in self.rows)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "module": self.module,
            "pdk": self.pdk,
            "vdd_max": self.vdd_max,
            "min_sat_margin": self.min_sat_margin,
            "rows": [r.to_dict() for r in self.rows],
            "missing_nodes": self.missing_nodes,
        }


def audit_dc_op_soa(
    module: Module,
    dc_op_nodes: Mapping[str, float],
    *,
    pdk: str = "sky130",
    min_sat_margin: float = 0.05,
    instance_prefix: str = "",
) -> SoaAuditReport:
    """Audit MOSFET terminal voltages against SOA limits and saturation margin (|Vds| - Vov)."""
    preset = TECH_PRESETS.get(pdk.strip().lower())
    if preset is None:
        raise KeyError(f"Unknown PDK preset '{pdk}'. Available: {sorted(TECH_PRESETS)}")

    vmap: dict[str, float] = {"0": 0.0, "gnd": 0.0}
    pref = instance_prefix.strip().lower().rstrip(".")
    pref_dot = f"{pref}." if pref else ""
    for k, v in dc_op_nodes.items():
        low_k = k.lower()
        vmap[low_k] = float(v)
        if pref_dot and low_k.startswith(pref_dot):
            vmap[low_k[len(pref_dot) :]] = float(v)

    rows: list[MosfetAuditRow] = []
    missing: set[str] = set()

    for dev in module.devices.values():
        if dev.kind not in ("nmos", "pmos"):
            continue
        d_net, g_net, s_net = dev.pins["D"], dev.pins["G"], dev.pins["S"]
        if any(n.lower() not in vmap for n in (d_net, g_net, s_net)):
            for n in (d_net, g_net, s_net):
                if n.lower() not in vmap:
                    missing.add(n)
            continue

        vd = vmap[d_net.lower()]
        vg = vmap[g_net.lower()]
        vs = vmap[s_net.lower()]
        vgs_abs = abs(vg - vs)
        vds_abs = abs(vd - vs)
        vgd_abs = abs(vg - vd)

        vth = preset.vth_n if dev.kind == "nmos" else preset.vth_p
        vov = max(0.0, vgs_abs - vth)
        margin = vds_abs - vov

        if vgs_abs < vth * 0.8:
            region = "cutoff"
        elif margin < 0.0:
            region = "triode"
        else:
            region = "saturation"

        issues: list[str] = []
        max_v = max(vgs_abs, vds_abs, vgd_abs)
        if max_v > preset.vdd_max:
            issues.append(f"SOA_OVER_VOLTAGE: max terminal voltage {max_v:.3f}V > {preset.vdd_max:.2f}V")
        if region == "triode" or (region == "saturation" and margin < min_sat_margin):
            issues.append(f"LOW_SAT_MARGIN: |Vds|-Vov={margin:.3f}V < {min_sat_margin:.2f}V ({region})")

        rows.append(
            MosfetAuditRow(
                ref=dev.ref,
                kind=dev.kind,
                vgs_abs=vgs_abs,
                vds_abs=vds_abs,
                vgd_abs=vgd_abs,
                vov_est=vov,
                sat_margin=margin,
                region=region,
                issues=tuple(issues),
            )
        )

    return SoaAuditReport(
        module=module.name,
        pdk=preset.name,
        vdd_max=preset.vdd_max,
        min_sat_margin=min_sat_margin,
        rows=rows,
        missing_nodes=sorted(missing),
    )
