"""Roles at a scope, guardrails, and the rules that keep a studio governable (decision 0013).

``Rights`` works out what someone may do somewhere: the studio's member role (or the
newcomer role for a login the studio does not know), their grants at the studio, a project
or anything below it, and what their assignments give (capped). A deactivated person gets
nothing. ``AccessPolicy`` is the policy every local engine uses by default: in ``open`` mode
it allows everything (every change is still attributed), in ``guardrails`` it checks
``Rights`` on every machine ("prevents mistakes, not a lock"), in ``enforced`` local
engines only read (the gateway or server writes). Reads are never blocked.

``Grants`` writes role grants and keeps the rules in the engine, never in a dialog: a
studio keeps one live owner, nobody edits their own grants, you grant only what you hold
there, and only owners make owners or give ``manage_access``. ``recover_owner`` is the
deliberate backdoor for a studio whose owners are all gone: it needs only write access to
the studio folder, is recorded, and shows a banner until another owner acknowledges it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import derived_id
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import (
    CAPABILITIES,
    READ_CAPABILITIES,
    SYNC_PRINCIPAL,
    Principal,
    assignment_capabilities,
    expand,
    live_assignments_any,
)
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.roles import OWNER, Role, lowest_role_with, role_definitions
from tik_manager5.engine.settings import STUDIO_RECORD_ID

if TYPE_CHECKING:
    from tik_manager5.engine import Engine
    from tik_manager5.engine.people import Person
    from tik_manager5.engine.settings import Studio

__all__ = [
    "STUDIO_SCOPE",
    "Rights",
    "AccessPolicy",
    "Grants",
    "Refusal",
    "founder_ids",
    "creator_grant_id",
    "CAPABILITY_WORDS",
]

#: The scope of a studio-wide grant: every project the studio accepted.
STUDIO_SCOPE = STUDIO_RECORD_ID

#: "Not given: read it" (a studio person or engine snapshot a caller did not pass).
_UNSET: Any = object()

#: How a refusal names a capability ("Delete on SQ010 needs Admin").
CAPABILITY_WORDS = {
    "read_meta": "See",
    "read_files": "Open files",
    "write_work_versions": "Save work",
    "publish": "Publish",
    "submit": "Submit",
    "review": "Review",
    "create_structure": "Create, rename or restore structure",
    "delete": "Delete other people's work",
    "delete_nonempty": "Delete published work or structure holding work",
    "promote": "Promote or set live",
    "assign": "Assign people",
    "manage_settings": "Change settings",
    "manage_access": "Change people and roles",
    "manage_integrations": "Change tracker links",
    "create_project": "Create projects",
    "act_for": "Act for someone",
    "configure": "Configure",
}


def founder_ids() -> tuple[str, str]:
    """The founder person's id and their owner grant's id: derived, so two machines making
    the same studio at once write one founder."""
    return derived_id(STUDIO_RECORD_ID, "founder"), derived_id(STUDIO_RECORD_ID, "founder-owner")


def creator_grant_id(project_id: str) -> str:
    """The id of the owner grant a project's creator gets (one per project)."""
    return derived_id(project_id, "creator-owner")


def _mode(values: dict[str, Any]) -> str:
    return str(values.get("mode") or "open")


@dataclass
class Refusal:
    """Why someone may not do something, and who could change that."""

    capability: str
    role: str = ""
    holders: list[str] = field(default_factory=list)
    granters: list[str] = field(default_factory=list)
    where: str = ""
    mode: str = "guardrails"

    def text(self, name: str) -> str:
        words = CAPABILITY_WORDS.get(self.capability, self.capability)
        where = f" on {self.where}" if self.where else ""
        if self.mode == "enforced":
            return (
                f"{words}{where}: this project is enforced, so changes go through the "
                "studio's gateway or server."
            )
        needs = f" needs {self.role}" if self.role else f" needs {self.capability}"
        out = f"{name}: {words}{where}{needs}."
        if self.holders:
            out += f" {self.role or 'Holders'}s: {', '.join(self.holders[:4])}."
        if self.granters:
            out += f" Ask {', '.join(self.granters[:3])}."
        return out + " (Guardrails: prevents mistakes, not a lock.)"


