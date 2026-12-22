"""Project structure templates: what a new project starts with (TM4's New Project "Template").

Tik Manager 4's New Project offers structure templates from the commons'
``structures.json``: Empty Project, Simple Project, Asset Project, Asset-Shot Project and
Asset-Sequence Project, plus any a studio adds there (by hand, or with TM4's "Set Project as
A Structure Template"). Each is the root of a ``project_structure.json``: project metadata
(``resolution``, ``fps``, ``mode``), and nested subprojects (``subs``) with their own
metadata. After writing it, TM4 always adds one task, ``main``, under the project root with
every category its category definitions hold.

TM5 does the same with ordinary records (decision 0009). Applying a template writes, through
the engine's normal create calls and nothing else: a ``metadata.<key>`` annotation per
project value, then each subproject (breadth first) with its metadata annotations and tasks,
then the ``main`` task with TM4's categories. There is no new store operation and nothing is
updated in place.

Where templates come from, later ones replacing earlier ones with the same id:

1. built in: TM4's five, with TM4's names and contents (``BUILTIN_TEMPLATES``);
2. the studio: every ``*.json`` in each folder of ``TIK_TEMPLATES_PATH`` (``os.pathsep``
   separated), then in ``templates`` of the studio folder (TM4's commons folder);
3. the user: ``*.json`` in the user's templates folder (``user_templates_dir``):
   ``%APPDATA%\\Tik\\templates`` on Windows, else ``$XDG_CONFIG_HOME/tik/templates`` or
   ``~/.config/tik/templates``; the user's ``general.user_templates`` setting or
   ``TIK_USER_TEMPLATES`` names another folder.

Save as Template (TM5-164) writes for "Me" (the user's folder) or for the "Studio"
(``<studio folder>/templates``, which needs ``configure`` on the studio, as TM4's commons
did), one file per template so two people saving different templates never overwrite each
other. It keeps the subprojects, the tasks with their categories and metadata, and the
project's own settings (``settings``: categories, metadata definitions, checks...). The
template manager renames, duplicates and deletes them per scope; a deleted file goes to the
folder's ``.trash`` folder, never removed.

A template file is one template, in TM5's shape (``subprojects``, ``tasks``, ``metadata``) or
in TM4's (``subs``, metadata keys on each node), or a whole TM4 ``structures.json`` (several
TM4 structures by key). See docs/source/developers_guide/schema.md, Project templates.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.core import metadata as md
from tik_manager5.core.settings import TM4_CATEGORIES
from tik_manager5.engine import naming
from tik_manager5.engine.errors import InvalidMetadata, InvalidName, InvalidTemplate

if TYPE_CHECKING:
    from tik_manager5.core.records import Record
    from tik_manager5.engine import Engine

__all__ = [
    "BUILTIN_TEMPLATES",
    "DEFAULT_TEMPLATE",
    "MAIN_TASK",
    "SCHEMA_VERSION",
    "STUDIO_PATH_ENV",
    "TM4_CATEGORIES",
    "USER_DIR_ENV",
    "TRASH_DIR",
    "InvalidTemplate",
    "ProjectTemplate",
    "TemplateProblem",
    "TemplateSubproject",
    "TemplateTask",
    "TemplateSet",
    "apply_template",
    "delete_template_file",
    "duplicate_template_file",
    "editable_scope",
    "find_templates",
    "load_template_file",
    "parse_template",
    "rename_template_file",
    "save_template",
    "template_folder",
    "template_from_project",
    "template_id_for",
    "user_templates_dir",
]

SCHEMA_VERSION = 1

#: Studio template folders, like TM4's commons (``os.pathsep`` separated).
STUDIO_PATH_ENV = "TIK_TEMPLATES_PATH"
#: The user's template folder, when not the default one.
USER_DIR_ENV = "TIK_USER_TEMPLATES"

#: TM4's default choice in New Project ("Empty Project").
DEFAULT_TEMPLATE = "empty"

#: The task TM4 adds under the root of every new project.
MAIN_TASK = "main"

#: Where a deleted template file goes, inside its own folder (never removed).
TRASH_DIR = ".trash"

_ASSET_GROUPS = ["Characters", "Props", "Environment", "Vehicles"]


def _tm4_assets(mode: str | None) -> dict[str, Any]:
    node: dict[str, Any] = {"name": "Assets", "path": "Assets"}
    if mode:
        node["mode"] = mode
    node["subs"] = [{"name": n, "path": f"Assets/{n}", "subs": []} for n in _ASSET_GROUPS]
    return node


#: TM4's ``defaults/structures.json``, key for key (TM4's shape), with a description each.
_TM4_STRUCTURES: dict[str, tuple[str, dict[str, Any]]] = {
    "empty": (
        "No subprojects and no project settings: the main task alone.",
        {"name": "Empty Project", "path": "", "subs": []},
    ),
    "simple": (
        "No subprojects; 1920x1080 at 25 fps, mode global.",
        {
            "name": "Simple Project",
            "path": "",
            "resolution": [1920, 1080],
            "fps": 25,
            "mode": "global",
            "subs": [],
        },
    ),
    "asset_only": (
        "Assets with Characters, Props, Environment and Vehicles; mode asset.",
        {
            "name": "Asset Project",
            "path": "",
            "resolution": [1920, 1080],
            "fps": 25,
            "mode": "asset",
            "subs": [_tm4_assets(None)],
        },
    ),
    "asset_shot": (
        "Assets (Characters, Props, Environment, Vehicles) and Shots.",
        {
            "name": "Asset-Shot Project",
            "path": "",
            "resolution": [1920, 1080],
            "fps": 25,
            "mode": "global",
            "subs": [
                _tm4_assets("asset"),
                {"name": "Shots", "path": "Shots", "mode": "shot", "subs": []},
            ],
        },
    ),
    "asset_sequence": (
        "Assets (Characters, Props, Environment, Vehicles) and Sequences.",
        {
            "name": "Asset-Sequence Project",
            "path": "",
            "resolution": [1920, 1080],
            "fps": 25,
            "mode": "global",
            "subs": [
                _tm4_assets("asset"),
                {"name": "Sequences", "path": "Sequences", "mode": "shot", "subs": []},
            ],
        },
    ),
}

_ID = re.compile(r"[^a-z0-9_-]+")
_NAME_TYPES = [
    (re.compile(r"^(seq|sq)[_\-]?\d+", re.I), "sequence"),
    (re.compile(r"^(shot|sh)[_\-]?\d+", re.I), "shot"),
    (re.compile(r"^(episode|ep)[_\-]?\d+", re.I), "episode"),
    (re.compile(r"^(season)[_\-]?\d+", re.I), "season"),
]
_KNOWN_TYPES = frozenset(
    {"asset", "sequence", "shot", "show", "season", "episode", "level", "character", "build"}
)
_GENERIC_TYPE = "global"

_TEMPLATE_KEYS = {"schema_version", "name", "description", "metadata", "main_task"}
_TEMPLATE_KEYS |= {"subprojects", "tasks", "settings"}
_SUBPROJECT_KEYS = {"name", "type", "metadata", "subprojects", "tasks"}
_TASK_KEYS = {"name", "categories", "metadata"}
#: Keys of a TM4 structure node that are not metadata.
_TM4_NODE_KEYS = {"id", "name", "path", "subs"}


# ---------------------------------------------------------------------------- model
@dataclass(frozen=True)
class TemplateTask:
    name: str
    categories: tuple[str, ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "categories": list(self.categories)}
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        return out


@dataclass(frozen=True)
class TemplateSubproject:
    name: str
    type: str
    metadata: Mapping[str, Any] = field(default_factory=dict)
    subprojects: tuple[TemplateSubproject, ...] = ()
    tasks: tuple[TemplateTask, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "type": self.type}
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        if self.subprojects:
            out["subprojects"] = [s.to_dict() for s in self.subprojects]
        if self.tasks:
            out["tasks"] = [t.to_dict() for t in self.tasks]
        return out


@dataclass(frozen=True)
class ProjectTemplate:
    """A checked template: every name, type and metadata value is known to be writable."""

    id: str
    name: str
    description: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    subprojects: tuple[TemplateSubproject, ...] = ()
    tasks: tuple[TemplateTask, ...] = ()
    #: TM4's automatic task, or None when the template turns it off.
    main_task: TemplateTask | None = None
    #: ``builtin``, ``studio`` or ``user``.
    origin: str = "builtin"
    #: The file it was read from (None for a built-in one).
    source: str | None = None
    #: Project settings a new project starts with: ``{section: {key: value}}``
    #: (``tik_manager5.core.settings``, project scope), written as setting annotations.
    settings: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    # -- reading
    def walk(self) -> Iterator[tuple[int, str, Any]]:
        """``(depth, kind, item)`` in the order a tree shows it: subprojects depth first,
        each one's tasks after its subprojects, then the root's tasks and the main task."""

        def sub(s: TemplateSubproject, depth: int) -> Iterator[tuple[int, str, Any]]:
            yield depth, "subproject", s
            for child in s.subprojects:
                yield from sub(child, depth + 1)
            for t in s.tasks:
                yield depth + 1, "task", t

        for s in self.subprojects:
            yield from sub(s, 0)
        for t in self.all_root_tasks():
            yield 0, "task", t

    def all_root_tasks(self) -> list[TemplateTask]:
        return list(self.tasks) + ([self.main_task] if self.main_task else [])

    def counts(self) -> dict[str, int]:
        out = {"subproject": 0, "task": 0, "category": 0}
        for _depth, kind, item in self.walk():
            out[kind] += 1
            if kind == "task":
                out["category"] += len(item.categories)
        return out

    def summary(self) -> str:
        c = self.counts()

        def n(count: int, word: str) -> str:
            return f"{count} {word}{'' if count == 1 else 's'}"

        settings = sum(len(v) for v in self.settings.values())
        if c["category"] == 0 and c["task"] == 0 and c["subproject"] == 0 and not settings:
            return "Nothing: an empty project"
        parts = [n(c["subproject"], "subproject"), n(c["task"], "task")]
        parts.append(n(c["category"], "category").replace("categorys", "categories"))
        if settings:
            parts.append(n(settings, "project setting"))
        return ", ".join(parts)

    def preview(self) -> list[dict[str, Any]]:
        """The tree a project made from it starts with, one row per subproject and task."""
        rows = []
        for depth, kind, item in self.walk():
            row: dict[str, Any] = {"depth": depth, "kind": kind, "name": item.name}
            if kind == "subproject":
                row["type"] = item.type
                row["metadata"] = _texts(item.metadata)
            else:
                row["categories"] = list(item.categories)
            rows.append(row)
        return rows

    def to_dict(self, *, preview: bool = True) -> dict[str, Any]:
        """The template as ``project.templates`` and ``tik templates show --json`` give it."""
        out: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "origin": self.origin,
            "source": self.source,
            "metadata": _texts(self.metadata),
            "main_task": None if self.main_task is None else self.main_task.to_dict(),
            "counts": self.counts(),
            "summary": self.summary(),
            "settings": {k: dict(v) for k, v in self.settings.items()},
        }
        if preview:
            out["preview"] = self.preview()
        return out

    def to_file_dict(self) -> dict[str, Any]:
        """TM5's template file shape; ``parse_template`` reads it back to an equal template."""
        out: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "name": self.name}
        if self.description:
            out["description"] = self.description
        out["metadata"] = dict(self.metadata)
        if self.main_task is None:
            out["main_task"] = False
        elif (
            self.main_task.name != MAIN_TASK
            or self.main_task.categories != tuple(TM4_CATEGORIES)
            or self.main_task.metadata
        ):
            out["main_task"] = self.main_task.to_dict()
        else:
            out["main_task"] = True
        out["subprojects"] = [s.to_dict() for s in self.subprojects]
        out["tasks"] = [t.to_dict() for t in self.tasks]
        if self.settings:
            out["settings"] = {k: dict(v) for k, v in self.settings.items()}
        return out


