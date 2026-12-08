"""CktIR: Open-source, AI-native Circuit Intermediate Representation."""
from __future__ import annotations

from .backend import (
    SpiceBackend,
    discover_backends,
    emit_netlist,
    get_backend,
    list_backends,
    register_backend,
)
from .erc import lint_design
from .fmt import format_ckt_dict, format_ckt_json, normalize_eng_number, parse_eng_number
from .model import Design, Device, Diagnostic, Instance, Module, Port
from .parser import load_design, parse_design_dict
from .render_svg import render_module_svg

__version__ = "0.1.1"

__all__ = [
    "Design",
    "Device",
    "Diagnostic",
    "Instance",
    "Module",
    "Port",
    "SpiceBackend",
    "__version__",
    "discover_backends",
    "emit_netlist",
    "format_ckt_dict",
    "format_ckt_json",
    "get_backend",
    "lint_design",
    "list_backends",
    "load_design",
    "normalize_eng_number",
    "parse_design_dict",
    "parse_eng_number",
    "register_backend",
    "render_module_svg",
]