class Rights:
    """What people may do in one project (``engine``) or in a studio alone."""

    def __init__(self, studio: Studio | None, engine: Engine | None = None):
        self.studio = studio if studio is not None and _is_studio(studio) else None
        self.engine = engine
        # person_for's alias and login map, built on the first miss. A Rights lives for one
        # check, one history read or one grants change, so it never outlives what it saw.
        self._alias_map: dict[str, Person] | None = None

    # Sources --------------------------------------------------------------------------
    def _project_id(self) -> str | None:
        return self.engine.ctx.project_id() if self.engine is not None else None

    def _project_values(self, section: str) -> dict[str, Any]:
        from tik_manager5.engine.settings import _annotated

        project_id = self._project_id()
        if project_id is None or self.engine is None:
            return {}
        return _annotated(self.engine, project_id, section)

    def roles(self) -> dict[str, Role]:
        """Every role: the studio's for a studio project (an artist can write the project
        store, so it cannot redefine its own role), else the project's."""
        if self.studio is not None:
            return role_definitions(self.studio.values("roles"))
        return role_definitions(self._project_values("roles"))

    def access(self) -> dict[str, Any]:
        """``newcomer_role`` and ``member_role``: the studio's for a studio project (an
        artist can write the project store, so it cannot give itself more), else the
        project's."""
        from tik_manager5.core import settings as st

        values = {k.key: k.default for k in st.section("access").keys if k.key != "mode"}
        if self.studio is not None:
            values.update(self.studio.values("access"))
        else:
            values.update(self._project_values("access"))
        return values

    def mode(self) -> str:
        if self.engine is not None:
            from tik_manager5.engine.access import mode_for

            return mode_for(self.engine)
        return _mode(self.studio.values("access")) if self.studio is not None else "open"

    def people(self):
        from tik_manager5.engine.people import People

        return People(self.studio) if self.studio is not None else None

    def person_for(self, principal: Principal | str) -> Person | None:
        """The studio person ``principal`` is: by id, or by an alias or login of theirs
        (a bare login, an imported name), deactivated ones included."""
        people = self.people()
        if people is None:
            return None
        pid = principal.id if isinstance(principal, Principal) else str(principal)
        found = people.find(pid)
        if found is not None:
            return found
        if self._alias_map is None:
            alias_map: dict[str, Person] = {}
            for person in people.list():
                for name in (*person.aliases, *person.logins):
                    alias_map.setdefault(name.casefold(), person)  # the first in list order
            self._alias_map = alias_map
        return self._alias_map.get(pid.casefold())

    def _studio_grants(self, person_id: str, studio_engine: Any = _UNSET) -> list[Record]:
        if self.studio is None:
            return []
        engine = self.studio._fresh() if studio_engine is _UNSET else studio_engine
        if engine is None:
            return []
        return [g for g in engine.index.grants_for(person_id) if g.parent_id == STUDIO_RECORD_ID]

    def _project_grants(
        self, ids: Iterable[str], by_principal: dict[str, list[Record]] | None = None
    ) -> list[Record]:
        """The project's live grants of any of ``ids``, grouped by id in ``ids`` order (as
        ``grants_for`` per id would give them), in one pass over the grants, or looked up
        in ``by_principal`` (:meth:`_by_principal`) when the caller has it."""
        if self.engine is None:
            return []
        index = self.engine.index
        order = list(dict.fromkeys(ids))
        if by_principal is not None:
            return [g for pid in order for g in by_principal.get(pid, ())]
        found: dict[str, list[Record]] = {pid: [] for pid in order}
        for grant in index.records("grant"):
            pid = grant.body.get("principal_id")
            if isinstance(pid, str) and pid in found and not index.is_deleted(grant.id):
                found[pid].append(grant)
        return [g for pid in order for g in found[pid]]

    def _by_principal(self) -> tuple[dict[str, list[Record]], dict[str, list[Record]]]:
        """The project's live grants and live assignments by ``principal_id``, each in one
        pass: for evaluating everyone at once, rather than one pass per person. Grants keep
        the index order and assignments the id order (``live_assignments_any``'s)."""
        grants: dict[str, list[Record]] = {}
        assignments: dict[str, list[Record]] = {}
        if self.engine is None:
            return grants, assignments
        index = self.engine.index
        for grant in index.records("grant"):
            pid = grant.body.get("principal_id")
            if isinstance(pid, str) and not index.is_deleted(grant.id):
                grants.setdefault(pid, []).append(grant)
        for record in index.records("assignment"):
            pid = record.body.get("principal_id")
            if not isinstance(pid, str) or index.is_deleted(record.id):
                continue
            task_id = record.parent_id or ""
            if index.find(task_id) is None or index.is_deleted(task_id):
                continue
            assignments.setdefault(pid, []).append(record)
        for found in assignments.values():
            found.sort(key=lambda r: r.id)
        return grants, assignments

    def chain(self, target_id: str | None) -> list[str]:
        if target_id is None or self.engine is None:
            return []
        return list(self.engine.index.lineage(target_id))

    # Evaluation -----------------------------------------------------------------------
    def grant_capabilities(self, grant: Record, roles: dict[str, Role]) -> frozenset[str]:
        caps = set(expand(grant.body.get("capabilities") or ()))
        role = roles.get(str(grant.body.get("role") or ""))
        if role is not None:
            caps |= role.capabilities
        return frozenset(caps)

    def capabilities(self, principal: Principal, target_id: str | None) -> frozenset[str]:
        """Everything ``principal`` holds on ``target_id`` (None: the studio or project as
        a whole), whatever the mode."""
        return self.explain(principal, target_id)[0]

    def granted_scopes(self, principal: Principal) -> set[str]:
        """The scopes ``principal`` was given a role or capabilities on, here or by the
        studio."""
        ids = [principal.id, *principal.aliases]
        person = self.person_for(principal)
        grants = []
        if person is not None:
            ids = [person.id, *ids]
            grants = self._studio_grants(person.id)
        grants += self._project_grants(ids)
        return {str(g.body.get("scope_id")) for g in grants}

    def capabilities_by_target(
        self, principal: Principal
    ) -> Callable[[str | None], frozenset[str]]:
        """:meth:`capabilities` of ``principal`` for one target after another, with what
        does not depend on the target read once."""
        roles, access, person = self.roles(), self.access(), self.person_for(principal)
        studio_engine = self.studio._fresh() if self.studio is not None else None
        by_principal = self._by_principal()
        return lambda target_id: self._explain(
            principal, target_id, roles, access, person, studio_engine, by_principal
        )[0]

    def explain(
        self, principal: Principal, target_id: str | None
    ) -> tuple[frozenset[str], list[str]]:
        """``(capabilities, roles)``: what ``principal`` holds on ``target_id`` and the
        names of the roles that give it (for the chip: "Adam · Lead")."""
        return self._explain(principal, target_id, self.roles(), self.access())

    def _explain(
        self,
        principal: Principal,
        target_id: str | None,
        roles: dict[str, Role],
        access: dict[str, Any],
        person: Person | None = _UNSET,
        studio_engine: Any = _UNSET,
        by_principal: tuple[dict[str, list[Record]], dict[str, list[Record]]] | None = None,
    ) -> tuple[frozenset[str], list[str]]:
        """``explain`` with the roles and access already read, and the studio ``person``,
        studio engine snapshot and project grants and assignments by principal
        (:meth:`_by_principal`) when the caller has them (``holders`` over everyone)."""
        grants_by, assignments_by = by_principal if by_principal is not None else (None, None)
        caps: set[str] = set()
        names: list[str] = []

        def add_role(name: Any) -> None:
            role = roles.get(str(name or ""))
            if role is not None:
                caps.update(role.capabilities)
                if role.name not in names:
                    names.append(role.name)

        if principal.id == SYNC_PRINCIPAL.id:
            add_role("tik-tracker-sync")
            return frozenset(caps), names
        chain = set(self.chain(target_id))
        project_id = self._project_id()
        if person is _UNSET:
            person = self.person_for(principal)
        ids = [principal.id, *principal.aliases]
        if self.studio is not None:
            if person is None:
                add_role(access.get("newcomer_role"))
            elif not person.active:
                return frozenset(), ["inactive"]
            else:
                ids = [person.id, *ids]
                studio_grants = self._studio_grants(person.id, studio_engine)
                # The member role is for people the studio gave no role here: a grant at
                # the studio or on this project replaces it.
                general = any(
                    g.body.get("scope_id") in (STUDIO_SCOPE, project_id) for g in studio_grants
                )
                if not person.restricted and not general:
                    add_role(access.get("member_role"))
                for grant in studio_grants:
                    scope = grant.body.get("scope_id")
                    if (
                        scope == STUDIO_SCOPE
                        or (scope in chain)
                        or (target_id is None and scope is not None and scope == project_id)
                    ):
                        caps.update(self.grant_capabilities(grant, roles))
                        if grant.body.get("role"):
                            add_role(grant.body.get("role"))
        else:
            granted = False
            project = self.engine.index.find(project_id) if project_id else None
            if project is not None and principal.is_me(project.created_by):
                add_role(OWNER)  # a personal project's creator owns it
                granted = True
            for grant in self._project_grants(ids, grants_by):
                scope = grant.body.get("scope_id")
                if scope in chain or (target_id is None and scope == project_id):
                    granted = True
                    caps.update(self.grant_capabilities(grant, roles))
                    if grant.body.get("role"):
                        add_role(grant.body.get("role"))
            if not granted:
                add_role(access.get("newcomer_role"))
        if self.studio is not None:
            for grant in self._project_grants(ids, grants_by):
                # A personal project's grants, or grants written before the studio: they
                # give no more than the assignment cap (the project store is writable).
                if grant.body.get("scope_id") in chain:
                    caps.update(self.grant_capabilities(grant, roles) & _PROJECT_STORE_CAP)
        if self.engine is not None and chain:
            if assignments_by is None:
                assignments = live_assignments_any(self.engine.index, ids)
            else:
                # One principal per assignment, so the ids' lists never overlap.
                assignments = sorted(
                    (a for pid in set(ids) for a in assignments_by.get(pid, ())),
                    key=lambda r: r.id,
                )
            for assignment in assignments:
                if assignment.parent_id in chain:
                    caps.update(assignment_capabilities(assignment))
        return expand(caps), names

    def role_names(self, principal: Principal, target_id: str | None = None) -> list[str]:
        return self.explain(principal, target_id)[1]

    def holders(self, capability: str, target_id: str | None = None) -> list[str]:
        """Names of the live people who hold ``capability`` on ``target_id``."""
        return [p.name for p, caps in self._capabilities_by_person(target_id) if capability in caps]

    def _snapshot(self) -> tuple[Any, ...]:
        """What evaluating everyone reads once: the access settings, the live people, the
        studio engine and the project's grants and assignments by principal."""
        people = self.people()
        everyone = people.list(include_inactive=False) if people is not None else []
        studio_engine = self.studio._fresh() if self.studio is not None else None
        return self.access(), everyone, studio_engine, self._by_principal()

    def _capabilities_by_person(
        self,
        target_id: str | None,
        roles: dict[str, Role] | None = None,
        snapshot: tuple[Any, ...] | None = None,
    ) -> list[tuple[Person, frozenset[str]]]:
        """``(person, capabilities on target_id)`` for each live person, by name: the roles,
        access, studio, grants and assignments read once for everyone rather than once per
        person (or taken from ``snapshot``, :meth:`_snapshot`, to share between calls)."""
        if self.people() is None:
            return []
        roles = roles if roles is not None else self.roles()
        access, everyone, studio_engine, by_principal = snapshot or self._snapshot()
        return [
            (
                person,
                self._explain(
                    person.principal(),
                    target_id,
                    roles,
                    access,
                    person,
                    studio_engine,
                    by_principal,
                )[0],
            )
            for person in everyone
        ]

    def refusal(self, principal: Principal, capability: str, target_id: str | None) -> Refusal:
        roles = self.roles()
        role = lowest_role_with(capability, roles)
        where = ""
        if self.engine is not None and target_id is not None:
            try:
                where = self.engine.index.label(target_id)
            except Exception:  # noqa: BLE001 - a label is only decoration
                where = ""
        everyone = self._capabilities_by_person(target_id, roles)
        granters = [p.name for p, caps in everyone if "manage_access" in caps]
        holders = [p.name for p, caps in everyone if capability in caps] if role is not None else []
        return Refusal(
            capability,
            role.label if role is not None else "",
            holders,
            granters,
            where,
            self.mode(),
        )


