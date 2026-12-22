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

import copy
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["HubSettings", "MAX_RECENT", "THUMBNAIL_SIZES", "default_path"]

MAX_RECENT = 10
THEMES = ("system", "dark", "light")
#: How big the versions list shows its thumbnails (TM5-195): the name saved, its label and
#: the frame's height in pixels. ``auto`` follows the density (Comfortable or Compact). Any
#: bigger than ``large`` leaves the text beside it no room in a window of the usual width.
THUMBNAIL_SIZES: dict[str, tuple[str, int | None]] = {
    "auto": ("Automatic", None),
    "small": ("Small", 40),
    "medium": ("Medium", 64),
    "large": ("Large", 96),
}


def _key(root: str) -> str:
    return os.path.normcase(os.path.normpath(root))


#: The keys whose entries are merged one by one on save (and, for ``ui``, its
#: ``projects``), so that two hubs that each changed one entry keep both.
_PER_ENTRY: dict[str, dict[str, Any]] = {
    "dcc_executables": {},
    "last_selection": {},
    "ingestors": {},
    "project_ids": {},
    "ui": {"projects": {}},
}


def _order(value: Any) -> list[Any]:
    """A dict's key order, which ``==`` ignores: only reordered is changed too."""
    return list(value) if isinstance(value, dict) else []


def _merge(
    base: dict[str, Any], mine: dict[str, Any], disk: dict[str, Any], per_entry: dict[str, Any]
) -> dict[str, Any]:
    """What is on disk, with what this hub changed since ``base`` on top: a key it changed
    is its own, a key it removed goes unless another hub has changed it since (a hub
    drops the oldest entries for size, which must not undo another hub's newer one),
    every other key keeps what is on disk.

    The keys come in this hub's order, then the ones another hub added or changed: the
    per-root dicts evict the oldest first, and a root used again moves to the end."""
    out = dict(disk)
    for key in [*mine, *(k for k in base if k not in mine)]:
        if key not in mine:
            if key in disk and disk[key] == base.get(key):
                out.pop(key)
            continue
        if key in base and mine[key] == base[key] and _order(mine[key]) == _order(base[key]):
            continue
        old = base.get(key)
        if key in per_entry and isinstance(mine[key], dict) and isinstance(disk.get(key), dict):
            out[key] = _merge(
                old if isinstance(old, dict) else {}, mine[key], disk[key], per_entry[key]
            )
        else:
            out[key] = mine[key]
    order = [*(k for k in mine if k in out), *(k for k in out if k not in mine)]
    return {k: out[k] for k in order}


def _merge_recent(
    base: list[str], mine: list[str], disk: list[str], forgotten: set[str]
) -> list[str]:
    """The recent projects: the ones this hub opened since ``base`` first, then the file's
    in its order, less the ones this hub forgot (``forgotten``, by ``_key``: not the ones
    that only fell off the end of its list, which another hub may have opened again)."""
    if mine == base:
        return disk[:MAX_RECENT]
    known = {_key(p) for p in base}
    fresh = [p for p in mine if _key(p) not in known]
    if mine and (not base or _key(mine[0]) != _key(base[0])):
        fresh.insert(0, mine[0])
    out: list[str] = []
    seen: set[str] = set()
    for p in [*fresh, *disk]:
        if isinstance(p, str) and _key(p) not in seen and _key(p) not in forgotten:
            seen.add(_key(p))
            out.append(p)
    return out[:MAX_RECENT]


