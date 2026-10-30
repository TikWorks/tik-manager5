"""``tik create``: add subprojects, tasks and categories to a project.

Places are written as slash-separated names under the project, as the hub shows them:

    tik create subproject ROOT Assets/Hero --type asset
    tik create task ROOT Assets/Hero/model --categories Model,Rig
    tik create category ROOT Assets/Hero/model LookDev

Missing subprojects along a path are created on the way. ``--type`` applies to the
last one; the ones in between get ``global``, as TM4 does for untyped subprojects.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager

from tik_manager5.commands._common import (
    CommandError,
    add_project_arguments,
    metadata_root,
    open_engine,
)
from tik_manager5.core.errors import PermissionDenied, TikError
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine

DEFAULT_SUBPROJECT_TYPE = "global"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "create",
        help="add subprojects, tasks and categories",
        description="Add subprojects, tasks and categories to a project.",
    )
    kinds = parser.add_subparsers(dest="kind", metavar="<kind>", required=True)

    sub = kinds.add_parser("subproject", help="add a subproject (and any missing parents)")
    add_project_arguments(sub)
    sub.add_argument("path", help="subproject path under the project, e.g. Sequences/SEQ010")
    sub.add_argument(
        "--type",
        default=DEFAULT_SUBPROJECT_TYPE,
        help="subproject type, e.g. asset, sequence, shot (default: global)",
    )
    sub.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    sub.set_defaults(func=run_subproject)

    task = kinds.add_parser("task", help="add a task with its categories")
    add_project_arguments(task)
    task.add_argument("path", help="subproject path then the task name, e.g. Assets/Hero/model")
    task.add_argument(
        "--categories",
        required=True,
        help="comma-separated category names, e.g. Model,Rig,LookDev",
    )
    task.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    task.set_defaults(func=run_task)

    category = kinds.add_parser("category", help="add a category to an existing task")
    add_project_arguments(category)
    category.add_argument("task_path", help="path of the task, e.g. Assets/Hero/model")
    category.add_argument("name", help="the category name, e.g. LookDev")
    category.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    category.set_defaults(func=run_category)


def _open(args: argparse.Namespace) -> tuple[Engine, Record]:
    meta = metadata_root(args)
    if not meta.is_dir():
        raise CommandError(f"{meta} does not exist; run `tik init` first")
    engine = open_engine(args.project_root, args.user, metadata_root=meta)
    projects = engine.index.records("project")
    if not projects:
        raise CommandError(f"{meta} holds no project; run `tik init` first")
    return engine, projects[0]


def _parts(path: str) -> list[str]:
    parts = [p.strip() for p in path.replace("\\", "/").split("/") if p.strip()]
    if not parts:
        raise CommandError("the path is empty")
    return parts


@contextmanager
def _engine_errors() -> Iterator[None]:
    """A name the engine refuses (invalid, or taken on disk in another case) as
    ``tik: error:``, not a traceback. ``PermissionDenied`` goes on to the CLI."""
    try:
        yield
    except PermissionDenied:
        raise
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None


def _child(engine: Engine, parent_id: str, kind: str, name: str) -> Record | None:
    for record in engine.children(parent_id, kind):
        if engine.label(record.id) == name:
            return record
    return None


def _subproject_path(
    engine: Engine, project: Record, parts: list[str], last_type: str | None, create: bool
) -> Record:
    parent = project
    for i, name in enumerate(parts):
        found = _child(engine, parent.id, "subproject", name)
        if found is None:
            if not create:
                where = "/".join(parts[: i + 1])
                raise CommandError(
                    f"no subproject {where!r}; create it with `tik create subproject`"
                )
            kind = last_type if i == len(parts) - 1 and last_type else DEFAULT_SUBPROJECT_TYPE
            with _engine_errors():
                found = engine.create_subproject(parent.id, name, kind)
            print(f"Created subproject {'/'.join(parts[: i + 1])} ({kind})")
        parent = found
    return parent


def run_subproject(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    parts = _parts(args.path)
    if _child_path_exists(engine, project, parts):
        raise CommandError(f"subproject {'/'.join(parts)!r} already exists")
    _subproject_path(engine, project, parts, args.type, create=True)
    return 0


def _child_path_exists(engine: Engine, project: Record, parts: list[str]) -> bool:
    parent = project
    for name in parts:
        found = _child(engine, parent.id, "subproject", name)
        if found is None:
            return False
        parent = found
    return True


def run_task(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    parts = _parts(args.path)
    categories = [c.strip() for c in args.categories.split(",") if c.strip()]
    if not categories:
        raise CommandError("--categories needs at least one name")
    parent = _subproject_path(engine, project, parts[:-1], None, create=False)
    if _child(engine, parent.id, "task", parts[-1]) is not None:
        raise CommandError(f"task {'/'.join(parts)!r} already exists")
    with _engine_errors():
        engine.create_task(parent.id, parts[-1], categories)
    print(f"Created task {'/'.join(parts)} with categories: {', '.join(categories)}")
    return 0


def run_category(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    parts = _parts(args.task_path)
    parent = _subproject_path(engine, project, parts[:-1], None, create=False)
    task = _child(engine, parent.id, "task", parts[-1])
    if task is None:
        raise CommandError(f"no task {'/'.join(parts)!r}; create it with `tik create task`")
    if _child(engine, task.id, "category", args.name) is not None:
        raise CommandError(f"category {args.name!r} already exists in {'/'.join(parts)}")
    with _engine_errors():
        engine.create_category(task.id, args.name)
    print(f"Created category {args.name} in {'/'.join(parts)}")
    return 0
