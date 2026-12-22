"""``settings.*`` sidecar methods: read and change settings at user, project and studio scope.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. Every method works with no project open (``handle`` null): then the project
scope is left out. See ``tik_manager5.engine.settings`` and decision 0011.
"""

from __future__ import annotations

import os
import threading
from typing import Any

from tik_manager5.core import settings as st
from tik_manager5.engine.settings import Studio, UserSettings, resolve, studio_folder
from tik_manager5.sidecar.api import Param, SidecarApi, method
from tik_manager5.sidecar.errors import InvalidParams

OPTIONAL_HANDLE = Param(
    "handle",
    "string",
    required=False,
    nullable=True,
    description="A handle returned by project.open; null reads and writes without a project.",
)
SCOPE = Param("scope", "string", enum=st.SCOPES, description="user, project or studio.")
SECTION = Param("section", "string", description="A section name (settings.get lists them).")
KEY = Param("key", "string", description="A key of the section, or a definition's name.")

_STUDIOS: dict[tuple[int, str], Studio] = {}
_STUDIOS_LOCK = threading.Lock()


def _studio(api: SidecarApi, p: dict[str, Any]) -> Studio | None:
    """The studio of the open project, else the one the user's settings name."""
    if p.get("handle"):
        return api.project(p["handle"]).engine.studio()
    folder = studio_folder()
    if folder is None:
        return None
    principal = api.principal
    if not api.trusted:
        # Studio settings are written as the person this login is there.
        from tik_manager5.engine.identity import resolve

        reader = Studio(folder, api.principal, host=api.host)
        if reader.record() is not None:
            principal = resolve(reader, mode=reader.mode(), host=api.host).principal
    key = (id(api), str(folder), principal.id)
    with _STUDIOS_LOCK:
        found = _STUDIOS.get(key)
        if found is None:
            found = _STUDIOS[key] = Studio(folder, principal, host=api.host)
        return found


def _resolved(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    engine = api.project(p["handle"]).engine if p.get("handle") else None
    studio = _studio(api, p)
    out = resolve(user=UserSettings.load(), project=engine, studio=studio).to_dict()
    out["can_write"], out["managed_by"] = _who_writes(engine, studio)
    return out


def _who_writes(engine, studio) -> tuple[dict[str, bool], dict[str, list[str]]]:
    """Which scopes this person may change, and who may change the others ('Managed by
    Arda'): the hub shows those pages read-only (decision 0013)."""
    from tik_manager5.engine.grants import Rights

    can = {"user": True, "project": False, "studio": False}
    managed: dict[str, list[str]] = {"project": [], "studio": []}
    if engine is not None:
        project_id = engine.ctx.project_id()
        if project_id is not None and not engine.read_only_reason():
            can["project"] = engine.ctx.policy.allows(
                engine.principal, "manage_settings", project_id
            )
        if not can["project"]:
            try:
                managed["project"] = engine.ctx.policy.rights().holders(
                    "manage_settings", project_id
                )
            except AttributeError:  # a caller-chosen policy (tests, services)
                managed["project"] = []
    if studio is not None and studio.record() is not None:
        can["studio"] = studio.can("manage_settings")
        if not can["studio"]:
            managed["studio"] = Rights(studio).holders("manage_settings")
    return can, managed


@method(
    "settings.get",
    "Every setting as this person sees it (in the open project, when a handle is given): "
    "the sections the hub's Settings window shows, and per key its value, where it comes "
    "from (user, project, studio or default) and what each scope sets.",
    (OPTIONAL_HANDLE,),
    result="ResolvedSettings",
)
def _settings_get(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    if p.get("handle"):
        project = api.project(p["handle"])
        with project.lock:
            return _resolved(api, p)
    return _resolved(api, p)


@method(
    "settings.set",
    "Set one setting at a scope: the user's file, or one setting.<section>.<key> "
    "annotation on the project or studio record (needs configure). A null value unsets it "
    "there, so it inherits again. Returns every setting, resolved again.",
    (
        OPTIONAL_HANDLE,
        SCOPE,
        SECTION,
        KEY,
        Param("value", "any", nullable=True, description="The value; null unsets it."),
    ),
    result="ResolvedSettings",
)
def _settings_set(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    _apply_one(api, p, p["scope"], p["section"], p["key"], p["value"])
    return _settings_get(api, p)


@method(
    "settings.apply",
    "Several settings.set changes in order (the Settings window's Apply), then every "
    "setting resolved again. A change that fails stops the rest; the ones before it stay.",
    (
        OPTIONAL_HANDLE,
        Param(
            "changes",
            "array",
            description="{scope, section, key, value} objects; a null value unsets.",
        ),
    ),
    result="ResolvedSettings",
)
def _settings_apply(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    changes = p["changes"]
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"scope", "section", "key", "value"}:
            raise InvalidParams("each change is {scope, section, key, value}")
        if change["scope"] not in st.SCOPES:
            raise InvalidParams(f"scope must be one of {', '.join(st.SCOPES)}")
        if not isinstance(change["section"], str) or not isinstance(change["key"], str):
            raise InvalidParams("section and key are strings")
    for change in changes:
        _apply_one(api, p, change["scope"], change["section"], change["key"], change["value"])
    return _settings_get(api, p)


def _apply_one(api: SidecarApi, p: dict[str, Any], scope, section, key, value) -> None:
    if value is not None:
        st.check_value(section, key, value, scope)
    else:
        st.section(section)
    if scope == "user" and (section, key) == ("local_cache", "cache_folder") and value:
        # The Local Cache Folder is checked when it is set (decision 0014).
        from tik_manager5.sidecar.local import check_folder

        problems = check_folder(api, p, str(value))["problems"]
        if problems:
            raise InvalidParams(" ".join(problems))
    if scope == "user":
        user = UserSettings.load()
        if value is None:
            user.unset(section, key)
        else:
            user.set(section, key, value)
    elif scope == "project":
        if not p.get("handle"):
            raise InvalidParams("project settings need an open project (handle)")
        project = api.project(p["handle"])
        with project.lock:
            project.engine.set_setting(section, key, value)
    else:
        studio = _studio(api, p)
        if studio is None:
            raise InvalidParams(
                "there is no studio folder: pick one under General (studio_folder) first"
            )
        studio.set(section, key, value)  # StudioNotFound when the folder holds no studio
    if scope != "project":
        # These reach every open project, which would answer from its last read for a while.
        for project in api.projects():
            project.engine.local.forget_settings()


@method(
    "settings.localize_path",
    "A path written under any mount of the projects root (the paths settings: user and "
    "studio, plus the open project's with a handle), as this machine reaches it; the path "
    "unchanged when no alias matches. ``exists`` says whether the result is a folder or "
    "file here.",
    (OPTIONAL_HANDLE, Param("path", "string", description="The path to localize.")),
    result="{path: string, exists: boolean, local_root: string | null}",
)
def _settings_localize_path(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    engine = api.project(p["handle"]).engine if p.get("handle") else None
    resolved = resolve(user=UserSettings.load(), project=engine, studio=_studio(api, p))
    roots = resolved.root_map()
    path = roots.localize(p["path"])
    return {"path": path, "exists": os.path.exists(path), "local_root": roots.local}
