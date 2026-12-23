"""``tasks.*`` sidecar methods (TM5-176): assigning people to tasks and setting a task's
status. ``project.tree`` shows both on each task node (``assignees``, ``task_status``).

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core.annotations import TASK_STATUSES
from tik_manager5.engine.tasks import assignable_people
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method

TASKS = Param("task_ids", "array", description="The tasks' ids.")
PEOPLE = Param("principal_ids", "array", description="The people's principal ids.")


@method(
    "tasks.people",
    "Who can be put on a task: the studio's people (inactive ones last), the project's own "
    "principals, and in a project with no studio the logins its records were written by. "
    "``me`` marks the person acting.",
    (HANDLE,),
    result="{people: {id, name, initials, type, active, me}[]}",
)
def _tasks_people(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        return {"people": assignable_people(engine)}


@method(
    "tasks.assign",
    "Assign people to tasks: one assignment record per person and task (someone already "
    "on a task is left alone). Needs assign; refused on a task a production tracker owns.",
    (HANDLE, TASKS, PEOPLE),
    result="{written: number}",
)
def _tasks_assign(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"written": len(engine.assign(p["task_ids"], p["principal_ids"]))}


@method(
    "tasks.unassign",
    "Take people off tasks: their assignments end (a deleted annotation each). Needs "
    "assign; refused on a task a production tracker owns.",
    (HANDLE, TASKS, PEOPLE),
    result="{written: number}",
)
def _tasks_unassign(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"written": len(engine.unassign(p["task_ids"], p["principal_ids"]))}


@method(
    "tasks.set_status",
    "Set tasks' status: a task_status annotation each ("
    + ", ".join(TASK_STATUSES)
    + "; null: not started). The lead (assign) sets any; the people assigned to a task move "
    "it between not started, in progress, review and retake. Refused on a task a production "
    "tracker owns.",
    (HANDLE, TASKS, Param("status", "string", nullable=True, description="The new status.")),
    result="{written: number}",
)
def _tasks_set_status(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"written": len(engine.set_task_status(p["task_ids"], p["status"]))}