def _texts(values: Mapping[str, Any]) -> dict[str, str]:
    defs = md.DEFAULT_DEFINITIONS
    return {k: md.format_value(v, defs[k].type if k in defs else None) for k, v in values.items()}


@dataclass(frozen=True)
class TemplateProblem:
    """A template file that could not be read; listed, never fatal for the others."""

    source: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "message": self.message}


@dataclass
class TemplateSet:
    """Every template found, in the order New Project lists them, and the files that failed."""

    templates: list[ProjectTemplate]
    problems: list[TemplateProblem]

    def get(self, name: str) -> ProjectTemplate:
        """By id (``asset_shot``) or name (``Asset-Shot Project``), case-insensitively; a path
        to a ``.json`` file reads that file. Raises ``InvalidTemplate`` naming the choices."""
        text = (name or "").strip()
        if not text:
            raise InvalidTemplate("Choose a template.")
        if text.lower().endswith(".json") and Path(text).is_file():
            return load_template_file(text, origin="file")[0]
        wanted = text.casefold()
        for t in self.templates:
            if t.id.casefold() == wanted or t.name.casefold() == wanted:
                return t
        for p in self.problems:
            if Path(p.source).stem.casefold() == wanted:
                raise InvalidTemplate(p.message)
        choices = ", ".join(t.id for t in self.templates)
        raise InvalidTemplate(f"There is no template “{text}”. The templates are: {choices}.")


