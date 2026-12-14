"""Non-invasive Magic/KLayout RC PEX netlist binding and Pre-vs-PEX delta signoff."""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .backend import emit_netlist
from .model import Design

if TYPE_CHECKING:
    from .sim import SimResult, SimRunner

from .measure import (
    measure_ac_response,
    measure_transient_pulse,
    measure_transient_step,
    parse_spec_number,
    resolve_specs,
)

_SUBCKT_START_RE = re.compile(r"^\.subckt\s+(\S+)\b", re.IGNORECASE)
_SUBCKT_END_RE = re.compile(r"^\.ends\b", re.IGNORECASE)


class PexInterfaceError(ValueError):
    """Raised when a PEX replacement .subckt interface fails validation against the schematic."""

    def __init__(self, message: str, *, reason: str, expected_ports: Sequence[str] = (), actual_ports: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.reason, self.expected_ports, self.actual_ports = reason, tuple(expected_ports), tuple(actual_ports)


def _extract_subckt_blocks(spice_text: str, *, strict: bool = False) -> dict[str, tuple[str, list[str]]]:
    """Parse `.subckt <name> ... .ends` blocks keyed by lowercase subcircuit name."""
    blocks: dict[str, tuple[str, list[str]]] = {}
    cur_name: str | None = None
    cur_lines: list[str] = []
    for line in spice_text.splitlines():
        stripped = line.strip()
        m_start = _SUBCKT_START_RE.match(stripped)
        if m_start:
            if strict and cur_name is not None:
                raise PexInterfaceError(f"Unclosed/nested .subckt '{cur_name}'.", reason="malformed_subckt")
            cur_name = m_start.group(1)
            cur_lines = [line]
            continue
        if cur_name is not None:
            cur_lines.append(line)
            if _SUBCKT_END_RE.match(stripped):
                key = cur_name.lower()
                if strict and key in blocks:
                    raise PexInterfaceError(f"Duplicate .subckt definition '{cur_name}'.", reason="duplicate_subckt")
                blocks[key] = (cur_name, cur_lines)
                cur_name = None
                cur_lines = []
        elif strict and _SUBCKT_END_RE.match(stripped):
            raise PexInterfaceError("Stray .ends without matching .subckt.", reason="malformed_subckt")
    if strict and cur_name is not None:
        raise PexInterfaceError(f"Unclosed .subckt '{cur_name}' (missing .ends).", reason="malformed_subckt")
    return blocks


def _parse_subckt_header(lines: Sequence[str], label: str) -> tuple[str, list[str], list[str], int]:
    """Join .subckt continuation lines and split formal ports from parameter declarations."""
    parts = [lines[0].split(";", 1)[0].strip()]
    hdr_cnt = 1
    while hdr_cnt < len(lines) - 1:
        s = lines[hdr_cnt].strip()
        if s.startswith("+"):
            parts.append(s[1:].split(";", 1)[0].strip())
            hdr_cnt += 1
            continue
        break
    tokens = " ".join(parts).split()
    if len(tokens) < 2 or tokens[0].lower() != ".subckt":
        raise PexInterfaceError(f"Malformed {label} .subckt header.", reason="malformed_subckt")
    name, ports, params = tokens[1], [], []
    for idx, tok in enumerate(tokens[2:]):
        if tok.lower() == "params:":
            params.extend(tokens[2 + idx :])
            break
        if "=" in tok:
            params.append(tok)
        else:
            ports.append(tok)
    seen: set[str] = set()
    for p in ports:
        pl = p.lower()
        if pl in seen:
            raise PexInterfaceError(f"Duplicate terminal '{p}' in {label} .subckt '{name}'.", reason="duplicate_ports", expected_ports=ports if label == "schematic" else (), actual_ports=ports if label == "PEX" else ())
        seen.add(pl)
    return name, ports, params, hdr_cnt


def _resolve_pex_ports(sch_ports: Sequence[str], pex_ports: Sequence[str], port_map: Mapping[str, str] | None) -> list[str]:
    """Validate schematic vs. PEX formal terminals and return PEX formals in schematic order."""
    sch_l, pex_l = [p.lower() for p in sch_ports], [p.lower() for p in pex_ports]
    if port_map is None:
        if len(sch_ports) != len(pex_ports):
            raise PexInterfaceError(f"PEX port count mismatch: expected {len(sch_ports)}, got {len(pex_ports)}.", reason="arity_mismatch", expected_ports=sch_ports, actual_ports=pex_ports)
        if sch_l != pex_l:
            reason = "port_order_mismatch" if set(sch_l) == set(pex_l) else "port_name_mismatch"
            raise PexInterfaceError(f"PEX port interface mismatch ({reason}): expected {list(sch_ports)}, got {list(pex_ports)}.", reason=reason, expected_ports=sch_ports, actual_ports=pex_ports)
        return list(pex_ports)
    norm_map: dict[str, str] = {}
    for k, v in port_map.items():
        kl, vl = str(k).strip().lower(), str(v).strip().lower()
        if not kl or not vl or kl in norm_map:
            raise PexInterfaceError("Invalid port_map: empty or duplicate key.", reason="invalid_port_map", expected_ports=sch_ports, actual_ports=pex_ports)
        norm_map[kl] = vl
    if len(sch_ports) != len(pex_ports) or set(norm_map) != set(sch_l) or len(set(norm_map.values())) != len(pex_l) or set(norm_map.values()) != set(pex_l):
        raise PexInterfaceError(f"port_map must be a complete bijection from {list(sch_ports)} to {list(pex_ports)}.", reason="invalid_port_map", expected_ports=sch_ports, actual_ports=pex_ports)
    pex_by_l = {p.lower(): p for p in pex_ports}
    return [pex_by_l[norm_map[s]] for s in sch_l]


def bind_pex_netlist(
    netlist: str, pex_spice_path: str | Path, *, target_subckt: str = "", pex_subckt: str = "", port_map: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Bind a validated Magic/KLayout-extracted RC parasitic `.subckt` into a compiled SPICE netlist."""
    pex_file = Path(pex_spice_path)
    if not pex_file.is_file():
        raise FileNotFoundError(f"PEX netlist not found: '{pex_file}'.")

    pex_blocks = _extract_subckt_blocks(pex_file.read_text(encoding="utf-8"), strict=True)
    if not pex_blocks:
        raise PexInterfaceError(f"No .subckt block found in PEX file '{pex_file}'.", reason="empty_subckt")

    sch_blocks = _extract_subckt_blocks(netlist, strict=True)
    if target_subckt:
        key = target_subckt.strip().lower()
        pex_key = pex_subckt.strip().lower() if pex_subckt else (key if key in pex_blocks else f"{key}_pex")
        if pex_key not in pex_blocks:
            raise PexInterfaceError(
                f"Target subckt '{target_subckt}' not found in PEX file '{pex_file}'.", reason="missing_subckt",
            )
        if key not in sch_blocks:
            raise PexInterfaceError(
                f"Target subckt '{target_subckt}' not found in compiled schematic netlist.", reason="missing_subckt",
            )
        chosen_key = key
    else:
        if pex_subckt.strip():
            raise PexInterfaceError("pex_subckt requires an explicit target_subckt.", reason="missing_subckt")
        matches = [k for k in sch_blocks if k in pex_blocks or f"{k}_pex" in pex_blocks]
        if not matches:
            raise PexInterfaceError(
                f"No matching .subckt between schematic {sorted(sch_blocks)} and PEX {sorted(pex_blocks)}.",
                reason="missing_subckt",
            )
        chosen_key = matches[-1]
        pex_key = chosen_key if chosen_key in pex_blocks else f"{chosen_key}_pex"

    orig_name, raw_pex_lines = pex_blocks[pex_key]
    sch_name, raw_sch_lines = sch_blocks[chosen_key]
    _, sch_ports, _, _ = _parse_subckt_header(raw_sch_lines, "schematic")
    _, pex_ports, pex_params, pex_hdr_cnt = _parse_subckt_header(raw_pex_lines, "PEX")
    body_lines = raw_pex_lines[pex_hdr_cnt:-1]
    if not any(ln.strip() and not ln.strip().startswith("*") for ln in body_lines):
        raise PexInterfaceError(
            f"Empty .subckt body for '{orig_name}' in PEX file '{pex_file}'.",
            reason="empty_subckt", expected_ports=sch_ports, actual_ports=pex_ports,
        )
    ordered_ports = _resolve_pex_ports(sch_ports, pex_ports, port_map)
    new_hdr = " ".join([".subckt", sch_name, *ordered_ports, *pex_params])
    closing = f".ends {sch_name}" if len(raw_pex_lines[-1].strip().split()) > 1 else ".ends"
    pex_lines = [new_hdr, *body_lines, closing]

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
            "ok": self.ok, "module": self.module, "bound_subckt": self.bound_subckt, "pex_path": self.pex_path,
            "simulator": self.simulator, "kind": self.kind, "pre_metrics": self.pre_metrics,
            "pex_metrics": self.pex_metrics, "deltas": self.deltas, "pre_spec_report": self.pre_spec_report,
            "pex_spec_report": self.pex_spec_report, "spec_regressed": self.spec_regressed, "snapshot": self.snapshot,
        }


def _pct_delta(pre: float | None, pex: float | None) -> float | None:
    if pre is None or pex is None or not math.isfinite(pre) or not math.isfinite(pex) or abs(pre) < 1e-30:
        return None
    return round(100.0 * (pex - pre) / abs(pre), 4)


def _abs_delta(pre: float | None, pex: float | None) -> float | None:
    if pre is None or pex is None or not math.isfinite(pre) or not math.isfinite(pex):
        return None
    return round(pex - pre, 6)


def _find_pulse_stimulus(design: Design | None) -> tuple[float, float, float, float] | None:
    """Return (vdd_v, td, tr, pw) if the root module has a vsrc.pulse stimulus."""
    if design is None:
        return None
    for dev in design.root.devices.values():
        if dev.kind == "vsrc" and dev.variant == "pulse":
            v0, _ = parse_spec_number(dev.params.get("v0", "0"))
            v1, _ = parse_spec_number(dev.params.get("v1", "0"))
            td, _ = parse_spec_number(dev.params.get("td", "0"))
            tr, _ = parse_spec_number(dev.params.get("tr", "0"))
            pw, _ = parse_spec_number(dev.params.get("pw", "0"))
            if None not in (v0, v1, td, tr, pw) and abs(float(v1) - float(v0)) > 1e-6 and float(pw) > 0:
                return abs(float(v1) - float(v0)), float(td), float(tr), float(pw)
    return None


def _extract_pex_metrics(
    sim_res: SimResult, runner: SimRunner, *, kind: str, out_node: str, in_node: str = "", clk_node: str = "",
    fs_hz: float = 1.0, design: Design | None = None,
) -> dict[str, float | None]:
    from .measure import (
        measure_dc_power,
        measure_transient_adc,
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
        pulse = _find_pulse_stimulus(design)
        if pulse is not None:
            vdd_v, td, tr_t, pw = pulse
            pm = measure_transient_pulse(rf, out_node, vdd_v=vdd_v, td=td, tr=tr_t, pw=pw)
            meas["slew_rate_v_us"] = pm["slew_rate_v_us"]
            meas["settling_time_s"] = pm["settling_time_s"]
            meas["t_settle_s"] = pm["t_settle_s"]
            meas["overshoot_pct"] = pm["overshoot_pct"]
            meas["swing_v"] = pm["swing_v"]
            meas["swing_ratio"] = pm["swing_ratio"]
            meas["rising_edges"] = float(pm["rising_edges"])
            meas["falling_edges"] = float(pm["falling_edges"])
        else:
            tr = measure_transient_step(rf, out_node)
            meas["slew_rate_v_us"] = tr.slew_rate_v_us
            meas["settling_time_s"] = (tr.settling_time_ns * 1e-9) if tr.settling_time_ns is not None else None
            meas["t_settle_s"] = meas["settling_time_s"]
            meas["overshoot_pct"] = tr.overshoot_pct
    elif k == "adc" and out_node:
        adc = measure_transient_adc(Path(sim_res.raw_path), signal_node=out_node, clk_node=clk_node, fs_hz=fs_hz)
        meas.update(adc.to_spec_measurements())
    p_dc = measure_dc_power(rf)
    if p_dc is not None:
        meas["dc_power_w"] = p_dc
    return meas


def run_pex_delta(
    design: Design, pex_path: str | Path, *, out_node: str, in_node: str = "", kind: str = "ac", pex_subckt: str = "",
    pex_source_subckt: str = "", specs: Sequence[dict[str, Any]] | None = None, simulator: str | SimRunner = "ngspice",
    backend: str = "spice", pdk: str = "sky130", work_dir: str | Path | None = None, timeout_sec: float = 120.0,
    clk_node: str = "", fs_hz: float = 1.0, extra_directives: Sequence[str] = (),
    pex_port_map: Mapping[str, str] | None = None,
) -> PexDeltaReport:
    """Run pre-layout schematic vs. post-layout PEX simulation and emit a FrozenRunSnapshot delta report."""
    from .index import build_design_index
    from .measure import evaluate_specs
    from .sdk import create_frozen_run_snapshot, get_builtin_manifest
    from .sim import _resolve_simulator_runner, run_simulation

    runner, sim_label, _ = _resolve_simulator_runner(simulator)
    base_dir = Path(work_dir) if work_dir else Path.cwd() / ".cktir_sim" / f"{design.root.name}_pex"
    base_dir.mkdir(parents=True, exist_ok=True)

    # Validate PEX binding up front to record bound_subckt cleanly
    compiled = emit_netlist(design, backend=backend)
    _, bound_sub = bind_pex_netlist(compiled, pex_path, target_subckt=pex_subckt, pex_subckt=pex_source_subckt, port_map=pex_port_map)

    pre_res = run_simulation(
        design, mode="full", simulator=simulator, backend=backend, work_dir=base_dir / "pre",
        dc_op_out=base_dir / "pre" / f"{design.root.name}.pre.dc_op.json", timeout_sec=timeout_sec,
        corner_name="pre_layout", extra_directives=extra_directives,
    )
    pex_res = run_simulation(
        design, mode="full", simulator=simulator, backend=backend, work_dir=base_dir / "pex",
        dc_op_out=base_dir / "pex" / f"{design.root.name}.pex.dc_op.json", timeout_sec=timeout_sec,
        corner_name="post_layout_pex", pex_path=pex_path, pex_subckt=pex_subckt,
        pex_source_subckt=pex_source_subckt, pex_port_map=pex_port_map, extra_directives=extra_directives,
    )

    pre_m = _extract_pex_metrics(pre_res, runner, kind=kind, out_node=out_node, in_node=in_node, clk_node=clk_node, fs_hz=fs_hz, design=design)
    pex_m = _extract_pex_metrics(pex_res, runner, kind=kind, out_node=out_node, in_node=in_node, clk_node=clk_node, fs_hz=fs_hz, design=design)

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

    eff_specs = resolve_specs(design.root, specs)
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
        ir_merkle_hash=root_merkle, manifest=manifest, simulator=sim_label,
        solver_options={"pex_subckt": bound_sub, "pex_file": Path(pex_path).name, "kind": kind},
        verdicts={"deltas": deltas, "spec_regressed": spec_regressed, "pre_specs": pre_spec_rep, "pex_specs": pex_spec_rep},
        track_override="process_exact_pex",
    )

    pre_ok = True if pre_spec_rep is None else bool(pre_spec_rep.get("all_passed"))
    pex_ok = True if pex_spec_rep is None else bool(pex_spec_rep.get("all_passed"))
    ok = pre_res.ok and pex_res.ok and pre_ok and pex_ok
    return PexDeltaReport(
        ok=ok, module=design.root.name, bound_subckt=bound_sub, pex_path=str(pex_path), simulator=sim_label,
        kind=kind, pre_metrics=pre_m, pex_metrics=pex_m, deltas=deltas, pre_spec_report=pre_spec_rep,
        pex_spec_report=pex_spec_rep, spec_regressed=spec_regressed, snapshot=snap.to_dict(),
    )
