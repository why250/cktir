"""3-tier interoperability fidelity contract (L1/L2/L3) and Compatibility Matrix runner."""
from __future__ import annotations

import math
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .backend import get_backend
from .import_spice import import_spice_file
from .model import Design
from .parser import load_design
from .svs import check_svs


@dataclass(frozen=True)
class FidelityReport:
    """3-tier interoperability fidelity verdict for a (frontend -> cktir -> backend) pair."""

    source_frontend: str
    target_backend: str
    design_name: str
    l1_topology_svs: bool | None
    l2_electrical_parity: bool | None
    l3_project_ready: bool | None
    tier: str
    details: str = ""
    l2_reason: str = "unknown"

    def to_dict(self, *, include_evidence: bool = False) -> dict[str, Any]:
        """Serialize report; omit l2_reason by default (direct dataclasses.asdict includes it)."""
        data = asdict(self)
        if not include_evidence:
            data.pop("l2_reason", None)
        return data


def _check_kicad_net_l1(design: Design, net_file: Path) -> bool:
    net_text = net_file.read_text(encoding="utf-8")
    net_map: dict[str, set[tuple[str, str]]] = {}
    for m in re.finditer(r'\(net \(code "\d+"\) \(name "([^"]+)"\) ([^\n]+)\)', net_text):
        nname, body = m.group(1), m.group(2)
        net_map[nname] = set(re.findall(r'\(node \(ref "([^"]+)"\) \(pin "([^"]+)"\)\)', body))
    expected: dict[str, set[tuple[str, str]]] = {}
    for dev in design.root.devices.values():
        for pin, net in dev.pins.items():
            expected.setdefault(net, set()).add((dev.ref, pin))
    return net_map == expected


def _compare_dc(reference: Mapping[str, float], candidate: Mapping[str, float]) -> tuple[bool, str]:
    """Compare candidate DC node voltages against complete finite reference coverage (<1% error)."""
    if not reference or not candidate:
        return False, "empty_dc"
    if any(node not in candidate for node in reference):
        return False, "missing_node"
    if any(not (math.isfinite(a) and math.isfinite(candidate[node])) for node, a in reference.items()):
        return False, "nonfinite"
    for node, a in reference.items():
        if abs(a - candidate[node]) / max(abs(a), 1e-6) >= 0.01:
            return False, "mismatch"
    return True, "match"


def _eval_l2_spice_parity(design: Design, reimported: Design, work_dir: Path) -> tuple[bool | None, str]:
    if design.root.kind != "testbench":
        return None, "not_testbench"
    if shutil.which("ngspice") is None:
        return None, "ngspice_unavailable"
    from .sim import run_simulation

    res_a = run_simulation(design, mode="short", work_dir=work_dir / "sim_a")
    res_b = run_simulation(reimported, mode="short", work_dir=work_dir / "sim_b")
    if not (res_a.ok and res_b.ok):
        return False, "simulation_failed"
    return _compare_dc(res_a.dc_op_nodes, res_b.dc_op_nodes)


def evaluate_interop_pair(
    design: Design, backend_name: str, work_dir: Path, *, frontend_name: str = "spice", run_l2: bool = False,
) -> FidelityReport:
    """Evaluate L1 (SVS topology), optional L2 (<1% DC parity), and L3 (project readiness) for a backend."""
    pair_dir = work_dir / f"{frontend_name}_to_{backend_name}"
    pair_dir.mkdir(parents=True, exist_ok=True)
    backend = get_backend(backend_name)

    written: list[Path] = []
    if hasattr(backend, "materialize"):
        written = list(backend.materialize(design, pair_dir))
    else:
        sp = pair_dir / f"{design.root.name}.sp"
        sp.write_text(backend.emit_netlist(design), encoding="utf-8")
        written = [sp]

    l1_ok = False
    l2_ok: bool | None = None
    l2_reason = "not_requested"
    l3_ok: bool | None = None
    details = ""
    reimported: Design | None = None

    if backend_name == "kicad":
        net_f = next((p for p in written if p.suffix == ".net"), None)
        sch_f = next((p for p in written if p.suffix == ".kicad_sch"), None)
        l1_ok = bool(net_f and _check_kicad_net_l1(design, net_f))
        l3_ok = bool(net_f and sch_f)
    else:
        sp_f = next((p for p in written if p.suffix in (".sp", ".spice", ".cir")), None)
        if sp_f is not None:
            reimp_files = import_spice_file(sp_f, pair_dir / "reimp")
            if reimp_files:
                target = next((f for f in reimp_files if f.stem.startswith(design.root.name.lower())), reimp_files[0])
                reimported = load_design(target)
                svs = check_svs(design, reimported, allow_port_rename=True)
                l1_ok = svs.equivalent
                details = svs.summary
        if backend_name == "xschem":
            names = {p.name for p in written}
            has_syms = all(f"{m}.sym" in names for m in design.modules if m != design.root.name)
            l3_ok = bool(f"{design.root.name}.sch" in names and "xschemrc" in names and has_syms)
        elif backend_name == "ltspice":
            l3_ok = any(p.suffix == ".asc" for p in written)

    if not run_l2:
        l2_ok, l2_reason = None, "not_requested"
    elif not l1_ok:
        l2_ok, l2_reason = None, "topology_failed"
    elif reimported is None:
        l2_ok, l2_reason = None, "no_reimport"
    else:
        l2_ok, l2_reason = _eval_l2_spice_parity(design, reimported, pair_dir)

    if not l1_ok:
        tier = "FAIL"
    elif l3_ok is True and l2_ok is not False:
        tier = "L3"
    elif l2_ok is True:
        tier = "L2"
    else:
        tier = "L1"

    return FidelityReport(
        source_frontend=frontend_name, target_backend=backend_name, design_name=design.root.name,
        l1_topology_svs=l1_ok, l2_electrical_parity=l2_ok, l3_project_ready=l3_ok, tier=tier,
        details=details, l2_reason=l2_reason,
    )


def run_interop_matrix(
    design: Design, backends: Sequence[str], work_dir: Path, *, frontend_name: str = "spice", run_l2: bool = False,
) -> list[FidelityReport]:
    """Run evaluate_interop_pair across a sequence of target backends."""
    return [evaluate_interop_pair(design, b, work_dir, frontend_name=frontend_name, run_l2=run_l2) for b in backends]


def format_matrix_markdown(reports: Sequence[FidelityReport]) -> str:
    """Format FidelityReport entries into a Markdown Compatibility Matrix."""
    lines = [
        "| Frontend | Backend | Design | L1 (SVS) | DC | L3 (Project) | Tier |",
        "|---|---|---|---|---|---|---|",
    ]
    fmt = lambda v: "PASS" if v is True else ("FAIL" if v is False else "N/A")  # noqa: E731
    for r in reports:
        lines.append(
            f"| `{r.source_frontend}` | `{r.target_backend}` | `{r.design_name}` | "
            f"{fmt(r.l1_topology_svs)} | {fmt(r.l2_electrical_parity)} ({r.l2_reason}) | "
            f"{fmt(r.l3_project_ready)} | **{r.tier}** |"
        )
    lines.append("")
    lines.append("> Note: L3 checks project artifacts and can coexist with skipped DC (`N/A`).")
    return "\n".join(lines) + "\n"
