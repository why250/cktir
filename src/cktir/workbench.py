"""Workbench Micro-Kernel providing Web == CLI == MCP parity and three-zone storage isolation."""
from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .backend import emit_netlist
from .fmt import parse_eng_number
from .gmid import audit_dc_op_soa, characterize_pdk_gmid_lut, load_gmid_lut, size_mosfet_gmid
from .import_spice import import_spice_file
from .index import build_design_index, build_directory_index, filter_index_entries, format_index_text
from .measure import measure_raw_file
from .parser import load_design
from .refactor import rename_net, set_device_params, transact_edits
from .schematic import compile_schematic
from .sim import CornerSpec, run_pvt_batch, run_simulation
from .svs import check_svs


class WorkbenchKernel:
    """Shared stateless/isolated Python kernel for CLI, MCP, and Local Web UI."""

    def __init__(self, *, state_dir: str | Path | None = None) -> None:
        self.state_dir = Path(state_dir) if state_dir else Path.home() / ".cktir"
        self.cache_dir = self.state_dir / "cache"
        self.trash_dir = self.state_dir / "trash"
        self.luts_dir = self.state_dir / "luts"
        self.ledger_path = self.state_dir / "ledger.jsonl"

    def _ensure_state_dirs(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)

    def _record_ledger(self, action: str, details: dict[str, Any]) -> None:
        self._ensure_state_dirs()
        entry = {"ts": datetime.now(UTC).isoformat(), "action": action, "details": details}
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # --- Reversible domain-aware trash (Zone 2 isolation) ---

    def soft_delete(self, file_path: str | Path) -> Path:
        """Move a project file into ~/.cktir/trash/ with a manifest for one-step restore."""
        src = Path(file_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Cannot soft-delete missing file: {src}")
        self._ensure_state_dirs()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        dest = self.trash_dir / f"{stamp}__{src.name}"
        shutil.move(str(src), str(dest))
        meta = dest.with_suffix(dest.suffix + ".trash.json")
        meta.write_text(json.dumps({"original_path": str(src), "trashed_at": stamp}, indent=2) + "\n", encoding="utf-8")
        self._record_ledger("soft_delete", {"original": str(src), "trashed": str(dest)})
        return dest

    def restore_from_trash(self, trashed_path: str | Path) -> Path:
        """Restore a previously soft-deleted file back to its original path."""
        src = Path(trashed_path)
        meta = src.with_suffix(src.suffix + ".trash.json")
        if not src.is_file() or not meta.is_file():
            raise FileNotFoundError(f"Trash item or metadata missing for: {src}")
        info = json.loads(meta.read_text(encoding="utf-8"))
        original = Path(info["original_path"])
        original.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(original))
        meta.unlink(missing_ok=True)
        self._record_ledger("restore_from_trash", {"restored": str(original)})
        return original

    # --- Unified Kernel Operations (CLI == MCP == Web) ---

    def validate(self, file_path: str | Path, *, strict: bool = False) -> dict[str, Any]:
        design = load_design(file_path)
        has_warnings = any(d.severity == "warning" for d in design.diagnostics)
        passed = design.ok and (not strict or not has_warnings)
        return {
            "ok": passed, "root": design.root.name, "modules": sorted(design.modules),
            "diagnostics": [d.to_dict() for d in design.diagnostics],
        }

    def netlist(
        self, file_path: str | Path, *, backend: str = "spice", output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        text = emit_netlist(design, backend=backend)
        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            return {
                "root": design.root.name, "backend": backend, "output_path": str(out),
                "bytes": len(text.encode("utf-8")),
            }
        return {"root": design.root.name, "backend": backend, "netlist": text}

    def render_svg(
        self, file_path: str | Path, *, module: str = "", dc_op: Mapping[str, float] | None = None,
        output_path: str | Path | None = None, solver: str = "grid", compiler: str = "default",
    ) -> dict[str, Any]:
        design = load_design(file_path)
        target = design.modules[module] if module else design.root
        compiled = compile_schematic(target, dc_op=dc_op, solver=solver, compiler=compiler)
        result: dict[str, Any] = {
            "module": target.name,
            "motifs": [m.kind for m in compiled.motifs],
            "metrics": {
                "device_count": compiled.metrics.device_count, "instance_count": compiled.metrics.instance_count,
                "device_overlaps": compiled.metrics.device_overlaps, "layout_score": compiled.metrics.layout_score,
                "connectivity_opens": compiled.metrics.connectivity_opens,
                "connectivity_shorts": compiled.metrics.connectivity_shorts,
                "hard_gates_passed": compiled.metrics.hard_gates_passed,
            },
        }
        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(compiled.svg, encoding="utf-8")
            result["output_path"] = str(out)
            result["bytes"] = len(compiled.svg.encode("utf-8"))
        else:
            result["svg"] = compiled.svg
        return result

    def index(
        self, path: str | Path, *, module: str = "", depth: int | None = None, view: str = "full",
    ) -> dict[str, Any]:
        view_norm = view.strip().lower()
        if view_norm not in ("full", "summary", "entries", "semantic"):
            raise ValueError(f"Unsupported index view '{view}'. Expected 'full', 'summary', 'entries', or 'semantic'.")
        if depth is not None and depth < 0:
            raise ValueError(f"depth must be >= 0, got {depth}.")
        p = Path(path)
        design = None
        if p.is_dir():
            entries = build_directory_index(p)
            default_root = ""
        else:
            design = load_design(p)
            entries = build_design_index(design)
            default_root = design.root.name if design.root is not None else ""
        eff_depth = 0 if (view_norm == "semantic" and module and depth is None) else depth
        if module or eff_depth is not None:
            entries = filter_index_entries(
                entries, root_module=module or default_root, depth=eff_depth, base_dir=Path.cwd(),
            )
        if view_norm == "semantic":
            from .semantics import render_semantics_summary
            target_name = module or default_root or (entries[-1].name if entries else "")
            focal = design.modules.get(target_name) if design is not None else None
            if focal is None and entries:
                match_e = next((e for e in entries if e.name == target_name), entries[-1])
                if match_e.source_path:
                    focal = load_design(match_e.source_path).modules.get(match_e.name)
            summary = render_semantics_summary(focal) if focal is not None else f"module: {target_name}\nsemantics: none\n"
            return {"count": len(entries), "module": target_name, "text": format_index_text(entries) + "\n" + summary, "semantics_summary": summary}
        if view_norm == "summary":
            return {"count": len(entries), "text": format_index_text(entries)}
        if view_norm == "entries":
            return {"count": len(entries), "entries": [e.to_dict() for e in entries]}
        return {"count": len(entries), "text": format_index_text(entries), "entries": [e.to_dict() for e in entries]}

    def svs(self, file_a: str | Path, file_b: str | Path, *, allow_port_rename: bool = False) -> dict[str, Any]:
        return check_svs(load_design(file_a), load_design(file_b), allow_port_rename=allow_port_rename).to_dict()

    def set_device(
        self, file_path: str | Path, ref: str, updates: dict[str, str], *, sync_match: bool = True,
    ) -> dict[str, Any]:
        res = set_device_params(file_path, ref, updates, sync_match=sync_match)
        self._record_ledger("set_device", res.to_dict())
        return res.to_dict()

    def rename_net(self, file_path: str | Path, old_net: str, new_net: str) -> dict[str, Any]:
        res = rename_net(file_path, old_net, new_net)
        self._record_ledger("rename_net", res.to_dict())
        return res.to_dict()

    def transact(
        self, file_path: str | Path, ops: Sequence[dict[str, Any]], *, expected_merkle: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        res = transact_edits(file_path, ops, expected_merkle=expected_merkle, dry_run=dry_run)
        payload = res.to_dict()
        if res.applied:
            self._record_ledger(
                "transact",
                {
                    "file": str(res.file), "previous_merkle": res.previous_merkle, "new_merkle": res.new_merkle,
                    "updated_targets": res.updated_targets,
                },
            )
        return payload

    def audit_soa(
        self, file_path: str | Path, dc_op_nodes: Mapping[str, float], *, pdk: str = "sky130",
        min_sat_margin: float = 0.05, instance_prefix: str = "",
    ) -> dict[str, Any]:
        design = load_design(file_path)
        return audit_dc_op_soa(
            design.root, dc_op_nodes, pdk=pdk, min_sat_margin=min_sat_margin, instance_prefix=instance_prefix
        ).to_dict()

    def size_gmid(
        self, *, kind: str, gm_over_id: float, id_str: str, l_str: str, pdk: str = "sky130",
    ) -> dict[str, Any]:
        id_a = parse_eng_number(id_str)
        l_m = parse_eng_number(l_str)
        if id_a is None or l_m is None:
            raise ValueError(f"Invalid numeric values: id='{id_str}', l='{l_str}'.")
        lut = load_gmid_lut(pdk, cache_dir=self.luts_dir)
        return size_mosfet_gmid(kind=kind, gm_over_id=gm_over_id, id_a=id_a, l_m=l_m, pdk=pdk, lut=lut).to_dict()

    def measure(
        self, raw_path: str | Path, *, out_node: str = "", in_node: str = "", kind: str = "ac",
        supply_source: str = "v_dd", supply_node: str = "vdd", settle_tol: float = 0.01, step_time: float = 0.0,
        f_min: float | None = None, f_max: float | None = None, spot_freq_hz: float | None = None,
        gain_db: float = 0.0, f_band_hz: float = 1e6, specs: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        from .measure import evaluate_specs, measure_noise, measure_psrr_cmrr, measure_transient_step

        k = kind.strip().lower()
        if k == "ac":
            report = measure_raw_file(
                raw_path, out_node=out_node, in_node=in_node, supply_source=supply_source, supply_node=supply_node,
            )
            if specs:
                ac = report.get("ac") or {}
                meas = {
                    "dc_gain_db": ac.get("dc_gain_db"), "bw_3db_hz": ac.get("bw_3db_hz"),
                    "ugbw_hz": ac.get("ugbw_hz"), "phase_margin_deg": ac.get("phase_margin_deg"),
                    "dc_power_w": report.get("dc_power_w"),
                }
                report["spec_report"] = evaluate_specs(specs, meas, run_complete=True)
            return report
        if k == "tran":
            m = measure_transient_step(raw_path, out_node=out_node, settle_tol=settle_tol, step_time=step_time)
            out: dict[str, Any] = {"kind": "tran", "metrics": m.to_dict()}
            if specs:
                out["spec_report"] = evaluate_specs(specs, m.to_spec_measurements(), run_complete=m.n_samples > 0)
            return out
        if k == "noise":
            m = measure_noise(raw_path, f_min=f_min, f_max=f_max, spot_freq_hz=spot_freq_hz)
            out = {"kind": "noise", "metrics": m.to_dict()}
            if specs:
                out["spec_report"] = evaluate_specs(specs, m.to_spec_measurements(), run_complete=m.n_points > 0)
            return out
        if k in ("psrr", "cmrr"):
            m = measure_psrr_cmrr(
                raw_path, out_node=out_node, in_node=in_node, gain_db=gain_db, f_band_hz=f_band_hz, kind=k,
            )
            out = {"kind": k, "metrics": m.to_dict()}
            if specs:
                out["spec_report"] = evaluate_specs(specs, m.to_spec_measurements(), run_complete=m.n_points > 0)
            return out
        raise ValueError(f"Unsupported measure kind '{kind}'. Expected one of: ac, tran, noise, psrr, cmrr.")

    def import_spice(self, spice_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
        written = import_spice_file(spice_path, out_dir)
        self._record_ledger("import_spice", {"source": str(spice_path), "written": [str(p) for p in written]})
        return {"written": [str(p) for p in written]}

    def export_constraints(
        self, file_path: str | Path, *, fmt: str = "align", module: str = "", output_path: str | Path | None = None,
        layout_spice: str = "layout.spice", setup_file: str = "setup.tcl",
    ) -> dict[str, Any]:
        from . import EdaPluginUnavailableError

        try:
            from cktir_eda.layout_constraints import (
                export_align_constraints,
                export_klayout_constraints,
                export_netgen_lvs_bundle,
                validate_align_constraints,
            )
        except ImportError as exc:
            raise EdaPluginUnavailableError(
                'export_constraints requires the optional cktir-eda plugin. Install with: pip install "cktir[eda]"'
            ) from exc

        design = load_design(file_path)
        if not design.ok:
            return {"ok": False, "error": "Design failed validation."}
        fmt_norm = fmt.strip().lower()
        if fmt_norm == "align":
            constraints = export_align_constraints(design, module_name=module)
            errs = validate_align_constraints(constraints)
            written = None
            if output_path:
                out_p = Path(output_path)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(constraints, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                written = str(out_p)
            self._record_ledger("export_constraints", {"format": "align", "count": len(constraints)})
            return {
                "ok": len(errs) == 0, "format": "align", "module": module or design.root.name,
                "count": len(constraints), "validation_errors": errs, "output_path": written,
                "constraints": constraints if written is None else None,
            }
        if fmt_norm == "klayout":
            manifest = export_klayout_constraints(design, module_name=module)
            written = None
            if output_path:
                out_p = Path(output_path)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                written = str(out_p)
            self._record_ledger("export_constraints", {"format": "klayout", "module": manifest["module"]})
            return {
                "ok": True, "format": "klayout", "module": manifest["module"], "output_path": written,
                "manifest": manifest if written is None else None,
            }
        if fmt_norm == "netgen":
            out_dir = Path(output_path) if output_path else self.state_dir / "lvs" / (module or design.root.name)
            files = export_netgen_lvs_bundle(
                design, out_dir, module_name=module, layout_spice=layout_spice, setup_file=setup_file,
            )
            self._record_ledger("export_constraints", {"format": "netgen", "out_dir": str(out_dir)})
            return {
                "ok": True, "format": "netgen", "module": module or design.root.name,
                "files": {k: str(v) for k, v in files.items()},
            }
        raise ValueError(f"Unsupported constraint format '{fmt}'. Expected 'align', 'klayout', or 'netgen'.")

    def list_simulators(self) -> dict[str, dict[str, Any]]:
        from .sim import detect_simulators

        return detect_simulators()

    def sim(
        self, file_path: str | Path, *, mode: str = "full", simulator: str = "ngspice", backend: str = "spice",
        work_dir: str | Path | None = None, timeout_sec: float = 120.0, save_nodes: Sequence[str] | None = None,
        uic: bool = False, temp_c: float | None = None, mpi_ranks: int = 1, pex_path: str | Path | None = None,
        pex_subckt: str = "", pex_source_subckt: str = "", pex_port_map: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        res = run_simulation(
            design, mode=mode, simulator=simulator, backend=backend, work_dir=work_dir, timeout_sec=timeout_sec,
            save_nodes=save_nodes, uic=uic, temp_c=temp_c, mpi_ranks=mpi_ranks, pex_path=pex_path,
            pex_subckt=pex_subckt, pex_source_subckt=pex_source_subckt, pex_port_map=pex_port_map,
        )
        self._record_ledger("sim", {"module": res.module, "mode": res.mode, "ok": res.ok})
        return res.to_dict()

    def sim_pex(
        self, file_path: str | Path, pex_path: str | Path, *, out_node: str, in_node: str = "", kind: str = "ac",
        pex_subckt: str = "", pex_source_subckt: str = "", specs: Sequence[dict[str, Any]] | None = None,
        simulator: str = "ngspice", backend: str = "spice", pdk: str = "sky130", work_dir: str | Path | None = None,
        timeout_sec: float = 120.0, pex_port_map: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        from .sim import run_pex_delta

        design = load_design(file_path)
        if not design.ok:
            return {"ok": False, "error": "Design failed validation."}
        rep = run_pex_delta(
            design, pex_path, out_node=out_node, in_node=in_node, kind=kind, pex_subckt=pex_subckt,
            pex_source_subckt=pex_source_subckt, specs=specs, simulator=simulator, backend=backend, pdk=pdk,
            work_dir=work_dir, timeout_sec=timeout_sec, pex_port_map=pex_port_map,
        )
        self._record_ledger(
            "sim_pex",
            {
                "module": rep.module, "bound_subckt": rep.bound_subckt, "spec_regressed": rep.spec_regressed,
                "ok": rep.ok,
            },
        )
        return rep.to_dict()

    def sim_batch(
        self, file_path: str | Path, corners: Sequence[dict[str, Any]], *, mode: str = "full",
        simulator: str = "ngspice", backend: str = "spice", work_dir: str | Path | None = None, max_workers: int = 4,
        timeout_sec: float = 60.0, save_nodes: Sequence[str] | None = None, uic: bool = False, mpi_ranks: int = 1,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        specs = [
            CornerSpec(
                name=str(c["name"]), temp_c=float(c.get("temp_c", 27.0)), vdd_scale=float(c.get("vdd_scale", 1.0)),
                corner=str(c.get("corner", "tt")),
                extra_directives=tuple(str(d) for d in (c.get("extra_directives") or ())),
            )
            for c in corners
        ]
        res = run_pvt_batch(
            design, specs, mode=mode, simulator=simulator, backend=backend, work_dir=work_dir,
            max_workers=max_workers, timeout_sec=timeout_sec, save_nodes=save_nodes, uic=uic, mpi_ranks=mpi_ranks,
        )
        self._record_ledger(
            "sim_batch",
            {"module": res.module, "total": res.total_corners, "passed": res.passed_corners, "ok": res.ok},
        )
        return res.to_dict()

    def char_pdk(
        self, *, pdk: str = "sky130", corner: str = "tt", temp_c: float = 27.0, vds_v: float = 0.9,
        vbs_v: float = 0.0, l_grid: Sequence[str] = ("180n", "360n", "500n"), pdk_root: str | Path | None = None,
        simulator: str = "ngspice",
    ) -> dict[str, Any]:
        parsed_l: list[float] = []
        for item in l_grid:
            val = parse_eng_number(str(item))
            if val is None or val <= 0:
                raise ValueError(f"Invalid channel length '{item}' in l_grid.")
            parsed_l.append(val)
        lut, saved = characterize_pdk_gmid_lut(
            pdk=pdk, corner=corner, temp_c=temp_c, vds_v=vds_v, vbs_v=vbs_v, l_grid=parsed_l, pdk_root=pdk_root,
            simulator=simulator, cache_dir=self.luts_dir,
        )
        self._record_ledger("char_pdk", {"pdk": lut.pdk, "corner": lut.corner, "path": str(saved)})
        return {
            "pdk": lut.pdk, "corner": lut.corner, "temp_c": lut.temp_c, "vbs_v": lut.vbs_v,
            "schema_version": lut.schema_version, "pdk_source": lut.pdk_source, "l_grid": list(lut.l_grid),
            "nmos_points": {k: len(v) for k, v in lut.nmos_tables.items()},
            "pmos_points": {k: len(v) for k, v in lut.pmos_tables.items()}, "lut_path": str(saved) if saved else None,
        }

    def measure_adc(
        self, raw_path: str | Path, *, signal_node: str, clk_node: str = "", fs_hz: float = 1.0,
        threshold: float = 0.9, window: str = "hann", specs: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        from .measure import evaluate_specs, measure_transient_adc

        metrics = measure_transient_adc(
            raw_path, signal_node=signal_node, clk_node=clk_node, fs_hz=fs_hz, threshold=threshold, window=window,
        )
        res: dict[str, Any] = {"ok": metrics.n_fft > 0, "metrics": metrics.to_dict()}
        if specs:
            spec_res = evaluate_specs(specs, metrics.to_spec_measurements(), run_complete=metrics.n_fft > 0)
            res["spec_report"] = spec_res
            res["ok"] = bool(spec_res.get("all_passed", False))
        self._record_ledger("measure_adc", {"raw_path": str(raw_path), "enob": metrics.enob, "ok": res["ok"]})
        return res

    def size_loop(
        self, file_path: str | Path, ref: str, *, kind: str = "nmos", gm_over_id: float = 12.0, id_str: str = "50u",
        l_str: str = "180n", pdk: str = "sky130", sync_match: bool = True, run_sim: bool = False,
        work_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        sizing = self.size_gmid(kind=kind, gm_over_id=gm_over_id, id_str=id_str, l_str=l_str, pdk=pdk)
        patch = self.set_device(file_path, ref, {"w": str(sizing["w_formatted"]), "l": l_str}, sync_match=sync_match)
        val = self.validate(file_path)
        sim_res = None
        if run_sim and val.get("ok"):
            sim_res = self.sim(file_path, mode="op", work_dir=work_dir)
        ok = bool(patch.get("ok", True)) and bool(val.get("ok")) and (True if sim_res is None else bool(sim_res.get("ok")))
        self._record_ledger("size_loop", {"file": str(file_path), "ref": ref, "w": sizing["w_formatted"], "ok": ok})
        return {
            "ok": ok, "ref": ref, "sizing": sizing, "patch": patch, "validation_ok": bool(val.get("ok")),
            "sim": sim_res,
        }

    def monte_carlo(
        self, file_path: str | Path, spreads: Sequence[dict[str, Any]], *, n_runs: int = 10, seed: int = 42,
        out_node: str = "", in_node: str = "", dc_node: str = "", offset_nodes: tuple[str, str] | None = None,
        specs: Sequence[dict[str, Any]] | None = None, simulator: str = "ngspice", work_dir: str | Path | None = None,
        max_workers: int = 4, mpi_ranks: int = 1,
    ) -> dict[str, Any]:
        from .sim import ParamSpread, run_monte_carlo

        design = load_design(file_path)
        if not design.ok:
            return {"ok": False, "error": "Design failed validation."}
        ps = [
            ParamSpread(
                name=str(s["name"]), nominal=float(s["nominal"]), rel_sigma=float(s.get("rel_sigma", 0.0)),
                abs_sigma=float(s.get("abs_sigma", 0.0)),
            )
            for s in spreads
        ]
        res = run_monte_carlo(
            design, ps, n_runs=n_runs, seed=seed, out_node=out_node, in_node=in_node, dc_node=dc_node,
            offset_nodes=offset_nodes, specs=specs, simulator=simulator, work_dir=work_dir, max_workers=max_workers,
            mpi_ranks=mpi_ranks,
        )
        self._record_ledger(
            "monte_carlo",
            {"module": res.module, "n_runs": res.n_runs, "yield_pct": res.yield_pct, "ok": res.ok},
        )
        return res.to_dict()

    def optimize_specs(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Coordinate-descent / grid / Pareto PVT+MC spec optimizer."""
        from .workbench_opt import run_optimize_specs
        return run_optimize_specs(self, *args, **kwargs)

    def semantics(
        self,
        file_path: str | Path,
        *,
        action: str = "summary",
        include_stale: bool = False,
        merge: bool = True,
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Seed, audit, summarize, or strip optional module semantics with stale detection."""
        from .fmt import format_ckt_dict
        from .semantics import audit_semantics, render_semantics_summary, seed_semantics_from_motifs, strip_semantics

        design = load_design(file_path)
        if action == "audit":
            return audit_semantics(design.root).to_dict()
        if action == "summary":
            return {"module": design.root.name, "summary": render_semantics_summary(design.root, include_stale=include_stale)}
        raw = json.loads(Path(file_path).read_text(encoding="utf-8"))
        if action == "seed":
            raw["semantics"] = seed_semantics_from_motifs(design.root, merge=merge)
            out_dict = format_ckt_dict(raw, normalize_numbers=False)
        elif action == "strip":
            out_dict = format_ckt_dict(strip_semantics(raw), normalize_numbers=False)
        else:
            raise ValueError(f"Unsupported semantics action: '{action}'")
        if output_path is not None:
            out_p = Path(output_path)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(out_dict, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            return {"ok": True, "action": action, "output_path": str(out_p)}
        return {"ok": True, "action": action, "semantics": out_dict.get("semantics", {})}

    def refactor_hierarchy(
        self,
        design_path: str | Path,
        plan_json: Any = None,
        *,
        suggest_only: bool = False,
        output_dir: str | Path | None = None,
        target_max_devices: int = 24,
    ) -> dict[str, Any]:
        """Losslessly refactor a flat design into deduplicated submodules with mandatory 1-WL SVS proof."""
        from .fmt import format_ckt_dict
        from .hierarchy_refactor import extract_hierarchy, suggest_hierarchy_plan
        from .hierarchy_types import HierarchyPlan
        from .model import DEVICE_SPECS

        design = load_design(design_path)
        if not design.ok:
            raise ValueError(f"Failed to load design '{design_path}': {[d.message for d in design.diagnostics if d.severity == 'error']}")
        if suggest_only:
            return {"ok": True, "plan": suggest_hierarchy_plan(design, target_max_devices=target_max_devices).to_dict()}
        raw_plan = (plan_json if isinstance(plan_json, dict) else json.loads(plan_json if str(plan_json).lstrip().startswith("{") else Path(str(plan_json)).read_text(encoding="utf-8"))) if plan_json else None
        plan = HierarchyPlan.from_dict(raw_plan) if raw_plan is not None else suggest_hierarchy_plan(design, target_max_devices=target_max_devices)
        res = extract_hierarchy(design, plan, verify_svs=True)
        written: list[str] = []
        if output_dir:
            def _fmt(dev: Any) -> str:
                spec = DEVICE_SPECS.get(dev.kind)
                pos = [dev.pins[k] for k in (spec.positional_pins if spec else ()) if k in dev.pins]
                opt = [f"{k}={v}" for k, v in dev.pins.items() if not spec or k not in spec.positional_pins]
                head = f"{dev.kind}.{dev.variant}" if dev.variant and dev.variant != "std" else dev.kind
                return f"{head} ({' '.join(pos + opt)})" + (f" {dev.value}" if dev.value else "") + "".join(f" {k}={v}" for k, v in dev.params.items())

            out, raw = Path(output_dir), json.loads(Path(design_path).read_text(encoding="utf-8"))
            out.mkdir(parents=True, exist_ok=True)
            raw_devs, schema, raw_matches, imports = dict(raw.get("devices") or {}), str(raw.get("$schema") or "cktir/v0.2"), list((raw.get("constraints") or {}).get("match") or []), dict(raw.get("imports") or {})
            for mname in res.extracted_modules:
                mod = res.design.modules[mname]
                cports = {p.name: (f"{p.direction} {p.category}" if p.category != "signal" else p.direction) for p in mod.ports.values()}
                cdevs = {r: raw_devs[r] if r in raw_devs else _fmt(d) for r, d in mod.devices.items()}
                cdoc: dict[str, Any] = {"$schema": schema, "module": mname, "kind": "module", "ports": cports, "devices": cdevs}
                if (cmatches := [list(g) for g in raw_matches if all(r in mod.devices for r in g)]):
                    cdoc["constraints"] = {"match": cmatches}
                dest = out / f"{mname.lower()}.ckt.json"
                dest.write_text(json.dumps(format_ckt_dict(cdoc, normalize_numbers=False), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                imports[mname] = f"./{dest.name}"
                written.append(str(dest))
            root_doc = {k: v for k, v in raw.items() if k not in ("devices", "imports", "instances")}
            rem_devs = {r: raw_devs[r] if r in raw_devs else _fmt(d) for r, d in res.design.root.devices.items()}
            if rem_devs:
                root_doc["devices"] = rem_devs
            root_doc["imports"] = imports
            root_doc["instances"] = {**dict(raw.get("instances") or {}), **{n: f"{i.module_name} ({' '.join(f'{k}={v}' for k, v in i.pin_bindings.items())})" for n, i in res.design.root.instances.items()}}
            if raw_matches:
                rmatches = [list(g) for g in raw_matches if all(r in res.design.root.devices for r in g)]
                root_doc["constraints"] = {k: v for k, v in (raw.get("constraints") or {}).items() if k != "match"} | ({"match": rmatches} if rmatches else {})
            rdest = out / f"{res.design.root.name.lower()}.ckt.json"
            rdest.write_text(json.dumps(format_ckt_dict(root_doc, normalize_numbers=False), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            written.insert(0, str(rdest))
        return {"ok": True, "root_module": res.design.root.name, "extracted_modules": list(res.extracted_modules), "deduplicated_types": {k: list(v) for k, v in res.deduplicated_types.items()}, "svs_verified": res.svs_verified, "svs_summary": res.svs_summary, "diagnostics": list(res.diagnostics), "written_files": written}
