"""Principals, capabilities and ``authorize()``.

Every engine operation calls ``authorize()`` before it touches the store. In
solo and plain-share mode the policy is ``AllowAllPolicy``: anyone who can reach
the share can already write to it, so checks there would be theatre. The
gateway and server enforce ``GrantPolicy``, which evaluates ``grant`` records.
"""

from __future__ import annotations

import socket
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from tik.core.errors import PermissionDenied

if TYPE_CHECKING:
    from tik.cache.local import LocalCache
    from tik.engine.index import IndexPort
    from tik.store.port import StorePort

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
]

CAPABILITIES = frozenset(
    {"read_meta", "read_files", "write_work_versions", "publish", "review", "configure"}
)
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
    "create_work": "write_work_versions",
    "new_work_version": "write_work_versions",
    "save": "write_work_versions",
    "publish": "publish",
    "promote_publish_version": "publish",
    "set_live_publish_version": "publish",
    "annotate.label": "configure",
    "annotate.deleted": "configure",
    "annotate.subproject_type": "configure",
    "annotate.metadata": "configure",
    "annotate.relay": "configure",
    # Linking the project, subprojects, tasks and categories to a production tracker.
    "annotate.tracker": "configure",
    # What a publish posted to the tracker, written by whoever publishes.
    "annotate.tracker_publish": "publish",
    "annotate.status": "review",
    "annotate.note": "review",
    "annotate.tag": "review",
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


def actor_for(principal: Principal | str, host: str | None = None) -> str:
    """The store actor id the engine writes as: ``<principal id>@<host>``.

    ``host`` defaults to this machine's name, which is also what records are stamped
    with, so an annotation's event actor equals its ``created_by@host`` (see
    ``tik.core.annotations``). One actor per user per machine; two DCCs of the same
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


class GrantPolicy:
    """Evaluates ``grant`` records.

    A grant gives ``principal_id`` the listed capabilities on ``scope_id`` and on
    every record below it (following ``parent_id``). Grants with a ``deleted``
    annotation are revoked. Principals of type ``user`` and ``service`` also get
    ``member_defaults`` everywhere (read-only by default: studio members may see
    the project, but writing needs a grant). ``external`` principals get nothing
    they were not explicitly granted.

    A ``None`` target (an operation outside any project, such as creating one)
    is only allowed through ``member_defaults``.
    """

    DEFAULT_MEMBER_CAPABILITIES = frozenset({"read_meta", "read_files"})

    def __init__(
        self,
        source: StorePort | IndexPort | LocalCache,
        member_defaults: Iterable[str] = DEFAULT_MEMBER_CAPABILITIES,
    ):
        from tik.engine.cache_index import as_index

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
        for grant in self.index.grants_for(principal.id):
            caps = grant.body.get("capabilities") or ()
            if capability in caps and grant.body.get("scope_id") in chain:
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
