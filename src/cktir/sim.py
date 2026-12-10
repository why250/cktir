"""Pluggable SimRunner protocol, ngspice/Xyce batch runners, parallel PVT pool, watchdog, and .dc_op.json sidecars."""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .backend import emit_netlist
from .fmt import normalize_eng_number, parse_eng_number
from .model import Design
from .raw_parser import RawFile, extract_dc_op, parse_raw_file

SIMULATOR_ENTRY_POINT_GROUP = "cktir.simulators"
VALID_SIM_MODES = frozenset({"dry-run", "short", "full"})
_TRAN_LINE_RE = re.compile(r"^\.tran\s+(\S+)\s+(\S+)(.*)$", re.IGNORECASE)
_AC_LINE_RE = re.compile(r"^\.ac\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(.*)$", re.IGNORECASE)
_TEMP_LINE_RE = re.compile(r"^\.temp\s+(.+)$", re.IGNORECASE)
_SAVE_LINE_RE = re.compile(r"^\.save\s+(.+)$", re.IGNORECASE)
_SUBCKT_PARAMS_RE = re.compile(r"^(\.subckt\b.*?)\bparams:\s*(.*)$", re.IGNORECASE)
_OPTIONS_LINE_RE = re.compile(r"^\.options?\s+(.+)$", re.IGNORECASE)


class SimulatorNotFoundError(FileNotFoundError):
    """Raised when the requested external simulator binary is not available on PATH."""


@runtime_checkable
class SimRunner(Protocol):
    """Protocol implemented by any CktIR batch circuit simulator runner plugin."""

    name: str
    binary_names: tuple[str, ...]
    netlist_ext: str

    def detect(self) -> str | None:
        """Locate the simulator executable on PATH (or return None if unavailable)."""

    def convergence_flags(
        self,
        *,
        reltol: float | None = None,
        abstol: float | None = None,
        vntol: float | None = None,
        gmin: float | None = None,
        method: str | None = None,
    ) -> tuple[str, ...]:
        """Format simulator-specific convergence option directives."""

    def prepare_netlist(
        self,
        netlist: str,
        *,
        mode: str = "full",
        save_nodes: Sequence[str] | None = None,
        uic: bool = False,
        initial_conditions: Mapping[str, float] | None = None,
        temp_c: float | None = None,
        extra_directives: Sequence[str] = (),
        convergence: Mapping[str, Any] | None = None,
    ) -> str:
        """Rewrite and adapt a compiled SPICE netlist for this simulator."""

    def build_command(
        self,
        binary: str,
        netlist_path: Path,
        raw_path: Path,
        log_path: Path,
        *,
        mpi_ranks: int = 1,
    ) -> list[str]:
        """Construct the OS subprocess invocation argv list."""

    def parse_raw(self, raw_path: Path) -> RawFile:
        """Parse the simulator's waveform output file into a canonical RawFile."""


_SIMULATORS: dict[str, SimRunner] = {}
_SIMULATORS_DISCOVERED = False


def register_simulator(runner: SimRunner) -> None:
    """Register a SimRunner plugin under its lowercase name."""
    _SIMULATORS[runner.name.strip().lower()] = runner


def discover_simulators(*, force: bool = False) -> list[str]:
    """Discover and register external simulator runners declared via Python entry_points."""
    global _SIMULATORS_DISCOVERED
    if _SIMULATORS_DISCOVERED and not force:
        return sorted(_SIMULATORS)
    _SIMULATORS_DISCOVERED = True
    for ep in entry_points(group=SIMULATOR_ENTRY_POINT_GROUP):
        key = ep.name.strip().lower()
        if key in _SIMULATORS and not force:
            continue
        loaded = ep.load()
        runner = loaded() if isinstance(loaded, type) or (callable(loaded) and not hasattr(loaded, "build_command")) else loaded
        register_simulator(runner)
    return sorted(_SIMULATORS)


def get_simulator(name: str) -> SimRunner:
    """Retrieve a registered SimRunner by name (auto-discovering entry_points if needed)."""
    discover_simulators()
    key = name.strip().lower()
    if key not in _SIMULATORS:
        raise KeyError(f"Unknown simulator '{name}'. Available: {sorted(_SIMULATORS)}")
    return _SIMULATORS[key]


def list_simulators() -> list[str]:
    """Return sorted names of registered simulator runners."""
    discover_simulators()
    return sorted(_SIMULATORS)


def detect_simulators() -> dict[str, dict[str, Any]]:
    """Return availability and metadata for all registered simulator runners."""
    discover_simulators()
    out: dict[str, dict[str, Any]] = {}
    for name in sorted(_SIMULATORS):
        runner = _SIMULATORS[name]
        binary = runner.detect()
        out[name] = {
            "available": binary is not None,
            "binary": binary,
            "binary_names": list(runner.binary_names),
            "netlist_ext": runner.netlist_ext,
        }
    return out


