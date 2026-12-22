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
    role_label,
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
    """The studio a people call works on, written as the person this login is there: a
    studio change is never written as the sidecar's requested ``--principal`` (0013)."""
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
    "access mode with its fixed label, the chip text every client shows, and (for an open "
    "project) ``names``: how to show each author id, alias or TM4 user (TM5-126).",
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
            role = role_label(engine)
            authors = _author_names(engine)
    else:
        authors = {}
        studio = studio_for(api, p)
        mode = "open"
        if studio is not None and studio.record() is not None:
            mode = str(studio.values("access").get("mode") or "open")
        identity = None if api.trusted else resolve(studio, mode=mode, host=api.host)
        principal = identity.principal if identity is not None else api.principal
        chip = principal.display_name
        role = ""
        if studio is not None and studio.record() is not None:
            from tik_manager5.engine.grants import Rights

            rights = Rights(studio)
            names = rights.role_names(principal)
            roles = rights.roles()
            if names:
                best = max(names, key=lambda n: len(roles[n].capabilities) if n in roles else 0)
                role = roles[best].label if best in roles else best
    status = studio.status() if studio is not None else None
    return {
        "principal": {"id": principal.id, "name": principal.name, "type": principal.type},
        "identity": identity.to_dict() if identity is not None else None,
        "studio": status,
        "mode": mode,
        "mode_label": MODE_LABELS.get(mode, mode),
        "role": role,
        "chip": chip,
        "names": authors,
    }


def _author_names(engine) -> dict[str, str]:
    from tik_manager5.engine.tm4_commons import author_names

    try:
        return author_names(engine)
    except Exception:  # noqa: BLE001 - names are a nicety; ids still show
        return {}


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
        Param("name", "string", description="Their name, such as Adam Young."),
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
        Param("login", "string", description="An OS login, such as adam or studiox\\adam."),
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


# Roles and grants (TM5-124) ----------------------------------------------------------------
#: Hub actions that follow TM4's owner rules: the action depends on the record.
_OWNER_ACTIONS = ("delete", "restore", "rename", "note", "purge")


def _action_for(engine, action: str, target_id: str | None) -> str:
    """The engine action a hub action needs on ``target_id`` (owner rules included)."""
    from tik_manager5.engine.deletion import delete_action, rename_action

    if action not in _OWNER_ACTIONS or target_id is None:
        return action
    target = engine.index.find(target_id)
    if target is None:
        return "read"
    if action == "purge":
        from tik_manager5.engine.purge import purge_action

        return purge_action(engine.index, engine.principal, target)
    if action in ("delete", "restore"):
        if target.kind in ("grant", "principal"):
            return "create_grant"
        found = delete_action(engine.index, engine.principal, target, restoring=action == "restore")
        return found or "annotate.deleted"
    if action == "rename":
        return rename_action(engine.principal, target) or "annotate.label"
    author = target.body.get("author") or target.created_by
    if target.kind in ("work_version", "publish_version") and engine.principal.is_me(author):
        return "note_own"
    return "annotate.note"


