"""Offline & containerized live open-PDK electrical/PEX signoff runner (v3.3.0)."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from cktir.backend import emit_netlist
from cktir.parser import load_design
from cktir.sdk import create_frozen_run_snapshot, get_builtin_manifest
from cktir.sim import bind_pex_netlist, run_pex_delta, run_simulation

TB_ROOT = Path(__file__).resolve().parent / "testbenches"
NL_ROOT = Path(__file__).resolve().parent / "netlists"

SIGNOFF_CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "gf180_inv1",
        "pdk": "gf180mcu",
        "tb": "gf180_inv1_signoff_tb.ckt.json",
        "pex": "gf180_inv1_pex.spice",
        "pex_subckt": "inv1",
        "kind": "tran",
        "out_node": "vout",
        "pdk_libs": (
            ("gf180mcuD/libs.tech/ngspice/design.ngspice", None),
            ("gf180mcuD/libs.tech/ngspice/sm141064.ngspice", "typical"),
        ),
        "spiceinit_rel": "",
    },
    {
        "id": "ihp_inv_pex",
        "pdk": "ihp_sg13g2",
        "tb": "ihp_inv_pex_signoff_tb.ckt.json",
        "pex": "",
        "pex_subckt": "",
        "kind": "tran",
        "out_node": "vout",
        "pdk_libs": (
            ("ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib", "mos_tt"),
        ),
        "spiceinit_rel": "ihp-sg13g2/libs.tech/ngspice/.spiceinit",
    },
    {
        "id": "sky130_opamp_cascode",
        "pdk": "sky130",
        "tb": "sky130_opamp_cascode_signoff_tb.ckt.json",
        "pex": "",
        "pex_subckt": "",
        "kind": "ac",
        "out_node": "out",
        "pdk_libs": (
            ("sky130A/libs.tech/ngspice/sky130.lib.spice", "tt"),
        ),
        "spiceinit_rel": "sky130A/libs.tech/ngspice/spinit",
    },
)


def _find_pdk_root() -> Path | None:
    for cand in (os.environ.get("PDK_ROOT", "").strip(), "/foss/pdks"):
        if cand and Path(cand).is_dir():
            return Path(cand)
    return None


def _resolve_pdk_directives(pdk_libs: tuple[tuple[str, str | None], ...]) -> tuple[str, ...] | None:
    root = _find_pdk_root()
    if root is None:
        return None
    directives: list[str] = []
    for rel_path, corner in pdk_libs:
        full = root / rel_path
        if not full.is_file():
            return None
        if corner:
            directives.append(f'.lib "{full}" {corner}')
        else:
            directives.append(f'.include "{full}"')
    return tuple(directives)



def _stage_spiceinit(dest_dir: Path, rel_path: str) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    root = _find_pdk_root()
    lines: list[str] = []
    if root and rel_path:
        src = root / rel_path
        if src.is_file():
            raw = src.read_text(encoding="utf-8", errors="replace")
            # Expand $PDK_ROOT if present in spinit/.spiceinit
            raw = raw.replace("$PDK_ROOT", str(root)).replace("${PDK_ROOT}", str(root))
            lines.append(raw.rstrip())
    if not lines:
        lines.append("set ngbehavior=hsa\nset ng_nomodcheck")
    (dest_dir / ".spiceinit").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _collect_log_tail(work_dir: Path) -> str:
    parts: list[str] = []
    for lf in sorted(work_dir.rglob("*.log")):
        parts.append(f"--- {lf.relative_to(work_dir)} ---\n" + lf.read_text(encoding="utf-8", errors="replace")[-1200:])
    return "\n".join(parts)


def _ngspice_version() -> str:
    try:
        cp = subprocess.run(["ngspice", "--version"], capture_output=True, text=True, timeout=5)
        for ln in (cp.stdout + "\n" + cp.stderr).splitlines():
            if "ngspice" in ln.lower() and any(ch.isdigit() for ch in ln):
                return ln.strip()[:80]
    except Exception:
        pass
    return "container"


def run_signoff(*, live_pdk: bool = False, strict_live: bool = False, out_dir: Path | None = None) -> dict[str, Any]:
    out = out_dir or Path("/tmp/cktir_pdk_signoff")
    out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    all_ok = True
    ng_ver = _ngspice_version() if (live_pdk and shutil.which("ngspice")) else "offline"

    for case in SIGNOFF_CASES:
        tb_path = TB_ROOT / case["tb"]
        design = load_design(tb_path)
        netlist = emit_netlist(design, backend="spice") if design.ok else ""
        pex_bound = False
        bound_subckt = ""
        if design.ok and case["pex"]:
            pex_path = NL_ROOT / case["pex"]
            _bound_sp, bound_subckt = bind_pex_netlist(netlist, pex_path, target_subckt=case["pex_subckt"])
            pex_bound = bool(bound_subckt)

        rec: dict[str, Any] = {
            "id": case["id"],
            "pdk": case["pdk"],
            "erc_ok": bool(design.ok),
            "netlist_lines": len(netlist.splitlines()),
            "pex_bound": pex_bound,
            "bound_subckt": bound_subckt,
            "live_status": "offline-verified",
        }

        if live_pdk and design.ok:
            directives = _resolve_pdk_directives(case["pdk_libs"])
            if shutil.which("ngspice") is None or not directives:
                rec["live_status"] = "skipped-missing-pdk-or-ngspice"
                if strict_live:
                    all_ok = False
            else:
                case_work = out / case["id"]
                if case["pex"]:
                    _stage_spiceinit(case_work / "pre", case.get("spiceinit_rel", ""))
                    _stage_spiceinit(case_work / "pex", case.get("spiceinit_rel", ""))
                    delta = run_pex_delta(
                        design,
                        NL_ROOT / case["pex"],
                        kind=case["kind"],
                        out_node=case["out_node"],
                        pex_subckt=case["pex_subckt"],
                        pdk=case["pdk"],
                        work_dir=case_work,
                        extra_directives=directives,
                    )
                    rec["live_status"] = "passed" if delta.ok else "failed"
                    rec["pex_delta"] = delta.to_dict()
                    if not delta.ok:
                        rec["log_tail"] = _collect_log_tail(case_work)
                    all_ok = all_ok and delta.ok
                else:
                    _stage_spiceinit(case_work, case.get("spiceinit_rel", ""))
                    sim_res = run_simulation(
                        design,
                        mode="full",
                        work_dir=case_work,
                        extra_directives=directives,
                    )
                    rec["live_status"] = "passed" if sim_res.ok else "failed"
                    if not sim_res.ok:
                        rec["errors"] = list(getattr(sim_res, "errors", ()))
                        rec["log_tail"] = _collect_log_tail(case_work)
                    all_ok = all_ok and sim_res.ok
                snap = create_frozen_run_snapshot(
                    ir_merkle_hash=f"v33_{case['id']}",
                    manifest=get_builtin_manifest(case["pdk"]),
                    simulator="ngspice",
                    simulator_version=ng_ver,
                    solver_options={"live_pdk": True, "directives": list(directives)},
                    verdicts={"status": rec["live_status"]},
                    track_override="process_exact_pex" if case["pex"] else "process_exact",
                )
                (out / f"{case['id']}_snapshot.json").write_text(
                    json.dumps(snap.to_dict(), indent=2) + "\n", encoding="utf-8"
                )
        else:
            ok_offline = bool(design.ok and (pex_bound if case["pex"] else True))
            all_ok = all_ok and ok_offline

        results.append(rec)

    report = {
        "$schema": "cktir/pdk_signoff_report/v1",
        "mode": "live_pdk" if live_pdk else "offline_check",
        "all_ok": all_ok,
        "cases": results,
    }
    (out / "signoff_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run CktIR open-PDK electrical & PEX signoff checks.")
    ap.add_argument("--live-pdk", action="store_true", help="Run live ngspice against $PDK_ROOT foundry models")
    ap.add_argument("--strict-live", action="store_true", help="Fail if any live PDK case is skipped")
    ap.add_argument("--out", default="/tmp/cktir_pdk_signoff", help="Output directory for signoff artifacts")
    args = ap.parse_args(argv)
    rep = run_signoff(live_pdk=args.live_pdk, strict_live=args.strict_live, out_dir=Path(args.out))
    print(json.dumps(rep, indent=2))
    return 0 if rep["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