def _trim(entries: Any) -> None:
    """Drop the oldest entries of a per-root dict beyond what one hub keeps (as many as
    ``layout.MAX_PROJECTS`` for the per-project layouts in ``ui``)."""
    while isinstance(entries, dict) and len(entries) > 3 * MAX_RECENT:
        entries.pop(next(iter(entries)))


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
    #: How big the versions list shows its thumbnails: a ``THUMBNAIL_SIZES`` name.
    thumbnails: str = "auto"
    #: Set Project: the folder it lists projects from, and the user's bookmarked projects.
    projects_root: str = ""
    bookmarks: list[str] = field(default_factory=list)
    #: Whether ``bookmarks`` is the user's own list (TM5-172). False: the user never set
    #: one, so the studio's apply; an emptied list stays the user's (TM4 re-seeded it).
    bookmarks_set: bool = False
    #: The studio's defaults (Settings > Studio > Projects), read live from the studio on
    #: each start and Settings change, never saved here: ``projects_root`` for this OS and
    #: the bookmarked projects (``[{"path", "project_id"}]``).
    studio_projects_root: str = field(default="", compare=False)
    studio_bookmarks: list[dict[str, str]] = field(default_factory=list, compare=False)
    #: Per project root: what was selected when the hub last showed it
    #: (``{"node_id", "work_id", "version_id", "tab"}``), restored when it opens again.
    last_selection: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The ingestor last used per element role (``{"alembic": "alembic"}``): "Ingest with"
    #: starts there next time.
    ingestors: dict[str, str] = field(default_factory=dict)
    #: Per project root: the project's id, so a project found at a new path (moved, or
    #: mounted elsewhere) replaces its old entry instead of sitting beside it.
    project_ids: dict[str, str] = field(default_factory=dict)
    #: Keys this hub does not know (the earlier hub's python / engine_path): kept on save.
    extra: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None
    #: What the file held when this hub last read or wrote it: a save writes only what
    #: changed since, so another hub's changes meanwhile are kept (None: write it all).
    _base: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    #: The recent projects this hub removed since ``_base`` (by ``_key``), which a save
    #: removes from the file too; one only pushed off the end of the list is not one.
    _forgotten: set[str] = field(default_factory=set, repr=False, compare=False)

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
            "thumbnails",
            "projects_root",
            "bookmarks",
            "bookmarks_set",
            "last_selection",
            "ingestors",
            "project_ids",
        }
        dccs = data.get("dcc_executables")
        recent = data.get("recent_projects")
        plugins = data.get("plugin_dirs")
        theme = data.get("theme")
        thumbnails = data.get("thumbnails")
        bookmarks = data.get("bookmarks")
        selection = data.get("last_selection")
        ingestors = data.get("ingestors")
        ids = data.get("project_ids")
        settings = cls(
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
            thumbnails=thumbnails
            if isinstance(thumbnails, str) and thumbnails in THUMBNAIL_SIZES
            else "auto",
            projects_root=str(data.get("projects_root") or ""),
            bookmarks=[str(p) for p in bookmarks if isinstance(p, str)]
            if isinstance(bookmarks, list)
            else [],
            # Files from before TM5-172: a non-empty list was the user's own.
            bookmarks_set=bool(data.get("bookmarks_set", bool(bookmarks))),
            last_selection={str(k): dict(v) for k, v in selection.items() if isinstance(v, dict)}
            if isinstance(selection, dict)
            else {},
            ingestors={str(k): str(v) for k, v in ingestors.items() if isinstance(v, str)}
            if isinstance(ingestors, dict)
            else {},
            project_ids={str(k): str(v) for k, v in ids.items() if isinstance(v, str)}
            if isinstance(ids, dict)
            else {},
            extra={k: v for k, v in data.items() if k not in known},
            path=target,
        )
        settings._base = copy.deepcopy(settings._data())
        return settings

    def _data(self) -> dict[str, Any]:
        return {
            **self.extra,
            "dcc_executables": self.dcc_executables,
            "recent_projects": self.recent_projects[:MAX_RECENT],
            "plugin_dirs": self.plugin_dirs,
            "theme": self.theme,
            "thumbnails": self.thumbnails,
            "projects_root": self.projects_root,
            "bookmarks": self.bookmarks,
            "bookmarks_set": self.bookmarks_set,
            "last_selection": self.last_selection,
            "ingestors": self.ingestors,
            "project_ids": self.project_ids,
        }

    def save(self) -> None:
        """Write the file (temp file, then rename). Never raises: settings are a convenience.

        Several hubs run at once (one per DCC, and the standalone one): the file is read
        again and only what this hub changed since it last read or wrote it is written
        over it, so a hub closing late does not undo what another saved meanwhile."""
        target = self.path or default_path()
        mine = copy.deepcopy(self._data())
        data = mine
        if self._base is not None:
            try:
                disk = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                disk = None
            if not isinstance(disk, dict):
                disk = self._base
            data = _merge(self._base, mine, disk, _PER_ENTRY)
            recent = disk.get("recent_projects")
            data["recent_projects"] = _merge_recent(
                self._base.get("recent_projects") or [],
                mine["recent_projects"],
                recent if isinstance(recent, list) else [],
                self._forgotten,
            )
            data = copy.deepcopy(data)
            _trim(data.get("last_selection"))
            _trim(data.get("project_ids"))
            ui = data.get("ui")
            if isinstance(ui, dict):
                _trim(ui.get("projects"))
        # Each process its own temp file: two hubs saving at once never share one.
        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            for attempt in range(5):
                try:
                    os.replace(tmp, target)
                    break
                except PermissionError:  # Windows: another hub has the file open a moment
                    if attempt == 4:
                        raise
                    time.sleep(0.05)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            return
        self._base = mine
        self._forgotten = set()

    def remember_project(self, root: str, project_id: str | None = None) -> list[str]:
        """Put ``root`` first in the recent list. With ``project_id``, every other root
        known for the same project (where it was before a move) is replaced by ``root``,
        in the recent list and the bookmarks, and its last selection carries over.
        Returns the roots it replaced."""
        norm = _key(root)
        moved: list[str] = []
        if project_id:
            moved = [
                p for p, known in self.project_ids.items() if known == project_id and p != norm
            ]
            for old in moved:
                self.project_ids.pop(old, None)
                if old in self.last_selection and norm not in self.last_selection:
                    self.last_selection[norm] = self.last_selection.pop(old)
            self.project_ids.pop(norm, None)  # to the end: the trim below evicts the oldest
            self.project_ids[norm] = project_id
            if moved and any(_key(p) in moved for p in self.bookmarks):
                self.bookmarks = [p for p in self.bookmarks if _key(p) not in moved]
                self.add_bookmark(root)
        gone = {norm, *moved}
        self._forgotten.discard(norm)
        self._forgotten.update(moved)
        kept = [p for p in self.recent_projects if _key(p) not in gone]
        self.recent_projects = [root, *kept][:MAX_RECENT]
        while len(self.project_ids) > 3 * MAX_RECENT:  # oldest first
            self.project_ids.pop(next(iter(self.project_ids)))
        return moved

    def forget_project(self, root: str) -> None:
        norm = os.path.normcase(os.path.normpath(root))
        self._forgotten.add(norm)
        self.recent_projects = [
            p for p in self.recent_projects if os.path.normcase(os.path.normpath(p)) != norm
        ]

    # -- studio defaults (TM5-172) ------------------------------------------------------

    def effective_projects_root(self) -> str:
        """The user's projects root, else the studio's for this OS, else ""."""
        return self.projects_root or self.studio_projects_root

    def effective_bookmarks(self) -> list[str]:
        """The bookmarks Set Project shows: the user's own list once they set one (even
        emptied), else the studio's, each found by its project id where this hub has
        opened it before, else at its path."""
        if self.bookmarks_set:
            return list(self.bookmarks)
        by_id = {}
        for root, project_id in self.project_ids.items():
            by_id.setdefault(project_id, root)
        # The project_ids keys are normcased (lowercase on Windows): show the root as it
        # was opened, from the recent list, else the studio's own spelling of it.
        spelled = {_key(p): p for p in reversed(self.recent_projects)}
        out: list[str] = []
        seen: set[str] = set()
        for entry in self.studio_bookmarks:
            given = entry.get("path") or ""
            path = by_id.get(entry.get("project_id") or "") or ""
            if path:
                path = spelled.get(path) or (given if _key(given) == path else path)
            path = path or given
            if path and _key(path) not in seen:
                seen.add(_key(path))
                out.append(os.path.normpath(path))
        return out

    def _own_bookmarks(self) -> None:
        """The first change to inherited bookmarks starts from the studio's list."""
        if not self.bookmarks_set:
            self.bookmarks = self.effective_bookmarks()
            self.bookmarks_set = True

    def inherit_bookmarks(self) -> None:
        """Drop the user's list: the studio's bookmarks apply again."""
        self.bookmarks = []
        self.bookmarks_set = False

    def add_bookmark(self, root: str) -> bool:
        """Bookmark ``root`` (last in the list); False when it already is."""
        self._own_bookmarks()
        norm = os.path.normcase(os.path.normpath(root))
        if any(os.path.normcase(os.path.normpath(p)) == norm for p in self.bookmarks):
            return False
        self.bookmarks.append(os.path.normpath(root))
        return True

    def remove_bookmark(self, root: str) -> None:
        self._own_bookmarks()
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
