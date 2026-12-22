"""Everything about one record, for the hub's Info view (TM5-160).

``record_info`` gathers a record's envelope, body and meta (``meta.tm4`` included), who
wrote it and the writer's own count of its writes, every annotation ever made on it (its
history: notes, renames, deletes, live and promote, conflicts), where it is on disk, and
the records it names (parent chain, the version it was continued from, its source).

Dates are the writer's clock: ``created_at`` as the machine that wrote the record read it.
Nothing here orders records of different machines by those clocks; history is grouped per
field, then per writer (actor) by that writer's own event count (seq).
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core.errors import TikError
from tik_manager5.core.records import Record
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.locations import locate

__all__ = ["record_info"]

#: Body fields that name another record, and what they mean.
_REFERENCES = (
    ("derived_from", "continued from"),
    ("from_publish_version", "worked from publish version"),
    ("work_version_id", "published from"),
)


def _ref(ctx: EngineContext, record_id: str, role: str) -> dict[str, Any]:
    found = ctx.index.find(record_id)
    if found is None:
        return {"role": role, "id": record_id, "kind": None, "label": "(not synced here)"}
    label = ctx.index.label(record_id)
    number = found.body.get("number")
    if found.kind in ("work_version", "publish_version") and number:
        label = f"v{int(number):03d}"
    return {"role": role, "id": record_id, "kind": found.kind, "label": label}


def _written(ctx: EngineContext, record: Record) -> dict[str, Any]:
    actor, seq = ctx.index.event_of(record.id)
    return {
        "actor": actor,
        "seq": seq,
        "by": record.created_by,
        "host": record.host,
        "clock": record.created_at,
    }


def record_info(ctx: EngineContext, record: Record) -> dict[str, Any]:
    """The Info view of ``record``: ``{envelope, written, body, meta, current, history,
    references, where}`` (docs/source/developers_guide/sidecar_protocol.md, ``records.info``)."""
    index = ctx.index
    history: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for field in index.annotated_fields(record.id, ""):
        winner = index.current(record.id, field)
        heads = {r.id for r in index.conflicts(record.id, field)}
        if field != "note":
            current[field] = None if winner is None else winner.body.get("value")
        for annotation in index.annotations(record.id, field):
            entry = _written(ctx, annotation)
            entry.update(
                {
                    "id": annotation.id,
                    "field": field,
                    "value": annotation.body.get("value"),
                    "current": winner is not None and winner.id == annotation.id,
                    "conflicted": annotation.id in heads,
                }
            )
            history.append(entry)
    history.sort(
        key=lambda h: (
            h["field"],
            h["actor"],
            -1 if h["seq"] is None else h["seq"],
            h["id"],
        )
    )
    references = [_ref(ctx, a.id, "under") for a in index.ancestors(record.id)]
    for key, role in _REFERENCES:
        value = record.body.get(key)
        if isinstance(value, str) and value:
            references.append(_ref(ctx, value, role))
    for value in record.body.get("inputs") or ():
        if isinstance(value, str) and value:
            references.append(_ref(ctx, value, "input"))
    try:
        where: dict[str, Any] | None = locate(ctx, record)
    except (TikError, ValueError, KeyError):
        where = None
    envelope = record.to_dict()
    del envelope["body"], envelope["meta"]
    envelope["revision"] = record.revision
    return {
        "envelope": envelope,
        "label": index.label(record.id),
        "written": _written(ctx, record),
        "body": record.body,
        "meta": record.meta,
        "current": current,
        "history": history,
        "references": references,
        "where": where,
    }
