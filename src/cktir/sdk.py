"""Declarative Backend Plugin SDK, PDK device alignment, lowering operators, and dual-track contracts."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .expr import eval_param_expr, resolve_module_params
from .fmt import normalize_eng_number
from .model import Design, Device, Diagnostic


@dataclass(frozen=True)
class ParamEnvelope:
    """Allowed numerical range for a device geometry/electrical parameter."""

    min_val: float | None = None
    max_val: float | None = None


@dataclass(frozen=True)
class LoweringRule:
    """Declarative PDK physical lowering parameters (multi-finger folding, bin limits, grid, bulk ties)."""

    max_finger_w: float | None = None
    max_bin_w: float | None = None
    w_grid: float | None = None
    l_grid: float | None = None
    default_bulk_n: str = "VSS"
    default_bulk_p: str = "VDD"


@dataclass(frozen=True)
class DeviceAlignment:
    """Deterministic mapping from (kind, variant) to a target PDK/EDA primitive."""

    kind: str
    variant: str
    target_model: str
    spice_prefix: str = ""
    pin_order: tuple[str, ...] = ()
    envelopes: dict[str, ParamEnvelope] = field(default_factory=dict)
    lowering: LoweringRule | None = None


@dataclass(frozen=True)
class VerificationContract:
    """Dual-track fidelity contract: process_exact vs functional_equiv."""

    track: str  # "process_exact" | "functional_equiv"
    pdk_name: str
    approved_analyses: tuple[str, ...] = ("op", "dc", "ac", "tran")
    notes: str = ""


def _is_on_grid(val: float, grid: float, tol: float = 1e-12) -> bool:
    if grid <= 0:
        return True
    rem = abs(val / grid - round(val / grid)) * grid
    return rem <= tol


@dataclass
class DomainManifest:
    """Declarative domain/PDK plugin manifest (domain_manifest.json + align_parts.json)."""

    name: str
    version: str
    contract: VerificationContract
    alignments: dict[tuple[str, str], DeviceAlignment] = field(default_factory=dict)
    pdk_lib_relpaths: dict[str, str] = field(default_factory=dict)

    def resolve_device(self, dev: Device) -> DeviceAlignment | None:
        return self.alignments.get((dev.kind, dev.variant)) or self.alignments.get((dev.kind, "*"))

    def lower_device(self, dev: Device, scope: dict[str, float] | None = None) -> dict[str, Any]:
        """Apply declarative PDK lowering (W/nf folding, m replication, bulk tie, grid checks) without mutating IR."""
        rule = self.resolve_device(dev)
        sc = scope or {}
        lowered: dict[str, Any] = {
            "ref": dev.ref,
            "kind": dev.kind,
            "variant": dev.variant,
            "target_model": rule.target_model if rule else f"{dev.kind}.{dev.variant}",
            "spice_prefix": rule.spice_prefix if rule else "",
            "grid_warnings": [],
        }
        w_val = eval_param_expr(dev.params["w"], sc) if "w" in dev.params else None
        l_val = eval_param_expr(dev.params["l"], sc) if "l" in dev.params else None
        m_val = int(round(eval_param_expr(dev.params["m"], sc))) if "m" in dev.params else 1
        nf_explicit = int(round(eval_param_expr(dev.params["nf"], sc))) if "nf" in dev.params else None

        lr = rule.lowering if rule else None
        nf = nf_explicit if nf_explicit is not None else 1
        m_eff = max(1, m_val)
        w_finger = w_val
        bin_folded = False
        if w_val is not None and lr and lr.max_bin_w and w_val > lr.max_bin_w:
            # Split wide devices exceeding PDK model-bin width into legal multiplier m_eff * sub-bin width
            bin_mult = max(1, math.ceil(w_val / lr.max_bin_w))
            m_eff *= bin_mult
            w_per_inst = w_val / bin_mult
            bin_folded = True
        else:
            w_per_inst = w_val

        if w_per_inst is not None and nf_explicit is None and lr and lr.max_finger_w and w_per_inst > lr.max_finger_w:
            nf = max(1, math.ceil(w_per_inst / lr.max_finger_w))
            w_finger = w_per_inst / nf
        elif w_per_inst is not None and nf_explicit is not None and nf_explicit > 0:
            w_finger = w_per_inst / nf_explicit
        else:
            w_finger = w_per_inst

        if lr:
            if w_finger is not None and lr.w_grid and not _is_on_grid(w_finger, lr.w_grid):
                lowered["grid_warnings"].append(
                    f"w_finger={w_finger:.4g} is off {self.name} w_grid={lr.w_grid:.3g}"
                )
            if l_val is not None and lr.l_grid and not _is_on_grid(l_val, lr.l_grid):
                lowered["grid_warnings"].append(
                    f"l={l_val:.4g} is off {self.name} l_grid={lr.l_grid:.3g}"
                )

        if dev.kind in ("nmos", "pmos"):
            default_bulk = (lr.default_bulk_n if dev.kind == "nmos" else lr.default_bulk_p) if lr else (
                "VSS" if dev.kind == "nmos" else "VDD"
            )
            lowered["bulk"] = dev.pins.get("B") or default_bulk
            lowered["nf"] = nf
            lowered["m"] = m_eff
            lowered["bin_folded"] = bin_folded
            if w_finger is not None:
                lowered["w_finger"] = w_finger
                lowered["w_finger_formatted"] = normalize_eng_number(f"{w_finger:.6g}")
            if l_val is not None:
                lowered["l"] = l_val
                lowered["l_formatted"] = normalize_eng_number(f"{l_val:.6g}")
        return lowered

    def validate_design(self, design: Design) -> list[Diagnostic]:
        """Validate parameter envelopes, manufacturing grids, and alignment coverage against this manifest."""
        diags: list[Diagnostic] = []
        for mod in design.modules.values():
            scope = resolve_module_params(mod)
            for dev in mod.devices.values():
                rule = self.resolve_device(dev)
                if rule is None:
                    continue
                for pkey, env in rule.envelopes.items():
                    raw = dev.params.get(pkey)
                    if raw is None:
                        continue
                    try:
                        val = eval_param_expr(raw, scope)
                    except ValueError:
                        continue
                    if env.min_val is not None and val < env.min_val:
                        diags.append(
                            Diagnostic(
                                "PDK_ENVELOPE_VIOLATION",
                                "error",
                                f"Device '{dev.ref}' parameter '{pkey}={raw}' ({val:.3g}) is below {self.name} minimum {env.min_val:.3g}.",
                                f"{mod.name}.devices.{dev.ref}",
                            )
                        )
                    if env.max_val is not None and val > env.max_val:
                        diags.append(
                            Diagnostic(
                                "PDK_ENVELOPE_VIOLATION",
                                "error",
                                f"Device '{dev.ref}' parameter '{pkey}={raw}' ({val:.3g}) exceeds {self.name} maximum {env.max_val:.3g}.",
                                f"{mod.name}.devices.{dev.ref}",
                            )
                        )
                if rule.lowering is not None:
                    try:
                        lowered = self.lower_device(dev, scope)
                        for warn in lowered["grid_warnings"]:
                            diags.append(
                                Diagnostic(
                                    "PDK_GRID_WARNING",
                                    "warning",
                                    f"Device '{dev.ref}': {warn}.",
                                    f"{mod.name}.devices.{dev.ref}",
                                )
                            )
                    except ValueError:
                        pass
        return diags

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "contract": {
                "track": self.contract.track,
                "pdk_name": self.contract.pdk_name,
                "approved_analyses": list(self.contract.approved_analyses),
                "notes": self.contract.notes,
            },
            "alignments": [
                {
                    "kind": a.kind,
                    "variant": a.variant,
                    "target_model": a.target_model,
                    "spice_prefix": a.spice_prefix,
                    "pin_order": list(a.pin_order),
                    "envelopes": {
                        k: {"min": v.min_val, "max": v.max_val} for k, v in a.envelopes.items()
                    },
                    "lowering": (
                        {
                            "max_finger_w": a.lowering.max_finger_w,
                            "w_grid": a.lowering.w_grid,
                            "l_grid": a.lowering.l_grid,
                            "default_bulk_n": a.lowering.default_bulk_n,
                            "default_bulk_p": a.lowering.default_bulk_p,
                        }
                        if a.lowering
                        else None
                    ),
                }
                for a in self.alignments.values()
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DomainManifest:
        c = data["contract"]
        contract = VerificationContract(
            track=str(c["track"]),
            pdk_name=str(c["pdk_name"]),
            approved_analyses=tuple(c.get("approved_analyses") or ("op", "dc", "ac", "tran")),
            notes=str(c.get("notes") or ""),
        )
        alignments: dict[tuple[str, str], DeviceAlignment] = {}
        for item in data.get("alignments") or []:
            envs = {
                k: ParamEnvelope(min_val=v.get("min"), max_val=v.get("max"))
                for k, v in (item.get("envelopes") or {}).items()
            }
            lr_raw = item.get("lowering")
            lowering = (
                LoweringRule(
                    max_finger_w=lr_raw.get("max_finger_w"),
                    w_grid=lr_raw.get("w_grid"),
                    l_grid=lr_raw.get("l_grid"),
                    default_bulk_n=str(lr_raw.get("default_bulk_n", "VSS")),
                    default_bulk_p=str(lr_raw.get("default_bulk_p", "VDD")),
                )
                if lr_raw
                else None
            )
            al = DeviceAlignment(
                kind=str(item["kind"]),
                variant=str(item["variant"]),
                target_model=str(item["target_model"]),
                spice_prefix=str(item.get("spice_prefix") or ""),
                pin_order=tuple(item.get("pin_order") or ()),
                envelopes=envs,
                lowering=lowering,
            )
            alignments[(al.kind, al.variant)] = al
        return cls(name=str(data["name"]), version=str(data["version"]), contract=contract, alignments=alignments)

    @classmethod
    def load(cls, path: str | Path) -> DomainManifest:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


class MaterializerBackend(Protocol):
    """Extended BackendPlugin capable of materializing native EDA schematic/project files."""

    name: str

    def emit_netlist(self, design: Design) -> str:
        """Compile a validated Design into target netlist text."""

    def materialize(self, design: Design, out_dir: Path) -> list[Path]:
        """Materialize native EDA schematic/project files into out_dir."""


def sky130_manifest() -> DomainManifest:
    """Built-in open-source SkyWater SKY130 alignment manifest (process_exact)."""
    mos_env = {
        "w": ParamEnvelope(min_val=420e-9),
        "l": ParamEnvelope(min_val=150e-9),
    }
    mos_lower = LoweringRule(max_finger_w=10e-6, max_bin_w=100e-6, w_grid=5e-9, l_grid=5e-9)
    return DomainManifest(
        name="sky130",
        version="1.6.0",
        contract=VerificationContract(
            track="process_exact",
            pdk_name="sky130A",
            approved_analyses=("op", "dc", "ac", "tran"),
            notes="Open-source SkyWater 130nm PDK device alignment and lowering preset.",
        ),
        alignments={
            ("nmos", "svt"): DeviceAlignment("nmos", "svt", "sky130_fd_pr__nfet_01v8", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("nmos", "std"): DeviceAlignment("nmos", "std", "sky130_fd_pr__nfet_01v8", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("nmos", "lvt"): DeviceAlignment("nmos", "lvt", "sky130_fd_pr__nfet_01v8_lvt", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("pmos", "svt"): DeviceAlignment("pmos", "svt", "sky130_fd_pr__pfet_01v8", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("pmos", "std"): DeviceAlignment("pmos", "std", "sky130_fd_pr__pfet_01v8", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("pmos", "lvt"): DeviceAlignment("pmos", "lvt", "sky130_fd_pr__pfet_01v8_lvt", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("res", "poly"): DeviceAlignment("res", "poly", "sky130_fd_pr__res_high_po_0p35", "X", ("P", "N", "B")),
            ("cap", "mim"): DeviceAlignment("cap", "mim", "sky130_fd_pr__cap_mim_m3_1", "X", ("P", "N")),
        },
        pdk_lib_relpaths={
            "tt": "sky130A/libs.tech/ngspice/sky130.lib.spice",
            "ss": "sky130A/libs.tech/ngspice/sky130.lib.spice",
            "ff": "sky130A/libs.tech/ngspice/sky130.lib.spice",
            "sf": "sky130A/libs.tech/ngspice/sky130.lib.spice",
            "fs": "sky130A/libs.tech/ngspice/sky130.lib.spice",
        },
    )


def ihp_sg13g2_manifest() -> DomainManifest:
    """Built-in open-source IHP SG13G2 130nm BiCMOS alignment manifest (process_exact)."""
    mos_env = {
        "w": ParamEnvelope(min_val=150e-9),
        "l": ParamEnvelope(min_val=130e-9),
    }
    mos_lower = LoweringRule(max_finger_w=10e-6, max_bin_w=100e-6, w_grid=5e-9, l_grid=5e-9)
    return DomainManifest(
        name="ihp_sg13g2",
        version="1.6.0",
        contract=VerificationContract(
            track="process_exact",
            pdk_name="ihp-sg13g2",
            approved_analyses=("op", "dc", "ac", "tran"),
            notes="Open-source IHP SG13G2 130nm BiCMOS device alignment and lowering preset.",
        ),
        alignments={
            ("nmos", "svt"): DeviceAlignment("nmos", "svt", "sg13_lv_nmos", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("nmos", "std"): DeviceAlignment("nmos", "std", "sg13_lv_nmos", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("pmos", "svt"): DeviceAlignment("pmos", "svt", "sg13_lv_pmos", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("pmos", "std"): DeviceAlignment("pmos", "std", "sg13_lv_pmos", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("res", "poly"): DeviceAlignment("res", "poly", "rppd", "X", ("P", "N", "B")),
            ("cap", "mim"): DeviceAlignment("cap", "mim", "cap_cmim", "X", ("P", "N")),
        },
        pdk_lib_relpaths={
            "tt": "ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib",
            "ss": "ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib",
            "ff": "ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib",
        },
    )



def gf180mcu_manifest() -> DomainManifest:
    """Built-in open-source GlobalFoundries GF180MCU 180nm 3.3V alignment manifest (process_exact)."""
    mos_env = {
        "w": ParamEnvelope(min_val=220e-9),
        "l": ParamEnvelope(min_val=280e-9),
    }
    mos_lower = LoweringRule(max_finger_w=10e-6, max_bin_w=50e-6, w_grid=5e-9, l_grid=5e-9)
    return DomainManifest(
        name="gf180mcu",
        version="2.1.0",
        contract=VerificationContract(
            track="process_exact",
            pdk_name="gf180mcu",
            approved_analyses=("op", "dc", "ac", "tran"),
            notes="Open-source GlobalFoundries GF180MCU 180nm 3.3V device alignment and lowering preset.",
        ),
        alignments={
            ("nmos", "svt"): DeviceAlignment("nmos", "svt", "nfet_03v3", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("nmos", "std"): DeviceAlignment("nmos", "std", "nfet_03v3", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("pmos", "svt"): DeviceAlignment("pmos", "svt", "pfet_03v3", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("pmos", "std"): DeviceAlignment("pmos", "std", "pfet_03v3", "X", ("D", "G", "S", "B"), mos_env, mos_lower),
            ("res", "poly"): DeviceAlignment("res", "poly", "ppolyf_u", "X", ("P", "N", "B")),
            ("cap", "mim"): DeviceAlignment("cap", "mim", "cap_mim_2f0_m4m5_noshield", "X", ("P", "N")),
        },
        pdk_lib_relpaths={
            "tt": "gf180mcuD/libs.tech/ngspice/sm141064.ngspice",
            "ss": "gf180mcuD/libs.tech/ngspice/sm141064.ngspice",
            "ff": "gf180mcuD/libs.tech/ngspice/sm141064.ngspice",
        },
    )


def get_builtin_manifest(pdk_name: str) -> DomainManifest | None:
    """Return a built-in open-PDK DomainManifest by name (sky130, ihp_sg13g2, gf180mcu)."""
    key = pdk_name.strip().lower().replace("-", "_")
    if key in ("sky130", "sky130a"):
        return sky130_manifest()
    if key in ("ihp_sg13g2", "sg13g2", "ihp"):
        return ihp_sg13g2_manifest()
    if key in ("gf180mcu", "gf180mcud", "gf180"):
        return gf180mcu_manifest()
    return None


def resolve_pdk_model_pack(
    manifest: DomainManifest,
    *,
    pdk_root: str | Path | None = None,
    corner: str = "tt",
) -> Path | None:
    """Resolve a real foundry model-pack file from explicit pdk_root or $PDK_ROOT, else None."""
    root_raw = str(pdk_root).strip() if pdk_root is not None else os.environ.get("PDK_ROOT", "").strip()
    if not root_raw:
        return None
    root_path = Path(root_raw).expanduser()
    if root_path.is_file():
        return root_path
    if not root_path.is_dir():
        return None
    ckey = corner.strip().lower()
    rel = manifest.pdk_lib_relpaths.get(ckey) or manifest.pdk_lib_relpaths.get("tt")
    if not rel:
        return None
    cand = root_path / rel
    if cand.is_file():
        return cand
    # Also check when pdk_root already points inside the PDK variant dir (e.g. .../sky130A)
    parts = Path(rel).parts
    if len(parts) > 1:
        alt = root_path / Path(*parts[1:])
        if alt.is_file():
            return alt
    return None


@dataclass(frozen=True)
class FrozenRunSnapshot:
    """Content-hashed verification receipt binding IR, PDK, simulator version, solver options, and verdicts."""

    schema: str
    ir_merkle_hash: str
    pdk_name: str
    pdk_manifest_hash: str
    contract_track: str
    signoff_eligible: bool
    watermark: str
    simulator: str
    simulator_version: str
    solver_options: dict[str, Any]
    verdicts: dict[str, Any]
    snapshot_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "$schema": self.schema,
            "ir_merkle_hash": self.ir_merkle_hash,
            "pdk_name": self.pdk_name,
            "pdk_manifest_hash": self.pdk_manifest_hash,
            "contract_track": self.contract_track,
            "signoff_eligible": self.signoff_eligible,
            "watermark": self.watermark,
            "simulator": self.simulator,
            "simulator_version": self.simulator_version,
            "solver_options": self.solver_options,
            "verdicts": self.verdicts,
            "snapshot_sha256": self.snapshot_sha256,
        }


def verify_contract_analysis(
    contract: VerificationContract,
    analysis: str,
    *,
    temp_c: float = 27.0,
    min_temp_c: float = -55.0,
    max_temp_c: float = 175.0,
) -> list[Diagnostic]:
    """Validate an analysis and temperature against a dual-track VerificationContract."""
    diags: list[Diagnostic] = []
    an = analysis.strip().lower()
    if an not in tuple(a.lower() for a in contract.approved_analyses):
        diags.append(
            Diagnostic(
                "CONTRACT_ANALYSIS_DENIED",
                "error",
                f"Analysis '{analysis}' is not approved under {contract.pdk_name} ({contract.track}) contract; "
                f"approved: {list(contract.approved_analyses)}.",
            )
        )
    if temp_c < min_temp_c or temp_c > max_temp_c:
        diags.append(
            Diagnostic(
                "CONTRACT_TEMP_OUT_OF_RANGE",
                "error",
                f"Temperature {temp_c}C is outside contract bounds [{min_temp_c}C, {max_temp_c}C].",
            )
        )
    return diags


def create_frozen_run_snapshot(
    *,
    ir_merkle_hash: str,
    manifest: DomainManifest,
    simulator: str = "ngspice",
    simulator_version: str = "unknown",
    solver_options: dict[str, Any] | None = None,
    verdicts: dict[str, Any] | None = None,
    track_override: str = "",
) -> FrozenRunSnapshot:
    """Create a deterministic, content-hashed FrozenRunSnapshot enforcing dual-track signoff rules."""
    manifest_canonical = json.dumps(manifest.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    pdk_hash = hashlib.sha256(manifest_canonical).hexdigest()
    track = (track_override or manifest.contract.track).strip().lower()
    signoff = track in ("process_exact", "process_exact_pex")
    watermark = "" if signoff else "NON_SIGNOFF"
    opts = dict(solver_options or {})
    vmap = dict(verdicts or {})

    core = {
        "schema": "cktir/frozen_run_snapshot/v0.2",
        "ir_merkle_hash": ir_merkle_hash,
        "pdk_name": manifest.contract.pdk_name,
        "pdk_manifest_hash": pdk_hash,
        "contract_track": track,
        "signoff_eligible": signoff,
        "watermark": watermark,
        "simulator": simulator,
        "simulator_version": simulator_version,
        "solver_options": opts,
        "verdicts": vmap,
    }
    snap_hash = hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return FrozenRunSnapshot(
        schema=core["schema"],
        ir_merkle_hash=ir_merkle_hash,
        pdk_name=manifest.contract.pdk_name,
        pdk_manifest_hash=pdk_hash,
        contract_track=track,
        signoff_eligible=signoff,
        watermark=watermark,
        simulator=simulator,
        simulator_version=simulator_version,
        solver_options=opts,
        verdicts=vmap,
        snapshot_sha256=snap_hash,
    )


def check_plugin_compliance(backend: Any, design: Design) -> dict[str, Any]:
    """Run standardized compliance checks against a BackendPlugin / MaterializerBackend."""
    checks: list[dict[str, Any]] = []
    name = getattr(backend, "name", "")
    checks.append({"check": "has_name", "ok": isinstance(name, str) and bool(name.strip())})

    has_emit = callable(getattr(backend, "emit_netlist", None))
    checks.append({"check": "has_emit_netlist", "ok": has_emit})
    if has_emit:
        out1 = backend.emit_netlist(design)
        out2 = backend.emit_netlist(design)
        checks.append({"check": "emit_non_empty", "ok": isinstance(out1, str) and len(out1.strip()) > 0})
        checks.append({"check": "emit_deterministic", "ok": out1 == out2})

    has_mat = callable(getattr(backend, "materialize", None))
    if has_mat:
        with tempfile.TemporaryDirectory(prefix="cktir_pchk_") as tmp:
            files = backend.materialize(design, Path(tmp))
            ok_mat = isinstance(files, list) and len(files) >= 1 and all(Path(f).is_file() for f in files)
            checks.append({"check": "materialize_writes_files", "ok": ok_mat})

    passed = all(c["ok"] for c in checks)
    return {"ok": passed, "backend": name, "checks": checks}