#: What a grant in a studio project's own store can give: like an assignment, it sits in
#: a store artists can write.
_PROJECT_STORE_CAP = frozenset(
    {"read_meta", "read_files", "write_work_versions", "submit", "publish", "review"}
)


def _is_studio(studio: Studio) -> bool:
    try:
        return studio.record() is not None
    except Exception:  # noqa: BLE001 - an unreachable studio gives no rights
        return False


class AccessPolicy:
    """The policy of every local engine (decision 0013): the project's access mode decides,
    never the caller. See the module docstring."""

    def __init__(self, engine: Engine | None = None):
        self.engine = engine

    def rights(self) -> Rights:
        from tik_manager5.engine.access import studio_applies

        assert self.engine is not None
        studio = self.engine.studio() if studio_applies(self.engine) else None
        return Rights(studio, self.engine)

    def mode(self) -> str:
        from tik_manager5.engine.access import mode_for

        assert self.engine is not None
        return mode_for(self.engine)

    def allows(self, principal: Principal, capability: str, target_id: str | None) -> bool:
        if capability not in CAPABILITIES:
            return False
        if capability in READ_CAPABILITIES:
            return True  # access never blocks reads
        mode = self.mode()
        if mode == "open":
            return True
        if mode == "enforced":
            return False
        return capability in self.rights().capabilities(principal, target_id)

    def allows_each(self, principal: Principal, capability: str) -> Callable[[str | None], bool]:
        """:meth:`allows` as a check of one target after another: the access mode and the
        principal's rights are worked out once, so it is made for one read and dropped."""
        if capability not in CAPABILITIES:
            return lambda target_id: False
        if capability in READ_CAPABILITIES:
            return lambda target_id: True
        mode = self.mode()
        if mode in ("open", "enforced"):
            return lambda target_id: mode == "open"
        held = self.rights().capabilities_by_target(principal)
        return lambda target_id: capability in held(target_id)

    def refusal_text(self, principal: Principal, capability: str, target_id: str | None) -> str:
        return self.rights().refusal(principal, capability, target_id).text(principal.display_name)


