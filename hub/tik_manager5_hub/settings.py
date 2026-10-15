"""Per-user hub settings, one small JSON file.

``%APPDATA%\\Tik\\hub.json`` on Windows, ``~/Library/Application Support/Tik/hub.json`` on
macOS, ``$XDG_CONFIG_HOME/tik/hub.json`` (default ``~/.config/tik/hub.json``) elsewhere.
The same file the earlier hub wrote, so recent projects and DCC paths carry over::

    {
      "dcc_executables": {"maya": "D:/Program Files/Maya2027/bin/maya.exe"},
      "recent_projects": ["D:/jobs/demo"],
      "theme": "system"
    }
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["HubSettings", "MAX_RECENT", "default_path"]

MAX_RECENT = 10
THEMES = ("system", "dark", "light")


def default_path() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tik" / "hub.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Tik" / "hub.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".config"
    return base / "tik" / "hub.json"


@dataclass
class HubSettings:
    dcc_executables: dict[str, str] = field(default_factory=dict)
    recent_projects: list[str] = field(default_factory=list)
    plugin_dirs: list[str] = field(default_factory=list)
    theme: str = "system"
    #: Set Project: the folder it lists projects from, and the user's bookmarked projects.
    projects_root: str = ""
    bookmarks: list[str] = field(default_factory=list)
    #: Per project root: what was selected when the hub last showed it
    #: (``{"node_id", "work_id", "version_id", "tab"}``), restored when it opens again.
    last_selection: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The ingestor last used per element role (``{"alembic": "alembic"}``): "Ingest with"
    #: starts there next time.
    ingestors: dict[str, str] = field(default_factory=dict)
    #: Keys this hub does not know (the earlier hub's python / engine_path): kept on save.
    extra: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> HubSettings:
        """The settings at ``path``; a missing or unreadable file gives defaults."""
        target = Path(path) if path is not None else default_path()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        known = {
            "dcc_executables",
            "recent_projects",
            "plugin_dirs",
            "theme",
            "projects_root",
            "bookmarks",
            "last_selection",
            "ingestors",
        }
        dccs = data.get("dcc_executables")
        recent = data.get("recent_projects")
        plugins = data.get("plugin_dirs")
        theme = data.get("theme")
        bookmarks = data.get("bookmarks")
        selection = data.get("last_selection")
        ingestors = data.get("ingestors")
        return cls(
            dcc_executables={
                str(k).lower(): str(v) for k, v in (dccs or {}).items() if isinstance(v, str)
            }
            if isinstance(dccs, dict)
            else {},
            recent_projects=[str(p) for p in recent if isinstance(p, str)][:MAX_RECENT]
            if isinstance(recent, list)
            else [],
            plugin_dirs=[str(p) for p in plugins if isinstance(p, str)]
            if isinstance(plugins, list)
            else [],
            theme=theme if theme in THEMES else "system",
            projects_root=str(data.get("projects_root") or ""),
            bookmarks=[str(p) for p in bookmarks if isinstance(p, str)]
            if isinstance(bookmarks, list)
            else [],
            last_selection={str(k): dict(v) for k, v in selection.items() if isinstance(v, dict)}
            if isinstance(selection, dict)
            else {},
            ingestors={str(k): str(v) for k, v in ingestors.items() if isinstance(v, str)}
            if isinstance(ingestors, dict)
            else {},
            extra={k: v for k, v in data.items() if k not in known},
            path=target,
        )

    def save(self) -> None:
        """Write the file (temp file, then rename). Never raises: settings are a convenience."""
        target = self.path or default_path()
        data = {
            **self.extra,
            "dcc_executables": self.dcc_executables,
            "recent_projects": self.recent_projects[:MAX_RECENT],
            "plugin_dirs": self.plugin_dirs,
            "theme": self.theme,
            "projects_root": self.projects_root,
            "bookmarks": self.bookmarks,
            "last_selection": self.last_selection,
            "ingestors": self.ingestors,
        }
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            pass

    def remember_project(self, root: str) -> None:
        """Put ``root`` first in the recent list."""
        norm = os.path.normcase(os.path.normpath(root))
        kept = [p for p in self.recent_projects if os.path.normcase(os.path.normpath(p)) != norm]
        self.recent_projects = [root, *kept][:MAX_RECENT]

    def forget_project(self, root: str) -> None:
        norm = os.path.normcase(os.path.normpath(root))
        self.recent_projects = [
            p for p in self.recent_projects if os.path.normcase(os.path.normpath(p)) != norm
        ]

    def add_bookmark(self, root: str) -> bool:
        """Bookmark ``root`` (last in the list); False when it already is."""
        norm = os.path.normcase(os.path.normpath(root))
        if any(os.path.normcase(os.path.normpath(p)) == norm for p in self.bookmarks):
            return False
        self.bookmarks.append(os.path.normpath(root))
        return True

    def remove_bookmark(self, root: str) -> None:
        norm = os.path.normcase(os.path.normpath(root))
        self.bookmarks = [
            p for p in self.bookmarks if os.path.normcase(os.path.normpath(p)) != norm
        ]

    def selection_for(self, root: str) -> dict[str, Any]:
        return dict(self.last_selection.get(os.path.normcase(os.path.normpath(root))) or {})

    def remember_selection(self, root: str, selection: dict[str, Any]) -> None:
        key = os.path.normcase(os.path.normpath(root))
        self.last_selection.pop(key, None)
        self.last_selection[key] = dict(selection)
        while len(self.last_selection) > 3 * MAX_RECENT:  # oldest first
            self.last_selection.pop(next(iter(self.last_selection)))
