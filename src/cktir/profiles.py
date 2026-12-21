"""Declarative TargetProfile bindings decoupling logical CktIR topology from PDK/EDA models."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .expr import resolve_module_params
from .model import Design, Device, Diagnostic, Module
from .sdk import DomainManifest, get_builtin_manifest


@dataclass(frozen=True)
class DeviceBindingRule:
    """Maps a logical (kind, variant) pair to a target PDK/EDA model, symbol, and pin/param mapping."""

    kind: str
    variant: str = ""
    target_model: str = ""
    symbol: str = ""
    pin_map: dict[str, str] = field(default_factory=dict)
    param_map: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class TargetProfile:
    """Swappable PDK/EDA binding profile applied non-destructively to a CktIR Design."""

    name: str
    pdk: str = ""
    rules: tuple[DeviceBindingRule, ...] = ()
    extensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    pdk_manifest: str = ""


_BUILTIN_PROFILES: dict[str, TargetProfile] = {
    "sky130": TargetProfile(
        name="sky130",
        pdk="sky130",
        rules=(
            DeviceBindingRule("nmos", "svt", "sky130_fd_pr__nfet_01v8", "sky130_fd_pr/nfet_01v8.sym"),
            DeviceBindingRule("nmos", "lvt", "sky130_fd_pr__nfet_01v8_lvt", "sky130_fd_pr/nfet_01v8_lvt.sym"),
            DeviceBindingRule("nmos", "", "sky130_fd_pr__nfet_01v8", "sky130_fd_pr/nfet_01v8.sym"),
            DeviceBindingRule("pmos", "svt", "sky130_fd_pr__pfet_01v8", "sky130_fd_pr/pfet_01v8.sym"),
            DeviceBindingRule("pmos", "lvt", "sky130_fd_pr__pfet_01v8_lvt", "sky130_fd_pr/pfet_01v8_lvt.sym"),
            DeviceBindingRule("pmos", "", "sky130_fd_pr__pfet_01v8", "sky130_fd_pr/pfet_01v8.sym"),
        ),
    ),
    "gf180mcu": TargetProfile(
        name="gf180mcu",
        pdk="gf180mcu",
        rules=(
            DeviceBindingRule("nmos", "svt", "gf180mcu_fd_pr__nfet_03v3", "gf180mcu_fd_pr/nfet_03v3.sym"),
            DeviceBindingRule("nmos", "", "gf180mcu_fd_pr__nfet_03v3", "gf180mcu_fd_pr/nfet_03v3.sym"),
            DeviceBindingRule("pmos", "svt", "gf180mcu_fd_pr__pfet_03v3", "gf180mcu_fd_pr/pfet_03v3.sym"),
            DeviceBindingRule("pmos", "", "gf180mcu_fd_pr__pfet_03v3", "gf180mcu_fd_pr/pfet_03v3.sym"),
        ),
    ),
    "ihp_sg13g2": TargetProfile(
        name="ihp_sg13g2",
        pdk="ihp_sg13g2",
        rules=(
            DeviceBindingRule("nmos", "svt", "sg13_lv_nmos", "sg13g2_pr/sg13_lv_nmos.sym"),
            DeviceBindingRule("nmos", "", "sg13_lv_nmos", "sg13g2_pr/sg13_lv_nmos.sym"),
            DeviceBindingRule("pmos", "svt", "sg13_lv_pmos", "sg13g2_pr/sg13_lv_pmos.sym"),
            DeviceBindingRule("pmos", "", "sg13_lv_pmos", "sg13g2_pr/sg13_lv_pmos.sym"),
        ),
    ),
    "ltspice": TargetProfile(
        name="ltspice",
        pdk="generic",
        rules=(
            DeviceBindingRule("nmos", "", "nmos", "nmos4"),
            DeviceBindingRule("pmos", "", "pmos", "pmos4"),
        ),
    ),
}


def load_target_profile(name_or_path: str | Path) -> TargetProfile:
    """Load a built-in TargetProfile by name or from a JSON profile file."""
    key = str(name_or_path).strip()
    if key.lower() in _BUILTIN_PROFILES:
        return _BUILTIN_PROFILES[key.lower()]
    p = Path(key)
    if not p.is_file():
        raise ValueError(f"Unknown TargetProfile '{key}'. Built-in: {sorted(_BUILTIN_PROFILES)}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    rules = tuple(
        DeviceBindingRule(
            kind=str(r["kind"]), variant=str(r.get("variant", "")), target_model=str(r.get("target_model", "")),
            symbol=str(r.get("symbol", "")), pin_map=dict(r.get("pin_map") or {}), param_map=dict(r.get("param_map") or {}),
        )
        for r in raw.get("rules") or ()
    )
    return TargetProfile(
        name=str(raw.get("name", p.stem)), pdk=str(raw.get("pdk", "")), rules=rules,
        extensions=dict(raw.get("extensions") or {}), pdk_manifest=str(raw.get("pdk_manifest", "")),
    )


def resolve_manifest(profile: TargetProfile) -> DomainManifest | None:
    """Resolve the DomainManifest backing a TargetProfile (explicit pdk_manifest or pdk)."""
    key = (profile.pdk_manifest or profile.pdk).strip()
    return get_builtin_manifest(key) if key else None


def validate_target_profile(design: Design, profile: TargetProfile) -> list[Diagnostic]:
    """Validate design parameter envelopes and grids against the profile's DomainManifest."""
    manifest = resolve_manifest(profile)
    return manifest.validate_design(design) if manifest is not None else []


