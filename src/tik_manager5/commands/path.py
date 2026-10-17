"""``tik path``: where a subproject, task, category, work or version is on disk (TM5-159).

    tik path ROOT Assets/Hero/model              # the task's folder
    tik path ROOT Assets/Hero/model/Model/model_Model_main --version 3 --file
    tik path ROOT tik://<project id>/<record id> --json
    tik path ROOT <record id> --link

The folder comes from the names records were created with, as the hub's Open folder and
Copy path do (``Engine.folder_of``), so a renamed record still gives its real folder.
"""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import CommandError, add_project_arguments
from tik_manager5.commands.create import _open
from tik_manager5.commands.edit import _find
from tik_manager5.core.errors import TikError
from tik_manager5.engine.locations import TIK_LINK_PREFIX


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "path",
        help="print where a subproject, task, category, work or version is on disk",
        description="Print the folder of a record named by its path (labels, as the hub "
        "shows them), its id or its tik:// link. Renamed records still give their real "
        "folder.",
    )
    add_project_arguments(parser)
    parser.add_argument(
        "target", nargs="?", default="", help="e.g. Assets/Hero/model, a record id or tik:// link"
    )
    parser.add_argument("--version", type=int, metavar="N", help="with a work: its work version N")
    parser.add_argument(
        "--publish", type=int, metavar="N", help="with a work: its publish version N"
    )
    shown = parser.add_mutually_exclusive_group()
    shown.add_argument("--file", action="store_true", help="a work version's file, not its folder")
    shown.add_argument("--relative", action="store_true", help="relative to the project root")
    shown.add_argument("--id", action="store_true", help="the record's id")
    shown.add_argument("--link", action="store_true", help="the record's tik:// link")
    shown.add_argument("--json", action="store_true", help="everything, as JSON")
    parser.add_argument("--user", help="principal id to read as (default: $TIK_USER or login)")
    parser.set_defaults(func=run)


def _record(engine, project, target: str):
    text = target.strip()
    if text.startswith(TIK_LINK_PREFIX):
        text = text[len(TIK_LINK_PREFIX) :].rsplit("/", 1)[-1]
    if not text:
        return project
    found = engine.index.find(text)
    if found is not None:
        return found
    return _find(engine, project, text, want_deleted=False)


def _version(engine, work, kind: str, number: int):
    parent = work
    if kind == "publish_version":
        publishes = engine.children(work.id, "publish", include_deleted=True)
        if not publishes:
            raise CommandError(f"{engine.label(work.id)!r} has no publishes")
        parent = publishes[0]
    for record in engine.children(parent.id, kind, include_deleted=True):
        if int(record.body.get("number") or 0) == number:
            return record
    what = "work version" if kind == "work_version" else "publish version"
    raise CommandError(f"{engine.label(work.id)!r} has no {what} {number}")


def run(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _record(engine, project, args.target)
    for kind, number in (("work_version", args.version), ("publish_version", args.publish)):
        if number is None:
            continue
        if record.kind != "work":
            raise CommandError(f"--{kind.split('_')[0]} needs a work, not a {record.kind}")
        record = _version(engine, record, kind, number)
    try:
        where = engine.folder_of(record.id)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    if args.json:
        print(json.dumps(where, indent=2, sort_keys=True))
    elif args.id:
        print(where["id"])
    elif args.link:
        print(where["link"])
    elif args.file:
        if not where["abs_file"]:
            raise CommandError(f"a {record.kind} has no file of its own; drop --file")
        print(where["abs_file"])
    elif args.relative:
        print(where["file"] or where["folder"] or ".")
    else:
        print(where["abs_folder"])
    return 0