def _detect_first_binary(binary_names: Sequence[str]) -> str | None:
    for candidate in binary_names:
        found = shutil.which(candidate)
        if found:
            return found
    return None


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


def _adapt_netlist_for_xyce(netlist: str) -> str:
    """Translate SPICE3/ngspice directives into Xyce-compatible syntax."""
    out_lines: list[str] = []
    for line in netlist.splitlines():
        stripped = line.strip()
        m_temp = _TEMP_LINE_RE.match(stripped)
        if m_temp:
            temp_val = m_temp.group(1).strip().split()[0]
            out_lines.append(f".OPTIONS DEVICE TEMP={temp_val}")
            continue
        m_save = _SAVE_LINE_RE.match(stripped)
        if m_save:
            out_lines.append(f"* [xyce] ignored .save {m_save.group(1).strip()} (captured via -r rawfile)")
            continue
        m_sub = _SUBCKT_PARAMS_RE.match(stripped)
        if m_sub:
            out_lines.append(f"{m_sub.group(1).rstrip()} PARAMS: {m_sub.group(2).strip()}")
            continue
        m_opt = _OPTIONS_LINE_RE.match(stripped)
        if m_opt:
            rest = m_opt.group(1).strip()
            first_tok = rest.split()[0].upper() if rest else ""
            if first_tok not in ("DEVICE", "TIMEINT", "NONLIN", "NONLIN-TRAN", "LINSOL", "OUTPUT", "PARSER"):
                timeint_kv: list[str] = []
                device_kv: list[str] = []
                other_kv: list[str] = []
                for tok in rest.split():
                    k_lower = tok.split("=", 1)[0].lower()
                    if k_lower in ("reltol", "abstol", "method", "maxord"):
                        timeint_kv.append(tok.upper())
                    elif k_lower in ("gmin", "temp", "tnom"):
                        device_kv.append(tok.upper())
                    else:
                        other_kv.append(tok)
                if timeint_kv:
                    out_lines.append(".OPTIONS TIMEINT " + " ".join(timeint_kv))
                if device_kv:
                    out_lines.append(".OPTIONS DEVICE " + " ".join(device_kv))
                if other_kv and not (timeint_kv or device_kv):
                    out_lines.append(line)
                continue
        out_lines.append(line)
    return "\n".join(out_lines) + "\n"


class NgspiceRunner:
    """Built-in ngspice batch simulator runner."""

    name = "ngspice"
    binary_names = ("ngspice",)
    netlist_ext = ".sp"

    def detect(self) -> str | None:
        return _detect_first_binary(self.binary_names)

    def convergence_flags(
        self,
        *,
        reltol: float | None = None,
        abstol: float | None = None,
        vntol: float | None = None,
        gmin: float | None = None,
        method: str | None = None,
    ) -> tuple[str, ...]:
        parts: list[str] = []
        if reltol is not None:
            parts.append(f"reltol={reltol:g}")
        if abstol is not None:
            parts.append(f"abstol={abstol:g}")
        if vntol is not None:
            parts.append(f"vntol={vntol:g}")
        if gmin is not None:
            parts.append(f"gmin={gmin:g}")
        if method:
            parts.append(f"method={method.strip().lower()}")
        return (f".options {' '.join(parts)}",) if parts else ()

    def prepare_netlist(
        self,
        netlist: str,
        *,
        mode: str = "full",
        save_nodes: Sequence[str] | None = None,
        uic: bool = False,
        initial_conditions: Mapping[str, float] | None = None,
        temp_c: float | None = None,
        extra_directives: Sequence[str] = (),
        convergence: Mapping[str, Any] | None = None,
    ) -> str:
        out = _rewrite_netlist_for_short_mode(netlist) if mode == "short" else netlist
        directives = list(extra_directives)
        if convergence:
            directives.extend(
                self.convergence_flags(
                    reltol=convergence.get("reltol"),
                    abstol=convergence.get("abstol"),
                    vntol=convergence.get("vntol"),
                    gmin=convergence.get("gmin"),
                    method=convergence.get("method"),
                )
            )
        if save_nodes or uic or initial_conditions or temp_c is not None or directives:
            out = _inject_sim_directives(
                out,
                save_nodes=save_nodes,
                uic=uic,
                initial_conditions=initial_conditions,
                temp_c=temp_c,
                extra_directives=directives,
            )
        return out

    def build_command(
        self,
        binary: str,
        netlist_path: Path,
        raw_path: Path,
        log_path: Path,
        *,
        mpi_ranks: int = 1,
    ) -> list[str]:
        del mpi_ranks
        return [binary, "-b", "-r", str(raw_path), "-o", str(log_path), str(netlist_path)]

    def parse_raw(self, raw_path: Path) -> RawFile:
        return parse_raw_file(raw_path)


