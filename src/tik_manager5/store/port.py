"""The store port: the contract every metadata backend implements.

The contract is the weakest backend's guarantees (a plain file share). Stronger
backends (the relay, the server) advertise extras through ``capabilities``.
There is deliberately no ``update``: records are written once, and the only
replaced things are small pointers, swapped against an expected revision.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from tik_manager5.core.records import Record

__all__ = [
    "Visibility",
    "Capabilities",
    "Receipt",
    "Claim",
    "ClaimState",
    "Pointer",
    "Event",
    "Presence",
    "PRESENCE_RESERVED_KEYS",
    "StorePort",
]


class _StrEnum(str, Enum):  # noqa: UP042 - enum.StrEnum is 3.11+, the engine supports 3.10
    """``enum.StrEnum``: members are their values, also in ``str()`` and f-strings."""

    def __str__(self) -> str:
        return str(self.value)

    def __format__(self, spec: str) -> str:
        return format(str(self.value), spec)


class Visibility(_StrEnum):
    """How far a write is known to have travelled."""

    LOCAL = "local"  # on this machine only (sync folder not yet synced, relay offline)
    SHARED = "shared"  # on the shared filesystem; other machines may still see a stale view
    ACKNOWLEDGED = "acknowledged"  # a coordinating server confirmed it


@dataclass(frozen=True)
class Capabilities:
    exclusive_claim: bool = True
    locks: bool = False
    realtime: bool = False
    enforced_permissions: bool = False
    durable_ack: bool = False


@dataclass(frozen=True)
class Receipt:
    visibility: Visibility
    revision: str | None = None


class ClaimState(_StrEnum):
    CLAIMING = "claiming"  # number reserved, DCC is saving
    RECORDED = "recorded"  # its record (work or publish version) written; claim promoted
    #: Written by the owner (``abandon_claim``) when its save or extraction failed, or
    #: derived by readers: claiming for too long with no record. Never reused either way.
    ABANDONED = "abandoned"


@dataclass(frozen=True)
class Claim:
    stream_id: str
    number: int
    owner_token: str
    state: ClaimState
    user: str
    host: str
    pid: int
    claimed_at: str
    record_id: str | None = None
    #: True when this claim was found as a sync tool's conflict copy
    #: (e.g. Dropbox "conflicted copy"): two machines claimed the same number.
    conflicted: bool = False
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Pointer:
    name: str
    value: str
    revision: str


@dataclass(frozen=True)
class Event:
    """One line in an actor's log. ``(actor, seq)`` is unique and orders one actor's events.

    There is no total order across actors: wall clocks are not trusted between machines.
    """

    actor: str
    seq: int
    type: str
    at: str
    record_id: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)


#: Keys of a presence note the store fills itself; ``write_presence`` takes
#: ``user``, ``host`` and ``pid`` from ``info`` and keeps the rest as ``info``.
PRESENCE_RESERVED_KEYS = frozenset({"user", "host", "pid"})


@dataclass(frozen=True)
class Presence:
    """One actor's "I have this open" note for one scope (a work, usually).

    Advisory: presence never blocks anything. ``since`` and ``heartbeat_at`` are
    the *writer's* wall clock, for display only ("open since 10:02"). Readers
    must not compare them with their own clock to decide liveness; they watch
    ``beat`` (bumped by every write) change on their own monotonic clock
    instead (``tik_manager5.engine.presence.PresenceTracker``).
    """

    scope_id: str
    actor: str
    user: str
    host: str
    pid: int
    since: str
    heartbeat_at: str
    #: Write counter of this note: 1 when opened, +1 per heartbeat.
    beat: int = 1
    info: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class StorePort(Protocol):
    """Implemented by ``MemoryStore``, ``FileStore`` and later the relay and server."""

    @property
    def capabilities(self) -> Capabilities: ...

    @property
    def actor(self) -> str:
        """This writer's actor id: one per user per machine. Names its event log."""
        ...

    # Records -------------------------------------------------------------
    def put_record(self, record: Record) -> Receipt:
        """Write a record once. Raises ``RecordExists`` if the id is taken."""
        ...

    def get_record(self, record_id: str) -> Record:
        """Raises ``RecordNotFound``, ``RecordNotReady`` (half-written) or ``SchemaTooNew``."""
        ...

    def iter_records(
        self, kind: str | None = None, *, skip_unreadable: bool = False
    ) -> Iterator[Record]:
        """Every complete record, optionally of one kind. Slow on big shares; the cache wraps it.

        A record this build cannot read (a newer schema or kind) raises ``SchemaTooNew``,
        so a caller about to write refuses rather than miss it. ``skip_unreadable=True``
        skips it instead (an index that only reads); ``get_record`` still raises for it.
        """
        ...

    # Claims --------------------------------------------------------------
    def claim(
        self, stream_id: str, number: int, owner_token: str, info: Mapping[str, Any]
    ) -> Claim:
        """Reserve ``number`` in ``stream_id`` with exclusive create.

        On a collision the store reads the existing claim back: if its owner token
        is ``owner_token`` a reconnect replayed our own create and the claim is
        returned. Otherwise raises ``ClaimCollision``. ``info`` carries user, host
        and pid for display.
        """
        ...

    def promote_claim(self, stream_id: str, number: int, owner_token: str, record_id: str) -> Claim:
        """Mark a claim recorded once its record (a work or publish version) exists.

        Raises ``ClaimNotOwned`` for another owner's claim, or one its owner abandoned.
        """
        ...

    def abandon_claim(
        self, stream_id: str, number: int, owner_token: str, reason: str = ""
    ) -> Claim:
        """The owner gives up a claim (its save or extraction failed): state ``abandoned``.

        The number stays taken forever. Raises ``ClaimNotOwned`` for another
        owner's claim and ``ClaimAlreadyRecorded`` once a record exists for it.
        Abandoning an already abandoned claim of ours returns it unchanged.
        """
        ...

    def list_claims(self, stream_id: str) -> list[Claim]:
        """All claims in a stream, conflict copies included, sorted by number."""
        ...

    def highest_claimed(self, stream_id: str) -> int:
        """The highest number claimed so far, 0 if none. A hint: always confirm by claiming."""
        ...

    # Pointers ------------------------------------------------------------
    def read_pointer(self, name: str) -> Pointer | None: ...

    def swap_pointer(self, name: str, value: str, expected_revision: str | None) -> Receipt:
        """Replace a pointer atomically if it is still at ``expected_revision``.

        ``expected_revision=None`` means "the pointer must not exist yet".
        Raises ``PointerConflict``. Pointers are hints that can be recomputed from records.
        """
        ...

    # Events --------------------------------------------------------------
    def append_event(
        self, type: str, record_id: str | None = None, payload: Mapping[str, Any] | None = None
    ) -> Event:
        """Append to this actor's own log. Nobody else ever writes that log."""
        ...

    def read_events(self, after: Mapping[str, int] | None = None) -> list[Event]:
        """Events from every actor with ``seq`` greater than ``after[actor]`` (0 if absent).

        Sorted by actor then seq. That is a per-actor order, not a global one.
        """
        ...

    # Presence ------------------------------------------------------------
    def write_presence(self, scope_id: str, info: Mapping[str, Any]) -> None:
        """Write or refresh this actor's own presence note for ``scope_id``.

        Only ever touches this actor's note (``presence/<scope_id>/<actor>``), by
        atomic replace. A first write sets ``since``; each later write keeps it,
        bumps ``beat`` and sets ``heartbeat_at``. ``info`` carries ``user``,
        ``host`` and ``pid`` for display plus anything else (kept as ``info``).
        """
        ...

    def clear_presence(self, scope_id: str) -> None:
        """Remove this actor's note for ``scope_id``. No error when there is none."""
        ...

    def read_presence(self, scope_id: str) -> list[Presence]:
        """Every actor's note for ``scope_id`` (this actor's included), sorted by actor.

        Returns notes however old they are; liveness is the reader's call.
        """
        ...
