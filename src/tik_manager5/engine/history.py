"""A record's history (TM5-125): who changed what, from which machine, in causal order.

Every change to a record is a write-once annotation, so the history is the record's
creation followed by its annotations. They are never ordered by wall clock across
machines: one actor's (``created_by@host``) changes keep their own order, and a change that
superseded another (``body.supersedes``) comes after it. Two changes of the same field
that nothing orders against each other were concurrent: they are grouped by actor and
marked ``concurrent``. ``at`` is
the writer's own clock, shown, never used to order.

Standard library only.
"""

from __future__ import annotations

import heapq
from typing import Any

from tik_manager5.core.annotations import annotation_actor
from tik_manager5.core.records import Record

__all__ = ["causal_order", "history", "newest_first"]


def _name(rights, principal_id: str, names: dict[str, str] | None = None) -> str:
    fallback = (names or {}).get(principal_id, principal_id)
    if rights is None:
        return fallback
    try:
        person = rights.person_for(principal_id)
    except Exception:  # noqa: BLE001 - a studio that cannot be read names nobody
        person = None
    return person.display_name if person is not None else fallback


def _actor(record: Record) -> str:
    return annotation_actor(record.created_by, record.host, None)[0]


def causal_order(annotations: list[Record]) -> list[tuple[Record, bool]]:
    """Causal order: within an actor by its own clock, across actors by ``supersedes``.
    Each with whether something else is concurrent with it."""
    by_actor: dict[str, list[Record]] = {}
    for record in annotations:
        by_actor.setdefault(_actor(record), []).append(record)
    position: dict[str, tuple[str, int]] = {}
    after: dict[str, set[str]] = {r.id: set() for r in annotations}
    for actor, records in by_actor.items():
        # One machine's clock orders that machine's own writes only.
        records.sort(key=lambda r: (r.created_at, r.id))
        for i, record in enumerate(records):
            position[record.id] = (actor, i)
            if i:
                after[record.id].add(records[i - 1].id)
    for record in annotations:
        for older in record.body.get("supersedes") or ():
            if older in after:
                after[record.id].add(str(older))
    # x is concurrent with y when neither comes (transitively) after the other. Depth
    # first with an explicit stack: one actor's chain of writes can be thousands long.
    ancestors: dict[str, set[str]] = {}
    for root in after:
        if root in ancestors:
            continue
        stack = [(root, iter(after[root]), set())]
        on_stack = {root}
        while stack:
            rid, deps, reached = stack[-1]
            for dep in deps:
                if dep in on_stack:
                    continue  # a cycle (a hand-written record)
                reached.add(dep)
                if dep in ancestors:
                    reached |= ancestors[dep]
                    continue
                stack.append((dep, iter(after[dep]), set()))
                on_stack.add(dep)
                break
            else:
                stack.pop()
                on_stack.discard(rid)
                ancestors[rid] = reached
                if stack:
                    stack[-1][2].update(reached)

    ids = list(after)
    field_of = {r.id: r.body.get("field") for r in annotations}
    # Only changes of the same field compete; other fields' writes are simply unordered.
    same_field: dict[Any, list[str]] = {}
    for rid in ids:
        same_field.setdefault(field_of[rid], []).append(rid)
    concurrent = {
        rid: any(
            other != rid and other not in ancestors[rid] and rid not in ancestors[other]
            for other in same_field[field_of[rid]]
        )
        for rid in ids
    }
    waiting = {rid: set(deps) for rid, deps in after.items()}
    dependents: dict[str, list[str]] = {rid: [] for rid in after}
    for rid, deps in after.items():
        for dep in deps:
            dependents[dep].append(rid)
    heap = [position[rid] + (rid,) for rid, deps in waiting.items() if not deps]
    heapq.heapify(heap)
    found = {r.id: r for r in annotations}
    out: list[tuple[Record, bool]] = []
    done: set[str] = set()
    while heap:
        _actor_name, _i, rid = heapq.heappop(heap)
        done.add(rid)
        out.append((found[rid], concurrent[rid]))
        for other in dependents[rid]:
            deps = waiting[other]
            if rid in deps:
                deps.discard(rid)
                if not deps and other not in done:
                    heapq.heappush(heap, position[other] + (other,))
    # A cycle (a hand-written record) cannot hide anything: the rest follow by actor.
    rest = sorted((r for r in annotations if r.id not in done), key=lambda r: position[r.id])
    out.extend((r, True) for r in rest)
    return out


def newest_first(index, target_id: str, field: str) -> list[Record]:
    """Every annotation of ``field`` on the target, causally newest first and the one that
    resolves (``index.current``) at the front. Never by clock across machines."""
    annotations = list(index.annotations(target_id, field))
    out = [record for record, _concurrent in reversed(causal_order(annotations))]
    winner = index.current(target_id, field)
    if winner is not None:
        out.sort(key=lambda record: record.id != winner.id)  # stable: the rest keep order
    return out


def history(engine, record_id: str) -> list[dict[str, Any]]:
    """The record's creation, then every change to it, oldest first (see the module)."""
    engine.authorize("read", record_id)
    index = engine.index
    record = index.get(record_id)
    rights = None
    try:
        from tik_manager5.engine.access import studio_applies
        from tik_manager5.engine.grants import Rights

        if studio_applies(engine):
            rights = Rights(engine.studio(), engine)
    except Exception:  # noqa: BLE001
        rights = None
    try:
        from tik_manager5.engine.tm4_commons import author_names

        names = author_names(engine)
    except Exception:  # noqa: BLE001
        names = {}
    annotations = [
        a for f in index.annotated_fields(record_id, "") for a in index.annotations(record_id, f)
    ]
    current = {}
    for field in {a.body.get("field") for a in annotations}:
        winner = index.current(record_id, str(field))
        if winner is not None:
            current[winner.id] = True
    entries = [
        {
            "id": record.id,
            "change": "created",
            "field": "",
            "value": record.body.get("name", record.body.get("number", "")),
            "by": record.created_by,
            "by_name": _name(rights, record.created_by, names),
            "host": record.host,
            "at": record.created_at,
            "actor": _actor(record),
            "identity": record.meta.get("identity"),
            "current": True,
            "concurrent": False,
        }
    ]
    for annotation, concurrent in causal_order(annotations):
        field = str(annotation.body.get("field", ""))
        entries.append(
            {
                "id": annotation.id,
                "change": "note" if field == "note" else "changed",
                "field": field,
                "value": annotation.body.get("value"),
                "by": annotation.created_by,
                "by_name": _name(rights, annotation.created_by, names),
                "host": annotation.host,
                "at": annotation.created_at,
                "actor": _actor(annotation),
                "identity": annotation.meta.get("identity"),
                "current": field == "note" or annotation.id in current,
                "concurrent": concurrent,
            }
        )
    return entries