class XyceRunner:
    """Built-in Sandia Xyce parallel SPICE simulator runner (optional MPI support)."""

    name = "xyce"
    binary_names = ("Xyce", "xyce")
    netlist_ext = ".cir"

    def detect(self) -> str | None:
        return _detect_first_binary(self.binary_names)

    def convergence_flags(
        self,
        *,
        reltol: float | None = None,
        abstol: float | None = None,
        vntol: float | None = None,
        gmin: float | None = None,
        method: str | None = None,
    ) -> tuple[str, ...]:
        lines: list[str] = []
        timeint: list[str] = []
        if reltol is not None:
            timeint.append(f"RELTOL={reltol:g}")
        if abstol is not None:
            timeint.append(f"ABSTOL={abstol:g}")
        if method:
            timeint.append(f"METHOD={method.strip().upper()}")
        if timeint:
            lines.append(".OPTIONS TIMEINT " + " ".join(timeint))
        if vntol is not None:
            lines.append(f".OPTIONS NONLIN ABSTOL={vntol:g}")
        if gmin is not None:
            lines.append(f".OPTIONS DEVICE GMIN={gmin:g}")
        return tuple(lines)

    def prepare_netlist(
        self,
        netlist: str,
        *,
        mode: str = "full",
        save_nodes: Sequence[str] | None = None,
        uic: bool = False,
        initial_conditions: Mapping[str, float] | None = None,
        temp_c: float | None = None,
        extra_directives: Sequence[str] = (),
        convergence: Mapping[str, Any] | None = None,
    ) -> str:
        out = _rewrite_netlist_for_short_mode(netlist) if mode == "short" else netlist
        directives = list(extra_directives)
        if convergence:
            directives.extend(
                self.convergence_flags(
                    reltol=convergence.get("reltol"),
                    abstol=convergence.get("abstol"),
                    vntol=convergence.get("vntol"),
                    gmin=convergence.get("gmin"),
                    method=convergence.get("method"),
                )
            )
        if save_nodes or uic or initial_conditions or temp_c is not None or directives:
            out = _inject_sim_directives(
                out,
                save_nodes=save_nodes,
                uic=uic,
                initial_conditions=initial_conditions,
                temp_c=temp_c,
                extra_directives=directives,
            )
        return _adapt_netlist_for_xyce(out)

    def build_command(
        self,
        binary: str,
        netlist_path: Path,
        raw_path: Path,
        log_path: Path,
        *,
        mpi_ranks: int = 1,
    ) -> list[str]:
        base = [binary, "-r", str(raw_path), "-l", str(log_path), str(netlist_path)]
        if mpi_ranks > 1:
            mpirun = shutil.which("mpirun") or "mpirun"
            return [mpirun, "-np", str(int(mpi_ranks)), *base]
        return base

    def parse_raw(self, raw_path: Path) -> RawFile:
        return parse_raw_file(raw_path)


register_simulator(NgspiceRunner())
register_simulator(XyceRunner())


