"""Core AST data structures for CktIR v0.1."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class KindSpec:
    """Canonical pin and prefix specification for a CktIR device kind."""

    kind: str
    spice_prefix: str
    positional_pins: tuple[str, ...]
    optional_pins: tuple[str, ...] = ()


DEVICE_SPECS: dict[str, KindSpec] = {
    "res": KindSpec("res", "R", ("P", "N"), ("B", "SUB")), "cap": KindSpec("cap", "C", ("P", "N"), ("B", "SUB", "CTRL")),
    "ind": KindSpec("ind", "L", ("P", "N"), ("B", "SUB")), "diode": KindSpec("diode", "D", ("A", "K"), ("B", "SUB")),
    "nmos": KindSpec("nmos", "M", ("D", "G", "S"), ("B", "SUB", "DNW", "ISO")),
    "pmos": KindSpec("pmos", "M", ("D", "G", "S"), ("B", "SUB", "DNW", "ISO")),
    "npn": KindSpec("npn", "Q", ("C", "B", "E"), ("SUB",)), "pnp": KindSpec("pnp", "Q", ("C", "B", "E"), ("SUB",)),
    "vsrc": KindSpec("vsrc", "V", ("P", "N")), "isrc": KindSpec("isrc", "I", ("P", "N")),
    "vcvs": KindSpec("vcvs", "E", ("P", "N", "CP", "CN")), "vccs": KindSpec("vccs", "G", ("P", "N", "CP", "CN")),
    "ccvs": KindSpec("ccvs", "H", ("P", "N", "CP", "CN")), "cccs": KindSpec("cccs", "F", ("P", "N", "CP", "CN")),
    "mutual": KindSpec("mutual", "K", ()), "vswitch": KindSpec("vswitch", "S", ("P", "N", "CP", "CN")),
    "bsrc": KindSpec("bsrc", "B", ("P", "N")),
}

PORT_DIRECTIONS = frozenset({"in", "out", "inout"})


@dataclass(frozen=True)
class Diagnostic:
    """Validation issue emitted during parsing or linting."""

    code: str
    severity: str  # "error" | "warning"
    message: str
    location: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity, "message": self.message, "location": self.location}


@dataclass
class Port:
    """Module interface port declaration."""

    name: str
    direction: str
    category: str = "signal"
    attrs: dict[str, str] = field(default_factory=dict)


@dataclass
class Device:
    """Primitive circuit element."""

    ref: str
    kind: str
    variant: str
    pins: dict[str, str]
    value: str | None = None
    params: dict[str, str] = field(default_factory=dict)
    extensions: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class Instance:
    """Hierarchical submodule instantiation."""

    name: str
    module_name: str
    pin_bindings: dict[str, str]
    param_bindings: dict[str, str] = field(default_factory=dict)
    extensions: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class PortBus:
    """Pre-expansion vector bus descriptor for a module port declaration."""

    raw_name: str
    members: tuple[str, ...]
    direction: str
    category: str = "signal"


@dataclass(frozen=True)
class DeviceArray:
    """Pre-expansion vector array descriptor for a device declaration."""

    raw_ref: str
    kind: str
    variant: str
    members: tuple[str, ...]
    pin_bindings: dict[str, str]
    value: str | None = None
    params: dict[str, str] = field(default_factory=dict)
    weight_mode: str = "uniform"  # "uniform" | "binary_weighted" | "heterogeneous"
    weights: tuple[str, ...] = ()


@dataclass(frozen=True)
class InstanceArray:
    """Pre-expansion vector array descriptor for a submodule instance declaration."""

    raw_name: str
    module_name: str
    members: tuple[str, ...]
    pin_bindings: dict[str, str]
    param_bindings: dict[str, str] = field(default_factory=dict)


@dataclass
class Module:
    """Single CktIR module or testbench definition."""

    name: str
    kind: str = "module"  # "module" | "testbench"
    desc: str = ""
    params: dict[str, str] = field(default_factory=dict)
    imports: dict[str, str] = field(default_factory=dict)
    ports: dict[str, Port] = field(default_factory=dict)
    devices: dict[str, Device] = field(default_factory=dict)
    instances: dict[str, Instance] = field(default_factory=dict)
    constraints: dict[str, Any] = field(default_factory=dict)
    hints: dict[str, Any] = field(default_factory=dict)
    sim: dict[str, Any] = field(default_factory=dict)
    specs: list[dict[str, Any]] = field(default_factory=list)
    semantics: dict[str, Any] = field(default_factory=dict)
    extensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    source_path: Path | None = None
    port_buses: tuple[PortBus, ...] = ()
    device_arrays: tuple[DeviceArray, ...] = ()
    instance_arrays: tuple[InstanceArray, ...] = ()


@dataclass
class Design:
    """Loaded design graph containing the root module and all resolved imports."""

    root: Module
    modules: dict[str, Module] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(d.severity == "error" for d in self.diagnostics)
