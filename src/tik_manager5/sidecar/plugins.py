"""``plugins.*`` sidecar methods: which validators, extractors and ingestors a DCC loads.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. The plugins are loaded the way a publish in that DCC loads them
(``tik_manager5.plugins.folders``): entry points, then the studio, project and user plugin
folders. Loading runs plugin code, so this is the sidecar's Python, not the DCC's: a plugin
that imports the DCC's own module fails here and is listed with its traceback.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from tik_manager5.plugins import (
    PluginFolder,
    PluginRegistry,
    Setting,
    default_plugin_folders,
    load_plugins,
)
from tik_manager5.plugins.overview import builtin_dccs, builtin_plugin_folder
from tik_manager5.sidecar.api import Param, SidecarApi, method
from tik_manager5.sidecar.settings import OPTIONAL_HANDLE

#: The DCCs ``plugins.catalog`` lists first when not told; every other DCC Tik Manager
#: ships plugins for (ZBrush, Cinema 4D...) follows.
CATALOG_DCCS = ("maya", "3dsmax", "houdini", "blender", "nuke")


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
    result="{folders: PluginFolder[], plugins: PluginInfo[], errors: PluginLoadError[], "
    "blocked: PluginBlocked[]}",
)
def _plugins_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    root = api.project(p["handle"]).engine.project_root if p.get("handle") else None
    folders = default_plugin_folders(root)
    registry = PluginRegistry()
    load_plugins(registry, p["dcc"], folders=folders, entry_points=p["entry_points"])
    return {
        "blocked": [b.to_dict() for b in registry.blocked],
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


def builtin_folder() -> PluginFolder | None:
    """The plugins Tik Manager ships (``tik_bridge/plugins``), for listing them outside
    the DCC: their files import the DCC's module only when they run."""
    return builtin_plugin_folder()


def describe(cls: type) -> str:
    """A plugin's description: its class docstring, else its module's, first paragraph."""
    import sys

    doc = cls.__dict__.get("__doc__") or getattr(sys.modules.get(cls.__module__), "__doc__", "")
    text = inspect.cleandoc(doc or "")
    return " ".join(text.split("\n\n", 1)[0].split()) if text else ""


def schema_dict(schema: Mapping[str, Any]) -> dict[str, Any]:
    """A plugin's ``settings_schema()`` as JSON: each setting's default, type, label,
    choices and help; a group is ``{"group": {...}}``."""
    out: dict[str, Any] = {}
    for key, item in schema.items():
        if isinstance(item, Setting):
            out[key] = {
                "default": item.default,
                "type": item.type or _type_of(item.default),
                "label": item.label or key.replace("_", " ").capitalize(),
                "choices": list(item.choices),
                "help": item.help,
                # The metadata key it follows when the record's metadata sets it (TM5-169).
                "from_metadata": item.from_metadata,
                # min, max, decimals, placeholder, required, visible_if (TM5-165).
                **item.rules.to_dict(),
            }
        elif isinstance(item, Mapping):
            out[key] = {"group": schema_dict(item)}
        else:
            out[key] = {
                "default": item,
                "type": _type_of(item),
                "label": key.replace("_", " ").capitalize(),
                "choices": [],
                "help": "",
            }
    return out


def _type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, (list, tuple)):
        return "list"
    return "str"


