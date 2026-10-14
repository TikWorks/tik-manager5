"""``plugins.*`` sidecar methods: which validators, extractors and ingestors a DCC loads.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. The plugins are loaded the way a publish in that DCC loads them
(``tik_manager5.plugins.folders``): entry points, then the studio, project and user plugin
folders. Loading runs plugin code, so this is the sidecar's Python, not the DCC's: a plugin
that imports the DCC's own module fails here and is listed with its traceback.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.plugins import PluginRegistry, default_plugin_folders, load_plugins
from tik_manager5.sidecar.api import Param, SidecarApi, method
from tik_manager5.sidecar.settings import OPTIONAL_HANDLE


@method(
    "plugins.list",
    "The plugin folders (studio, project, user, TIK_PLUGIN_PATH) and the plugins a publish "
    "in dcc loads from them, in load order, with each one's scope; plugins that did not "
    "load are listed under errors with their traceback, never left out.",
    (
        OPTIONAL_HANDLE,
        Param("dcc", "string", description="The DCC: maya, houdini, nuke, blender..."),
        Param("entry_points", "boolean", required=False, default=True),
    ),
    result="{folders: PluginFolder[], plugins: PluginInfo[], errors: PluginLoadError[]}",
)
def _plugins_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    root = api.project(p["handle"]).engine.project_root if p.get("handle") else None
    folders = default_plugin_folders(root)
    registry = PluginRegistry()
    load_plugins(registry, p["dcc"], folders=folders, entry_points=p["entry_points"])
    return {
        "folders": [f.to_dict() for f in folders],
        "plugins": [
            {**info.to_dict(), "label": info.label} for info in registry.plugins(dcc=p["dcc"])
        ],
        "errors": [
            {
                "origin": e.origin,
                "source": e.source,
                "message": e.message,
                "traceback": e.traceback,
            }
            for e in registry.errors
        ],
    }
