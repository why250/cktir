"""Clean-room parser, import resolver, and validator for CktIR v0.1."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .erc import lint_design
from .model import (
    DEVICE_SPECS,
    PORT_DIRECTIONS,
    Design,
    Device,
    Diagnostic,
    Instance,
    Module,
    Port,
)

_BUS_SLICE_RE = re.compile(
    r"^(?P<prefix>[^<\[]*)(?:<(?P<start>\d+):(?P<end>\d+)>|\[(?P<bstart>\d+):(?P<bend>\d+)\])(?P<suffix>.*)$"
)


def _expand_bus_token(token: str) -> list[str] | None:
    """Expand `<start:end>` or `[start:end]` slice syntax (e.g. `BIT<0:3>` / `IBPS[3:0]`)."""
    m = _BUS_SLICE_RE.match(token)
    if not m:
        return None
    start = int(m.group("start") if m.group("start") is not None else m.group("bstart"))
    end = int(m.group("end") if m.group("end") is not None else m.group("bend"))
    step = 1 if end >= start else -1
    prefix = m.group("prefix")
    suffix = m.group("suffix")
    return [f"{prefix}{i}{suffix}" for i in range(start, end + step, step)]


def _expand_device_array(ref: str, raw: str, diagnostics: list[Diagnostic], loc: str) -> list[tuple[str, str]]:
    """Expand array device syntax like `C<0:3>: cap (BIT<0:3> VSS) 100f` into scalar declarations."""
    ref_list = _expand_bus_token(ref)
    if ref_list is None:
        return [(ref, raw)]

    match = _LINE_WITH_PARENS_RE.match(str(raw or "").strip())
    if not match:
        return [(ref, raw)]

    head = match.group("head").strip()
    pin_tokens = _tokenize_args(match.group("pins").strip())
    tail = match.group("tail").strip()
    width = len(ref_list)

    expanded_pins: list[list[str]] = []
    for tok in pin_tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            v_exp = _expand_bus_token(v)
            if v_exp is not None:
                if len(v_exp) != width:
                    diagnostics.append(
                        Diagnostic(
                            "BUS_WIDTH_MISMATCH", "error",
                            f"Device array '{ref}' has width {width}, but pin '{tok}' has width {len(v_exp)}.", loc,
                        )
                    )
                    return []
                expanded_pins.append([f"{k}={nv}" for nv in v_exp])
            else:
                expanded_pins.append([tok] * width)
        else:
            t_exp = _expand_bus_token(tok)
            if t_exp is not None:
                if len(t_exp) != width:
                    diagnostics.append(
                        Diagnostic(
                            "BUS_WIDTH_MISMATCH", "error",
                            f"Device array '{ref}' has width {width}, but pin '{tok}' has width {len(t_exp)}.", loc,
                        )
                    )
                    return []
                expanded_pins.append(t_exp)
            else:
                expanded_pins.append([tok] * width)

    out: list[tuple[str, str]] = []
    for i, scalar_ref in enumerate(ref_list):
        pins_i = " ".join(col[i] for col in expanded_pins)
        decl = f"{head} ({pins_i}) {tail}".rstrip() if tail else f"{head} ({pins_i})"
        out.append((scalar_ref, decl))
    return out


_LINE_WITH_PARENS_RE = re.compile(r"^(?P<head>\S+)\s*\((?P<pins>[^)]*)\)\s*(?P<tail>.*)$")


def _tokenize_args(text: str, diagnostics: list[Diagnostic] | None = None, loc: str = "") -> list[str]:
    """Split argument text on whitespace while keeping `{...}` expressions and quoted strings intact."""
    tokens: list[str] = []
    buf: list[str] = []
    brace_depth = 0
    quote_char: str | None = None
    unbalanced = False

    for ch in text:
        if quote_char is not None:
            buf.append(ch)
            if ch == quote_char:
                quote_char = None
            continue

        if ch in ('"', "'"):
            quote_char = ch
            buf.append(ch)
        elif ch == "{":
            brace_depth += 1
            buf.append(ch)
        elif ch == "}":
            brace_depth -= 1
            if brace_depth < 0:
                unbalanced = True
                brace_depth = 0
            buf.append(ch)
        elif ch.isspace() and brace_depth == 0:
            if buf:
                tokens.append("".join(buf))
                buf = []
        else:
            buf.append(ch)

    if buf:
        tokens.append("".join(buf))

    if (brace_depth != 0 or unbalanced) and diagnostics is not None:
        diagnostics.append(
            Diagnostic(
                "UNBALANCED_BRACES", "error", f"Unbalanced '{{}}' in parameter expression: '{text.strip()}'.", loc,
            )
        )
    if quote_char is not None and diagnostics is not None:
        diagnostics.append(
            Diagnostic("UNTERMINATED_QUOTE", "error", f"Unterminated string literal in: '{text.strip()}'.", loc)
        )
    return tokens


def _parse_kv_tokens(tokens: list[str]) -> tuple[list[str], dict[str, str]]:
    """Split tokens into positional bare tokens and key=value pairs."""
    positional: list[str] = []
    kv: dict[str, str] = {}
    for tok in tokens:
        if "=" in tok and not tok.startswith("{"):
            key, val = tok.split("=", 1)
            kv[key.strip()] = val.strip()
        else:
            positional.append(tok)
    return positional, kv


def _parse_port(name: str, raw: str, diagnostics: list[Diagnostic], loc: str) -> Port:
    tokens = _tokenize_args(str(raw or "").strip(), diagnostics, loc)
    if not tokens:
        diagnostics.append(Diagnostic("EMPTY_PORT_DECL", "error", f"Port '{name}' has an empty declaration.", loc))
        return Port(name=name, direction="inout")
    direction = tokens[0].lower()
    if direction not in PORT_DIRECTIONS:
        diagnostics.append(
            Diagnostic(
                "INVALID_PORT_DIRECTION", "error",
                f"Port '{name}' direction '{direction}' must be one of {sorted(PORT_DIRECTIONS)}.", loc,
            )
        )
    bare, attrs = _parse_kv_tokens(tokens[1:])
    category = bare[0] if bare else "signal"
    return Port(name=name, direction=direction, category=category, attrs=attrs)


def _parse_device(ref: str, raw: str, diagnostics: list[Diagnostic], loc: str) -> Device | None:
    match = _LINE_WITH_PARENS_RE.match(str(raw or "").strip())
    if not match:
        diagnostics.append(
            Diagnostic(
                "SYNTAX_ERROR", "error",
                f"Device '{ref}' must follow '<kind>[.<variant>] (<pins...>) [value] [k=v...]'.", loc,
            )
        )
        return None

    head = match.group("head").strip()
    kind, _, variant = head.partition(".")
    kind = kind.lower()
    variant = variant or "std"

    spec = DEVICE_SPECS.get(kind)
    if spec is None:
        diagnostics.append(Diagnostic("UNKNOWN_DEVICE_KIND", "error", f"Unknown device kind '{kind}' on '{ref}'.", loc))
        return None

    pin_tokens = _tokenize_args(match.group("pins").strip(), diagnostics, loc)
    pos_nets, named_pins = _parse_kv_tokens(pin_tokens)
    tail_tokens = _tokenize_args(match.group("tail").strip(), diagnostics, loc)
    bare_tail, params = _parse_kv_tokens(tail_tokens)

    vctrl_cc_form = kind in ("cccs", "ccvs") and len(pos_nets) == 2 and bool(params.get("vctrl"))
    expected_pos = ("P", "N") if vctrl_cc_form else spec.positional_pins
    if len(pos_nets) != len(expected_pos):
        diagnostics.append(
            Diagnostic(
                "PIN_COUNT_MISMATCH",
                "error",
                f"Device '{ref}' ({kind}) expects {len(spec.positional_pins)} positional pins "
                f"{spec.positional_pins}, got {len(pos_nets)}.",
                loc,
            )
        )
        return None

    pins: dict[str, str] = {pin_name: net for pin_name, net in zip(expected_pos, pos_nets, strict=True)}
    allowed_opt = set(spec.optional_pins)
    for pin_key, net in named_pins.items():
        if pin_key not in allowed_opt and pin_key not in spec.positional_pins:
            diagnostics.append(
                Diagnostic(
                    "UNKNOWN_TERMINAL", "error",
                    f"Device '{ref}' ({kind}) does not accept named terminal '{pin_key}'.", loc,
                )
            )
            continue
        pins[pin_key] = net
    if len(bare_tail) > 1:
        diagnostics.append(
            Diagnostic(
                "EXTRA_POSITIONAL_TOKEN", "error",
                f"Device '{ref}' has unexpected extra positional tokens: {bare_tail[1:]}.", loc,
            )
        )
    value = bare_tail[0] if bare_tail else None
    return Device(ref=ref, kind=kind, variant=variant, pins=pins, value=value, params=params)


def _expand_instance_array(name: str, raw: str, diagnostics: list[Diagnostic], loc: str) -> list[Instance]:
    """Parse an instance declaration with optional `<start:end>` array and port-slice bindings."""
    match = _LINE_WITH_PARENS_RE.match(str(raw or "").strip())
    if not match:
        diagnostics.append(Diagnostic("SYNTAX_ERROR", "error", f"Instance '{name}' must follow '<MODULE> (<port>=<net> ...) [$param=val ...]'.", loc))
        return []

    module_name = match.group("head").strip()
    pin_tokens = _tokenize_args(match.group("pins").strip(), diagnostics, loc)
    pin_pairs = [tuple(t.split("=", 1)) for t in pin_tokens if "=" in t]
    bare_pins = [t for t in pin_tokens if "=" not in t]
    if bare_pins:
        diagnostics.append(Diagnostic("POSITIONAL_INSTANCE_PIN", "error", f"Instance '{name}' requires named '<port>=<net>' bindings; got bare tokens {bare_pins}.", loc))

    bare_tail, raw_params = _parse_kv_tokens(_tokenize_args(match.group("tail").strip(), diagnostics, loc))
    if bare_tail:
        diagnostics.append(Diagnostic("EXTRA_POSITIONAL_TOKEN", "error", f"Instance '{name}' has unexpected bare tokens {bare_tail}.", loc))

    inst_names = _expand_bus_token(name) or [name]
    width = len(inst_names)
    per_pins: list[dict[str, str]] = [{} for _ in range(width)]
    for ptok, ntok in pin_pairs:
        p_list, n_list = _expand_bus_token(ptok) or [ptok], _expand_bus_token(ntok) or [ntok]
        k, m = len(p_list), len(n_list)
        if m == 1:
            chunks = [[n_list[0]] * k for _ in range(width)]
        elif m == k and (width == 1 or k > 1):
            chunks = [n_list for _ in range(width)]
        elif m == width * k:
            chunks = [n_list[i * k : (i + 1) * k] for i in range(width)]
        else:
            diagnostics.append(Diagnostic("BUS_WIDTH_MISMATCH", "error", f"Instance '{name}' (width {width}) binding '{ptok}={ntok}' has port width {k} and net width {m}.", loc))
            return []
        for i in range(width):
            for p_scalar, n_scalar in zip(p_list, chunks[i], strict=True):
                if p_scalar in per_pins[i]:
                    diagnostics.append(Diagnostic("DUPLICATE_INSTANCE_PIN", "error", f"Instance '{inst_names[i]}' binds port '{p_scalar}' more than once.", loc))
                per_pins[i][p_scalar] = n_scalar

    per_params: list[dict[str, str]] = [{} for _ in range(width)]
    for pk, pv in raw_params.items():
        pkey, v_exp = pk.lstrip("$"), (_expand_bus_token(pv) if width > 1 else None)
        if v_exp is not None and len(v_exp) != width:
            diagnostics.append(Diagnostic("BUS_WIDTH_MISMATCH", "error", f"Instance array '{name}' (width {width}) param '{pk}={pv}' has width {len(v_exp)}.", loc))
            return []
        for i in range(width):
            per_params[i][pkey] = v_exp[i] if v_exp is not None else pv

    return [Instance(name=inst_names[i], module_name=module_name, pin_bindings=per_pins[i], param_bindings=per_params[i]) for i in range(width)]


def _parse_module_object(
    data: Mapping[str, Any], diagnostics: list[Diagnostic], *, source_path: Path | None = None,
) -> Module:
    schema = str(data.get("$schema") or "")
    if schema and schema not in ("cktir/v0.1", "cktir/v0.2"):
        diagnostics.append(
            Diagnostic("UNSUPPORTED_SCHEMA", "error", f"Unsupported $schema '{schema}', expected 'cktir/v0.1' or 'cktir/v0.2'.")
        )
    mod_name = str(data.get("module") or (source_path.stem.split(".")[0] if source_path else "UNTITLED")).strip()
    mod_kind = str(data.get("kind") or "module").strip().lower()
    if mod_kind not in ("module", "testbench", "blackbox"):
        diagnostics.append(
            Diagnostic("INVALID_MODULE_KIND", "error", f"Module '{mod_name}' kind '{mod_kind}' must be 'module', 'testbench', or 'blackbox'.")
        )

    ports: dict[str, Port] = {}
    for pname, praw in (data.get("ports") or {}).items():
        expanded_names = _expand_bus_token(str(pname)) or [str(pname)]
        for exp_name in expanded_names:
            ports[exp_name] = _parse_port(exp_name, str(praw), diagnostics, f"{mod_name}.ports.{exp_name}")

    devices: dict[str, Device] = {}
    for ref, draw in (data.get("devices") or {}).items():
        for scalar_ref, scalar_raw in _expand_device_array(str(ref), str(draw), diagnostics, f"{mod_name}.devices.{ref}"):
            dev = _parse_device(scalar_ref, scalar_raw, diagnostics, f"{mod_name}.devices.{scalar_ref}")
            if dev is not None:
                devices[scalar_ref] = dev

    instances: dict[str, Instance] = {}
    for iname, iraw in (data.get("instances") or {}).items():
        for inst in _expand_instance_array(str(iname), str(iraw), diagnostics, f"{mod_name}.instances.{iname}"):
            instances[inst.name] = inst

    raw_sem = data.get("semantics")
    semantics: dict[str, Any] = {}
    if raw_sem is not None:
        if isinstance(raw_sem, Mapping):
            semantics = dict(raw_sem)
        else:
            diagnostics.append(
                Diagnostic("INVALID_SEMANTICS_TYPE", "warning", f"Module '{mod_name}' semantics must be a JSON object; ignored.", f"{mod_name}.semantics")
            )

    return Module(
        name=mod_name, kind=mod_kind, desc=str(data.get("desc") or ""),
        params={str(k): str(v) for k, v in (data.get("params") or {}).items()},
        imports={str(k): str(v) for k, v in (data.get("imports") or {}).items()}, ports=ports, devices=devices,
        instances=instances, constraints=dict(data.get("constraints") or {}), hints=dict(data.get("hints") or {}),
        sim=dict(data.get("sim") or {}),
        specs=[dict(s) for s in (data.get("specs") or ()) if isinstance(s, Mapping)],
        semantics=semantics,
        extensions={str(k): dict(v) for k, v in (data.get("extensions") or {}).items() if isinstance(v, Mapping)},
        source_path=source_path,
    )


def _validate_module_links(design: Design) -> None:
    """Validate instance references, port bindings, and run static ERC/linter checks."""
    for mod in design.modules.values():
        for inst in mod.instances.values():
            target = design.modules.get(inst.module_name)
            if target is None:
                design.diagnostics.append(
                    Diagnostic(
                        "UNRESOLVED_MODULE",
                        "error",
                        f"Instance '{inst.name}' references unknown module '{inst.module_name}'.",
                        f"{mod.name}.instances.{inst.name}",
                    )
                )
                continue
            expected_ports = set(target.ports.keys())
            bound_ports = set(inst.pin_bindings.keys())
            missing = sorted(expected_ports - bound_ports)
            extra = sorted(bound_ports - expected_ports)
            if missing or extra:
                design.diagnostics.append(
                    Diagnostic(
                        "INSTANCE_PORT_MISMATCH",
                        "error",
                        f"Instance '{inst.name}' ({inst.module_name}) port mismatch: missing={missing}, extra={extra}.",
                        f"{mod.name}.instances.{inst.name}",
                    )
                )
    design.diagnostics.extend(lint_design(design))


def parse_design_dict(
    data: Mapping[str, Any], *, source_path: Path | None = None, resolve_imports: bool = False,
) -> Design:
    """Parse an in-memory dictionary into a validated CktIR Design."""
    diagnostics: list[Diagnostic] = []
    resolved_src = Path(source_path).resolve() if source_path is not None else None
    root = _parse_module_object(data, diagnostics, source_path=resolved_src)
    modules: dict[str, Module] = {root.name: root}
    if resolve_imports and resolved_src is not None and root.imports:
        visiting: set[Path] = {resolved_src}
        for imp_name, rel_ref in root.imports.items():
            target_path = (resolved_src.parent / rel_ref).resolve()
            if target_path in visiting or imp_name not in modules:
                _load_imported_tree(target_path, imp_name, diagnostics, modules, visiting)
    design = Design(root=root, modules=modules, diagnostics=diagnostics)
    _validate_module_links(design)
    return design


_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _strip_jsonc(text: str) -> str:
    """Strip // line comments, /* block comments */, and trailing commas while preserving strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escaped = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1

    cleaned = "".join(out)
    return _TRAILING_COMMA_RE.sub(r"\1", cleaned)


