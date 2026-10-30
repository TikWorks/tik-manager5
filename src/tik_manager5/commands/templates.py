"""``tik templates``: the project structure templates New Project and ``tik init`` start from.

    tik templates list
    tik templates show asset_shot
    tik templates save ROOT "Studio Show" [--force]

The built-in templates are TM4's (Empty, Simple, Asset, Asset-Shot, Asset-Sequence). A
studio adds its own as ``.json`` files in a folder named by ``TIK_TEMPLATES_PATH``, a person
in their own templates folder (``tik templates list`` prints where); ``save`` writes the
open project's structure there, as TM4's "Set Project as A Structure Template" does.
"""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import CommandError, add_project_arguments
from tik_manager5.commands.create import _open
from tik_manager5.core.errors import TikError
from tik_manager5.engine.templates import (
    STUDIO_PATH_ENV,
    ProjectTemplate,
    find_templates,
    save_template,
    studio_templates_dirs,
    template_folder,
    template_from_project,
    user_templates_dir,
)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "templates",
        help="list, show or save project structure templates",
        description="Project structure templates: what a new project starts with "
        "(TM4's New Project templates, and a studio's own).",
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    list_ = actions.add_parser("list", help="every template, and where they are read from")
    list_.add_argument("--json", action="store_true", help="print JSON")
    list_.set_defaults(func=run_list)

    show = actions.add_parser("show", help="the tree a template makes")
    show.add_argument("name", help="a template id (asset_shot), name or .json file")
    show.add_argument("--json", action="store_true", help="print JSON")
    show.set_defaults(func=run_show)

    save = actions.add_parser(
        "save",
        help="save a project's structure as a template (TM4's Set Project as Template)",
    )
    add_project_arguments(save)
    save.add_argument("name", help="the template's name, e.g. 'Studio Show'")
    save.add_argument("--description", default="", help="one line for New Project")
    save.add_argument("--force", action="store_true", help="replace a template of that name")
    save.add_argument(
        "--studio",
        action="store_true",
        help="save it in the studio folder's templates, for everyone (needs configure)",
    )
    save.add_argument(
        "--structure-only",
        action="store_true",
        help="keep only subprojects and metadata, as TM4 did (no tasks, no settings)",
    )
    save.add_argument("--user", help="principal id to read as (default: $TIK_USER or login)")
    save.set_defaults(func=run_save)


def _tree_lines(template: ProjectTemplate) -> list[str]:
    lines = []
    for row in template.preview():
        indent = "  " * (row["depth"] + 1)
        if row["kind"] == "subproject":
            meta = ", ".join(f"{k} {v}" for k, v in row["metadata"].items())
            extra = f"  [{meta}]" if meta else ""
            lines.append(f"{indent}{row['name']}/  ({row['type']}){extra}")
        else:
            lines.append(f"{indent}{row['name']}: {', '.join(row['categories'])}")
    return lines


def run_list(args: argparse.Namespace) -> int:
    found = find_templates()
    if args.json:
        out = {
            "templates": [t.to_dict(preview=False) for t in found.templates],
            "problems": [p.to_dict() for p in found.problems],
            "user_folder": str(user_templates_dir()),
            "studio_folders": [str(p) for p in studio_templates_dirs()],
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    width = max(len(t.id) for t in found.templates)
    for t in found.templates:
        origin = "" if t.origin == "builtin" else f"  ({t.origin}: {t.source})"
        print(f"{t.id:<{width}}  {t.name}: {t.summary()}{origin}")
    for p in found.problems:
        print(f"not read: {p.message}")
    studio = ", ".join(str(p) for p in studio_templates_dirs()) or f"none (set {STUDIO_PATH_ENV})"
    print(f"user templates: {user_templates_dir()}")
    print(f"studio templates: {studio}")
    return 1 if found.problems else 0


def _get(name: str) -> ProjectTemplate:
    try:
        return find_templates().get(name)
    except TikError as exc:
        raise CommandError(str(exc)) from None


def run_show(args: argparse.Namespace) -> int:
    template = _get(args.name)
    if args.json:
        print(json.dumps(template.to_dict(), indent=2, ensure_ascii=False))
        return 0
    print(f"{template.name} ({template.id}, {template.origin})")
    if template.description:
        print(f"  {template.description}")
    meta = ", ".join(f"{k} {v}" for k, v in template.to_dict()["metadata"].items())
    print(f"  project metadata: {meta or 'none'}")
    print(f"  makes: {template.summary()}")
    for line in _tree_lines(template):
        print(line)
    return 0


def run_save(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    try:
        template = template_from_project(
            engine,
            project.id,
            args.name,
            args.description,
            keep_tasks=not args.structure_only,
            keep_settings=not args.structure_only,
        )
        folder = template_folder("studio" if args.studio else "user")
        if args.studio:
            from tik_manager5.commands.access import _studio

            # the studio at the folder written to (not this project's studio, which can
            # differ or be unknown here); needs manage_settings there
            _studio(str(folder.parent)).require()
        path = save_template(template, folder, overwrite=args.force)
    except TikError as exc:
        raise CommandError(str(exc)) from None
    print(f"Saved template {template.name!r} ({template.id}): {template.summary()}")
    print(f"  file: {path}")
    return 0
