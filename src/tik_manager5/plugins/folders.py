"""Plugin folders: the studio's, the project's and the user's, loaded in that order.

A publish runs the validators, extractors and ingestors found in (decision 0012):

0. **builtin**: the plugins Tik Manager ships for each DCC (``tik_bridge/plugins``; the
   bridge adds them inside the DCC), so a studio can override any of them by name.
1. **studio**: ``<studio folder>/plugins``. The studio folder is TM4's commons folder, so
   TM4's studio plugins load from there unchanged.
2. **project**: ``<project>/.tik/plugins``, for one show's own checks.
3. **user**: ``plugins`` next to the user's settings file, then every folder in
   ``TIK_PLUGIN_PATH`` (the hub sets it from its plugin folders when it starts a DCC;
   launchers and farms set it too).

A later scope overrides an earlier one plugin by plugin (same kind, DCC and name), so a
project can replace one studio validator without copying the rest.

Inside a folder::

    plugins/
        naming.py                  TM5 plugins for any DCC (each declares its ``dcc``)
        maya/
            frame_range.py         TM5 plugins for Maya
            extension/tools.py     TM5 extensions for Maya (the hub's Tools menu, TM5-154)
            validation/fps.py      TM4 plugins, as TM4's commons folder lays them out:
            extract/alembic.py       <dcc>/validation, <dcc>/extract, <dcc>/ingest
            ingest/alembic.py

Studio and project folders load only the files whose sha256 the studio approved
(TM5-125, ``plugin_approval`` studio settings, ``tik studio approve-plugins``) whenever the
studio is not in access mode open, so an artist cannot plant a plugin that runs on everyone's
machine. The user's own folders are theirs and load as they are.

Files whose name starts with ``_`` are skipped. A missing folder is not an error; a plugin
that fails to import is kept in ``PluginRegistry.errors`` with its traceback. TM4's own
extensions (``<dcc>/extension``, built on TM4's Qt ``ExtensionCore``) cannot run without Qt
in the DCC: they are listed in ``PluginRegistry.skipped``, to be ported as ``Extension``.

Python 3.9 syntax: the bridge imports this inside DCCs.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Union

from tik_manager5.plugins.registry import PluginInfo, PluginRegistry

__all__ = [
    "PLUGIN_PATH_ENV",
    "EXTENSION_FOLDER",
    "TM4_FOLDERS",
    "PluginFolder",
    "approved_plugins",
    "default_plugin_folders",
    "load_plugin_folders",
    "load_plugins",
    "plugin_files",
    "plugin_folders",
]

#: Extra plugin folders (``os.pathsep`` separated), loaded after the user's own folder.
PLUGIN_PATH_ENV = "TIK_PLUGIN_PATH"
#: TM4's plugin folders inside ``<dcc>/`` (TM4's own DCC folders say ``validate``).
TM4_FOLDERS = ("validation", "validate", "extract", "ingest")
#: TM5 extensions inside ``<dcc>/`` (TM4 kept its extensions there too).
EXTENSION_FOLDER = "extension"

_PathLike = Union[str, "os.PathLike[str]"]


@dataclass(frozen=True)
class PluginFolder:
    scope: str
    path: Path
    #: The sha256 of every file the studio approved; None: no approval needed here.
    approved: frozenset[str] | None = None

    def to_dict(self) -> dict:
        return {
            "scope": self.scope,
            "path": str(self.path),
            "exists": self.path.is_dir(),
            "needs_approval": self.approved is not None,
        }


def plugin_folders(
    project_root: _PathLike | None = None,
    studio: _PathLike | None = None,
    user: _PathLike | None = None,
    extra: Iterable[_PathLike] | None = None,
) -> list[PluginFolder]:
    """The plugin folders in load order. ``studio`` is the studio folder, ``user`` the
    folder of the user's settings; ``extra`` defaults to ``TIK_PLUGIN_PATH``."""
    folders = []
    if studio:
        folders.append(PluginFolder("studio", Path(studio) / "plugins"))
    if project_root:
        folders.append(PluginFolder("project", Path(project_root) / ".tik" / "plugins"))
    if user:
        folders.append(PluginFolder("user", Path(user) / "plugins"))
    if extra is None:
        extra = [p for p in os.environ.get(PLUGIN_PATH_ENV, "").split(os.pathsep) if p.strip()]
    seen = {os.path.normcase(os.path.abspath(str(f.path))) for f in folders}
    for path in extra:
        key = os.path.normcase(os.path.abspath(str(path)))
        if key not in seen:
            seen.add(key)
            folders.append(PluginFolder("user", Path(path)))
    return folders


def default_plugin_folders(project_root: _PathLike | None = None) -> list[PluginFolder]:
    """:func:`plugin_folders` for this machine: the user's studio folder (else
    ``TIK_STUDIO``), the folder of the user's settings and ``TIK_PLUGIN_PATH``."""
    from tik_manager5.engine.settings import UserSettings, studio_folder, user_settings_path

    user_file = user_settings_path()
    studio = studio_folder(UserSettings.load(user_file))
    folders = plugin_folders(project_root, studio=studio, user=user_file.parent)
    approved = approved_plugins(studio) if studio else None
    if approved is None:
        return folders
    return [
        PluginFolder(f.scope, f.path, approved) if f.scope in ("studio", "project") else f
        for f in folders
    ]