def _load_source_file(path: Path, diagnostics: list[Diagnostic]) -> dict[str, Any] | None:
    """Load .ckt.json, .ckt.jsonc, or .ckt.yaml/.ckt.yml into a dictionary."""
    def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        seen: dict[str, Any] = {}
        for k, v in pairs:
            if k in seen:
                diagnostics.append(
                    Diagnostic("DUPLICATE_KEY", "error", f"Duplicate key '{k}' in {path.name}.", str(path))
                )
            seen[k] = v
        return seen

    raw_text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()

    if suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError:
            diagnostics.append(
                Diagnostic(
                    "MISSING_YAML_DEPENDENCY",
                    "error",
                    f"Cannot load YAML file '{path.name}' without PyYAML installed (run `pip install cktir[yaml]`).",
                    str(path),
                )
            )
            return None
        loaded = yaml.safe_load(raw_text)
        if not isinstance(loaded, dict):
            diagnostics.append(
                Diagnostic("INVALID_DOCUMENT", "error", f"Top-level YAML object in '{path.name}' must be a mapping.", str(path))
            )
            return None
        return loaded

    if suffix == ".jsonc":
        raw_text = _strip_jsonc(raw_text)

    loaded = json.loads(raw_text, object_pairs_hook=_reject_duplicates)
    if not isinstance(loaded, dict):
        diagnostics.append(
            Diagnostic("INVALID_DOCUMENT", "error", f"Top-level JSON object in '{path.name}' must be an object.", str(path))
        )
        return None
    return loaded


