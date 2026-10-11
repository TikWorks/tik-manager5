"""The artist's own settings for the in-DCC main window, like Tik Manager 4's ``user`` folder.

Two files in the per-user Tik folder the hub uses (``%APPDATA%\\Tik`` on Windows,
``~/Library/Application Support/Tik`` on macOS, ``$XDG_CONFIG_HOME/tik`` or ``~/.config/tik``
elsewhere):

- ``hub.json`` (the hub's) holds ``recent_projects``. The DCC reads and extends the same list,
  so a project set in Maya is a recent project in the hub and the other way round. Every other
  key in that file is kept as it is.
- ``dcc.json`` holds what only the DCC window needs: the last project, bookmarks, the last
  selection per project (TM4's ``resume.json``) and the window layout.

Reading never raises: a missing or broken file gives defaults. Python 3.9 syntax, no Qt.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional

__all__ = [
    "MAX_RECENT",
    "config_dir",
    "UserSettings",
    "ProjectCheck",
    "check_project_folder",
]

MAX_RECENT = 10
METADATA_DIR = ".tik"


def config_dir() -> str:
    """The per-user Tik folder; mirrors the hub's ``HubSettings.DefaultPath``."""
    override = os.environ.get("TIK_CONFIG_DIR")
    if override:
        return override
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
        return os.path.join(base, "Tik")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Tik")
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    if xdg and os.path.isabs(xdg):
        return os.path.join(xdg, "tik")
    return os.path.join(os.path.expanduser("~"), ".config", "tik")


def _read(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, path)


def _norm(path: str) -> str:
    return os.path.normpath(os.path.abspath(path))


def _same(a: str, b: str) -> bool:
    if sys.platform.startswith("win"):
        return _norm(a).lower() == _norm(b).lower()
    return _norm(a) == _norm(b)


class UserSettings:
    """Load once, change, ``save()``. ``directory`` defaults to ``config_dir()``."""

    def __init__(self, directory: Optional[str] = None):
        self.directory = directory or config_dir()
        self.hub_path = os.path.join(self.directory, "hub.json")
        self.path = os.path.join(self.directory, "dcc.json")
        self.data = _read(self.path)

    # -- projects ----------------------------------------------------------------------

    @property
    def last_project(self) -> Optional[str]:
        value = self.data.get("last_project")
        return value if isinstance(value, str) and value else None

    def recent_projects(self) -> List[str]:
        """Most recent first, shared with the hub."""
        values = _read(self.hub_path).get("recent_projects")
        return [v for v in values or [] if isinstance(v, str) and v]

    def set_project(self, project_root: str) -> None:
        """Remember ``project_root`` as the last project and the most recent one."""
        root = _norm(project_root)
        self.data["last_project"] = root
        hub = _read(self.hub_path)
        recent = [p for p in hub.get("recent_projects") or [] if isinstance(p, str)]
        recent = [root] + [p for p in recent if not _same(p, root)]
        hub["recent_projects"] = recent[:MAX_RECENT]
        try:
            _write(self.hub_path, hub)
        except OSError:
            pass  # a read-only profile only loses the recent list
        self.save()

    def bookmarks(self) -> List[str]:
        return [b for b in self.data.get("bookmarks") or [] if isinstance(b, str)]

    def add_bookmark(self, path: str) -> None:
        marks = [b for b in self.bookmarks() if not _same(b, path)]
        self.data["bookmarks"] = marks + [_norm(path)]
        self.save()

    def remove_bookmark(self, path: str) -> None:
        self.data["bookmarks"] = [b for b in self.bookmarks() if not _same(b, path)]
        self.save()

    # -- per-project state (TM4's resume) ----------------------------------------------

    def resume(self, project_root: str) -> Dict[str, Any]:
        """The last selection in ``project_root``: subproject, task, category, work, version
        ids and the work/publish mode."""
        states = self.data.get("resume") or {}
        for key, value in states.items():
            if _same(key, project_root) and isinstance(value, dict):
                return dict(value)
        return {}

    def set_resume(self, project_root: str, state: Dict[str, Any]) -> None:
        states = {
            k: v for k, v in (self.data.get("resume") or {}).items() if not _same(k, project_root)
        }
        states[_norm(project_root)] = dict(state)
        self.data["resume"] = states

    # -- window ------------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value

    def save(self) -> None:
        try:
            _write(self.path, self.data)
        except OSError:
            pass


class ProjectCheck:
    """Whether a folder can be set as the project, and what to tell the artist if not."""

    def __init__(self, ok: bool, code: str, message: str = "", root: str = ""):
        self.ok = ok
        #: "ok", "missing", "tm4" (a Tik Manager 4 project), "not_project".
        self.code = code
        self.message = message
        self.root = root

    def __repr__(self) -> str:
        return "ProjectCheck(%r, %r)" % (self.ok, self.code)


def check_project_folder(folder: Optional[str]) -> ProjectCheck:
    """A folder holding ``.tik`` (or a folder inside one) is a project."""
    if not folder:
        return ProjectCheck(False, "missing", "No folder selected.")
    path = _norm(folder)
    if not os.path.isdir(path):
        return ProjectCheck(False, "missing", "%s does not exist." % path)
    current = path
    while True:
        if os.path.isdir(os.path.join(current, METADATA_DIR)):
            return ProjectCheck(True, "ok", root=current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    if os.path.isfile(os.path.join(path, "tikDatabase", "project_structure.json")):
        return ProjectCheck(
            False,
            "tm4",
            "%s is a Tik Manager 4 project.\n\nImport it once with the hub's "
            "Import TM4 Project; it then opens here." % path,
            root=path,
        )
    return ProjectCheck(
        False,
        "not_project",
        "%s is not a Tik Manager project.\n\nUse File > Create New Project to make one." % path,
        root=path,
    )
