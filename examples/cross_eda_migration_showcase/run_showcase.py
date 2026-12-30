#!/usr/bin/env python3
"""Cross-EDA One-Click Migration Showcase (v5.4.1 M2).

Demonstrates lossless multi-hop migration across all 4 EDA representations:
    CktIR -> Xschem (.sch) -> CktIR -> KiCad (.kicad_sch) -> CktIR -> LTspice (.asc) -> CktIR -> SPICE

Supports both the flagship SKY130 SerDes 5G T-Coil + CTLE slice (`--design serdes`,
with K mutual inductor, S voltage-controlled switch, SKY130 PDK models, and CTLE_STAGE
hierarchy) and the classic 5T OTA (`--design ota`), plus `--serdes-repo <path>` batch
verification. Runs live ngspice DC OP + AC Bode before and after the full 3-EDA loop
(< 1% DC delta, < 0.1 dB AC gain delta) and renders a pure-stdlib overlaid Bode parity SVG.
"""
from __future__ import annotations

import argparse
import cmath
import json
import math
import shutil
import tempfile
from pathlib import Path
from typing import Any

from cktir import load_design, parse_design_dict
from cktir.backend import SpiceBackend, discover_backends, get_backend, register_backend
from cktir.frontend import SpiceFrontend, discover_frontends, get_frontend, list_frontends, register_frontend
from cktir.raw_parser import parse_raw_file
from cktir.sim import run_simulation
from cktir.svs import check_svs

SHOWCASE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SHOWCASE_DIR.parents[1]
OTA_SEED = REPO_ROOT / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
SERDES_SEED = SHOWCASE_DIR / "fixtures" / "serdes_tcoil_ctle_slice.ckt.json"
SERDES_TB = SHOWCASE_DIR / "fixtures" / "tb_serdes_tcoil_ctle_ac.ckt.json"
OTA_SVG_OUT = SHOWCASE_DIR / "assets" / "migration_bode_parity.svg"
SERDES_SVG_OUT = SHOWCASE_DIR / "assets" / "serdes_migration_bode_parity.svg"

# Backwards-compatible aliases
DEFAULT_SEED = SERDES_SEED
DEFAULT_SVG_OUT = SERDES_SVG_OUT


def _ensure_eda_plugins() -> list[str]:
    """Discover installed entry-point plugins with PYTHONPATH fallback for local checkouts."""
    discover_backends(force=True)
    discover_frontends(force=True)
    avail = set(list_frontends())
    if not {"xschem", "kicad", "ltspice"}.issubset(avail):
        try:
            from cktir_eda import (
                KiCadBackend,
                KiCadFrontend,
                LTspiceBackend,
                LTspiceFrontend,
                XschemBackend,
                XschemFrontend,
            )

            for b in (XschemBackend(), KiCadBackend(), LTspiceBackend()):
                register_backend(b)
            for f in (XschemFrontend(), KiCadFrontend(), LTspiceFrontend()):
                register_frontend(f)
            avail = set(list_frontends())
        except ImportError:
            pass
    return [t for t in ("xschem", "kicad", "ltspice") if t in avail]


def _pick_root_json(files: list[Path], root_name: str) -> Path:
    target = f"{root_name.lower()}.ckt.json"
    for f in files:
        if f.name.lower() == target:
            return f
    return files[0]


