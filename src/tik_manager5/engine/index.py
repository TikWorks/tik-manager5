"""The query surface over records, built in memory from ``store.iter_records()``.

Every read question the engine asks (children, current label, is deleted,
work versions of a work, consumers of a publish version, grants) goes through
``ProjectIndex`` so the disposable SQLite cache can replace it later with the
same methods. It catches up from event logs (``refresh``) instead of rescanning.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from tik_manager5.core.annotations import (
    ANNOTATION_FIELDS,
    AnnotationRef,
    Resolution,
    annotation_actor,
    is_annotation_field,
    resolve_annotations,
    supersedes_of,
)
from tik_manager5.core.errors import RecordNotFound, RecordNotReady, SchemaTooNew
from tik_manager5.core.metadata import key_of
from tik_manager5.core.records import Record
from tik_manager5.core.scenes import pick_scene_work_version, scene_key
from tik_manager5.store.port import Event, StorePort

__all__ = [
    "ANNOTATION_FIELDS",
    "MOVABLE_KINDS",
    "logical_parent",
    "find_known",
    "ordered_children",
    "is_annotation_field",
    "IndexPort",
    "ProjectIndex",
    "EventPos",
    "scene_key",
    "pick_scene_work_version",
]

log = logging.getLogger(__name__)


#: The kinds a ``parent`` annotation moves (TM5-171).
MOVABLE_KINDS = ("subproject", "task")


def logical_parent(index: IndexPort, record: Record, moved: bool = True) -> str | None:
    """Where ``record`` sits in the tree: its ``parent`` annotation's id when it was moved
    (and that record is known), else the parent it was created under. ``moved`` False
    skips the annotation lookup for a record known never to have moved."""
    if moved and record.kind in MOVABLE_KINDS:
        value = index.value(record.id, "parent")
        if isinstance(value, str) and value and value != record.id:
            if index.find(value) is not None:
                return value
    return record.parent_id


def find_known(index: IndexPort, record_id: str) -> Record | None:
    """``index.find`` that still raises ``SchemaTooNew``: None only when the record is
    unknown or not yet synced. For callers that must not mistake a record a newer TM5
    wrote for a missing one (the studio record, a pointer's current version)."""
    try:
        return index.get(record_id)
    except (RecordNotFound, RecordNotReady):
        return None


def ordered_children(
    index: IndexPort, parent_id: str | None, records: list[Record]
) -> list[Record]:
    """Children in id order, except a task's categories, which follow its
    ``category_order`` annotation (ids it lists first, in that order; the rest by id)."""
    out = sorted(records, key=lambda r: r.id)
    if parent_id is None or not any(r.kind == "category" for r in out):
        return out
    order = index.value(parent_id, "category_order")
    if not isinstance(order, list) or not order:
        return out
    rank = {rid: i for i, rid in enumerate(order) if isinstance(rid, str)}
    return sorted(out, key=lambda r: (rank.get(r.id, len(rank)), r.id))


@dataclass(frozen=True)
class EventPos:
    actor: str
    seq: int


@runtime_checkable
class IndexPort(Protocol):
    """The read surface the engine and ``GrantPolicy`` need from an index.

    Implemented by ``ProjectIndex`` (in memory) and ``tik_manager5.engine.cache_index.CacheIndex``
    (over the SQLite ``LocalCache``). Both answer every query identically:

    - ``get`` raises ``RecordNotFound`` for an unknown id and falls back to the store;
      ``find`` returns None instead.
    - ``children`` never returns annotations, is ordered by id and hides deleted
      records unless ``include_deleted``.
    - ``work_versions`` and ``publish_versions`` are ordered by claimed ``body.number``.
    - ``label`` is the resolved ``label`` annotation, else ``body.name``, else "".
    - annotation values follow ``tik_manager5.core.annotations.resolve_annotations`` (latest change
      wins); ``conflicts`` lists competing heads, winner first, or nothing.
    """

    @property
    def store(self) -> StorePort: ...

    def refresh(self) -> Any:
        """Catch up with other writers from their event logs."""
        ...

    def rebuild(self) -> Any:
        """Forget everything and rescan the store."""
        ...

    def add(self, record: Record, event: Event | None = None) -> None:
        """Index a record this process just wrote."""
        ...

    def get(self, record_id: str) -> Record: ...

    def find(self, record_id: str) -> Record | None:
        """None when the record is unknown, not yet synced, or written by a newer TM5."""
        ...

    def records(self, kind: str | None = None) -> list[Record]: ...

    def count(self) -> int:
        """How many records are indexed (``len(records())`` without building the list).
        Records are write-once, so it only grows."""
        ...

    def children(
        self, parent_id: str | None, kind: str | None = None, *, include_deleted: bool = False
    ) -> list[Record]: ...

    def lineage(self, record_id: str) -> list[str]: ...

    def ancestors(self, record_id: str) -> list[Record]: ...

    def parent_of(self, record_id: str) -> str | None:
        """The record's logical parent: where a ``parent`` annotation moved it, else the
        parent it was created under (TM5-171). ``children``, ``lineage`` and
        ``ancestors`` follow it; paths on disk never do."""
        ...

    def folder_children(self, parent_id: str | None) -> list[Record]:
        """Records created under ``parent_id`` (deleted ones and those moved away too):
        the ones whose folders sit in its folder. Never annotations; by id."""
        ...

    def value(self, target_id: str, field: str, default: Any = None) -> Any: ...

    def current(self, target_id: str, field: str) -> Record | None: ...

    def latest_per_actor(self, target_id: str, field: str) -> list[Record]: ...

    def conflicts(self, target_id: str, field: str) -> list[Record]:
        """The concurrent heads of ``field`` (winner first), or [] when there is no conflict."""
        ...

    def conflicted_fields(self, target_ids: Iterable[str] | None = None) -> list[tuple[str, str]]:
        """Every (target id, field) whose ``conflicts`` is not empty, sorted. Annotation
        fields only (``metadata.<key>`` included); a target need not be indexed. With
        ``target_ids``, only those targets (None: the whole project)."""
        ...

    def notes(self, record_id: str) -> list[Record]: ...

    def cursor(self) -> dict[str, int]:
        """The per-actor seq of the last event absorbed (a copy): the end of every log as
        of the last refresh."""
        ...

    def event_of(self, record_id: str) -> tuple[str, int | None]:
        """(actor, seq) of the record's ``record.created`` event: the writer and its own
        count, which order one writer's records. ``created_by@host`` and None when no
        event names it (found by a scan)."""
        ...

    def metadata_keys(self, target_id: str) -> list[str]:
        """Keys with at least one ``metadata.<key>`` annotation on the target, sorted. The
        latest of them may be null (unset): resolve each with ``value``."""
        ...

    def annotated_fields(self, target_id: str, prefix: str) -> list[str]:
        """Fields starting with ``prefix`` that have at least one annotation on the target,
        sorted (``setting.preview.`` lists a project's preview settings). The latest of
        them may be null: resolve each with ``value``."""
        ...

    def label(self, record_id: str) -> str: ...

    def status(self, record_id: str) -> str | None: ...

    def tags(self, record_id: str) -> list[str]: ...

    def is_deleted(self, record_id: str) -> bool: ...

    def work_versions(self, work_id: str, *, include_deleted: bool = False) -> list[Record]: ...

    def latest_work_version(self, work_id: str) -> Record | None: ...

    def publish_versions(
        self, publish_id: str, *, include_deleted: bool = False
    ) -> list[Record]: ...

    def publish_versions_of_work_version(self, work_version_id: str) -> list[Record]: ...

    def work_version_by_scene_path(self, rel_path: str) -> Record | None:
        """The live (not deleted) work version whose ``scene_path`` is ``rel_path``.

        An indexed lookup, matched through ``scene_key``; None when there is none.
        """
        ...

    def consumers_of(
        self, publish_version_id: str, *, include_deleted: bool = False
    ) -> list[Record]: ...

    def grants_for(self, principal_id: str) -> list[Record]: ...


class ProjectIndex:
    def __init__(self, store: StorePort, *, load: bool = True):
        self.store = store
        self._lock = threading.RLock()
        self._clear()
        if load:
            self.rebuild()

    def _clear(self) -> None:
        self._records: dict[str, Record] = {}
        # kind -> record ids, in the order they were indexed
        self._by_kind: dict[str, list[str]] = defaultdict(list)
        self._children: dict[str | None, list[str]] = defaultdict(list)
        # target id -> field -> annotation records
        self._annotations: dict[str, dict[str, list[Record]]] = defaultdict(
            lambda: defaultdict(list)
        )
        # publish version id -> ids of work versions and publish versions listing it in inputs
        self._consumers: dict[str, set[str]] = defaultdict(set)
        # work version id -> publish version ids made from it
        self._publish_versions_of: dict[str, set[str]] = defaultdict(set)
        # scene_key(scene_path) -> work version ids
        self._by_scene: dict[str, set[str]] = defaultdict(set)
        self._event_pos: dict[str, EventPos] = {}
        # ids of records with a ``parent`` annotation (moved at least once, TM5-171)
        self._moved: set[str] = set()
        self._cursor: dict[str, int] = {}
        self._pending: set[str] = set()

    # Loading -------------------------------------------------------------
    def rebuild(self) -> None:
        """Forget everything and rescan every record."""
        with self._lock:
            self._clear()
            # Read the logs first: a record written after this is caught by refresh().
            self._absorb_events(self.store.read_events())
            for record in self.store.iter_records(skip_unreadable=True):
                self._add(record)
            # Only the ids the scan missed are fetched one by one (as LocalCache.rebuild).
            for record_id in list(self._pending):
                self._fetch(record_id)

    def refresh(self) -> None:
        """Catch up with records other writers created, using their event logs."""
        with self._lock:
            self._absorb_events(self.store.read_events(self._cursor))
            for record_id in list(self._pending):
                self._fetch(record_id)

    def cursor(self) -> dict[str, int]:
        """The per-actor seq of the last event absorbed (a copy)."""
        with self._lock:
            return dict(self._cursor)

    def _absorb_events(self, events: Iterable[Event]) -> None:
        for event in events:
            if event.seq > self._cursor.get(event.actor, 0):
                self._cursor[event.actor] = event.seq
            if event.type != "record.created" or not event.record_id:
                continue
            self._event_pos[event.record_id] = EventPos(event.actor, event.seq)
            if event.record_id not in self._records:
                self._pending.add(event.record_id)

    def _fetch(self, record_id: str) -> None:
        try:
            record = self.store.get_record(record_id)
        except (RecordNotFound, RecordNotReady):
            return  # not synced here yet; retried on the next refresh
        except SchemaTooNew as exc:
            log.warning("index: skipping %s: %s", record_id, exc)
            self._pending.discard(record_id)  # a newer TM5 wrote it; asking again won't help
            return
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
        self._by_kind[record.kind].append(record.id)
        if record.kind == "annotation":
            field = record.body.get("field")
            if record.parent_id and is_annotation_field(field):
                self._annotations[record.parent_id][field].append(record)
                if field == "parent":
                    self._moved.add(record.parent_id)
            return
        self._children[record.parent_id].append(record.id)
        if record.kind in ("work_version", "publish_version"):
            for input_id in record.body.get("inputs") or ():
                self._consumers[input_id].add(record.id)
        if record.kind == "work_version" and isinstance(record.body.get("scene_path"), str):
            self._by_scene[scene_key(record.body["scene_path"])].add(record.id)
        if record.kind == "publish_version" and record.body.get("work_version_id"):
            self._publish_versions_of[record.body["work_version_id"]].add(record.id)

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
        """None for an unknown, unsynced or newer-TM5 record; ``get`` still raises."""
        try:
            return self.get(record_id)
        except (RecordNotFound, RecordNotReady, SchemaTooNew):
            return None

    def records(self, kind: str | None = None) -> list[Record]:
        with self._lock:
            if kind is None:
                return list(self._records.values())
            return [self._records[i] for i in self._by_kind.get(kind, ())]

    def count(self) -> int:
        with self._lock:
            return len(self._records)

    def children(
        self, parent_id: str | None, kind: str | None = None, *, include_deleted: bool = False
    ) -> list[Record]:
        """Direct children (never annotations) under their logical parent, in creation-id
        order (a task's categories in its ``category_order``)."""
        with self._lock:
            ids = set(self._children.get(parent_id, ()))
            moved = set(self._moved)
        ids = {i for i in ids if i not in moved or self.parent_of(i) == parent_id}
        ids |= {i for i in moved - ids if i in self._records and self.parent_of(i) == parent_id}
        with self._lock:
            out = [self._records[i] for i in ids]
        out = [r for r in out if kind is None or r.kind == kind]
        if not include_deleted:
            out = [r for r in out if not self.is_deleted(r.id)]
        return ordered_children(self, parent_id, out)

    def folder_children(self, parent_id: str | None) -> list[Record]:
        with self._lock:
            return [self._records[i] for i in sorted(self._children.get(parent_id, ()))]

    def parent_of(self, record_id: str) -> str | None:
        record = self.get(record_id)
        with self._lock:
            moved = record_id in self._moved
        return logical_parent(self, record, moved)

    def lineage(self, record_id: str) -> list[str]:
        """``record_id`` and its logical ancestors up to the root. Empty if the record is
        unknown."""
        chain: list[str] = []
        current: str | None = record_id
        while current is not None and current not in chain:
            record = self.find(current)
            if record is None:
                break
            chain.append(current)
            with self._lock:
                moved = current in self._moved
            current = logical_parent(self, record, moved)
        return chain

    def ancestors(self, record_id: str) -> list[Record]:
        """Parent first, root last."""
        return [self.get(i) for i in self.lineage(record_id)[1:]]

    # Annotations ---------------------------------------------------------
    def annotations(self, target_id: str, field: str) -> list[Record]:
        with self._lock:
            return list(self._annotations.get(target_id, {}).get(field, ()))

    def _resolve(self, target_id: str, field: str) -> tuple[Resolution, dict[str, Record]]:
        """Resolve one (target, field) by ``tik_manager5.core.annotations`` (latest change wins)."""
        records = {r.id: r for r in self.annotations(target_id, field)}
        with self._lock:
            positions = {rid: self._event_pos.get(rid) for rid in records}
        refs = []
        for record in records.values():
            pos = positions[record.id]
            actor, seq = annotation_actor(
                record.created_by, record.host, (pos.actor, pos.seq) if pos else None
            )
            refs.append(
                AnnotationRef(
                    record.id,
                    record.created_by,
                    record.created_at,
                    actor,
                    seq,
                    record.body.get("value"),
                    supersedes_of(record.body),
                )
            )
        return resolve_annotations(refs), records

    def latest_per_actor(self, target_id: str, field: str) -> list[Record]:
        """Each actor's latest annotation of ``field`` on the target, ordered by id.

        The actor is the one of the annotation's ``record.created`` event, else
        ``created_by@host``; see ``tik_manager5.core.annotations``. A new annotation
        supersedes these.
        """
        res, records = self._resolve(target_id, field)
        return [records[a.id] for a in res.latest]

    def current(self, target_id: str, field: str) -> Record | None:
        """The single annotation to show: the head nothing supersedes (greatest id on a tie)."""
        res, records = self._resolve(target_id, field)
        return records[res.winner.id] if res.winner is not None else None

    def conflicts(self, target_id: str, field: str) -> list[Record]:
        """Concurrent heads, winner first; [] when one value is unambiguous."""
        res, records = self._resolve(target_id, field)
        return [records[a.id] for a in res.heads] if res.conflicted else []

    def conflicted_fields(self, target_ids: Iterable[str] | None = None) -> list[tuple[str, str]]:
        """Every conflicted (target id, field), sorted; only ``target_ids``' when given.

        Only a (target, field) written by two or more actors can have competing heads (each
        actor contributes at most its latest annotation), so only those are resolved.
        """
        with self._lock:
            if target_ids is None:
                scope = list(self._annotations.items())
            else:
                scope = [
                    (t, self._annotations[t]) for t in set(target_ids) if t in self._annotations
                ]
            candidates = [
                (target_id, field)
                for target_id, fields in scope
                for field, records in fields.items()
                if len({self._actor_of(r) for r in records}) > 1
            ]
        return sorted(c for c in candidates if self._resolve(*c)[0].conflicted)

    def _actor_of(self, record: Record) -> str:
        pos = self._event_pos.get(record.id)
        event = (pos.actor, pos.seq) if pos else None
        return annotation_actor(record.created_by, record.host, event)[0]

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

    def event_of(self, record_id: str) -> tuple[str, int | None]:
        record = self.get(record_id)
        with self._lock:
            pos = self._event_pos.get(record_id)
        return annotation_actor(
            record.created_by, record.host, (pos.actor, pos.seq) if pos else None
        )

    def is_deleted(self, record_id: str) -> bool:
        return self.value(record_id, "deleted", False) is True

    def metadata_keys(self, target_id: str) -> list[str]:
        with self._lock:
            fields = list(self._annotations.get(target_id, {}))
        return sorted(k for k in map(key_of, fields) if k is not None)

    def annotated_fields(self, target_id: str, prefix: str) -> list[str]:
        with self._lock:
            fields = list(self._annotations.get(target_id, {}))
        return sorted(f for f in fields if f.startswith(prefix))

    # Work versions and publish versions --------------------------------
    def work_versions(self, work_id: str, *, include_deleted: bool = False) -> list[Record]:
        out = self.children(work_id, "work_version", include_deleted=include_deleted)
        return sorted(out, key=lambda r: int(r.body.get("number", 0)))

    def latest_work_version(self, work_id: str) -> Record | None:
        work_versions = self.work_versions(work_id)
        return work_versions[-1] if work_versions else None

    def publish_versions(self, publish_id: str, *, include_deleted: bool = False) -> list[Record]:
        out = self.children(publish_id, "publish_version", include_deleted=include_deleted)
        return sorted(out, key=lambda r: int(r.body.get("number", 0)))

    def publish_versions_of_work_version(self, work_version_id: str) -> list[Record]:
        """Publish versions made from a work version, deleted ones included (they froze it)."""
        with self._lock:
            ids = sorted(self._publish_versions_of.get(work_version_id, ()))
            return [self._records[i] for i in ids]

    def work_version_by_scene_path(self, rel_path: str) -> Record | None:
        with self._lock:
            ids = sorted(self._by_scene.get(scene_key(rel_path), ()))
            found = [self._records[i] for i in ids]
        return pick_scene_work_version(rel_path, [r for r in found if not self.is_deleted(r.id)])

    def consumers_of(
        self, publish_version_id: str, *, include_deleted: bool = False
    ) -> list[Record]:
        with self._lock:
            ids = sorted(self._consumers.get(publish_version_id, ()))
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
