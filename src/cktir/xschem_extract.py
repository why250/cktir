"""Xschem .sch geometry re-extraction and native/fallback 1-WL SVS verification."""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

from .model import Design, Device, Module, Port
from .svs import SvsResult, check_svs


def _norm_design_for_xschem_svs(design: Design) -> Design:
    """Strip optional passive substrate pins (B/SUB) that 2-pin SPICE/Xschem symbols omit."""
    norm_modules: dict[str, Module] = {}
    for mname, mod in design.modules.items():
        norm_devs = {}
        for dref, dev in mod.devices.items():
            if dev.kind in ("res", "cap", "ind") and ("B" in dev.pins or "SUB" in dev.pins):
                norm_devs[dref] = replace(dev, pins={k: v for k, v in dev.pins.items() if k not in ("B", "SUB")})
            else:
                norm_devs[dref] = dev
        norm_modules[mname] = replace(mod, devices=norm_devs)
    return replace(design, root=norm_modules[design.root.name], modules=norm_modules)


def _extract_xschem_sch_design(
    schematic: Path, module_name: str, *, module_params: dict[str, str] | None = None,
) -> Design:
    """Parse saved Xschem .sch geometry (components, pin coords, N wires, lab_pin) into a Design."""
    from .backend_xschem import _ALL_PORT_SYMS, _XSCHEM_D4_ROT_MIR, XschemBackend, apply_d4

    inv_sym = {v: k for k, v in XschemBackend._SYM_MAP.items()}
    inv_rot_mir = {v: k for k, v in _XSCHEM_D4_ROT_MIR.items()}
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def _find(pt: tuple[int, int]) -> tuple[int, int]:
        parent.setdefault(pt, pt)
        while parent[pt] != pt:
            parent[pt] = parent[parent[pt]]
            pt = parent[pt]
        return pt

    def _union(a: tuple[int, int], b: tuple[int, int]) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    comp_re = re.compile(r"^C\s+\{([^}]+)\}\s+(-?\d+)\s+(-?\d+)\s+(\d+)\s+(\d+)\s+\{(.*)\}\s*$")
    wire_re = re.compile(r"^N\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+\{(.*)\}\s*$")
    kv_re = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=("[^"]*"|[^\s]+)')

    def _parse_attrs(raw_s: str) -> dict[str, str]:
        return {k: (v[1:-1] if len(v) >= 2 and v[0] == '"' and v[-1] == '"' else v) for k, v in kv_re.findall(raw_s)}

    lab_pin_at: dict[tuple[int, int], list[str]] = {}
    wire_lab_at: dict[tuple[int, int], list[str]] = {}
    raw_comps: list[tuple[str, int, int, str, dict[str, str]]] = []
    wire_segments: list[tuple[tuple[int, int], tuple[int, int], str]] = []

    for line in schematic.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        mw = wire_re.match(s)
        if mw:
            p1 = (int(mw.group(1)), int(mw.group(2)))
            p2 = (int(mw.group(3)), int(mw.group(4)))
            attrs = _parse_attrs(mw.group(5))
            _union(p1, p2)
            wlab = attrs.get("lab", "")
            wire_segments.append((p1, p2, wlab))
            if wlab:
                wire_lab_at.setdefault(p1, []).append(wlab)
                wire_lab_at.setdefault(p2, []).append(wlab)
            continue
        mc = comp_re.match(s)
        if mc:
            sym, ox, oy, rot, mir, attr_s = (
                mc.group(1), int(mc.group(2)), int(mc.group(3)), int(mc.group(4)), int(mc.group(5)), mc.group(6)
            )
            attrs = _parse_attrs(attr_s)
            if sym in _ALL_PORT_SYMS:
                pt = (ox, oy)
                _find(pt)
                if attrs.get("lab"):
                    lab_pin_at.setdefault(pt, []).append(attrs["lab"])
            elif sym in inv_sym:
                orient = inv_rot_mir.get((rot, mir), "R0")
                raw_comps.append((sym, ox, oy, orient, attrs))

    wire_end_labs: dict[tuple[int, int], set[str]] = {}
    for p1, p2, wlab in wire_segments:
        wire_end_labs.setdefault(p1, set()).add(wlab)
        wire_end_labs.setdefault(p2, set()).add(wlab)
    dev_pin_pts: set[tuple[int, int]] = set()
    for sym, ox, oy, orient, _attrs in raw_comps:
        for dx, dy in XschemBackend._PIN_OFFSETS.get(sym, {}).values():
            tdx, tdy = apply_d4(dx, dy, orient)
            pt = (int(round(ox + tdx)), int(round(oy + tdy)))
            _find(pt)
            dev_pin_pts.add(pt)
    for (x1, y1), (x2, y2), wlab in wire_segments:
        lo_x, hi_x = (x1, x2) if x1 <= x2 else (x2, x1)
        lo_y, hi_y = (y1, y2) if y1 <= y2 else (y2, y1)
        for pt, pt_labs in wire_end_labs.items():
            px, py = pt
            if ((x1 == x2 == px and lo_y <= py <= hi_y) or (y1 == y2 == py and lo_x <= px <= hi_x)) and (
                (not wlab) or (wlab in pt_labs)
            ):
                _union((x1, y1), pt)
        for pt in dev_pin_pts:
            if pt in wire_end_labs or pt in lab_pin_at:
                continue
            px, py = pt
            if (x1 == x2 == px and lo_y <= py <= hi_y) or (y1 == y2 == py and lo_x <= px <= hi_x):
                _union((x1, y1), pt)

    by_port_label: dict[str, list[tuple[int, int]]] = {}
    for pt, labs in lab_pin_at.items():
        for lab in labs:
            by_port_label.setdefault(lab, []).append(pt)
    for pts in by_port_label.values():
        for pt in pts[1:]:
            _union(pts[0], pt)

    used_nets: set[str] = set()
    root_to_net: dict[tuple[int, int], str] = {}
    for is_wire, src in ((False, lab_pin_at), (True, wire_lab_at)):
        for pt, labs in src.items():
            if not labs:
                continue
            r = _find(pt)
            if r not in root_to_net:
                cand = f"{labs[0]}__split_{len(root_to_net)}" if (is_wire and labs[0] in used_nets) else labs[0]
                root_to_net[r] = cand
                used_nets.add(cand)

    anon_idx = 0
    devices: dict[str, Device] = {}
    for sym, ox, oy, orient, attrs in raw_comps:
        kind = inv_sym[sym]
        ref = attrs.get("name", f"X{len(devices)}")
        pins: dict[str, str] = {}
        for pname, (dx, dy) in XschemBackend._PIN_OFFSETS.get(sym, {}).items():
            tdx, tdy = apply_d4(dx, dy, orient)
            pt = (int(round(ox + tdx)), int(round(oy + tdy)))
            r = _find(pt)
            if r not in root_to_net:
                anon_idx += 1
                root_to_net[r] = f"N_SCH_{anon_idx}"
            pins[pname] = root_to_net[r]
        params: dict[str, str] = {}
        val: str | None = None
        if kind in ("nmos", "pmos"):
            if "model" in attrs and attrs["model"] not in ("nmos", "pmos"):
                params["md"] = attrs["model"]
            if "w" in attrs or "W" in attrs:
                params["w"] = attrs.get("w", attrs.get("W", ""))
            if "l" in attrs or "L" in attrs:
                params["l"] = attrs.get("l", attrs.get("L", ""))
            if "m" in attrs and attrs["m"] != "1":
                params["m"] = attrs["m"]
        elif kind in ("npn", "pnp", "diode"):
            if "model" in attrs and attrs["model"] != kind:
                params["md"] = attrs["model"]
            if "area" in attrs:
                params["area"] = attrs["area"]
            if kind in ("npn", "pnp") and "m" in attrs and attrs["m"] != "1":
                params["m"] = attrs["m"]
        else:
            if "value" in attrs:
                raw_v = attrs["value"]
                if module_params and raw_v.startswith("{") and raw_v.endswith("}") and raw_v[1:-1] in module_params:
                    val = module_params[raw_v[1:-1]]
                else:
                    val = raw_v
            if "m" in attrs and attrs["m"] != "1":
                params["m"] = attrs["m"]
        devices[ref] = Device(
            ref=ref, kind=kind, variant="svt" if kind in ("nmos", "pmos") else "",
            pins=pins, value=val, params=params,
        )

    ports = {lab: Port(name=lab, direction="inout") for lab in sorted(by_port_label)}
    mod = Module(name=module_name, kind="module", params=dict(module_params or {}), ports=ports, devices=devices, source_path=schematic)
    return Design(root=mod, modules={module_name: mod})