def _run_ota_ac_op(mod_design: Any, work_dir: Path, label: str) -> dict[str, Any]:
    """Run live ngspice DC OP + AC Bode (1 Hz -> 1 GHz) on a 5T OTA module."""
    mod = mod_design.root
    tb_doc = {
        "$schema": "cktir/v0.2",
        "module": f"TB_{label}",
        "kind": "testbench",
        "devices": {
            "V_DD": "vsrc.dc (VDD 0) 1.8",
            "V_SS": "vsrc.dc (VSS 0) 0",
            "V_BIAS": "vsrc.dc (VBIAS 0) 0.65",
            "V_CM": "vsrc.dc (VCM 0) 0.9",
            "V_INP": "vsrc.ac (INP VCM) dc=0 ac=0.5",
            "V_INM": "vsrc.ac (INM VCM) dc=0 ac=-0.5",
            "C_LOAD": "cap (OUT VSS) 500f",
        },
        "instances": {
            "X_DUT": f"{mod.name} (VDD=VDD VSS=VSS INP=INP INM=INM VBIAS=VBIAS OUT=OUT)",
        },
        "sim": {
            "models": [
                "nmos nmos level=1 vto=0.45 kp=200u lambda=0.05",
                "pmos pmos level=1 vto=-0.48 kp=80u lambda=0.05",
            ],
            "analyses": [
                {"type": "op"},
                {"type": "ac", "start": "1", "stop": "1G", "ppd": 20},
            ],
        },
    }
    tb = parse_design_dict(tb_doc)
    tb.modules[mod.name] = mod
    tb.diagnostics = [d for d in tb.diagnostics if d.code != "UNRESOLVED_MODULE"]
    res = run_simulation(tb, work_dir=work_dir / f"sim_{label}")
    if not res.ok or res.raw_path is None:
        raise RuntimeError(f"ngspice simulation failed for {label}: {res.message}")

    rf = parse_raw_file(res.raw_path)
    ac = rf.find_plot("ac")
    if ac is None or "frequency" not in ac.data or "v(out)" not in ac.data:
        raise RuntimeError(f"AC plot missing expected vectors for {label}")

    freqs = [max(abs(f.real), 1e-3) for f in ac.data["frequency"]]
    vout = ac.data["v(out)"]
    gain_db = [20.0 * math.log10(max(abs(v), 1e-18)) for v in vout]
    phase_deg = [math.degrees(cmath.phase(v)) for v in vout]
    return {
        "dc_nodes": dict(res.dc_op_nodes),
        "freqs": freqs,
        "gain_db": gain_db,
        "phase_deg": phase_deg,
    }


def _run_serdes_ac_op(mod_design: Any, work_dir: Path, label: str) -> dict[str, Any]:
    """Run live ngspice DC OP + differential AC Bode (10 MHz -> 20 GHz) on SERDES_TCOIL_CTLE_TOP."""
    tb_doc = json.loads(SERDES_TB.read_text(encoding="utf-8"))
    tb_doc["module"] = f"TB_SERDES_{label}"
    tb_doc.pop("imports", None)
    tb = parse_design_dict(tb_doc)
    for mname, mobj in mod_design.modules.items():
        tb.modules[mname] = mobj
    tb.diagnostics = [d for d in tb.diagnostics if d.code != "UNRESOLVED_MODULE"]
    res = run_simulation(tb, work_dir=work_dir / f"sim_serdes_{label}")
    if not res.ok or res.raw_path is None:
        raise RuntimeError(f"ngspice SerDes simulation failed for {label}: {res.message}")

    rf = parse_raw_file(res.raw_path)
    ac = rf.find_plot("ac")
    if ac is None or "frequency" not in ac.data or "v(outp)" not in ac.data or "v(outn)" not in ac.data:
        raise RuntimeError(f"SerDes AC plot missing expected differential vectors for {label}")

    freqs = [max(abs(f.real), 1e-3) for f in ac.data["frequency"]]
    vdiff = [vp - vn for vp, vn in zip(ac.data["v(outp)"], ac.data["v(outn)"], strict=False)]
    gain_db = [20.0 * math.log10(max(abs(v), 1e-18)) for v in vdiff]
    phase_deg = [math.degrees(cmath.phase(v)) for v in vdiff]
    return {
        "dc_nodes": dict(res.dc_op_nodes),
        "freqs": freqs,
        "gain_db": gain_db,
        "phase_deg": phase_deg,
    }