def _resolve_simulator_runner(simulator: str | SimRunner) -> tuple[SimRunner, str, str | None]:
    """Resolve a runner name, custom executable path, or SimRunner instance."""
    if isinstance(simulator, SimRunner):
        return simulator, simulator.name, simulator.detect()
    discover_simulators()
    key = simulator.strip().lower()
    if key in _SIMULATORS:
        runner = _SIMULATORS[key]
        return runner, runner.name, runner.detect()
    # Custom executable path or ad-hoc binary name fallback (SPICE3/ngspice CLI)
    fallback = NgspiceRunner()
    resolved_bin = shutil.which(simulator)
    if resolved_bin is None and os.path.isfile(simulator) and os.access(simulator, os.X_OK):
        resolved_bin = simulator
    return fallback, simulator, resolved_bin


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
    simulator: str | SimRunner = "ngspice",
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
    mpi_ranks: int = 1,
    convergence: Mapping[str, Any] | None = None,
    pex_path: str | Path | None = None,
    pex_subckt: str = "",
) -> SimResult:
    """Compile and optionally execute a progressive batch simulation via any SimRunner with hang watchdog."""
    mode_norm = mode.strip().lower()
    if mode_norm not in VALID_SIM_MODES:
        raise ValueError(f"Unsupported simulation mode '{mode}'. Expected one of {sorted(VALID_SIM_MODES)}.")

    if not design.ok:
        msgs = "; ".join(f"{d.code}: {d.message}" for d in design.diagnostics if d.severity == "error")
        raise ValueError(f"Cannot simulate invalid design: {msgs}")

    runner, sim_label, sim_bin = _resolve_simulator_runner(simulator)

    sim_dir = Path(work_dir) if work_dir else Path.cwd() / ".cktir_sim" / design.root.name
    sim_dir.mkdir(parents=True, exist_ok=True)

    raw_netlist = emit_netlist(design, backend=backend)
    if pex_path is not None:
        raw_netlist, _bound_sub = bind_pex_netlist(raw_netlist, pex_path, target_subckt=pex_subckt)
    netlist = runner.prepare_netlist(
        raw_netlist,
        mode=mode_norm,
        save_nodes=save_nodes,
        uic=uic,
        initial_conditions=initial_conditions,
        temp_c=temp_c,
        extra_directives=extra_directives,
        convergence=convergence,
    )

    netlist_path = sim_dir / f"{design.root.name}.{mode_norm}{runner.netlist_ext}"
    netlist_path.write_text(netlist, encoding="utf-8")

    if mode_norm == "dry-run":
        return SimResult(
            ok=True,
            mode=mode_norm,
            simulator=sim_label,
            module=design.root.name,
            corner=corner_name,
            netlist_path=netlist_path,
            message=f"Dry-run succeeded ({sim_label}): design validated and netlist compiled.",
        )

    if sim_bin is None:
        raise SimulatorNotFoundError(
            f"Simulator binary '{sim_label}' (tried {list(runner.binary_names)}) not found on PATH. "
            f"Install the simulator or run with `--mode dry-run`."
        )

    raw_path = sim_dir / f"{design.root.name}.{mode_norm}.raw"
    log_path = sim_dir / f"{design.root.name}.{mode_norm}.log"
    cmd = runner.build_command(sim_bin, netlist_path, raw_path, log_path, mpi_ranks=mpi_ranks)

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
            simulator=sim_label,
            module=design.root.name,
            corner=corner_name,
            timed_out=True,
            netlist_path=netlist_path,
            raw_path=raw_path if raw_path.is_file() else None,
            log_path=log_path if log_path.is_file() else None,
            return_code=-1,
            message=f"{sim_label} timed out after {timeout_sec}s (killed by hang watchdog).",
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
            simulator=sim_label,
            module=design.root.name,
            corner=corner_name,
            netlist_path=netlist_path,
            raw_path=raw_path if raw_path.is_file() else None,
            log_path=log_path if log_path.is_file() else None,
            return_code=proc.returncode,
            message=f"{sim_label} exited with code {proc.returncode}: {err_tail}".strip(),
        )

    plots: list[str] = []
    dc_op_path: Path | None = None
    dc_nodes: dict[str, float] = {}
    dc_currents: dict[str, float] = {}

    if raw_path.is_file() and raw_path.stat().st_size > 0:
        raw_file = runner.parse_raw(raw_path)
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
                simulator=sim_label,
                mode=mode_norm,
            )

    return SimResult(
        ok=True,
        mode=mode_norm,
        simulator=sim_label,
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
        message=f"Simulation ({mode_norm}, {sim_label}) completed with {len(plots)} plot(s).",
    )


def run_pvt_batch(
    design: Design,
    corners: Sequence[CornerSpec],
    *,
    mode: str = "full",
    simulator: str | SimRunner = "ngspice",
    backend: str = "spice",
    work_dir: str | Path | None = None,
    max_workers: int = 4,
    timeout_sec: float = 60.0,
    save_nodes: Sequence[str] | None = None,
    uic: bool = False,
    mpi_ranks: int = 1,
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
            mpi_ranks=mpi_ranks,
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


@dataclass(frozen=True)
class ParamSpread:
    """Statistical Gaussian spread specification for Monte Carlo parameter perturbation."""

    name: str
    nominal: float
    rel_sigma: float = 0.0
    abs_sigma: float = 0.0


@dataclass(frozen=True)
class MetricStats:
    """Summary statistics across Monte Carlo samples for a single metric."""

    count: int
    mean: float
    std: float
    min_val: float
    max_val: float
    p05: float
    p50: float
    p95: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "mean": round(self.mean, 6),
            "std": round(self.std, 6),
            "min": round(self.min_val, 6),
            "max": round(self.max_val, 6),
            "p05": round(self.p05, 6),
            "p50": round(self.p50, 6),
            "p95": round(self.p95, 6),
        }


