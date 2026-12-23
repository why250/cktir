"""IR, formatting, indexing, SVS, refactoring, import, migration, and info CLI commands."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import __version__
from ..backend import emit_netlist, list_backends
from ..fmt import format_ckt_dict, format_ckt_json
from ..import_spice import import_spice_file
from ..parser import load_design
from ..refactor import rename_net, set_device_params
from ..svs import check_svs
from ._common import _add_args, _emit_json, _fail, _load_or_fail, _write_output


def _cmd_validate(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    passed = design.ok and (not args.strict or not any(d.severity == "warning" for d in design.diagnostics))
    if args.json:
        _emit_json({"ok": passed, "root": design.root.name, "modules": sorted(design.modules), "diagnostics": [d.to_dict() for d in design.diagnostics]})
    else:
        print(f"[{'PASS' if passed else 'FAIL'}] {design.root.name} ({len(design.modules)} module(s))")
        for d in design.diagnostics:
            print(f"  - {d.severity.upper()} [{d.code}]{f' @ {d.location}' if d.location else ''}: {d.message}")
    return 0 if passed else 1


def _cmd_netlist(args: argparse.Namespace) -> int:
    design = _load_or_fail(args.file)
    if design is None:
        return 1
    return _write_output(emit_netlist(design, backend=args.backend), args.output, f"Wrote {args.backend} netlist to {{out}}")


def _cmd_fmt(args: argparse.Namespace) -> int:
    target = Path(args.file)
    original = target.read_text(encoding="utf-8")
    formatted = format_ckt_json(target, normalize_numbers=not args.no_normalize)
    if args.check:
        if original != formatted:
            return _fail(f"[NEEDS FORMAT] {target}")
        print(f"[OK] {target}")
        return 0
    if args.write:
        target.write_text(formatted, encoding="utf-8")
        print(f"Formatted {target}")
        return 0
    print(formatted, end="")
    return 0


def _cmd_index(args: argparse.Namespace) -> int:
    from ..workbench import WorkbenchKernel

    module, depth, view = getattr(args, "module", "") or "", getattr(args, "depth", None), getattr(args, "view", "full") or "full"
    try:
        res = WorkbenchKernel().index(args.path, module=module, depth=depth, view=view)
    except ValueError as exc:
        return _fail(f"ERROR: {exc}")
    if args.json:
        payload = res["entries"] if (not module and depth is None and view == "full") else res
        output = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    else:
        output = res["text"] if "text" in res else json.dumps(res["entries"], indent=2, ensure_ascii=False) + "\n"
    return _write_output(output, args.output, f"Wrote topological index ({res['count']} module(s)) to {{out}}")


def _cmd_svs(args: argparse.Namespace) -> int:
    design_a, design_b = load_design(args.file_a), load_design(args.file_b)
    if not design_a.ok or not design_b.ok:
        for label, dsn in (("A", design_a), ("B", design_b)):
            for d in dsn.diagnostics:
                if d.severity == "error":
                    print(f"ERROR [{label}:{d.code}]: {d.message}", file=sys.stderr)
        return 1
    result = check_svs(design_a, design_b, allow_port_rename=args.ignore_port_names)
    if args.json:
        _emit_json(result.to_dict())
    else:
        print(f"[{'PASS' if result.equivalent else 'FAIL'}] SVS {design_a.root.name} vs {design_b.root.name}: {result.summary}")
        for m in result.mismatches:
            print(f"  - {m}")
    return 0 if result.equivalent else 1


def _cmd_diff(args: argparse.Namespace) -> int:
    from ..index import diff_designs, format_pr_diff_markdown

    base, head = _load_or_fail(args.base), _load_or_fail(args.head)
    if base is None or head is None:
        return 1
    b_plan = json.loads(Path(args.base_plan).read_text(encoding="utf-8")) if args.base_plan else None
    h_plan = json.loads(Path(args.head_plan).read_text(encoding="utf-8")) if args.head_plan else None
    res = diff_designs(base, head, base_plan=b_plan, head_plan=h_plan)
    out = (json.dumps(res.to_dict(), indent=2, ensure_ascii=False) + "\n") if args.json else format_pr_diff_markdown(res)
    rc = _write_output(out, args.output, "Wrote subspace diff to {out}")
    return 2 if (rc == 0 and args.fail_on_electrical and not res.electrical_invariant) else rc


def _cmd_edit_set_device(args: argparse.Namespace) -> int:
    updates: dict[str, str] = {}
    for pair in args.params:
        if "=" not in pair:
            return _fail(f"ERROR: expected key=value argument, got '{pair}'.")
        k, v = pair.split("=", 1)
        updates[k.strip()] = v.strip()
    res = set_device_params(args.file, args.ref, updates, sync_match=not args.no_sync_match)
    if args.json:
        return _emit_json(res.to_dict())
    synced = f" (synced match peers: {', '.join(res.synced_match_devices)})" if res.synced_match_devices else ""
    print(f"Updated {', '.join(res.updated_targets)} in {res.file}{synced}")
    return 0


def _cmd_edit_rename_net(args: argparse.Namespace) -> int:
    res = rename_net(args.file, args.old_net, args.new_net)
    if args.json:
        return _emit_json(res.to_dict())
    print(f"Renamed net '{args.old_net}' -> '{args.new_net}' across {len(res.updated_targets)} reference(s) in {res.file}")
    return 0


def _cmd_import_spice(args: argparse.Namespace) -> int:
    pdk_profile = getattr(args, "pdk", "auto")
    if getattr(args, "decompose", False):
        from ..import_spice import decompose_flat_spice_module, import_spice_text

        src, out = Path(args.spice_file), Path(args.output)
        out.mkdir(parents=True, exist_ok=True)
        mods = import_spice_text(src.read_text(encoding="utf-8"), top_name=src.stem.upper(), pdk_profile=pdk_profile)
        written: list[Path] = []
        for mdoc in mods.values():
            sub_mods, rep = decompose_flat_spice_module(mdoc, max_devices_per_block=args.max_block_devices)
            for sname, sdoc in sub_mods.items():
                dest = out / f"{sname.lower()}.ckt.json"
                dest.write_text(json.dumps(sdoc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                written.append(dest)
            print(f"Decomposed {rep.top_module}: {rep.total_devices} devices -> {rep.num_blocks} block(s) (max {rep.max_block_size}/block, {rep.cut_nets} cut nets)")
    else:
        from ..import_spice_lex import _find_default_sandbox_root

        sb_root = getattr(args, "sandbox_root", "") or _find_default_sandbox_root(Path(args.spice_file))
        written = import_spice_file(
            args.spice_file, args.output, pdk_profile=pdk_profile,
            sandbox_root=sb_root, fold_arrays=bool(getattr(args, "fold_arrays", False)),
        )
    for path in written:
        print(f"Imported {path}")
    return 0


def _cmd_migrate(args: argparse.Namespace) -> int:
    from ..migrate import migrate_path

    report = migrate_path(args.path, check=args.check, verify_svs=not args.no_svs, normalize=not args.no_normalize)
    if args.json:
        _emit_json(report.to_dict())
    else:
        for e in report.entries:
            if e.error:
                print(f"[ERROR] {e.path}: {e.error}", file=sys.stderr)
            elif e.changed:
                action = "WOULD MIGRATE" if args.check else "MIGRATED"
                svs_tag = " (SVS OK)" if e.svs_equivalent else ""
                print(f"[{action}] {e.path}: {', '.join(e.changes)}{svs_tag}")
            else:
                print(f"[OK] {e.path}: already {e.to_schema}")
        print(f"Summary: total={report.total_files}, changed={report.changed_files}, already_v02={report.already_v02}, failed={report.failed_files}")
    return 0 if report.ok else 1


def _cmd_import_project(args: argparse.Namespace) -> int:
    from ..frontend import detect_frontend, get_frontend

    src = Path(args.path)
    try:
        fe = detect_frontend(src) if args.frontend == "auto" else get_frontend(args.frontend)
    except (KeyError, ValueError) as exc:
        return _fail(f"ERROR: {exc}")
    pdk = None if args.pdk in ("auto", "none", "") else args.pdk
    for path in fe.import_project(src, Path(args.output), pdk=pdk):
        print(f"Imported {path}")
    return 0



def _cmd_semantics(args: argparse.Namespace) -> int:
    from ..semantics import audit_semantics, render_semantics_summary, seed_semantics_from_motifs, strip_semantics

    design = _load_or_fail(args.file)
    if design is None:
        return 1
    action = args.sem_command
    if action == "audit":
        report = audit_semantics(design.root)
        if args.format == "json":
            _emit_json(report.to_dict())
        else:
            status = "PASS" if report.ok else "WARN"
            print(f"[{status}] {design.root.name}: fresh={report.fresh_count}, stale={report.stale_count}, dangling={report.dangling_count}")
            for d in report.diagnostics:
                print(f"  - {d.severity.upper()} [{d.code}] @ {d.location}: {d.message}")
        return 0 if report.ok else 1
    if action == "summary":
        sys.stdout.write(render_semantics_summary(design.root, include_stale=bool(args.include_stale)))
        return 0
    raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if action == "seed":
        raw["semantics"] = seed_semantics_from_motifs(design.root, merge=not bool(args.replace))
        formatted = json.dumps(format_ckt_dict(raw, normalize_numbers=False), indent=2, ensure_ascii=False) + "\n"
        return _write_output(formatted, args.out, "Seeded semantics to {out}")
    if action == "strip":
        stripped = strip_semantics(raw)
        formatted = json.dumps(format_ckt_dict(stripped, normalize_numbers=False), indent=2, ensure_ascii=False) + "\n"
        return _write_output(formatted, args.out, "Stripped semantics to {out}")
    return _fail(f"Unknown semantics action: {action}")


def _cmd_info(_args: argparse.Namespace) -> int:
    from ..frontend import list_frontends
    from ..schematic import list_schematic_compilers
    from ..sim import list_simulators

    print(f"CktIR v{__version__}")
    print(f"Registered backends: {', '.join(list_backends())}")
    print(f"Registered frontends: {', '.join(list_frontends())}")
    print(f"Registered simulators: {', '.join(list_simulators())}")
    print(f"Registered schematic compilers: {', '.join(list_schematic_compilers())}")
    return 0


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_val = sub.add_parser("validate", help="Validate a .ckt.json/.jsonc/.yaml file, its imports, and run ERC checks")
    _add_args(p_val, (("file", {"help": "Path to root CktIR file"}), ("--json", {"action": "store_true"}), ("--strict", {"action": "store_true"})))
    p_val.set_defaults(func=_cmd_validate)

    p_net = sub.add_parser("netlist", help="Compile a CktIR design to a target netlist")
    _add_args(p_net, (("file", {"help": "Path to root CktIR file"}), ("-b", "--backend", {"default": "spice"}), ("-o", "--output", {"default": ""})))
    p_net.set_defaults(func=_cmd_netlist)

    p_fmt = sub.add_parser("fmt", help="Format a .ckt.json file and normalize engineering suffixes")
    _add_args(p_fmt, (("file", {"help": "Path to .ckt.json file"}), ("-w", "--write", {"action": "store_true"}), ("--check", {"action": "store_true"}), ("--no-normalize", {"action": "store_true"})))
    p_fmt.set_defaults(func=_cmd_fmt)

    p_idx = sub.add_parser("index", help="Build a 1-line-per-module topological index with Merkle hashes")
    _add_args(p_idx, (("path", {"help": "Path to a root CktIR file or directory tree"}), ("--module", {"default": ""}), ("--depth", {"type": int, "default": None}), ("--view", {"choices": ("full", "summary", "entries", "semantic"), "default": "full"}), ("-o", "--output", {"default": ""}), ("--json", {"action": "store_true"})))
    p_idx.set_defaults(func=_cmd_index)

    p_svs = sub.add_parser("svs", help="Verify Schematic-vs-Schematic equivalence via 1-WL isomorphism")
    _add_args(p_svs, (("file_a", {}), ("file_b", {}), ("--ignore-port-names", {"action": "store_true"}), ("--json", {"action": "store_true"})))
    p_svs.set_defaults(func=_cmd_svs)

    p_dif = sub.add_parser("diff", help="Compute subspace-stratified diff (E/M/T) between two .ckt.json designs")
    _add_args(p_dif, (("base", {}), ("head", {}), ("--base-plan", {"default": ""}), ("--head-plan", {"default": ""}), ("--json", {"action": "store_true"}), ("-o", "--output", {"default": ""}), ("--fail-on-electrical", {"action": "store_true"})))
    p_dif.set_defaults(func=_cmd_diff)

    edit_sub = sub.add_parser("edit", help="Guarded AST refactoring commands").add_subparsers(dest="edit_command", required=True)
    p_set = edit_sub.add_parser("set-device", help="Update device parameters with automatic match-group sync")
    _add_args(p_set, (("file", {}), ("ref", {}), ("params", {"nargs": "+"}), ("--no-sync-match", {"action": "store_true"}), ("--json", {"action": "store_true"})))
    p_set.set_defaults(func=_cmd_edit_set_device)

    p_rn = edit_sub.add_parser("rename-net", help="Safely rename an internal net across devices and instances")
    _add_args(p_rn, (("file", {}), ("old_net", {}), ("new_net", {}), ("--json", {"action": "store_true"})))
    p_rn.set_defaults(func=_cmd_edit_rename_net)

    p_imp = sub.add_parser("import-spice", help="Import a SPICE .sp/.cir netlist into canonical .ckt.json file(s)")
    _add_args(p_imp, (("spice_file", {}), ("-o", "--output", {"default": "imported_cktir"}), ("--decompose", {"action": "store_true"}), ("--max-block-devices", {"type": int, "default": 40}), ("--pdk", {"choices": ["auto", "sky130", "gf180mcu", "ihp_sg13g2", "none"], "default": "auto"}), ("--sandbox-root", {"default": ""}), ("--fold-arrays", {"action": "store_true"})))
    p_imp.set_defaults(func=_cmd_import_spice)

    p_prj = sub.add_parser("import-project", help="Import an external EDA project/netlist via cktir.frontends")
    _add_args(p_prj, (("path", {}), ("-o", "--output", {"default": "imported_cktir"}), ("--frontend", {"default": "auto"}), ("--pdk", {"choices": ["auto", "sky130", "gf180mcu", "ihp_sg13g2", "none"], "default": "auto"})))
    p_prj.set_defaults(func=_cmd_import_project)

    p_mig = sub.add_parser("migrate", help="Deterministically migrate cktir/v0.1 files to cktir/v0.2 with 1-WL SVS verification")
    _add_args(p_mig, (("path", {}), ("--check", {"action": "store_true"}), ("--no-svs", {"action": "store_true"}), ("--no-normalize", {"action": "store_true"}), ("--json", {"action": "store_true"})))
    p_mig.set_defaults(func=_cmd_migrate)

    sem_sub = sub.add_parser("semantics", help="Seed, audit, summarize, or strip optional cktir semantics").add_subparsers(dest="sem_command", required=True)
    p_sseed = sem_sub.add_parser("seed", help="Seed zero-hash baseline semantics skeleton (motifs stay live by default)")
    _add_args(p_sseed, (("file", {}), ("--out", {"default": ""}), ("--replace", {"action": "store_true"})))
    p_sseed.set_defaults(func=_cmd_semantics)

    p_saud = sem_sub.add_parser("audit", help="Audit semantics via two-tier compile-time G_sig verification")
    _add_args(p_saud, (("file", {}), ("--format", {"choices": ("text", "json"), "default": "text"})))
    p_saud.set_defaults(func=_cmd_semantics)

    p_ssum = sem_sub.add_parser("summary", help="Render compact YAML-like semantics summary for LLM context")
    _add_args(p_ssum, (("file", {}), ("--include-stale", {"action": "store_true"})))
    p_ssum.set_defaults(func=_cmd_semantics)

    p_sstr = sem_sub.add_parser("strip", help="Strip optional semantics to fall back to SPICE-baseline IR")
    _add_args(p_sstr, (("file", {}), ("--out", {"default": ""})))
    p_sstr.set_defaults(func=_cmd_semantics)

    sub.add_parser("info", help="Show version, registered backends, and simulators").set_defaults(func=_cmd_info)
