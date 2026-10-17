"""Every plugin a studio has, for the people who write them (TM5-110).

:func:`plugin_overview` loads the plugins the way a publish in each DCC loads them
(Tik Manager's own, entry points, then the studio, project and user folders) and lists
each validator, extractor, ingestor and hook once: its scope (``builtin``, ``studio``,
``project``, ``user``, ``package`` for an entry point), version, the DCCs it runs in, its
file and sha256, and which plugin of a later scope replaces it. Plugins that failed to
load are listed under ``errors`` with the scope of the folder they are in and their
traceback, never left out.

``tik plugins list`` prints it; the hub's Plugins view shows it (``plugins.overview``).
Loading runs plugin code in this Python: a plugin that imports its DCC's module fails here
and is listed with that error (``dcc_only``), which is expected outside the DCC.

Standard library only.
"""

from __future__ import annotations

import inspect
import os
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from tik_manager5.plugins.api import KINDS
from tik_manager5.plugins.folders import (
    PluginFolder,
    default_plugin_folders,
    load_plugins,
)
from tik_manager5.plugins.registry import PluginRegistry

__all__ = ["OVERVIEW_DCCS", "builtin_plugin_folder", "plugin_overview"]

#: The DCCs looked at when not told: TM5's DCCs with plugins, and plugins for none.
OVERVIEW_DCCS = ("maya", "houdini", "nuke", "blender", "3dsmax", "standalone")

#: DCC modules whose import failing means "runs only inside that DCC".
_DCC_MODULES = ("maya", "pymel", "hou", "nuke", "bpy", "pymxs", "MaxPlus", "substance_painter")


def builtin_plugin_folder() -> PluginFolder | None:
    """The plugins Tik Manager ships (``tik_bridge/plugins``)."""
    from tik_manager5.integrations.install import find_bridge

    try:
        path = Path(find_bridge()) / "tik_bridge" / "plugins"
    except LookupError:
        return None
    return PluginFolder("builtin", path) if path.is_dir() else None


def _description(cls: type) -> str:
    doc = cls.__dict__.get("__doc__") or getattr(sys.modules.get(cls.__module__), "__doc__", "")
    text = inspect.cleandoc(doc or "")
    return " ".join(text.split("\n\n", 1)[0].split()) if text else ""


def _scope_of(source: str, folders: Sequence[PluginFolder]) -> str:
    """The scope of the folder ``source`` (a file path, maybe ``path::Class``) is in."""
    path = os.path.normcase(os.path.abspath(source.split("::", 1)[0]))
    best = ("", -1)
    for folder in folders:
        base = os.path.normcase(os.path.abspath(str(folder.path)))
        if (path == base or path.startswith(base + os.sep)) and len(base) > best[1]:
            best = (folder.scope, len(base))
    return best[0] or ("package" if "=" in source else "")


def _dcc_only(message: str) -> str:
    """The DCC module an import error names, when that is why it failed."""
    for name in _DCC_MODULES:
        if f"No module named '{name}" in message:
            return name
    return ""


def plugin_overview(
    project_root: Path | str | None = None,
    dccs: Iterable[str] | None = None,
    *,
    folders: Sequence[PluginFolder] | None = None,
    entry_points: bool = True,
    builtin: bool = True,
) -> dict[str, Any]:
    """``{dccs, folders, plugins, errors}``: every plugin once per (kind, name, scope),
    in load order, with the DCCs it runs in."""
    dccs = [str(d).lower() for d in (dccs or OVERVIEW_DCCS)]
    if folders is None:
        found = builtin_plugin_folder() if builtin else None
        folders = ([found] if found else []) + default_plugin_folders(project_root)
    folders = list(folders)
    plugins: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    errors: dict[str, dict[str, Any]] = {}
    for dcc in dccs:
        registry = PluginRegistry()
        load_plugins(registry, dcc, folders=folders, entry_points=entry_points)
        winners = {info.key: info for info in registry.plugins()}
        loaded = [info for info in registry.plugins(dcc=dcc)]
        loaded += [old for old, _ in registry.shadowed if old.runs_in(dcc)]
        for info in loaded:
            scope = info.scope or ("package" if info.origin == "entry_point" else "")
            key = (info.kind, info.name, scope, info.source)
            entry = plugins.get(key)
            if entry is None:
                cls = info.plugin
                entry = plugins[key] = {
                    "kind": info.kind,
                    "name": info.name,
                    "label": info.label,
                    "description": _description(cls),
                    "scope": scope,
                    "version": info.version,
                    "api_version": info.api_version,
                    "dcc": info.dcc,
                    "dccs": [],
                    "source": info.source,
                    "origin": info.origin,
                    "sha256": info.sha256,
                    "replaced_by": "",
                }
                if info.kind == "validator":
                    entry["fast"] = bool(getattr(cls, "fast", False))
                    entry["target"] = str(getattr(cls, "target", "scene"))
                    entry["ignorable"] = bool(getattr(cls, "ignorable", True))
                elif info.kind == "extractor":
                    entry["role"] = str(getattr(cls, "role", ""))
                    entry["optional"] = bool(getattr(cls, "optional", False))
                elif info.kind == "ingestor":
                    entry["roles"] = list(getattr(cls, "roles", ()) or ())
                elif info.kind == "hook":
                    entry["records"] = list(getattr(cls, "records", ()) or ())
                    entry["stage"] = str(getattr(cls, "stage", ""))
                elif info.kind == "extension":
                    entry["menu"] = str(getattr(cls, "menu", ""))
            if dcc not in entry["dccs"]:
                entry["dccs"].append(dcc)
            winner = winners.get(info.key)
            if winner is not None and winner.plugin is not info.plugin:
                entry["replaced_by"] = winner.scope or winner.source
        for error in registry.errors:
            if error.message == "plugin directory does not exist":
                continue
            entry = errors.get(error.source)
            if entry is None:
                entry = errors[error.source] = {
                    "source": error.source,
                    "origin": error.origin,
                    "scope": _scope_of(error.source, folders),
                    "message": error.message,
                    "traceback": error.traceback,
                    "dcc_only": _dcc_only(error.message),
                    "dccs": [],
                }
            if dcc not in entry["dccs"]:
                entry["dccs"].append(dcc)
    order = {kind: i for i, kind in enumerate(KINDS)}
    scopes = {s: i for i, s in enumerate(("builtin", "package", "studio", "project", "user"))}
    listed = sorted(
        plugins.values(),
        key=lambda e: (order.get(e["kind"], 9), e["label"].lower(), scopes.get(e["scope"], 9)),
    )
    return {
        "dccs": dccs,
        "folders": [f.to_dict() for f in folders],
        "plugins": listed,
        "errors": sorted(errors.values(), key=lambda e: (e["dcc_only"] != "", e["source"])),
    }