@dataclass(frozen=True)
class MonteCarloResult:
    """Aggregated statistical and yield result from parallel Monte Carlo simulator runs."""

    ok: bool
    module: str
    n_runs: int
    completed_runs: int
    seed: int
    yield_passed: int
    yield_pct: float
    metric_stats: dict[str, MetricStats]
    samples: list[dict[str, Any]]
    offset_stats: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.ok,
            "module": self.module,
            "n_runs": self.n_runs,
            "completed_runs": self.completed_runs,
            "seed": self.seed,
            "yield_passed": self.yield_passed,
            "yield_pct": round(self.yield_pct, 2),
            "metric_stats": {k: v.to_dict() for k, v in self.metric_stats.items()},
            "samples": self.samples,
        }
        if self.offset_stats is not None:
            out["offset_stats"] = self.offset_stats
        return out


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _summarize_metric(values: list[float]) -> MetricStats:
    s = sorted(values)
    n = len(s)
    mean = sum(s) / n
    var = sum((x - mean) ** 2 for x in s) / max(1, n - 1) if n > 1 else 0.0
    return MetricStats(
        count=n,
        mean=mean,
        std=math.sqrt(var),
        min_val=s[0],
        max_val=s[-1],
        p05=_percentile(s, 0.05),
        p50=_percentile(s, 0.50),
        p95=_percentile(s, 0.95),
    )


def run_monte_carlo(
    design: Design,
    spreads: Sequence[ParamSpread],
    *,
    n_runs: int = 10,
    seed: int = 42,
    out_node: str = "",
    in_node: str = "",
    dc_node: str = "",
    offset_nodes: tuple[str, str] | None = None,
    specs: Sequence[dict[str, Any]] | None = None,
    mode: str = "full",
    simulator: str | SimRunner = "ngspice",
    backend: str = "spice",
    work_dir: str | Path | None = None,
    max_workers: int = 4,
    timeout_sec: float = 60.0,
    mpi_ranks: int = 1,
) -> MonteCarloResult:
    """Run seeded parallel Monte Carlo simulations with Gaussian parameter spreads and yield estimation."""
    from .measure import evaluate_specs, measure_ac_response, measure_dc_power

    runner, _, _ = _resolve_simulator_runner(simulator)

    rng = random.Random(seed)
    sample_draws: list[dict[str, float]] = []
    for _ in range(n_runs):
        draw: dict[str, float] = {}
        for sp in spreads:
            val = sp.nominal * (1.0 + rng.gauss(0.0, sp.rel_sigma)) + rng.gauss(0.0, sp.abs_sigma)
            if sp.nominal > 0 and val <= 0:
                val = max(sp.nominal * 1e-3, 1e-18)
            draw[sp.name] = val
        sample_draws.append(draw)

    base_dir = Path(work_dir) if work_dir else Path.cwd() / ".cktir_sim" / f"{design.root.name}_mc"
    base_dir.mkdir(parents=True, exist_ok=True)

    def _exec_sample(idx: int, draw: dict[str, float]) -> dict[str, Any]:
        s_dir = base_dir / f"mc_{idx:03d}"
        directives = tuple(f".param {k}={v:.6g}" for k, v in draw.items())
        res = run_simulation(
            design,
            mode=mode,
            simulator=simulator,
            backend=backend,
            work_dir=s_dir,
            timeout_sec=timeout_sec,
            extra_directives=directives,
            corner_name=f"mc_{idx:03d}",
            mpi_ranks=mpi_ranks,
        )
        meas: dict[str, float | None] = {}
        if res.ok and res.raw_path and Path(res.raw_path).is_file():
            rf = runner.parse_raw(Path(res.raw_path))
            if out_node:
                ac = measure_ac_response(rf, out_node, in_node=in_node)
                meas["dc_gain_db"] = ac.dc_gain_db
                meas["bw_3db_hz"] = ac.bw_3db_hz
                meas["ugbw_hz"] = ac.ugbw_hz
                meas["phase_margin_deg"] = ac.phase_margin_deg
            p_dc = measure_dc_power(rf)
            if p_dc is not None:
                meas["dc_power_w"] = p_dc
        if dc_node and res.dc_op_nodes:
            v_dc = res.dc_op_nodes.get(dc_node.strip().lower())
            if v_dc is not None:
                meas[f"v_{dc_node.strip().lower()}"] = float(v_dc)
        if offset_nodes and res.dc_op_nodes:
            vp = res.dc_op_nodes.get(offset_nodes[0].strip().lower())
            vn = res.dc_op_nodes.get(offset_nodes[1].strip().lower())
            if vp is not None and vn is not None:
                meas["v_offset_mv"] = (float(vp) - float(vn)) * 1e3

        passed = res.ok
        if specs:
            verdict = evaluate_specs(specs, meas, run_complete=res.ok)
            passed = bool(verdict.get("all_passed", False))
        return {
            "run": idx,
            "ok": res.ok,
            "passed": passed,
            "params": {k: round(v, 9) for k, v in draw.items()},
            "metrics": {k: round(v, 6) if isinstance(v, (int, float)) else None for k, v in meas.items()},
        }

    workers = max(1, min(max_workers, n_runs or 1))
    samples_by_idx: dict[int, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_exec_sample, i, d): i for i, d in enumerate(sample_draws)}
        for fut in as_completed(futs):
            rec = fut.result()
            samples_by_idx[int(rec["run"])] = rec

    ordered_samples = [samples_by_idx[i] for i in range(n_runs)]
    completed = sum(1 for s in ordered_samples if s["ok"])
    yield_passed = sum(1 for s in ordered_samples if s["passed"])
    yield_pct = (100.0 * yield_passed / n_runs) if n_runs > 0 else 0.0

    metric_buckets: dict[str, list[float]] = {}
    for s in ordered_samples:
        for mk, mv in s["metrics"].items():
            if isinstance(mv, (int, float)) and math.isfinite(mv):
                metric_buckets.setdefault(mk, []).append(float(mv))

    from .measure import compute_mc_offset_stats

    stats = {mk: _summarize_metric(vals) for mk, vals in metric_buckets.items() if vals}
    offset_stats = compute_mc_offset_stats(metric_buckets["v_offset_mv"]) if metric_buckets.get("v_offset_mv") else None
    return MonteCarloResult(
        ok=(completed == n_runs and n_runs > 0),
        module=design.root.name,
        n_runs=n_runs,
        completed_runs=completed,
        seed=seed,
        yield_passed=yield_passed,
        yield_pct=yield_pct,
        metric_stats=stats,
        samples=ordered_samples,
        offset_stats=offset_stats,
    )


