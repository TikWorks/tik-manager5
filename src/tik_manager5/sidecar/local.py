"""``local.*`` sidecar methods: local work (decision 0014).

Where each version's file is, Ask to Send and Mark as Lost; the localization in effect
and this machine's Local Cache Folder; Send to Studio.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method, record_dict
from tik_manager5.sidecar.errors import InvalidParams

RECORD = Param("record_id", "id", description="A work version or publish version.")


def _checked(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise InvalidParams(str(exc)) from None


@method(
    "local.locate",
    "Where a work version's scene, or a publish version's element, is for this machine: "
    "at the studio, on this machine, on another machine (host and owner), not here yet, "
    "lost or missing, the path to read and a sentence. Runs a few stat calls.",
    (HANDLE, RECORD, Param("role", "string", required=False, nullable=True, default=None)),
    result="Location",
)
def _local_locate(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        return _checked(engine.locate, p["record_id"], p["role"]).to_dict()


@method(
    "local.storage_state",
    "Where each version's file is, from records alone (no file system calls): for lists.",
    (HANDLE, Param("record_ids", "array", description="work version or publish version ids")),
    result="{states: {[id: string]: StorageState}}",
)
def _local_storage_state(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        ids = [i for i in p["record_ids"] if isinstance(i, str)]
        return {"states": engine.storage_state(ids)}


@method(
    "local.request_send",
    "Ask to Send: ask the owner of a version saved on their machine to send it to the "
    "studio (a sync_request annotation). Anyone who may read its files.",
    (HANDLE, RECORD, Param("note", "string", required=False, default="")),
    result="{annotation: Record}",
)
def _local_request_send(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        record = _checked(engine.request_send, p["record_id"], p["note"] or "")
        return {"annotation": record_dict(record)}


@method(
    "local.requests",
    "Pending Ask to Send requests on versions still unsent: this person's own (mine), or "
    "everyone's.",
    (HANDLE, Param("mine", "boolean", required=False, default=True)),
    result="{requests: SyncRequest[]}",
)
def _local_requests(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        owner = engine.principal.id if p["mine"] else None
        return {"requests": engine.sync_requests(owner)}


@method(
    "local.mark_lost",
    "Mark as Lost: a version's file is unrecoverable (its owner, or configure). Refused "
    "while the file is at the studio or on this machine.",
    (HANDLE, RECORD, Param("reason", "string", required=False, default="")),
    result="{annotation: Record}",
)
def _local_mark_lost(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        record = _checked(engine.mark_lost, p["record_id"], p["reason"] or "")
        return {"annotation": record_dict(record)}


@method(
    "local.mark_host_lost",
    "Mark every unsent version saved on one machine as lost (a dead workstation).",
    (HANDLE, Param("host", "string"), Param("reason", "string", required=False, default="")),
    result="{annotations: Record[]}",
)
def _local_mark_host_lost(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        written = _checked(engine.mark_host_lost, p["host"], p["reason"] or "")
        return {"annotations": [record_dict(r) for r in written]}


def _roots(api: SidecarApi) -> list[str]:
    """Every open project's folder: a Local Cache Folder may be inside none of them."""
    with api._lock:
        return [str(p.project_root) for p in api._projects.values()]


def check_folder(api: SidecarApi, p: dict[str, Any], folder: str) -> dict[str, Any]:
    from tik_manager5.engine.settings import studio_folder
    from tik_manager5.localization.area import check_cache_folder, free_space

    studio = None
    if p.get("handle"):
        found = api.project(p["handle"]).engine.studio()
        studio = found.folder if found is not None else None
    else:
        studio = studio_folder()
    problems = check_cache_folder(folder, project_roots=_roots(api), studio_folder=studio)
    return {"folder": folder, "problems": problems, "free_bytes": free_space(folder)}


