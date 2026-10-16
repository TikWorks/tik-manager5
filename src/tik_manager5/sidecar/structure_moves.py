"""``structure.move``, ``structure.duplicate`` and ``structure.order_categories`` (TM5-171).

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. Moving and ordering are annotations (latest change wins, conflicts show);
duplicating writes new structure records. No file on disk moves or is copied.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.sidecar.api import (
    HANDLE,
    OVERRIDE_LOCK,
    Param,
    SidecarApi,
    _engine,
    _unlocked,
    method,
    record_dict,
)


@method(
    "structure.move",
    "Move a subproject or task under another project or subproject of the same project: a "
    "parent annotation. The tree, metadata inheritance and permissions follow the new "
    "parent; files stay in the folders it was created in, and new versions keep writing "
    "there. Refused into itself or below itself, under a deleted record, or next to a live "
    "sibling showing the same label (NameCollision).",
    (HANDLE, Param("record_id", "id"), Param("parent_id", "id"), OVERRIDE_LOCK),
    result="Record (the parent annotation)",
)
def _structure_move(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(engine.move(p["record_id"], p["parent_id"]))


@method(
    "structure.duplicate",
    "Copy a subproject or task and the live structure under it (subprojects, tasks, "
    "categories in order, the metadata set on each) under a project or subproject as "
    "name. Works, versions, publishes and files are never copied.",
    (HANDLE, Param("record_id", "id"), Param("parent_id", "id"), Param("name", "string")),
    result="{record: Record, written: number}",
)
def _structure_duplicate(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        written = engine.duplicate(p["record_id"], p["parent_id"], p["name"])
    return {"record": written[0].to_dict(), "written": len(written)}


@method(
    "structure.order_categories",
    "Show a task's categories in this order: a category_order annotation listing category "
    "ids (each of the task's categories at most once; ones left out follow by creation).",
    (
        HANDLE,
        Param("task_id", "id"),
        Param("category_ids", "array", description="the task's category ids, in order"),
        OVERRIDE_LOCK,
    ),
    result="Record (the category_order annotation)",
)
def _structure_order(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(engine.order_categories(p["task_id"], p["category_ids"]))