_SUBCKT_START_RE = re.compile(r"^\.subckt\s+(\S+)\b", re.IGNORECASE)
_SUBCKT_END_RE = re.compile(r"^\.ends\b", re.IGNORECASE)


def _extract_subckt_blocks(spice_text: str) -> dict[str, tuple[str, list[str]]]:
    """Parse `.subckt <name> ... .ends` blocks keyed by lowercase subcircuit name."""
    blocks: dict[str, tuple[str, list[str]]] = {}
    cur_name: str | None = None
    cur_lines: list[str] = []
    for line in spice_text.splitlines():
        m_start = _SUBCKT_START_RE.match(line.strip())
        if m_start:
            cur_name = m_start.group(1)
            cur_lines = [line]
            continue
        if cur_name is not None:
            cur_lines.append(line)
            if _SUBCKT_END_RE.match(line.strip()):
                blocks[cur_name.lower()] = (cur_name, cur_lines)
                cur_name = None
                cur_lines = []
    return blocks


def bind_pex_netlist(
    netlist: str,
    pex_spice_path: str | Path,
    *,
    target_subckt: str = "",
) -> tuple[str, str]:
    """Bind a Magic/KLayout-extracted RC parasitic `.subckt` into a compiled SPICE netlist without editing IR."""
    pex_file = Path(pex_spice_path)
    if not pex_file.is_file():
        raise FileNotFoundError(f"PEX netlist not found: '{pex_file}'.")

    pex_blocks = _extract_subckt_blocks(pex_file.read_text(encoding="utf-8"))
    if not pex_blocks:
        raise ValueError(f"No .subckt block found in PEX file '{pex_file}'.")

    sch_blocks = _extract_subckt_blocks(netlist)
    if target_subckt:
        key = target_subckt.strip().lower()
        if key not in pex_blocks:
            raise ValueError(f"Target subckt '{target_subckt}' not found in PEX file '{pex_file}'.")
        if key not in sch_blocks:
            raise ValueError(f"Target subckt '{target_subckt}' not found in compiled schematic netlist.")
        chosen_key = key
    else:
        # Prefer the last (top-most DUT) subckt in schematic that also exists in PEX
        matches = [k for k in sch_blocks if k in pex_blocks]
        if not matches:
            raise ValueError(
                f"No matching .subckt between schematic {sorted(sch_blocks)} and PEX {sorted(pex_blocks)}."
            )
        chosen_key = matches[-1]

    orig_name, pex_lines = pex_blocks[chosen_key]
    out_lines: list[str] = []
    skipping = False
    replaced = False
    for line in netlist.splitlines():
        m_start = _SUBCKT_START_RE.match(line.strip())
        if m_start and m_start.group(1).lower() == chosen_key and not replaced:
            out_lines.append(f"* [cktir-pex] bound {orig_name} from {pex_file.name}")
            out_lines.extend(pex_lines)
            skipping = True
            replaced = True
            continue
        if skipping:
            if _SUBCKT_END_RE.match(line.strip()):
                skipping = False
            continue
        out_lines.append(line)

    return "\n".join(out_lines) + "\n", orig_name


