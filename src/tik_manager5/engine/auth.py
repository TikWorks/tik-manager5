"""Principals, capabilities and ``authorize()``.

Every engine operation calls ``authorize()`` before it touches the store. In
solo and plain-share mode the policy is ``AllowAllPolicy``: anyone who can reach
the share can already write to it, so checks there would be theatre. The
gateway and server enforce ``GrantPolicy``, which evaluates ``grant`` records and
the grants ``assignment`` records derive. The gateway serves external seats through
``tik_manager5.engine.seats.SeatPolicy``, a narrower ``GrantPolicy`` (decision 0007).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import is_id
from tik_manager5.core.machine import host_name

if TYPE_CHECKING:
    from tik_manager5.cache.local import LocalCache
    from tik_manager5.core.records import Record
    from tik_manager5.engine.index import IndexPort
    from tik_manager5.engine.roles import Role
    from tik_manager5.store.port import StorePort

__all__ = [
    "CAPABILITIES",
    "READ_CAPABILITIES",
    "PRINCIPAL_TYPES",
    "ACTIONS",
    "Principal",
    "is_me",
    "Policy",
    "AllowAllPolicy",
    "GrantPolicy",
    "capability_for",
    "authorize",
    "actor_for",
    "ASSIGNMENT_CAPABILITIES",
    "ASSIGNMENT_CAPABILITY_CAP",
    "CONFIGURE_GROUP",
    "assignment_capabilities",
    "expand",
    "live_assignments",
    "live_assignments_any",
    "SYNC_PRINCIPAL",
]

#: The admin group (decision 0013): what ``configure`` meant before it was split. A grant
#: or role that lists ``configure`` holds all of them, so older grants keep their meaning.
CONFIGURE_GROUP = frozenset(
    {
        "create_structure",  # create, rename, restore subprojects, tasks and categories
        "delete",  # other people's works and work versions
        "delete_nonempty",  # structure holding work, publishes, publish versions, purge
        "promote",  # promote and set live
        "assign",  # assign people to tasks
        "manage_settings",
        "manage_access",  # people, grants, roles, the access mode
        "manage_integrations",  # production trackers
        "create_project",
    }
)

CAPABILITIES = frozenset(
    {
        "read_meta",
        "read_files",
        "write_work_versions",
        "publish",
        "submit",
        "review",
        "configure",
        "act_for",  # a service (the farm) acting for a person
        *CONFIGURE_GROUP,
    }
)

#: What reading needs: allowed even in a read-only project.
READ_CAPABILITIES = frozenset({"read_meta", "read_files"})

#: What an assignment grants on its task when it names no capabilities: an external seat
#: reads, saves work versions and submits publishes to the studio's inbox (decision 0007).
ASSIGNMENT_CAPABILITIES = ("read_meta", "read_files", "write_work_versions", "submit")
#: The most an assignment can give, whatever it lists: assignments sit in the project
#: store, which artists can write, so a forged one must not make anyone an admin.
ASSIGNMENT_CAPABILITY_CAP = frozenset(
    {"read_meta", "read_files", "write_work_versions", "submit", "publish", "review"}
)
PRINCIPAL_TYPES = frozenset({"user", "service", "external"})

#: Engine action -> the capability it needs. A capability name is also a valid action.
ACTIONS: dict[str, str] = {
    "read": "read_meta",
    "open_work_version": "read_files",
    "create_project": "create_project",
    "create_subproject": "create_structure",
    "create_task": "create_structure",
    "create_category": "create_structure",
    "create_principal": "manage_access",
    "create_grant": "manage_access",
    "create_assignment": "assign",
    # An external seat's publish: a submission to the studio's inbox (tik_manager5.inbox).
    "create_submission": "submit",
    "create_work": "write_work_versions",
    "new_work_version": "write_work_versions",
    "save": "write_work_versions",
    "publish": "publish",
    # TM4: promoting a publish version is an admin's (level 3); set live moves the same
    # kind of pointer.
    "promote_publish_version": "promote",
    "set_live_publish_version": "promote",
    "annotate.label": "create_structure",
    "annotate.deleted": "create_structure",
    "annotate.subproject_type": "create_structure",
    # Moving a subproject or task and ordering a task's categories (TM5-171).
    "annotate.parent": "create_structure",
    "annotate.category_order": "create_structure",
    "annotate.metadata": "create_structure",
    "annotate.setting": "manage_settings",
    "annotate.relay": "manage_settings",
    # The access and roles settings: who may change what.
    "annotate.access": "manage_access",
    # The studio lock (decision 0013): binding a project, a studio releasing one.
    "annotate.studio": "manage_access",
    "annotate.released": "manage_access",
    # The TM4 commons a studio was imported from (TM5-126).
    "annotate.tm4_commons": "manage_settings",
    # Studio people (decision 0013).
    "annotate.login": "manage_access",
    "annotate.email": "manage_access",
    "annotate.initials": "manage_access",
    "annotate.aliases": "manage_access",
    "annotate.restricted": "manage_access",
    "annotate.acknowledged": "manage_access",
    # Linking the project, subprojects, tasks and categories to a production tracker.
    "annotate.tracker": "manage_integrations",
    # What a publish posted to the tracker, written by whoever publishes.
    "annotate.tracker_publish": "publish",
    # A submission's state in the inbox: validating, accepting or rejecting it.
    "annotate.ingest": "publish",
    # An ingest into a work version, or its removal (TM5-175): whoever saves its next one.
    "annotate.input": "write_work_versions",
    # A save over a work version records its new scene hash (TM5-106).
    "annotate.scene_sha256": "write_work_versions",
    # What the save and publish hooks did (TM5-170), written by whoever saved or published.
    "annotate.hooks": "write_work_versions",
    # The quick checks a save ran (TM5-108), written by whoever saved.
    "annotate.checks": "write_work_versions",
    "annotate.status": "review",
    # A task's progress (TM5-176): the lead sets any status; the people assigned to the
    # task move it along short of done (``Projects._owner_action``).
    "annotate.task_status": "assign",
    "task_status_own": "write_work_versions",
    # Deleting (TM5-148, TM4's Work.check_destroy_permissions): your own unpublished work
    # or work version needs only write_work_versions; other people's need delete; a
    # publish, a publish version, and structure holding work need delete_nonempty.
    "delete_own": "write_work_versions",
    "delete_any": "delete",
    "delete_nonempty": "delete_nonempty",
    # Renaming or restoring your own work, and editing your own notes (TM4's owner rules).
    "rename_own": "write_work_versions",
    "note_own": "write_work_versions",
    # Purging deleted files from disk (TM5-148): TM4's Purgatory, an admin's.
    "purge": "delete_nonempty",
    "annotate.purged": "delete_nonempty",
    # Delete Permanently of your own work version or work while nothing was published
    # from it (the same rule as ``delete_own``): a big accidental save is yours to clear.
    "purge_own": "write_work_versions",
    # Omitting (a status annotation, TM5-147) a work or publish you made yourself; a lead
    # omits anyone's with ``review``.
    "omit_own": "write_work_versions",
    "annotate.note": "review",
    "annotate.tag": "review",
    # Replacing a thumbnail (TM5-151): the version's author, or a reviewer.
    "thumbnail_own": "write_work_versions",
    "annotate.thumbnail": "review",
    "preview_own": "write_work_versions",
    "annotate.preview": "review",
    # Artist review (TM5-200): sending or withdrawing your own version, replying to the
    # notes on it, ticking notes where you save versions and deleting a note you wrote;
    # everything else about a review needs ``review``, which also covers the last two
    # (``Projects._owner_action`` picks by what you hold).
    "review_own": "write_work_versions",
    "create_review": "review",
    "create_review_note": "review",
    "review_note_own": "write_work_versions",
    "annotate.review": "review",
    "annotate.resolved": "review",
    "resolved_own": "write_work_versions",
    "review_note_delete_own": "write_work_versions",
    "review_note_delete_reviewer": "review",
    # Changing a tracker-driven project's structure by hand, and resolving sync findings.
    "override_lock": "manage_integrations",
    "resolve_finding": "manage_integrations",
    # Local work (decision 0014). Sending a version to the studio: its author (or anyone
    # with configure) on the machine that holds it; a publish version needs ``publish``.
    "send_version": "write_work_versions",
    "annotate.storage": "write_work_versions",
    # Declaring a version's file unrecoverable: the author, or a configure holder.
    "mark_lost": "write_work_versions",
    # Ask to Send: anyone who may read the file asks its owner to send it.
    "request_send": "read_files",
    "annotate.sync_request": "read_files",
    # Removing files at the studio for good, recorded as ``purged`` storage.
    "purge_files": "delete_nonempty",
}


@dataclass(frozen=True)
class Principal:
    """Who is acting. ``id`` goes into ``created_by`` and a work version's ``author``.

    ``aliases`` are other ids that are this person too (decision 0013): the bare login
    their work was saved as before they became a studio person, ``login:<login>`` from
    when they were a newcomer, ``tm4:<name>`` from an import. :meth:`is_me` accepts them,
    so nobody loses their own work versions when they join a studio.
    """

    id: str
    name: str = ""
    type: str = "user"
    aliases: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("a principal needs an id")
        if self.type not in PRINCIPAL_TYPES:
            raise ValueError(f"principal type must be one of {sorted(PRINCIPAL_TYPES)}")
        if not isinstance(self.aliases, tuple):
            object.__setattr__(self, "aliases", tuple(self.aliases))

    @property
    def display_name(self) -> str:
        return self.name or self.id

    def is_me(self, author: object) -> bool:
        """``author`` (a ``created_by`` or ``author``) is this person: the id or an alias.
        Bare logins compare case-insensitively (the sidecar lower-cased them, the DCC
        bridge did not)."""
        if not isinstance(author, str) or not author:
            return False
        if author == self.id or author in self.aliases:
            return True
        if is_id(author):
            return False
        folded = author.casefold()
        return any(folded == known.casefold() for known in (self.id, *self.aliases))


def is_me(principal: Principal | str, author: object) -> bool:
    """:meth:`Principal.is_me`, also for a bare principal id."""
    if isinstance(principal, Principal):
        return principal.is_me(author)
    return isinstance(author, str) and author == principal


#: The service person production tracker sync writes as: the only one who may change a
#: tracker-driven project's structure (TM5-145). With grants (gateway, server) it needs
#: the ``tik-tracker-sync`` role's capabilities on the project like any person.
SYNC_PRINCIPAL = Principal("tik-tracker-sync", "Tracker sync", "service")


def actor_for(principal: Principal | str, host: str | None = None) -> str:
    """The store actor id the engine writes as: ``<principal id>@<host>``.

    ``host`` defaults to this machine's name, which is also what records are stamped
    with, so an annotation's event actor equals its ``created_by@host`` (see
    ``tik_manager5.core.annotations``). One actor per user per machine; two DCCs of the same
    user on one workstation share it (the store serializes their appends).
    """
    pid = principal.id if isinstance(principal, Principal) else str(principal)
    if not pid:
        raise ValueError("a principal needs an id")
    return f"{pid}@{host or host_name()}"


def expand(capabilities: Iterable[str]) -> frozenset[str]:
    """The capabilities a grant, role or assignment listing ``capabilities`` holds:
    ``configure`` stands for its whole group (older grants keep their meaning)."""
    caps = set(capabilities or ())
    if "configure" in caps:
        caps |= CONFIGURE_GROUP
    if CONFIGURE_GROUP <= caps:
        caps.add("configure")
    return frozenset(caps)


def capability_for(action: str) -> str:
    if action in CAPABILITIES:
        return action
    try:
        return ACTIONS[action]
    except KeyError:
        raise ValueError(f"unknown action {action!r}") from None


@runtime_checkable
class Policy(Protocol):
    def allows(self, principal: Principal, capability: str, target_id: str | None) -> bool: ...


class AllowAllPolicy:
    """Solo and plain-share mode: the filesystem is the only gate."""

    def allows(self, principal: Principal, capability: str, target_id: str | None) -> bool:
        return True


def live_assignments(index: IndexPort, principal_id: str) -> list[Record]:
    """The principal's assignments that are not deleted and whose task is not deleted."""
    return live_assignments_any(index, (principal_id,))


