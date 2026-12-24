"""Zero-trust geometric connectivity audit over emitted schematic SVG."""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections import defaultdict

from ..model import Module
from ..motifs import classify_rails
from ._metrics import CompiledSchematic, ConnectivityAuditReport

_PATH_TOKEN_RE = re.compile(r"[ML]|-?\d+(?:\.\d+)?")


def _parse_svg_path_segments(d_attr: str) -> list[tuple[float, float, float, float]]:
    """Parse M/L SVG path commands into concrete (x1, y1, x2, y2) segments."""
    tokens = _PATH_TOKEN_RE.findall(d_attr)
    segs: list[tuple[float, float, float, float]] = []
    i = 0
    cur: tuple[float, float] | None = None
    cmd = ""
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("M", "L"):
            cmd = tok
            i += 1
            continue
        if i + 1 >= len(tokens):
            break
        x, y = float(tokens[i]), float(tokens[i + 1])
        i += 2
        if cmd == "M":
            cur = (x, y)
            cmd = "L"
        elif cmd == "L" and cur is not None:
            if abs(cur[0] - x) > 1e-6 or abs(cur[1] - y) > 1e-6:
                segs.append((cur[0], cur[1], x, y))
            cur = (x, y)
    return segs


def _vis_label(el: ET.Element, attr: str = "") -> str:
    vis = "".join(el.itertext()).strip()
    raw = el.attrib.get(attr, "").strip() if attr else ""
    return raw if raw and raw.replace("_", "") == vis.replace("_", "") else vis


def _elem_segs(el: ET.Element) -> list[tuple[float, float, float, float]]:
    t = el.tag.rsplit("}", 1)[-1]
    if t == "path":
        return _parse_svg_path_segments(el.attrib.get("d", ""))
    if t != "line":
        return []
    x1, y1, x2, y2 = (float(el.attrib[k]) for k in ("x1", "y1", "x2", "y2"))
    return [(x1, y1, x2, y2)] if abs(x1 - x2) > 1e-6 or abs(y1 - y2) > 1e-6 else []


def _pt_on_ortho_segment(px: float, py: float, seg: tuple[float, float, float, float], tol: float = 1.2) -> bool:
    """Return True if (px, py) lies on an orthogonal segment (diagonal segments are endpoint-only)."""
    x1, y1, x2, y2 = seg
    if abs(y1 - y2) < 0.5:
        return abs(py - y1) <= tol and (min(x1, x2) - tol <= px <= max(x1, x2) + tol)
    if abs(x1 - x2) < 0.5:
        return abs(px - x1) <= tol and (min(y1, y2) - tol <= py <= max(y1, y2) + tol)
    return False


