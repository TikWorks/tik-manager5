"""In-memory store. The reference implementation of the port, used by engine tests.

Several ``MemoryStore`` objects can share one ``MemoryBackend`` to simulate
several machines writing to one project.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core.errors import (
    ClaimAlreadyRecorded,
    ClaimCollision,
    ClaimNotOwned,
    PointerConflict,
    RecordExists,
    RecordNotFound,
    SchemaTooNew,
)
from tik_manager5.core.machine import host_name
from tik_manager5.core.records import Record, utc_now
from tik_manager5.store.port import (
    Capabilities,
    Claim,
    ClaimState,
    Event,
    Pointer,
    Presence,
    Receipt,
    Visibility,
)
from tik_manager5.store.presence import next_note, presence_from_doc

__all__ = ["MemoryBackend", "MemoryStore"]

log = logging.getLogger(__name__)


@dataclass
class MemoryBackend:
    records: dict[str, dict[str, Any]] = field(default_factory=dict)
    claims: dict[tuple[str, int], Claim] = field(default_factory=dict)
    pointers: dict[str, Pointer] = field(default_factory=dict)
    events: dict[str, list[Event]] = field(default_factory=dict)
    #: (scope_id, actor) -> presence note document
    presence: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


class MemoryStore:
    def __init__(self, actor: str, backend: MemoryBackend | None = None):
        self._actor = actor
        self._backend = backend or MemoryBackend()

    @property
    def capabilities(self) -> Capabilities:
        return Capabilities(exclusive_claim=True)

    @property
    def actor(self) -> str:
        return self._actor

    def with_actor(self, actor: str) -> MemoryStore:
        """The same backend written as another actor (the engine adopting who acts)."""
        return MemoryStore(actor, self._backend)

    @property
    def backend(self) -> MemoryBackend:
        return self._backend

    # Records -------------------------------------------------------------
    def put_record(self, record: Record) -> Receipt:
        data = record.to_dict()
        with self._backend.lock:
            if record.id in self._backend.records:
                raise RecordExists(record.id)
            self._backend.records[record.id] = canonical.loads(canonical.dumps(data))
        return Receipt(Visibility.SHARED, record.revision)

    def get_record(self, record_id: str) -> Record:
        try:
            data = self._backend.records[record_id]
        except KeyError:
            raise RecordNotFound(record_id) from None
        return Record.from_dict(data)

    def iter_records(
        self, kind: str | None = None, *, skip_unreadable: bool = False
    ) -> Iterator[Record]:
        with self._backend.lock:  # writers on other threads change the dicts
            snapshot = list(self._backend.records.values())
        for data in snapshot:
            if kind is None or data.get("kind") == kind:
                try:
                    record = Record.from_dict(data)
                except SchemaTooNew as exc:
                    if not skip_unreadable:
                        raise
                    log.warning("skipping record %s: %s", data.get("id"), exc)
                    continue
                yield record

    # Claims --------------------------------------------------------------
    def claim(
        self, stream_id: str, number: int, owner_token: str, info: Mapping[str, Any]
    ) -> Claim:
        key = (stream_id, number)
        with self._backend.lock:
            existing = self._backend.claims.get(key)
            if existing is not None:
                if existing.owner_token == owner_token:
                    return existing
                raise ClaimCollision(
                    stream_id, number, {"user": existing.user, "host": existing.host}
                )
            claim = Claim(
                stream_id=stream_id,
                number=number,
                owner_token=owner_token,
                state=ClaimState.CLAIMING,
                user=str(info.get("user", "")),
                host=str(info.get("host", host_name())),
                pid=int(info.get("pid", os.getpid())),
                claimed_at=utc_now(),
            )
            self._backend.claims[key] = claim
            return claim

    def promote_claim(self, stream_id: str, number: int, owner_token: str, record_id: str) -> Claim:
        key = (stream_id, number)
        with self._backend.lock:
            existing = self._backend.claims.get(key)
            if existing is None or existing.owner_token != owner_token:
                raise ClaimNotOwned(f"v{number:03d} of {stream_id}")
            if existing.state == ClaimState.ABANDONED:
                raise ClaimNotOwned(f"v{number:03d} of {stream_id} was abandoned by its owner")
            promoted = replace(existing, state=ClaimState.RECORDED, record_id=record_id)
            self._backend.claims[key] = promoted
            return promoted

    def abandon_claim(
        self, stream_id: str, number: int, owner_token: str, reason: str = ""
    ) -> Claim:
        key = (stream_id, number)
        with self._backend.lock:
            existing = self._backend.claims.get(key)
            if existing is None or existing.owner_token != owner_token:
                raise ClaimNotOwned(f"v{number:03d} of {stream_id}")
            if existing.state == ClaimState.RECORDED:
                raise ClaimAlreadyRecorded(f"v{number:03d} of {stream_id} is recorded")
            if existing.state == ClaimState.ABANDONED:
                return existing
            extra = dict(existing.extra)
            if reason:
                extra["abandon_reason"] = reason
            abandoned = replace(existing, state=ClaimState.ABANDONED, extra=extra)
            self._backend.claims[key] = abandoned
            return abandoned

    def list_claims(self, stream_id: str) -> list[Claim]:
        with self._backend.lock:
            claims = [c for (s, _), c in self._backend.claims.items() if s == stream_id]
        return sorted(claims, key=lambda c: c.number)

    def highest_claimed(self, stream_id: str) -> int:
        return max((c.number for c in self.list_claims(stream_id)), default=0)

    # Pointers ------------------------------------------------------------
    def read_pointer(self, name: str) -> Pointer | None:
        return self._backend.pointers.get(name)

    def swap_pointer(self, name: str, value: str, expected_revision: str | None) -> Receipt:
        with self._backend.lock:
            current = self._backend.pointers.get(name)
            actual = current.revision if current else None
            if actual != expected_revision:
                raise PointerConflict(name, expected_revision, actual)
            revision = canonical.content_hash({"name": name, "value": value, "prev": actual})
            self._backend.pointers[name] = Pointer(name, value, revision)
        return Receipt(Visibility.SHARED, revision)

    # Events --------------------------------------------------------------
    def append_event(
        self, type: str, record_id: str | None = None, payload: Mapping[str, Any] | None = None
    ) -> Event:
        with self._backend.lock:
            log = self._backend.events.setdefault(self._actor, [])
            event = Event(
                actor=self._actor,
                seq=len(log) + 1,
                type=type,
                at=utc_now(),
                record_id=record_id,
                payload=dict(payload or {}),
            )
            log.append(event)
            return event

    def read_events(self, after: Mapping[str, int] | None = None) -> list[Event]:
        after = after or {}
        out: list[Event] = []
        with self._backend.lock:
            for actor in sorted(self._backend.events):
                floor = after.get(actor, 0)
                out.extend(e for e in self._backend.events[actor] if e.seq > floor)
        return out

    # Presence ------------------------------------------------------------
    def write_presence(self, scope_id: str, info: Mapping[str, Any]) -> None:
        key = (scope_id, self._actor)
        with self._backend.lock:
            doc = next_note(self._backend.presence.get(key), info)
            self._backend.presence[key] = canonical.loads(canonical.dumps(doc))

    def clear_presence(self, scope_id: str) -> None:
        with self._backend.lock:
            self._backend.presence.pop((scope_id, self._actor), None)

    def read_presence(self, scope_id: str) -> list[Presence]:
        with self._backend.lock:
            notes = [(a, d) for (s, a), d in self._backend.presence.items() if s == scope_id]
        return [presence_from_doc(scope_id, actor, doc) for actor, doc in sorted(notes)]
