"""CktIR: Open-source, AI-native Circuit Intermediate Representation."""
from __future__ import annotations

from .backend import SpiceBackend, discover_backends, emit_netlist, get_backend, list_backends, register_backend
from .backends_eda import (
    RNLBackend,
    Sky130SpiceBackend,
)
from .erc import lint_design
from .expr import eval_param_expr, resolve_module_params
from .fmt import format_ckt_dict, format_ckt_json, normalize_eng_number, parse_eng_number
from .frontend import (
    FRONTEND_ENTRY_POINT_GROUP,
    FrontendPlugin,
    SpiceFrontend,
    detect_frontend,
    discover_frontends,
    get_frontend,
    list_frontends,
    register_frontend,
)
from .gmid import MosfetAuditRow, SizingRecommendation, SoaAuditReport, audit_dc_op_soa, size_mosfet_gmid
from .hierarchy_refactor import extract_hierarchy, suggest_hierarchy_plan
from .hierarchy_types import HIERARCHY_PLAN_SCHEMA, HierarchyGroup, HierarchyPlan, HierarchyRefactorResult
from .import_spice import PartitionReport, decompose_flat_spice_module, import_spice_file, import_spice_text
from .index import ModuleIndexEntry, build_design_index, build_directory_index, build_modules_index, format_index_text
from .interop_matrix import FidelityReport, evaluate_interop_pair, format_matrix_markdown, run_interop_matrix
from .mcp_server import CORE_MCP_TOOL_NAMES, get_mcp_tools, handle_jsonrpc_request, serve_mcp_stdio
from .measure import (
    AcMetrics,
    AdcDynamicMetrics,
    compute_adc_fft_metrics,
    measure_ac_response,
    measure_dc_power,
    measure_raw_file,
    measure_transient_adc,
    radix2_fft,
    resolve_specs,
    sample_at_clock_edges,
    write_metrics_report,
)
from .migrate import MigrationEntry, MigrationReport, migrate_doc_v01_to_v02, migrate_file, migrate_path
from .model import Design, Device, DeviceArray, Diagnostic, Instance, InstanceArray, Module, Port, PortBus
from .motifs import Motif, classify_rails, detect_motifs
from .parser import load_design, parse_design_dict
from .profiles import (
    DeviceBindingRule,
    TargetProfile,
    apply_target_profile,
    load_target_profile,
    resolve_manifest,
    validate_target_profile,
)
from .raw_parser import RawFile, RawPlot, RawVariable, extract_dc_op, parse_raw_bytes, parse_raw_file
from .refactor import EditResult, TransactIssue, TransactResult, rename_net, set_device_params, transact_edits
from .schematic import (
    SCHEMATIC_COMPILER_ENTRY_POINT_GROUP,
    CompiledSchematic,
    ConnectivityAuditReport,
    LayoutMetrics,
    SchematicCompilerPlugin,
    SchematicCompilerUnavailableError,
    VisualNetTiers,
    audit_svg_connectivity,
    classify_visual_nets,
    compile_schematic,
    discover_schematic_compilers,
    get_schematic_compiler,
    list_schematic_compilers,
    register_schematic_compiler,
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
from .semantics import (
    SEMANTICS_SCHEMA,
    SemanticsAuditReport,
    SignalGraph,
    audit_semantics,
    build_signal_graph,
    compute_local_topo_hash,
    filter_fresh_semantics,
    normalize_semantics,
    render_semantics_summary,
    seed_semantics_from_motifs,
    strip_semantics,
    synthesize_semantics,
)
from .sim import (
    SIMULATOR_ENTRY_POINT_GROUP,
    MetricStats,
    MonteCarloResult,
    NgspiceRunner,
    ParamSpread,
    PexDeltaReport,
    PexInterfaceError,
    SimResult,
    SimRunner,
    SimulatorNotFoundError,
    XyceRunner,
    bind_pex_netlist,
    detect_simulators,
    discover_simulators,
    get_simulator,
    list_simulators,
    register_simulator,
    run_monte_carlo,
    run_pex_delta,
    run_simulation,
    write_dc_op_sidecar,
)
from .svs import FlatDevice, SvsResult, check_svs, flatten_design
from .workbench import WorkbenchKernel

__version__ = "6.0.0"

__all__ = [
    "DeviceBindingRule", "FRONTEND_ENTRY_POINT_GROUP", "FidelityReport", "FrontendPlugin", "SpiceFrontend", "TargetProfile",
    "apply_target_profile", "detect_frontend", "discover_frontends", "evaluate_interop_pair", "format_matrix_markdown", "get_frontend",
    "list_frontends", "load_target_profile", "register_frontend", "resolve_manifest", "run_interop_matrix", "validate_target_profile",
    "AcMetrics", "AdcDynamicMetrics", "CompiledSchematic", "ConnectivityAuditReport",
    "Design", "Device", "DeviceArray", "EdaPluginUnavailableError", "DeviceAlignment", "Diagnostic", "DomainManifest", "EditResult", "FlatDevice", "Instance", "InstanceArray",
    "LayoutMetrics", "MaterializerBackend", "MetricStats", "MigrationEntry",
    "MigrationReport", "Module", "ModuleIndexEntry", "MonteCarloResult", "MosfetAuditRow", "Motif", "NgspiceRunner",
    "ParamEnvelope", "ParamSpread", "PartitionReport", "PexDeltaReport", "PexInterfaceError", "Port", "PortBus", "RNLBackend", "RawFile", "RawPlot",
    "RawVariable", "SCHEMATIC_COMPILER_ENTRY_POINT_GROUP", "SIMULATOR_ENTRY_POINT_GROUP", "SchematicCompilerPlugin", "SchematicCompilerUnavailableError", "VisualNetTiers",
    "SimResult", "SimRunner", "SimulatorNotFoundError", "SizingRecommendation", "Sky130SpiceBackend", "SoaAuditReport",
    "SpiceBackend", "SvsResult", "TransactIssue", "TransactResult", "VerificationContract", "VlsirUnavailableError",
    "WorkbenchKernel", "XyceRunner", "__version__", "audit_dc_op_soa", "audit_svg_connectivity",
    "bind_pex_netlist", "build_design_index", "build_directory_index", "build_modules_index",
    "check_svs", "classify_rails", "classify_visual_nets", "compile_schematic",
    "compute_adc_fft_metrics", "decompose_flat_spice_module", "design_to_vlsir_dict", "design_to_vlsir_package",
    "detect_motifs", "detect_simulators", "discover_backends", "discover_schematic_compilers", "discover_simulators",
    "emit_netlist", "eval_param_expr", "export_align_constraints", "export_klayout_constraints",
    "export_netgen_lvs_bundle", "export_vlsir_proto", "extract_dc_op", "flatten_design", 
    "format_ckt_dict", "format_ckt_json", "format_index_text", "get_backend", "get_schematic_compiler",
    "CORE_MCP_TOOL_NAMES", "get_mcp_tools", "get_simulator", "gf180mcu_manifest", "handle_jsonrpc_request", "ihp_sg13g2_manifest", "import_spice_file",
    "import_spice_text", "import_vlsir_proto", "lint_design", "list_backends", "list_schematic_compilers",
    "list_simulators", "load_design", "measure_ac_response", "measure_dc_power", "measure_raw_file",
    "measure_transient_adc", "migrate_doc_v01_to_v02", "migrate_file", "migrate_path", "normalize_eng_number",
    "parse_design_dict", "parse_eng_number", "parse_raw_bytes", "parse_raw_file", 
    "radix2_fft", "register_backend", "register_schematic_compiler", "register_simulator", "rename_net",
    "render_module_svg", "resolve_module_params", "resolve_specs", "run_monte_carlo", "run_pex_delta",
    "run_simulation", "sample_at_clock_edges", "serve_mcp_stdio", "set_device_params",
    "size_mosfet_gmid", "sky130_manifest", "transact_edits", "validate_align_constraints",
    "vlsir_dict_to_design", "vlsir_package_to_design", "write_dc_op_sidecar",
    "SEMANTICS_SCHEMA", "SemanticsAuditReport", "SignalGraph", "audit_semantics", "build_signal_graph", "compute_local_topo_hash", "normalize_semantics", "synthesize_semantics",
    "filter_fresh_semantics", "render_semantics_summary", "seed_semantics_from_motifs", "strip_semantics",
    "HIERARCHY_PLAN_SCHEMA", "HierarchyGroup", "HierarchyPlan", "HierarchyRefactorResult",
    "extract_hierarchy", "suggest_hierarchy_plan", "write_metrics_report",
]


class EdaPluginUnavailableError(ImportError):
    """Raised when an optional cktir-eda feature (VLSIR or layout constraints) is used without cktir[eda]."""


_EDA_FORWARD: dict[str, str] = {
    "VlsirUnavailableError": "cktir_eda.interop_vlsir",
    "design_to_vlsir_dict": "cktir_eda.interop_vlsir",
    "design_to_vlsir_package": "cktir_eda.interop_vlsir",
    "export_vlsir_proto": "cktir_eda.interop_vlsir",
    "import_vlsir_proto": "cktir_eda.interop_vlsir",
    "vlsir_dict_to_design": "cktir_eda.interop_vlsir",
    "vlsir_package_to_design": "cktir_eda.interop_vlsir",
    "export_align_constraints": "cktir_eda.layout_constraints",
    "export_klayout_constraints": "cktir_eda.layout_constraints",
    "export_netgen_lvs_bundle": "cktir_eda.layout_constraints",
    "validate_align_constraints": "cktir_eda.layout_constraints",
}


def __getattr__(name: str):
    mod_name = _EDA_FORWARD.get(name)
    if mod_name is None:
        raise AttributeError(f"module 'cktir' has no attribute {name!r}")
    try:
        from importlib import import_module
        return getattr(import_module(mod_name), name)
    except ImportError as exc:
        raise EdaPluginUnavailableError(
            f"'{name}' requires the optional cktir-eda plugin. Install with: pip install \"cktir[eda]\""
        ) from exc
