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
from .expr import eval_param_expr, resolve_module_params
from .fmt import format_ckt_dict, format_ckt_json, normalize_eng_number, parse_eng_number
from .model import Design, Device, Diagnostic, Instance, Module, Port
from .motifs import Motif, classify_rails, detect_motifs
from .parser import load_design, parse_design_dict
from .raw_parser import RawFile, RawPlot, RawVariable, extract_dc_op, parse_raw_bytes, parse_raw_file
from .render_svg import CompiledSchematic, LayoutMetrics, compile_schematic, render_module_svg
from .sim import SimResult, SimulatorNotFoundError, run_simulation, write_dc_op_sidecar

__version__ = "0.3.0"

__all__ = [
    "Design",
    "Device",
    "Diagnostic",
    "Instance",
    "CompiledSchematic",
    "LayoutMetrics",
    "Module",
    "Motif",
    "Port",
    "RawFile",
    "RawPlot",
    "RawVariable",
    "SimResult",
    "SimulatorNotFoundError",
    "SpiceBackend",
    "__version__",
    "discover_backends",
    "emit_netlist",
    "eval_param_expr",
    "extract_dc_op",
    "format_ckt_dict",
    "format_ckt_json",
    "get_backend",
    "lint_design",
    "list_backends",
    "load_design",
    "normalize_eng_number",
    "parse_design_dict",
    "parse_eng_number",
    "parse_raw_bytes",
    "parse_raw_file",
    "register_backend",
    "classify_rails",
    "compile_schematic",
    "detect_motifs",
    "render_module_svg",
    "resolve_module_params",
    "run_simulation",
    "write_dc_op_sidecar",
]