@method(
    "plugins.catalog",
    "Every validator and extractor a category can list, across DCCs: Tik Manager's own and "
    "the studio, project and user folders', each with its label, description, the DCCs "
    "that have it, its settings and the element roles it requires and produces, for the "
    "category editor. With actions, the hooks a workflow can run too.",
    (
        OPTIONAL_HANDLE,
        Param("dccs", "array", required=False, nullable=True),
        Param("entry_points", "boolean", required=False, default=True),
        Param(
            "actions",
            "boolean",
            required=False,
            default=False,
            description="Also list the hook plugins, as kind action, after the others.",
        ),
    ),
    result="{dccs: string[], plugins: CatalogPlugin[], errors: PluginLoadError[]}",
)
def _plugins_catalog(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return catalog_plugins(
        api,
        p.get("handle"),
        dccs=p.get("dccs"),
        entry_points=p["entry_points"],
        actions=p.get("actions", False),
    )


def dcc_names(dccs: Iterable[str] | None = None) -> list[str]:
    """``dccs`` in lower case; without any, every DCC Tik Manager ships plugins for."""
    return [str(d).lower() for d in (dccs or builtin_dccs(CATALOG_DCCS))]


def dcc_registries(
    api: SidecarApi,
    handle: str | None,
    *,
    dccs: Iterable[str] | None = None,
    entry_points: bool = True,
) -> Iterator[tuple[str, PluginRegistry]]:
    """``(dcc, its plugins)`` for each of ``dccs`` (see :func:`dcc_names`), with Tik Manager's own
    plugins and the studio, project and user folders'."""
    root = api.project(handle).engine.project_root if handle else None
    builtin = builtin_folder()
    folders = ([builtin] if builtin else []) + default_plugin_folders(root)
    for dcc in dcc_names(dccs):
        registry = PluginRegistry()
        load_plugins(registry, dcc, folders=folders, entry_points=entry_points)
        yield dcc, registry


def catalog_plugins(
    api: SidecarApi,
    handle: str | None,
    *,
    dccs: Iterable[str] | None = None,
    entry_points: bool = True,
    actions: bool = False,
) -> dict[str, Any]:
    """What ``plugins.catalog`` returns, for the other sidecar modules."""
    from tik_manager5.workflows.bind import (
        _plugin_target,
        hook_stage,
        plugin_produces,
        runs_in_every_publish,
        step_kind,
    )

    kinds = ("validator", "extractor", "hook") if actions else ("validator", "extractor")
    listed: list[str] = []
    found: dict[tuple[str, str], dict[str, Any]] = {}
    errors: dict[str, dict[str, Any]] = {}
    for dcc, registry in dcc_registries(api, handle, dccs=dccs, entry_points=entry_points):
        listed.append(dcc)
        for info in registry.plugins(dcc=dcc):
            if info.kind not in kinds:
                continue
            entry = found.get((info.kind, info.name))
            if entry is None:
                plugin = info.plugin
                entry = found[(info.kind, info.name)] = {
                    "kind": step_kind(info.kind),  # a hook is an action step
                    "name": info.name,
                    "label": info.label,
                    "description": describe(plugin),
                    "scope": info.scope,
                    "ignorable": bool(getattr(plugin, "ignorable", True)),
                    "optional": bool(getattr(plugin, "optional", False)),
                    "extensions": list(getattr(plugin, "extensions", ()) or ()),
                    "settings": schema_dict(plugin().settings_schema()),
                    "dccs": [],
                    "dcc_extensions": {},
                    "target": _plugin_target(info),
                    "enabled_by_default": bool(getattr(plugin, "enabled_by_default", True)),
                    "requires": [str(r) for r in getattr(plugin, "requires", ()) or ()],
                    "produces": list(plugin_produces(info)),
                }
                if info.kind == "hook":
                    entry["stage"] = hook_stage(info)
                    entry["automatic"] = runs_in_every_publish(info)
            if dcc not in entry["dccs"]:
                entry["dccs"].append(dcc)
                # Same name, other files: Houdini's source writes .hip, Maya's .mb.
                entry["dcc_extensions"][dcc] = list(getattr(info.plugin, "extensions", ()) or ())
        for e in registry.errors:
            errors.setdefault(
                e.source,
                {
                    "origin": e.origin,
                    "source": e.source,
                    "message": e.message,
                    "traceback": e.traceback,
                },
            )
    plugins = sorted(
        found.values(), key=lambda e: (e["kind"] == "action", e["kind"], e["label"].lower())
    )
    return {"dccs": listed, "plugins": plugins, "errors": list(errors.values())}


@method(
    "plugins.overview",
    "Every validator, extractor, ingestor and hook once per scope (builtin, package, "
    "studio, project, user) with its version, the DCCs it runs in, its file and sha256 and "
    "what replaces it; plugins that did not load under errors with their scope and "
    "traceback (TM5-110: the hub's Plugins view, tik plugins list).",
    (
        OPTIONAL_HANDLE,
        Param("dccs", "array", required=False, nullable=True),
        Param("entry_points", "boolean", required=False, default=True),
    ),
    result="{dccs: string[], folders: PluginFolder[], plugins: OverviewPlugin[], "
    "errors: OverviewError[]}",
)
def _plugins_overview(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.plugins.overview import plugin_overview

    root = api.project(p["handle"]).engine.project_root if p.get("handle") else None
    return plugin_overview(root, p.get("dccs") or None, entry_points=p["entry_points"])


@method(
    "plugins.new",
    "Write a new plugin from its commented template into a plugin folder: the user's, the "
    "open project's or the studio's (TM5-110, tik plugins new). Never replaces a file.",
    (
        OPTIONAL_HANDLE,
        Param("kind", "string", enum=("validator", "extractor", "ingestor", "hook")),
        Param("name", "string"),
        Param("dcc", "string", required=False, default="*"),
        Param(
            "scope", "string", required=False, default="user", enum=("user", "project", "studio")
        ),
        Param("label", "string", required=False, default=""),
    ),
    result="{path: string, name: string, kind: string, scope: string}",
)
def _plugins_new(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.plugins.templates import TemplateError, new_plugin
    from tik_manager5.sidecar.errors import InvalidParams

    root = api.project(p["handle"]).engine.project_root if p.get("handle") else None
    try:
        path = new_plugin(
            p["kind"], p["name"], p["dcc"], scope=p["scope"], project_root=root, label=p["label"]
        )
    except TemplateError as exc:
        raise InvalidParams(str(exc)) from None
    return {"path": str(path), "name": p["name"], "kind": p["kind"], "scope": p["scope"]}
