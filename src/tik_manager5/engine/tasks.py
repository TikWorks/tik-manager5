"""Task management (TM5-176): who is assigned to a task, and how far along it is.

An assignment is an ``assignment`` record naming a principal under its task (decision
0007); ending one is a ``deleted`` annotation on it. A task's progress is a ``task_status``
annotation (``TASK_STATUSES``); a task with none reads as ``not_started``. Both are
refused on a task a production tracker owns: the tracker's sync writes them there.

Who may: assigning and ending assignments needs ``assign`` (the lead); the people assigned
to a task move its status between not started, in progress, review and retake, and only the
lead marks it done or reopens it (``Projects._owner_action``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from tik_manager5.core.annotations import TASK_STATUSES
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.records import Record
from tik_manager5.engine.errors import BatchRefused, WrongKind
from tik_manager5.engine.project import _LOCKED_FIELDS

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = [
    "NOT_STARTED",
    "assign",
    "assignable_people",
    "assignees",
    "initials_of",
    "may_set_status",
    "set_status",
    "task_status",
    "unassign",
]

NOT_STARTED = TASK_STATUSES[0]


def task_status(index, task_id: str) -> str:
    """The task's progress: its ``task_status``, else not started."""
    value = index.value(task_id, "task_status")
    return value if value in TASK_STATUSES else NOT_STARTED


def login_name(login: str) -> str:
    """A login without its machine or domain: ``arda-3060\\kutlu`` -> ``kutlu``."""
    text = str(login or "")
    return text.rsplit("\\", 1)[-1] or text


def initials_of(name: str) -> str:
    """Two letters for an avatar: ``Arda Kutlu`` -> ``AK``, ``arda`` -> ``AR``,
    ``arda-3060\\kutlu`` -> ``KU``."""
    words = [w for w in login_name(name).replace(".", " ").replace("_", " ").split() if w]
    if len(words) >= 2:
        return (words[0][0] + words[-1][0]).upper()
    return (words[0][:2] if words else "?").upper()


def _live_by_task(index, task_ids: Iterable[str]) -> dict[str, list[Record]]:
    """Each task's assignments that have not ended, oldest first, from one read."""
    found: dict[str, list[Record]] = {t: [] for t in task_ids}
    for r in index.records("assignment"):
        task_id = r.body.get("task_id") or r.parent_id
        if task_id in found and not index.is_deleted(r.id):
            found[task_id].append(r)
    for rows in found.values():
        rows.sort(key=lambda r: r.id)
    return found


def _tasks(engine: Engine, task_ids: Iterable[str]) -> list[str]:
    ids = list(dict.fromkeys(str(t) for t in task_ids))
    if not ids:
        raise ValueError("pick at least one task")
    for task_id in ids:
        record = engine.index.find(task_id)
        if record is None or record.kind != "task":
            raise WrongKind(f"{task_id} is not a task of this project")
    return ids


def _check_all(checks: Iterable[tuple[str, Callable[[], None]]]) -> None:
    """Run every task's check before anything is written: records are write-once, so a
    refusal halfway through would leave the earlier tasks changed. One refused task
    raises its own error; several raise ``BatchRefused`` naming each."""
    refused: list[tuple[str, Exception]] = []
    for task_id, check in checks:
        try:
            check()
        except (PermissionDenied, WrongKind) as exc:
            refused.append((task_id, exc))
    if len(refused) == 1:
        raise refused[0][1]
    if refused:
        raise BatchRefused([(task_id, exc) for task_id, exc in refused])


def _check_set_status(engine: Engine, task_id: str, status: str | None) -> None:
    """``Projects.annotate``'s checks for a ``task_status`` annotation."""
    projects, principal = engine.projects, engine.principal
    action = projects._owner_action(principal, task_id, "task_status", status)
    projects.ctx.authorize(principal, action or "annotate.task_status", task_id)
    projects._check_lock(principal, task_id, _LOCKED_FIELDS["task_status"])


def may_set_status(engine: Engine, task_id: str, status: str | None) -> bool:
    """Whether :func:`set_status` would let the principal set the task to ``status``."""
    try:
        _check_set_status(engine, task_id, status)
    except PermissionDenied:
        return False
    return True


def _may_unassign(engine: Engine, task_id: str, records: list[Record]) -> None:
    """``Projects.annotate``'s checks for ending each of one task's assignments, the
    task's lock checked once."""
    projects, principal = engine.projects, engine.principal
    projects._check_lock(principal, task_id, "unassign people")
    for record in records:
        action = projects._owner_action(principal, record.id, "deleted", True)
        projects.ctx.authorize(principal, action or "annotate.deleted", record.id)


def _may_assign(engine: Engine, task_id: str, people: list[str]) -> None:
    """``Projects.create_assignment``'s checks."""
    projects, principal = engine.projects, engine.principal
    projects.ctx.authorize(principal, "create_assignment", task_id)
    projects._check_lock(principal, task_id, "assign people")
    for principal_id in people:
        projects._check_assignee(task_id, principal_id)


def assign(engine: Engine, task_ids: Iterable[str], principal_ids: Iterable[str]) -> list[Record]:
    """Assign each person to each task; someone already on a task is left as they are.
    Returns the assignments written."""
    engine.refresh()
    tasks = _tasks(engine, task_ids)
    people = list(dict.fromkeys(str(p) for p in principal_ids if p))
    if not people:
        raise ValueError("pick at least one person")
    live = _live_by_task(engine.index, tasks)
    adding = {}
    for task_id in tasks:
        on = {str(r.body.get("principal_id")) for r in live[task_id]}
        new = [p for p in people if p not in on]
        if new:
            adding[task_id] = new
    _check_all(
        (task_id, lambda t=task_id, n=new: _may_assign(engine, t, n))
        for task_id, new in adding.items()
    )
    written = []
    for task_id, new in adding.items():
        for principal_id in new:
            written.append(engine.create_assignment(task_id, principal_id))
    return written


