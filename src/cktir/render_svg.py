"""Minimal topological SVG schematic preview renderer for CktIR v0.1."""
from __future__ import annotations

from html import escape

from .model import Device, Module


def _device_summary(dev: Device) -> str:
    if dev.kind in ("nmos", "pmos"):
        w = dev.params.get("w", "?")
        length = dev.params.get("l", "?")
        return f"{w}/{length}"
    if dev.value:
        return dev.value
    if "md" in dev.params:
        return dev.params["md"]
    return dev.variant


def _role_column(dev: Device, idx: int, total: int) -> int:
    role = (dev.params.get("role") or "").lower()
    if "input" in role:
        return 0
    if "mirror" in role or "load" in role:
        return 1
    if "tail" in role or "bias" in role:
        return 1
    if "out" in role:
        return 2
    return min(2, idx % max(1, min(3, total)))


def render_module_svg(module: Module) -> str:
    """Render a CktIR Module into a clean topological preview SVG."""
    devices = list(module.devices.values())
    instances = list(module.instances.values())

    cols: dict[int, list[tuple[str, str, list[str]]]] = {0: [], 1: [], 2: []}
    for idx, dev in enumerate(devices):
        col = _role_column(dev, idx, len(devices))
        pin_txt = ", ".join(f"{k}:{v}" for k, v in dev.pins.items())
        cols[col].append((f"{dev.ref} ({dev.kind}.{dev.variant})", _device_summary(dev), [pin_txt]))

    for inst in instances:
        pin_txt = ", ".join(f"{k}->{v}" for k, v in list(inst.pin_bindings.items())[:4])
        if len(inst.pin_bindings) > 4:
            pin_txt += ", ..."
        cols[2].append((f"{inst.name} [{inst.module_name}]", "subckt", [pin_txt]))

    max_rows = max((len(v) for v in cols.values()), default=1)
    max_rows = max(max_rows, len(module.ports), 1)
    width = 920
    height = max(260, 110 + max_rows * 88)

    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="ui-monospace, Consolas, monospace">',
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="#f8fafc" rx="8"/>',
        f'  <text x="24" y="34" font-size="18" font-weight="bold" fill="#0f172a">'
        f'{escape(module.name)} ({escape(module.kind)})</text>',
        f'  <text x="24" y="54" font-size="12" fill="#475569">{escape(module.desc or "CktIR v0.1 Topological View")}</text>',
    ]

    # Left rail: ports
    py = 90
    for port in module.ports.values():
        color = "#dc2626" if port.category == "power" else "#0284c7"
        svg.append(f'  <rect x="24" y="{py}" width="130" height="28" rx="5" fill="#ffffff" stroke="{color}" stroke-width="1.5"/>')
        svg.append(f'  <text x="34" y="{py + 18}" font-size="12" fill="#0f172a">{escape(port.name)} ({escape(port.direction)})</text>')
        py += 40

    # Device / instance cards arranged by topological column
    col_x = {0: 190, 1: 430, 2: 670}
    for col_idx, items in cols.items():
        y = 90
        x = col_x[col_idx]
        for title, sub, meta_lines in items:
            svg.append(f'  <rect x="{x}" y="{y}" width="210" height="72" rx="6" fill="#ffffff" stroke="#334155" stroke-width="1.5"/>')
            svg.append(f'  <text x="{x + 12}" y="{y + 22}" font-size="13" font-weight="bold" fill="#0f172a">{escape(title)}</text>')
            svg.append(f'  <text x="{x + 12}" y="{y + 40}" font-size="12" fill="#2563eb">{escape(sub)}</text>')
            for mline in meta_lines:
                svg.append(f'  <text x="{x + 12}" y="{y + 58}" font-size="10" fill="#64748b">{escape(mline[:34])}</text>')
            y += 86

    svg.append("</svg>")
    return "\n".join(svg) + "\n"
