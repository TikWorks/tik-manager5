"""``records.info`` and ``work_versions.continue_from`` (TM5-160).

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. They back the hub's version Info view and its "Continue from this version".
"""

from __future__ import annotations

from typing import Any

from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method


@method(
    "records.info",
    "Everything about a record for the Info view: its envelope, body and meta (meta.tm4 "
    "included), who wrote it (actor, seq and the writer's clock), every annotation made on "
    "it (notes, renames, deletes, live, conflicts), the records it names and where it is on "
    "disk.",
    (HANDLE, Param("record_id", "id")),
    result="RecordInfo",
)
def _records_info(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.record_info(p["record_id"])


@method(
    "work_versions.continue_from",
    "Save an old work version as the next work version of its work: its file or folder "
    "copied and verified by sha256, the new record derived_from the old one. The project's "
    "notes rule applies.",
    (HANDLE, Param("work_version_id", "id"), Param("notes", "string", required=False, default="")),
    result="Record (the new work version)",
)
def _continue_from(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.continue_from(p["work_version_id"], p["notes"]).to_dict()
