"""Physics-guided gm/Id MOSFET sizing, ngspice LUT characterization, and SOA/margin auditing."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .raw_parser import parse_raw_file


@dataclass(frozen=True)
class TechSizingPreset:
    """Reference open-PDK technology parameters and gm/Id -> J_D (A/m) LUT."""

    name: str
    vdd_max: float
    vth_n: float
    vth_p: float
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
    "gf180mcu": TechSizingPreset(
        name="gf180mcu",
        vdd_max=3.63,
        vth_n=0.58,
        vth_p=0.62,
        l_ref=280e-9,
        nmos_lut=(
            (6.0, 95.0),
            (8.0, 52.0),
            (10.0, 27.0),
            (12.0, 14.0),
            (15.0, 5.2),
            (18.0, 1.6),
            (20.0, 0.55),
        ),
        pmos_lut=(
            (6.0, 38.0),
            (8.0, 20.5),
            (10.0, 10.8),
            (12.0, 5.6),
            (15.0, 2.1),
            (18.0, 0.65),
            (20.0, 0.22),
        ),
    ),
    "ihp_sg13g2": TechSizingPreset(
        name="ihp_sg13g2",
        vdd_max=1.65,
        vth_n=0.38,
        vth_p=0.40,
        l_ref=130e-9,
        nmos_lut=(
            (6.0, 125.0),
            (8.0, 68.0),
            (10.0, 36.0),
            (12.0, 19.0),
            (15.0, 7.0),
            (18.0, 2.1),
            (20.0, 0.72),
        ),
        pmos_lut=(
            (6.0, 50.0),
            (8.0, 27.0),
            (10.0, 14.5),
            (12.0, 7.8),
            (15.0, 2.9),
            (18.0, 0.9),
            (20.0, 0.32),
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

_DEFAULT_BSIM4_MODELS: dict[str, str] = {
    "sky130": (
        ".model nmos_char nmos level=14 version=4.8.1 vth0=0.45 u0=350 tox=4.1e-9\n"
        ".model pmos_char pmos level=14 version=4.8.1 vth0=-0.48 u0=140 tox=4.1e-9\n"
    ),
    "gf180mcu": (
        ".model nmos_char nmos level=14 version=4.8.1 vth0=0.58 u0=340 tox=6.8e-9\n"
        ".model pmos_char pmos level=14 version=4.8.1 vth0=-0.62 u0=135 tox=6.8e-9\n"
    ),
    "ihp_sg13g2": (
        ".model nmos_char nmos level=14 version=4.8.1 vth0=0.38 u0=400 tox=3.2e-9\n"
        ".model pmos_char pmos level=14 version=4.8.1 vth0=-0.40 u0=165 tox=3.2e-9\n"
    ),
    "generic180": (
        ".model nmos_char nmos level=14 version=4.8.1 vth0=0.42 u0=360 tox=4.0e-9\n"
        ".model pmos_char pmos level=14 version=4.8.1 vth0=-0.45 u0=145 tox=4.0e-9\n"
    ),
}


@dataclass(frozen=True)
class GmidLut:
    """Characterized PDK gm/Id lookup table (schema v2) across channel lengths L, optional Vbs, and parasitic caps."""

    pdk: str
    corner: str
    temp_c: float
    vds_v: float
    l_grid: tuple[float, ...]
    # Map str(l_m) -> tuple of (gm_over_id [1/V], id_per_w [A/m]) sorted ascending by gm_over_id
    nmos_tables: dict[str, tuple[tuple[float, float], ...]]
    pmos_tables: dict[str, tuple[tuple[float, float], ...]]
    source: str = "pdk_lut"
    vbs_v: float = 0.0
    schema_version: int = 2
    pdk_source: str = "builtin_bsim4"
    # Map polarity ("nmos"/"pmos") -> str(l_m) -> {"cgg_per_w": F/m, "cgs_per_w": F/m, "cgd_per_w": F/m, "cdd_per_w": F/m}
    cap_tables: dict[str, dict[str, dict[str, float]]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "$schema": "cktir/gmid_lut/v0.2",
            "schema_version": self.schema_version,
            "pdk": self.pdk,
            "corner": self.corner,
            "temp_c": self.temp_c,
            "vds_v": self.vds_v,
            "vbs_v": self.vbs_v,
            "source": self.source,
            "pdk_source": self.pdk_source,
            "l_grid": list(self.l_grid),
            "nmos_tables": {k: [list(pt) for pt in v] for k, v in self.nmos_tables.items()},
            "pmos_tables": {k: [list(pt) for pt in v] for k, v in self.pmos_tables.items()},
            "cap_tables": self.cap_tables,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GmidLut:
        raw_caps = data.get("cap_tables") or {}
        cap_tables: dict[str, dict[str, dict[str, float]]] = {}
        for pol, lmap in raw_caps.items():
            if isinstance(lmap, Mapping):
                cap_tables[str(pol)] = {
                    str(lk): {str(ck): float(cv) for ck, cv in cmap.items()}
                    for lk, cmap in lmap.items()
                    if isinstance(cmap, Mapping)
                }
        return cls(
            pdk=str(data["pdk"]),
            corner=str(data.get("corner", "tt")),
            temp_c=float(data.get("temp_c", 27.0)),
            vds_v=float(data.get("vds_v", 0.9)),
            l_grid=tuple(float(x) for x in data["l_grid"]),
            nmos_tables={
                str(k): tuple((float(p[0]), float(p[1])) for p in v)
                for k, v in (data.get("nmos_tables") or {}).items()
            },
            pmos_tables={
                str(k): tuple((float(p[0]), float(p[1])) for p in v)
                for k, v in (data.get("pmos_tables") or {}).items()
            },
            source=str(data.get("source", "pdk_lut")),
            vbs_v=float(data.get("vbs_v", 0.0)),
            schema_version=int(data.get("schema_version", 1)),
            pdk_source=str(data.get("pdk_source", "builtin_bsim4")),
            cap_tables=cap_tables,
        )


def _lut_cache_path(
    pdk: str,
    corner: str,
    temp_c: float,
    cache_dir: str | Path | None = None,
    *,
    vbs_v: float = 0.0,
) -> Path:
    base = Path(cache_dir) if cache_dir else Path.home() / ".cktir" / "luts"
    t_str = f"{temp_c:g}".replace("-", "m").replace(".", "p")
    vbs_suffix = ""
    if abs(vbs_v) > 1e-9:
        v_str = f"{vbs_v:g}".replace("-", "m").replace(".", "p")
        vbs_suffix = f"_Vbs{v_str}"
    return base / f"{pdk.lower()}_{corner.lower()}_T{t_str}{vbs_suffix}.lut.json"


def save_gmid_lut(lut: GmidLut, cache_dir: str | Path | None = None) -> Path:
    """Persist a characterized GmidLut JSON into ~/.cktir/luts/ (or custom cache_dir)."""
    target = _lut_cache_path(lut.pdk, lut.corner, lut.temp_c, cache_dir, vbs_v=lut.vbs_v)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(lut.to_dict(), indent=2) + "\n", encoding="utf-8")
    return target


def load_gmid_lut(
    pdk: str,
    *,
    corner: str = "tt",
    temp_c: float = 27.0,
    vbs_v: float = 0.0,
    cache_dir: str | Path | None = None,
) -> GmidLut | None:
    """Load a cached GmidLut JSON if present, else return None."""
    target = _lut_cache_path(pdk, corner, temp_c, cache_dir, vbs_v=vbs_v)
    if not target.is_file():
        return None
    return GmidLut.from_dict(json.loads(target.read_text(encoding="utf-8")))


def _extract_curve_from_dc_raw(raw_path: Path, w_ref: float, *, pmos: bool = False) -> tuple[tuple[float, float], ...]:
    raw = parse_raw_file(raw_path)
    if not raw.plots:
        return ()
    plot = raw.plots[0]
    vmap = {k.lower(): v for k, v in plot.data.items()}
    vgs_vec = vmap.get("v(g)") or vmap.get("v-sweep") or vmap.get("g")
    id_vec = vmap.get("i(vd)") or vmap.get("vd#branch")
    if not vgs_vec or not id_vec or len(vgs_vec) < 4:
        return ()

    pts: list[tuple[float, float]] = []
    # Sweep points: compute gm = dId/dVgs via central finite differences
    xs = [abs(float(v.real)) for v in vgs_vec]
    ids = [abs(float(i.real)) for i in id_vec]
    for idx in range(1, len(xs) - 1):
        dv = xs[idx + 1] - xs[idx - 1]
        if abs(dv) < 1e-9 or ids[idx] < 1e-12:
            continue
        gm = (ids[idx + 1] - ids[idx - 1]) / dv
        if pmos:
            gm = abs(gm)
        if gm <= 0:
            continue
        gm_id = gm / ids[idx]
        jd = ids[idx] / w_ref
        if 3.0 <= gm_id <= 30.0 and jd > 1e-6:
            pts.append((round(gm_id, 4), round(jd, 6)))

    # Sort ascending by gm/Id and deduplicate close gm/Id bins
    pts.sort(key=lambda t: t[0])
    filtered: list[tuple[float, float]] = []
    for g, j in pts:
        if not filtered or g - filtered[-1][0] >= 0.4:
            filtered.append((g, j))
    return tuple(filtered)


def _estimate_oxide_caps_per_w(models_text: str, l_val: float) -> dict[str, float]:
    """Estimate first-order saturation parasitic capacitances per unit width (F/m) from BSIM4 tox."""
    import re

    m = re.search(r"tox\s*=\s*([0-9.eE+-]+)", models_text, re.IGNORECASE)
    tox = float(m.group(1)) if m else 4.1e-9
    eps_ox = 3.9 * 8.854187817e-12
    cox = eps_ox / max(tox, 1e-10)  # F/m^2
    c_ov = 2.5e-10  # ~0.25 fF/um overlap cap proxy
    cgs = (2.0 / 3.0) * cox * l_val + c_ov
    cgd = c_ov
    cgg = cgs + cgd
    cdd = 0.5 * cox * l_val + c_ov
    return {
        "cgg_per_w": round(cgg, 15),
        "cgs_per_w": round(cgs, 15),
        "cgd_per_w": round(cgd, 15),
        "cdd_per_w": round(cdd, 15),
    }


def _extract_ac_caps_from_ngspice(
    models_text: str,
    dev_kind: str,
    l_val: float,
    vgs_grid: Sequence[float],
    vds: float,
    vbs: float,
    *,
    model_name: str = "",
    w_ref: float = 10e-6,
    temp_c: float = 27.0,
    simulator: str = "ngspice",
    timeout_sec: float = 30.0,
) -> dict[str, list[float]] | None:
    """Measure small-signal Cgg/Cgs/Cgd/Cdd per unit width (F/m) via ngspice 1 MHz .ac Y-parameters."""
    sim_bin = shutil.which(simulator)
    if sim_bin is None or not vgs_grid:
        return None

    is_pmos = dev_kind.strip().lower() == "pmos"
    mname = model_name or ("pmos_char" if is_pmos else "nmos_char")
    f_hz = 1e6
    omega = 2.0 * math.pi * f_hz
    vdd = max(1.8, abs(vds) * 2.0)

    cgg_list: list[float] = []
    cgs_list: list[float] = []
    cgd_list: list[float] = []
    cdd_list: list[float] = []

    try:
        with tempfile.TemporaryDirectory(prefix="cktir_accap_") as tmp:
            tdir = Path(tmp)
            for idx, vgs_val in enumerate(vgs_grid):
                vgs_f = abs(float(vgs_val))
                if not is_pmos:
                    deck = "\n".join(
                        [
                            f"* CktIR 1MHz AC capacitance extraction (NMOS L={l_val:g} Vgs={vgs_f:g})",
                            models_text,
                            f".temp {temp_c:g}",
                            f"M1 d1 g1 s1 b1 {mname} w={w_ref:g} l={l_val:g}",
                            f"VG1 g1 0 DC {vgs_f:g} AC 1",
                            f"VD1 d1 0 DC {abs(vds):g} AC 0",
                            "VS1 s1 0 DC 0",
                            f"VB1 b1 0 DC {vbs:g}",
                            f"M2 d2 g2 s2 b2 {mname} w={w_ref:g} l={l_val:g}",
                            f"VG2 g2 0 DC {vgs_f:g} AC 0",
                            f"VD2 d2 0 DC {abs(vds):g} AC 1",
                            "VS2 s2 0 DC 0",
                            f"VB2 b2 0 DC {vbs:g}",
                            f".ac lin 1 {f_hz:g} {f_hz:g}",
                            ".end",
                            "",
                        ]
                    )
                else:
                    deck = "\n".join(
                        [
                            f"* CktIR 1MHz AC capacitance extraction (PMOS L={l_val:g} |Vgs|={vgs_f:g})",
                            models_text,
                            f".temp {temp_c:g}",
                            f"VVDD vdd 0 DC {vdd:g}",
                            f"M1 d1 g1 s1 b1 {mname} w={w_ref:g} l={l_val:g}",
                            f"VG1 g1 vdd DC {-vgs_f:g} AC 1",
                            f"VD1 d1 vdd DC {-abs(vds):g} AC 0",
                            "VS1 s1 vdd DC 0",
                            f"VB1 b1 vdd DC {-vbs:g}",
                            f"M2 d2 g2 s2 b2 {mname} w={w_ref:g} l={l_val:g}",
                            f"VG2 g2 vdd DC {-vgs_f:g} AC 0",
                            f"VD2 d2 vdd DC {-abs(vds):g} AC 1",
                            "VS2 s2 vdd DC 0",
                            f"VB2 b2 vdd DC {-vbs:g}",
                            f".ac lin 1 {f_hz:g} {f_hz:g}",
                            ".end",
                            "",
                        ]
                    )
                sp_path = tdir / f"cap_{idx}.sp"
                raw_path = tdir / f"cap_{idx}.raw"
                log_path = tdir / f"cap_{idx}.log"
                sp_path.write_text(deck, encoding="utf-8")
                proc = subprocess.run(
                    [sim_bin, "-b", "-r", str(raw_path), "-o", str(log_path), str(sp_path)],
                    cwd=str(tdir),
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                    check=False,
                )
                if proc.returncode != 0 or not raw_path.is_file():
                    return None
                rf = parse_raw_file(raw_path)
                if not rf.plots:
                    return None
                data = {k.lower(): v for k, v in rf.plots[0].data.items()}
                ig1 = data["i(vg1)"][0]
                is1 = data["i(vs1)"][0]
                ig2 = data["i(vg2)"][0]
                id2 = data["i(vd2)"][0]

                cgg = max(0.0, (-ig1).imag / omega / w_ref)
                cgd = max(0.0, -((-ig2).imag) / omega / w_ref)
                cgs = max(0.0, -((-is1).imag) / omega / w_ref)
                cdd = max(0.0, (-id2).imag / omega / w_ref)
                if not all(math.isfinite(x) for x in (cgg, cgs, cgd, cdd)) or cgg <= 0.0:
                    return None
                cgg_list.append(round(cgg, 15))
                cgs_list.append(round(cgs, 15))
                cgd_list.append(round(cgd, 15))
                cdd_list.append(round(cdd, 15))
    except Exception:
        return None

    return {
        "cgg_per_w": cgg_list,
        "cgs_per_w": cgs_list,
        "cgd_per_w": cgd_list,
        "cdd_per_w": cdd_list,
    }


def characterize_pdk_gmid_lut(
    *,
    pdk: str = "sky130",
    corner: str = "tt",
    temp_c: float = 27.0,
    vds_v: float = 0.9,
    vbs_v: float = 0.0,
    l_grid: Sequence[float] = (180e-9, 360e-9, 500e-9),
    w_ref: float = 10e-6,
    model_directives: str = "",
    nmos_model: str = "nmos_char",
    pmos_model: str = "pmos_char",
    pdk_root: str | Path | None = None,
    simulator: str = "ngspice",
    cache_dir: str | Path | None = None,
    timeout_sec: float = 60.0,
    extract_ac_caps: bool = True,
) -> tuple[GmidLut, Path | None]:
    """Run ngspice DC sweeps to extract a real gm/Id LUT (v2) across l_grid & Vbs and cache it."""
    from .sdk import get_builtin_manifest, resolve_pdk_model_pack

    sim_bin = shutil.which(simulator)
    if sim_bin is None:
        raise FileNotFoundError(f"Simulator '{simulator}' not found on PATH for gm/Id characterization.")

    pdk_key = pdk.strip().lower()
    pdk_source = "builtin_bsim4"
    models_text = model_directives.strip()
    if not models_text:
        manifest = get_builtin_manifest(pdk_key)
        resolved_pack = resolve_pdk_model_pack(manifest, pdk_root=pdk_root, corner=corner) if manifest else None
        if resolved_pack is not None:
            pdk_source = "pdk_root"
            if resolved_pack.suffix.lower() == ".lib":
                models_text = f'.lib "{resolved_pack}" {corner}'
            else:
                models_text = f'.include "{resolved_pack}"'
        else:
            models_text = _DEFAULT_BSIM4_MODELS.get(pdk_key, _DEFAULT_BSIM4_MODELS["sky130"])

    nmos_tables: dict[str, tuple[tuple[float, float], ...]] = {}
    pmos_tables: dict[str, tuple[tuple[float, float], ...]] = {}
    cap_tables: dict[str, dict[str, dict[str, float]]] = {"nmos": {}, "pmos": {}}

    with tempfile.TemporaryDirectory(prefix="cktir_char_") as tmp:
        tdir = Path(tmp)
        for l_val in l_grid:
            l_key = f"{l_val:.6g}"
            for is_pmos in (False, True):
                pol = "pmos" if is_pmos else "nmos"
                mname = pmos_model if is_pmos else nmos_model
                if not is_pmos:
                    deck = (
                        f"* CktIR gm/Id NMOS characterization ({pdk_key}, L={l_key})\n"
                        f"{models_text}\n"
                        f".temp {temp_c:g}\n"
                        f"M1 d g 0 b {mname} w={w_ref:g} l={l_val:g}\n"
                        f"VB b 0 DC {vbs_v:g}\n"
                        f"VD d 0 DC {vds_v:g}\n"
                        f"VG g 0 DC 0.6\n"
                        f".dc VG 0.15 1.65 0.025\n"
                        f".end\n"
                    )
                else:
                    vdd = max(1.8, vds_v * 2.0)
                    deck = (
                        f"* CktIR gm/Id PMOS characterization ({pdk_key}, L={l_key})\n"
                        f"{models_text}\n"
                        f".temp {temp_c:g}\n"
                        f"M1 d g vdd b {mname} w={w_ref:g} l={l_val:g}\n"
                        f"VVDD vdd 0 DC {vdd:g}\n"
                        f"VB b vdd DC {vbs_v:g}\n"
                        f"VD vdd d DC {vds_v:g}\n"
                        f"VG vdd g DC 0.6\n"
                        f".dc VG 0.15 1.65 0.025\n"
                        f".end\n"
                    )
                sp_path = tdir / f"char_{pol}_{l_key}.sp"
                raw_path = tdir / f"char_{pol}_{l_key}.raw"
                log_path = tdir / f"char_{pol}_{l_key}.log"
                sp_path.write_text(deck, encoding="utf-8")
                proc = subprocess.run(
                    [sim_bin, "-b", "-r", str(raw_path), "-o", str(log_path), str(sp_path)],
                    cwd=str(tdir),
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                    check=False,
                )
                if proc.returncode != 0 or not raw_path.is_file():
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-400:] if log_path.is_file() else ""
                    raise RuntimeError(f"ngspice characterization failed for {pol} L={l_key}: {tail}")
                curve = _extract_curve_from_dc_raw(raw_path, w_ref, pmos=is_pmos)
                ac_caps: dict[str, list[float]] | None = None
                if extract_ac_caps:
                    ac_caps = _extract_ac_caps_from_ngspice(
                        models_text,
                        pol,
                        l_val,
                        (0.65, 0.85, 1.05),
                        vds_v,
                        vbs_v,
                        model_name=mname,
                        w_ref=w_ref,
                        temp_c=temp_c,
                        simulator=simulator,
                        timeout_sec=timeout_sec,
                    )
                if ac_caps is not None:
                    mid = len(ac_caps["cgg_per_w"]) // 2
                    cap_entry = {
                        "cgg_per_w": ac_caps["cgg_per_w"][mid],
                        "cgs_per_w": ac_caps["cgs_per_w"][mid],
                        "cgd_per_w": ac_caps["cgd_per_w"][mid],
                        "cdd_per_w": ac_caps["cdd_per_w"][mid],
                    }
                else:
                    cap_entry = _estimate_oxide_caps_per_w(models_text, l_val)
                if is_pmos:
                    pmos_tables[l_key] = curve
                    cap_tables["pmos"][l_key] = cap_entry
                else:
                    nmos_tables[l_key] = curve
                    cap_tables["nmos"][l_key] = cap_entry

    lut = GmidLut(
        pdk=pdk_key,
        corner=corner.strip().lower(),
        temp_c=temp_c,
        vds_v=vds_v,
        l_grid=tuple(float(x) for x in l_grid),
        nmos_tables=nmos_tables,
        pmos_tables=pmos_tables,
        source="pdk_lut",
        vbs_v=vbs_v,
        schema_version=2,
        pdk_source=pdk_source,
        cap_tables=cap_tables,
    )
    saved = save_gmid_lut(lut, cache_dir=cache_dir) if cache_dir is not None else None
    return lut, saved

from .gmid_sizing import MosfetAuditRow, SizingRecommendation, SoaAuditReport, audit_dc_op_soa, size_mosfet_gmid  # noqa: E402, F401
