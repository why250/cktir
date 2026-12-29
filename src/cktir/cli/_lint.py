"""Ruff-style `cktir check` CLI command registration."""
from __future__ import annotations

import argparse
from pathlib import Path

from ._common import _add_args, _emit_json


def _cmd_check(args: argparse.Namespace) -> int:
    from ..linter import check_paths, format_rules_table, load_lint_config

    if args.list_rules:
        print(format_rules_table(), end="")
        return 0
    targets = [Path(p) for p in (args.paths or ["."])]
    start = targets[0] if targets[0].is_dir() else targets[0].parent
    cfg = load_lint_config(
        start,
        config_path=Path(args.config) if args.config else None,
        select_override=[s.strip() for s in args.select.split(",") if s.strip()] if args.select else None,
        ignore_override=[s.strip() for s in args.ignore.split(",") if s.strip()] if args.ignore else None,
        max_devices_override=args.max_devices_per_module,
    )
    rep = check_paths(targets, config=cfg, fix=bool(args.fix), unsafe_fixes=bool(args.unsafe_fixes), show_diff=bool(args.diff))
    if args.json:
        _emit_json(rep.to_dict())
    else:
        for f in rep.findings:
            print(f.format_line())
        for ud in rep.diffs.values():
            print(ud, end="")
        print(f"[{'PASS' if rep.ok else 'FAIL'}] Checked {rep.files_checked} file(s): {rep.fixed_count} fixed, {rep.remaining_count} remaining.")
    return 0 if rep.ok else 1


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("check", help="Ruff-style AST/IR linter with configurable rules (cktir.toml) and --fix auto-repair")
    _add_args(
        p,
        (
            ("paths", {"nargs": "*", "help": "Files or directories to check (default: .)"}),
            ("--select", {"default": "", "help": "Comma-separated rule codes/prefixes to enable (e.g. E,M,F)"}),
            ("--ignore", {"default": "", "help": "Comma-separated rule codes/prefixes to ignore (e.g. S002)"}),
            ("--config", {"default": "", "help": "Explicit path to cktir.toml or pyproject.toml"}),
            ("--fix", {"action": "store_true", "help": "Apply SVS-verified safe AST auto-fixes (F001, F002)"}),
            ("--unsafe-fixes", {"action": "store_true", "help": "Enable electrical repair fixes (E002 bulk tie, M001 match drift) with --fix"}),
            ("--diff", {"action": "store_true", "help": "Show unified diff of fixes without modifying files"}),
            ("--max-devices-per-module", {"type": int, "default": None}),
            ("--list-rules", {"action": "store_true", "help": "Print all registered lint rules and exit"}),
            ("--json", {"action": "store_true"}),
        ),
    )
    p.set_defaults(func=_cmd_check)