# ---------------------------------------------------------------------------- reading
def template_id_for(name: str) -> str:
    """A file-safe id from a name: ``Asset-Shot Project`` -> ``asset-shot_project``."""
    out = _ID.sub("_", (name or "").strip().lower().replace(" ", "_")).strip("_-")
    return out or "template"


def infer_subproject_type(
    name: str, mode: str | None, has_children: bool, has_tasks: bool, child_has_tasks: bool
) -> str:
    """The TM5 type of a TM4 subproject, by the TM4 importer's rules: a name such as
    ``SEQ_010`` or ``SH0010`` says it; else the (inherited) ``mode``: an asset-mode leaf is an
    ``asset`` and an asset-mode group ``global``; a shot-mode leaf is a ``shot``, a shot-mode
    group of shots with tasks a ``sequence``; any other group is ``global``."""
    for pattern, kind in _NAME_TYPES:
        if pattern.match(name):
            return kind
    mode = (mode or "").lower()
    if mode == "asset":
        return "asset" if has_tasks or not has_children else _GENERIC_TYPE
    if mode == "shot":
        if has_tasks or not has_children:
            return "shot"
        return "sequence" if child_has_tasks else _GENERIC_TYPE
    if mode in _KNOWN_TYPES:
        return mode
    return _GENERIC_TYPE