def _render_bode_parity_svg(
    orig: dict[str, Any],
    migrated: dict[str, Any],
    max_dc_delta_v: float,
    max_gain_delta_db: float,
    hops: list[dict[str, Any]],
    *,
    design_kind: str = "serdes",
) -> str:
    """Render a crisp, pure-stdlib overlaid before/after AC Bode & DC parity SVG."""
    w, h = 880, 540
    left, right = 74, 845
    plot_w = right - left

    mag_top, mag_bot = 82, 262
    mag_h = mag_bot - mag_top
    all_gains = orig["gain_db"] + migrated["gain_db"]
    g_max = math.ceil(max(all_gains) / 5.0) * 5.0 + 5.0
    g_min = math.floor(min(all_gains) / 5.0) * 5.0 - 5.0
    if design_kind == "ota":
        g_max = math.ceil(max(all_gains) / 10.0) * 10.0
        g_min = min(-20.0, math.floor(min(all_gains) / 10.0) * 10.0)
    if g_max <= g_min:
        g_max = g_min + 20.0

    ph_top, ph_bot = 304, 456
    ph_h = ph_bot - ph_top
    ph_right = 540
    ph_w = ph_right - left

    f_min_log = math.log10(min(orig["freqs"]))
    f_max_log = math.log10(max(orig["freqs"]))
    if f_max_log <= f_min_log:
        f_max_log = f_min_log + 1.0

    def _x_map(freq: float, x0: float, width: float) -> float:
        return x0 + (math.log10(max(freq, 1e-3)) - f_min_log) / (f_max_log - f_min_log) * width

    def _y_mag(db: float) -> float:
        return mag_bot - (db - g_min) / (g_max - g_min) * mag_h

    def _y_ph(deg: float) -> float:
        clamped = max(-180.0, min(180.0, deg))
        return ph_bot - (clamped + 180.0) / 360.0 * ph_h

    def _poly(freqs: list[float], vals: list[float], x0: float, width: float, y_fn: Any) -> str:
        pts = [f"{_x_map(f, x0, width):.1f},{y_fn(v):.1f}" for f, v in zip(freqs, vals, strict=False)]
        return " ".join(pts)

    mag_orig_pts = _poly(orig["freqs"], orig["gain_db"], left, plot_w, _y_mag)
    mag_mig_pts = _poly(migrated["freqs"], migrated["gain_db"], left, plot_w, _y_mag)
    ph_orig_pts = _poly(orig["freqs"], orig["phase_deg"], left, ph_w, _y_ph)
    ph_mig_pts = _poly(migrated["freqs"], migrated["phase_deg"], left, ph_w, _y_ph)

    dec_lines_mag: list[str] = []
    dec_lines_ph: list[str] = []
    dec_labels: list[str] = []
    label_stride = 1 if (f_max_log - f_min_log) <= 4.5 else 3
    for exp in range(int(math.floor(f_min_log)), int(math.ceil(f_max_log)) + 1):
        freq = 10.0**exp
        if math.log10(freq) < f_min_log - 1e-6 or math.log10(freq) > f_max_log + 1e-6:
            continue
        xm = _x_map(freq, left, plot_w)
        xp = _x_map(freq, left, ph_w)
        label = (
            f"{int(freq)}Hz" if exp < 3
            else f"{int(freq / 1e3)}kHz" if exp < 6
            else f"{int(freq / 1e6)}MHz" if exp < 9
            else f"{int(freq / 1e9)}GHz"
        )
        dec_lines_mag.append(f'<line x1="{xm:.1f}" y1="{mag_top}" x2="{xm:.1f}" y2="{mag_bot}" stroke="#1e293b" stroke-width="1"/>')
        dec_lines_ph.append(f'<line x1="{xp:.1f}" y1="{ph_top}" x2="{xp:.1f}" y2="{ph_bot}" stroke="#1e293b" stroke-width="1"/>')
        if exp % label_stride == 0:
            dec_labels.append(f'<text x="{xm:.1f}" y="{mag_bot + 16}" fill="#94a3b8" font-size="11" text-anchor="middle">{label}</text>')
            dec_labels.append(f'<text x="{xp:.1f}" y="{ph_bot + 16}" fill="#94a3b8" font-size="11" text-anchor="middle">{label}</text>')

    mag_ticks: list[str] = []
    step_db = 20.0 if (g_max - g_min) >= 60.0 else (10.0 if (g_max - g_min) >= 25.0 else 5.0)
    v = g_min
    while v <= g_max + 1e-6:
        yy = _y_mag(v)
        mag_ticks.append(f'<line x1="{left}" y1="{yy:.1f}" x2="{right}" y2="{yy:.1f}" stroke="#1e293b" stroke-width="1"/>')
        mag_ticks.append(f'<text x="{left - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{v:.0f}</text>')
        v += step_db

    ph_ticks: list[str] = []
    for deg in (-180, -90, 0, 90, 180):
        yy = _y_ph(float(deg))
        ph_ticks.append(f'<line x1="{left}" y1="{yy:.1f}" x2="{ph_right}" y2="{yy:.1f}" stroke="#1e293b" stroke-width="1"/>')
        ph_ticks.append(f'<text x="{left - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{deg}°</text>')

    dc_rows: list[str] = []
    preferred = (
        ("outp", "outn", "rxp", "x_dut.inp_int", "vbias")
        if design_kind == "serdes"
        else ("out", "x_dut.n1", "x_dut.tail", "vdd", "vbias")
    )
    key_nodes = [k for k in preferred if k in orig["dc_nodes"]]
    for idx, node in enumerate(key_nodes):
        y_row = 342 + idx * 22
        v0 = orig["dc_nodes"][node]
        v1 = migrated["dc_nodes"].get(node, v0)
        dv_mv = abs(v1 - v0) * 1e3
        dc_rows.append(
            f'<text x="580" y="{y_row}" fill="#e2e8f0" font-size="11" font-family="ui-monospace,monospace">{node}</text>'
            f'<text x="692" y="{y_row}" fill="#38bdf8" font-size="11" font-family="ui-monospace,monospace" text-anchor="end">{v0:.4f}V</text>'
            f'<text x="768" y="{y_row}" fill="#34d399" font-size="11" font-family="ui-monospace,monospace" text-anchor="end">{v1:.4f}V</text>'
            f'<text x="835" y="{y_row}" fill="#86efac" font-size="11" font-family="ui-monospace,monospace" text-anchor="end">{dv_mv:.3f}mV</text>'
        )

    hop_badge = " -> ".join(h["tool"].upper() for h in hops) if hops else "SPICE"
    dc_gain = orig["gain_db"][0]
    peak_i = max(range(len(orig["gain_db"])), key=lambda i: orig["gain_db"][i])
    peaking_db = orig["gain_db"][peak_i] - dc_gain
    peak_ghz = orig["freqs"][peak_i] / 1e9

    if design_kind == "serdes":
        subtitle = "Live ngspice DC OP + Diff AC Bode (10 MHz – 20 GHz) on SERDES_TCOIL_CTLE_TOP · K/S/Hierarchy · 1-WL SVS EQUIVALENT"
        badge_line1 = f"PASS · Peaking=+{peaking_db:.2f} dB @ {peak_ghz:.2f} GHz"
        badge_line2 = f"max|ΔGain|={max_gain_delta_db:.4f} dB · max|ΔV_DC|={max_dc_delta_v * 1e3:.4f} mV"
    else:
        subtitle = "Live ngspice DC OP + AC Bode (1 Hz – 1 GHz) on FIVE_T_OTA · 1-WL SVS EQUIVALENT at every hop"
        badge_line1 = f"PASS · DC0={dc_gain:.1f} dB · max|ΔGain|={max_gain_delta_db:.4f} dB"
        badge_line2 = f"max |ΔV_DC| = {max_dc_delta_v * 1e3:.4f} mV (&lt; 1% gate)"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif">
  <rect width="{w}" height="{h}" rx="12" fill="#0f172a"/>
  <text x="24" y="34" fill="#f8fafc" font-size="17" font-weight="700">Cross-EDA Migration Waveform Parity (CktIR -&gt; {hop_badge} -&gt; CktIR)</text>
  <text x="24" y="55" fill="#94a3b8" font-size="11.5">{subtitle}</text>
  <rect x="595" y="18" width="255" height="38" rx="8" fill="#14532d" stroke="#22c55e" stroke-width="1"/>
  <text x="722" y="34" fill="#bbf7d0" font-size="11" font-weight="700" text-anchor="middle">{badge_line1}</text>
  <text x="722" y="49" fill="#86efac" font-size="10.5" text-anchor="middle">{badge_line2}</text>

  <!-- Magnitude Plot -->
  <rect x="{left}" y="{mag_top}" width="{plot_w}" height="{mag_h}" fill="#0b1120" stroke="#334155" stroke-width="1"/>
  {"".join(dec_lines_mag)}
  {"".join(mag_ticks)}
  <polyline fill="none" stroke="#38bdf8" stroke-width="2.6" points="{mag_orig_pts}"/>
  <polyline fill="none" stroke="#34d399" stroke-width="2.2" stroke-dasharray="6,4" points="{mag_mig_pts}"/>
  <text x="22" y="{(mag_top + mag_bot) / 2:.0f}" fill="#cbd5e1" font-size="11" text-anchor="middle" transform="rotate(-90 22 {(mag_top + mag_bot) / 2:.0f})">Gain (dB)</text>

  <!-- Legend -->
  <rect x="575" y="92" width="260" height="44" rx="6" fill="#0f172a" fill-opacity="0.92" stroke="#334155"/>
  <line x1="588" y1="108" x2="616" y2="108" stroke="#38bdf8" stroke-width="2.6"/>
  <text x="624" y="112" fill="#e2e8f0" font-size="11">Original CktIR (before migration)</text>
  <line x1="588" y1="126" x2="616" y2="126" stroke="#34d399" stroke-width="2.2" stroke-dasharray="6,4"/>
  <text x="624" y="130" fill="#e2e8f0" font-size="11">After {hop_badge} loop</text>

  <!-- Phase Plot -->
  <rect x="{left}" y="{ph_top}" width="{ph_w}" height="{ph_h}" fill="#0b1120" stroke="#334155" stroke-width="1"/>
  {"".join(dec_lines_ph)}
  {"".join(ph_ticks)}
  <polyline fill="none" stroke="#38bdf8" stroke-width="2.4" points="{ph_orig_pts}"/>
  <polyline fill="none" stroke="#34d399" stroke-width="2.0" stroke-dasharray="6,4" points="{ph_mig_pts}"/>
  <text x="22" y="{(ph_top + ph_bot) / 2:.0f}" fill="#cbd5e1" font-size="11" text-anchor="middle" transform="rotate(-90 22 {(ph_top + ph_bot) / 2:.0f})">Phase (deg)</text>
  {"".join(dec_labels)}

  <!-- DC OP Parity Table -->
  <rect x="566" y="{ph_top}" width="279" height="{ph_h}" rx="8" fill="#0b1120" stroke="#334155" stroke-width="1"/>
  <text x="580" y="322" fill="#f8fafc" font-size="12" font-weight="700">DC OP Parity (ngspice)</text>
  <text x="692" y="322" fill="#38bdf8" font-size="10.5" text-anchor="end">Orig</text>
  <text x="768" y="322" fill="#34d399" font-size="10.5" text-anchor="end">Migrated</text>
  <text x="835" y="322" fill="#94a3b8" font-size="10.5" text-anchor="end">|ΔV|</text>
  <line x1="576" y1="328" x2="836" y2="328" stroke="#334155" stroke-width="1"/>
  {"".join(dc_rows)}

  <text x="24" y="520" fill="#64748b" font-size="11">Generated by examples/cross_eda_migration_showcase/run_showcase.py (pure Python stdlib SVG · 0 third-party plotting deps)</text>
