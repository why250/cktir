"""Shared helpers for CktIR CLI command modules."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ..model import Design
from ..parser import load_design


def _fail(msg: str, code: int = 1) -> int:
    print(msg, file=sys.stderr)
    return code


def _emit_json(payload: Any, out: str | None = None, *, ensure_ascii: bool = False) -> int:
    text = json.dumps(payload, indent=2, ensure_ascii=ensure_ascii)
    if out:
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def _write_output(text: str, out: str | None, msg: str = "") -> int:
    if out:
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        if msg:
            print(msg.format(out=p))
    else:
        print(text, end="")
    return 0


def _load_or_fail(path: str) -> Design | None:
    design = load_design(path)
    if design.ok:
        return design
    for d in design.diagnostics:
        if d.severity == "error":
            print(f"ERROR [{d.code}]: {d.message}", file=sys.stderr)
    return None


def _add_args(parser: argparse.ArgumentParser, specs: tuple[tuple[Any, ...], ...]) -> None:
    for spec in specs:
        flags, kw = spec[:-1], spec[-1]
        parser.add_argument(*flags, **kw)


def _add_pex_args(parser: argparse.ArgumentParser, *, req: bool = False) -> None:
    _add_args(parser, (
        ("--pex", {"required": True, "help": "Extracted RC parasitic .spice file"} if req else {"default": "", "help": "Extracted RC parasitic .spice file"}),
        ("--pex-subckt", {"default": "", "help": "Schematic target subcircuit name to replace"}),
        ("--pex-source-subckt", {"default": "", "help": "Extracted .subckt name inside --pex (requires --pex-subckt)"}),
    ))
