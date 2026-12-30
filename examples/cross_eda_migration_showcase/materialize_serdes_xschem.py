#!/usr/bin/env python3
"""One-Command SKY130 SerDes 5G Xschem Project Materialization Showcase.

Default offline mode materializes the bundled SKY130 SerDes T-Coil + CTLE slice
(exercising K mutual inductor, S voltage switch, sky130_fd_pr MOS/passives, and
hierarchical subcircuit instantiation) into a drillable Xschem project with
xschemrc, submodule .sym/.sch files, K/S stubs, and 1-WL SVS extraction proof.

Optional --serdes-repo <path> runs the same pipeline across all 12 sky130_serdes_5g
tasks from why250/serdes_sky130. Optional --zip <out.zip> packages the generated
Xschem projects into a deterministic stdlib zip archive, and --markdown-table
writes a verified Markdown scoreboard.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from cktir import load_design
from cktir.import_spice import import_spice_file

DEFAULT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "serdes_tcoil_ctle_slice.ckt.json"
_DETERMINISTIC_ZIP_DT = (2026, 1, 1, 0, 0, 0)
_SVS_COUNTS_RE = re.compile(r"(\d+)\s+devices?,\s*(\d+)\s+nets?,\s*(\d+)\s+root\s+ports?")


def _parse_svs_counts(summary: str) -> tuple[int, int, int]:
    match = _SVS_COUNTS_RE.search(summary)
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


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


def _materialize_one(design: Any, out_dir: Path, *, task_id: str | None = None) -> dict[str, Any]:
    from cktir_eda import XschemBackend, verify_xschem_extraction

    out_dir.mkdir(parents=True, exist_ok=True)
    mat_kwargs: dict[str, Any] = {}
    geometry_plan = _compile_geometry_plan(design)
    if geometry_plan is not None:
        mat_kwargs["geometry_plan"] = geometry_plan
    written = list(XschemBackend().materialize(design, out_dir, **mat_kwargs))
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
    device_count, net_count, port_count = _parse_svs_counts(svs.summary)
    sch_files = [n for n in names if n.endswith(".sch")]
    sym_files = [n for n in names if n.endswith(".sym")]
    res: dict[str, Any] = {
        "module": design.root.name,
        "output_dir": str(out_dir),
        "module_count": len(design.modules),
        "device_count": device_count,
        "net_count": net_count,
        "port_count": port_count,
        "sch_count": len(sch_files),
        "sym_count": len(sym_files),
        "written_files": names,
        "has_xschemrc": "xschemrc" in names,
        "subcircuit_syms": [n for n in sym_files if not n.startswith("cktir_")],
        "primitive_stubs": [n for n in sym_files if n.startswith("cktir_")],
        "svs_equivalent": svs.equivalent,
        "svs_summary": svs.summary,
        "native_xschem_on_path": has_xschem,
    }
    if task_id is not None:
        res["task_id"] = task_id
    return res


def format_scoreboard_markdown(manifest: dict[str, Any]) -> str:
    """Format a verified Markdown scoreboard table from a materialization manifest."""
    tasks = manifest.get("tasks", [])
    lines = [
        "| # | Task | Top Module | Modules | Flattened Devices | `.sch` | `.sym` | Stubs | `1-WL SVS` |",
        "|---:|---|---|---:|---:|---:|---:|---|---|",
    ]
    total_modules = 0
    total_devices = 0
    total_sch = 0
    total_sym = 0
    for idx, task in enumerate(tasks, start=1):
        label = str(task.get("task_id") or task.get("module") or f"task_{idx}")
        mod_name = str(task.get("module", ""))
        mod_cnt = int(task.get("module_count", 0))
        dev_cnt = int(task.get("device_count", 0))
        sch_cnt = int(task.get("sch_count", 0))
        sym_cnt = int(task.get("sym_count", 0))
        stubs = ", ".join(f"`{s}`" for s in task.get("primitive_stubs", [])) or "—"
        verdict = "PASS" if task.get("svs_equivalent") else "FAIL"
        total_modules += mod_cnt
        total_devices += dev_cnt
        total_sch += sch_cnt
        total_sym += sym_cnt
        lines.append(
            f"| {idx} | `{label}` | `{mod_name}` | {mod_cnt} | {dev_cnt:,} | {sch_cnt} | {sym_cnt} | {stubs} | **{verdict}** |"
        )
    passed = sum(1 for t in tasks if t.get("svs_equivalent"))
    lines.append(
        f"| — | **Total ({passed}/{len(tasks)} PASS)** | — | **{total_modules}** | **{total_devices:,}** | **{total_sch}** | **{total_sym}** | — | **{'PASS' if passed == len(tasks) and tasks else 'FAIL'}** |"
    )
    return "\n".join(lines) + "\n"


def package_xschem_zip(out_dir: Path, zip_path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Package generated Xschem project files and manifest into a deterministic stdlib zip."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    entries: list[tuple[str, bytes]] = []
    is_multi = manifest.get("mode") == "serdes_repo"

    portable_tasks: list[dict[str, Any]] = []
    for task in manifest.get("tasks", []):
        task_out = Path(task["output_dir"])
        prefix = str(task.get("task_id") or task.get("module")) if is_multi else ""
        portable_task = dict(task)
        portable_task["output_dir"] = prefix or "."
        portable_tasks.append(portable_task)
        for fname in sorted(task.get("written_files", [])):
            fpath = task_out / fname
            if fpath.is_file():
                arcname = f"{prefix}/{fname}" if prefix else fname
                entries.append((arcname, fpath.read_bytes()))

    portable_manifest = {
        k: v for k, v in manifest.items()
        if k not in {"manifest_path", "zip_path", "zip_sha256", "zip_entry_count", "zip_bytes", "markdown_table_path"}
    }
    portable_manifest["tasks"] = portable_tasks
    entries.append(
        ("serdes_xschem_manifest.json", (json.dumps(portable_manifest, indent=2) + "\n").encode("utf-8"))
    )

    entries.sort(key=lambda item: item[0])
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for arcname, data in entries:
            info = zipfile.ZipInfo(filename=arcname, date_time=_DETERMINISTIC_ZIP_DT)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    return {
        "zip_path": str(zip_path),
        "zip_sha256": digest,
        "zip_entry_count": len(entries),
        "zip_bytes": zip_path.stat().st_size,
    }


def materialize_serdes_xschem(
    out_dir: Path,
    *,
    fixture_path: Path = DEFAULT_FIXTURE,
    serdes_repo: Path | None = None,
    zip_out: Path | None = None,
    markdown_table_out: Path | None = None,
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
                lib_paths = [
                    *common_libs,
                    *(serdes_repo / lp for lp in t.get("lib_paths", []) if (serdes_repo / lp).is_file()),
                ]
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
                tasks.append(_materialize_one(design, task_dir / "xschem", task_id=task_id))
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
                    tasks.append(_materialize_one(design, task_dir / "xschem", task_id=sp.stem))

    manifest: dict[str, Any] = {
        "status": "passed" if tasks and all(t["svs_equivalent"] for t in tasks) else "failed",
        "mode": "serdes_repo" if serdes_repo is not None else "offline_fixture",
        "task_count": len(tasks),
        "total_devices": sum(int(t["device_count"]) for t in tasks),
        "total_sch_files": sum(int(t["sch_count"]) for t in tasks),
        "total_sym_files": sum(int(t["sym_count"]) for t in tasks),
        "tasks": tasks,
    }
    manifest_path = out_dir / "serdes_xschem_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)

    if zip_out is not None:
        manifest.update(package_xschem_zip(out_dir, zip_out, manifest))

    if markdown_table_out is not None:
        markdown_table_out.parent.mkdir(parents=True, exist_ok=True)
        markdown_table_out.write_text(format_scoreboard_markdown(manifest), encoding="utf-8")
        manifest["markdown_table_path"] = str(markdown_table_out)

    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-command SKY130 SerDes Xschem project materialization")
    parser.add_argument("-o", "--out", type=Path, required=True, help="Output directory for Xschem project")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE, help="Offline SKY130 SerDes .ckt.json fixture")
    parser.add_argument("--serdes-repo", type=Path, default=None, help="Optional path to why250/serdes_sky130 checkout")
    parser.add_argument("--zip", dest="zip_out", type=Path, default=None, help="Optional path to write a deterministic Xschem .zip bundle")
    parser.add_argument("--markdown-table", dest="markdown_table_out", type=Path, default=None, help="Optional path to write a Markdown scoreboard table")
    args = parser.parse_args(argv)

    manifest = materialize_serdes_xschem(
        args.out,
        fixture_path=args.fixture,
        serdes_repo=args.serdes_repo,
        zip_out=args.zip_out,
        markdown_table_out=args.markdown_table_out,
    )
    print(json.dumps(manifest, indent=2))
    if manifest["status"] == "skipped_missing_eda_plugins":
        print(f"\n[INFO] {manifest['hint']}")
        return 0
    return 0 if manifest["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
