"""``tik metadata``: show, set and unset TM4's metadata (fps, resolution, frame range...) by path.

Paths are slash-separated labels under the project, as in ``tik rename``; ``/`` is the
project itself. Values set on the project, a subproject or a task are inherited by
everything below them until something nearer sets the key again:

    tik metadata set ROOT / fps 25
    tik metadata set ROOT Shots/SQ010/SH0010 end_frame 1050
    tik metadata show ROOT Shots/SQ010/SH0010/anim
    tik metadata unset ROOT Shots/SQ010/SH0010 end_frame

Every change is an annotation (records are write-once); ``unset`` makes the record
inherit again.
"""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import CommandError, add_project_arguments
from tik_manager5.commands.create import _open
from tik_manager5.commands.edit import _find
from tik_manager5.core.errors import TikError
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine, ResolvedMetadata

PROJECT_PATHS = ("", "/", ".")


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "metadata",
        help="show, set or unset metadata (fps, resolution, frame range...)",
        description="TM4's metadata on the project, subprojects and tasks. Values are "
        "inherited down the tree; the nearest one wins.",
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    show = actions.add_parser("show", help="what a record sees and where each value comes from")
    add_project_arguments(show)
    show.add_argument(
        "path", nargs="?", default="/", help="e.g. Shots/SQ010/SH0010 (default: the project)"
    )
    show.add_argument("--json", action="store_true", help="print JSON")
    show.add_argument("--user", help="principal id to read as (default: $TIK_USER or login)")
    show.set_defaults(func=run_show)

    set_ = actions.add_parser(
        "set", help="set (override) a key on the project, a subproject or a task"
    )
    add_project_arguments(set_)
    set_.add_argument("path", help="/ for the project, or e.g. Shots/SQ010/SH0010")
    set_.add_argument("key", help="e.g. fps, resolution, start_frame, end_frame, or your own")
    set_.add_argument("value", help="e.g. 25, 1920x1080, 1001, true or text")
    set_.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    set_.set_defaults(func=run_set)

    unset = actions.add_parser("unset", help="drop a record's own value so it inherits again")
    add_project_arguments(unset)
    unset.add_argument("path", help="/ for the project, or e.g. Shots/SQ010/SH0010")
    unset.add_argument("key", help="the key to unset")
    unset.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    unset.set_defaults(func=run_unset)


def _record(engine: Engine, project: Record, path: str) -> Record:
    if path.strip() in PROJECT_PATHS:
        return project
    record = _find(engine, project, path, want_deleted=False)
    if engine.is_deleted(record.id):
        raise CommandError(f"{record.kind} {engine.label(record.id)!r} is deleted")
    return record


def _where(engine: Engine, record: Record) -> str:
    names = [engine.label(r.id) for r in engine.index.ancestors(record.id)][::-1]
    return " / ".join(names + [engine.label(record.id)])


def format_metadata(engine: Engine, record: Record, resolved: ResolvedMetadata) -> str:
    lines = [f"Metadata of {_where(engine, record)} ({record.kind})"]
    if not resolved.items:
        lines.append("  (none set here or above)")
        return "\n".join(lines)
    width = max(len(i.key) for i in resolved)
    texts = [i.text for i in resolved]
    value_width = min(max(len(t) for t in texts), 30)
    for item, text in zip_equal(resolved, texts):
        if item.overridden:
            origin = "set here"
            if item.inherited_from is not None:
                inherited = item.to_dict()["inherited_text"]
                origin += f" (overrides {inherited} from {item.inherited_from.label})"
        else:
            origin = f"from {item.source.label} ({item.source.kind})"
        if item.conflicted:
            origin += ", concurrent edits"
        lines.append(f"  {item.key:<{width}}  {text:<{value_width}}  {origin}")
    return "\n".join(lines)


def run_show(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _record(engine, project, args.path)
    resolved = engine.metadata(record.id)
    if args.json:
        print(json.dumps(resolved.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(format_metadata(engine, record, resolved))
    return 0


def run_set(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _record(engine, project, args.path)
    try:
        engine.set_metadata_text(record.id, args.key, args.value)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    item = engine.metadata(record.id).item(args.key)
    shown = item.text if item is not None else args.value
    print(f"Set {args.key} = {shown} on {record.kind} {engine.label(record.id)!r}")
    return 0


def run_unset(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _record(engine, project, args.path)
    try:
        engine.unset_metadata(record.id, args.key)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    item = engine.metadata(record.id).item(args.key)
    now = (
        f"it now inherits {item.text} from {item.source.label}"
        if item is not None
        else "nothing above sets it"
    )
    print(f"Unset {args.key} on {record.kind} {engine.label(record.id)!r}; {now}")
    return 0
