#!/usr/bin/env python3
"""One-Command SKY130 SerDes 5G Xschem Project Materialization Showcase (v5.4.0 S2).

Default offline mode materializes the bundled SKY130 SerDes T-Coil + CTLE slice
(exercising K mutual inductor, S voltage switch, sky130_fd_pr MOS/passives, and
hierarchical subcircuit instantiation) into a drillable Xschem project with
xschemrc, submodule .sym/.sch files, K/S stubs, and 1-WL SVS extraction proof.

Optional --serdes-repo <path> runs the same pipeline across all 12 sky130_serdes_5g
tasks from why250/serdes_sky130.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

from cktir import load_design
from cktir.import_spice import import_spice_file

DEFAULT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "serdes_tcoil_ctle_slice.ckt.json"


def _materialize_one(design: Any, out_dir: Path) -> dict[str, Any]:
    from cktir_eda import XschemBackend, verify_xschem_extraction

    out_dir.mkdir(parents=True, exist_ok=True)
    written = list(XschemBackend().materialize(design, out_dir))
    names = sorted(p.name for p in written)
    top_sch = out_dir / f"{design.root.name}.sch"
    has_xschem = shutil.which("xschem") is not None
    svs = verify_xschem_extraction(
        design,
        top_sch,
        out_dir / "_svs_extract",
        require_native=False,
        allow_port_rename=True,
    )
    return {
        "module": design.root.name,
        "output_dir": str(out_dir),
        "written_files": names,
        "has_xschemrc": "xschemrc" in names,
        "subcircuit_syms": [n for n in names if n.endswith(".sym") and not n.startswith("cktir_")],
        "primitive_stubs": [n for n in names if n.startswith("cktir_") and n.endswith(".sym")],
        "svs_equivalent": svs.equivalent,
        "svs_summary": svs.summary,
        "native_xschem_on_path": has_xschem,
    }


def materialize_serdes_xschem(
    out_dir: Path,
    *,
    fixture_path: Path = DEFAULT_FIXTURE,
    serdes_repo: Path | None = None,
) -> dict[str, Any]:
    """Materialize bundled SKY130 SerDes slice or full serdes_sky130 repo into Xschem."""
    try:
        import cktir_eda  # noqa: F401
    except ImportError:
        return {
            "status": "skipped_missing_eda_plugins",
            "hint": 'Install optional EDA plugins with: pip install "cktir[eda]"',
            "tasks": [],
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    tasks: list[dict[str, Any]] = []

    if serdes_repo is None:
        design = load_design(fixture_path)
        if not design.ok:
            raise RuntimeError(f"Failed to load fixture {fixture_path}: {[d.message for d in design.diagnostics]}")
        tasks.append(_materialize_one(design, out_dir))
    else:
        sources_json = Path(__file__).resolve().parents[2] / "benchmarks" / "external_rf" / "sources.json"
        serdes_tasks: list[dict[str, Any]] = []
        if sources_json.is_file():
            src_doc = json.loads(sources_json.read_text(encoding="utf-8"))
            for src_entry in src_doc.get("sources", []):
                if src_entry.get("id") == "sky130_serdes_5g":
                    serdes_tasks = list(src_entry.get("tasks", []))
                    break
        common_dir = serdes_repo / "analog" / "common" / "devices" / "spice"
        common_libs = sorted(common_dir.glob("*.spice")) if common_dir.is_dir() else []

        if serdes_tasks and any((serdes_repo / t["spice_path"]).is_file() for t in serdes_tasks):
            for t in serdes_tasks:
                sp = serdes_repo / t["spice_path"]
                if not sp.is_file():
                    continue
                task_id = str(t["id"])
                top_mod = str(t["top_module"])
                lib_paths = [*common_libs, *(serdes_repo / lp for lp in t.get("lib_paths", []) if (serdes_repo / lp).is_file())]
                task_dir = out_dir / task_id
                task_dir.mkdir(parents=True, exist_ok=True)
                combo = task_dir / "_combined.spice"
                combo.write_text("\n".join(p.read_text(encoding="utf-8") for p in [*lib_paths, sp]), encoding="utf-8")
                ir_files = import_spice_file(combo, task_dir / "_ir")
                if not ir_files:
                    continue
                target = next((f for f in ir_files if f.name.lower() == f"{top_mod.lower()}.ckt.json"), ir_files[-1])
                design = load_design(target)
                if not design.ok:
                    raise RuntimeError(f"Failed to load {task_id} ({top_mod}): {[d.message for d in design.diagnostics]}")
                res = _materialize_one(design, task_dir / "xschem")
                res["task_id"] = task_id
                tasks.append(res)
        else:
            sp_files = sorted(
                p for p in (*serdes_repo.rglob("*.sp"), *serdes_repo.rglob("*.spice"))
                if "test" not in p.name.lower() and not p.name.startswith(".")
            )
            for sp in sp_files:
                task_dir = out_dir / sp.stem
                ir_files = import_spice_file(sp, task_dir / "_ir")
                if not ir_files:
                    continue
                design = load_design(ir_files[0])
                if design.ok:
                    tasks.append(_materialize_one(design, task_dir / "xschem"))

    manifest = {
        "status": "passed" if tasks and all(t["svs_equivalent"] for t in tasks) else "failed",
        "mode": "serdes_repo" if serdes_repo is not None else "offline_fixture",
        "task_count": len(tasks),
        "tasks": tasks,
    }
    manifest_path = out_dir / "serdes_xschem_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-command SKY130 SerDes Xschem project materialization")
    parser.add_argument("-o", "--out", type=Path, required=True, help="Output directory for Xschem project")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE, help="Offline SKY130 SerDes .ckt.json fixture")
    parser.add_argument("--serdes-repo", type=Path, default=None, help="Optional path to why250/serdes_sky130 checkout")
    args = parser.parse_args(argv)

    manifest = materialize_serdes_xschem(args.out, fixture_path=args.fixture, serdes_repo=args.serdes_repo)
    print(json.dumps(manifest, indent=2))
    if manifest["status"] == "skipped_missing_eda_plugins":
        print(f"\n[INFO] {manifest['hint']}")
        return 0
    return 0 if manifest["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