def approved_plugins(studio: _PathLike) -> frozenset[str] | None:
    """The sha256 of every plugin file the studio approved, or None when the studio does
    not ask for approval (no studio there, or access mode open)."""
    from tik_manager5.engine.identity import login_principal
    from tik_manager5.engine.settings import Studio

    reader = Studio(studio, login_principal(), max_age=0)
    try:
        if reader.record() is None or reader.mode() == "open":
            return None
        return frozenset(reader.values("plugin_approval"))
    except Exception:  # noqa: BLE001 - a studio that cannot be read approves nothing
        return frozenset()


def plugin_files(folders: Iterable[PluginFolder]) -> list[tuple[PluginFolder, Path]]:
    """Every plugin file a load could import from ``folders`` (any DCC), without importing
    anything: what ``tik studio approve-plugins`` lists."""
    out = []
    for folder in folders:
        if not folder.path.is_dir():
            continue
        for path in sorted(folder.path.rglob("*.py")):
            if not path.name.startswith("_") and "__pycache__" not in path.parts:
                out.append((folder, path))
    return out


def _child(folder: Path, name: str) -> Path | None:
    """``folder/name``, matching the name's case loosely (``Maya`` or ``maya``)."""
    exact = folder / name
    if exact.is_dir():
        return exact
    try:
        for entry in folder.iterdir():
            if entry.is_dir() and entry.name.lower() == name.lower():
                return entry
    except OSError:
        pass
    return None


def load_plugin_folders(
    registry: PluginRegistry,
    folders: Iterable[PluginFolder],
    dcc: str | None,
    *,
    root_cache: dict | None = None,
) -> list[PluginInfo]:
    """Load ``folders`` in order into ``registry``: each folder's own files, then its
    ``<dcc>`` folder's, then TM4's ``<dcc>/validation|extract|ingest`` (adapted).

    ``root_cache`` (an empty dict, then the same one for the same ``folders`` in every
    DCC) loads each folder's own files once for all DCCs: only the ``<dcc>`` folders differ
    between them. Nothing is kept past the dict, so a later load reads the files afresh."""
    loaded: list[PluginInfo] = []
    for index, folder in enumerate(folders):
        if not folder.path.is_dir():
            continue
        gate = folder.approved
        if root_cache is None:
            loaded.extend(registry.load_directory(folder.path, scope=folder.scope, approved=gate))
        else:
            if index not in root_cache:
                scratch = PluginRegistry()
                found = scratch.load_directory(folder.path, scope=folder.scope, approved=gate)
                root_cache[index] = (scratch, found)
            loaded.extend(registry._replay(*root_cache[index]))
        sub = _child(folder.path, dcc) if dcc else None
        if sub is None:
            continue
        loaded.extend(registry.load_directory(sub, scope=folder.scope, approved=gate))
        for name in TM4_FOLDERS:
            tm4 = _child(sub, name)
            if tm4 is not None:
                loaded.extend(
                    registry.load_directory(tm4, tm4_dcc=dcc, scope=folder.scope, approved=gate)
                )
        extensions = _child(sub, EXTENSION_FOLDER)
        if extensions is not None:
            loaded.extend(_load_extensions(registry, extensions, folder.scope, gate))
    return loaded


def _load_extensions(
    registry: PluginRegistry, folder: Path, scope: str, approved=None
) -> list[PluginInfo]:
    """TM5 extensions in ``folder``; a TM4 extension (Qt inside the DCC) is skipped."""
    from tik_manager5.plugins.registry import PluginLoadError

    loaded: list[PluginInfo] = []
    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if "tik_manager4" in text and "ExtensionCore" in text:
            registry.skipped.append(
                PluginLoadError(
                    "file",
                    str(path),
                    "a Tik Manager 4 extension (it builds Qt menus inside the DCC): port it "
                    "as a tik_manager5.plugins.Extension",
                )
            )
            continue
        source = None
        if approved is not None:
            source = registry._approved_source(path, scope, approved)
            if source is None:
                continue  # TM5-125: an unapproved studio or project extension never runs
        loaded.extend(registry.load_file(path, scope=scope, source=source))
    return loaded


def load_plugins(
    registry: PluginRegistry,
    dcc: str | None,
    project_root: _PathLike | None = None,
    folders: Iterable[PluginFolder] | None = None,
    entry_points: bool = True,
    *,
    root_cache: dict | None = None,
) -> list[PluginInfo]:
    """Everything a publish in ``dcc`` runs: installed packages' entry points, then the
    plugin folders (:func:`default_plugin_folders` when ``folders`` is None).
    ``root_cache``: see :func:`load_plugin_folders`."""
    loaded: list[PluginInfo] = []
    if entry_points:
        loaded.extend(registry.load_entry_points())
    if folders is None:
        folders = default_plugin_folders(project_root)
    loaded.extend(load_plugin_folders(registry, folders, dcc, root_cache=root_cache))
    return loaded
