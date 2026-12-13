"""Strict SPICE deck assembly and validation for live SKY130 SAR12 ADC signoff (V6)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_SUBCKT_RE = re.compile(r"^\s*\.subckt\s+(\S+)(.*)$", re.IGNORECASE)
_ENDS_RE = re.compile(r"^\s*\.ends\b", re.IGNORECASE)
_INCLUDE_LIB_RE = re.compile(r"^\s*\.(include|lib)\s+(.+)$", re.IGNORECASE)
_PDK_CELL_PREFIXES = ("sky130_fd_", "sky130_ef_", "gf180mcu_", "sg13g2_")
_BEHAVIORAL_PREFIXES = ("b", "a")


@dataclass(frozen=True)
class SubcktBlock:
    name: str
    ports: tuple[str, ...]
    start_idx: int
    end_idx: int
    body_lines: tuple[str, ...]
    raw_lines: tuple[str, ...]


def _join_continuations(lines: list[str]) -> list[tuple[int, int, str]]:
    """Collapse SPICE '+' continuation lines into logical (start_idx, end_idx_excl, text) tuples."""
    logical: list[tuple[int, int, str]] = []
    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("*"):
            logical.append((i, i + 1, raw))
            i += 1
            continue
        buf = stripped
        j = i + 1
        while j < n:
            nxt = lines[j].lstrip()
            if nxt.startswith("+"):
                buf = f"{buf} {nxt[1:].strip()}"
                j += 1
            else:
                break
        logical.append((i, j, buf))
        i = j
    return logical


def _parse_subckt_header(text: str) -> tuple[str, tuple[str, ...]] | None:
    m = _SUBCKT_RE.match(text)
    if not m:
        return None
    name = m.group(1)
    rest_tokens = m.group(2).split()
    ports: list[str] = []
    for tok in rest_tokens:
        if "=" in tok or tok.lower() == "params:":
            break
        ports.append(tok)
    return name, tuple(ports)


def _extract_subckts(text: str) -> list[SubcktBlock]:
    lines = text.splitlines()
    logical = _join_continuations(lines)
    blocks: list[SubcktBlock] = []
    cur_name: str | None = None
    cur_ports: tuple[str, ...] = ()
    cur_start = 0
    cur_body: list[str] = []

    for start_i, end_i, stmt in logical:
        stripped = stmt.strip()
        if cur_name is None:
            parsed = _parse_subckt_header(stripped)
            if parsed is not None:
                cur_name, cur_ports = parsed
                cur_start = start_i
                cur_body = []
        else:
            if _ENDS_RE.match(stripped):
                blocks.append(
                    SubcktBlock(
                        name=cur_name,
                        ports=cur_ports,
                        start_idx=cur_start,
                        end_idx=end_i,
                        body_lines=tuple(cur_body),
                        raw_lines=tuple(lines[cur_start:end_i]),
                    )
                )
                cur_name = None
                cur_ports = ()
                cur_body = []
            else:
                if stripped and not stripped.startswith("*"):
                    cur_body.append(stripped)
    if cur_name is not None:
        raise ValueError(f"Unterminated .subckt {cur_name!r} (missing .ends)")
    return blocks


def _is_nonempty_body(block: SubcktBlock) -> bool:
    for ln in block.body_lines:
        s = ln.strip()
        if not s or s.startswith("*") or s.startswith("."):
            continue
        return True
    return False


def _strip_stale_includes(text: str) -> str:
    """Remove stale absolute .include/.lib lines in staged top/controller copies."""
    out: list[str] = []
    for ln in text.splitlines():
        m = _INCLUDE_LIB_RE.match(ln)
        if m:
            target = m.group(2).strip().strip('"').strip("'")
            first_tok = target.split()[0] if target.split() else ""
            if first_tok.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", first_tok):
                out.append(f"* [stripped stale absolute directive] {ln.strip()}")
                continue
        out.append(ln)
    return "\n".join(out)


def _validate_ports_exact(
    label: str,
    expected_ports: tuple[str, ...],
    actual_ports: tuple[str, ...],
) -> None:
    if len(actual_ports) != len(expected_ports):
        raise ValueError(
            f"{label} port arity mismatch: expected {len(expected_ports)} ports, got {len(actual_ports)}"
        )
    exp_lower = [p.lower() for p in expected_ports]
    act_lower = [p.lower() for p in actual_ports]
    if exp_lower != act_lower:
        for idx, (ep, ap) in enumerate(zip(expected_ports, actual_ports, strict=True)):
            if ep.lower() != ap.lower():
                raise ValueError(
                    f"{label} port order mismatch at position {idx}: expected {ep!r}, got {ap!r}"
                )


def _find_exact_one(blocks: list[SubcktBlock], target: str, source_label: str) -> SubcktBlock:
    matches = [b for b in blocks if b.name.lower() == target.lower()]
    if not matches:
        raise ValueError(f"Missing .subckt {target} in {source_label}")
    if len(matches) > 1:
        raise ValueError(f"Duplicate .subckt {target} ({len(matches)} definitions) in {source_label}")
    return matches[0]


def _replace_block_lines(text: str, block: SubcktBlock, replacement_text: str) -> str:
    lines = text.splitlines()
    rep_lines = replacement_text.splitlines()
    return "\n".join([*lines[: block.start_idx], *rep_lines, *lines[block.end_idx :]]) + "\n"


def _extract_instance_target(stmt: str) -> str | None:
    """Extract subcircuit name from a SPICE X-instance statement (ignoring trailing key=val params)."""
    tokens = stmt.split()
    if len(tokens) < 3 or not tokens[0].lower().startswith("x"):
        return None
    non_param = [t for t in tokens[1:] if "=" not in t]
    if not non_param:
        return None
    return non_param[-1]


def inspect_sar12_deck(deck: str) -> dict[str, object]:
    """Return defined subckts, unresolved non-PDK instances, and controller behavioral flag."""
    blocks = _extract_subckts(deck)
    defined = {b.name.lower() for b in blocks}
    lines = deck.splitlines()
    logical = _join_continuations(lines)
    unresolved: set[str] = set()
    for _, _, stmt in logical:
        s = stmt.strip()
        if not s or s.startswith("*") or s.startswith("."):
            continue
        if s[0].lower() == "x":
            tgt = _extract_instance_target(s)
            if tgt is None:
                continue
            tl = tgt.lower()
            if tl in defined:
                continue
            if tl.startswith(_PDK_CELL_PREFIXES):
                continue
            unresolved.add(tgt)

    ctrl_blocks = [b for b in blocks if b.name.lower() == "state_machine"]
    ctrl_behavioral = False
    if ctrl_blocks:
        for ln in ctrl_blocks[0].body_lines:
            s = ln.strip()
            if not s or s.startswith("*") or s.startswith("."):
                continue
            if s[0].lower() in _BEHAVIORAL_PREFIXES:
                ctrl_behavioral = True
                break

    return {
        "defined_subckts": sorted(defined),
        "unresolved_instances": sorted(unresolved),
        "controller_is_behavioral": ctrl_behavioral,
    }


def prepare_sar12_deck(tb: str, top: Path, controller: Path) -> str:
    """Assemble and strictly validate a live SKY130 SAR12 simulation deck.

    Validates exact port arity and order for ``SAR_ADC_12bit`` and ``state_machine``,
    replaces empty DUT and controller stubs exactly once, strips stale absolute
    ``.include``/``.lib`` directives in staged copies, and rejects unresolved local
    subcircuit instances.
    """
    top_path = Path(top)
    ctrl_path = Path(controller)
    if not top_path.is_file():
        raise ValueError(f"SAR12 top netlist not found: {top_path}")
    if not ctrl_path.is_file():
        raise ValueError(f"SAR12 controller netlist not found: {ctrl_path}")

    tb_blocks = _extract_subckts(tb)
    tb_dut = _find_exact_one(tb_blocks, "SAR_ADC_12bit", "testbench")

    top_raw = _strip_stale_includes(top_path.read_text(encoding="utf-8"))
    top_blocks = _extract_subckts(top_raw)
    top_dut = _find_exact_one(top_blocks, "SAR_ADC_12bit", str(top_path))
    if not _is_nonempty_body(top_dut):
        raise ValueError(f".subckt SAR_ADC_12bit in {top_path} has an empty body")
    _validate_ports_exact("SAR_ADC_12bit", tb_dut.ports, top_dut.ports)

    top_ctrl_stub = _find_exact_one(top_blocks, "state_machine", str(top_path))

    ctrl_raw = _strip_stale_includes(ctrl_path.read_text(encoding="utf-8"))
    ctrl_blocks = _extract_subckts(ctrl_raw)
    ctrl_def = _find_exact_one(ctrl_blocks, "state_machine", str(ctrl_path))
    if not _is_nonempty_body(ctrl_def):
        raise ValueError(f".subckt state_machine in {ctrl_path} has an empty body")
    _validate_ports_exact("state_machine", top_ctrl_stub.ports, ctrl_def.ports)

    # Replace state_machine stub in top exactly once with staged controller
    staged_top = _replace_block_lines(top_raw, top_ctrl_stub, ctrl_raw)
    # Replace SAR_ADC_12bit stub in tb exactly once with staged top
    assembled = _replace_block_lines(tb, tb_dut, staged_top)

    # Verify post-assembly uniqueness and zero unresolved local subcircuits
    final_blocks = _extract_subckts(assembled)
    _find_exact_one(final_blocks, "SAR_ADC_12bit", "assembled deck")
    _find_exact_one(final_blocks, "state_machine", "assembled deck")
    info = inspect_sar12_deck(assembled)
    unresolved = info["unresolved_instances"]
    if unresolved:
        raise ValueError(f"Unresolved subcircuit instance(s) in assembled SAR12 deck: {', '.join(unresolved)}")

    return assembled
