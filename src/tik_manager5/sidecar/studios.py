"""``studio.*`` sidecar methods: the studio's identity, made on purpose (decision 0013).

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. See ``tik_manager5.engine.settings.Studio`` and schema.md, People, access
and studios.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine.settings import Studio, UserSettings, short_uid, studio_folder
from tik_manager5.engine.studios import (
    KnownStudios,
    forget_studio,
    is_default,
    project_rows,
    take_back,
)
from tik_manager5.sidecar.api import Param, SidecarApi, default_principal, method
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
    if p.get("handle") and not p.get("folder"):
        project = api.project(p["handle"])
        with project.lock:
            choice = project.engine.studio_choice()
        status = choice.studio.status() if choice.studio is not None else None
        if status is None and not choice.binding and choice.why == "none":
            return None
        return {**(status or _no_studio(choice)), "choice": choice.to_dict()}
    studio = studio_for(api, p)
    return None if studio is None else studio.status()


def _no_studio(choice) -> dict[str, Any]:
    binding = choice.binding or {}
    return {
        "folder": "",
        "uid": binding.get("uid"),
        "short_uid": short_uid(binding.get("uid")),
        "name": binding.get("name", ""),
        "exists": False,
        "reachable": False,
        "writable": False,
        "damaged": False,
    }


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
    # Untrusted: the founder is this login now, read fresh from the process token.
    founder = api.principal if api.trusted else default_principal()
    studio = Studio.init(folder, p["name"], founder, host=api.host)
    KnownStudios.load().remember(studio)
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


@method(
    "studio.locate",
    "Locate the studio the open project is bound to (Locate studio): the folder must hold a "
    "studio with the binding's uid. It joins the known studios and the project can be "
    "changed again at once. WrongKind (-32007) for a folder with another studio.",
    (
        Param("handle", "string", description="The open project's handle."),
        Param("folder", "string", description="Where the studio is mounted on this machine."),
    ),
    result="StudioStatus & {choice}",
)
def _studio_locate(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project = api.project(p["handle"])
    with project.lock:
        project.engine.locate_studio(p["folder"])
    return _studio_show(api, {"handle": p["handle"], "folder": None})


@method(
    "studio.known",
    "The studios this machine has opened, most recent first: {uid, name, folders, "
    "last_seen, folder, default} (folder: this OS's; default: it is the studio folder in use).",
    result="{studios: KnownStudio[]}",
)
def _studio_known(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return {
        "studios": [
            {**e.to_dict(), "folder": e.folder(), "default": is_default(e)}
            for e in KnownStudios.load().entries
        ]
    }


@method(
    "studio.forget",
    "Take a studio off this machine's list (as tik studio forget). Nothing in the studio "
    "folder is touched; opening one of its projects lists it again. WrongKind (-32007) for "
    "the studio folder in use, StudioNotFound (-32022) for a studio not on the list.",
    (Param("uid", "string", description="The studio's uid, as studio.known gives it."),),
    result="studio.known",
)
def _studio_forget(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    forget_studio(p["uid"])
    return _studio_known(api, {})


def _acting(api: SidecarApi, p: dict[str, Any]) -> Studio:
    """The studio of the call (``folder`` wins over the open project's), as this login."""
    from tik_manager5.sidecar.people import acting_studio

    return acting_studio(api, {**p, "handle": None} if p.get("folder") else p)


def _projects_of(studio: Studio) -> dict[str, Any]:
    reason = ""
    try:
        studio.authorize("manage_access")
    except PermissionDenied as exc:
        reason = str(exc)
    return {
        "projects": project_rows(studio),
        "released": project_rows(studio, released=True),
        "can_release": not reason,
        "reason": reason,
    }


@method(
    "studio.projects",
    "The projects the studio accepted and has not released, by name: {id, name, roots, "
    "folder, accepted_at} (name and folders as they were when it accepted them; folder: "
    "this OS's), those it released, and whether this person may release one or take it back "
    "(reason: why not). Reads only the studio folder.",
    (FOLDER, OPTIONAL_HANDLE),
    result="{projects: StudioProject[], released: StudioProject[], can_release, reason}",
)
def _studio_projects(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return _projects_of(_acting(api, p))


@method(
    "studio.release",
    "Release a project from the studio (needs manage_access): the studio's roles, grants and "
    "access mode stop applying to it. No file is deleted, and the project still names the "
    "studio, so its people and the studio's other settings stay.",
    (FOLDER, OPTIONAL_HANDLE, Param("project_id", "string", description="The project's id.")),
    result="studio.projects",
)
def _studio_release(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    studio = _acting(api, p)
    project_id = p["project_id"]
    if studio.acceptance(project_id) is None:
        raise InvalidParams(f"{studio.name} has no project {project_id}")
    studio.release(project_id)
    return _binding_changed(api, studio, project_id)


@method(
    "studio.take_back",
    "Take a released project back (needs manage_access): the studio's roles, grants and "
    "access mode apply to it again, with the grants it had. Nothing is written in the "
    "project. WrongKind (-32007) when another studio this machine knows accepted it since.",
    (FOLDER, OPTIONAL_HANDLE, Param("project_id", "string", description="The project's id.")),
    result="studio.projects",
)
def _studio_take_back(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    studio = _acting(api, p)
    project_id = p["project_id"]
    if project_id not in {r["id"] for r in project_rows(studio, released=True)}:
        raise InvalidParams(f"{studio.name} has not released a project {project_id}")
    take_back(studio, project_id)
    return _binding_changed(api, studio, project_id)


def _binding_changed(api: SidecarApi, studio: Studio, project_id: str) -> dict[str, Any]:
    for project in api.projects():
        if project.engine.ctx.project_id() == project_id:
            project.engine.studio_choice(force=True)  # the change applies here at once
    return _projects_of(studio)


@method(
    "studio.import_tm4",
    "Turn a TM4 commons into a studio (TM5-126, as ``tik studio import-tm4``): its "
    "category definitions, metadata and preview settings, extra structures as templates, "
    "users as people with TM4's levels as roles. Passwords are never read. With dry_run "
    "only the plan (CommonsPlan) is returned; otherwise what was done (CommonsImport).",
    (
        Param("commons", "string", description="The TM4 commons folder."),
        Param(
            "into",
            "string",
            required=False,
            nullable=True,
            description="The studio folder; null: the commons folder itself.",
        ),
        Param("name", "string", required=False, nullable=True, description="The studio name."),
        Param("dry_run", "boolean", required=False, default=False, description="Plan only."),
        Param(
            "logins",
            "object",
            required=False,
            nullable=True,
            description="{TM4 name: login} the admin confirmed; others get no login yet.",
        ),
    ),
    result="CommonsPlan | CommonsImport",
)
def _studio_import_tm4(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine import tm4_commons

    commons = Path(p["commons"])
    if not commons.is_dir():
        raise InvalidParams(f"{commons} is not a folder")
    plan = tm4_commons.read_commons(commons)
    if p["dry_run"]:
        return plan.to_dict()
    logins = {str(k): str(v).strip() for k, v in (p.get("logins") or {}).items() if str(v).strip()}
    founder = api.principal if api.trusted else default_principal()
    return tm4_commons.import_commons(
        plan,
        p.get("into") or commons,
        founder,
        studio_name=p.get("name") or None,
        logins=logins,
        host=api.host,
    )
