"""CktIR: Open-source, AI-native Circuit Intermediate Representation."""
from __future__ import annotations

from .backend import SpiceBackend, emit_netlist, get_backend, register_backend
from .model import Design, Device, Diagnostic, Instance, Module, Port
from .parser import load_design, parse_design_dict
from .render_svg import render_module_svg

__version__ = "0.1.0"

__all__ = [
    "Design",
    "Device",
    "Diagnostic",
    "Instance",
    "Module",
    "Port",
    "SpiceBackend",
    "__version__",
    "emit_netlist",
    "get_backend",
    "load_design",
    "parse_design_dict",
    "register_backend",
    "render_module_svg",
]
