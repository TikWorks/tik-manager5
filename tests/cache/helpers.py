"""Builders shared by the cache tests: write records the way the engine does."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from tik_manager5.core.errors import RecordNotFound, RecordNotReady
from tik_manager5.core.records import Record
from tik_manager5.store.memory import MemoryBackend, MemoryStore


def write(store: MemoryStore, record: Record, *, event: bool = True) -> Record:
    """Put a record and append its ``record.created`` event, as the engine does."""
    store.put_record(record)
    if event:
        store.append_event(
            "record.created",
            record.id,
            {"kind": record.kind, "parent_id": record.parent_id},
        )
    return record


def make(
    store: MemoryStore,
    kind: str,
    parent_id: str | None,
    body: dict[str, Any] | None = None,
    *,
    by: str = "arda",
    host: str = "ws1",
    created_at: str | None = None,
    event: bool = True,
) -> Record:
    record = Record.new(kind, parent_id, by, body or {}, host=host)
    if created_at is not None:
        record = replace(record, created_at=created_at)
    return write(store, record, event=event)


def annotate(store: MemoryStore, target: Record, field: str, value: Any, **kwargs: Any) -> Record:
    return make(store, "annotation", target.id, {"field": field, "value": value}, **kwargs)


class FlakyStore(MemoryStore):
    """A MemoryStore that can pretend records are half-written or not synced yet."""

    def __init__(self, actor: str, backend: MemoryBackend | None = None):
        super().__init__(actor, backend)
        self.not_ready: set[str] = set()
        self.hidden: set[str] = set()

    def get_record(self, record_id: str) -> Record:
        if record_id in self.not_ready:
            raise RecordNotReady(record_id)
        if record_id in self.hidden:
            raise RecordNotFound(record_id)
        return super().get_record(record_id)

    def iter_records(self, kind: str | None = None, *, skip_unreadable: bool = False):
        for record in super().iter_records(kind, skip_unreadable=skip_unreadable):
            if record.id not in self.not_ready and record.id not in self.hidden:
                yield record


def snapshot(cache, ids) -> dict:
    """Every query's answer for ``ids``, for comparing two caches."""
    out = {}
    for rid in sorted(ids):
        out[rid] = (
            cache.get(rid),
            cache.label(rid),
            cache.is_deleted(rid),
            [r.id for r in cache.children(rid)],
            [r.id for r in cache.children(rid, include_deleted=True)],
            [r.id for r in cache.work_versions(rid)],
            getattr(cache.latest_work_version(rid), "id", None),
            [r.id for r in cache.publish_versions(rid)],
            [r.id for r in cache.consumers_of(rid)],
            cache.inputs_of(rid),
            [r.id for r in cache.ancestors(rid)],
            [r.id for r in cache.annotations(rid, "label")],
            cache.resolve(rid, "status"),
        )
    return out
