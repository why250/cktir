"""Command-line interface for CktIR."""
from __future__ import annotations

import argparse

from . import _eda, _ir, _lint, _measure, _sim


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cktir", description="CktIR: Open-source Circuit IR & EDA compiler")
    sub = parser.add_subparsers(dest="command", required=True)
    for mod in (_ir, _lint, _sim, _measure, _eda):
        mod.register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


__all__ = ["build_parser", "main"]