def _match_rule(dev: Device, rules: tuple[DeviceBindingRule, ...]) -> DeviceBindingRule | None:
    for r in rules:
        if r.kind == dev.kind and r.variant == dev.variant:
            return r
    for r in rules:
        if r.kind == dev.kind and r.variant == "":
            return r
    return None


def apply_target_profile(design: Design, profile: TargetProfile, *, fold_geometry: bool = False) -> Design:
    """Return a new Design with devices bound to target models/symbols (and optional PDK geometry folding)."""
    manifest = resolve_manifest(profile) if fold_geometry else None
    new_modules: dict[str, Module] = {}
    for mname, mod in design.modules.items():
        scope = resolve_module_params(mod) if manifest is not None else {}
        new_devs: dict[str, Device] = {}
        for ref, dev in mod.devices.items():
            rule = _match_rule(dev, profile.rules)
            if rule is None and (manifest is None or dev.kind not in ("nmos", "pmos")):
                new_devs[ref] = dev
                continue
            params = {rule.param_map.get(k, k): v for k, v in dev.params.items()} if rule else dict(dev.params)
            pins = {rule.pin_map.get(k, k): v for k, v in dev.pins.items()} if rule else dict(dev.pins)
            exts = {ns: dict(v) for ns, v in dev.extensions.items()}
            if rule and rule.target_model:
                params["md"] = rule.target_model
            if rule and rule.symbol:
                exts.setdefault("profile", {})["symbol"] = rule.symbol
            if manifest is not None and dev.kind in ("nmos", "pmos"):
                lowered = manifest.lower_device(dev, scope)
                if "w_finger_formatted" in lowered:
                    params["w"] = lowered["w_finger_formatted"]
                if lowered.get("nf", 1) > 1 or "nf" in params:
                    params["nf"] = str(lowered["nf"])
                if lowered.get("m", 1) > 1 or "m" in params:
                    params["m"] = str(lowered["m"])
                if "B" not in pins and lowered.get("bulk"):
                    pins["B"] = lowered["bulk"]
            new_devs[ref] = replace(dev, pins=pins, params=params, extensions=exts)
        mod_exts = {ns: dict(v) for ns, v in mod.extensions.items()}
        for ns, payload in profile.extensions.items():
            mod_exts[ns] = dict(payload)
        mod_exts.setdefault("profile", {})["name"] = profile.name
        new_modules[mname] = replace(mod, devices=new_devs, extensions=mod_exts)
    return replace(design, root=new_modules[design.root.name], modules=new_modules)