@method(
    "local.check_folder",
    "Check a folder as this machine's Local Cache Folder: writable, free space, not inside "
    "a project, the studio folder or a Dropbox/Drive/OneDrive/Syncthing folder. Created "
    "when missing.",
    (
        Param("handle", "string", required=False, nullable=True, default=None),
        Param("folder", "string"),
    ),
    result="{folder, problems: string[], free_bytes: integer | null}",
)
def _local_check_folder(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return check_folder(api, p, p["folder"])


@method(
    "local.status",
    "The localization in effect for this person (in the open project with a handle), the "
    "project's policy, this machine's Local Cache Folder with its problems and free space, "
    "and this project's area.",
    (Param("handle", "string", required=False, nullable=True, default=None),),
    result="LocalStatus",
)
def _local_status(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.settings import UserSettings, resolve
    from tik_manager5.localization.area import default_cache_folder
    from tik_manager5.localization.policy import effective

    if p.get("handle"):
        project, engine = _engine(api, p)
        with project.lock:
            found = engine.localization(fresh=True)
            settings = engine.settings()
            area = engine.local_area()
            folder = str(engine.local.folder)
            unsent = len(engine.unsent_versions(engine.ctx.host))
    else:
        settings = resolve(user=UserSettings.load())
        found = effective(settings, None)
        area, folder, unsent = None, found.cache_folder, 0
    checked = check_folder(api, p, folder)
    return {
        "effective": found.to_dict(),
        "policy_cache_publishes": bool(settings.get("localization", "cache_publishes", False)),
        "default_folder": str(default_cache_folder()),
        "folder": folder,
        "problems": checked["problems"],
        "free_bytes": checked["free_bytes"],
        "area": None if area is None else {"root": str(area.root), "exists": area.exists()},
        "unsent_here": unsent,
    }


@method(
    "local.send",
    "Send to Studio: copy each version's file from this machine to the project folder, "
    "verified by sha256 and placed atomically, never over a file this machine did not "
    "send, then record it. Safe to repeat. all: every version this person saved here and "
    "never sent (Send All).",
    (
        HANDLE,
        Param("record_ids", "array", required=False, default=[]),
        Param("all", "boolean", required=False, default=False),
    ),
    result="{results: SendResult[]}",
)
def _local_send(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        if p["all"]:
            results = engine.send_all()
        else:
            ids = [i for i in p["record_ids"] or [] if isinstance(i, str)]
            if not ids:
                raise InvalidParams("name the versions to send, or all: true")
            results = engine.send(ids)
        return {"results": [r.to_dict() for r in results]}


@method(
    "local.overview",
    "For the hub: unsent versions counted on every subproject, task, category, work and "
    "publish above them, this person's unsent versions on this machine (Send All), the Ask "
    "to Send requests waiting for them, whose hub is open where, and the localization in "
    "effect. From records and presence notes only.",
    (HANDLE,),
    result="{counts: {[id]: integer}, mine_here: Id[], requests: SyncRequest[], "
    "hubs: {[host]: string[]}, effective}",
)
def _local_overview(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.local.overview()


@method(
    "local.hub_heartbeat",
    "Say this person's hub has the project open (a presence note, refreshed every "
    "heartbeat interval), so the owner of an unsent version is shown as reachable; "
    "open: false clears it.",
    (HANDLE, Param("open", "boolean", required=False, default=True)),
    result="{}",
)
def _local_hub_heartbeat(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.local.hub_heartbeat(bool(p["open"]))
        return {}


@method(
    "local.latest_reachable",
    "The newest work version of a work this machine can open, and the newer ones it "
    "cannot (on another machine and not sent, lost...), newest first, each with its "
    "Location. Open and Increment start from it.",
    (HANDLE, Param("work_id", "id")),
    result="{record: Record | null, newer: Location[]}",
)
def _local_latest_reachable(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        engine.authorize("read", p["work_id"])
        record, newer = engine.local.latest_reachable(p["work_id"])
        return {
            "record": record_dict(record) if record is not None else None,
            "newer": [
                {**engine.locate(r.id).to_dict(), "number": int(r.body.get("number", 0))}
                for r in newer
            ],
        }