@dataclass
class PexDeltaReport:
    """Structured Pre-Layout vs. Post-Layout PEX verification delta report and FrozenRunSnapshot."""

    ok: bool
    module: str
    bound_subckt: str
    pex_path: str
    simulator: str
    kind: str
    pre_metrics: dict[str, float | None]
    pex_metrics: dict[str, float | None]
    deltas: dict[str, float | None]
    pre_spec_report: dict[str, Any] | None = None
    pex_spec_report: dict[str, Any] | None = None
    spec_regressed: bool = False
    snapshot: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "module": self.module,
            "bound_subckt": self.bound_subckt,
            "pex_path": self.pex_path,
            "simulator": self.simulator,
            "kind": self.kind,
            "pre_metrics": self.pre_metrics,
            "pex_metrics": self.pex_metrics,
            "deltas": self.deltas,
            "pre_spec_report": self.pre_spec_report,
            "pex_spec_report": self.pex_spec_report,
            "spec_regressed": self.spec_regressed,
            "snapshot": self.snapshot,
        }


def _pct_delta(pre: float | None, pex: float | None) -> float | None:
    if pre is None or pex is None or not math.isfinite(pre) or not math.isfinite(pex) or abs(pre) < 1e-30:
        return None
    return round(100.0 * (pex - pre) / abs(pre), 4)


def _abs_delta(pre: float | None, pex: float | None) -> float | None:
    if pre is None or pex is None or not math.isfinite(pre) or not math.isfinite(pex):
        return None
    return round(pex - pre, 6)


def _extract_pex_metrics(
    sim_res: SimResult,
    runner: SimRunner,
    *,
    kind: str,
    out_node: str,
    in_node: str = "",
    clk_node: str = "",
    fs_hz: float = 1.0,
) -> dict[str, float | None]:
    from .measure import (
        measure_ac_response,
        measure_dc_power,
        measure_transient_adc,
        measure_transient_step,
    )

    if not sim_res.ok or not sim_res.raw_path or not Path(sim_res.raw_path).is_file():
        return {}
    rf = runner.parse_raw(Path(sim_res.raw_path))
    meas: dict[str, float | None] = {}
    k = kind.strip().lower()
    if k == "ac" and out_node:
        ac = measure_ac_response(rf, out_node, in_node=in_node)
        meas["dc_gain_db"] = ac.dc_gain_db
        meas["bw_3db_hz"] = ac.bw_3db_hz
        meas["ugbw_hz"] = ac.ugbw_hz
        meas["phase_margin_deg"] = ac.phase_margin_deg
    elif k == "tran" and out_node:
        tr = measure_transient_step(rf, out_node)
        meas["slew_rate_v_us"] = tr.slew_rate_v_us
        meas["settling_time_s"] = tr.settling_time_s
        meas["overshoot_pct"] = tr.overshoot_pct
    elif k == "adc" and out_node:
        adc = measure_transient_adc(Path(sim_res.raw_path), signal_node=out_node, clk_node=clk_node, fs_hz=fs_hz)
        meas.update(adc.to_spec_measurements())
    p_dc = measure_dc_power(rf)
    if p_dc is not None:
        meas["dc_power_w"] = p_dc
    return meas


