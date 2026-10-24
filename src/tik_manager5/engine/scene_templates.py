"""Scene templates: start a work from a lighting rig, a comp script or any DCC file (TM5-149).

TM4's Create Work From Template took any file in ``<project>/_templates``,
``<commons>/_templates`` or the user's templates folder, matched by the DCC's extensions,
and deduplicated by file stem without saying which one won. TM5 looks in, first to last:

1. the project: ``<project>/.tik/templates/scenes`` (and TM4's ``<project>/_templates``);
2. the studio: ``<studio folder>/templates/scenes`` (and TM4's ``<commons>/_templates``);
3. the user: the ``general.scene_templates`` folder (``TIK_SCENE_TEMPLATES``), by default
   ``scene_templates`` beside the user's project templates folder.

Folders are searched to any depth. A template is a file, and an optional
``<file>.template.json`` beside it (``label``, ``description``, ``dcc``, ``categories``,
``thumbnail``), so two formats with one name no longer collide. A template that an earlier
source already offers with the same label and DCC is listed as shadowed, never dropped
silently. Project structure templates (``tik_manager5.engine.templates``) are separate.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.engine.works import STANDALONE, dcc_for_file

__all__ = [
    "SCOPES",
    "SceneTemplate",
    "find_template",
    "list_templates",
    "template_roots",
    "user_scene_templates_dir",
]

SCOPES = ("project", "studio", "user")
USER_DIR_ENV = "TIK_SCENE_TEMPLATES"
SIDECAR_SUFFIX = ".template.json"
#: Files that never are templates.
_SKIP_SUFFIXES = (".json", ".db", ".ini", ".tmp", ".swp", ".bak")
_SKIP_NAMES = {"Thumbs.db", ".DS_Store", "desktop.ini"}


@dataclass
class SceneTemplate:
    id: str  # "<scope>:<path relative to its folder>"
    scope: str
    label: str
    dcc: str
    path: Path
    root: Path
    description: str = ""
    categories: list[str] = field(default_factory=list)
    thumbnail: Path | None = None
    shadowed_by: str = ""  # the id of the template that wins over this one

    def suits(self, category_label: str | None) -> bool:
        if not self.categories or not category_label:
            return True
        return category_label.lower() in {c.lower() for c in self.categories}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scope": self.scope,
            "label": self.label,
            "dcc": self.dcc,
            "path": str(self.path),
            "folder": str(self.root),
            "description": self.description,
            "categories": list(self.categories),
            "thumbnail": str(self.thumbnail) if self.thumbnail else None,
            "shadowed_by": self.shadowed_by,
        }


def user_scene_templates_dir() -> Path:
    """``TIK_SCENE_TEMPLATES``, else the user's ``general.scene_templates`` setting, else
    ``scene_templates`` in the user's Tik settings folder."""
    override = os.environ.get(USER_DIR_ENV)
    if override:
        return Path(override)
    from tik_manager5.engine.settings import UserSettings

    chosen = str(UserSettings.load().get("general", "scene_templates", "") or "").strip()
    if chosen:
        return Path(chosen)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tik" / "scene_templates"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base_path = Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".config"
    return base_path / "tik" / "scene_templates"


def template_roots(project_root: Path | None, studio: Path | None) -> list[tuple[str, Path]]:
    """``(scope, folder)`` in the order templates win, existing or not."""
    roots: list[tuple[str, Path]] = []
    if project_root is not None:
        roots += [
            ("project", project_root / ".tik" / "templates" / "scenes"),
            ("project", project_root / "_templates"),
        ]
    if studio is not None:
        roots += [("studio", studio / "templates" / "scenes"), ("studio", studio / "_templates")]
    roots.append(("user", user_scene_templates_dir()))
    return roots


def _files(root: Path) -> Iterator[tuple[Path, frozenset[str]]]:
    """Each file under ``root`` with its folder's entry names, lowercased (to look for a
    sidecar without opening one that is not there)."""
    try:
        entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
    except OSError:
        return
    names = frozenset(e.name.lower() for e in entries)
    for entry in entries:
        if entry.name.startswith("."):
            continue
        path = Path(entry.path)
        if entry.is_dir(follow_symlinks=False):
            yield from _files(path)
        elif entry.is_file():
            yield path, names


def _sidecar(path: Path) -> dict[str, Any]:
    side = path.with_name(path.name + SIDECAR_SUFFIX)
    try:
        data = json.loads(side.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _scan(scope: str, root: Path) -> list[SceneTemplate]:
    out = []
    for path, names in _files(root):
        name = path.name
        if name in _SKIP_NAMES or name.lower().endswith(_SKIP_SUFFIXES) or not path.suffix:
            continue
        info = _sidecar(path) if (name + SIDECAR_SUFFIX).lower() in names else {}
        thumb = info.get("thumbnail")
        thumbnail = (path.parent / thumb) if isinstance(thumb, str) and thumb else None
        categories = info.get("categories")
        rel = path.relative_to(root).as_posix()
        out.append(
            SceneTemplate(
                id=f"{scope}:{rel}" if root.name != "_templates" else f"{scope}:_templates/{rel}",
                scope=scope,
                label=str(info.get("label") or path.stem),
                dcc=str(info.get("dcc") or dcc_for_file(path)),
                path=path,
                root=root,
                description=str(info.get("description") or ""),
                categories=[str(c) for c in categories] if isinstance(categories, list) else [],
                thumbnail=thumbnail if thumbnail and thumbnail.is_file() else None,
            )
        )
    return out


def list_templates(
    project_root: Path | None,
    studio: Path | None,
    *,
    dcc: str | None = None,
    category_label: str | None = None,
    include_shadowed: bool = True,
) -> list[SceneTemplate]:
    """Every scene template, the winning ones first in scope order; ``dcc`` keeps only that
    DCC's (``standalone`` keeps them all, as TM4 did), ``category_label`` drops templates
    whose sidecar names other categories."""
    found: list[SceneTemplate] = []
    winners: dict[tuple[str, str], str] = {}
    for scope, root in template_roots(project_root, studio):
        for template in _scan(scope, root):
            key = (template.label.lower(), template.dcc)
            if key in winners:
                template.shadowed_by = winners[key]
            else:
                winners[key] = template.id
            found.append(template)
    if dcc and dcc != STANDALONE:
        found = [t for t in found if t.dcc == dcc]
    found = [t for t in found if t.suits(category_label)]
    if not include_shadowed:
        found = [t for t in found if not t.shadowed_by]
    return found


def find_template(project_root: Path | None, studio: Path | None, template_id: str):
    """The template with this id, or None."""
    for template in list_templates(project_root, studio):
        if template.id == template_id:
            return template
    return None
