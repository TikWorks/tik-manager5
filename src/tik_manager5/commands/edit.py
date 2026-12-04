"""``tik rename``, ``tik delete``, ``tik restore``, ``tik omit`` and ``tik revive``: edit the
structure by path.

Paths are slash-separated labels under the project, as the hub shows them; the last
part may be a subproject, a task or a category:

    tik rename ROOT Assets/Hero Heroine
    tik delete ROOT Assets/Hero/model/Rig
    tik restore ROOT Assets/Hero
    tik omit ROOT Assets/Hero/model --reason "cut from the show"
    tik omit ROOT Assets/Hero/model/Model/model_Model_main --publish
    tik revive ROOT Assets/Hero/model
    tik purge ROOT --older-than 30 --dry-run

Every edit is an annotation (records are write-once). Renaming changes the label only:
folders on disk keep their names. Deleting hides the record and everything under it;
no file is touched. Omitting (TM4's soft hide) marks a task, a work or a work's publish
as omitted; it is separate from deleting, and ``tik revive`` undoes it. ``tik purge``
removes deleted records' files from disk for good, recording what went (TM5-148).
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
    delete.add_argument("--reason", default="", help="why, kept with the delete")
    delete.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    delete.set_defaults(func=run_delete)

    restore = subparsers.add_parser(
        "restore",
        help="restore a deleted subproject, task or category",
        description="Restore a deleted subproject, task or category.",
    )
    add_project_arguments(restore)
    restore.add_argument("path", help="e.g. Assets/Hero")
    restore.add_argument(
        "--with-parents",
        action="store_true",
        help="restore the deleted subprojects and tasks above it too",
    )
    restore.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    restore.set_defaults(func=run_restore)

    purge = subparsers.add_parser(
        "purge",
        help="remove deleted records' files from disk (cannot be undone)",
        description="List what is deleted (on its own, not under something deleted) with "
        "its files and sizes, then remove those files and record what went. Purged records "
        "can no longer be restored. An owner purges anything; anyone else only their own "
        "work with nothing published from it. Records other versions still use are left "
        "alone unless --allow-used.",
    )
    add_project_arguments(purge)
    purge.add_argument("path", nargs="?", help="only under this subproject or task")
    purge.add_argument(
        "--older-than", type=float, metavar="DAYS", help="only deletes older than DAYS days"
    )
    purge.add_argument("--dry-run", action="store_true", help="list, remove nothing")
    purge.add_argument("--yes", action="store_true", help="do not ask before removing")
    purge.add_argument(
        "--allow-used",
        action="store_true",
        help="purge records other work or publish versions still use (breaks their scenes)",
    )
    purge.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    purge.set_defaults(func=run_purge)

    omit = subparsers.add_parser(
        "omit",
        help="omit a task or work, or a work's publish (TM4's soft hide)",
        description="Omit a task or work (the path's last part may be a work under a "
        "category), or with --publish the work's publish. It stays on disk and in the "
        "history; `tik revive` brings it back.",
    )
    add_project_arguments(omit)
    omit.add_argument("path", help="e.g. Assets/Hero/model or Assets/Hero/model/Model/<work>")
    omit.add_argument("--reason", default="", help="why, kept as a note")
    omit.add_argument("--publish", action="store_true", help="omit the work's publish")
    omit.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    omit.set_defaults(func=run_omit)

    revive = subparsers.add_parser(
        "revive",
        help="revive an omitted task, work or publish",
        description="Revive an omitted task or work, or with --publish the work's publish.",
    )
    add_project_arguments(revive)
    revive.add_argument("path", help="e.g. Assets/Hero/model")
    revive.add_argument("--publish", action="store_true", help="revive the work's publish")
    revive.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    revive.set_defaults(func=run_revive)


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
        if parent.kind == "task":
            kinds: tuple[str, ...] = ("category",)
        elif parent.kind == "category":
            kinds = ("work",)
        else:
            kinds = ("subproject", "task")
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
        engine.delete(record.id, args.reason)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Deleted {_describe(engine, record)} and everything under it (no files were removed)")
    return 0


def run_restore(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _find(engine, project, args.path, want_deleted=True)
    if not engine.is_deleted(record.id) and not args.with_parents:
        raise CommandError(f"{_describe(engine, record)} is not deleted")
    try:
        engine.restore(record.id, with_parents=args.with_parents)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Restored {_describe(engine, record)}")
    return 0


def _omit_target(engine: Engine, project: Record, args: argparse.Namespace) -> Record:
    from tik_manager5.engine.publishing import publish_id_for

    record = _find(engine, project, args.path, want_deleted=False)
    if not args.publish:
        return record
    if record.kind != "work":
        raise CommandError("--publish needs a path that ends at a work")
    publish = engine.index.find(publish_id_for(record.id))
    if publish is None:
        raise CommandError(f"{_describe(engine, record)} has no publish yet")
    return publish


def run_omit(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _omit_target(engine, project, args)
    try:
        engine.omit(record.id, args.reason)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Omitted {_describe(engine, record)} (`tik revive` brings it back)")
    return 0


def run_revive(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    record = _omit_target(engine, project, args)
    try:
        engine.revive(record.id)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Revived {_describe(engine, record)}")
    return 0


def run_purge(args: argparse.Namespace) -> int:
    import sys

    from tik_manager5.engine.purge import human, plan, purge

    engine, project = _open(args)
    under = _find(engine, project, args.path, want_deleted=True).id if args.path else None
    try:
        items = plan(engine, under, args.older_than)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    if not items:
        print("Nothing deleted to purge.")
        return 0
    for item in items:
        why = f" ({item.reason})" if item.reason else ""
        print(
            f"{item.kind} {item.path}: {_count(len(item.files), 'file')}, {human(item.size)}, "
            f"deleted by {item.deleted_by} on {item.deleted_at[:10]}{why}"
        )
        for user in item.used_by:
            print(f"  still used by {user['path']} ({user['uses']})")
    total = sum(i.size for i in items)
    print(f"{_count(len(items), 'deleted record')}, {human(total)}")
    if args.dry_run:
        print("Dry run: nothing was removed.")
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            raise CommandError("purging cannot be undone: add --yes to remove these files")
        if input("Remove these files for good? Type purge to continue: ").strip() != "purge":
            print("Nothing was removed.")
            return 1
    try:
        result = purge(
            engine,
            [i.record_id for i in items],
            older_than_days=args.older_than,
            allow_used=args.allow_used,
        )
    except (TikError, ValueError, OSError) as exc:
        raise CommandError(str(exc)) from None
    gone = f", {len(result.missing)} were already gone" if result.missing else ""
    print(f"Purged {_count(len(result.purged), 'record')}: {human(result.freed)} freed{gone}")
    if result.blocked:
        print(
            f"{_count(len(result.blocked), 'record')} left alone: still used "
            "(add --allow-used to purge anyway)"
        )
    if result.failed:
        count = _count(len(result.failed), "file")
        print(f"{count} could not be removed; purge again, or remove by hand:")
        for failure in result.failed:
            print(f"  {failure['path']}: {failure['error']}")
        return 1
    return 0


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"
