"""Principals, capabilities and ``authorize()``.

Every engine operation calls ``authorize()`` before it touches the store. In
solo and plain-share mode the policy is ``AllowAllPolicy``: anyone who can reach
the share can already write to it, so checks there would be theatre. The
gateway and server enforce ``GrantPolicy``, which evaluates ``grant`` records and
the grants ``assignment`` records derive. The gateway serves external seats through
``tik_manager5.engine.seats.SeatPolicy``, a narrower ``GrantPolicy`` (decision 0007).
"""

from __future__ import annotations

import socket
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from tik_manager5.core.errors import PermissionDenied

if TYPE_CHECKING:
    from tik_manager5.cache.local import LocalCache
    from tik_manager5.core.records import Record
    from tik_manager5.engine.index import IndexPort
    from tik_manager5.store.port import StorePort

__all__ = [
    "CAPABILITIES",
    "PRINCIPAL_TYPES",
    "ACTIONS",
    "Principal",
    "Policy",
    "AllowAllPolicy",
    "GrantPolicy",
    "capability_for",
    "authorize",
    "actor_for",
    "ASSIGNMENT_CAPABILITIES",
    "live_assignments",
    "SYNC_PRINCIPAL",
]

CAPABILITIES = frozenset(
    {"read_meta", "read_files", "write_work_versions", "publish", "submit", "review", "configure"}
)

#: What an assignment grants on its task when it names no capabilities: an external seat
#: reads, saves work versions and submits publishes to the studio's inbox (decision 0007).
ASSIGNMENT_CAPABILITIES = ("read_meta", "read_files", "write_work_versions", "submit")
PRINCIPAL_TYPES = frozenset({"user", "service", "external"})

#: Engine action -> the capability it needs. A capability name is also a valid action.
ACTIONS: dict[str, str] = {
    "read": "read_meta",
    "open_work_version": "read_files",
    "create_project": "configure",
    "create_subproject": "configure",
    "create_task": "configure",
    "create_category": "configure",
    "create_principal": "configure",
    "create_grant": "configure",
    "create_assignment": "configure",
    # An external seat's publish: a submission to the studio's inbox (tik_manager5.inbox).
    "create_submission": "submit",
    "create_work": "write_work_versions",
    "new_work_version": "write_work_versions",
    "save": "write_work_versions",
    "publish": "publish",
    "promote_publish_version": "publish",
    "set_live_publish_version": "publish",
    "annotate.label": "configure",
    "annotate.deleted": "configure",
    "annotate.subproject_type": "configure",
    # Moving a subproject or task and ordering a task's categories (TM5-171).
    "annotate.parent": "configure",
    "annotate.category_order": "configure",
    "annotate.metadata": "configure",
    "annotate.setting": "configure",
    "annotate.relay": "configure",
    # Linking the project, subprojects, tasks and categories to a production tracker.
    "annotate.tracker": "configure",
    # What a publish posted to the tracker, written by whoever publishes.
    "annotate.tracker_publish": "publish",
    # A submission's state in the inbox: validating, accepting or rejecting it.
    "annotate.ingest": "publish",
    # A save over a work version records its new scene hash (TM5-106).
    "annotate.scene_sha256": "write_work_versions",
    # What the save and publish hooks did (TM5-170), written by whoever saved or published.
    "annotate.hooks": "write_work_versions",
    # The quick checks a save ran (TM5-108), written by whoever saved.
    "annotate.checks": "write_work_versions",
    "annotate.status": "review",
    # Deleting (TM5-148): your own unpublished work or work version; a lead deletes
    # published work, publish versions and other people's work.
    "delete_own": "write_work_versions",
    "delete_any": "publish",
    # Purging deleted files from disk (TM5-148).
    "purge": "configure",
    "annotate.purged": "configure",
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
    "purge_files": "configure",
}


@dataclass(frozen=True)
class Principal:
    """Who is acting. ``id`` goes into ``created_by`` and a work version's ``author``."""

    id: str
    name: str = ""
    type: str = "user"

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("a principal needs an id")
        if self.type not in PRINCIPAL_TYPES:
            raise ValueError(f"principal type must be one of {sorted(PRINCIPAL_TYPES)}")

    @property
    def display_name(self) -> str:
        return self.name or self.id


#: The service person production tracker sync writes as: the only one who may change a
#: tracker-driven project's structure (TM5-145). With grants (gateway, server) it needs
#: ``configure`` on the project like any person.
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
    return f"{pid}@{host or socket.gethostname()}"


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
    out = []
    for record in index.records("assignment"):
        if record.body.get("principal_id") != principal_id or index.is_deleted(record.id):
            continue
        task_id = record.parent_id or ""
        if index.find(task_id) is None or index.is_deleted(task_id):
            continue
        out.append(record)
    return sorted(out, key=lambda r: r.id)


class GrantPolicy:
    """Evaluates ``grant`` records, and the grants ``assignment`` records derive.

    A grant gives ``principal_id`` the listed capabilities on ``scope_id`` and on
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
        """A ``grant`` record gives ``capability`` on a record of ``chain``."""
        for grant in self.index.grants_for(principal.id):
            caps = grant.body.get("capabilities") or ()
            if capability in caps and grant.body.get("scope_id") in chain:
                return True
        return False

    def assigned(self, principal: Principal, capability: str, chain: set[str]) -> bool:
        """A live assignment to a task in ``chain`` derives ``capability``."""
        for assignment in live_assignments(self.index, principal.id):
            caps = assignment.body.get("capabilities") or ASSIGNMENT_CAPABILITIES
            if capability in caps and assignment.parent_id in chain:
                return True
        return False


def authorize(principal: Principal, action: str, target_id: str | None, policy: Policy) -> None:
    """Raise ``PermissionDenied`` unless ``policy`` lets ``principal`` do ``action`` there."""
    capability = capability_for(action)
    if not policy.allows(principal, capability, target_id):
        where = f" on {target_id}" if target_id else ""
        raise PermissionDenied(
            f"{principal.display_name} ({principal.type}) lacks {capability!r} for {action}{where}"
        )