class _Parser:
    def __init__(self, where: str):
        self.where = where

    def fail(self, message: str) -> InvalidTemplate:
        return InvalidTemplate(f"{self.where}: {message}")

    def text(self, value: Any, what: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise self.fail(f"{what} must be a non-empty text")
        return value.strip()

    def obj(self, value: Any, what: str) -> dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise self.fail(f"{what} must be an object")
        return value

    def items(self, value: Any, what: str) -> list[Any]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise self.fail(f"{what} must be a list")
        return value

    def keys(self, data: Mapping[str, Any], allowed: set[str], what: str) -> None:
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise self.fail(
                f"{what} has unknown key{'s' if len(unknown) > 1 else ''} "
                f"{', '.join(unknown)} (allowed: {', '.join(sorted(allowed))})"
            )

    def name(self, value: Any, what: str) -> str:
        if not isinstance(value, str):
            raise self.fail(f"{what} must be a text")
        try:
            return naming.check_name(value, what)
        except InvalidName as exc:
            raise self.fail(str(exc)) from None

    def metadata(self, values: Mapping[str, Any], what: str) -> dict[str, Any]:
        out = {}
        for key, value in values.items():
            if value is None:
                continue
            try:
                out[md.check_key(key)] = md.check_value(key, value)
            except InvalidMetadata as exc:
                raise self.fail(f"{what}: {exc}") from None
        return out

    def siblings(self, names: Iterable[str], what: str) -> None:
        seen: list[str] = []
        for n in names:
            hit = naming.find_collision(n, seen)
            if hit is not None:
                raise self.fail(f"{what} has two subprojects or tasks named {hit!r} and {n!r}")
            seen.append(n)

    def categories(self, value: Any, what: str) -> tuple[str, ...]:
        names = [self.name(c, f"category of {what}") for c in self.items(value, what)]
        for i, c in enumerate(names):
            hit = naming.find_collision(c, names[:i])
            if hit is not None:
                raise self.fail(f"{what} lists the category {c!r} twice")
        return tuple(names)

    # -- TM5 shape
    def task(self, data: Any, where: str) -> TemplateTask:
        if not isinstance(data, dict):
            raise self.fail(f"a task in {where} must be an object")
        self.keys(data, _TASK_KEYS, f"a task in {where}")
        name = self.name(data.get("name"), f"task name in {where}")
        if "categories" not in data:
            raise self.fail(f"task {name!r} in {where} needs a list of categories")
        cats = self.categories(data.get("categories"), f"task {name!r}")
        meta = self.metadata(self.obj(data.get("metadata"), "metadata"), f"task {name!r}")
        return TemplateTask(name, cats, meta)

    def subproject(self, data: Any, mode: str | None, where: str) -> TemplateSubproject:
        if not isinstance(data, dict):
            raise self.fail(f"a subproject in {where} must be an object")
        self.keys(data, _SUBPROJECT_KEYS, f"a subproject in {where}")
        name = self.name(data.get("name"), f"subproject name in {where}")
        meta = self.metadata(self.obj(data.get("metadata"), "metadata"), f"subproject {name!r}")
        mode = meta.get("mode", mode)
        children = [
            self.subproject(c, mode, name) for c in self.items(data.get("subprojects"), name)
        ]
        tasks = [self.task(t, name) for t in self.items(data.get("tasks"), name)]
        self.siblings([s.name for s in children] + [t.name for t in tasks], f"subproject {name!r}")
        kind = data.get("type")
        if kind is None:
            kind = infer_subproject_type(
                name, mode, bool(children), bool(tasks), any(c.tasks for c in children)
            )
        elif not isinstance(kind, str) or not kind.strip() or kind != kind.strip():
            raise self.fail(f"subproject {name!r}: type must be a word such as asset or shot")
        return TemplateSubproject(name, kind, meta, tuple(children), tuple(tasks))

    def main_task(self, value: Any) -> TemplateTask | None:
        if value is None or value is True:
            return TemplateTask(MAIN_TASK, tuple(TM4_CATEGORIES))
        if value is False:
            return None
        if not isinstance(value, dict):
            raise self.fail("main_task must be true, false or a task")
        self.keys(value, _TASK_KEYS, "main_task")
        name = self.name(value.get("name", MAIN_TASK), "main_task name")
        cats = value.get("categories")
        categories = tuple(TM4_CATEGORIES) if cats is None else self.categories(cats, "main_task")
        meta = self.metadata(self.obj(value.get("metadata"), "metadata"), "main_task")
        return TemplateTask(name, categories, meta)

    def tm5(self, data: dict[str, Any], tid: str, origin: str, source: str | None):
        self.keys(data, _TEMPLATE_KEYS, "the template")
        version = data.get("schema_version", SCHEMA_VERSION)
        if version != SCHEMA_VERSION:
            raise self.fail(
                f"schema_version {version!r} is not one this Tik Manager reads ({SCHEMA_VERSION})"
            )
        name = self.text(data.get("name"), "name")
        description = data.get("description") or ""
        if not isinstance(description, str):
            raise self.fail("description must be a text")
        meta = self.metadata(self.obj(data.get("metadata"), "metadata"), "project metadata")
        mode = meta.get("mode")
        subs = [
            self.subproject(s, mode, "the project")
            for s in self.items(data.get("subprojects"), "subprojects")
        ]
        tasks = [self.task(t, "the project") for t in self.items(data.get("tasks"), "tasks")]
        main = self.main_task(data.get("main_task"))
        root_names = [s.name for s in subs] + [t.name for t in tasks]
        if main is not None:
            root_names.append(main.name)
        self.siblings(root_names, "the project")
        settings = self.settings(self.obj(data.get("settings"), "settings"))
        return ProjectTemplate(
            tid,
            name,
            description.strip(),
            meta,
            tuple(subs),
            tuple(tasks),
            main,
            origin,
            source,
            settings,
        )

    def settings(self, data: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """``{section: {key: value}}``, each value checked as a project setting."""
        from tik_manager5.core import settings as st

        out: dict[str, dict[str, Any]] = {}
        for section_name, keys in data.items():
            for key, value in self.obj(keys, f"settings.{section_name}").items():
                if value is None:
                    continue
                try:
                    checked = st.check_value(section_name, key, value, "project")
                except (st.InvalidSetting, InvalidMetadata) as exc:
                    raise self.fail(f"settings: {exc}") from None
                out.setdefault(section_name, {})[key] = checked
        return out

    # -- TM4 shape
    def tm4_node(self, data: Any, mode: str | None, where: str) -> TemplateSubproject:
        if not isinstance(data, dict):
            raise self.fail(f"a subproject in {where} (subs) must be an object")
        name = self.name(data.get("name"), f"subproject name in {where}")
        values = {k: v for k, v in data.items() if k not in _TM4_NODE_KEYS}
        meta = self.metadata(values, f"subproject {name!r}")
        mode = meta.get("mode", mode)
        children = [self.tm4_node(c, mode, name) for c in self.items(data.get("subs"), name)]
        self.siblings([c.name for c in children], f"subproject {name!r}")
        kind = infer_subproject_type(name, mode, bool(children), False, False)
        return TemplateSubproject(name, kind, meta, tuple(children))

    def tm4(
        self, data: dict[str, Any], tid: str, origin: str, source: str | None, description: str
    ) -> ProjectTemplate:
        name = self.text(data.get("name"), "name")
        values = {k: v for k, v in data.items() if k not in _TM4_NODE_KEYS}
        if values.get("mode") == "root":  # TM4's fallback structure; not a metadata value
            values.pop("mode")
        meta = self.metadata(values, "project metadata")
        mode = meta.get("mode")
        subs = [self.tm4_node(s, mode, "the project") for s in self.items(data.get("subs"), "subs")]
        main = TemplateTask(MAIN_TASK, tuple(TM4_CATEGORIES))
        self.siblings([s.name for s in subs] + [main.name], "the project")
        return ProjectTemplate(tid, name, description, meta, tuple(subs), (), main, origin, source)


def _is_tm4(data: Mapping[str, Any]) -> bool:
    return "subs" in data and "subprojects" not in data


def _is_tm4_structures(data: Mapping[str, Any]) -> bool:
    """A whole TM4 ``structures.json``: ``{key: {name, subs...}, ...}``."""
    return (
        bool(data)
        and "name" not in data
        and all(isinstance(v, dict) and "subs" in v for v in data.values())
    )


def parse_template(
    data: Any,
    template_id: str,
    *,
    origin: str = "user",
    source: str | None = None,
    description: str = "",
) -> ProjectTemplate:
    """A checked template from parsed JSON in TM5's or TM4's shape. Raises
    ``InvalidTemplate`` naming the problem."""
    parser = _Parser(source or f"template {template_id!r}")
    if not isinstance(data, dict):
        raise parser.fail("a template must be a JSON object")
    if _is_tm4(data):
        return parser.tm4(data, template_id, origin, source, description)
    return parser.tm5(data, template_id, origin, source)


def load_template_file(path: str | os.PathLike[str], origin: str = "user") -> list[ProjectTemplate]:
    """The template(s) in one file: one template, or every structure of a TM4
    ``structures.json``. Raises ``InvalidTemplate`` naming the file and the problem."""
    path = Path(path)
    where = str(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InvalidTemplate(f"{where}: cannot be read ({exc.strerror or exc})") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidTemplate(
            f"{where}: is not valid JSON (line {exc.lineno}, column {exc.colno}: {exc.msg})"
        ) from None
    if isinstance(data, dict) and _is_tm4_structures(data):
        return [
            parse_template(v, template_id_for(k), origin=origin, source=where)
            for k, v in data.items()
        ]
    return [parse_template(data, template_id_for(path.stem), origin=origin, source=where)]


def builtin_templates() -> list[ProjectTemplate]:
    return [
        parse_template(data, tid, origin="builtin", description=desc)
        for tid, (desc, data) in _TM4_STRUCTURES.items()
    ]


#: TM4's five templates, in TM4's order.
BUILTIN_TEMPLATES: tuple[ProjectTemplate, ...] = tuple(builtin_templates())


def user_templates_dir() -> Path:
    """The user's template folder: ``TIK_USER_TEMPLATES``, else the user's
    ``general.user_templates`` setting, else the default folder."""
    override = os.environ.get(USER_DIR_ENV)
    if override:
        return Path(override)
    from tik_manager5.engine.settings import UserSettings

    chosen = str(UserSettings.load().get("general", "user_templates", "") or "").strip()
    if chosen:
        return Path(chosen)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tik" / "templates"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base_path = Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".config"
    return base_path / "tik" / "templates"


def studio_templates_dirs() -> list[Path]:
    """``TIK_TEMPLATES_PATH``'s folders, then ``templates`` in the studio folder (TM4 kept
    its structure templates in the commons folder)."""
    from tik_manager5.engine.settings import studio_folder

    raw = os.environ.get(STUDIO_PATH_ENV, "")
    found = [Path(p) for p in raw.split(os.pathsep) if p.strip()]
    studio = studio_folder()
    if studio is not None:
        found.append(studio / "templates")
    return found


def find_templates(
    studio_dirs: Sequence[str | os.PathLike[str]] | None = None,
    user_dir: str | os.PathLike[str] | None = None,
) -> TemplateSet:
    """Built-in, then studio, then user templates; a later one with the same id replaces an
    earlier one in place. Files that cannot be read are listed in ``problems``."""
    studio = studio_templates_dirs() if studio_dirs is None else [Path(d) for d in studio_dirs]
    user = user_templates_dir() if user_dir is None else Path(user_dir)
    found: dict[str, ProjectTemplate] = {t.id: t for t in BUILTIN_TEMPLATES}
    problems: list[TemplateProblem] = []
    for origin, folders in (("studio", studio), ("user", [user])):
        for folder in folders:
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.json"), key=lambda p: p.name.lower()):
                try:
                    loaded = load_template_file(path, origin)
                except InvalidTemplate as exc:
                    problems.append(TemplateProblem(str(path), str(exc)))
                    continue
                for t in loaded:
                    found[t.id] = t
    return TemplateSet(list(found.values()), problems)


# ---------------------------------------------------------------------------- applying
def apply_template(
    engine: Engine,
    project_id: str,
    template: ProjectTemplate,
    metadata: Mapping[str, Any] | None = None,
) -> list[Record]:
    """Write ``template`` under the (new) project: project metadata (``metadata`` replaces
    the template's value per key; a None value drops it), the subprojects breadth first with
    their metadata and tasks, the template's root tasks, then TM4's ``main`` task. The
    template's project settings are written after the metadata. Only the engine's create,
    set_metadata and set_setting calls write. Returns every record written, in order."""
    written: list[Record] = []
    values = dict(template.metadata)
    for key, value in (metadata or {}).items():
        values[key] = value
    for key, value in values.items():
        if value is not None:
            written.append(engine.set_metadata(project_id, key, value))
    # Settings before the tasks: the categories they define are the tasks' categories.
    for section_name, keys in template.settings.items():
        for key, value in keys.items():
            written.append(engine.set_setting(section_name, key, value))

    def task(parent_id: str, t: TemplateTask) -> None:
        record = engine.create_task(parent_id, t.name, t.categories)
        written.append(record)
        written.extend(engine.children(record.id, "category"))
        for key, value in t.metadata.items():
            written.append(engine.set_metadata(record.id, key, value))

    queue: list[tuple[str, TemplateSubproject]] = [(project_id, s) for s in template.subprojects]
    while queue:
        parent_id, sub = queue.pop(0)
        record = engine.create_subproject(parent_id, sub.name, sub.type)
        written.append(record)
        for key, value in sub.metadata.items():
            written.append(engine.set_metadata(record.id, key, value))
        for t in sub.tasks:
            task(record.id, t)
        queue.extend((record.id, child) for child in sub.subprojects)
    for t in template.all_root_tasks():
        task(project_id, t)
    return written


# ---------------------------------------------------------------------------- saving
def template_from_project(
    engine: Engine,
    project_id: str,
    name: str,
    description: str = "",
    *,
    keep_tasks: bool = True,
    keep_settings: bool = True,
) -> ProjectTemplate:
    """TM4's "Set Project as A Structure Template", better: the live subprojects (labels,
    types) with the metadata set on each, the project's own metadata, and (TM5-164) every
    live task with its live categories and own metadata, and the project's own settings.
    With ``keep_tasks`` false only the structure is kept, as in TM4, and a project made from
    it gets the ``main`` task as usual."""
    from tik_manager5.core import settings as st

    name = (name or "").strip()
    if not name:
        raise InvalidTemplate("Enter a name for the template.")

    def own(record_id: str) -> dict[str, Any]:
        return {i.key: i.value for i in engine.metadata(record_id) if i.overridden}

    def tasks(parent_id: str) -> tuple[TemplateTask, ...]:
        if not keep_tasks:
            return ()
        return tuple(
            TemplateTask(
                engine.label(t.id),
                tuple(engine.label(c.id) for c in engine.children(t.id, "category")),
                own(t.id),
            )
            for t in engine.children(parent_id, "task")
        )

    def sub(record: Record) -> TemplateSubproject:
        children = engine.children(record.id, "subproject")
        return TemplateSubproject(
            engine.label(record.id),
            engine.subproject_type(record.id),
            own(record.id),
            tuple(sub(c) for c in children),
            tasks(record.id),
        )

    subs = tuple(sub(r) for r in engine.children(project_id, "subproject"))
    root_tasks = tasks(project_id)
    main = None if keep_tasks else TemplateTask(MAIN_TASK, tuple(TM4_CATEGORIES))
    settings: dict[str, dict[str, Any]] = {}
    if keep_settings:
        from tik_manager5.engine.settings import _annotated

        for sec in st.SECTIONS.values():
            if "project" in sec.scopes:
                values = _annotated(engine, project_id, sec.name)
                if values:
                    settings[sec.name] = values
    data = ProjectTemplate(
        template_id_for(name),
        name,
        description.strip(),
        own(project_id),
        subs,
        root_tasks,
        main,
        settings=settings,
    ).to_file_dict()
    # Read it back so a saved template is exactly what loading the file gives.
    return parse_template(data, template_id_for(name), origin="user")


def save_template(
    template: ProjectTemplate,
    folder: str | os.PathLike[str] | None = None,
    *,
    overwrite: bool = False,
) -> Path:
    """Write ``template`` as ``<folder>/<id>.json`` (the user's folder by default). Refuses
    to replace a file unless ``overwrite``."""
    folder = user_templates_dir() if folder is None else Path(folder)
    path = folder / f"{template.id}.json"
    if not overwrite and any(t.id == template.id for t in BUILTIN_TEMPLATES):
        raise InvalidTemplate(
            f"“{template.name}” would replace the built-in template of that name. "
            "Pick another name, or replace it."
        )
    if path.exists() and not overwrite:
        raise InvalidTemplate(
            f"A template named “{template.name}” already exists ({path}). "
            "Pick another name, or replace it."
        )
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(template.to_file_dict(), indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------- managing
def template_folder(scope: str) -> Path:
    """Where Save as Template writes for ``scope``: ``user`` (the user's folder) or
    ``studio`` (``<studio folder>/templates``). Raises ``InvalidTemplate`` for a studio
    scope with no studio folder."""
    if scope == "user":
        return user_templates_dir()
    if scope == "studio":
        from tik_manager5.engine.settings import studio_folder

        studio = studio_folder()
        if studio is None:
            raise InvalidTemplate(
                "There is no studio folder. Pick one under Settings > User > General first."
            )
        return studio / "templates"
    raise InvalidTemplate(f"Save a template for the user or the studio, not {scope!r}.")


def editable_scope(path: str | os.PathLike[str]) -> str:
    """``user`` or ``studio``: the scope of a template file the manager may change. Raises
    ``InvalidTemplate`` for anything else (a built-in template, a file elsewhere, a whole
    TM4 ``structures.json``)."""
    target = Path(path)
    if target.suffix.lower() != ".json" or not target.is_file():
        raise InvalidTemplate(f"There is no template file {target}.")
    parent = os.path.normcase(os.path.abspath(target.parent))
    scope = None
    if parent == os.path.normcase(os.path.abspath(user_templates_dir())):
        scope = "user"
    elif parent in {os.path.normcase(os.path.abspath(d)) for d in studio_templates_dirs()}:
        scope = "studio"
    if scope is None:
        raise InvalidTemplate(f"{target} is not in your or the studio's templates folder.")
    if len(load_template_file(target, scope)) != 1:
        raise InvalidTemplate(
            f"{target.name} holds several TM4 structures; edit that file itself, or save "
            "one of them again as a template of its own."
        )
    return scope


def delete_template_file(path: str | os.PathLike[str]) -> Path:
    """Move a template file into its folder's ``.trash`` folder (it can be put back by
    hand). Returns where it went."""
    source = Path(path)
    editable_scope(source)
    trash = source.parent / TRASH_DIR
    trash.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = trash / f"{source.stem}.{stamp}.json"
    count = 1
    while target.exists():
        count += 1
        target = trash / f"{source.stem}.{stamp}-{count}.json"
    os.replace(source, target)
    return target


def _renamed(path: Path, name: str, description: str | None, origin: str) -> ProjectTemplate:
    (template,) = load_template_file(path, origin)
    name = (name or "").strip()
    if not name:
        raise InvalidTemplate("Enter a name for the template.")
    data = template.to_file_dict()
    data["name"] = name
    if description is not None:
        data["description"] = description.strip()
    return parse_template(data, template_id_for(name), origin=origin)


def rename_template_file(
    path: str | os.PathLike[str], name: str, description: str | None = None
) -> Path:
    """Give a template file a new name (and file name), in the same folder. The old file
    goes to ``.trash``. Returns the new file."""
    source = Path(path)
    scope = editable_scope(source)
    template = _renamed(source, name, description, scope)
    target = source.parent / f"{template.id}.json"
    # The file itself (``Commercial.json`` on a case-insensitive disk too) is rewritten in
    # place; another file that already holds the name is never replaced.
    same_file = target.exists() and os.path.samefile(target, source)
    keeps_id = template.id == template_id_for(source.stem) and not target.exists()
    written = save_template(template, source.parent, overwrite=same_file or keeps_id)
    if not same_file:
        delete_template_file(source)
    return written


def duplicate_template_file(
    path: str | os.PathLike[str], name: str, scope: str | None = None
) -> Path:
    """Copy a template (any one New Project lists, built-in ones too, by file or id) under a
    new name into ``scope``'s folder (default: the user's)."""
    text = str(path)
    if Path(text).is_file():
        (template,) = load_template_file(text, "user")[:1]
    else:
        template = find_templates().get(text)
    data = template.to_file_dict()
    data["name"] = (name or "").strip()
    if not data["name"]:
        raise InvalidTemplate("Enter a name for the template.")
    copy = parse_template(data, template_id_for(data["name"]), origin=scope or "user")
    return save_template(copy, template_folder(scope or "user"))