def live_assignments_any(index: IndexPort, principal_ids: Iterable[str]) -> list[Record]:
    """``live_assignments`` for any of ``principal_ids`` (a person's ids and aliases), in
    one pass over the assignments."""
    wanted = set(principal_ids)
    out = []
    for record in index.records("assignment"):
        pid = record.body.get("principal_id")
        if not isinstance(pid, str) or pid not in wanted or index.is_deleted(record.id):
            continue
        task_id = record.parent_id or ""
        if index.find(task_id) is None or index.is_deleted(task_id):
            continue
        out.append(record)
    return sorted(out, key=lambda r: r.id)


def assignment_capabilities(assignment: Record) -> frozenset[str]:
    """What an assignment gives on its task, capped (``ASSIGNMENT_CAPABILITY_CAP``)."""
    caps = expand(assignment.body.get("capabilities") or ASSIGNMENT_CAPABILITIES)
    return caps & ASSIGNMENT_CAPABILITY_CAP


class GrantPolicy:
    """Evaluates ``grant`` records, and the grants ``assignment`` records derive.

    A grant gives ``principal_id`` the listed capabilities, and those of its ``role``
    (the presets, or the project's ``roles`` section), on ``scope_id`` and on
    every record below it (following ``parent_id``). Grants with a ``deleted``
    annotation are revoked. An assignment of a principal to a task derives a grant
    on that task with the assignment's ``capabilities`` (``ASSIGNMENT_CAPABILITIES``
    when it names none); deleting the assignment revokes it. Principals of type
    ``user`` and ``service`` also get ``member_defaults`` everywhere (read-only by
    default: studio members may see the project, but writing needs a grant).
    ``external`` principals get nothing they were not explicitly granted or assigned.

    A ``None`` target (an operation outside any project, such as creating one)
    is only allowed through ``member_defaults``.
    """

    DEFAULT_MEMBER_CAPABILITIES = frozenset({"read_meta", "read_files"})

    def __init__(
        self,
        source: StorePort | IndexPort | LocalCache,
        member_defaults: Iterable[str] = DEFAULT_MEMBER_CAPABILITIES,
    ):
        from tik_manager5.engine.cache_index import as_index

        self.index = as_index(source)
        self.member_defaults = frozenset(member_defaults)
        unknown = self.member_defaults - CAPABILITIES
        if unknown:
            raise ValueError(f"unknown capabilities {sorted(unknown)}")

    def allows(self, principal: Principal, capability: str, target_id: str | None) -> bool:
        if capability not in CAPABILITIES:
            return False
        if principal.type != "external" and capability in self.member_defaults:
            return True
        if target_id is None:
            return False
        self.index.refresh()
        chain = set(self.index.lineage(target_id))
        if not chain:
            return False
        return self.granted(principal, capability, chain) or self.assigned(
            principal, capability, chain
        )

    def granted(self, principal: Principal, capability: str, chain: set[str]) -> bool:
        """A ``grant`` record gives ``capability`` on a record of ``chain``: its listed
        capabilities and those of its role (the presets, or the project's ``roles``)."""
        roles = None
        for grant in self.index.grants_for(principal.id):
            if grant.body.get("scope_id") not in chain:
                continue
            caps = set(expand(grant.body.get("capabilities") or ()))
            role_name = grant.body.get("role")
            if role_name:
                if roles is None:
                    roles = self._roles(chain)
                role = roles.get(str(role_name))
                if role is not None:
                    caps |= role.capabilities
            if capability in caps:
                return True
        return False

    def _roles(self, chain: set[str]) -> dict[str, Role]:
        """The roles of the project in ``chain``: the presets and its ``roles`` section."""
        from tik_manager5.core.settings import FIELD_PREFIX
        from tik_manager5.engine.roles import role_definitions  # roles imports this module

        project_roles: dict[str, Any] = {}
        for record_id in chain:
            record = self.index.find(record_id)
            if record is None or record.kind != "project":
                continue
            prefix = f"{FIELD_PREFIX}roles."
            for field in self.index.annotated_fields(record_id, prefix):
                value = self.index.value(record_id, field)
                if value is not None:
                    project_roles[field[len(prefix) :]] = value
            break
        return role_definitions(project_roles)

    def assigned(self, principal: Principal, capability: str, chain: set[str]) -> bool:
        """A live assignment to a task in ``chain`` derives ``capability``."""
        for assignment in live_assignments(self.index, principal.id):
            caps = assignment_capabilities(assignment)
            if capability in caps and assignment.parent_id in chain:
                return True
        return False


def authorize(principal: Principal, action: str, target_id: str | None, policy: Policy) -> None:
    """Raise ``PermissionDenied`` unless ``policy`` lets ``principal`` do ``action`` there."""
    capability = capability_for(action)
    if not policy.allows(principal, capability, target_id):
        explain = getattr(policy, "refusal_text", None)
        if explain is not None:
            raise PermissionDenied(explain(principal, capability, target_id))
        where = f" on {target_id}" if target_id else ""
        raise PermissionDenied(
            f"{principal.display_name} ({principal.type}) lacks {capability!r} for {action}{where}"
        )
