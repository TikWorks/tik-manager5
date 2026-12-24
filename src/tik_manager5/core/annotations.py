"""The one rule for reading annotations, shared by ``ProjectIndex`` and ``LocalCache``.

**Latest change wins**, decided by what each writer had seen, never by wall clocks.

An annotation's *actor* is the actor of the event log that announced it (the
``record.created`` event naming its id). A record no event names yet (found by a
scan before its log synced) falls back to ``<created_by>@<host>``. The engine writes
through a store whose actor is ``actor_for(principal, host)`` =
``<principal id>@<host>`` and stamps records with the same host, so for engine
writes both notions are the same string.

1. Within one actor, order is the event ``seq``; an annotation with a known seq is
   newer than one without, and ``created_at`` (one machine's clock) only breaks ties
   between annotations whose seq is unknown. An actor's later annotation supersedes
   its earlier ones.
2. Across actors, an annotation supersedes the ids in its ``body.supersedes``: every
   actor's latest annotation of that (target, field) its writer's index held when it
   wrote. The engine fills this; callers never pass it. Annotations written before the
   rule (no ``supersedes``, e.g. TM4 imports) supersede only their own actor's earlier
   ones.
3. The *heads* are the annotations nothing supersedes. One head: it is the value. Several
   heads are concurrent edits whose writers had not seen each other: the lexically
   greatest record id wins and the target/field is *conflicted*. Record ids are UUIDv7,
   so this roughly follows creation time, but it is only a deterministic tie-break that
   every reader computes the same way, not a claim about which edit came last.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.core.ids import is_id
from tik_manager5.core.metadata import is_metadata_field
from tik_manager5.core.settings import is_setting_field

__all__ = [
    "ANNOTATION_FIELDS",
    "RESERVED_ANNOTATION_FIELDS",
    "INGEST_STATES",
    "REVIEW_LABELS",
    "REVIEW_STATES",
    "TASK_STATUSES",
    "AnnotationRef",
    "Resolution",
    "annotation_actor",
    "fallback_actor",
    "is_annotation_field",
    "pick_annotation",
    "resolve_annotations",
    "supersedes_of",
    "TRACKER_FIELD_PREFIX",
    "is_tracker_field",
    "tracker_of",
    "tracker_field",
    "INPUT_FIELD_PREFIX",
    "INPUT_STATES",
    "input_field",
    "input_of",
    "is_input_field",
]

#: The fields an annotation sets; ``metadata.<key>`` (one metadata value) is one too.
ANNOTATION_FIELDS = frozenset(
    {
        "label",
        "status",
        "note",
        "tag",
        "deleted",
        "subproject_type",
        "relay",
        "ingest",
        "scene_sha256",
        "purged",
        "thumbnail",
        "preview",
        # The studio lock (decision 0013): a project's binding, a studio's release of it.
        "studio",
        "released",
        # Studio people (decision 0013): their OS logins, contact and older ids.
        "login",
        "email",
        "initials",
        "aliases",
        "restricted",
        "acknowledged",
        # Who promoted or set live which publish version, before the pointer moved (TM5-125).
        "promoted",
        "live_set",
        # The TM4 commons a studio was imported from (TM5-126).
        "tm4_commons",
        # Moving a subproject or task (TM5-171): its logical parent's id. Files never move.
        "parent",
        # A task's categories in the order the hub shows them: a list of category ids.
        "category_order",
        "storage",
        "sync_request",
        "hooks",
        "checks",
        # A task's progress, set by its lead or the people assigned to it (TM5-176).
        "task_status",
        # Artist review (TM5-200): a version's review state, and whether a note is answered.
        "review",
        "resolved",
    }
)

#: A task's progress (``task_status``), in order. No annotation reads as ``not_started``.
TASK_STATUSES = ("not_started", "in_progress", "review", "retake", "done")

#: Fields only their own engine paths write: ``ingest`` (a submission's state in the
#: studio's inbox) is written by ``tik_manager5.inbox`` alone, never by a generic annotate call;
#: ``scene_sha256`` (a work version's scene hash after a save over it, TM5-106) by ``Engine.save``;
#: ``purged`` (the files a purge removed from disk, TM5-148) by ``tik_manager5.engine.purge``;
#: ``thumbnail`` (a replaced thumbnail, TM5-151) by ``tik_manager5.engine.thumbnails``;
#: ``preview`` (a preview run, TM5-152) by ``tik_manager5.engine.previews``;
#: ``storage`` (where a localized version's file is, decision 0014) by
#: ``tik_manager5.localization``; ``hooks`` (what the post hooks did with a work version
#: or publish version, TM5-170) by
#: the engine after a save or publish; ``checks`` (the fast validators' results after a
#: save, TM5-108) by ``Engine.record_checks``.
#: ``studio`` (a project's binding) by ``Engine.bind_studio`` and ``create_project``;
#: ``released`` (a studio letting a project go) by ``Studio.release`` (decision 0013).
#: The person fields (``login``, ``email``, ``initials``, ``aliases``, ``restricted``) by
#: ``tik_manager5.engine.people``, which checks that names and logins stay unique.
#: ``promoted`` and ``live_set`` (who moved a publish's pointers) by
#: ``tik_manager5.engine.publishing``.
#: ``review`` (a version's review state, TM5-200) by ``tik_manager5.engine.reviews``.
RESERVED_ANNOTATION_FIELDS = frozenset(
    {
        "ingest",
        "scene_sha256",
        "purged",
        "thumbnail",
        "preview",
        "studio",
        "released",
        "login",
        "email",
        "initials",
        "aliases",
        "restricted",
        "acknowledged",
        "promoted",
        "live_set",
        "tm4_commons",
        "hooks",
        "checks",
        "storage",
        "review",
    }
)

#: The states of a version's ``review`` annotation (TM5-200); none: it was never sent.
REVIEW_STATES = ("in_review", "approved", "retake", "withdrawn")
#: What people read for each.
REVIEW_LABELS = {
    "in_review": "In review",
    "approved": "Approved",
    "retake": "Retake",
    "withdrawn": "Withdrawn",
}

#: A submission's states in the studio's inbox, in the order they usually come
#: (decision 0007). ``rejected`` and ``live`` are final.
INGEST_STATES = ("submitted", "quarantined", "validated", "live", "rejected")

#: ``tracker.<name>`` links a record to a production tracker (``tracker.kitsu``): on the
#: project the link settings, on a subproject, task or category the tracker entity it
#: mirrors, on a publish version what was posted to the tracker (schema.md,
#: Production trackers). Its value is a JSON object, or null to unlink.
TRACKER_FIELD_PREFIX = "tracker."

_TRACKER_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def tracker_of(field: object) -> str | None:
    """The tracker name of a ``tracker.<name>`` field, else None."""
    if isinstance(field, str) and field.startswith(TRACKER_FIELD_PREFIX):
        name = field[len(TRACKER_FIELD_PREFIX) :]
        if _TRACKER_NAME.match(name):
            return name
    return None


def is_tracker_field(field: object) -> bool:
    return tracker_of(field) is not None


def tracker_field(name: str) -> str:
    """The annotation field of a tracker: ``tracker.<name>``."""
    field = TRACKER_FIELD_PREFIX + str(name)
    if tracker_of(field) is None:
        raise ValueError(f"tracker name {name!r} must be lower-case letters, digits or _")
    return field


#: ``input.<record id>`` on a work version records an ingest made through Tik Manager into
#: its scene, or a removal of one (TM5-175, ``tik_manager5.engine.ingests``): its value is
#: ``{state: "in" | "removed", route, mode?, role?}``, and the latest change wins per input.
INPUT_FIELD_PREFIX = "input."

#: The states of an ``input.<id>`` annotation: brought in, or taken out of the scene.
INPUT_STATES = ("in", "removed")


def input_of(field: object) -> str | None:
    """The record id of an ``input.<id>`` field, else None."""
    if isinstance(field, str) and field.startswith(INPUT_FIELD_PREFIX):
        record_id = field[len(INPUT_FIELD_PREFIX) :]
        if is_id(record_id):
            return record_id
    return None


def is_input_field(field: object) -> bool:
    return input_of(field) is not None


def input_field(record_id: str) -> str:
    """The annotation field of one input: ``input.<record id>``."""
    field = INPUT_FIELD_PREFIX + str(record_id)
    if input_of(field) is None:
        raise ValueError(f"{record_id!r} is not a record id")
    return field


def is_annotation_field(field: object) -> bool:
    """One of ``ANNOTATION_FIELDS``, ``metadata.<key>`` (one metadata value; see
    ``tik_manager5.core.metadata``), ``tracker.<name>`` (a production tracker link),
    ``setting.<section>.<key>`` (a project or studio setting; ``tik_manager5.core.settings``)
    or ``input.<record id>`` (an ingest into a work version, TM5-175)."""
    return (
        field in ANNOTATION_FIELDS
        or is_metadata_field(field)
        or is_tracker_field(field)
        or is_setting_field(field)
        or is_input_field(field)
    )


@dataclass(frozen=True)
class AnnotationRef:
    """The parts of an annotation record the resolution rule needs."""

    id: str
    created_by: str
    created_at: str
    actor: str
    seq: int | None
    value: Any
    supersedes: tuple[str, ...] = field(default=())


def supersedes_of(body: Any) -> tuple[str, ...]:
    """The ``supersedes`` ids of an annotation body; malformed entries are ignored."""
    raw = body.get("supersedes") if isinstance(body, dict) else None
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(sorted({i for i in raw if isinstance(i, str)}))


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


@dataclass(frozen=True)
class Resolution:
    """How one (target, field) resolves.

    ``latest`` is every actor's latest annotation, ordered by id. ``heads`` are those no
    annotation supersedes, the winner first then by descending id.
    """

    latest: tuple[AnnotationRef, ...]
    heads: tuple[AnnotationRef, ...]

    @property
    def winner(self) -> AnnotationRef | None:
        return self.heads[0] if self.heads else None

    @property
    def conflicted(self) -> bool:
        """True when several heads compete (concurrent edits that had not seen each other)."""
        return len(self.heads) > 1


def resolve_annotations(annotations: Iterable[AnnotationRef]) -> Resolution:
    """Apply the docs/source/developers_guide/schema.md "Annotations" rule (latest change wins)."""
    anns = list(annotations)
    latest: dict[str, AnnotationRef] = {}
    for ann in anns:
        current = latest.get(ann.actor)
        if current is None or _within_actor_key(ann) > _within_actor_key(current):
            latest[ann.actor] = ann
    superseded = {sid for ann in anns for sid in ann.supersedes}
    candidates = sorted(latest.values(), key=lambda a: a.id, reverse=True)
    heads = [a for a in candidates if a.id not in superseded]
    if not heads:
        # Only a supersedes cycle (never written by the engine) gets here. Stay deterministic.
        heads = candidates
    return Resolution(tuple(sorted(latest.values(), key=lambda a: a.id)), tuple(heads))


def pick_annotation(annotations: Iterable[AnnotationRef]) -> list[AnnotationRef]:
    """Every actor's latest annotation, the winner first.

    Then the other heads (conflicting values) by descending id, then the superseded ones
    by descending id.
    """
    res = resolve_annotations(annotations)
    head_ids = {a.id for a in res.heads}
    rest = sorted((a for a in res.latest if a.id not in head_ids), key=lambda a: a.id)
    return list(res.heads) + rest[::-1]