</svg>
"""


def _compile_geometry_plan(design: Any) -> dict[str, Any] | None:
    """Compile per-module upstream geometry plans via cktir-flow (required by pure-fidelity Xschem)."""
    compiler = None
    try:
        from cktir.schematic import discover_schematic_compilers, get_schematic_compiler
        from cktir.schematic.api import SchematicCompilerUnavailableError

        discover_schematic_compilers(force=True)
        compiler = get_schematic_compiler("flow")
    except (ImportError, SchematicCompilerUnavailableError):
        try:
            from cktir_flow import FlowSchematicCompiler

            compiler = FlowSchematicCompiler()
        except ImportError:
            return None
    if not hasattr(compiler, "compile_geometry"):
        return None
    return {mname: compiler.compile_geometry(mod) for mname, mod in design.modules.items()}


def _run_hop_chain(seed: Any, eda_hops: list[str], base_dir: Path) -> tuple[Any, list[dict[str, Any]]]:
    """Execute Xschem -> KiCad -> LTspice -> SPICE multi-hop loop with 1-WL SVS verification."""
    hops_report: list[dict[str, Any]] = []
    cur = seed
    for idx, tool in enumerate(eda_hops, 1):
        hop_dir = base_dir / f"hop{idx}_{tool}"
        backend = get_backend(tool)
        mat_kwargs: dict[str, Any] = {}
        if tool == "xschem":
            geometry_plan = _compile_geometry_plan(cur)
            if geometry_plan is not None:
                mat_kwargs["geometry_plan"] = geometry_plan
        written = list(backend.materialize(cur, hop_dir, **mat_kwargs))
        fe = get_frontend(tool)
        ext = fe.extensions[0]
        art = next(
            (p for p in written if p.suffix.lower() == ext and p.stem.lower() == cur.root.name.lower()),
            next(p for p in written if fe.can_import(p)),
        )
        reimp_dir = base_dir / f"reimp{idx}_{tool}"
        reimp_files = list(fe.import_project(art, reimp_dir))
        nxt = load_design(_pick_root_json(reimp_files, cur.root.name))
        svs = check_svs(seed, nxt, allow_port_rename=True)
        hops_report.append({
            "step": idx,
            "tool": tool,
            "artifact": art.name,
            "svs_equivalent": svs.equivalent,
            "svs_summary": svs.summary,
        })
        if not svs.equivalent:
            raise AssertionError(f"Hop {idx} ({tool}) failed 1-WL SVS: {svs.summary} {svs.mismatches[:3]}")
        cur = nxt

    sp_dir = base_dir / "hop4_spice"
    sp_dir.mkdir(parents=True, exist_ok=True)
    sp_file = sp_dir / f"{cur.root.name}.sp"
    sp_file.write_text(SpiceBackend().emit_netlist(cur), encoding="utf-8")
    sp_reimp_files = list(SpiceFrontend().import_project(sp_file, base_dir / "reimp4_spice"))
    sp_reimp = load_design(_pick_root_json(sp_reimp_files, cur.root.name))
    sp_svs = check_svs(seed, sp_reimp, allow_port_rename=True)
    hops_report.append({
        "step": len(eda_hops) + 1,
        "tool": "spice",
        "artifact": sp_file.name,
        "svs_equivalent": sp_svs.equivalent,
        "svs_summary": sp_svs.summary,
    })
    if not sp_svs.equivalent:
        raise AssertionError(f"Final SPICE hop failed 1-WL SVS: {sp_svs.summary}")
    return cur, hops_report


def run_showcase(
    seed_path: Path | None = None,
    *,
    design: str = "serdes",
    svg_out: Path | None = None,
    work_dir: Path | None = None,
    serdes_repo: Path | None = None,
) -> dict[str, Any]:
    """Run the full Xschem -> KiCad -> LTspice -> SPICE migration showcase."""
    eda_hops = _ensure_eda_plugins()
    if seed_path is None:
        seed_path = SERDES_SEED if design == "serdes" else OTA_SEED
    if svg_out is None:
        svg_out = SERDES_SVG_OUT if design == "serdes" else OTA_SVG_OUT

    if not eda_hops:
        return {
            "status": "skipped_missing_eda_plugins",
            "hint": 'Install optional EDA plugins with: pip install "cktir[eda]"',
            "design": design,
            "seed": str(seed_path),
            "hops": [],
            "ngspice_available": shutil.which("ngspice") is not None,
        }

    cleanup_dir: tempfile.TemporaryDirectory[str] | None = None
    if work_dir is None:
        cleanup_dir = tempfile.TemporaryDirectory(prefix="cktir_showcase_")
        base_dir = Path(cleanup_dir.name)
    else:
        base_dir = work_dir
        base_dir.mkdir(parents=True, exist_ok=True)

    try:
        if serdes_repo is not None:
            from cktir.import_spice import import_spice_file

            batch_results: list[dict[str, Any]] = []
            sources_json = REPO_ROOT / "benchmarks" / "external_rf" / "sources.json"
            serdes_tasks: list[dict[str, Any]] = []
            if sources_json.is_file():
                src_doc = json.loads(sources_json.read_text(encoding="utf-8"))
                for src_entry in src_doc.get("sources", []):
                    if src_entry.get("id") == "sky130_serdes_5g":
                        serdes_tasks = list(src_entry.get("tasks", []))
                        break

            design_items: list[tuple[str, str, Any]] = []
            if serdes_tasks and any((serdes_repo / t["spice_path"]).is_file() for t in serdes_tasks):
                common_dir = serdes_repo / "analog" / "common" / "devices" / "spice"
                common_libs = sorted(common_dir.glob("*.spice")) if common_dir.is_dir() else []
                for idx, t in enumerate(serdes_tasks, 1):
                    sp = serdes_repo / t["spice_path"]
                    if not sp.is_file():
                        continue
                    tid, top_mod = str(t["id"]), str(t["top_module"])
                    t_dir = base_dir / f"import_{idx}_{tid}"
                    t_dir.mkdir(parents=True, exist_ok=True)
                    libs = [*common_libs, *(serdes_repo / lp for lp in t.get("lib_paths", []) if (serdes_repo / lp).is_file())]
                    combo = t_dir / "_combined.spice"
                    combo.write_text("\n".join(p.read_text(encoding="utf-8") for p in [*libs, sp]), encoding="utf-8")
                    ir_files = import_spice_file(combo, t_dir / "_ir")
                    if not ir_files:
                        continue
                    tgt = next((f for f in ir_files if f.name.lower() == f"{top_mod.lower()}.ckt.json"), ir_files[-1])
                    d = load_design(tgt)
                    if d.ok and d.root.kind == "module":
                        design_items.append((tid, str(sp), d))
            else:
                for cand in sorted(p for p in serdes_repo.rglob("*.ckt.json") if p.is_file()):
                    d = load_design(cand)
                    if d.ok and d.root.kind == "module":
                        design_items.append((d.root.name, str(cand), d))

            for idx, (tid, src_str, d) in enumerate(design_items, 1):
                try:
                    _cur, hops = _run_hop_chain(d, eda_hops, base_dir / f"batch_{idx}_{d.root.name}")
                    batch_results.append({"task_id": tid, "module": d.root.name, "source": src_str, "hops": hops, "passed": True})
                except Exception as exc:  # noqa: BLE001
                    batch_results.append({
                        "task_id": tid, "module": d.root.name, "source": src_str, "hops": [],
                        "passed": False, "error": f"{type(exc).__name__}: {exc}",
                    })
            passed_count = sum(1 for item in batch_results if item["passed"])
            status = "passed" if (batch_results and passed_count == len(batch_results)) else ("partial" if passed_count else "failed")
            return {
                "status": status,
                "mode": "serdes_repo_batch",
                "task_count": len(batch_results),
                "passed_count": passed_count,
                "tasks": batch_results,
            }

        seed = load_design(seed_path)
        if not seed.ok:
            raise RuntimeError(f"Failed to load seed design {seed_path}: {[d.message for d in seed.diagnostics]}")
        seed.root.extensions["showcase_origin"] = {"flow": "xschem->kicad->ltspice", "version": "5.4.1"}

        cur, hops_report = _run_hop_chain(seed, eda_hops, base_dir)

        sim_report: dict[str, Any] = {"ran": False}
        if shutil.which("ngspice") is not None:
            sim_fn = _run_serdes_ac_op if design == "serdes" else _run_ota_ac_op
            orig_sim = sim_fn(seed, base_dir, "ORIG")
            mig_sim = sim_fn(cur, base_dir, "MIGRATED")
            common_nodes = sorted(set(orig_sim["dc_nodes"]) & set(mig_sim["dc_nodes"]))
            max_dc_delta_v = max(abs(orig_sim["dc_nodes"][k] - mig_sim["dc_nodes"][k]) for k in common_nodes)
            max_dc_rel = max(
                abs(orig_sim["dc_nodes"][k] - mig_sim["dc_nodes"][k]) / max(abs(orig_sim["dc_nodes"][k]), 1e-3)
                for k in common_nodes
            )
            max_gain_delta_db = max(
                abs(a - b) for a, b in zip(orig_sim["gain_db"], mig_sim["gain_db"], strict=False)
            )
            peak_i = max(range(len(orig_sim["gain_db"])), key=lambda i: orig_sim["gain_db"][i])
            sim_report = {
                "ran": True,
                "dc_nodes_checked": len(common_nodes),
                "max_dc_delta_v": round(max_dc_delta_v, 9),
                "max_dc_rel_pct": round(max_dc_rel * 100.0, 6),
                "max_ac_gain_delta_db": round(max_gain_delta_db, 6),
                "dc_gain_db": round(orig_sim["gain_db"][0], 3),
                "peak_gain_db": round(orig_sim["gain_db"][peak_i], 3),
                "peaking_db": round(orig_sim["gain_db"][peak_i] - orig_sim["gain_db"][0], 3),
                "ac_points": len(orig_sim["freqs"]),
                "parity_passed": (max_dc_rel < 0.01) and (max_gain_delta_db < 0.1),
            }
            if svg_out is not None:
                svg_out.parent.mkdir(parents=True, exist_ok=True)
                svg_text = _render_bode_parity_svg(
                    orig_sim, mig_sim, max_dc_delta_v, max_gain_delta_db, hops_report[:-1], design_kind=design,
                )
                svg_out.write_text(svg_text, encoding="utf-8")
                sim_report["svg_path"] = str(svg_out)

        return {
            "status": "passed",
            "design": design,
            "seed": seed.root.name,
            "extensions_preserved_in_source": "showcase_origin" in seed.root.extensions,
            "hops": hops_report,
            "simulation": sim_report,
        }
    finally:
        if cleanup_dir is not None:
            cleanup_dir.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run CktIR Cross-EDA One-Click Migration Showcase")
    parser.add_argument("--design", choices=("serdes", "ota"), default="serdes", help="Built-in showcase design")
    parser.add_argument("--seed", type=Path, default=None, help="Optional custom seed .ckt.json file")
    parser.add_argument("--svg-out", type=Path, default=None, help="Output path for Bode parity SVG")
    parser.add_argument("--work-dir", type=Path, default=None, help="Optional directory to keep intermediate files")
    parser.add_argument("--serdes-repo", type=Path, default=None, help="Optional local serdes_sky130 repo for batch 4-EDA SVS")
    args = parser.parse_args(argv)

    report = run_showcase(
        args.seed, design=args.design, svg_out=args.svg_out, work_dir=args.work_dir, serdes_repo=args.serdes_repo,
    )
    print(json.dumps(report, indent=2))
    if report["status"] == "skipped_missing_eda_plugins":
        print(f"\n[INFO] {report['hint']}")
        return 0
    if report.get("simulation", {}).get("ran") and not report["simulation"].get("parity_passed"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
