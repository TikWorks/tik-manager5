"""``tik rename``, ``tik delete`` and ``tik restore``: edit the structure by path.

Paths are slash-separated labels under the project, as the hub shows them; the last
part may be a subproject, a task or a category:

    tik rename ROOT Assets/Hero Heroine
    tik delete ROOT Assets/Hero/model/Rig
    tik restore ROOT Assets/Hero

Every edit is an annotation (records are write-once). Renaming changes the label only:
folders on disk keep their names. Deleting hides the record and everything under it;
no file is touched.
"""

from __future__ import annotations

import argparse

from tik_manager5.commands._common import CommandError, add_project_arguments
from tik_manager5.commands.create import _open, _parts
from tik_manager5.core.errors import TikError
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.engine.errors import InvalidName
from tik_manager5.engine.naming import collision_key


def register(subparsers) -> None:
    rename = subparsers.add_parser(
        "rename",
        help="rename a subproject, task or category (label only; folders keep their names)",
        description="Rename a subproject, task or category. Only the label changes; "
        "folders on disk keep their names.",
    )
    add_project_arguments(rename)
    rename.add_argument("path", help="e.g. Assets/Hero or Assets/Hero/model/Rig")
    rename.add_argument("new_name", help="the new name")
    rename.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    rename.set_defaults(func=run_rename)

    delete = subparsers.add_parser(
        "delete",
        help="delete a subproject, task or category (files on disk stay)",
        description="Delete a subproject, task or category and hide everything under it. "
        "Nothing on disk is deleted; `tik restore` brings it back.",
    )
    add_project_arguments(delete)
    delete.add_argument("path", help="e.g. Assets/Hero")
    delete.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    delete.set_defaults(func=run_delete)

    restore = subparsers.add_parser(
        "restore",
        help="restore a deleted subproject, task or category",
        description="Restore a deleted subproject, task or category.",
    )
    add_project_arguments(restore)
    restore.add_argument("path", help="e.g. Assets/Hero")
    restore.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    restore.set_defaults(func=run_restore)


def _key(name: str) -> str | None:
    try:
        return collision_key(name)
    except InvalidName:
        return None


def _find(engine: Engine, project: Record, path: str, *, want_deleted: bool) -> Record:
    """Walk labels down from the project. Deleted records are found too; when a live and a
    deleted sibling share a label, the last step prefers the deleted one for a restore."""
    parts = _parts(path)
    parent = project
    for i, name in enumerate(parts):
        kinds = ("category",) if parent.kind == "task" else ("subproject", "task")
        key = _key(name)
        found = [
            r
            for r in engine.children(parent.id, include_deleted=True)
            if r.kind in kinds and key is not None and _key(engine.label(r.id)) == key
        ]
        if not found:
            where = "/".join(parts[: i + 1])
            raise CommandError(f"nothing named {where!r} in this project")
        last = i == len(parts) - 1
        prefer_deleted = want_deleted and last
        found.sort(key=lambda r: (engine.is_deleted(r.id) != prefer_deleted, r.id))
        parent = found[0]
    return parent


def _describe(engine: Engine, record: Record) -> str:
    return f"{record.kind} {engine.label(record.id)!r}"


def run_rename(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _find(engine, project, args.path, want_deleted=False)
    before = _describe(engine, record)
    try:
        engine.rename(record.id, args.new_name.strip())
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Renamed {before} to {args.new_name.strip()!r} (folders on disk keep their names)")
    return 0


def run_delete(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _find(engine, project, args.path, want_deleted=False)
    if engine.is_deleted(record.id):
        raise CommandError(f"{_describe(engine, record)} is already deleted")
    try:
        engine.delete(record.id)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Deleted {_describe(engine, record)} and everything under it (no files were removed)")
    return 0


def run_restore(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _find(engine, project, args.path, want_deleted=True)
    if not engine.is_deleted(record.id):
        raise CommandError(f"{_describe(engine, record)} is not deleted")
    try:
        engine.restore(record.id)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Restored {_describe(engine, record)}")
    return 0