# Writing grants ----------------------------------------------------------------------------
class Grants:
    """Role grants of one studio (``studio``) or, for a personal project, of one project
    (``engine``), written as the studio's or engine's principal."""

    def __init__(self, studio: Studio | None = None, engine: Engine | None = None):
        if studio is None and engine is None:
            raise ValueError("grants belong to a studio or a project")
        self.studio = studio
        self.engine = engine

    # Where they live --------------------------------------------------------------------
    @property
    def in_studio(self) -> bool:
        return self.studio is not None

    def actor(self) -> Principal:
        return self.studio.principal if self.studio is not None else self.engine.principal

    def rights(self, project_engine: Engine | None = None) -> Rights:
        return Rights(self.studio, project_engine or self.engine)

    def _engine(self) -> Engine:
        if self.studio is not None:
            engine = self.studio._fresh(force=True)
            if engine is None:
                self.studio._require()
            assert engine is not None
            return engine
        assert self.engine is not None
        self.engine.refresh()
        return self.engine

    def _parent(self) -> str:
        if self.studio is not None:
            return STUDIO_RECORD_ID
        project_id = self.engine.ctx.project_id()
        if project_id is None:
            raise WrongKind("this store has no project to hold grants")
        return project_id

    def list(self, *, project_id: str | None = None, live: bool = True) -> list[Record]:
        """Grants here, oldest first; with ``project_id``, studio-wide ones and that
        project's."""
        engine = self._engine()
        parent = self._parent()
        out = []
        for grant in engine.index.records("grant"):
            if grant.parent_id != parent:
                continue
            if live and engine.index.is_deleted(grant.id):
                continue
            if project_id is not None and self.in_studio:
                scope = grant.body.get("scope_id")
                if scope != STUDIO_SCOPE and grant.body.get("project_id") != project_id:
                    continue
            out.append(grant)
        return sorted(out, key=lambda g: g.id)

    def owners(self) -> list[str]:
        """Principal ids holding a live owner grant at the top scope (the studio, or the
        personal project, whose creator owns it too), deactivated people left out."""
        top = STUDIO_SCOPE if self.in_studio else self._parent()
        rights = self.rights()
        out = []
        if not self.in_studio:
            project = self._engine().index.find(top)
            if project is not None:
                out.append(project.created_by)
        for grant in self.list():
            if grant.body.get("role") != OWNER or grant.body.get("scope_id") != top:
                continue
            pid = str(grant.body.get("principal_id"))
            person = rights.person_for(pid) if self.in_studio else None
            if self.in_studio and (person is None or not person.active):
                continue
            out.append(pid)
        return list(dict.fromkeys(out))

    # Rules --------------------------------------------------------------------------------
    def _me(self) -> str:
        actor = self.actor()
        if self.in_studio:
            person = self.rights().person_for(actor)
            if person is not None:
                return person.id
        return actor.id

    def _is_me(self, principal_id: str) -> bool:
        actor = self.actor()
        if principal_id in (self._me(), actor.id, *actor.aliases):
            return True
        return False

    def _mode(self) -> str:
        if self.in_studio:
            return _mode(self.studio.values("access"))
        from tik_manager5.engine.access import mode_for

        return mode_for(self.engine)

    def _holds(self, scope_id: str, project_engine: Engine | None) -> frozenset[str]:
        rights = self.rights(project_engine)
        target = None if scope_id in (STUDIO_SCOPE,) else scope_id
        if target is not None and rights.engine is None:
            target = None
        return rights.capabilities(self.actor(), target)

    def _is_owner(self) -> bool:
        # A personal project's creator may be named by a login that is now an alias (the
        # same person acting under their studio person id), as Rights counts them.
        me = self._me()
        actor = self.actor()
        return any(o == me or actor.is_me(o) for o in self.owners())

    def check_can_grant(
        self,
        principal_id: str,
        role: str | None,
        capabilities: Iterable[str],
        scope_id: str,
        project_engine: Engine | None = None,
    ) -> None:
        """Refuse a self-edit, or granting more than the actor holds there."""
        if self._is_me(principal_id):
            raise PermissionDenied("nobody changes their own role or grants: ask another owner")
        roles = self.rights(project_engine).roles()
        wanted = set(expand(capabilities))
        if role:
            found = roles.get(role)
            if found is None:
                raise ValueError(f"unknown role {role!r}: one of {', '.join(roles)}")
            wanted |= found.capabilities
        mode = self._mode()
        if mode == "open" and not self.owners():
            return  # nobody owns it yet: everyone may set it up
        held = self._holds(scope_id, project_engine)
        if mode != "open" and "manage_access" not in held:
            raise PermissionDenied(
                f"{self.actor().display_name} may not change people and roles here: it needs "
                "Admin. Ask an owner."
            )
        if role == OWNER or "manage_access" in wanted:
            if not self._is_owner():
                raise PermissionDenied(
                    "only an owner makes owners or gives Change people and roles"
                )
        missing = sorted(wanted - set(held) - {"configure"})
        if mode != "open" and missing:
            raise PermissionDenied(
                f"{self.actor().display_name} cannot give what they do not hold here: "
                f"{', '.join(missing)}"
            )

    def _check_keeps_an_owner(self, removing: Record) -> None:
        top = STUDIO_SCOPE if self.in_studio else self._parent()
        if removing.body.get("role") != OWNER or removing.body.get("scope_id") != top:
            return
        owners = set(self.owners())
        left = [
            g
            for g in self.list()
            if g.id != removing.id
            and g.body.get("role") == OWNER
            and g.body.get("scope_id") == top
            and str(g.body.get("principal_id")) in owners
        ]
        if not left and not self.in_studio:
            # A personal project's creator owns it through ``created_by``, not a grant.
            project = self._engine().index.find(top)
            if (
                project is not None
                and project.created_by in owners
                and project.created_by != str(removing.body.get("principal_id"))
            ):
                return
        if not left:
            raise PermissionDenied("that would leave no owner: make someone else owner first")

    # Writing ------------------------------------------------------------------------------
    def _write_grant(self, body: dict[str, Any], *, id: str | None = None) -> Record:  # noqa: A002
        engine = self._engine()
        record = Record.new("grant", self._parent(), self.actor().id, body, id=id)
        if self.studio is not None:
            return self.studio._write(engine, record)
        return engine.ctx.write(record)

    def _revoke(self, grant: Record) -> Record:
        if self.studio is not None:
            return self.studio.annotate(grant.id, "deleted", True)
        return self.engine.projects.annotate(
            self.engine.principal, grant.id, "deleted", True, action="create_grant"
        )

    def set_role(
        self,
        principal_id: str,
        role: str | None,
        *,
        scope_id: str | None = None,
        project_id: str | None = None,
        project_engine: Engine | None = None,
        capabilities: Iterable[str] = (),
    ) -> Record | None:
        """Give ``principal_id`` ``role`` at ``scope_id`` (default: the studio, or the
        personal project) in one call: the new grant, then the old ones there revoked.
        A None role only revokes."""
        caps = sorted(set(capabilities))
        unknown = set(caps) - CAPABILITIES
        if unknown:
            raise ValueError(f"unknown capabilities {sorted(unknown)}")
        top = STUDIO_SCOPE if self.in_studio else self._parent()
        scope_id = scope_id or top
        project_engine = project_engine or (self.engine if not self.in_studio else None)
        if self.in_studio:
            self._check_person(principal_id)
            if scope_id != STUDIO_SCOPE:
                if project_engine is None:
                    raise ValueError("a grant inside a project needs that project open")
                project_id = project_id or project_engine.ctx.project_id()
                if project_id not in project_engine.index.lineage(scope_id):
                    raise ValueError(f"scope {scope_id} is not inside project {project_id}")
        elif project_engine is not None and self._parent() not in project_engine.index.lineage(
            scope_id
        ):
            raise ValueError(f"scope {scope_id} is not inside this project")
        old = [
            g
            for g in self.list()
            if g.body.get("principal_id") == principal_id and g.body.get("scope_id") == scope_id
        ]
        if role is None and not caps:
            if not old:
                raise ValueError("there is no grant there to revoke")
            for grant in old:
                self.revoke(grant.id, project_engine=project_engine)
            return None
        self.check_can_grant(principal_id, role, caps, scope_id, project_engine)
        for grant in old:
            if role != OWNER:
                self._check_keeps_an_owner(grant)
        body: dict[str, Any] = {"principal_id": principal_id, "scope_id": scope_id}
        if role:
            body["role"] = role
        if caps:
            body["capabilities"] = caps
        if project_id and scope_id != STUDIO_SCOPE:
            body["project_id"] = project_id
        record = self._write_grant(body)
        for grant in old:
            self._revoke(grant)
        self._expire()
        return record

    def revoke(self, grant_id: str, *, project_engine: Engine | None = None) -> Record:
        engine = self._engine()
        grant = engine.index.find(grant_id)
        if grant is None or grant.kind != "grant" or grant.parent_id != self._parent():
            raise WrongKind(f"{grant_id} is not a grant here")
        principal_id = str(grant.body.get("principal_id"))
        scope = str(grant.body.get("scope_id"))
        if self._is_me(principal_id):
            raise PermissionDenied("nobody changes their own role or grants: ask another owner")
        if self._mode() != "open" or self.owners():
            held = self._holds(scope, project_engine)
            if self._mode() != "open" and "manage_access" not in held:
                raise PermissionDenied(
                    f"{self.actor().display_name} may not change people and roles here"
                )
            caps = self.rights(project_engine).grant_capabilities(
                grant, self.rights(project_engine).roles()
            )
            if (grant.body.get("role") == OWNER or "manage_access" in caps) and not (
                self._is_owner() or self._mode() == "open"
            ):
                raise PermissionDenied("only an owner removes an owner or an admin")
        self._check_keeps_an_owner(grant)
        record = self._revoke(grant)
        self._expire()
        return record

    def _check_person(self, principal_id: str) -> None:
        person = self.rights().person_for(principal_id)
        if person is None:
            raise WrongKind(f"{principal_id} is not a person of {self.studio.name}")
        if not person.active:
            raise PermissionDenied(f"{person.display_name} is deactivated: reactivate them first")

    def _expire(self) -> None:
        if self.studio is not None:
            self.studio.expire()

    # Owners -------------------------------------------------------------------------------
    def grant_owner(
        self,
        principal_id: str,
        *,
        id: str | None = None,  # noqa: A002
        project_id: str | None = None,
        **extra: Any,
    ) -> Record:
        """An owner grant without the rules: the founder of a studio (at the studio), the
        creator of a project (``project_id``: at that project). ``id`` is derived, so a
        racing creator writes one grant."""
        top = STUDIO_SCOPE if self.in_studio else self._parent()
        body = {"principal_id": principal_id, "scope_id": project_id or top, "role": OWNER}
        if project_id and self.in_studio:
            body["project_id"] = project_id
        body.update(extra)
        engine = self._engine()
        if id is not None and engine.index.find(id) is not None:
            return engine.index.find(id)
        record = self._write_grant(body, id=id)
        self._expire()
        return record

    def recover_owner(self, principal_id: str, reason: str, *, login: str, host: str) -> Record:
        """``tik studio recover-owner``: an owner grant for ``principal_id`` when every
        owner is gone. It skips the rules (it needs only write access to the studio folder),
        so it is recorded with who ran it and why, and a banner stays until another owner
        acknowledges it."""
        reason = str(reason or "").strip()
        if not reason:
            raise ValueError("say why the owner is recovered")
        if self.in_studio:
            self._check_person(principal_id)
        return self.grant_owner(
            principal_id, recovery={"os_login": login, "host": host, "reason": reason}
        )

    def recoveries(self) -> list[Record]:
        """Recovery owner grants no other owner has acknowledged yet (the red banner)."""
        engine = self._engine()
        return [
            g
            for g in self.list()
            if isinstance(g.body.get("recovery"), dict)
            and engine.index.value(g.id, "acknowledged") is not True
        ]

    def acknowledge(self, grant_id: str) -> Record:
        engine = self._engine()
        grant = engine.index.find(grant_id)
        if grant is None or not isinstance(grant.body.get("recovery"), dict):
            raise WrongKind(f"{grant_id} is not a recovered owner grant")
        if self._is_me(str(grant.body.get("principal_id"))):
            raise PermissionDenied("another owner acknowledges a recovery, not the recovered")
        if not self._is_owner():
            raise PermissionDenied("only an owner acknowledges a recovery")
        if self.studio is not None:
            return self.studio.annotate(grant_id, "acknowledged", True, reserved=True)
        return self.engine.projects.annotate(
            self.engine.principal, grant_id, "acknowledged", True, reserved=True
        )