@method(
    "access.can",
    "Whether the person acting in the open project may do each action on each record, and "
    "if not why, the role that would allow it and who can grant it: the hub greys out "
    "actions before anyone clicks. Actions are engine actions (publish, create_task, "
    "annotate.status, ...) or delete, restore, rename and note, which follow TM4's owner "
    "rules.",
    (
        Param("handle", "string", description="The open project's handle."),
        Param("checks", "array", description="{action, target_id} objects."),
    ),
    result="{results: {action, target_id, allowed, reason, role, granters}[]}",
)
def _can(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.auth import capability_for

    project = api.project(p["handle"])
    results = []
    with project.lock:
        engine = project.engine
        engine.refresh()
        locked = engine.read_only_reason()
        policy = engine.ctx.policy
        for check in p["checks"]:
            if not isinstance(check, dict) or "action" not in check:
                raise InvalidParams("each check is {action, target_id}")
            target_id = check.get("target_id")
            try:
                action = _action_for(engine, str(check["action"]), target_id)
                capability = capability_for(action)
            except ValueError as exc:
                raise InvalidParams(str(exc)) from None
            out = {
                "action": check["action"],
                "target_id": target_id,
                "capability": capability,
                "allowed": True,
                "reason": "",
                "role": "",
                "granters": [],
            }
            if locked and capability not in ("read_meta", "read_files"):
                out.update(allowed=False, reason=locked)
            elif not policy.allows(engine.principal, capability, target_id):
                out["allowed"] = False
                rights = getattr(policy, "rights", None)
                if rights is not None:
                    refusal = rights().refusal(engine.principal, capability, target_id)
                    out.update(
                        reason=refusal.text(engine.principal.display_name),
                        role=refusal.role,
                        granters=refusal.granters,
                    )
                else:
                    out["reason"] = f"needs {capability}"
            results.append(out)
    return {"results": results}


def _grants_for(api: SidecarApi, p: dict[str, Any]):
    """``(Grants, project engine or None)`` for a call: the studio's grants, or a personal
    project's own."""
    from tik_manager5.engine.access import studio_applies
    from tik_manager5.engine.grants import Grants

    engine = api.project(p["handle"]).engine if p.get("handle") else None
    if engine is not None and not studio_applies(engine):
        return Grants(engine=engine), engine
    return Grants(acting_studio(api, p)), engine


def _grants_result(grants, engine) -> dict[str, Any]:
    from tik_manager5.engine.grants import grant_dict

    rights = grants.rights(engine)
    project_id = engine.ctx.project_id() if engine is not None else None
    index = engine.index if engine is not None else None
    listed = grants.list(project_id=project_id)
    roles = rights.roles()  # once for every grant listed
    return {
        "grants": [grant_dict(g, rights, index, roles=roles) for g in listed],
        "owners": grants.owners(),
        "recoveries": [grant_dict(g, rights, index, roles=roles) for g in grants.recoveries()],
        "roles": [r.to_dict() for r in roles.values()],
        "mode": rights.mode(),
    }


@method(
    "grants.list",
    "The role grants that apply here (the studio's, and the open project's), the owners, "
    "unacknowledged owner recoveries (a red banner), every role and the access mode.",
    HANDLE_OR_STUDIO,
    result="{grants: Grant[], owners: Id[], recoveries: Grant[], roles: Role[], mode}",
)
def _grants_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    grants, engine = _grants_for(api, p)
    return _grants_result(grants, engine)


@method(
    "grants.set_role",
    "Give a person a role at a scope in one call (the new grant, the old one there revoked): "
    "the open project (or the studio without one), or a subproject, task or category of it "
    "('Lead on Shots/SQ010'). A null role only revokes. Refused for yourself, for more than "
    "you hold there, for owner or admin unless you are an owner, and when it would leave "
    "no owner.",
    (
        *HANDLE_OR_STUDIO,
        Param("principal_id", "string", description="The person."),
        Param("role", "string", nullable=True, description="A role name, or null."),
        Param("scope_id", "string", required=False, nullable=True),
    ),
    result="{grant: Grant | null} & grants.list",
)
def _grants_set_role(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.grants import grant_dict

    grants, engine = _grants_for(api, p)
    scope = p["scope_id"] or (engine.ctx.project_id() if engine is not None else None)
    record = grants.set_role(p["principal_id"], p["role"], scope_id=scope, project_engine=engine)
    out = _grants_result(grants, engine)
    index = engine.index if engine is not None else None
    out["grant"] = grant_dict(record, grants.rights(engine), index) if record else None
    return out


@method(
    "grants.revoke",
    "Revoke one grant (a deleted annotation, kept in its history).",
    (*HANDLE_OR_STUDIO, Param("id", "string", description="The grant.")),
    result="grants.list",
)
def _grants_revoke(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    grants, engine = _grants_for(api, p)
    grants.revoke(p["id"], project_engine=engine)
    return _grants_result(grants, engine)


@method(
    "grants.acknowledge",
    "Another owner acknowledges an owner recovery (tik studio recover-owner): its banner "
    "goes away.",
    (*HANDLE_OR_STUDIO, Param("id", "string", description="The recovered owner grant.")),
    result="grants.list",
)
def _grants_acknowledge(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    grants, engine = _grants_for(api, p)
    grants.acknowledge(p["id"])
    return _grants_result(grants, engine)


@method(
    "access.preview",
    "Who would lose what before a change: switching the access mode, or changing a role's "
    "capabilities. Nothing is written.",
    (
        *HANDLE_OR_STUDIO,
        Param(
            "mode", "string", required=False, nullable=True, enum=("open", "guardrails", "enforced")
        ),
        Param("role", "string", required=False, nullable=True),
        Param("capabilities", "array", required=False, nullable=True),
    ),
    result="{losses: {id, name, lost: string[]}[]}",
)
def _preview(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.grants import preview_losses

    grants, engine = _grants_for(api, p)
    return {
        "losses": preview_losses(
            grants.rights(engine), mode=p["mode"], role=p["role"], capabilities=p["capabilities"]
        )
    }


# Plugin approval (TM5-125) ------------------------------------------------------------------
@method(
    "studio.plugins",
    "Every studio plugin file (and the open project's) with its sha256 and whether the studio "
    "approved it: outside access mode open only approved ones are imported. changed: an "
    "earlier version of the file was approved.",
    HANDLE_OR_STUDIO,
    result="{required, files: PluginFile[], approved: Approval[]}",
)
def _studio_plugins(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.plugin_approval import plugin_status

    studio = acting_studio(api, p)
    root = api.project(p["handle"]).engine.project_root if p.get("handle") else None
    return plugin_status(studio, root)


@method(
    "studio.approve_plugins",
    "Approve plugin files by sha256 (each {sha256, file, scope}, as studio.plugins lists "
    "them), or with revoke take approvals back. Needs manage_integrations (Admin).",
    (
        *HANDLE_OR_STUDIO,
        Param("files", "array", required=False, default=[], description="{sha256, file, scope}"),
        Param("revoke", "array", required=False, default=[], description="sha256 to revoke"),
    ),
    result="studio.plugins",
)
def _studio_approve_plugins(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine import plugin_approval

    studio = acting_studio(api, p)
    for sha in p["revoke"] or []:
        plugin_approval.revoke(studio, str(sha))
    plugin_approval.approve(studio, list(p["files"] or []))
    root = api.project(p["handle"]).engine.project_root if p.get("handle") else None
    return plugin_approval.plugin_status(studio, root)


# History (TM5-125) --------------------------------------------------------------------------
@method(
    "records.history",
    "Who changed what on a record and from which machine: its creation, then every change "
    "(each a write-once annotation) in causal order, never by wall clock across machines. "
    "concurrent marks changes nothing orders against another; current the value in force; "
    "identity who really wrote it when acting for someone.",
    (
        Param("handle", "string", description="An open project."),
        Param("record_id", "id"),
    ),
    result="{history: HistoryEntry[]}",
)
def _records_history(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project = api.project(p["handle"])
    with project.lock:
        project.engine.refresh()
        return {"history": project.engine.history(p["record_id"])}
