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
