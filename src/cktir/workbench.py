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
from .gmid import audit_dc_op_soa, size_mosfet_gmid
from .import_spice import import_spice_file
from .index import build_design_index, build_directory_index, format_index_text
from .measure import measure_raw_file
from .parser import load_design
from .refactor import rename_net, set_device_params, transact_edits
from .render_svg import compile_schematic
from .svs import check_svs


class WorkbenchKernel:
    """Shared stateless/isolated Python kernel for CLI, MCP, and Local Web UI."""

    def __init__(self, *, state_dir: str | Path | None = None) -> None:
        self.state_dir = Path(state_dir) if state_dir else Path.home() / ".cktir"
        self.cache_dir = self.state_dir / "cache"
        self.trash_dir = self.state_dir / "trash"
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
    ) -> dict[str, Any]:
        design = load_design(file_path)
        target = design.modules[module] if module else design.root
        compiled = compile_schematic(target, dc_op=dc_op)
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
        return size_mosfet_gmid(kind=kind, gm_over_id=gm_over_id, id_a=id_a, l_m=l_m, pdk=pdk).to_dict()

    def measure(
        self,
        raw_path: str | Path,
        *,
        out_node: str,
        in_node: str = "",
        supply_source: str = "v_dd",
        supply_node: str = "vdd",
    ) -> dict[str, Any]:
        return measure_raw_file(
            raw_path,
            out_node=out_node,
            in_node=in_node,
            supply_source=supply_source,
            supply_node=supply_node,
        )

    def import_spice(self, spice_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
        written = import_spice_file(spice_path, out_dir)
        self._record_ledger("import_spice", {"source": str(spice_path), "written": [str(p) for p in written]})
        return {"written": [str(p) for p in written]}