def run_pex_delta(
    design: Design,
    pex_path: str | Path,
    *,
    out_node: str,
    in_node: str = "",
    kind: str = "ac",
    pex_subckt: str = "",
    specs: Sequence[dict[str, Any]] | None = None,
    simulator: str | SimRunner = "ngspice",
    backend: str = "spice",
    pdk: str = "sky130",
    work_dir: str | Path | None = None,
    timeout_sec: float = 120.0,
    clk_node: str = "",
    fs_hz: float = 1.0,
) -> PexDeltaReport:
    """Run pre-layout schematic vs. post-layout PEX simulation and emit a FrozenRunSnapshot delta report."""
    from .index import build_design_index
    from .measure import evaluate_specs
    from .sdk import create_frozen_run_snapshot, get_builtin_manifest

    runner, sim_label, _ = _resolve_simulator_runner(simulator)
    base_dir = Path(work_dir) if work_dir else Path.cwd() / ".cktir_sim" / f"{design.root.name}_pex"
    base_dir.mkdir(parents=True, exist_ok=True)

    # Validate PEX binding up front to record bound_subckt cleanly
    compiled = emit_netlist(design, backend=backend)
    _, bound_sub = bind_pex_netlist(compiled, pex_path, target_subckt=pex_subckt)

    pre_res = run_simulation(
        design,
        mode="full",
        simulator=simulator,
        backend=backend,
        work_dir=base_dir / "pre",
        dc_op_out=base_dir / "pre" / f"{design.root.name}.pre.dc_op.json",
        timeout_sec=timeout_sec,
        corner_name="pre_layout",
    )
    pex_res = run_simulation(
        design,
        mode="full",
        simulator=simulator,
        backend=backend,
        work_dir=base_dir / "pex",
        dc_op_out=base_dir / "pex" / f"{design.root.name}.pex.dc_op.json",
        timeout_sec=timeout_sec,
        corner_name="post_layout_pex",
        pex_path=pex_path,
        pex_subckt=bound_sub,
    )

    pre_m = _extract_pex_metrics(pre_res, runner, kind=kind, out_node=out_node, in_node=in_node, clk_node=clk_node, fs_hz=fs_hz)
    pex_m = _extract_pex_metrics(pex_res, runner, kind=kind, out_node=out_node, in_node=in_node, clk_node=clk_node, fs_hz=fs_hz)

    deltas: dict[str, float | None] = {}
    if kind.strip().lower() == "ac":
        deltas["delta_gain_db"] = _abs_delta(pre_m.get("dc_gain_db"), pex_m.get("dc_gain_db"))
        deltas["delta_ugbw_pct"] = _pct_delta(pre_m.get("ugbw_hz"), pex_m.get("ugbw_hz"))
        deltas["delta_bw_pct"] = _pct_delta(pre_m.get("bw_3db_hz"), pex_m.get("bw_3db_hz"))
        deltas["delta_pm_deg"] = _abs_delta(pre_m.get("phase_margin_deg"), pex_m.get("phase_margin_deg"))
    elif kind.strip().lower() == "tran":
        deltas["delta_slew_rate_pct"] = _pct_delta(pre_m.get("slew_rate_v_us"), pex_m.get("slew_rate_v_us"))
        deltas["delta_settling_pct"] = _pct_delta(pre_m.get("settling_time_s"), pex_m.get("settling_time_s"))
        deltas["delta_overshoot_pct"] = _abs_delta(pre_m.get("overshoot_pct"), pex_m.get("overshoot_pct"))
    elif kind.strip().lower() == "adc":
        deltas["delta_enob_bits"] = _abs_delta(pre_m.get("enob"), pex_m.get("enob"))
        deltas["delta_sndr_db"] = _abs_delta(pre_m.get("sndr_db"), pex_m.get("sndr_db"))
        deltas["delta_sfdr_db"] = _abs_delta(pre_m.get("sfdr_db"), pex_m.get("sfdr_db"))
    deltas["delta_power_pct"] = _pct_delta(pre_m.get("dc_power_w"), pex_m.get("dc_power_w"))

    eff_specs = list(specs) if specs is not None else list(getattr(design.root, "specs", []) or [])
    pre_spec_rep = evaluate_specs(eff_specs, pre_m, run_complete=pre_res.ok) if eff_specs else None
    pex_spec_rep = evaluate_specs(eff_specs, pex_m, run_complete=pex_res.ok) if eff_specs else None
    spec_regressed = bool(
        pre_spec_rep
        and pex_spec_rep
        and pre_spec_rep.get("all_passed")
        and not pex_spec_rep.get("all_passed")
    )

    idx_entries = build_design_index(design)
    root_merkle = next((e.merkle_hash for e in idx_entries if e.name == design.root.name), "unknown")
    manifest = get_builtin_manifest(pdk)
    snap = create_frozen_run_snapshot(
        ir_merkle_hash=root_merkle,
        manifest=manifest,
        simulator=sim_label,
        solver_options={"pex_subckt": bound_sub, "pex_file": Path(pex_path).name, "kind": kind},
        verdicts={
            "deltas": deltas,
            "spec_regressed": spec_regressed,
            "pex_specs": pex_spec_rep,
        },
        track_override="process_exact_pex",
    )

    ok = pre_res.ok and pex_res.ok and (True if pex_spec_rep is None else bool(pex_spec_rep.get("all_passed")))
    return PexDeltaReport(
        ok=ok,
        module=design.root.name,
        bound_subckt=bound_sub,
        pex_path=str(pex_path),
        simulator=sim_label,
        kind=kind,
        pre_metrics=pre_m,
        pex_metrics=pex_m,
        deltas=deltas,
        pre_spec_report=pre_spec_rep,
        pex_spec_report=pex_spec_rep,
        spec_regressed=spec_regressed,
        snapshot=snap.to_dict(),
    )
