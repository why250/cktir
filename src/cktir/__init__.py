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
from .backends_eda import (
    KiCadBackend,
    LTspiceBackend,
    RNLBackend,
    Sky130SpiceBackend,
    XschemBackend,
    verify_eda_roundtrip_svs,
)
from .erc import lint_design
from .expr import eval_param_expr, resolve_module_params
from .fmt import format_ckt_dict, format_ckt_json, normalize_eng_number, parse_eng_number
from .gmid import MosfetAuditRow, SizingRecommendation, SoaAuditReport, audit_dc_op_soa, size_mosfet_gmid
from .import_spice import PartitionReport, decompose_flat_spice_module, import_spice_file, import_spice_text
from .index import (
    ModuleIndexEntry,
    build_design_index,
    build_directory_index,
    build_modules_index,
    format_index_text,
)
from .mcp_server import handle_jsonrpc_request, serve_mcp_stdio
from .measure import (
    AcMetrics,
    AdcDynamicMetrics,
    compute_adc_fft_metrics,
    measure_ac_response,
    measure_dc_power,
    measure_raw_file,
    measure_transient_adc,
    radix2_fft,
    sample_at_clock_edges,
    write_metrics_report,
)
from .model import Design, Device, Diagnostic, Instance, Module, Port
from .motifs import Motif, classify_rails, detect_motifs
from .parser import load_design, parse_design_dict
from .raw_parser import RawFile, RawPlot, RawVariable, extract_dc_op, parse_raw_bytes, parse_raw_file
from .refactor import EditResult, TransactIssue, TransactResult, rename_net, set_device_params, transact_edits
from .render_svg import (
    CompiledSchematic,
    ConnectivityAuditReport,
    LayoutMetrics,
    audit_svg_connectivity,
    compile_schematic,
    render_module_svg,
)
from .sdk import (
    DeviceAlignment,
    DomainManifest,
    MaterializerBackend,
    ParamEnvelope,
    VerificationContract,
    gf180mcu_manifest,
    ihp_sg13g2_manifest,
    sky130_manifest,
)
from .sim import (
    MetricStats,
    MonteCarloResult,
    ParamSpread,
    SimResult,
    SimulatorNotFoundError,
    run_monte_carlo,
    run_simulation,
    write_dc_op_sidecar,
)
from .svs import FlatDevice, SvsResult, check_svs, flatten_design
from .web_viewer import build_viewer_html, serve_web_viewer
from .workbench import WorkbenchKernel

__version__ = "2.4.0"

__all__ = [
    "AcMetrics",
    "AdcDynamicMetrics",
    "PartitionReport",
    "XschemBackend",
    "compute_adc_fft_metrics",
    "decompose_flat_spice_module",
    "measure_transient_adc",
    "radix2_fft",
    "sample_at_clock_edges",
    "verify_eda_roundtrip_svs",
    "CompiledSchematic",
    "ConnectivityAuditReport",
    "audit_svg_connectivity",
    "Design",
    "Device",
    "DeviceAlignment",
    "DomainManifest",
    "Diagnostic",
    "EditResult",
    "FlatDevice",
    "Instance",
    "KiCadBackend",
    "LTspiceBackend",
    "LayoutMetrics",
    "MaterializerBackend",
    "Module",
    "ModuleIndexEntry",
    "MosfetAuditRow",
    "Motif",
    "ParamEnvelope",
    "Port",
    "RawFile",
    "RawPlot",
    "RNLBackend",
    "RawVariable",
    "MetricStats",
    "MonteCarloResult",
    "ParamSpread",
    "SimResult",
    "run_monte_carlo",
    "SimulatorNotFoundError",
    "SizingRecommendation",
    "Sky130SpiceBackend",
    "SoaAuditReport",
    "SpiceBackend",
    "VerificationContract",
    "WorkbenchKernel",
    "SvsResult",
    "TransactIssue",
    "TransactResult",
    "__version__",
    "audit_dc_op_soa",
    "build_design_index",
    "build_viewer_html",
    "build_directory_index",
    "build_modules_index",
    "check_svs",
    "classify_rails",
    "compile_schematic",
    "detect_motifs",
    "discover_backends",
    "emit_netlist",
    "eval_param_expr",
    "extract_dc_op",
    "flatten_design",
    "format_ckt_dict",
    "format_ckt_json",
    "format_index_text",
    "get_backend",
    "handle_jsonrpc_request",
    "import_spice_file",
    "import_spice_text",
    "lint_design",
    "list_backends",
    "load_design",
    "measure_ac_response",
    "measure_dc_power",
    "measure_raw_file",
    "normalize_eng_number",
    "parse_design_dict",
    "parse_eng_number",
    "parse_raw_bytes",
    "parse_raw_file",
    "register_backend",
    "rename_net",
    "render_module_svg",
    "resolve_module_params",
    "run_simulation",
    "serve_mcp_stdio",
    "serve_web_viewer",
    "set_device_params",
    "size_mosfet_gmid",
    "gf180mcu_manifest",
    "ihp_sg13g2_manifest",
    "sky130_manifest",
    "transact_edits",
    "write_dc_op_sidecar",
    "write_metrics_report",
]
