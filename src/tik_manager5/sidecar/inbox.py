"""``inbox.*``, ``assignments.list`` and ``seat.*`` sidecar methods: the studio's inbox of
external seats' submissions, who is assigned to which task, and this machine's own seats
(decision 0007).

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is imported.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core.annotations import INGEST_STATES
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.inbox import (
    Submission,
    accept,
    get_submission,
    list_submissions,
    reject,
    validate,
)
from tik_manager5.seats import GatewayClient, SeatError, SeatProfiles
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method
from tik_manager5.sidecar.errors import InvalidParams

SUBMISSION = Param("submission_id", "id", description="The submission's id.")


def _who(engine: Engine, principal_id: str) -> str:
    record = engine.index.find(principal_id)
    if record is not None and record.kind == "principal":
        return str(record.body.get("name") or principal_id)
    return principal_id


def _item(engine: Engine, submission: Submission) -> dict[str, Any]:
    """A submission as the hub lists it."""
    body = submission.record.body
    work_version = engine.index.find(submission.work_version_id)
    work = engine.index.find(work_version.parent_id or "") if work_version is not None else None
    return {
        "id": submission.id,
        "state": submission.state,
        "reason": submission.ingest.reason,
        "submitted_by": submission.principal_id,
        "submitted_by_name": _who(engine, submission.principal_id),
        "work_id": work.id if work is not None else None,
        "work_name": engine.index.label(work.id) if work is not None else "",
        "work_version_id": submission.work_version_id,
        "work_version_number": (
            int(work_version.body.get("number", 0)) if work_version is not None else None
        ),
        "entry": body.get("entry"),
        "roles": [e.get("role") for e in body.get("elements") or ()],
        "notes": body.get("notes", ""),
        "created_at": submission.record.created_at,
        "validated": bool((submission.ingest.validation or {}).get("ok")),
        "publish_version_id": submission.ingest.publish_version_id,
    }


def _detail(engine: Engine, submission: Submission) -> dict[str, Any]:
    return {**_item(engine, submission), **submission.to_dict()}


@method(
    "inbox.list",
    "External seats' submissions in the project's inbox, oldest first, with their state "
    "(submitted, quarantined, validated, live, rejected).",
    (
        HANDLE,
        Param(
            "states",
            "array",
            required=False,
            nullable=True,
            description="Only submissions in these states; null: all.",
        ),
    ),
    result="{submissions: InboxItem[]}",
)
def _inbox_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    states = p["states"]
    if states is not None and not all(s in INGEST_STATES for s in states):
        raise InvalidParams(f"states must be among {list(INGEST_STATES)}")
    project, engine = _engine(api, p)
    with project.lock:
        found = list_submissions(engine, states=states)
        return {"submissions": [_item(engine, s) for s in found]}


@method(
    "inbox.get",
    "One submission: its record, its state, who wrote that state and why, and the last "
    "validation report.",
    (HANDLE, SUBMISSION),
    result="InboxSubmission",
)
def _inbox_get(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        return _detail(engine, get_submission(engine, p["submission_id"]))


@method(
    "inbox.validate",
    "Run the category's publish workflow over a submission with the plugins installed for "
    "the sidecar's Python (and plugin_dirs). It becomes validated, or stays quarantined "
    "with the report saying why.",
    (
        HANDLE,
        SUBMISSION,
        Param(
            "plugin_dirs",
            "array",
            required=False,
            nullable=True,
            description="Folders of plugin .py files to load too.",
        ),
    ),
    result="{submission: InboxSubmission, report: ValidationReport}",
)
def _inbox_validate(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    dirs = p["plugin_dirs"] or []
    if not all(isinstance(d, str) for d in dirs):
        raise InvalidParams("plugin_dirs must be strings")
    project, engine = _engine(api, p)
    with project.lock:
        submission, report = validate(engine, p["submission_id"], plugin_dirs=dirs)
        return {"submission": _detail(engine, submission), "report": report.to_dict()}


@method(
    "inbox.accept",
    "Publish a validated submission through the normal publish path: it becomes the live "
    "publish version of its work's publish, recording who submitted it.",
    (
        HANDLE,
        SUBMISSION,
        Param(
            "notes",
            "string",
            required=False,
            nullable=True,
            description="Notes for the publish version; null keeps the seat's.",
        ),
    ),
    result="{submission: InboxSubmission, publish_version: Record, messages: string[]}",
)
def _inbox_accept(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        record = accept(engine, p["submission_id"], notes=p["notes"])
        engine.refresh()
        submission = get_submission(engine, p["submission_id"])
        return {
            "submission": _detail(engine, submission),
            "publish_version": record.to_dict(),
            "messages": list(engine.publish_messages),
        }


@method(
    "inbox.reject",
    "Turn a submission down. The reason is shown to the seat; the files stay held.",
    (HANDLE, SUBMISSION, Param("reason", "string", description="What the seat is told.")),
    result="InboxSubmission",
)
def _inbox_reject(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return _detail(engine, reject(engine, p["submission_id"], p["reason"]))


@method(
    "assignments.list",
    "Who is assigned to tasks (external seats, usually), oldest first: the principal, the "
    "task and its path, the capabilities the assignment grants and its extra inputs. An "
    "ended assignment (deleted annotation, or its seat revoked) only with include_ended.",
    (
        HANDLE,
        Param(
            "task_id",
            "id",
            required=False,
            nullable=True,
            description="Only this task's assignments; null: the whole project.",
        ),
        Param(
            "include_ended",
            "boolean",
            required=False,
            default=False,
            description="Also ended assignments.",
        ),
    ),
    result="{assignments: Assignment[]}",
)
def _assignments_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        index = engine.index
        task_id = p["task_id"]
        if task_id is not None:
            task = index.find(task_id)
            if task is None or task.kind != "task":
                raise InvalidParams(f"{task_id} is not a task of this project")
            engine.authorize("read", task_id)
        out = []
        for record in sorted(index.records("assignment"), key=lambda r: r.id):
            if task_id is not None and record.parent_id != task_id:
                continue
            if not engine.ctx.policy.allows(engine.principal, "read_meta", record.id):
                continue
            ended = index.is_deleted(record.id)
            if ended and not p["include_ended"]:
                continue
            out.append(_assignment(engine, record, ended))
        return {"assignments": out}


def _assignment(engine: Engine, record: Record, ended: bool) -> dict[str, Any]:
    index = engine.index
    task_id = record.parent_id or ""
    principal_id = str(record.body.get("principal_id", ""))
    principal = index.find(principal_id)
    body = principal.body if principal is not None and principal.kind == "principal" else {}
    labels = [index.label(r.id) for r in index.ancestors(task_id)][:-1]
    return {
        "id": record.id,
        "task_id": task_id,
        "task_path": "/".join([*reversed(labels), index.label(task_id)]),
        "principal_id": principal_id,
        "principal_name": str(body.get("name") or principal_id),
        "principal_type": str(body.get("principal_type") or ""),
        "email": str(body.get("email") or ""),
        "capabilities": list(record.body.get("capabilities") or ()),
        "inputs": list(record.body.get("inputs") or ()),
        "created_by": record.created_by,
        "created_at": record.created_at,
        "ended": ended,
    }


@method(
    "seat.status",
    "The external seats this machine's user has joined (tik seat join) and, when check is "
    "true, whether each gateway answers and accepts the seat, with its tasks and "
    "submissions. Needs no open project.",
    (
        Param("seat", "string", required=False, nullable=True, description="One seat's alias."),
        Param("check", "boolean", required=False, default=True, description="Ask the gateway."),
    ),
    result="{seats: SeatStatus[]}",
)
def _seat_status(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    profiles = SeatProfiles()
    try:
        chosen = [profiles.get(p["seat"])] if p["seat"] else profiles.all()
        default = profiles.get(None).alias if profiles.all() else None
    except SeatError as exc:
        if p["seat"]:
            raise InvalidParams(str(exc)) from None
        chosen, default = profiles.all(), None
    out = []
    for profile in chosen:
        entry: dict[str, Any] = {
            **profile.to_dict(),
            "default": profile.alias == default,
            "state": "unchecked",
            "message": "",
        }
        if p["check"]:
            client = GatewayClient(
                profile.url,
                refresh_token=profile.refresh_token or None,
                cafile=profile.cafile or None,
                timeout=5,
            )
            try:
                status = client.seat()
            except SeatError as exc:
                entry["state"] = _state_of(exc)
                entry["message"] = str(exc)
            else:
                entry["state"] = "connected"
                entry["assignments"] = status.get("assignments", [])
                entry["submissions"] = status.get("submissions", [])
        out.append(entry)
    return {"seats": out}


def _state_of(exc: SeatError) -> str:
    from tik_manager5.seats import SeatForbidden, SeatUnauthorized, SeatUnreachable

    if isinstance(exc, SeatUnreachable):
        return "unreachable"
    if isinstance(exc, SeatUnauthorized):
        return "revoked" if exc.code == "revoked" else "unauthorized"
    if isinstance(exc, SeatForbidden):
        return "forbidden"
    return "error"
