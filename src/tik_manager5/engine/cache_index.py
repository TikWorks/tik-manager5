"""``CacheIndex``: the engine's ``IndexPort`` over the SQLite ``LocalCache``.

``Engine(store, root, principal, index=LocalCache(path, store))`` wraps the cache in
this adapter, so the engine asks the same questions of a disk-backed index as of the
in-memory ``ProjectIndex`` and gets the same answers. The cache stays disposable:
deleting its file changes speed, never results.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from tik_manager5.cache.local import LocalCache
from tik_manager5.core.errors import RecordNotFound, RecordNotReady, SchemaTooNew
from tik_manager5.core.records import Record
from tik_manager5.engine.index import (
    IndexPort,
    ProjectIndex,
    logical_parent,
    looped_head,
    looped_moves,
    ordered_children,
)
from tik_manager5.store.port import Event, StorePort

__all__ = ["CacheIndex", "as_index"]


class CacheIndex:
    """Adapts ``LocalCache`` to ``IndexPort``. Builds the cache on construction."""

    def __init__(self, cache: LocalCache, *, load: bool = True):
        self.cache = cache
        if load:
            cache.refresh()  # a new or reset cache rebuilds here

    @property
    def store(self) -> StorePort:
        return self.cache.store

    # Loading -------------------------------------------------------------
    def refresh(self):
        return self.cache.refresh()

    def rebuild(self):
        return self.cache.rebuild()

    def cursor(self) -> dict[str, int]:
        return self.cache.marks()

    def add(self, record: Record, event: Event | None = None) -> None:
        self.cache.add(record, (event.actor, event.seq) if event is not None else None)

    # Records -------------------------------------------------------------
    def get(self, record_id: str) -> Record:
        record = self.cache.get(record_id)
        if record is None:
            record = self.store.get_record(record_id)  # raises RecordNotFound
            self.cache.add(record)
        return record

    def find(self, record_id: str) -> Record | None:
        """None for an unknown, unsynced or newer-TM5 record; ``get`` still raises."""
        try:
            return self.get(record_id)
        except (RecordNotFound, RecordNotReady, SchemaTooNew):
            return None

    def records(self, kind: str | None = None) -> list[Record]:
        return self.cache.records(kind)

    def count(self) -> int:
        return self.cache.count()

    def _created_children(
        self, parent_id: str | None, kind: str | None, include_deleted: bool
    ) -> list[Record]:
        if parent_id is None:
            return [
                r
                for r in self.cache.records(kind)
                if r.parent_id is None
                and r.kind != "annotation"
                and (include_deleted or not self.cache.is_deleted(r.id))
            ]
        return self.cache.children(parent_id, kind, include_deleted=include_deleted)

    def children(
        self, parent_id: str | None, kind: str | None = None, *, include_deleted: bool = False
    ) -> list[Record]:
        if kind == "annotation":
            return []  # annotations are never children; ask for them by field
        out = self._created_children(parent_id, kind, include_deleted)
        moved = self.cache.annotation_targets("parent")
        if moved:
            # every id in ``moved`` has moved: skip parent_of's own annotation_targets scan
            out = [r for r in out if r.id not in moved or logical_parent(self, r) == parent_id]
            have = {r.id for r in out}
            for record_id in sorted(moved - have):
                record = self.find(record_id)
                if record is None or record.id in have or (kind and record.kind != kind):
                    continue
                if record.kind == "annotation" or logical_parent(self, record) != parent_id:
                    continue
                if include_deleted or not self.cache.is_deleted(record_id):
                    out.append(record)
        return ordered_children(self, parent_id, out)

    def folder_children(self, parent_id: str | None) -> list[Record]:
        return self._created_children(parent_id, None, True)

    def parent_of(self, record_id: str) -> str | None:
        record = self.get(record_id)
        return logical_parent(self, record, record_id in self.cache.annotation_targets("parent"))

    def lineage(self, record_id: str) -> list[str]:
        chain: list[str] = []
        current: str | None = record_id
        moved = self.cache.annotation_targets("parent")
        while current is not None and current not in chain:
            record = self.find(current)
            if record is None:
                break
            chain.append(current)
            current = logical_parent(self, record, current in moved)
        return chain

    def ancestors(self, record_id: str) -> list[Record]:
        return [self.get(i) for i in self.lineage(record_id)[1:]]

    # Annotations ---------------------------------------------------------
    def value(self, target_id: str, field: str, default: Any = None) -> Any:
        return self.cache.resolve(target_id, field, default)

    def current(self, target_id: str, field: str) -> Record | None:
        ranked = self.cache.annotations(target_id, field)
        return ranked[0] if ranked else None

    def latest_per_actor(self, target_id: str, field: str) -> list[Record]:
        return sorted(self.cache.annotations(target_id, field), key=lambda r: r.id)

    def conflicts(self, target_id: str, field: str) -> list[Record]:
        return self.cache.conflicts(target_id, field) or looped_head(self, target_id, field)

    def conflicted_fields(self, target_ids: Iterable[str] | None = None) -> list[tuple[str, str]]:
        wanted = None if target_ids is None else set(target_ids)
        found = set(self.cache.conflicted_fields(wanted))
        moved = self.cache.annotation_targets("parent")
        if wanted is not None:
            moved &= wanted
        found.update((i, "parent") for i in looped_moves(self, moved))
        return sorted(found)

    def annotations(self, target_id: str, field: str) -> list[Record]:
        """Every annotation of ``field`` on the target, as ``ProjectIndex.annotations``."""
        return [
            r
            for r in self.cache.children(target_id, "annotation", include_deleted=True)
            if r.body.get("field") == field
        ]

    def event_of(self, record_id: str) -> tuple[str, int | None]:
        self.get(record_id)  # raises RecordNotFound
        return self.cache.event_of(record_id)

    def notes(self, record_id: str) -> list[Record]:
        return [
            r
            for r in self.cache.children(record_id, "annotation", include_deleted=True)
            if r.body.get("field") == "note"
        ]

    def label(self, record_id: str) -> str:
        record = self.get(record_id)
        label = self.cache.label(record_id)
        if label is None:
            name = record.body.get("name", "")
            return name if isinstance(name, str) else ""
        return label

    def status(self, record_id: str) -> str | None:
        return self.value(record_id, "status")

    def tags(self, record_id: str) -> list[str]:
        return list(self.value(record_id, "tag", []) or [])

    def is_deleted(self, record_id: str) -> bool:
        return self.cache.is_deleted(record_id)

    def metadata_keys(self, target_id: str) -> list[str]:
        return self.cache.metadata_keys(target_id)

    def annotated_fields(self, target_id: str, prefix: str) -> list[str]:
        return self.cache.annotated_fields(target_id, prefix)

    # Work versions and publish versions --------------------------------
    def work_versions(self, work_id: str, *, include_deleted: bool = False) -> list[Record]:
        return self.cache.work_versions(work_id, include_deleted=include_deleted)

    def latest_work_version(self, work_id: str) -> Record | None:
        return self.cache.latest_work_version(work_id)

    def publish_versions(self, publish_id: str, *, include_deleted: bool = False) -> list[Record]:
        return self.cache.publish_versions(publish_id, include_deleted=include_deleted)

    def publish_versions_of_work_version(self, work_version_id: str) -> list[Record]:
        """Deleted publish versions included: they still froze the work version."""
        return self.cache.publish_versions_of_work_version(work_version_id)

    def work_version_by_scene_path(self, rel_path: str) -> Record | None:
        return self.cache.work_version_by_scene_path(rel_path)

    def annotation_targets(self, field: str) -> list[str]:
        """The records that carry an annotation of ``field`` (an ``input.<id>`` ingest)."""
        return sorted(self.cache.annotation_targets(field))

    def consumers_of(
        self, publish_version_id: str, *, include_deleted: bool = False
    ) -> list[Record]:
        out = self.cache.consumers_of(publish_version_id)
        if not include_deleted:
            out = [r for r in out if not self.cache.is_deleted(r.id)]
        return out

    # Access control --------------------------------------------------------
    def grants_for(self, principal_id: str) -> list[Record]:
        return [
            g
            for g in self.cache.records("grant", include_deleted=False)
            if g.body.get("principal_id") == principal_id
        ]


def as_index(source: IndexPort | LocalCache | StorePort) -> IndexPort:
    """An ``IndexPort`` for ``source``: itself, a ``CacheIndex`` over a cache, or a new
    ``ProjectIndex`` over a store."""
    if isinstance(source, LocalCache):
        return CacheIndex(source)
    if isinstance(source, IndexPort):
        return source
    return ProjectIndex(source)
