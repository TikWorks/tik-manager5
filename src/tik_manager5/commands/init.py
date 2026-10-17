"""``tik init <project_root> --name NAME [--template NAME]``: create the metadata folder and
the project record, and, with ``--template``, the template's structure (TM4's New Project
"Template": ``empty``, ``simple``, ``asset_only``, ``asset_shot``, ``asset_sequence`` or a
studio's own; ``tik templates list``)."""

from __future__ import annotations

import argparse
from pathlib import Path

from tik_manager5.commands._common import (
    CommandError,
    add_project_arguments,
    metadata_root,
    open_engine,
)
from tik_manager5.core.errors import TikError
from tik_manager5.engine.new_project import unsafe_project_folder
from tik_manager5.engine.templates import apply_template, find_templates


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "init", help="create a project", description="Create <project_root>/.tik and a project."
    )
    add_project_arguments(parser)
    parser.add_argument("--name", required=True, help="the project's display name")
    parser.add_argument(
        "--template",
        metavar="NAME",
        help="start from a structure template: its id (asset_shot), its name "
        '("Asset-Shot Project") or a .json file; see `tik templates list`. '
        "Without it the project starts empty",
    )
    parser.add_argument(
        "--personal",
        action="store_true",
        help="a personal project, not bound to your studio (TM4's unrestricted)",
    )
    parser.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    parser.add_argument(
        "--force",
        action="store_true",
        help="make it even in a drive root, your home folder or inside another project",
    )
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    root = Path(args.project_root)
    meta = metadata_root(args)
    if not args.name.strip():
        raise CommandError("--name must not be empty")
    unsafe = unsafe_project_folder(root)  # TM5-158: never a drive, home, or inside a project
    if unsafe is not None and not args.force:
        raise CommandError(unsafe[1] + " (--force makes it anyway)")
    template = None
    if args.template is not None:
        try:  # read and check the whole template before anything is written
            template = find_templates().get(args.template)
        except TikError as exc:
            raise CommandError(str(exc)) from None
    root.mkdir(parents=True, exist_ok=True)
    meta.mkdir(parents=True, exist_ok=True)
    engine = open_engine(root, args.user, metadata_root=meta)
    existing = list(engine.store.iter_records("project"))
    if existing:
        names = ", ".join(f"{p.body.get('name', '')!r} ({p.id})" for p in existing)
        raise CommandError(f"{meta} already holds a project: {names}")
    settings = {} if template is None else {"template": {"id": template.id, "name": template.name}}
    try:
        project = engine.create_project(args.name, settings, personal=args.personal)
    except TikError as exc:
        raise CommandError(str(exc)) from None
    print(f"Created project {args.name!r} ({project.id})")
    binding = engine.index.value(project.id, "studio")
    if binding:
        print(f"  studio: {binding['name']} (bound; the studio accepted it)")
    if template is not None:
        apply_template(engine, project.id, template)
        print(f"  template: {template.name} ({template.summary()})")
    print(f"  metadata: {meta}")
    print(f"  written as: {engine.store.actor}")
    return 0