def grant_dict(
    grant: Record, rights: Rights, index=None, *, roles: dict[str, Role] | None = None
) -> dict[str, Any]:
    """A grant as clients show it. ``roles``: ``rights.roles()`` read once by a caller
    listing many grants."""
    person = rights.person_for(str(grant.body.get("principal_id")))
    scope = grant.body.get("scope_id")
    where = "Studio"
    if scope != STUDIO_SCOPE:
        # Without the project's index the place cannot be named, only told apart.
        where = "A project"
        if index is not None:
            try:
                where = index.label(scope)
            except Exception:  # noqa: BLE001
                where = str(scope)
    roles = roles if roles is not None else rights.roles()
    role = roles.get(str(grant.body.get("role") or ""))
    return {
        "id": grant.id,
        "principal_id": grant.body.get("principal_id"),
        "name": person.display_name if person is not None else grant.body.get("principal_id"),
        "role": grant.body.get("role"),
        "role_label": role.label if role is not None else grant.body.get("role"),
        "capabilities": list(grant.body.get("capabilities") or []),
        "scope_id": scope,
        "project_id": grant.body.get("project_id"),
        "where": where,
        "recovery": grant.body.get("recovery"),
        "created_by": grant.created_by,
    }


#: What a change can take away: every capability but reading.
_WRITE_CAPABILITIES = sorted(CAPABILITIES - READ_CAPABILITIES - {"configure"})


