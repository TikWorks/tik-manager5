"""The query surface over records, built in memory from ``store.iter_records()``.

Every read question the engine asks (children, current label, is deleted,
versions of a work, consumers of a publish, grants) goes through
``ProjectIndex`` so the disposable SQLite cache can replace it later with the
same methods. It catches up from event logs (``refresh``) instead of rescanning.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from tik.core.errors import RecordNotFound, RecordNotReady
from tik.core.records import Record
from tik.store.port import Event, StorePort

__all__ = ["ANNOTATION_FIELDS", "ProjectIndex", "EventPos"]

ANNOTATION_FIELDS = frozenset({"label", "status", "note", "tag", "deleted"})


@dataclass(frozen=True)
class EventPos:
    actor: str
    seq: int


class ProjectIndex:
    def __init__(self, store: StorePort, *, load: bool = True):
        self.store = store
        self._lock = threading.RLock()
        self._clear()
        if load:
            self.rebuild()

    def _clear(self) -> None:
        self._records: dict[str, Record] = {}
        self._children: dict[str | None, list[str]] = defaultdict(list)
        # target id -> field -> annotation records
        self._annotations: dict[str, dict[str, list[Record]]] = defaultdict(
            lambda: defaultdict(list)
        )
        # publish id -> ids of versions and publishes listing it in inputs
        self._consumers: dict[str, set[str]] = defaultdict(set)
        # work version id -> publish ids made from it
        self._publishes_of_version: dict[str, set[str]] = defaultdict(set)
        self._event_pos: dict[str, EventPos] = {}
        self._cursor: dict[str, int] = {}
        self._pending: set[str] = set()

    # Loading -------------------------------------------------------------
    def rebuild(self) -> None:
        """Forget everything and rescan every record."""
        with self._lock:
            self._clear()
            # Read the logs first: a record written after this is caught by refresh().
            self._absorb_events(self.store.read_events())
            for record in self.store.iter_records():
                self._add(record)

    def refresh(self) -> None:
        """Catch up with records other writers created, using their event logs."""
        with self._lock:
            self._absorb_events(self.store.read_events(self._cursor))
            for record_id in list(self._pending):
                self._fetch(record_id)

    def _absorb_events(self, events: Iterable[Event]) -> None:
        for event in events:
            if event.seq > self._cursor.get(event.actor, 0):
                self._cursor[event.actor] = event.seq
            if event.type != "record.created" or not event.record_id:
                continue
            self._event_pos[event.record_id] = EventPos(event.actor, event.seq)
            if event.record_id not in self._records:
                self._pending.add(event.record_id)
        for record_id in list(self._pending):
            self._fetch(record_id)

    def _fetch(self, record_id: str) -> None:
        try:
            record = self.store.get_record(record_id)
        except (RecordNotFound, RecordNotReady):
            return  # not synced here yet; retried on the next refresh
        self._add(record)

    def add(self, record: Record, event: Event | None = None) -> None:
        """Tell the index about a record this process just wrote."""
        with self._lock:
            if event is not None:
                self._event_pos[record.id] = EventPos(event.actor, event.seq)
            self._add(record)

    def _add(self, record: Record) -> None:
        self._pending.discard(record.id)
        if record.id in self._records:
            return
        self._records[record.id] = record
        if record.kind == "annotation":
            field = record.body.get("field")
            if record.parent_id and field in ANNOTATION_FIELDS:
                self._annotations[record.parent_id][field].append(record)
            return
        self._children[record.parent_id].append(record.id)
        if record.kind in ("version", "publish"):
            for pub_id in record.body.get("inputs") or ():
                self._consumers[pub_id].add(record.id)
        if record.kind == "publish" and record.body.get("work_version_id"):
            self._publishes_of_version[record.body["work_version_id"]].add(record.id)

    # Records -------------------------------------------------------------
    def get(self, record_id: str) -> Record:
        """The record, from the index or (if unseen) the store. Raises ``RecordNotFound``."""
        with self._lock:
            record = self._records.get(record_id)
        if record is None:
            record = self.store.get_record(record_id)
            with self._lock:
                self._add(record)
        return record

    def find(self, record_id: str) -> Record | None:
        try:
            return self.get(record_id)
        except (RecordNotFound, RecordNotReady):
            return None

    def records(self, kind: str | None = None) -> list[Record]:
        with self._lock:
            return [r for r in self._records.values() if kind is None or r.kind == kind]

    def children(
        self, parent_id: str | None, kind: str | None = None, *, include_deleted: bool = False
    ) -> list[Record]:
        """Direct children (never annotations), in creation-id order."""
        with self._lock:
            ids = sorted(self._children.get(parent_id, ()))
            out = [self._records[i] for i in ids]
        out = [r for r in out if kind is None or r.kind == kind]
        if not include_deleted:
            out = [r for r in out if not self.is_deleted(r.id)]
        return out

    def lineage(self, record_id: str) -> list[str]:
        """``record_id`` and its ancestors up to the root. Empty if the record is unknown."""
        chain: list[str] = []
        current: str | None = record_id
        while current is not None and current not in chain:
            record = self.find(current)
            if record is None:
                break
            chain.append(current)
            current = record.parent_id
        return chain

    def ancestors(self, record_id: str) -> list[Record]:
        """Parent first, root last."""
        return [self.get(i) for i in self.lineage(record_id)[1:]]

    # Annotations ---------------------------------------------------------
    def annotations(self, target_id: str, field: str) -> list[Record]:
        with self._lock:
            return list(self._annotations.get(target_id, {}).get(field, ()))

    def latest_per_actor(self, target_id: str, field: str) -> list[Record]:
        """Each actor's latest annotation of ``field`` on the target.

        An actor is one user on one machine (``created_by`` + ``host``). Within an
        actor the order is the event ``seq``; only when an annotation has no known
        event does it fall back to ``created_at``, which is safe within one clock.
        Wall clocks of different actors are never compared.
        """
        groups: dict[tuple[str, str], list[Record]] = defaultdict(list)
        for record in self.annotations(target_id, field):
            groups[(record.created_by, record.host)].append(record)
        latest = []
        with self._lock:
            positions = dict(self._event_pos)
        for group in groups.values():
            pos = [positions.get(r.id) for r in group]
            if all(pos) and len({p.actor for p in pos if p}) == 1:
                best = max(group, key=lambda r: positions[r.id].seq)
            else:
                best = max(group, key=lambda r: (r.created_at, r.id))
            latest.append(best)
        return sorted(latest, key=lambda r: r.id)

    def current(self, target_id: str, field: str) -> Record | None:
        """The single annotation to show: the target creator's, else the greatest id."""
        candidates = self.latest_per_actor(target_id, field)
        if not candidates:
            return None
        target = self.find(target_id)
        if target is not None:
            own = [r for r in candidates if r.created_by == target.created_by]
            if own:
                return max(own, key=lambda r: r.id)
        return max(candidates, key=lambda r: r.id)

    def value(self, target_id: str, field: str, default=None):
        record = self.current(target_id, field)
        return default if record is None else record.body.get("value")

    def label(self, record_id: str) -> str:
        """The current label, or the name the record was created with."""
        record = self.get(record_id)
        return self.value(record_id, "label", record.body.get("name", ""))

    def status(self, record_id: str) -> str | None:
        return self.value(record_id, "status")

    def tags(self, record_id: str) -> list[str]:
        return list(self.value(record_id, "tag", []) or [])

    def notes(self, record_id: str) -> list[Record]:
        """Every note annotation (notes are a log, not a single value)."""
        return self.annotations(record_id, "note")

    def is_deleted(self, record_id: str) -> bool:
        return self.value(record_id, "deleted", False) is True

    # Versions and publishes ----------------------------------------------
    def versions(self, work_id: str, *, include_deleted: bool = False) -> list[Record]:
        out = self.children(work_id, "version", include_deleted=include_deleted)
        return sorted(out, key=lambda r: int(r.body.get("number", 0)))

    def latest_version(self, work_id: str) -> Record | None:
        versions = self.versions(work_id)
        return versions[-1] if versions else None

    def publishes(self, product_id: str, *, include_deleted: bool = False) -> list[Record]:
        out = self.children(product_id, "publish", include_deleted=include_deleted)
        return sorted(out, key=lambda r: int(r.body.get("number", 0)))

    def publishes_of_version(self, version_id: str) -> list[Record]:
        """Publishes made from a work version, deleted ones included (they still froze it)."""
        with self._lock:
            ids = sorted(self._publishes_of_version.get(version_id, ()))
            return [self._records[i] for i in ids]

    def consumers_of(self, publish_id: str, *, include_deleted: bool = False) -> list[Record]:
        with self._lock:
            ids = sorted(self._consumers.get(publish_id, ()))
            out = [self._records[i] for i in ids]
        if not include_deleted:
            out = [r for r in out if not self.is_deleted(r.id)]
        return out

    # Access control --------------------------------------------------------
    def grants_for(self, principal_id: str) -> list[Record]:
        return [
            g
            for g in self.records("grant")
            if g.body.get("principal_id") == principal_id and not self.is_deleted(g.id)
        ]
