"""The project's people and their tracker accounts (TM5-145).

TM4 looked a Kitsu or ShotGrid user up by the artist's email at publish time and nothing
remembered it. TM5 keeps the match on the person's principal record, as a
``tracker.<name>`` annotation:

- sync matches every principal with an email to a tracker person (``{person_id, email}``,
  ``Sync._map_people``);
- a person who logs in to the tracker from the hub with the project open is matched for
  certain: the tracker said who they are (``{user_id, login, verified: true}``,
  :func:`remember_login`).

A post then names who published (``tik_manager5.trackers.push``).
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core.annotations import tracker_field
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.records import Record
from tik_manager5.trackers.port import TrackerUser

__all__ = ["principal_record", "remember_login", "tracker_person"]


def principal_record(engine, who: str | None = None) -> Record | None:
    """The project's principal record for ``who`` (the engine's person by default): the
    one whose id or name it is."""
    wanted = (who or engine.principal.id).casefold()
    names = {wanted}
    if who is None and engine.principal.name:
        names.add(engine.principal.name.casefold())
    for person in engine.index.records("principal"):
        if engine.index.is_deleted(person.id):
            continue
        if person.id.casefold() in names or str(person.body.get("name") or "").casefold() in names:
            return person
    return None


def tracker_person(engine, tracker: str, who: str | None = None) -> dict[str, Any]:
    """What the project knows of ``who``'s account on ``tracker`` ({} when nothing)."""
    person = principal_record(engine, who)
    if person is None:
        return {}
    value = engine.index.value(person.id, tracker_field(tracker))
    return dict(value) if isinstance(value, dict) else {}


def remember_login(engine, tracker: str, user: TrackerUser) -> Record | None:
    """Note on the logged-in person's principal record which tracker account is theirs,
    verified by the login itself. None when the project has no record for them, or they
    may not write it."""
    person = principal_record(engine)
    if person is None or not user.id:
        return None
    field = tracker_field(tracker)
    current = engine.index.value(person.id, field)
    current = dict(current) if isinstance(current, dict) else {}
    value = {**current, "user_id": user.id, "login": user.login, "verified": True}
    if value == current:
        return None
    try:
        return engine.annotate(person.id, field, value)
    except PermissionDenied:
        return None
