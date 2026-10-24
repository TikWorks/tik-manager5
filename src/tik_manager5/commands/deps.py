"""``tik deps ...``: dependency tracking for everything ingested through Tik Manager (TM5-175).

- ``tik deps closure ROOT ID [--files] [--verify] [--json]``: every record a work version
  or publish version reaches through its inputs, each once, with cycles marked and
  missing, deleted or purged inputs reported; ``--files`` lists their files
  (project-relative and absolute paths, sha256, size), ``--verify`` checks them on disk.
- ``tik deps inputs ROOT ID [--json]``: what a version stands for now (recorded inputs,
  plus ingests since its save, minus removals), with where each came from.
- ``tik deps ingest ROOT WORK_VERSION INPUT [--mode M]``: record that a publish version
  (or a work version) was brought into a work version's scene by a tool with no Tik
  Manager integration of its own; ``tik deps remove ROOT WORK_VERSION INPUT`` records it
  taken out.

Files a person brings in outside Tik Manager are theirs to track.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from tik_manager5.commands._common import CommandError, add_project_arguments, open_engine
from tik_manager5.core.errors import TikError

__all__ = ["register"]


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "deps",
        help="dependencies: the closure of a version, its inputs, recording ingests",
        description="Reach every dependency of a work version or publish version: whatever "
        "was ingested into it through Tik Manager, in any DCC or none.",
    )
    sub = parser.add_subparsers(dest="deps_command", required=True)
    closure = sub.add_parser("closure", help="every dependency of a version, each once")
    _common(closure)
    _json_flag(closure)
    closure.add_argument("record_id", help="a work version or publish version id")
    closure.add_argument("--files", action="store_true", help="list their files too")
    closure.add_argument(
        "--verify", action="store_true", help="check every file on disk (reads and hashes them)"
    )
    closure.set_defaults(func=run_closure)
    inputs = sub.add_parser("inputs", help="what a version stands for now, and from where")
    _common(inputs)
    _json_flag(inputs)
    inputs.add_argument("record_id", help="a work version or publish version id")
    inputs.set_defaults(func=run_inputs)
    ingest = sub.add_parser("ingest", help="record an ingest into a work version's scene")
    _common(ingest)
    ingest.add_argument("work_version_id", help="the work version the scene is")
    ingest.add_argument("input_id", help="the publish version (or work version) brought in")
    ingest.add_argument("--mode", default="", help="import or reference")
    ingest.set_defaults(func=run_ingest)
    remove = sub.add_parser("remove", help="record an input taken out of a work version's scene")
    _common(remove)
    remove.add_argument("work_version_id", help="the work version the scene is")
    remove.add_argument("input_id", help="the input taken out")
    remove.set_defaults(func=run_remove)


def _common(parser: argparse.ArgumentParser) -> None:
    add_project_arguments(parser)
    parser.add_argument("--user", help="who is acting (default: TIK_USER or your login)")


def _json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")


def _engine(args: argparse.Namespace):
    from tik_manager5.commands._common import metadata_root

    meta = metadata_root(args)
    if not meta.is_dir():
        raise CommandError(f"{meta} does not exist; is {args.project_root} a tik project?")
    return open_engine(args.project_root, args.user, metadata_root=meta)


def _label(node: dict[str, Any]) -> str:
    number = node.get("number")
    kind = "work" if node.get("kind") == "work_version" else "publish"
    name = node.get("work_name") or node.get("id")
    where = f" ({node['path']})" if node.get("path") else ""
    return f"{name}{where} {kind} v{int(number or 0):03d}"


def run_closure(args: argparse.Namespace) -> int:
    engine = _engine(args)
    try:
        found = engine.dependency_closure(
            args.record_id, files=bool(args.files or args.verify), verify=args.verify
        )
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    if args.json:
        print(json.dumps(found, indent=2, sort_keys=True))
        return _code(found, args.verify)
    print(f"{_label(found['root'])}: {found['totals']['records']} dependencies")
    for node in found["records"]:
        flags = [f for f in ("deleted", "purged", "cycle", "out_of_date") if node.get(f)]
        if node.get("unsafe"):
            flags.append("unprotected work version")
        extra = f"  [{', '.join(flags)}]" if flags else ""
        print(f"{'  ' * node['depth']}{_label(node)}  {node['id']}{extra}")
    for item in found["missing"]:
        print(f"missing: {item['id']} ({item['reason']}), listed by {item['via']}")
    for loop in found["cycles"]:
        print("cycle: " + " -> ".join(loop["path"]))
    if found["hidden"]:
        print(f"{found['hidden']} you cannot read left out")
    if args.files or args.verify:
        for entry in (found["root"].get("files") or []) + found["files"]:
            state = ""
            if args.verify:
                state = "ok      " if entry.get("ok") else f"PROBLEM {entry.get('problem')}  "
            print(f"{state}{entry['abs_path']}  {entry.get('sha256') or '-'}  {entry['size']}")
    return _code(found, args.verify)


def _code(found: dict[str, Any], verify: bool) -> int:
    if verify and found["totals"].get("problems"):
        return 1
    return 0


def run_inputs(args: argparse.Namespace) -> int:
    engine = _engine(args)
    try:
        found = engine.tracked_inputs(args.record_id)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    if args.json:
        print(json.dumps(found, indent=2, sort_keys=True))
        return 0
    for item in found:
        scene = {True: "", False: "  not found in scene", None: ""}[item["in_scene"]]
        number = f" v{item['number']:03d}" if item["number"] else ""
        print(f"{item['id']}  {item['kind']}{number}  {', '.join(item['sources'])}{scene}")
    if not found:
        print("No inputs recorded.")
    return 0


def run_ingest(args: argparse.Namespace) -> int:
    engine = _engine(args)
    try:
        record = engine.record_ingest(
            args.work_version_id, args.input_id, route="cli", mode=args.mode
        )
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print("Recorded." if record is not None else "Already recorded.")
    return 0


def run_remove(args: argparse.Namespace) -> int:
    engine = _engine(args)
    try:
        record = engine.record_removal(args.work_version_id, args.input_id, route="cli")
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print("Recorded." if record is not None else "That work version does not have it.")
    return 0
