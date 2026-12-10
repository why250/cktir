"""Standard IEEE/IEC analog SVG schematic symbol library for CktIR."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape


@dataclass(frozen=True)
class SymbolRender:
    """Rendered SVG group plus absolute pin coordinates and bounding box."""

    svg: str
    pins: dict[str, tuple[float, float]]
    bbox: tuple[float, float, float, float]  # (x1, y1, x2, y2)


def _tx(cx: float, dx: float, flip_x: bool) -> float:
    return cx - dx if flip_x else cx + dx


def draw_mosfet(
    cx: float,
    cy: float,
    *,
    kind: str,
    ref: str,
    title: str,
    subtitle: str,
    flip_x: bool = False,
) -> SymbolRender:
    """Draw a textbook NMOS or PMOS transistor centered at (cx, cy).

    For NMOS: D at top (cy - 34), S at bottom (cy + 34), G at left (cx - 34, or mirrored cx + 34).
    For PMOS: S at top (cy - 34), D at bottom (cy + 34), G at left with inversion bubble.
    """
    is_pmos = kind == "pmos"
    gate_x = _tx(cx, -34, flip_x)
    gate_bar_x = _tx(cx, -10, flip_x)
    chan_x = _tx(cx, -4, flip_x)
    lead_x = _tx(cx, 16, flip_x)

    top_y = cy - 34
    bot_y = cy + 34
    ch_top = cy - 16
    ch_bot = cy + 16

    stroke = "#0f172a"
    lines: list[str] = [f'  <g class="device mosfet" data-ref="{escape(ref)}">', f"    <title>{escape(title)}</title>"]

    # Gate lead + optional PMOS inversion bubble
    if is_pmos:
        bubble_x = _tx(cx, -14.2, flip_x)
        lead_end_x = _tx(cx, -17.8, flip_x)
        lines.append(f'    <line x1="{gate_x:.1f}" y1="{cy:.1f}" x2="{lead_end_x:.1f}" y2="{cy:.1f}" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>')
        lines.append(f'    <circle cx="{bubble_x:.1f}" cy="{cy:.1f}" r="3.6" fill="#ffffff" stroke="{stroke}" stroke-width="1.8"/>')
    else:
        lines.append(f'    <line x1="{gate_x:.1f}" y1="{cy:.1f}" x2="{gate_bar_x:.1f}" y2="{cy:.1f}" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>')

    # Gate vertical bar & crisp 3-segment IEEE enhancement-mode channel bar
    lines.append(f'    <line x1="{gate_bar_x:.1f}" y1="{ch_top - 1:.1f}" x2="{gate_bar_x:.1f}" y2="{ch_bot + 1:.1f}" stroke="{stroke}" stroke-width="2.3" stroke-linecap="round"/>')
    lines.append(f'    <line x1="{chan_x:.1f}" y1="{ch_top - 3:.1f}" x2="{chan_x:.1f}" y2="{ch_top + 4:.1f}" stroke="{stroke}" stroke-width="2.4" stroke-linecap="round"/>')
    lines.append(f'    <line x1="{chan_x:.1f}" y1="{cy - 4:.1f}" x2="{chan_x:.1f}" y2="{cy + 4:.1f}" stroke="{stroke}" stroke-width="2.4" stroke-linecap="round"/>')
    lines.append(f'    <line x1="{chan_x:.1f}" y1="{ch_bot - 4:.1f}" x2="{chan_x:.1f}" y2="{ch_bot + 3:.1f}" stroke="{stroke}" stroke-width="2.4" stroke-linecap="round"/>')

    # Top and bottom horizontal channel leads + vertical terminal stems
    lines.append(f'    <line x1="{chan_x:.1f}" y1="{ch_top:.1f}" x2="{lead_x:.1f}" y2="{ch_top:.1f}" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>')
    lines.append(f'    <line x1="{lead_x:.1f}" y1="{ch_top:.1f}" x2="{lead_x:.1f}" y2="{top_y:.1f}" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>')
    lines.append(f'    <line x1="{chan_x:.1f}" y1="{ch_bot:.1f}" x2="{lead_x:.1f}" y2="{ch_bot:.1f}" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>')
    lines.append(f'    <line x1="{lead_x:.1f}" y1="{ch_bot:.1f}" x2="{lead_x:.1f}" y2="{bot_y:.1f}" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>')

    # Subtle body-to-source tie + sleek source arrow (PMOS inward on top S, NMOS outward on bottom S)
    if is_pmos:
        lines.append(f'    <line x1="{chan_x:.1f}" y1="{cy:.1f}" x2="{lead_x:.1f}" y2="{cy:.1f}" stroke="#64748b" stroke-width="1.2" stroke-dasharray="2,1.5"/>')
        lines.append(f'    <line x1="{lead_x:.1f}" y1="{cy:.1f}" x2="{lead_x:.1f}" y2="{ch_top:.1f}" stroke="#64748b" stroke-width="1.2"/>')
        ax = _tx(cx, 7.5, flip_x)
        a_tip = _tx(cx, 0.5, flip_x)
        lines.append(
            f'    <polygon points="{a_tip:.1f},{ch_top:.1f} {ax:.1f},{ch_top - 3.6:.1f} {ax:.1f},{ch_top + 3.6:.1f}" fill="{stroke}"/>'
        )
    else:
        lines.append(f'    <line x1="{chan_x:.1f}" y1="{cy:.1f}" x2="{lead_x:.1f}" y2="{cy:.1f}" stroke="#64748b" stroke-width="1.2" stroke-dasharray="2,1.5"/>')
        lines.append(f'    <line x1="{lead_x:.1f}" y1="{cy:.1f}" x2="{lead_x:.1f}" y2="{ch_bot:.1f}" stroke="#64748b" stroke-width="1.2"/>')
        ax = _tx(cx, 5.0, flip_x)
        a_tip = _tx(cx, 12.5, flip_x)
        lines.append(
            f'    <polygon points="{a_tip:.1f},{ch_bot:.1f} {ax:.1f},{ch_bot - 3.6:.1f} {ax:.1f},{ch_bot + 3.6:.1f}" fill="{stroke}"/>'
        )

    # Labels on the channel/drain side with crisp visual hierarchy
    lbl_x = _tx(cx, 23, flip_x)
    anchor = "end" if flip_x else "start"
    lines.append(f'    <text x="{lbl_x:.1f}" y="{cy - 4:.1f}" text-anchor="{anchor}" font-size="11.5" font-weight="700" fill="#0f172a">{escape(ref)}</text>')
    lines.append(f'    <text x="{lbl_x:.1f}" y="{cy + 11:.1f}" text-anchor="{anchor}" font-size="9.5" font-weight="500" fill="#2563eb">{escape(subtitle)}</text>')
    lines.append("  </g>")

    pins = {
        "G": (gate_x, cy),
        "S": (lead_x, top_y) if is_pmos else (lead_x, bot_y),
        "D": (lead_x, bot_y) if is_pmos else (lead_x, top_y),
    }
    return SymbolRender(
        svg="\n".join(lines),
        pins=pins,
        bbox=(cx - 38, cy - 36, cx + 38, cy + 36),
    )


def draw_two_terminal(
    cx: float,
    cy: float,
    *,
    kind: str,
    ref: str,
    title: str,
    subtitle: str,
    horizontal: bool = False,
) -> SymbolRender:
    """Draw a standard resistor, capacitor, inductor, diode, or independent source."""
    stroke = "#0f172a"
    lines: list[str] = [f'  <g class="device {escape(kind)}" data-ref="{escape(ref)}">', f"    <title>{escape(title)}</title>"]

    if horizontal:
        p1 = (cx - 34, cy)
        p2 = (cx + 34, cy)
        if kind == "res":
            pts = [
                f"{cx - 34:.1f},{cy:.1f}",
                f"{cx - 20:.1f},{cy:.1f}",
                f"{cx - 16:.1f},{cy - 7:.1f}",
                f"{cx - 8:.1f},{cy + 7:.1f}",
                f"{cx:.1f},{cy - 7:.1f}",
                f"{cx + 8:.1f},{cy + 7:.1f}",
                f"{cx + 16:.1f},{cy - 7:.1f}",
                f"{cx + 20:.1f},{cy:.1f}",
                f"{cx + 34:.1f},{cy:.1f}",
            ]
            lines.append(f'    <polyline points="{" ".join(pts)}" fill="none" stroke="{stroke}" stroke-width="2" stroke-linejoin="round"/>')
        elif kind == "cap":
            lines.append(f'    <line x1="{cx - 34:.1f}" y1="{cy:.1f}" x2="{cx - 5:.1f}" y2="{cy:.1f}" stroke="{stroke}" stroke-width="2"/>')
            lines.append(f'    <line x1="{cx - 5:.1f}" y1="{cy - 14:.1f}" x2="{cx - 5:.1f}" y2="{cy + 14:.1f}" stroke="{stroke}" stroke-width="2.4"/>')
            lines.append(f'    <line x1="{cx + 5:.1f}" y1="{cy - 14:.1f}" x2="{cx + 5:.1f}" y2="{cy + 14:.1f}" stroke="{stroke}" stroke-width="2.4"/>')
            lines.append(f'    <line x1="{cx + 5:.1f}" y1="{cy:.1f}" x2="{cx + 34:.1f}" y2="{cy:.1f}" stroke="{stroke}" stroke-width="2"/>')
        else:
            lines.append(f'    <line x1="{cx - 34:.1f}" y1="{cy:.1f}" x2="{cx - 16:.1f}" y2="{cy:.1f}" stroke="{stroke}" stroke-width="2"/>')
            lines.append(f'    <rect x="{cx - 16:.1f}" y="{cy - 10:.1f}" width="32" height="20" rx="3" fill="#ffffff" stroke="{stroke}" stroke-width="2"/>')
            lines.append(f'    <line x1="{cx + 16:.1f}" y1="{cy:.1f}" x2="{cx + 34:.1f}" y2="{cy:.1f}" stroke="{stroke}" stroke-width="2"/>')

        lines.append(f'    <text x="{cx:.1f}" y="{cy - 16:.1f}" text-anchor="middle" font-size="12" font-weight="bold" fill="#0f172a">{escape(ref)}</text>')
        lines.append(f'    <text x="{cx:.1f}" y="{cy + 26:.1f}" text-anchor="middle" font-size="10" fill="#2563eb">{escape(subtitle)}</text>')
        lines.append("  </g>")
        pin_names = ("A", "K") if kind == "diode" else ("P", "N")
        return SymbolRender(svg="\n".join(lines), pins={pin_names[0]: p1, pin_names[1]: p2}, bbox=(cx - 36, cy - 28, cx + 36, cy + 30))

    # Vertical orientation (default for analog schematics)
    p1 = (cx, cy - 34)
    p2 = (cx, cy + 34)
    if kind == "res":
        pts = [
            f"{cx:.1f},{cy - 34:.1f}",
            f"{cx:.1f},{cy - 20:.1f}",
            f"{cx - 7:.1f},{cy - 16:.1f}",
            f"{cx + 7:.1f},{cy - 8:.1f}",
            f"{cx - 7:.1f},{cy:.1f}",
            f"{cx + 7:.1f},{cy + 8:.1f}",
            f"{cx - 7:.1f},{cy + 16:.1f}",
            f"{cx:.1f},{cy + 20:.1f}",
            f"{cx:.1f},{cy + 34:.1f}",
        ]
        lines.append(f'    <polyline points="{" ".join(pts)}" fill="none" stroke="{stroke}" stroke-width="2" stroke-linejoin="round"/>')
    elif kind == "cap":
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy - 34:.1f}" x2="{cx:.1f}" y2="{cy - 5:.1f}" stroke="{stroke}" stroke-width="2"/>')
        lines.append(f'    <line x1="{cx - 14:.1f}" y1="{cy - 5:.1f}" x2="{cx + 14:.1f}" y2="{cy - 5:.1f}" stroke="{stroke}" stroke-width="2.4"/>')
        lines.append(f'    <line x1="{cx - 14:.1f}" y1="{cy + 5:.1f}" x2="{cx + 14:.1f}" y2="{cy + 5:.1f}" stroke="{stroke}" stroke-width="2.4"/>')
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy + 5:.1f}" x2="{cx:.1f}" y2="{cy + 34:.1f}" stroke="{stroke}" stroke-width="2"/>')
    elif kind == "ind":
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy - 34:.1f}" x2="{cx:.1f}" y2="{cy - 18:.1f}" stroke="{stroke}" stroke-width="2"/>')
        lines.append(
            f'    <path d="M {cx:.1f},{cy - 18:.1f} A 6,6 0 0,1 {cx:.1f},{cy - 6:.1f} '
            f'A 6,6 0 0,1 {cx:.1f},{cy + 6:.1f} A 6,6 0 0,1 {cx:.1f},{cy + 18:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="2"/>'
        )
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy + 18:.1f}" x2="{cx:.1f}" y2="{cy + 34:.1f}" stroke="{stroke}" stroke-width="2"/>')
    elif kind == "diode":
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy - 34:.1f}" x2="{cx:.1f}" y2="{cy - 10:.1f}" stroke="{stroke}" stroke-width="2"/>')
        lines.append(f'    <polygon points="{cx - 10:.1f},{cy - 10:.1f} {cx + 10:.1f},{cy - 10:.1f} {cx:.1f},{cy + 10:.1f}" fill="#ffffff" stroke="{stroke}" stroke-width="2"/>')
        lines.append(f'    <line x1="{cx - 11:.1f}" y1="{cy + 10:.1f}" x2="{cx + 11:.1f}" y2="{cy + 10:.1f}" stroke="{stroke}" stroke-width="2.4"/>')
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy + 10:.1f}" x2="{cx:.1f}" y2="{cy + 34:.1f}" stroke="{stroke}" stroke-width="2"/>')
    elif kind in ("vsrc", "isrc", "vcvs", "vccs", "ccvs", "cccs"):
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy - 34:.1f}" x2="{cx:.1f}" y2="{cy - 16:.1f}" stroke="{stroke}" stroke-width="2"/>')
        lines.append(f'    <circle cx="{cx:.1f}" cy="{cy:.1f}" r="16" fill="#ffffff" stroke="{stroke}" stroke-width="2"/>')
        if kind in ("vsrc", "vcvs", "ccvs"):
            lines.append(f'    <text x="{cx:.1f}" y="{cy - 3:.1f}" text-anchor="middle" font-size="12" font-weight="bold" fill="{stroke}">+</text>')
            lines.append(f'    <text x="{cx:.1f}" y="{cy + 12:.1f}" text-anchor="middle" font-size="12" font-weight="bold" fill="{stroke}">-</text>')
        else:
            lines.append(f'    <line x1="{cx:.1f}" y1="{cy - 8:.1f}" x2="{cx:.1f}" y2="{cy + 8:.1f}" stroke="{stroke}" stroke-width="1.8"/>')
            lines.append(f'    <polygon points="{cx:.1f},{cy + 10:.1f} {cx - 4:.1f},{cy + 3:.1f} {cx + 4:.1f},{cy + 3:.1f}" fill="{stroke}"/>')
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy + 16:.1f}" x2="{cx:.1f}" y2="{cy + 34:.1f}" stroke="{stroke}" stroke-width="2"/>')
    else:
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy - 34:.1f}" x2="{cx:.1f}" y2="{cy - 14:.1f}" stroke="{stroke}" stroke-width="2"/>')
        lines.append(f'    <rect x="{cx - 12:.1f}" y="{cy - 14:.1f}" width="24" height="28" rx="3" fill="#ffffff" stroke="{stroke}" stroke-width="2"/>')
        lines.append(f'    <line x1="{cx:.1f}" y1="{cy + 14:.1f}" x2="{cx:.1f}" y2="{cy + 34:.1f}" stroke="{stroke}" stroke-width="2"/>')

    lines.append(f'    <text x="{cx + 20:.1f}" y="{cy - 3:.1f}" font-size="12" font-weight="bold" fill="#0f172a">{escape(ref)}</text>')
    lines.append(f'    <text x="{cx + 20:.1f}" y="{cy + 12:.1f}" font-size="10" fill="#2563eb">{escape(subtitle)}</text>')
    lines.append("  </g>")
    pin_names = ("A", "K") if kind == "diode" else ("P", "N")
    return SymbolRender(svg="\n".join(lines), pins={pin_names[0]: p1, pin_names[1]: p2}, bbox=(cx - 22, cy - 36, cx + 68, cy + 36))


def draw_bjt(
    cx: float,
    cy: float,
    *,
    kind: str,
    ref: str,
    title: str,
    subtitle: str,
    flip_x: bool = False,
) -> SymbolRender:
    """Draw a standard NPN or PNP bipolar transistor."""
    stroke = "#0f172a"
    base_x = _tx(cx, -34, flip_x)
    bar_x = _tx(cx, -8, flip_x)
    lead_x = _tx(cx, 16, flip_x)
    top_y = cy - 34
    bot_y = cy + 34

    lines = [
        f'  <g class="device bjt" data-ref="{escape(ref)}">',
        f"    <title>{escape(title)}</title>",
        f'    <line x1="{base_x:.1f}" y1="{cy:.1f}" x2="{bar_x:.1f}" y2="{cy:.1f}" stroke="{stroke}" stroke-width="2"/>',
        f'    <line x1="{bar_x:.1f}" y1="{cy - 16:.1f}" x2="{bar_x:.1f}" y2="{cy + 16:.1f}" stroke="{stroke}" stroke-width="2.6"/>',
        f'    <line x1="{bar_x:.1f}" y1="{cy - 8:.1f}" x2="{lead_x:.1f}" y2="{cy - 20:.1f}" stroke="{stroke}" stroke-width="2"/>',
        f'    <line x1="{lead_x:.1f}" y1="{cy - 20:.1f}" x2="{lead_x:.1f}" y2="{top_y:.1f}" stroke="{stroke}" stroke-width="2"/>',
        f'    <line x1="{bar_x:.1f}" y1="{cy + 8:.1f}" x2="{lead_x:.1f}" y2="{cy + 20:.1f}" stroke="{stroke}" stroke-width="2"/>',
        f'    <line x1="{lead_x:.1f}" y1="{cy + 20:.1f}" x2="{lead_x:.1f}" y2="{bot_y:.1f}" stroke="{stroke}" stroke-width="2"/>',
        (
            f'    <polygon points="{_tx(cx, -1, flip_x):.1f},{cy - 12:.1f} {_tx(cx, 7, flip_x):.1f},{cy - 19:.1f} {_tx(cx, 9, flip_x):.1f},{cy - 12:.1f}" fill="{stroke}"/>'
            if kind == "pnp"
            else f'    <polygon points="{_tx(cx, 12, flip_x):.1f},{cy + 18:.1f} {_tx(cx, 3, flip_x):.1f},{cy + 17:.1f} {_tx(cx, 6, flip_x):.1f},{cy + 11:.1f}" fill="{stroke}"/>'
        ),
        f'    <text x="{_tx(cx, 23, flip_x):.1f}" y="{cy - 4:.1f}" text-anchor="{"end" if flip_x else "start"}" font-size="11.5" font-weight="700" fill="#0f172a">{escape(ref)}</text>',
        f'    <text x="{_tx(cx, 24, flip_x):.1f}" y="{cy + 12:.1f}" text-anchor="{"end" if flip_x else "start"}" font-size="10" fill="#2563eb">{escape(subtitle)}</text>',
        "  </g>",
    ]
    is_pnp = kind == "pnp"
    pins = {
        "B": (base_x, cy),
        "E": (lead_x, top_y) if is_pnp else (lead_x, bot_y),
        "C": (lead_x, bot_y) if is_pnp else (lead_x, top_y),
    }
    return SymbolRender(svg="\n".join(lines), pins=pins, bbox=(cx - 38, cy - 36, cx + 38, cy + 36))


def draw_subckt_block(
    cx: float,
    cy: float,
    *,
    name: str,
    module_name: str,
    ports: list[str],
    left_ports: list[str] | None = None,
    right_ports: list[str] | None = None,
    top_ports: list[str] | None = None,
    bottom_ports: list[str] | None = None,
) -> SymbolRender:
    """Draw a clean hierarchical submodule block with directional left/right signal pins and top/bottom rail pins."""
    w = 148.0 if len(ports) >= 8 else 130.0
    if left_ports is None and right_ports is None:
        l_ports = ports[: (len(ports) + 1) // 2]
        r_ports = ports[(len(ports) + 1) // 2 :]
    else:
        l_ports = list(left_ports or [])
        r_ports = list(right_ports or [])
    t_ports = list(top_ports or [])
    b_ports = list(bottom_ports or [])

    rows = max(len(l_ports), len(r_ports), 1)
    h = max(86.0, 26.0 + rows * 22.0)
    x1, y1 = cx - w / 2, cy - h / 2
    x2, y2 = cx + w / 2, cy + h / 2

    # Position instance title cleanly to the left of top rail pins if top_ports are present
    title_x = (x1 + 4.0) if t_ports else cx
    title_anchor = "start" if t_ports else "middle"
    lines = [
        f'  <g class="instance subckt" data-ref="{escape(name)}">',
        f"    <title>{escape(name)} [{escape(module_name)}]</title>",
        f'    <rect x="{x1:.1f}" y="{y1:.1f}" width="{w:.1f}" height="{h:.1f}" rx="6" fill="#f8fafc" stroke="#1d4ed8" stroke-width="1.8"/>',
        f'    <rect x="{x1 + 1:.1f}" y="{y1 + 1:.1f}" width="{w - 2:.1f}" height="22.0" rx="5" fill="#dbeafe"/>',
        f'    <line x1="{x1:.1f}" y1="{y1 + 23:.1f}" x2="{x2:.1f}" y2="{y1 + 23:.1f}" stroke="#93c5fd" stroke-width="1"/>',
        f'    <text x="{title_x:.1f}" y="{y1 - 7:.1f}" text-anchor="{title_anchor}" font-size="11.5" font-weight="700" fill="#0f172a">{escape(name)}</text>',
        f'    <text x="{cx:.1f}" y="{y1 + 16:.1f}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#1e40af">{escape(module_name)}</text>',
    ]
    pins: dict[str, tuple[float, float]] = {}
    for idx, p in enumerate(l_ports):
        py = y1 + 32.0 + idx * 20.0
        lines.append(f'    <line x1="{x1 - 14:.1f}" y1="{py:.1f}" x2="{x1:.1f}" y2="{py:.1f}" stroke="#0f172a" stroke-width="1.8"/>')
        lines.append(f'    <text x="{x1 + 6:.1f}" y="{py + 3:.1f}" font-size="9" fill="#334155">{escape(p)}</text>')
        pins[p] = (x1 - 14.0, py)
    for idx, p in enumerate(r_ports):
        py = y1 + 32.0 + idx * 20.0
        lines.append(f'    <line x1="{x2:.1f}" y1="{py:.1f}" x2="{x2 + 14:.1f}" y2="{py:.1f}" stroke="#0f172a" stroke-width="1.8"/>')
        lines.append(f'    <text x="{x2 - 6:.1f}" y="{py + 3:.1f}" text-anchor="end" font-size="9" fill="#334155">{escape(p)}</text>')
        pins[p] = (x2 + 14.0, py)
    for idx, p in enumerate(t_ports):
        px = x2 - 22.0 - idx * 28.0
        lines.append(f'    <line x1="{px:.1f}" y1="{y1 - 12:.1f}" x2="{px:.1f}" y2="{y1:.1f}" stroke="#dc2626" stroke-width="1.6"/>')
        pins[p] = (px, y1 - 12.0)
    for idx, p in enumerate(b_ports):
        px = cx + (idx - (len(b_ports) - 1) / 2.0) * 28.0
        lines.append(f'    <line x1="{px:.1f}" y1="{y2:.1f}" x2="{px:.1f}" y2="{y2 + 10:.1f}" stroke="#334155" stroke-width="1.6"/>')
        pins[p] = (px, y2 + 10.0)
    lines.append("  </g>")
    top_pad = 22.0 if t_ports else 18.0
    bot_pad = 16.0 if b_ports else 6.0
    return SymbolRender(svg="\n".join(lines), pins=pins, bbox=(x1 - 16, y1 - top_pad, x2 + 16, y2 + bot_pad))


def draw_power_flag(x: float, y: float, label: str) -> str:
    """Draw a compact top supply rail T-bar (VDD / AVDD)."""
    return "\n".join(
        [
            '  <g class="rail power">',
            f'    <line x1="{x:.1f}" y1="{y:.1f}" x2="{x:.1f}" y2="{y - 14:.1f}" stroke="#dc2626" stroke-width="2"/>',
            f'    <line x1="{x - 10:.1f}" y1="{y - 14:.1f}" x2="{x + 10:.1f}" y2="{y - 14:.1f}" stroke="#dc2626" stroke-width="2.5"/>',
            f'    <text x="{x:.1f}" y="{y - 19:.1f}" text-anchor="middle" font-size="10" font-weight="bold" fill="#dc2626">{escape(label)}</text>',
            "  </g>",
        ]
    )


def draw_ground_flag(x: float, y: float, label: str = "VSS") -> str:
    """Draw a compact bottom ground symbol (VSS / GND / 0)."""
    return "\n".join(
        [
            '  <g class="rail ground">',
            f'    <line x1="{x:.1f}" y1="{y:.1f}" x2="{x:.1f}" y2="{y + 12:.1f}" stroke="#334155" stroke-width="2"/>',
            f'    <line x1="{x - 11:.1f}" y1="{y + 12:.1f}" x2="{x + 11:.1f}" y2="{y + 12:.1f}" stroke="#334155" stroke-width="2.2"/>',
            f'    <line x1="{x - 7:.1f}" y1="{y + 17:.1f}" x2="{x + 7:.1f}" y2="{y + 17:.1f}" stroke="#334155" stroke-width="2"/>',
            f'    <line x1="{x - 3:.1f}" y1="{y + 22:.1f}" x2="{x + 3:.1f}" y2="{y + 22:.1f}" stroke="#334155" stroke-width="1.8"/>',
            f'    <text x="{x:.1f}" y="{y + 34:.1f}" text-anchor="middle" font-size="9" fill="#475569">{escape(label)}</text>',
            "  </g>",
        ]
    )


def draw_port_badge(x: float, y: float, label: str, *, side: str = "left") -> str:
    """Draw a sleek directional signal/bias port flag at (x, y) sized to its label."""
    body_w = max(46.0, min(72.0, len(label) * 7.0 + 16.0))
    tip = 9.0
    if side == "left":
        pts = (
            f"{x:.1f},{y:.1f} {x - tip:.1f},{y - 9:.1f} {x - tip - body_w:.1f},{y - 9:.1f} "
            f"{x - tip - body_w:.1f},{y + 9:.1f} {x - tip:.1f},{y + 9:.1f}"
        )
        tx = x - tip - body_w / 2.0
    else:
        pts = (
            f"{x:.1f},{y:.1f} {x + tip:.1f},{y - 9:.1f} {x + tip + body_w:.1f},{y - 9:.1f} "
            f"{x + tip + body_w:.1f},{y + 9:.1f} {x + tip:.1f},{y + 9:.1f}"
        )
        tx = x + tip + body_w / 2.0
    return "\n".join(
        [
            '  <g class="port-badge">',
            f'    <polygon points="{pts}" fill="#f0f9ff" stroke="#0284c7" stroke-width="1.5" stroke-linejoin="round"/>',
            f'    <text x="{tx:.1f}" y="{y + 3.5:.1f}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0369a1">{escape(label)}</text>',
            "  </g>",
        ]
    )
