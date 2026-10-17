"""``tik move`` and ``tik duplicate``: move or copy a subproject or task by path (TM5-171).

    tik move ROOT Assets/Hero/rig Assets/Lantern      # under another subproject
    tik move ROOT Assets/Hero/rig /                    # to the project root
    tik duplicate ROOT Assets/Hero Assets Villain      # structure and metadata, no works

No file moves or is copied: a moved task keeps writing to the folder it was created in.
"""

from __future__ import annotations

import argparse

from tik_manager5.commands._common import CommandError, add_project_arguments
from tik_manager5.commands.create import _open
from tik_manager5.commands.edit import _find
from tik_manager5.core.errors import TikError


def register(subparsers) -> None:
    move = subparsers.add_parser(
        "move",
        help="move a subproject or task under another subproject (files stay where they are)",
        description="Move a subproject or task under another subproject, or to the project "
        "root with '/'. No file moves: new versions keep writing to its original folders.",
    )
    add_project_arguments(move)
    move.add_argument("path", help="e.g. Assets/Hero/rig")
    move.add_argument("to", help="the new parent, e.g. Assets/Lantern, or / for the root")
    move.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    move.set_defaults(func=run_move)

    dup = subparsers.add_parser(
        "duplicate",
        help="copy a subproject or task and the structure under it (no works, no files)",
        description="Copy a subproject or task with its subprojects, tasks, categories and "
        "metadata under a parent ('/' for the root) as a new name.",
    )
    add_project_arguments(dup)
    dup.add_argument("path", help="e.g. Assets/Hero")
    dup.add_argument("to", help="the parent of the copy, e.g. Assets, or / for the root")
    dup.add_argument("name", help="the copy's name")
    dup.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    dup.set_defaults(func=run_duplicate)


def _parent(engine, project, path: str):
    return (
        project if path.strip() in ("", "/") else _find(engine, project, path, want_deleted=False)
    )


def run_move(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _find(engine, project, args.path, want_deleted=False)
    parent = _parent(engine, project, args.to)
    try:
        engine.move(record.id, parent.id)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(
        f"Moved {record.kind} {engine.label(record.id)!r} under {engine.label(parent.id)!r} "
        "(files stay where they are)"
    )
    return 0


def run_duplicate(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _find(engine, project, args.path, want_deleted=False)
    parent = _parent(engine, project, args.to)
    try:
        written = engine.duplicate(record.id, parent.id, args.name)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(
        f"Duplicated {record.kind} {engine.label(record.id)!r} as {args.name!r} "
        f"({len(written)} records)"
    )
    return 0
