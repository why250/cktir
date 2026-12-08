"""Physics-guided gm/Id MOSFET sizing helper and post-simulation SOA/margin auditor."""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .fmt import normalize_eng_number
from .model import Module


@dataclass(frozen=True)
class TechSizingPreset:
    """Reference open-PDK technology parameters and gm/Id -> J_D (A/m) LUT."""

    name: str
    vdd_max: float
    vth_n: float
    vth_p: float
    # Sorted list of (gm_over_id [1/V], id_per_w_at_lref [A/m]) pairs at l_ref
    l_ref: float
    nmos_lut: tuple[tuple[float, float], ...]
    pmos_lut: tuple[tuple[float, float], ...]


TECH_PRESETS: dict[str, TechSizingPreset] = {
    "sky130": TechSizingPreset(
        name="sky130",
        vdd_max=1.95,
        vth_n=0.45,
        vth_p=0.48,
        l_ref=180e-9,
        # Representative 1.8V SKY130 current density J_D = I_D / W (A/m) vs gm/Id (1/V) at L=180nm
        nmos_lut=(
            (6.0, 95.0),
            (8.0, 52.0),
            (10.0, 28.0),
            (12.0, 15.0),
            (15.0, 5.5),
            (18.0, 1.6),
            (20.0, 0.55),
        ),
        pmos_lut=(
            (6.0, 38.0),
            (8.0, 21.0),
            (10.0, 11.5),
            (12.0, 6.2),
            (15.0, 2.3),
            (18.0, 0.7),
            (20.0, 0.25),
        ),
    ),
    "generic180": TechSizingPreset(
        name="generic180",
        vdd_max=1.98,
        vth_n=0.42,
        vth_p=0.45,
        l_ref=180e-9,
        nmos_lut=(
            (6.0, 100.0),
            (8.0, 55.0),
            (10.0, 30.0),
            (12.0, 16.0),
            (15.0, 6.0),
            (18.0, 1.8),
            (20.0, 0.6),
        ),
        pmos_lut=(
            (6.0, 40.0),
            (8.0, 22.0),
            (10.0, 12.0),
            (12.0, 6.5),
            (15.0, 2.4),
            (18.0, 0.75),
            (20.0, 0.28),
        ),
    ),
}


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


def size_mosfet_gmid(
    *,
    kind: str,
    gm_over_id: float,
    id_a: float,
    l_m: float,
    pdk: str = "sky130",
    max_finger_w: float = 10e-6,
) -> SizingRecommendation:
    """Size a MOSFET width and finger count from target gm/Id, drain current, and channel length."""
    k = kind.strip().lower()
    if k not in ("nmos", "pmos"):
        raise ValueError(f"gm/Id sizing requires 'nmos' or 'pmos', got '{kind}'.")
    if gm_over_id <= 0 or id_a <= 0 or l_m <= 0:
        raise ValueError("gm_over_id, id_a, and l_m must all be positive.")

    preset = TECH_PRESETS.get(pdk.strip().lower())
    if preset is None:
        raise KeyError(f"Unknown PDK preset '{pdk}'. Available: {sorted(TECH_PRESETS)}")

    lut = preset.nmos_lut if k == "nmos" else preset.pmos_lut
    jd_ref = _interp_log_jd(lut, gm_over_id)
    # First-order channel-length scaling: J_D scales approximately inversely with L
    jd = jd_ref * (preset.l_ref / l_m)
    w_m = id_a / jd
    nf = max(1, math.ceil(w_m / max_finger_w))
    gm_s = gm_over_id * id_a
    vov_est = 2.0 / gm_over_id

    return SizingRecommendation(
        pdk=preset.name,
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

    # Case-insensitive node lookup with optional hierarchical subcircuit prefix stripping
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
