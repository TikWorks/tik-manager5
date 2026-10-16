"""``access.*`` and ``principals.*`` sidecar methods: who acts, and the studio's people.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. Decision 0013; ``tik_manager5.engine.identity`` and ``tik_manager5.engine.people``.
The studio a call works on is the open project's (``handle``), else ``folder``, else the
user's studio folder.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.engine.access import (
    MODE_LABELS,
    mode_for,
    request_access,
    seen_not_in_studio,
)
from tik_manager5.engine.identity import resolve
from tik_manager5.engine.people import People
from tik_manager5.engine.settings import Studio
from tik_manager5.sidecar.api import Param, SidecarApi, method
from tik_manager5.sidecar.errors import InvalidParams
from tik_manager5.sidecar.studios import studio_for

HANDLE_OR_STUDIO = (
    Param("handle", "string", required=False, nullable=True, description="An open project."),
    Param(
        "folder",
        "string",
        required=False,
        nullable=True,
        description="A studio folder, when no project is open.",
    ),
)
PERSON = Param("id", "string", description="The person's id.")


def acting_studio(api: SidecarApi, p: dict[str, Any]) -> Studio:
    """The studio a people call works on, written as the person this login is there."""
    if p.get("handle"):
        studio = api.project(p["handle"]).engine.studio()
    else:
        studio = studio_for(api, p)
    if studio is None or studio.record() is None:
        raise InvalidParams("there is no studio here: make one first (studio.init)")
    if api.trusted:
        principal = api.principal
    else:
        mode = str(studio.values("access").get("mode") or "open")
        principal = resolve(studio, mode=mode, host=api.host).principal
    return Studio(studio.folder, principal, host=api.host, max_age=0)


def _people(api: SidecarApi, p: dict[str, Any]) -> People:
    return People(acting_studio(api, p))


@method(
    "access.whoami",
    "Who acts here and how they were found (a studio person by login, a newcomer, the "
    "login for a personal project, or a request the access mode honoured), the studio, the "
    "access mode with its fixed label, and the chip text every client shows.",
    (Param("handle", "string", required=False, nullable=True, description="An open project."),),
    result="Whoami",
)
def _whoami(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    if p.get("handle"):
        project = api.project(p["handle"])
        with project.lock:
            engine = project.engine
            identity = getattr(engine, "identity", None)
            studio = engine.studio()
            mode = mode_for(engine)
            principal = engine.principal
            chip = engine.chip()
    else:
        studio = studio_for(api, p)
        mode = "open"
        if studio is not None and studio.record() is not None:
            mode = str(studio.values("access").get("mode") or "open")
        identity = None if api.trusted else resolve(studio, mode=mode, host=api.host)
        principal = identity.principal if identity is not None else api.principal
        chip = principal.display_name
    status = studio.status() if studio is not None else None
    return {
        "principal": {"id": principal.id, "name": principal.name, "type": principal.type},
        "identity": identity.to_dict() if identity is not None else None,
        "studio": status,
        "mode": mode,
        "mode_label": MODE_LABELS.get(mode, mode),
        "chip": chip,
    }


@method(
    "access.request",
    "A newcomer asks the studio's owners for access to the open project (Request access): "
    "an advisory note in the project, shown on the People page.",
    (
        Param("handle", "string", description="The open project's handle."),
        Param("message", "string", required=False, default="", description="Why, briefly."),
    ),
    result="{requested: true}",
)
def _request(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project = api.project(p["handle"])
    with project.lock:
        request_access(project.engine, p["message"])
    return {"requested": True}


@method(
    "principals.seen",
    "Who works in the open project but is not a person of its studio: access requests "
    "first, then the logins records were written by.",
    (Param("handle", "string", description="The open project's handle."),),
    result="{seen: Seen[]}",
)
def _seen(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project = api.project(p["handle"])
    with project.lock:
        return {"seen": seen_not_in_studio(project.engine)}


@method(
    "principals.list",
    "The studio's people, by name (inactive ones last).",
    HANDLE_OR_STUDIO,
    result="{people: Person[]}",
)
def _list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    if p.get("handle"):
        studio = api.project(p["handle"]).engine.studio()
    else:
        studio = studio_for(api, p)
    people = People(studio).list() if studio is not None else []
    return {"people": [person.to_dict() for person in people]}


@method(
    "principals.create",
    "Add a person to the studio: a principal record with a new id, their OS logins, email "
    "and initials. Names and logins are unique (NameCollision).",
    (
        *HANDLE_OR_STUDIO,
        Param("name", "string", description="Their name, such as Anil Yilmaz."),
        Param("logins", "array", required=False, default=[], description="OS logins."),
        Param("email", "string", required=False, default=""),
        Param("initials", "string", required=False, default=""),
        Param(
            "principal_type",
            "string",
            required=False,
            default="user",
            enum=("user", "service", "external"),
        ),
    ),
    result="Person",
)
def _create(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    person = _people(api, p).add(
        p["name"],
        logins=p["logins"] or (),
        email=p["email"],
        initials=p["initials"],
        principal_type=p["principal_type"],
    )
    return person.to_dict()


@method(
    "principals.update",
    "Change a person: name (a rename), email, initials or restricted. Only what is given changes.",
    (
        *HANDLE_OR_STUDIO,
        PERSON,
        Param("name", "string", required=False, nullable=True),
        Param("email", "string", required=False, nullable=True),
        Param("initials", "string", required=False, nullable=True),
        Param("restricted", "boolean", required=False, nullable=True),
    ),
    result="Person",
)
def _update(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    people = _people(api, p)
    person = people.get(p["id"])
    if p["name"] is not None and p["name"] != person.name:
        person = people.rename(p["id"], p["name"])
    if p["email"] is not None and p["email"] != person.email:
        person = people.set_email(p["id"], p["email"])
    if p["initials"] is not None and p["initials"] != person.initials:
        person = people.set_initials(p["id"], p["initials"])
    if p["restricted"] is not None and p["restricted"] != person.restricted:
        person = people.set_restricted(p["id"], p["restricted"])
    return person.to_dict()


@method(
    "principals.bind_login",
    "Bind an OS login to a person (Bind to existing person): that login acts as them on "
    "every machine. With unbind, take it away.",
    (
        *HANDLE_OR_STUDIO,
        PERSON,
        Param("login", "string", description="An OS login, such as anil or studiox\\anil."),
        Param("unbind", "boolean", required=False, default=False),
    ),
    result="Person",
)
def _bind_login(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    people = _people(api, p)
    if p["unbind"]:
        return people.unbind_login(p["id"], p["login"]).to_dict()
    return people.bind_login(p["id"], p["login"]).to_dict()


@method(
    "principals.deactivate",
    "Deactivate a person who left (a deleted annotation): their records stay theirs and "
    "read 'Name (inactive)'. With reactivate, bring them back.",
    (*HANDLE_OR_STUDIO, PERSON, Param("reactivate", "boolean", required=False, default=False)),
    result="Person",
)
def _deactivate(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    people = _people(api, p)
    if p["reactivate"]:
        return people.reactivate(p["id"]).to_dict()
    return people.deactivate(p["id"]).to_dict()
