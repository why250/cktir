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
from .index import build_design_index, build_directory_index, format_index_text
from .measure import measure_raw_file
from .parser import load_design
from .refactor import rename_net, set_device_params, transact_edits
from .render_svg import compile_schematic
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
        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "action": action,
            "details": details,
        }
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
            "ok": passed,
            "root": design.root.name,
            "modules": sorted(design.modules),
            "diagnostics": [d.to_dict() for d in design.diagnostics],
        }

    def netlist(
        self,
        file_path: str | Path,
        *,
        backend: str = "spice",
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        text = emit_netlist(design, backend=backend)
        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            return {
                "root": design.root.name,
                "backend": backend,
                "output_path": str(out),
                "bytes": len(text.encode("utf-8")),
            }
        return {"root": design.root.name, "backend": backend, "netlist": text}

    def render_svg(
        self,
        file_path: str | Path,
        *,
        module: str = "",
        dc_op: Mapping[str, float] | None = None,
        output_path: str | Path | None = None,
        solver: str = "grid",
        compiler: str = "default",
    ) -> dict[str, Any]:
        design = load_design(file_path)
        target = design.modules[module] if module else design.root
        compiled = compile_schematic(target, dc_op=dc_op, solver=solver, compiler=compiler)
        result: dict[str, Any] = {
            "module": target.name,
            "motifs": [m.kind for m in compiled.motifs],
            "metrics": {
                "device_count": compiled.metrics.device_count,
                "instance_count": compiled.metrics.instance_count,
                "device_overlaps": compiled.metrics.device_overlaps,
                "layout_score": compiled.metrics.layout_score,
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

    def index(self, path: str | Path) -> dict[str, Any]:
        p = Path(path)
        entries = build_directory_index(p) if p.is_dir() else build_design_index(load_design(p))
        return {
            "count": len(entries),
            "text": format_index_text(entries),
            "entries": [e.to_dict() for e in entries],
        }

    def svs(self, file_a: str | Path, file_b: str | Path, *, allow_port_rename: bool = False) -> dict[str, Any]:
        return check_svs(load_design(file_a), load_design(file_b), allow_port_rename=allow_port_rename).to_dict()

    def set_device(
        self,
        file_path: str | Path,
        ref: str,
        updates: dict[str, str],
        *,
        sync_match: bool = True,
    ) -> dict[str, Any]:
        res = set_device_params(file_path, ref, updates, sync_match=sync_match)
        self._record_ledger("set_device", res.to_dict())
        return res.to_dict()

    def rename_net(self, file_path: str | Path, old_net: str, new_net: str) -> dict[str, Any]:
        res = rename_net(file_path, old_net, new_net)
        self._record_ledger("rename_net", res.to_dict())
        return res.to_dict()

    def transact(
        self,
        file_path: str | Path,
        ops: Sequence[dict[str, Any]],
        *,
        expected_merkle: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        res = transact_edits(file_path, ops, expected_merkle=expected_merkle, dry_run=dry_run)
        payload = res.to_dict()
        if res.applied:
            self._record_ledger(
                "transact",
                {
                    "file": str(res.file),
                    "previous_merkle": res.previous_merkle,
                    "new_merkle": res.new_merkle,
                    "updated_targets": res.updated_targets,
                },
            )
        return payload

    def audit_soa(
        self,
        file_path: str | Path,
        dc_op_nodes: Mapping[str, float],
        *,
        pdk: str = "sky130",
        min_sat_margin: float = 0.05,
        instance_prefix: str = "",
    ) -> dict[str, Any]:
        design = load_design(file_path)
        return audit_dc_op_soa(
            design.root, dc_op_nodes, pdk=pdk, min_sat_margin=min_sat_margin, instance_prefix=instance_prefix
        ).to_dict()

    def size_gmid(
        self,
        *,
        kind: str,
        gm_over_id: float,
        id_str: str,
        l_str: str,
        pdk: str = "sky130",
    ) -> dict[str, Any]:
        id_a = parse_eng_number(id_str)
        l_m = parse_eng_number(l_str)
        if id_a is None or l_m is None:
            raise ValueError(f"Invalid numeric values: id='{id_str}', l='{l_str}'.")
        lut = load_gmid_lut(pdk, cache_dir=self.luts_dir)
        return size_mosfet_gmid(kind=kind, gm_over_id=gm_over_id, id_a=id_a, l_m=l_m, pdk=pdk, lut=lut).to_dict()

    def measure(
        self,
        raw_path: str | Path,
        *,
        out_node: str = "",
        in_node: str = "",
        kind: str = "ac",
        supply_source: str = "v_dd",
        supply_node: str = "vdd",
        settle_tol: float = 0.01,
        step_time: float = 0.0,
        f_min: float | None = None,
        f_max: float | None = None,
        spot_freq_hz: float | None = None,
        gain_db: float = 0.0,
        f_band_hz: float = 1e6,
        specs: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        from .measure import evaluate_specs, measure_noise, measure_psrr_cmrr, measure_transient_step

        k = kind.strip().lower()
        if k == "ac":
            report = measure_raw_file(
                raw_path,
                out_node=out_node,
                in_node=in_node,
                supply_source=supply_source,
                supply_node=supply_node,
            )
            if specs:
                ac = report.get("ac") or {}
                meas = {
                    "dc_gain_db": ac.get("dc_gain_db"),
                    "bw_3db_hz": ac.get("bw_3db_hz"),
                    "ugbw_hz": ac.get("ugbw_hz"),
                    "phase_margin_deg": ac.get("phase_margin_deg"),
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
                raw_path,
                out_node=out_node,
                in_node=in_node,
                gain_db=gain_db,
                f_band_hz=f_band_hz,
                kind=k,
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
        self,
        file_path: str | Path,
        *,
        fmt: str = "align",
        module: str = "",
        output_path: str | Path | None = None,
        layout_spice: str = "layout.spice",
        setup_file: str = "setup.tcl",
    ) -> dict[str, Any]:
        from .layout_constraints import (
            export_align_constraints,
            export_klayout_constraints,
            export_netgen_lvs_bundle,
            validate_align_constraints,
        )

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
                "ok": len(errs) == 0,
                "format": "align",
                "module": module or design.root.name,
                "count": len(constraints),
                "validation_errors": errs,
                "output_path": written,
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
                "ok": True,
                "format": "klayout",
                "module": manifest["module"],
                "output_path": written,
                "manifest": manifest if written is None else None,
            }
        if fmt_norm == "netgen":
            out_dir = Path(output_path) if output_path else self.state_dir / "lvs" / (module or design.root.name)
            files = export_netgen_lvs_bundle(
                design,
                out_dir,
                module_name=module,
                layout_spice=layout_spice,
                setup_file=setup_file,
            )
            self._record_ledger("export_constraints", {"format": "netgen", "out_dir": str(out_dir)})
            return {
                "ok": True,
                "format": "netgen",
                "module": module or design.root.name,
                "files": {k: str(v) for k, v in files.items()},
            }
        raise ValueError(f"Unsupported constraint format '{fmt}'. Expected 'align', 'klayout', or 'netgen'.")

    def list_simulators(self) -> dict[str, dict[str, Any]]:
        from .sim import detect_simulators

        return detect_simulators()

    def sim(
        self,
        file_path: str | Path,
        *,
        mode: str = "full",
        simulator: str = "ngspice",
        backend: str = "spice",
        work_dir: str | Path | None = None,
        timeout_sec: float = 120.0,
        save_nodes: Sequence[str] | None = None,
        uic: bool = False,
        temp_c: float | None = None,
        mpi_ranks: int = 1,
        pex_path: str | Path | None = None,
        pex_subckt: str = "",
    ) -> dict[str, Any]:
        design = load_design(file_path)
        res = run_simulation(
            design,
            mode=mode,
            simulator=simulator,
            backend=backend,
            work_dir=work_dir,
            timeout_sec=timeout_sec,
            save_nodes=save_nodes,
            uic=uic,
            temp_c=temp_c,
            mpi_ranks=mpi_ranks,
            pex_path=pex_path,
            pex_subckt=pex_subckt,
        )
        self._record_ledger("sim", {"module": res.module, "mode": res.mode, "ok": res.ok})
        return res.to_dict()

    def sim_pex(
        self,
        file_path: str | Path,
        pex_path: str | Path,
        *,
        out_node: str,
        in_node: str = "",
        kind: str = "ac",
        pex_subckt: str = "",
        specs: Sequence[dict[str, Any]] | None = None,
        simulator: str = "ngspice",
        backend: str = "spice",
        pdk: str = "sky130",
        work_dir: str | Path | None = None,
        timeout_sec: float = 120.0,
    ) -> dict[str, Any]:
        from .sim import run_pex_delta

        design = load_design(file_path)
        if not design.ok:
            return {"ok": False, "error": "Design failed validation."}
        rep = run_pex_delta(
            design,
            pex_path,
            out_node=out_node,
            in_node=in_node,
            kind=kind,
            pex_subckt=pex_subckt,
            specs=specs,
            simulator=simulator,
            backend=backend,
            pdk=pdk,
            work_dir=work_dir,
            timeout_sec=timeout_sec,
        )
        self._record_ledger(
            "sim_pex",
            {
                "module": rep.module,
                "bound_subckt": rep.bound_subckt,
                "spec_regressed": rep.spec_regressed,
                "ok": rep.ok,
            },
        )
        return rep.to_dict()

    def sim_batch(
        self,
        file_path: str | Path,
        corners: Sequence[dict[str, Any]],
        *,
        mode: str = "full",
        simulator: str = "ngspice",
        backend: str = "spice",
        work_dir: str | Path | None = None,
        max_workers: int = 4,
        timeout_sec: float = 60.0,
        save_nodes: Sequence[str] | None = None,
        uic: bool = False,
        mpi_ranks: int = 1,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        specs = [
            CornerSpec(
                name=str(c["name"]),
                temp_c=float(c.get("temp_c", 27.0)),
                vdd_scale=float(c.get("vdd_scale", 1.0)),
                corner=str(c.get("corner", "tt")),
                extra_directives=tuple(str(d) for d in (c.get("extra_directives") or ())),
            )
            for c in corners
        ]
        res = run_pvt_batch(
            design,
            specs,
            mode=mode,
            simulator=simulator,
            backend=backend,
            work_dir=work_dir,
            max_workers=max_workers,
            timeout_sec=timeout_sec,
            save_nodes=save_nodes,
            uic=uic,
            mpi_ranks=mpi_ranks,
        )
        self._record_ledger(
            "sim_batch",
            {"module": res.module, "total": res.total_corners, "passed": res.passed_corners, "ok": res.ok},
        )
        return res.to_dict()

    def char_pdk(
        self,
        *,
        pdk: str = "sky130",
        corner: str = "tt",
        temp_c: float = 27.0,
        vds_v: float = 0.9,
        vbs_v: float = 0.0,
        l_grid: Sequence[str] = ("180n", "360n", "500n"),
        pdk_root: str | Path | None = None,
        simulator: str = "ngspice",
    ) -> dict[str, Any]:
        parsed_l: list[float] = []
        for item in l_grid:
            val = parse_eng_number(str(item))
            if val is None or val <= 0:
                raise ValueError(f"Invalid channel length '{item}' in l_grid.")
            parsed_l.append(val)
        lut, saved = characterize_pdk_gmid_lut(
            pdk=pdk,
            corner=corner,
            temp_c=temp_c,
            vds_v=vds_v,
            vbs_v=vbs_v,
            l_grid=parsed_l,
            pdk_root=pdk_root,
            simulator=simulator,
            cache_dir=self.luts_dir,
        )
        self._record_ledger("char_pdk", {"pdk": lut.pdk, "corner": lut.corner, "path": str(saved)})
        return {
            "pdk": lut.pdk,
            "corner": lut.corner,
            "temp_c": lut.temp_c,
            "vbs_v": lut.vbs_v,
            "schema_version": lut.schema_version,
            "pdk_source": lut.pdk_source,
            "l_grid": list(lut.l_grid),
            "nmos_points": {k: len(v) for k, v in lut.nmos_tables.items()},
            "pmos_points": {k: len(v) for k, v in lut.pmos_tables.items()},
            "lut_path": str(saved) if saved else None,
        }

    def measure_adc(
        self,
        raw_path: str | Path,
        *,
        signal_node: str,
        clk_node: str = "",
        fs_hz: float = 1.0,
        threshold: float = 0.9,
        window: str = "hann",
        specs: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        from .measure import evaluate_specs, measure_transient_adc

        metrics = measure_transient_adc(
            raw_path,
            signal_node=signal_node,
            clk_node=clk_node,
            fs_hz=fs_hz,
            threshold=threshold,
            window=window,
        )
        res: dict[str, Any] = {"ok": metrics.n_fft > 0, "metrics": metrics.to_dict()}
        if specs:
            spec_res = evaluate_specs(specs, metrics.to_spec_measurements(), run_complete=metrics.n_fft > 0)
            res["spec_report"] = spec_res
            res["ok"] = bool(spec_res.get("all_passed", False))
        self._record_ledger("measure_adc", {"raw_path": str(raw_path), "enob": metrics.enob, "ok": res["ok"]})
        return res

    def size_loop(
        self,
        file_path: str | Path,
        ref: str,
        *,
        kind: str = "nmos",
        gm_over_id: float = 12.0,
        id_str: str = "50u",
        l_str: str = "180n",
        pdk: str = "sky130",
        sync_match: bool = True,
        run_sim: bool = False,
        work_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        sizing = self.size_gmid(kind=kind, gm_over_id=gm_over_id, id_str=id_str, l_str=l_str, pdk=pdk)
        patch = self.set_device(
            file_path,
            ref,
            {"w": str(sizing["w_formatted"]), "l": l_str},
            sync_match=sync_match,
        )
        val = self.validate(file_path)
        sim_res = None
        if run_sim and val.get("ok"):
            sim_res = self.sim(file_path, mode="op", work_dir=work_dir)
        ok = bool(patch.get("ok", True)) and bool(val.get("ok")) and (True if sim_res is None else bool(sim_res.get("ok")))
        self._record_ledger("size_loop", {"file": str(file_path), "ref": ref, "w": sizing["w_formatted"], "ok": ok})
        return {
            "ok": ok,
            "ref": ref,
            "sizing": sizing,
            "patch": patch,
            "validation_ok": bool(val.get("ok")),
            "sim": sim_res,
        }

    def monte_carlo(
        self,
        file_path: str | Path,
        spreads: Sequence[dict[str, Any]],
        *,
        n_runs: int = 10,
        seed: int = 42,
        out_node: str = "",
        in_node: str = "",
        dc_node: str = "",
        offset_nodes: tuple[str, str] | None = None,
        specs: Sequence[dict[str, Any]] | None = None,
        simulator: str = "ngspice",
        work_dir: str | Path | None = None,
        max_workers: int = 4,
        mpi_ranks: int = 1,
    ) -> dict[str, Any]:
        from .sim import ParamSpread, run_monte_carlo

        design = load_design(file_path)
        if not design.ok:
            return {"ok": False, "error": "Design failed validation."}
        ps = [
            ParamSpread(
                name=str(s["name"]),
                nominal=float(s["nominal"]),
                rel_sigma=float(s.get("rel_sigma", 0.0)),
                abs_sigma=float(s.get("abs_sigma", 0.0)),
            )
            for s in spreads
        ]
        res = run_monte_carlo(
            design,
            ps,
            n_runs=n_runs,
            seed=seed,
            out_node=out_node,
            in_node=in_node,
            dc_node=dc_node,
            offset_nodes=offset_nodes,
            specs=specs,
            simulator=simulator,
            work_dir=work_dir,
            max_workers=max_workers,
            mpi_ranks=mpi_ranks,
        )
        self._record_ledger(
            "monte_carlo",
            {"module": res.module, "n_runs": res.n_runs, "yield_pct": res.yield_pct, "ok": res.ok},
        )
        return res.to_dict()

    def optimize_specs(
        self,
        file_path: str | Path,
        *,
        param_name: str = "",
        lo: float | None = None,
        hi: float | None = None,
        out_node: str,
        specs: Sequence[dict[str, Any]],
        in_node: str = "",
        max_iters: int = 6,
        log_space: bool = True,
        work_dir: str | Path | None = None,
        param_specs: Sequence[dict[str, Any]] | None = None,
        method: str = "coordinate",
        max_evals: int = 24,
        corners: Sequence[dict[str, Any]] | None = None,
        mc_spreads: Sequence[dict[str, Any]] | None = None,
        mc_runs: int = 0,
        min_yield_pct: float = 0.0,
        pareto: bool = False,
    ) -> dict[str, Any]:
        """Closed-loop single- or multi-parameter search via transact_edits -> ngspice -> measure -> @spec."""
        import math
        import re

        from .fmt import normalize_eng_number, parse_eng_number
        from .measure import evaluate_specs, measure_raw_file

        target = Path(file_path)
        legacy_single = param_specs is None
        if legacy_single:
            if not param_name or lo is None or hi is None:
                raise ValueError("Provide either 'param_specs' or ('param_name', 'lo', 'hi').")
            p_specs = [
                {
                    "name": str(param_name),
                    "lo": float(lo),
                    "hi": float(hi),
                    "log_space": bool(log_space),
                    "rel_step": 0.25,
                }
            ]
            eff_method = "grid" if method == "coordinate" else str(method).strip().lower()
            eval_budget = max(2, min(int(max_iters), 20)) if eff_method == "grid" else max(2, min(int(max_evals), 64))
        else:
            p_specs = []
            for entry in param_specs:
                p_lo = float(entry["lo"])
                p_hi = float(entry["hi"])
                p_log = bool(entry.get("log_space", True)) and p_lo > 0.0 and p_hi > 0.0
                p_specs.append(
                    {
                        "name": str(entry["name"]).strip(),
                        "lo": p_lo,
                        "hi": p_hi,
                        "log_space": p_log,
                        "rel_step": max(0.05, min(0.5, float(entry.get("rel_step", 0.25)))),
                    }
                )
            if not p_specs:
                raise ValueError("param_specs must contain at least one parameter specification.")
            eff_method = str(method or "coordinate").strip().lower()
            eval_budget = max(2, min(int(max_evals), 64))

        if eff_method not in ("grid", "coordinate", "nelder_mead"):
            raise ValueError(f"Unsupported optimization method '{eff_method}'. Use 'grid', 'coordinate', or 'nelder_mead'.")

        dim = len(p_specs)
        for ps in p_specs:
            if ps["lo"] <= 0.0:
                ps["log_space"] = False

        def _u_to_val(j: int, u: float) -> float:
            ps = p_specs[j]
            u_c = max(0.0, min(1.0, float(u)))
            if ps["log_space"]:
                return 10.0 ** (math.log10(ps["lo"]) + (math.log10(ps["hi"]) - math.log10(ps["lo"])) * u_c)
            return ps["lo"] + (ps["hi"] - ps["lo"]) * u_c

        def _val_to_u(j: int, val: float) -> float:
            ps = p_specs[j]
            lo_v, hi_v = ps["lo"], ps["hi"]
            if hi_v <= lo_v:
                return 0.5
            v_c = max(lo_v, min(hi_v, float(val)))
            if ps["log_space"]:
                return (math.log10(v_c) - math.log10(lo_v)) / (math.log10(hi_v) - math.log10(lo_v))
            return (v_c - lo_v) / (hi_v - lo_v)

        def _spec_deficit(verdict: dict[str, Any], meas: dict[str, float | None], run_ok: bool) -> float:
            if not run_ok:
                return 1e4
            cond_re = re.compile(r"^(>=|<=|>|<|==)\s*([0-9.eE+-]+[a-zA-Z]*)$")
            total = 0.0
            for v in verdict.get("verdicts", []):
                if v.get("judgment") == "pass" or v.get("judgment") == "unconstrained":
                    continue
                val = v.get("value")
                cond = str(v.get("condition") or "").strip()
                m = cond_re.match(cond)
                if val is None or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or not m:
                    total += 10.0
                    continue
                op, thr_tok = m.group(1), m.group(2)
                thr = parse_eng_number(thr_tok)
                if thr is None:
                    total += 10.0
                    continue
                scale = max(abs(thr), 1.0)
                fv = float(val)
                if op in (">=", ">"):
                    total += max(0.0, (thr - fv) / scale)
                elif op in ("<=", "<"):
                    total += max(0.0, (fv - thr) / scale)
                else:
                    total += abs(fv - thr) / scale
            # Tiny power tie-breaker so equal-deficit points prefer lower power
            pwr = meas.get("dc_power_w")
            if isinstance(pwr, (int, float)) and math.isfinite(float(pwr)) and float(pwr) > 0.0:
                total += 1e-4 * min(float(pwr), 1.0)
            return total

        def _build_transact_ops(param_vals: dict[str, str]) -> list[dict[str, Any]]:
            ops: list[dict[str, Any]] = []
            for pname, vstr in param_vals.items():
                if "." in pname:
                    ref, attr = pname.split(".", 1)
                    ops.append({"op": "set_device", "ref": ref, "updates": {attr: vstr}, "sync_match": True})
                else:
                    ops.append({"op": "set_param", "name": pname, "value": vstr})
            return ops

        base_work = Path(work_dir) if work_dir else self.cache_dir / f"opt_{target.stem}"
        history: list[dict[str, Any]] = []
        eval_cache: dict[tuple[float, ...], dict[str, Any]] = {}
        best_rec: dict[str, Any] | None = None
        converged = False

        def _evaluate(u_vec: list[float]) -> dict[str, Any]:
            nonlocal best_rec, converged
            key = tuple(round(max(0.0, min(1.0, float(x))), 4) for x in u_vec)
            if key in eval_cache:
                return eval_cache[key]

            idx = len(history)
            param_vals = {
                p_specs[j]["name"]: normalize_eng_number(f"{_u_to_val(j, key[j]):.6g}")
                for j in range(dim)
            }
            tx = transact_edits(target, _build_transact_ops(param_vals))
            meas: dict[str, float | None] = {}
            corner_list = list(corners) if corners else [{"name": "nom", "temp_c": None}]
            worst_deficit = -1.0
            worst_verdict: dict[str, Any] | None = None
            worst_meas: dict[str, float | None] = {}
            all_corners_ok = bool(tx.ok)
            if tx.ok:
                for c_idx, corner in enumerate(corner_list):
                    c_name = str(corner.get("name", f"c{c_idx}"))
                    c_temp = corner.get("temp_c")
                    sim_res = self.sim(
                        target,
                        mode="full",
                        work_dir=base_work / f"iter_{idx:02d}_{c_name}",
                        temp_c=float(c_temp) if c_temp is not None else None,
                    )
                    c_ok = bool(sim_res.get("ok"))
                    c_meas: dict[str, float | None] = {}
                    if c_ok and sim_res.get("raw_path"):
                        rep = measure_raw_file(sim_res["raw_path"], out_node=out_node, in_node=in_node)
                        ac = rep.get("ac") or {}
                        c_meas["dc_gain_db"] = ac.get("dc_gain_db")
                        c_meas["bw_3db_hz"] = ac.get("bw_3db_hz")
                        c_meas["ugbw_hz"] = ac.get("ugbw_hz")
                        c_meas["phase_margin_deg"] = ac.get("phase_margin_deg")
                        c_meas["dc_power_w"] = rep.get("dc_power_w")
                    c_verd = evaluate_specs(specs, c_meas, run_complete=c_ok)
                    c_def = _spec_deficit(c_verd, c_meas, c_ok)
                    all_corners_ok = all_corners_ok and c_ok and bool(c_verd.get("all_passed", False))
                    if c_def > worst_deficit:
                        worst_deficit = c_def
                        worst_verdict = c_verd
                        worst_meas = c_meas
            meas = worst_meas
            verdict = worst_verdict or evaluate_specs(specs, meas, run_complete=False)
            passed_cnt = sum(1 for v in verdict.get("verdicts", []) if v.get("judgment") == "pass")
            all_ok = bool(all_corners_ok and verdict.get("all_passed", False))
            cost = worst_deficit if worst_deficit >= 0.0 else _spec_deficit(verdict, meas, False)

            mc_yield_pct: float | None = None
            if mc_spreads and mc_runs > 0 and all_ok:
                mc_res = self.monte_carlo(
                    target,
                    mc_spreads,
                    n_runs=int(mc_runs),
                    out_node=out_node,
                    in_node=in_node,
                    specs=specs,
                    work_dir=base_work / f"iter_{idx:02d}_mc",
                )
                mc_yield_pct = float(mc_res.get("yield_pct", 0.0))
                if mc_yield_pct < float(min_yield_pct):
                    all_ok = False
                    cost += (float(min_yield_pct) - mc_yield_pct) / 100.0
            spec_summary = [
                {
                    "name": v.get("name"),
                    "judgment": v.get("judgment"),
                    "value": round(float(v["value"]), 4) if isinstance(v.get("value"), (int, float)) else None,
                    "condition": v.get("condition"),
                }
                for v in verdict.get("verdicts", [])
            ]
            rec: dict[str, Any] = {
                "iter": idx,
                "params": param_vals,
                "cost": round(cost, 6),
                "passed_count": passed_cnt,
                "all_passed": all_ok,
                "spec_summary": spec_summary,
                "u": list(key),
                "area_proxy": round(sum(key) / max(1, dim), 4),
                "power_w": meas.get("dc_power_w"),
                "worst_case_pvt_margin": round(-cost, 6),
                "mc_yield_pct": mc_yield_pct,
            }
            if legacy_single:
                rec["param"] = p_specs[0]["name"]
                rec["value"] = param_vals[p_specs[0]["name"]]
                rec["metrics"] = meas

            history.append(rec)
            eval_cache[key] = rec

            if best_rec is None or (
                (all_ok and not best_rec["all_passed"])
                or (all_ok == best_rec["all_passed"] and (passed_cnt > best_rec["passed_count"] or (passed_cnt == best_rec["passed_count"] and cost < best_rec["cost"])))
            ):
                best_rec = rec
            if all_ok and not pareto:
                converged = True
            return rec

        # Determine starting point from current file params (fallback midpoint 0.5)
        init_doc = json.loads(target.read_text(encoding="utf-8"))
        init_params = dict(init_doc.get("params") or {})
        u_start: list[float] = []
        for j, ps in enumerate(p_specs):
            raw_v = init_params.get(ps["name"])
            parsed = parse_eng_number(str(raw_v)) if raw_v is not None else None
            u_start.append(_val_to_u(j, parsed) if parsed is not None else 0.5)

        if eff_method == "grid":
            if dim == 1:
                for i in range(eval_budget):
                    u_pt = [i / max(1, eval_budget - 1)]
                    _evaluate(u_pt)
                    if converged:
                        break
            else:
                pts_per_axis = max(2, int(round(eval_budget ** (1.0 / dim))))
                from itertools import product

                axes = [[i / (pts_per_axis - 1) for i in range(pts_per_axis)] for _ in range(dim)]
                for combo in product(*axes):
                    if len(history) >= eval_budget or converged:
                        break
                    _evaluate(list(combo))

        elif eff_method == "coordinate":
            cur = _evaluate(u_start)
            steps = [float(ps["rel_step"]) for ps in p_specs]
            while len(history) < eval_budget and not converged and max(steps) >= 0.02:
                improved = False
                for j in range(dim):
                    if len(history) >= eval_budget or converged:
                        break
                    for sign in (1.0, -1.0):
                        if len(history) >= eval_budget or converged:
                            break
                        cand_u = list(cur["u"])
                        cand_u[j] = max(0.0, min(1.0, cand_u[j] + sign * steps[j]))
                        if abs(cand_u[j] - cur["u"][j]) < 1e-4:
                            continue
                        cand = _evaluate(cand_u)
                        if cand["cost"] < cur["cost"] - 1e-9 or (cand["all_passed"] and not cur["all_passed"]):
                            cur = cand
                            improved = True
                            break
                if not improved:
                    steps = [s * 0.5 for s in steps]

        elif eff_method == "nelder_mead":
            simplex: list[dict[str, Any]] = [_evaluate(u_start)]
            for j in range(dim):
                if len(history) >= eval_budget or converged:
                    break
                v = list(u_start)
                step_j = float(p_specs[j]["rel_step"])
                v[j] = v[j] + step_j if v[j] + step_j <= 1.0 else max(0.0, v[j] - step_j)
                simplex.append(_evaluate(v))

            while len(history) < eval_budget and not converged and len(simplex) == dim + 1:
                simplex.sort(key=lambda r: (0 if r["all_passed"] else 1, r["cost"]))
                centroid = [sum(s["u"][j] for s in simplex[:-1]) / dim for j in range(dim)]
                worst = simplex[-1]

                # Reflection
                xr = [max(0.0, min(1.0, centroid[j] + (centroid[j] - worst["u"][j]))) for j in range(dim)]
                fr = _evaluate(xr)
                if converged or len(history) >= eval_budget:
                    break
                if simplex[0]["cost"] <= fr["cost"] < simplex[-2]["cost"]:
                    simplex[-1] = fr
                    continue
                if fr["cost"] < simplex[0]["cost"]:
                    xe = [max(0.0, min(1.0, centroid[j] + 2.0 * (xr[j] - centroid[j]))) for j in range(dim)]
                    fe = _evaluate(xe)
                    simplex[-1] = fe if fe["cost"] < fr["cost"] else fr
                    continue
                # Contraction
                xc = [max(0.0, min(1.0, centroid[j] + 0.5 * (worst["u"][j] - centroid[j]))) for j in range(dim)]
                fc = _evaluate(xc)
                if fc["cost"] < worst["cost"]:
                    simplex[-1] = fc
                    continue
                # Shrink toward best
                best_u = simplex[0]["u"]
                new_simplex = [simplex[0]]
                for s in simplex[1:]:
                    if len(history) >= eval_budget or converged:
                        break
                    xs = [max(0.0, min(1.0, best_u[j] + 0.5 * (s["u"][j] - best_u[j]))) for j in range(dim)]
                    new_simplex.append(_evaluate(xs))
                simplex = new_simplex

        # Ensure the file on disk holds the best evaluated parameter vector
        if best_rec is not None and history and history[-1]["params"] != best_rec["params"]:
            transact_edits(target, _build_transact_ops(best_rec["params"]))

        best_params = dict(best_rec["params"]) if best_rec is not None else {}
        first_name = p_specs[0]["name"]
        self._record_ledger(
            "optimize_specs",
            {
                "file": str(target),
                "params": [ps["name"] for ps in p_specs],
                "method": eff_method,
                "converged": converged,
                "evals": len(history),
            },
        )
        any_passed = any(bool(h.get("all_passed")) for h in history)
        pareto_frontier: list[dict[str, Any]] = []
        pool = [h for h in history if h.get("all_passed")] or history
        for cand in pool:
            c_pwr = float(cand["power_w"]) if isinstance(cand.get("power_w"), (int, float)) else 1e9
            c_area = float(cand.get("area_proxy", 1.0))
            c_cost = float(cand.get("cost", 1e9))
            c_yld = -(float(cand["mc_yield_pct"]) if isinstance(cand.get("mc_yield_pct"), (int, float)) else 0.0)
            c_vec = (c_pwr, c_area, c_cost, c_yld)
            dominated = False
            for other in pool:
                if other is cand:
                    continue
                o_pwr = float(other["power_w"]) if isinstance(other.get("power_w"), (int, float)) else 1e9
                o_vec = (
                    o_pwr,
                    float(other.get("area_proxy", 1.0)),
                    float(other.get("cost", 1e9)),
                    -(float(other["mc_yield_pct"]) if isinstance(other.get("mc_yield_pct"), (int, float)) else 0.0),
                )
                if all(o <= c for o, c in zip(o_vec, c_vec, strict=True)) and any(o < c for o, c in zip(o_vec, c_vec, strict=True)):
                    dominated = True
                    break
            if not dominated:
                pareto_frontier.append({k: v for k, v in cand.items() if k not in ("u", "spec_summary")})

        return {
            "ok": any_passed,
            "converged": any_passed,
            "method": eff_method,
            "param_name": first_name,
            "best_value": best_params.get(first_name),
            "best_params": best_params,
            "iterations": len(history),
            "evals": len(history),
            "pareto_frontier": pareto_frontier,
            "spec_summary": best_rec["spec_summary"] if best_rec is not None else [],
            "history": [
                {k: v for k, v in h.items() if k not in ("u", "spec_summary")}
                for h in history
            ],
        }

    def bench(self, *, suite: str = "analog_ip", k: int = 1, solver: str = "grid") -> dict[str, Any]:
        from .bench import run_benchmark_suite

        return run_benchmark_suite(suite=suite, k=k, solver=solver)

    def catalog(self, *, query: str = "", motif: str = "", suite: str = "", limit: int = 8) -> dict[str, Any]:
        from .bench import query_subcircuit_catalog

        return query_subcircuit_catalog(query=query, motif=motif, suite=suite, limit=limit)
