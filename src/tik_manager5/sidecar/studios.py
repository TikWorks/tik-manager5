"""``studio.*`` sidecar methods: the studio's identity, made on purpose (decision 0013).

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. See ``tik_manager5.engine.settings.Studio`` and docs/schema.md, People, access
and studios.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tik_manager5.engine.settings import Studio, UserSettings, studio_folder
from tik_manager5.sidecar.api import Param, SidecarApi, method
from tik_manager5.sidecar.errors import InvalidParams

FOLDER = Param(
    "folder",
    "string",
    required=False,
    nullable=True,
    description="A studio folder; null: the studio of the open project (handle), else the "
    "user's studio folder.",
)
OPTIONAL_HANDLE = Param(
    "handle", "string", required=False, nullable=True, description="An open project's handle."
)


def studio_for(api: SidecarApi, p: dict[str, Any]) -> Studio | None:
    """The studio a call names: ``folder``, else the open project's, else the user's."""
    if p.get("folder"):
        return Studio(p["folder"], api.principal, host=api.host, max_age=0)
    if p.get("handle"):
        return api.project(p["handle"]).engine.studio()
    folder = studio_folder()
    return None if folder is None else Studio(folder, api.principal, host=api.host, max_age=0)


@method(
    "studio.show",
    "The studio that applies (the given folder, the open project's, or the user's studio "
    "folder): its uid, name and state, as the hub's studio chip shows them. Reads only.",
    (FOLDER, OPTIONAL_HANDLE),
    result="StudioStatus | null",
)
def _studio_show(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    studio = studio_for(api, p)
    return None if studio is None else studio.status()


@method(
    "studio.init",
    "Make a folder a studio on purpose (Create studio here): a studio record with a new "
    "random uid and the name. On an existing studio only a missing uid is added. With "
    "use_as_default the user's studio folder becomes it when they have none.",
    (
        Param("folder", "string", description="The studio folder; it must exist."),
        Param("name", "string", description="The studio's name, such as Studio X."),
        Param(
            "use_as_default",
            "boolean",
            required=False,
            default=True,
            description="Make it the user's studio folder when none is set.",
        ),
    ),
    result="StudioStatus",
)
def _studio_init(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    if not str(p["name"]).strip():
        raise InvalidParams("give the studio a name")
    folder = Path(p["folder"])
    studio = Studio.init(folder, p["name"], api.principal, host=api.host)
    if p["use_as_default"]:
        user = UserSettings.load()
        if not str(user.get("general", "studio_folder", "") or "").strip():
            user.set("general", "studio_folder", str(folder))
    return studio.status()


@method(
    "studio.rename",
    "Rename the studio (a label annotation; its uid never changes).",
    (FOLDER, OPTIONAL_HANDLE, Param("name", "string", description="The new name.")),
    result="StudioStatus",
)
def _studio_rename(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    studio = studio_for(api, p)
    if studio is None:
        raise InvalidParams("there is no studio folder: pick one or give folder")
    studio.rename(p["name"])
    return studio.status()
