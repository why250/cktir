"""Progressive ngspice batch runner, parallel PVT worker pool, watchdog, and .dc_op.json sidecars."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .backend import emit_netlist
from .fmt import normalize_eng_number, parse_eng_number
from .model import Design
from .raw_parser import RawFile, extract_dc_op, parse_raw_file

VALID_SIM_MODES = frozenset({"dry-run", "short", "full"})
_TRAN_LINE_RE = re.compile(r"^\.tran\s+(\S+)\s+(\S+)(.*)$", re.IGNORECASE)
_AC_LINE_RE = re.compile(r"^\.ac\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(.*)$", re.IGNORECASE)


class SimulatorNotFoundError(FileNotFoundError):
    """Raised when the requested external simulator binary is not available on PATH."""


@dataclass(frozen=True)
class CornerSpec:
    """Single PVT / corner simulation specification for parallel batch execution."""

    name: str
    temp_c: float = 27.0
    vdd_scale: float = 1.0
    corner: str = "tt"
    extra_directives: tuple[str, ...] = ()


@dataclass
class SimResult:
    """Structured outcome of a CktIR batch simulation run."""

    ok: bool
    mode: str
    simulator: str
    module: str
    netlist_path: Path
    raw_path: Path | None = None
    log_path: Path | None = None
    dc_op_path: Path | None = None
    return_code: int = 0
    plots: list[str] = field(default_factory=list)
    dc_op_nodes: dict[str, float] = field(default_factory=dict)
    dc_op_currents: dict[str, float] = field(default_factory=dict)
    message: str = ""
    corner: str = "nominal"
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "mode": self.mode,
            "simulator": self.simulator,
            "module": self.module,
            "corner": self.corner,
            "timed_out": self.timed_out,
            "netlist_path": str(self.netlist_path),
            "raw_path": str(self.raw_path) if self.raw_path else None,
            "log_path": str(self.log_path) if self.log_path else None,
            "dc_op_path": str(self.dc_op_path) if self.dc_op_path else None,
            "return_code": self.return_code,
            "plots": self.plots,
            "dc_op_nodes": self.dc_op_nodes,
            "dc_op_currents": self.dc_op_currents,
            "message": self.message,
        }


@dataclass
class BatchSimResult:
    """Aggregated outcome of a parallel multi-corner PVT simulation pool."""

    ok: bool
    module: str
    total_corners: int
    passed_corners: int
    failed_corners: int
    results: dict[str, SimResult] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "module": self.module,
            "total_corners": self.total_corners,
            "passed_corners": self.passed_corners,
            "failed_corners": self.failed_corners,
            "corners": {
                cname: {
                    "ok": r.ok,
                    "return_code": r.return_code,
                    "timed_out": r.timed_out,
                    "plots": r.plots,
                    "raw_path": str(r.raw_path) if r.raw_path else None,
                    "message": r.message,
                }
                for cname, r in self.results.items()
            },
        }


def _rewrite_netlist_for_short_mode(netlist: str) -> str:
    """Scale down heavy transient/AC sweeps for millisecond convergence smoke checks."""
    out_lines: list[str] = []
    for line in netlist.splitlines():
        stripped = line.strip()
        m_tran = _TRAN_LINE_RE.match(stripped)
        if m_tran:
            step_s, stop_s, rest = m_tran.group(1), m_tran.group(2), m_tran.group(3)
            step_v = parse_eng_number(step_s)
            stop_v = parse_eng_number(stop_s)
            if step_v is not None and stop_v is not None and step_v > 0:
                short_stop = min(stop_v, step_v * 20.0)
                out_lines.append(f".tran {step_s} {normalize_eng_number(repr(short_stop))}{rest}")
                continue
        m_ac = _AC_LINE_RE.match(stripped)
        if m_ac:
            sweep, pts_s, start_s, stop_s, rest = m_ac.groups()
            try:
                pts = min(int(pts_s), 5)
                out_lines.append(f".ac {sweep} {pts} {start_s} {stop_s}{rest}")
                continue
            except ValueError:
                pass
        out_lines.append(line)
    return "\n".join(out_lines) + "\n"


def _inject_sim_directives(
    netlist: str,
    *,
    save_nodes: Sequence[str] | None = None,
    uic: bool = False,
    initial_conditions: Mapping[str, float] | None = None,
    temp_c: float | None = None,
    extra_directives: Sequence[str] = (),
) -> str:
    """Inject .temp, .save allowlists, .ic conditions, and tran uic cleanly before .end."""
    directives: list[str] = []
    if temp_c is not None:
        directives.append(f".temp {temp_c:g}")
    if save_nodes:
        save_tokens = [n if "(" in n or "@" in n else f"v({n})" for n in save_nodes]
        directives.append(".save " + " ".join(save_tokens))
    if initial_conditions:
        ic_tokens = [f"v({node})={val:g}" for node, val in initial_conditions.items()]
        directives.append(".ic " + " ".join(ic_tokens))
    directives.extend(d.strip() for d in extra_directives if d.strip())

    out_lines: list[str] = []
    inserted = False
    for line in netlist.splitlines():
        stripped = line.strip()
        if uic and _TRAN_LINE_RE.match(stripped) and "uic" not in stripped.lower().split():
            line = f"{line} uic"
        if stripped.lower() == ".end" and not inserted:
            out_lines.extend(directives)
            inserted = True
        out_lines.append(line)
    if not inserted and directives:
        out_lines.extend(directives)
    return "\n".join(out_lines) + "\n"


def _design_source_sha256(design: Design) -> str:
    h = hashlib.sha256()
    for name in sorted(design.modules):
        mod = design.modules[name]
        h.update(name.encode("utf-8"))
        if mod.source_path and mod.source_path.is_file():
            h.update(mod.source_path.read_bytes())
    return h.hexdigest()


def write_dc_op_sidecar(
    design: Design,
    raw_file: RawFile,
    out_path: str | Path,
    *,
    simulator: str = "ngspice",
    mode: str = "full",
) -> tuple[Path, dict[str, float], dict[str, float]]:
    """Write a non-invasive <module>.dc_op.json sidecar without touching source .ckt.json."""
    nodes, currents = extract_dc_op(raw_file)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "$schema": "cktir/dc_op/v0.1",
        "module": design.root.name,
        "simulator": simulator,
        "mode": mode,
        "source_sha256": _design_source_sha256(design),
        "nodes": nodes,
        "currents": currents,
    }
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target, nodes, currents


def run_simulation(
    design: Design,
    *,
    mode: str = "full",
    simulator: str = "ngspice",
    backend: str = "spice",
    work_dir: str | Path | None = None,
    dc_op_out: str | Path | None = None,
    timeout_sec: float = 120.0,
    save_nodes: Sequence[str] | None = None,
    uic: bool = False,
    initial_conditions: Mapping[str, float] | None = None,
    temp_c: float | None = None,
    extra_directives: Sequence[str] = (),
    corner_name: str = "nominal",
) -> SimResult:
    """Compile and optionally execute a progressive batch simulation via ngspice with hang watchdog."""
    mode_norm = mode.strip().lower()
    if mode_norm not in VALID_SIM_MODES:
        raise ValueError(f"Unsupported simulation mode '{mode}'. Expected one of {sorted(VALID_SIM_MODES)}.")

    if not design.ok:
        msgs = "; ".join(f"{d.code}: {d.message}" for d in design.diagnostics if d.severity == "error")
        raise ValueError(f"Cannot simulate invalid design: {msgs}")

    sim_dir = Path(work_dir) if work_dir else Path.cwd() / ".cktir_sim" / design.root.name
    sim_dir.mkdir(parents=True, exist_ok=True)

    netlist = emit_netlist(design, backend=backend)
    if mode_norm == "short":
        netlist = _rewrite_netlist_for_short_mode(netlist)
    if save_nodes or uic or initial_conditions or temp_c is not None or extra_directives:
        netlist = _inject_sim_directives(
            netlist,
            save_nodes=save_nodes,
            uic=uic,
            initial_conditions=initial_conditions,
            temp_c=temp_c,
            extra_directives=extra_directives,
        )

    netlist_path = sim_dir / f"{design.root.name}.{mode_norm}.sp"
    netlist_path.write_text(netlist, encoding="utf-8")

    if mode_norm == "dry-run":
        return SimResult(
            ok=True,
            mode=mode_norm,
            simulator=simulator,
            module=design.root.name,
            corner=corner_name,
            netlist_path=netlist_path,
            message="Dry-run succeeded: design validated and netlist compiled.",
        )

    sim_bin = shutil.which(simulator)
    if sim_bin is None:
        raise SimulatorNotFoundError(
            f"Simulator binary '{simulator}' not found on PATH. "
            f"Install ngspice (e.g. `apt install ngspice` / `brew install ngspice`) or run with `--mode dry-run`."
        )

    raw_path = sim_dir / f"{design.root.name}.{mode_norm}.raw"
    log_path = sim_dir / f"{design.root.name}.{mode_norm}.log"
    cmd = [sim_bin, "-b", "-r", str(raw_path), "-o", str(log_path), str(netlist_path)]

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(sim_dir),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return SimResult(
            ok=False,
            mode=mode_norm,
            simulator=simulator,
            module=design.root.name,
            corner=corner_name,
            timed_out=True,
            netlist_path=netlist_path,
            raw_path=raw_path if raw_path.is_file() else None,
            log_path=log_path if log_path.is_file() else None,
            return_code=-1,
            message=f"{simulator} timed out after {timeout_sec}s (killed by hang watchdog).",
        )

    if proc.returncode != 0:
        log_tail = ""
        if log_path.is_file():
            log_tail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-600:]
        proc_tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        err_tail = log_tail or proc_tail
        return SimResult(
            ok=False,
            mode=mode_norm,
            simulator=simulator,
            module=design.root.name,
            corner=corner_name,
            netlist_path=netlist_path,
            raw_path=raw_path if raw_path.is_file() else None,
            log_path=log_path if log_path.is_file() else None,
            return_code=proc.returncode,
            message=f"{simulator} exited with code {proc.returncode}: {err_tail}".strip(),
        )

    plots: list[str] = []
    dc_op_path: Path | None = None
    dc_nodes: dict[str, float] = {}
    dc_currents: dict[str, float] = {}

    if raw_path.is_file() and raw_path.stat().st_size > 0:
        raw_file = parse_raw_file(raw_path)
        plots = [p.plotname for p in raw_file.plots]
        nodes_check, currents_check = extract_dc_op(raw_file)
        if nodes_check or currents_check:
            sidecar_target = (
                Path(dc_op_out)
                if dc_op_out
                else (
                    design.root.source_path.with_suffix("").with_suffix(".dc_op.json")
                    if design.root.source_path
                    else sim_dir / f"{design.root.name}.dc_op.json"
                )
            )
            dc_op_path, dc_nodes, dc_currents = write_dc_op_sidecar(
                design,
                raw_file,
                sidecar_target,
                simulator=simulator,
                mode=mode_norm,
            )

    return SimResult(
        ok=True,
        mode=mode_norm,
        simulator=simulator,
        module=design.root.name,
        corner=corner_name,
        netlist_path=netlist_path,
        raw_path=raw_path if raw_path.is_file() else None,
        log_path=log_path if log_path.is_file() else None,
        dc_op_path=dc_op_path,
        return_code=0,
        plots=plots,
        dc_op_nodes=dc_nodes,
        dc_op_currents=dc_currents,
        message=f"Simulation ({mode_norm}) completed with {len(plots)} plot(s).",
    )


def run_pvt_batch(
    design: Design,
    corners: Sequence[CornerSpec],
    *,
    mode: str = "full",
    simulator: str = "ngspice",
    backend: str = "spice",
    work_dir: str | Path | None = None,
    max_workers: int = 4,
    timeout_sec: float = 60.0,
    save_nodes: Sequence[str] | None = None,
    uic: bool = False,
) -> BatchSimResult:
    """Execute multiple PVT/corner simulations concurrently across isolated OS subprocesses."""
    base_dir = Path(work_dir) if work_dir else Path.cwd() / ".cktir_sim" / f"{design.root.name}_pvt"
    base_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, SimResult] = {}

    def _run_one(spec: CornerSpec) -> tuple[str, SimResult]:
        c_dir = base_dir / spec.name
        res = run_simulation(
            design,
            mode=mode,
            simulator=simulator,
            backend=backend,
            work_dir=c_dir,
            dc_op_out=c_dir / f"{design.root.name}.{spec.name}.dc_op.json",
            timeout_sec=timeout_sec,
            save_nodes=save_nodes,
            uic=uic,
            temp_c=spec.temp_c,
            extra_directives=spec.extra_directives,
            corner_name=spec.name,
        )
        return spec.name, res

    workers = max(1, min(max_workers, len(corners) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_run_one, spec) for spec in corners]
        for fut in as_completed(futs):
            cname, res = fut.result()
            results[cname] = res

    ordered = {spec.name: results[spec.name] for spec in corners}
    passed = sum(1 for r in ordered.values() if r.ok)
    failed = len(ordered) - passed
    return BatchSimResult(
        ok=(failed == 0 and len(ordered) > 0),
        module=design.root.name,
        total_corners=len(ordered),
        passed_corners=passed,
        failed_corners=failed,
        results=ordered,
    )
