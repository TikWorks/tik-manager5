"""``tik conflicts ROOT [PATH]``: list fields two people changed at the same time.

When two people change the same field (a name, a status, deleted, a subproject's type,
notes, tags, a metadata key) without having seen each other's change, both values are
kept and the latest change wins by a tie-break (docs/decisions/0003). This lists those
fields in plain words, for the whole project or everything under a path:

    tik conflicts ROOT
    tik conflicts ROOT Shots/SQ010

Settle one by choosing a value in the hub (the warning badge, then Resolve…) or by
setting the field again (``tik rename``, ``tik metadata set``...): a change made after
seeing both values wins.
"""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import add_project_arguments
from tik_manager5.commands.create import _open
from tik_manager5.commands.edit import _find
from tik_manager5.commands.metadata import PROJECT_PATHS
from tik_manager5.engine import Engine, FieldConflict


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "conflicts",
        help="list fields two people changed at the same time",
        description="Fields (names, statuses, deleted, types, notes, tags, metadata) that two "
        "people changed without seeing each other's change, with every value and which one "
        "is shown. For the whole project, or everything under PATH.",
    )
    add_project_arguments(parser)
    parser.add_argument(
        "path", nargs="?", default="/", help="e.g. Shots/SQ010 (default: the whole project)"
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--user", help="principal id to read as (default: $TIK_USER or login)")
    parser.set_defaults(func=run)


def _where(path: tuple[str, ...]) -> str:
    return " / ".join(path)


def format_conflicts(where: str, found: list[FieldConflict]) -> str:
    if not found:
        return f"No conflicts in {where}."
    count = "1 conflict" if len(found) == 1 else f"{len(found)} conflicts"
    lines = [f"{count} in {where}:"]
    for conflict in found:
        kind = conflict.kind.replace("_", " ")
        what = f"{kind}, deleted" if conflict.deleted else kind
        lines.append(f"  {_where(conflict.path)} ({what})")
        lines.append(f"    {conflict.text}")
    lines.append(
        "Settle one by choosing a value in the hub (the warning badge, then Resolve…), or set "
        "the field again (tik rename, tik metadata set...): a change made after seeing both "
        "values wins."
    )
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    found, where = _conflicts(engine, project, args.path)
    if args.json:
        print(json.dumps([c.to_dict() for c in found], indent=2, ensure_ascii=False))
    else:
        print(format_conflicts(where, found))
    return 0


def _conflicts(engine: Engine, project, path: str) -> tuple[list[FieldConflict], str]:
    if path.strip() in PROJECT_PATHS:
        return engine.conflicts(), engine.label(project.id)
    record = _find(engine, project, path, want_deleted=False)
    names = [engine.label(r.id) for r in engine.index.ancestors(record.id)][::-1]
    where = " / ".join([*names, engine.label(record.id)])
    return engine.conflicts(record.id, subtree=True), where