def preview_losses(
    rights: Rights,
    *,
    mode: str | None = None,
    role: str | None = None,
    capabilities: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Who would lose what (decision 0013): switching to ``mode``, or giving ``role`` these
    ``capabilities``. One ``{id, name, lost}`` per person who loses anything."""
    from dataclasses import replace

    people = rights.people()
    if people is None:
        return []
    project_id = rights._project_id()
    current_mode = rights.mode()
    after_roles = None
    if role is not None and capabilities is not None:
        roles = dict(rights.roles())
        base = roles.get(role)
        if base is None:
            raise ValueError(f"unknown role {role!r}")
        if role == OWNER:
            raise ValueError("the owner role holds everything and cannot be changed")
        roles[role] = replace(base, capabilities=expand(c for c in capabilities))
        after_roles = roles
    new_mode = mode or current_mode
    # Everyone evaluated at once, before and after, over one read of the studio and of the
    # project's grants and assignments (not two full reads per person).
    snapshot = rights._snapshot()
    everyone = snapshot[1]
    caps_before: dict[str, frozenset[str]] = {}
    caps_after: dict[str, frozenset[str]] = {}
    if current_mode != "open":
        caps_before = {
            p.id: c for p, c in rights._capabilities_by_person(project_id, None, snapshot)
        }
    if new_mode not in ("open", "enforced"):
        if after_roles is None and current_mode != "open":
            caps_after = caps_before
        else:
            caps_after = {
                p.id: c
                for p, c in rights._capabilities_by_person(project_id, after_roles, snapshot)
            }
    out = []
    for person in everyone:
        before = set(_WRITE_CAPABILITIES) if current_mode == "open" else set(caps_before[person.id])
        if new_mode == "open":
            after = set(_WRITE_CAPABILITIES)
        elif new_mode == "enforced":
            after = set()
        else:
            after = set(caps_after[person.id])
        lost = sorted((before - after) & set(_WRITE_CAPABILITIES))
        if lost:
            out.append({"id": person.id, "name": person.name, "lost": lost})
    return out
