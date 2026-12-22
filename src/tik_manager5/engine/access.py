"""Who may change what (decision 0013): the chip every client shows.

The hub (on its own or attached to a DCC) and the CLI show the same line from the same
engine: who acts, their role here, the studio and the access mode.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = [
    "MODES",
    "MODE_LABELS",
    "MODE_SHORT",
    "studio_chip",
    "chip_text",
    "role_label",
    "mode_for",
    "studio_applies",
]

#: The access modes, weakest first (decision 0013).
MODES = ("open", "guardrails", "enforced")
#: How every client names a mode: fixed here so nothing ever claims more than it does.
MODE_LABELS = {
    "open": "Open",
    "guardrails": "Guardrails: prevents mistakes, not a lock",
    "enforced": "Enforced",
}


def studio_applies(engine: Engine) -> bool:
    """The studio's people, roles, grants and mode apply to this project: it accepted it
    (or it was given to the engine). A project that only names a studio (unconfirmed) or a
    personal project does not adopt a studio's rights."""
    choice = engine.studio_choice()
    return choice.studio is not None and choice.why in ("accepted", "explicit")


def mode_for(engine: Engine) -> str:
    """The access mode of ``engine``'s project: the studio's mode is a floor, the project's
    own ``access.mode`` may raise it but never lower it. A personal project is open
    unless it raises its own."""
    from tik_manager5.core import settings as st

    rank = {m: i for i, m in enumerate(MODES)}
    modes = []
    if studio_applies(engine):
        studio = engine.studio()
        try:
            modes.append(str(studio.values("access").get("mode") or "open"))
        except OSError:
            modes.append("open")
    project_id = engine.ctx.project_id()
    if project_id is not None:
        modes.append(str(engine.index.value(project_id, st.field_for("access", "mode")) or "open"))
    modes = [m for m in modes if m in rank] or ["open"]
    return max(modes, key=lambda m: rank[m])


def studio_chip(status: dict[str, Any] | None) -> str:
    """The studio part of the chip: ``Studio X · 3f9a1c``, with its state when it is not
    simply online."""
    if not status or not status.get("exists"):
        if status and not status.get("reachable"):
            return "Studio offline"
        return "No studio"
    text = f"{status.get('name') or 'Studio'} · {status.get('short_uid', '')}"
    if not status.get("reachable"):
        return text + " · offline"
    if not status.get("writable"):
        return text + " · read-only"
    return text


#: The mode as the chip names it (the full label is in its tooltip).
MODE_SHORT = {"open": "Open", "guardrails": "Guardrails", "enforced": "Enforced"}


def role_label(engine: Engine) -> str:
    """The person's role in this project, as the chip shows it ("Artist", "Lead on
    SQ010" is in the Access tab); "" when no studio or role applies."""
    from tik_manager5.engine.grants import Rights
    from tik_manager5.engine.roles import PRESETS

    try:
        studio = engine.studio() if studio_applies(engine) else None
        rights = Rights(studio, engine)
        names = rights.role_names(engine.principal, engine.ctx.project_id())
        roles = rights.roles()
    except Exception:  # noqa: BLE001 - the chip never breaks its caller
        return ""
    if "inactive" in names:
        return "Inactive"
    if not names:
        return ""
    best = max(names, key=lambda n: len(roles.get(n, PRESETS["observer"]).capabilities))
    role = roles.get(best)
    return role.label if role is not None else best


def chip_text(engine: Engine) -> str:
    """The line the hub shows: who acts, their role here, the studio and
    the access mode ("Adam Young · Artist · Studio X · 3f9a1c · Guardrails")."""
    studio = engine.studio()
    status = None
    if studio is not None:
        try:
            status = studio.status()
        except Exception:  # noqa: BLE001 - the chip never breaks its caller
            status = None
    try:
        mode = mode_for(engine)
        governed = mode != "open" or studio_applies(engine)
    except Exception:  # noqa: BLE001 - the chip never breaks its caller
        mode, governed = "open", False
    parts = [engine.principal.display_name]
    role = role_label(engine) if governed else ""
    if role:
        parts.append(role)
    parts.append(studio_chip(status))
    if governed:
        parts.append(MODE_SHORT.get(mode, mode))
    return " · ".join(parts)


# Newcomers asking for access (decision 0013) -----------------------------------------------
def requests_scope(project_id: str) -> str:
    """The presence scope holding a project's access requests: advisory notes, one per
    machine and login, never records (asking needs no right)."""
    from tik_manager5.core.ids import derived_id

    return derived_id(project_id, "access-requests")


def request_access(engine: Engine, message: str = "") -> None:
    """Ask the studio's owners for access to this project (a newcomer's Request access)."""
    import os

    identity = getattr(engine, "identity", None)
    login = identity.login if identity is not None else engine.principal.id
    project_id = engine.ctx.project_id()
    if project_id is None:
        raise ValueError("there is no project to ask access to")
    engine.store.write_presence(
        requests_scope(project_id),
        {
            "user": engine.principal.id,
            "host": engine.ctx.host,
            "pid": os.getpid(),
            "login": login,
            "name": engine.principal.display_name,
            "message": str(message or "")[:500],
        },
    )


def seen_not_in_studio(engine: Engine) -> list[dict[str, Any]]:
    """Who works in this project but is not a person of its studio: newcomers' access
    requests, then everyone records were written by (``created_by``) that the studio does
    not know. Each ``{id, login, name, hosts, requested, message, records}``; the People
    page offers Add as person or Bind to an existing person for each."""
    from tik_manager5.engine.people import NEWCOMER_PREFIX, People

    engine.refresh()
    studio = engine.studio()
    if studio is not None:
        studio.expire()
    people = People(studio) if studio is not None else None
    known: set[str] = set()
    if people is not None:
        for person in people.list():
            known.update({person.id, *person.principal().aliases})
    seen: dict[str, dict[str, Any]] = {}

    def entry(pid: str) -> dict[str, Any]:
        login = pid[len(NEWCOMER_PREFIX) :] if pid.startswith(NEWCOMER_PREFIX) else pid
        return seen.setdefault(
            pid,
            {
                "id": pid,
                "login": login,
                "name": login,
                "hosts": [],
                "requested": False,
                "message": "",
                "records": 0,
            },
        )

    project_id = engine.ctx.project_id()
    if project_id is not None:
        for note in engine.store.read_presence(requests_scope(project_id)):
            pid = str(note.user or "")
            info = dict(note.info or {})
            if not pid or pid in known or str(info.get("login", "")) in known:
                continue
            item = entry(pid)
            item.update(
                requested=True,
                message=str(info.get("message") or ""),
                login=str(info.get("login") or item["login"]),
                name=str(info.get("name") or item["name"]),
            )
            if note.host and note.host not in item["hosts"]:
                item["hosts"].append(note.host)
    from tik_manager5.core.ids import is_id

    for record in engine.index.records():
        pid = record.created_by
        if not pid or pid in known or is_id(pid) or record.kind == "annotation":
            continue
        if pid.casefold() in known or pid.startswith("tik-"):
            continue
        item = entry(pid)
        item["records"] += 1
        if record.host and record.host not in item["hosts"]:
            item["hosts"].append(record.host)
    return sorted(seen.values(), key=lambda i: (not i["requested"], i["login"]))
