"""The one rule for reading annotations, shared by ``ProjectIndex`` and ``LocalCache``.

An annotation's *actor* is the actor of the event log that announced it (the
``record.created`` event naming its id). A record no event names yet (found by a
scan before its log synced) falls back to ``<created_by>@<host>``. The engine writes
through a store whose actor is ``actor_for(principal, host)`` =
``<principal id>@<host>`` and stamps records with the same host, so for engine
writes both notions are the same string.

Within one actor, order is the event ``seq``; an annotation with a known seq is
newer than one without, and ``created_at`` (one machine's clock) only breaks ties
between annotations whose seq is unknown. Across actors wall clocks are never
compared: every actor's latest annotation is kept, and the one to show is the
target creator's (``created_by`` equal), then the lexically greatest record id.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

__all__ = ["AnnotationRef", "annotation_actor", "fallback_actor", "pick_annotation"]


@dataclass(frozen=True)
class AnnotationRef:
    """The parts of an annotation record the resolution rule needs."""

    id: str
    created_by: str
    created_at: str
    actor: str
    seq: int | None
    value: Any


def fallback_actor(created_by: str, host: str) -> str:
    """Actor of a record that no event names (found only by a scan)."""
    return f"{created_by}@{host}"


def annotation_actor(
    created_by: str, host: str, event: tuple[str, int] | None
) -> tuple[str, int | None]:
    """(actor, seq) of an annotation: the event's if one is known, else the fallback."""
    if event is not None:
        return event[0], event[1]
    return fallback_actor(created_by, host), None


def _within_actor_key(ann: AnnotationRef) -> tuple:
    # Event seq orders one actor's writes. created_at is only compared within one actor,
    # i.e. one machine's clock, and only when the event seq is unknown.
    return (ann.seq is not None, ann.seq or 0, ann.created_at, ann.id)


def pick_annotation(
    annotations: Iterable[AnnotationRef], target_created_by: str | None
) -> list[AnnotationRef]:
    """Apply the docs/schema.md "Annotations" rule.

    Returns every actor's latest annotation, the preferred one first: the one written by the
    target's ``created_by``, then the lexically greatest record id. Wall clocks are never
    compared between actors.
    """
    latest: dict[str, AnnotationRef] = {}
    for ann in annotations:
        current = latest.get(ann.actor)
        if current is None or _within_actor_key(ann) > _within_actor_key(current):
            latest[ann.actor] = ann
    return sorted(
        latest.values(),
        key=lambda a: (a.created_by == target_created_by, a.id),
        reverse=True,
    )