def verify_xschem_extraction(
    design: Design, schematic: Path, work_dir: Path, *, require_native: bool = False, allow_port_rename: bool = False,
) -> SvsResult:
    """Re-extract a saved Xschem .sch schematic and run 1-WL SVS (strict port identity by default)."""
    from .import_spice import import_spice_file
    from .parser import load_design

    if not schematic.is_file():
        raise FileNotFoundError(f"Xschem schematic file not found: '{schematic}'.")
    ref_design = _norm_design_for_xschem_svs(design)
    work_dir.mkdir(parents=True, exist_ok=True)
    xschem_bin = shutil.which("xschem")

    if xschem_bin is not None:
        ext_dir = work_dir / "xschem_native"
        ext_dir.mkdir(parents=True, exist_ok=True)
        cmd = [xschem_bin, "-n", "-q", "-x", "--tcl", "set lvs_netlist 1", "-o", str(ext_dir), str(schematic.resolve())]
        cp = subprocess.run(cmd, cwd=str(ext_dir), capture_output=True, text=True, timeout=60, check=False)
        spice_files = sorted(ext_dir.glob("*.spice")) + sorted(ext_dir.glob("*.sp"))
        if cp.returncode not in (0, 10) or not spice_files:
            raise RuntimeError(f"Native xschem extraction failed (rc={cp.returncode}): {(cp.stderr or cp.stdout).strip()[:400]}")
        reimp_files = import_spice_file(spice_files[0], work_dir / "reimp_native")
        target = next((f for f in reimp_files if f.stem.startswith(design.root.name.lower())), reimp_files[0])
        res = check_svs(ref_design, load_design(target), allow_port_rename=allow_port_rename)
        if cp.returncode == 10 and res.equivalent:
            return SvsResult(False, "Native xschem ERC error (rc=10).", res.device_count_a, res.device_count_b,
                             res.net_count_a, res.net_count_b, ["Native xschem reported ERC failure (rc=10)."])
        return res
    if require_native:
        raise FileNotFoundError("Native 'xschem' binary not found on PATH; cannot perform strict native schematic extraction.")
    extracted = _extract_xschem_sch_design(schematic, design.root.name, module_params=design.root.params)
    return check_svs(ref_design, extracted, allow_port_rename=allow_port_rename)