def audit_svg_connectivity(compiled: CompiledSchematic, module: Module) -> ConnectivityAuditReport:
    """Zero-trust geometric connectivity audit over emitted SVG wire/junction/flag geometry.

    Reconstructs electrical equivalence classes strictly from emitted SVG segments,
    junction dots, visible net-stub/rail labels, and symbol pin world coordinates
    without consulting internal router net metadata.
    """
    root = ET.fromstring(compiled.svg)

    def _tag(el: ET.Element) -> str:
        return el.tag.rsplit("}", 1)[-1]

    wire_segs: list[tuple[float, float, float, float]] = []
    junctions: list[tuple[float, float]] = []
    stub_labels: list[tuple[tuple[float, float, float, float], str]] = []
    rail_anchors: list[tuple[tuple[float, float], str]] = []
    port_anchors: list[tuple[tuple[float, float], str]] = []
    bound_segs: list[tuple[int, str]] = []
    stub_groups: list[ET.Element] = []
    _, gnd_rails = classify_rails(module)
    sole_gnd = next(iter(gnd_rails)) if len(gnd_rails) == 1 else ""

    for elem in root:
        t, cls = _tag(elem), elem.attrib.get("class", "")
        if t == "g" and cls == "wires":
            pending_rect: tuple[float, float, float, float] | None = None
            for child in elem:
                ct = _tag(child)
                if segs := _elem_segs(child):
                    wire_segs.extend(segs)
                elif ct == "circle":
                    junctions.append((float(child.attrib.get("cx", "0")), float(child.attrib.get("cy", "0"))))
                elif ct == "rect" and child.attrib.get("fill") == "#ecfeff":
                    rx, ry = float(child.attrib.get("x", "0")), float(child.attrib.get("y", "0"))
                    pending_rect = (rx, ry, rx + float(child.attrib.get("width", "0")), ry + float(child.attrib.get("height", "0")))
                elif ct == "text" and pending_rect is not None:
                    if lbl := _vis_label(child, "data-net"):
                        stub_labels.append((pending_rect, lbl))
                    pending_rect = None
                elif ct == "g" and child.attrib.get("class") == "net-stub":
                    stub_groups.append(child)
        elif t == "g" and cls == "net-stub":
            stub_groups.append(elem)
        elif t == "path" and (elem.attrib.get("stroke") == "#dc2626" or cls == "power-rail"):
            wire_segs.extend(_elem_segs(elem))
        elif t == "g" and cls in ("power-rail", "rail power", "rail ground", "power-flag", "ground-flag"):
            s0, lbl, pts = len(wire_segs), "", []
            for child in elem:
                if segs := _elem_segs(child):
                    pts.append((segs[0][0], segs[0][1]))
                    if cls in ("power-rail", "rail power", "rail ground"):
                        wire_segs.extend(segs)
                elif _tag(child) == "text":
                    lbl = _vis_label(child, "data-net")
            if not lbl and cls in ("ground-flag", "rail ground") and sole_gnd:
                lbl = sole_gnd
            if lbl:
                if pts:
                    rail_anchors.append((pts[0], lbl))
                bound_segs.extend((idx, f"rail:{lbl}") for idx in range(s0, len(wire_segs)))
        elif t == "g" and cls in ("port", "port-badge"):
            lbl, tip_pt = "", None
            for child in elem:
                ct = _tag(child)
                if ct == "polygon" and (raw_pts := child.attrib.get("points", "").strip().split()):
                    tx_s, ty_s = raw_pts[0].split(",", 1)
                    tip_pt = (float(tx_s), float(ty_s))
                elif ct == "circle" and tip_pt is None:
                    tip_pt = (float(child.attrib["cx"]), float(child.attrib["cy"]))
                elif segs := _elem_segs(child):
                    wire_segs.extend(segs)
                    tip_pt = tip_pt or (segs[0][0], segs[0][1])
                elif ct == "text":
                    lbl = _vis_label(child, "data-port")
            if lbl and tip_pt is not None:
                port_anchors.append((tip_pt, lbl))

    for grp in stub_groups:
        s0, lbl = len(wire_segs), ""
        for c in grp:
            wire_segs.extend(_elem_segs(c))
            if _tag(c) == "text":
                lbl = _vis_label(c, "data-net")
        if lbl:
            bound_segs.extend((idx, f"stub:{lbl}") for idx in range(s0, len(wire_segs)))

    # Union-Find over segment indices, pin indices, stub-label nodes, and rail-label nodes
    parent: dict[str, str] = {}

    def _find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    # 1. Connect wire segments sharing endpoints or touching orthogonally at an endpoint (T-tap)
    #    Diagonal segments (45-deg cross-coupled latches) ONLY connect at their endpoints.
    seg_nodes = [f"seg:{i}" for i in range(len(wire_segs))]
    for sn in seg_nodes:
        _find(sn)
    for i, s1 in enumerate(wire_segs):
        p1a, p1b = (s1[0], s1[1]), (s1[2], s1[3])
        is_diag1 = abs(s1[0] - s1[2]) >= 0.5 and abs(s1[1] - s1[3]) >= 0.5
        for j in range(i + 1, len(wire_segs)):
            s2 = wire_segs[j]
            p2a, p2b = (s2[0], s2[1]), (s2[2], s2[3])
            is_diag2 = abs(s2[0] - s2[2]) >= 0.5 and abs(s2[1] - s2[3]) >= 0.5
            # Endpoint-to-endpoint contact (works for both orthogonal & diagonal)
            if (
                math.hypot(p1a[0] - p2a[0], p1a[1] - p2a[1]) <= 1.2
                or math.hypot(p1a[0] - p2b[0], p1a[1] - p2b[1]) <= 1.2
                or math.hypot(p1b[0] - p2a[0], p1b[1] - p2a[1]) <= 1.2
                or math.hypot(p1b[0] - p2b[0], p1b[1] - p2b[1]) <= 1.2
            ):
                _union(seg_nodes[i], seg_nodes[j])
                continue
            # Endpoint-on-orthogonal-segment T-tap (diagonal segments never T-tap mid-segment)
            if not is_diag2 and (_pt_on_ortho_segment(p1a[0], p1a[1], s2) or _pt_on_ortho_segment(p1b[0], p1b[1], s2)):
                _union(seg_nodes[i], seg_nodes[j])
            elif not is_diag1 and (_pt_on_ortho_segment(p2a[0], p2a[1], s1) or _pt_on_ortho_segment(p2b[0], p2b[1], s1)):
                _union(seg_nodes[i], seg_nodes[j])

    # 2. Explicit junction dots unite all orthogonal segments passing through them
    for jx, jy in junctions:
        hit_segs = [seg_nodes[i] for i, s in enumerate(wire_segs) if _pt_on_ortho_segment(jx, jy, s, tol=1.5)]
        for k in range(1, len(hit_segs)):
            _union(hit_segs[0], hit_segs[k])
    for idx, node in bound_segs:
        _union(node, seg_nodes[idx])

    # 3. Distant net stubs sharing the same visible label unite with the free wire tip pointing into each pill edge
    # Compute endpoint incidence count so we only match true open stub tips (degree-1 endpoints)
    ep_counts: dict[tuple[int, int], int] = defaultdict(int)
    for s in wire_segs:
        ep_counts[(round(s[0] * 2), round(s[1] * 2))] += 1
        ep_counts[(round(s[2] * 2), round(s[3] * 2))] += 1
    free_tips: list[tuple[int, float, float]] = []
    for i, s in enumerate(wire_segs):
        for ex, ey in ((s[0], s[1]), (s[2], s[3])):
            if ep_counts[(round(ex * 2), round(ey * 2))] == 1:
                free_tips.append((i, ex, ey))

    for (bx1, by1, bx2, by2), lbl in stub_labels:
        lbl_node = f"stub:{lbl}"
        _find(lbl_node)
        bx_c = (bx1 + bx2) / 2.0
        by_c = (by1 + by2) / 2.0
        # Exact geometric contact targets: 2px outside each of the 4 edge midpoints of the pill
        edge_targets = ((bx1 - 2.0, by_c), (bx2 + 2.0, by_c), (bx_c, by1 - 2.0), (bx_c, by2 + 2.0))
        best_idx: int | None = None
        best_dist = 999.0
        for i, ex, ey in free_tips:
            d = min(math.hypot(ex - tx, ey - ty) for tx, ty in edge_targets)
            if d < best_dist:
                best_dist = d
                best_idx = i
        if best_idx is not None and best_dist <= 3.5:
            _union(lbl_node, seg_nodes[best_idx])
        else:
            # Fallback for nudged pills whose leader line was blocked by obstacles: nearest free tip outside pill
            best_idx = None
            best_dist = 999.0
            for i, ex, ey in free_tips:
                if bx1 <= ex <= bx2 and by1 <= ey <= by2:
                    continue
                dx = max(bx1 - ex, 0.0, ex - bx2)
                dy = max(by1 - ey, 0.0, ey - by2)
                d = math.hypot(dx, dy)
                if d < best_dist:
                    best_dist = d
                    best_idx = i
            if best_idx is not None and best_dist <= 80.0:
                _union(lbl_node, seg_nodes[best_idx])

    # 4. Connect pins to touching segments & rail flags
    pin_keys = list(compiled.pin_coords.keys())
    for pk in pin_keys:
        px, py = compiled.pin_coords[pk]
        pnode = f"pin:{pk[0]}:{pk[1]}"
        _find(pnode)
        for i, s in enumerate(wire_segs):
            p1a, p1b = (s[0], s[1]), (s[2], s[3])
            if (
                math.hypot(px - p1a[0], py - p1a[1]) <= 1.5
                or math.hypot(px - p1b[0], py - p1b[1]) <= 1.5
                or _pt_on_ortho_segment(px, py, s, tol=1.2)
            ):
                _union(pnode, seg_nodes[i])
        for (ax, ay), rlbl in rail_anchors:
            if math.hypot(px - ax, py - ay) <= 1.5:
                _union(pnode, f"rail:{rlbl}")

    # 5. Also unite unified power rail segments with individual power flags sharing the same rail label
    #    (detect unified rail text labels immediately above red rail paths)
    red_rail_texts: list[tuple[float, float, str]] = []
    for elem in root:
        if _tag(elem) == "text" and elem.attrib.get("fill") == "#dc2626":
            if lbl := _vis_label(elem, "data-net"):
                red_rail_texts.append((float(elem.attrib.get("x", "0")), float(elem.attrib.get("y", "0")), lbl))
    for rx, ry, rlbl in red_rail_texts:
        for i, s in enumerate(wire_segs):
            if abs(s[1] - s[3]) < 0.5 and abs((s[1] - 7.0) - ry) <= 3.0 and (min(s[0], s[2]) <= rx <= max(s[0], s[2])):
                _union(seg_nodes[i], f"rail:{rlbl}")

    # 6. Compare reconstructed pin equivalence classes against ground-truth module netlist
    #    (supports both scalar pin_coords and folded DeviceArray/InstanceArray anchors)
    net_to_pin_nodes: dict[str, list[str]] = defaultdict(list)
    folded_dev_skip: set[str] = set()
    folded_bus_nets: set[str] = set()
    for arr in getattr(module, "device_arrays", ()):
        if any((arr.raw_ref, pname) in compiled.pin_coords for pname in arr.pin_bindings):
            folded_dev_skip.update(arr.members)
            for pname, net in arr.pin_bindings.items():
                if net and (arr.raw_ref, pname) in compiled.pin_coords:
                    net_to_pin_nodes[net].append(f"pin:{arr.raw_ref}:{pname}")
                    if "<" in net or "[" in net:
                        folded_bus_nets.add(net)
    for ref, dev in module.devices.items():
        if ref in folded_dev_skip:
            continue
        for pname, net in dev.pins.items():
            if net and (ref, pname) in compiled.pin_coords:
                net_to_pin_nodes[net].append(f"pin:{ref}:{pname}")

    folded_inst_skip: set[str] = set()
    for arr in getattr(module, "instance_arrays", ()):
        if any((f"inst:{arr.raw_name}", pname) in compiled.pin_coords for pname in arr.pin_bindings):
            folded_inst_skip.update(arr.members)
            for pname, net in arr.pin_bindings.items():
                if net and (f"inst:{arr.raw_name}", pname) in compiled.pin_coords:
                    net_to_pin_nodes[net].append(f"pin:inst:{arr.raw_name}:{pname}")
                    if "<" in net or "[" in net:
                        folded_bus_nets.add(net)
    for iname, inst in module.instances.items():
        if iname in folded_inst_skip:
            continue
        for pname, net in inst.pin_bindings.items():
            if net and (f"inst:{iname}", pname) in compiled.pin_coords:
                net_to_pin_nodes[net].append(f"pin:inst:{iname}:{pname}")

    # Bind rendered port badges to wire segments before equivalence checking so bus port opens/shorts are caught
    floating_set: set[str] = set()
    for (px, py), plbl in port_anchors:
        port_node = f"port:{plbl}"
        _find(port_node)
        touched = False
        for i, s in enumerate(wire_segs):
            p1a, p1b = (s[0], s[1]), (s[2], s[3])
            if (
                math.hypot(px - p1a[0], py - p1a[1]) <= 1.5
                or math.hypot(px - p1b[0], py - p1b[1]) <= 1.5
                or _pt_on_ortho_segment(px, py, s, tol=1.2)
            ):
                _union(port_node, seg_nodes[i])
                touched = True
        if not touched:
            floating_set.add(plbl)
        if plbl in folded_bus_nets and plbl in net_to_pin_nodes:
            net_to_pin_nodes[plbl].append(port_node)

    opens: list[str] = []
    comp_to_nets: dict[str, set[str]] = defaultdict(set)
    for net, pnodes in sorted(net_to_pin_nodes.items()):
        roots = {_find(pn) for pn in pnodes}
        if len(pnodes) >= 2 and len(roots) > 1:
            opens.append(net)
        for r in roots:
            comp_to_nets[r].add(net)

    shorts_set: set[tuple[str, str]] = set()
    for nets in comp_to_nets.values():
        if len(nets) >= 2:
            snets = sorted(nets)
            for i in range(len(snets)):
                for j in range(i + 1, len(snets)):
                    shorts_set.add((snets[i], snets[j]))

    # 7. Verify every rendered port badge connects to its net's pins
    for (_, _), plbl in port_anchors:
        port_node = f"port:{plbl}"
        if plbl in net_to_pin_nodes and plbl not in floating_set:
            pin_roots = {_find(pn) for pn in net_to_pin_nodes[plbl] if pn != port_node}
            if pin_roots and _find(port_node) not in pin_roots:
                floating_set.add(plbl)

    shorts = tuple(sorted(shorts_set))
    opens_t = tuple(sorted(opens))
    floating_t = tuple(sorted(floating_set))
    return ConnectivityAuditReport(
        opens=opens_t, shorts=shorts, passed=(not opens_t and not shorts and not floating_t),
        floating_ports=floating_t,
    )
