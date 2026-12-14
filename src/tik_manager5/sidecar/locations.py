"""``naming.check``, ``paths.of``, the save and publish dry runs and ``notes.rule``.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. They back the hub's live checks (TM5-158: a name's problem as it is typed, the
folder and file a save or publish would write, whether notes are required). Nothing here
writes or claims a number. ``paths.of`` (TM5-159) is where a record is on disk, for
Open folder, Copy path and Copy link.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.engine import naming
from tik_manager5.engine.errors import InvalidName
from tik_manager5.engine.locations import plan_new_work, plan_publish, plan_work_version
from tik_manager5.engine.required_notes import notes_rule
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method

_WHAT = ("subproject name", "task name", "category name", "work name", "name")


@method(
    "naming.check",
    "Whether a typed subproject, task, category or work name can become a folder: ok, or "
    "the sentence saying why not (the engine's check_name). Needs no project.",
    (
        Param("name", "string"),
        Param("what", "string", required=False, default="name", enum=_WHAT),
    ),
    result="{ok, problem}",
)
def _naming_check(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    try:
        naming.check_name(p["name"], p["what"])
    except InvalidName as exc:
        text = str(exc)
        return {"ok": False, "problem": text[:1].upper() + text[1:] + "."}
    return {"ok": True, "problem": ""}


PLAN_RESULT = (
    "{ok, problem, work_name, folder, file_name, path, abs_folder, abs_path, number, "
    "existing_work_id?}"
)


@method(
    "work_versions.plan_new",
    "Save New Work's dry run: the work's full name (<task>_<category>_<name>), the folder, "
    "file name and version number it would get (the next version of a live work of that "
    "name and DCC, else v001), or the problem. Claims nothing.",
    (
        HANDLE,
        Param("category_id", "id"),
        Param("name", "string"),
        Param("dcc", "string"),
        Param("file_format", "string", required=False, nullable=True, default=None),
        Param("check_format", "boolean", required=False, default=False),
    ),
    result=PLAN_RESULT,
)
def _plan_new(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.authorize("read", p["category_id"])
        return plan_new_work(
            engine.ctx,
            p["category_id"],
            p["name"],
            p["dcc"],
            p["file_format"],
            check_format=bool(p.get("check_format")),
        )


@method(
    "work_versions.plan_next",
    "Increment Version's and Ingest Version's dry run: the folder, file name and number "
    "the next work version of a work would get. Claims nothing.",
    (
        HANDLE,
        Param("work_id", "id"),
        Param("file_format", "string", required=False, nullable=True, default=None),
    ),
    result=PLAN_RESULT,
)
def _plan_next(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.authorize("read", p["work_id"])
        return plan_work_version(engine.ctx, p["work_id"], p["file_format"])


@method(
    "publish_versions.plan",
    "A publish's dry run: the publish version folder and number a publish of this work "
    "version would get now. Claims nothing.",
    (HANDLE, Param("work_version_id", "id")),
    result=PLAN_RESULT,
)
def _plan_publish(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.authorize("read", p["work_version_id"])
        return plan_publish(engine.ctx, p["work_version_id"])


@method(
    "notes.rule",
    "Whether the project requires notes (publish.notes_required): the shortest note a "
    "publish or a work version needs, 0 when notes are optional.",
    (HANDLE, Param("what", "string", enum=("publish", "work_version"))),
    result="{min_length}",
)
def _notes_rule(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"min_length": notes_rule(engine.ctx, p["what"])}


@method(
    "paths.of",
    "Where a record is on disk, from the names it was created with (renamed records "
    "still open the right folder): its folder and, for a work version, its file, relative "
    "and absolute; the project's metadata folder; the local copy's folder once local work "
    "exists (null now); its id, label and tik:// link.",
    (HANDLE, Param("record_id", "id")),
    result="{id, kind, label, link, folder, abs_folder, file, abs_file, metadata_root, local}",
)
def _paths_of(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.folder_of(p["record_id"])
