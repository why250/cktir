"""Declarative Backend Plugin SDK, PDK device alignment, and dual-track verification contracts."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .expr import eval_param_expr, resolve_module_params
from .model import Design, Device, Diagnostic


@dataclass(frozen=True)
class ParamEnvelope:
    """Allowed numerical range for a device geometry/electrical parameter."""

    min_val: float | None = None
    max_val: float | None = None


@dataclass(frozen=True)
class DeviceAlignment:
    """Deterministic mapping from (kind, variant) to a target PDK/EDA primitive."""

    kind: str
    variant: str
    target_model: str
    spice_prefix: str = ""
    pin_order: tuple[str, ...] = ()
    envelopes: dict[str, ParamEnvelope] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationContract:
    """Dual-track fidelity contract: process_exact vs functional_equiv."""

    track: str  # "process_exact" | "functional_equiv"
    pdk_name: str
    approved_analyses: tuple[str, ...] = ("op", "dc", "ac", "tran")
    notes: str = ""


@dataclass
class DomainManifest:
    """Declarative domain/PDK plugin manifest (domain_manifest.json + align_parts.json)."""

    name: str
    version: str
    contract: VerificationContract
    alignments: dict[tuple[str, str], DeviceAlignment] = field(default_factory=dict)

    def resolve_device(self, dev: Device) -> DeviceAlignment | None:
        return self.alignments.get((dev.kind, dev.variant)) or self.alignments.get((dev.kind, "*"))

    def validate_design(self, design: Design) -> list[Diagnostic]:
        """Validate parameter envelopes and alignment coverage against this manifest."""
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
            al = DeviceAlignment(
                kind=str(item["kind"]),
                variant=str(item["variant"]),
                target_model=str(item["target_model"]),
                spice_prefix=str(item.get("spice_prefix") or ""),
                pin_order=tuple(item.get("pin_order") or ()),
                envelopes=envs,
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
    return DomainManifest(
        name="sky130",
        version="0.5.0",
        contract=VerificationContract(
            track="process_exact",
            pdk_name="sky130A",
            approved_analyses=("op", "dc", "ac", "tran"),
            notes="Open-source SkyWater 130nm PDK device alignment preset.",
        ),
        alignments={
            ("nmos", "svt"): DeviceAlignment("nmos", "svt", "sky130_fd_pr__nfet_01v8", "X", ("D", "G", "S", "B"), mos_env),
            ("nmos", "std"): DeviceAlignment("nmos", "std", "sky130_fd_pr__nfet_01v8", "X", ("D", "G", "S", "B"), mos_env),
            ("nmos", "lvt"): DeviceAlignment("nmos", "lvt", "sky130_fd_pr__nfet_01v8_lvt", "X", ("D", "G", "S", "B"), mos_env),
            ("pmos", "svt"): DeviceAlignment("pmos", "svt", "sky130_fd_pr__pfet_01v8", "X", ("D", "G", "S", "B"), mos_env),
            ("pmos", "std"): DeviceAlignment("pmos", "std", "sky130_fd_pr__pfet_01v8", "X", ("D", "G", "S", "B"), mos_env),
            ("pmos", "lvt"): DeviceAlignment("pmos", "lvt", "sky130_fd_pr__pfet_01v8_lvt", "X", ("D", "G", "S", "B"), mos_env),
            ("res", "poly"): DeviceAlignment("res", "poly", "sky130_fd_pr__res_high_po_0p35", "X", ("P", "N", "B")),
            ("cap", "mim"): DeviceAlignment("cap", "mim", "sky130_fd_pr__cap_mim_m3_1", "X", ("P", "N")),
        },
    )