def _load_imported_tree(
    file_path: Path, expected_name: str | None, diagnostics: list[Diagnostic], modules: dict[str, Module],
    visiting: set[Path],
) -> Module | None:
    resolved = file_path.resolve()
    if resolved in visiting:
        diagnostics.append(
            Diagnostic("CYCLIC_IMPORT", "error", f"Cyclic import detected at '{resolved}'.", str(resolved))
        )
        return None
    if not resolved.is_file():
        diagnostics.append(
            Diagnostic("IMPORT_NOT_FOUND", "error", f"Imported file not found: '{resolved}'.", str(resolved))
        )
        return None

    visiting.add(resolved)
    try:
        raw = _load_source_file(resolved, diagnostics)
        if raw is None:
            return None
        mod = _parse_module_object(raw, diagnostics, source_path=resolved)
        if expected_name and mod.name != expected_name:
            diagnostics.append(
                Diagnostic(
                    "IMPORT_NAME_MISMATCH", "error",
                    f"Expected module '{expected_name}' in '{resolved.name}', found '{mod.name}'.", str(resolved),
                )
            )
        modules[mod.name] = mod
        for imp_name, rel_ref in mod.imports.items():
            target_path = (resolved.parent / rel_ref).resolve()
            if target_path in visiting or imp_name not in modules:
                _load_imported_tree(target_path, imp_name, diagnostics, modules, visiting)
        return mod
    finally:
        visiting.remove(resolved)


def load_design(path: str | Path) -> Design:
    """Load a .ckt.json file and recursively resolve all cross-file imports."""
    entry_path = Path(path).resolve()
    diagnostics: list[Diagnostic] = []
    modules: dict[str, Module] = {}
    visiting: set[Path] = set()

    root = _load_imported_tree(entry_path, None, diagnostics, modules, visiting)
    if root is None:
        root = Module(name=entry_path.stem)
    design = Design(root=root, modules=modules, diagnostics=diagnostics)
    _validate_module_links(design)
    return design