def unassign(engine: Engine, task_ids: Iterable[str], principal_ids: Iterable[str]) -> list[Record]:
    """End each person's assignments to each task. Returns the ``deleted`` annotations."""
    engine.refresh()
    tasks = _tasks(engine, task_ids)
    people = {str(p) for p in principal_ids if p}
    if not people:
        raise ValueError("pick at least one person")
    live = _live_by_task(engine.index, tasks)
    ending = {t: [r for r in live[t] if r.body.get("principal_id") in people] for t in tasks}
    _check_all(
        (task_id, lambda t=task_id, rs=records: _may_unassign(engine, t, rs))
        for task_id, records in ending.items()
        if records
    )
    written = []
    for records in ending.values():
        for record in records:
            written.append(engine.end_assignment(record.id))
    return written


def set_status(engine: Engine, task_ids: Iterable[str], status: str | None) -> list[Record]:
    """Set each task's progress (None: back to not started). A task already there is left
    alone. Returns the annotations written."""
    if status is not None and status not in TASK_STATUSES:
        raise ValueError(f"status must be one of {list(TASK_STATUSES)}")
    engine.refresh()
    tasks = _tasks(engine, task_ids)
    moving = [t for t in tasks if task_status(engine.index, t) != (status or NOT_STARTED)]
    _check_all(
        (task_id, lambda t=task_id: _check_set_status(engine, t, status)) for task_id in moving
    )
    return [engine.annotate(task_id, "task_status", status) for task_id in moving]


def _studio_people(engine: Engine) -> list[Any]:
    try:
        from tik_manager5.engine.access import studio_applies

        studio = engine.studio() if studio_applies(engine) else None
    except Exception:  # noqa: BLE001 - no studio reachable: the project's own people
        studio = None
    if studio is None:
        return []
    from tik_manager5.engine.people import People

    return People(studio).list()


def assignable_people(engine: Engine) -> list[dict[str, Any]]:
    """Who can be put on a task: the studio's people (inactive ones last and marked), the
    project's own principals (external seats), and, in a project with no studio, the
    person acting and the logins its records were written by or already assigned. Each
    ``{id, name, initials, type, active, me}``."""
    index = engine.index
    me = engine.principal
    out: dict[str, dict[str, Any]] = {}

    def add(pid: str, name: str, initials: str, kind: str, active: bool) -> None:
        if pid and pid not in out:
            out[pid] = {
                "id": pid,
                "name": login_name(name or pid),
                "initials": (initials or initials_of(name or pid))[:3].upper(),
                "type": kind or "user",
                "active": active,
                "me": me.is_me(pid),
            }

    studio_people = _studio_people(engine)
    for person in studio_people:
        add(person.id, person.name, person.initials, person.type, person.active)
    for record in index.records("principal"):
        if index.is_deleted(record.id):
            continue
        body = record.body
        add(
            record.id,
            str(body.get("name") or record.id),
            str(body.get("initials") or ""),
            str(body.get("principal_type") or "user"),
            True,
        )
    if not studio_people:
        add(me.id, me.display_name, "", me.type, True)
        logins = set()
        for kind in ("work", "work_version", "publish_version"):
            logins.update(r.created_by for r in index.records(kind) if r.created_by)
        for record in index.records("assignment"):  # already on a task here
            if not index.is_deleted(record.id):
                logins.add(str(record.body.get("principal_id") or ""))
        for login in sorted(lg for lg in logins if lg):
            add(login, login, "", "user", True)
    return sorted(
        out.values(), key=lambda p: (not p["active"], not p["me"], str(p["name"]).casefold())
    )


def assignees(engine: Engine) -> dict[str, list[dict[str, str]]]:
    """``{task id: [{id, name, initials}]}`` from live assignments, oldest first, named as
    the studio names its people."""
    index = engine.index
    records = [r for r in index.records("assignment") if not index.is_deleted(r.id)]
    if not records:
        return {}
    people = {p["id"]: p for p in _named(engine)}
    out: dict[str, list[dict[str, str]]] = {}
    for record in sorted(records, key=lambda r: r.id):
        principal_id = str(record.body.get("principal_id") or "")
        task_id = str(record.body.get("task_id") or record.parent_id or "")
        if not principal_id or not task_id:
            continue
        on = out.setdefault(task_id, [])
        if any(p["id"] == principal_id for p in on):
            continue
        person = people.get(principal_id)
        if person is None:
            found = index.find(principal_id)
            name = str(found.body.get("name") or principal_id) if found else principal_id
            person = {"name": login_name(name), "initials": initials_of(name)}
        on.append({"id": principal_id, "name": person["name"], "initials": person["initials"]})
    return out


def _named(engine: Engine) -> list[dict[str, Any]]:
    """Studio people and the project's principals with their names and initials."""
    out = []
    for person in _studio_people(engine):
        out.append(
            {
                "id": person.id,
                "name": person.display_name,
                "initials": (person.initials or initials_of(person.name))[:3].upper(),
            }
        )
    for record in engine.index.records("principal"):
        name = str(record.body.get("name") or record.id)
        out.append(
            {
                "id": record.id,
                "name": name,
                "initials": str(record.body.get("initials") or initials_of(name))[:3].upper(),
            }
        )
    return out


def person_namer(engine: Engine) -> Callable[[str], str]:
    """``name(principal id)``: the person's name as the studio or the project has it, else
    their login."""
    names = {p["id"]: p["name"] for p in _named(engine)}
    return lambda principal_id: names.get(principal_id) or login_name(principal_id)
