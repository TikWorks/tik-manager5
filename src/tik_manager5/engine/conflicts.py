"""Conflicts: concurrent edits of one field that "latest change wins" had to break a tie on.

When two people change the same field of the same record (label, status, deleted,
subproject_type, note, tag, ``metadata.<key>``) without having seen each other's change,
both annotations are *heads* and the greatest record id is shown (docs/decisions/0003).
Nothing is lost, but nobody chose the shown value. This module lists those fields with
every competing value and who wrote it, says it in plain words, and resolves one by
writing a new annotation of the chosen value through the ordinary annotate path. That
annotation supersedes every head its writer saw, so the field has one head again; the
rule itself is unchanged. A field its own command writes (``studio``, ``thumbnail``,
``storage``...) is written again as that command would, with the permission that command
checks (a version's author keeps their own thumbnail, preview or storage); for
``promoted`` and ``live_set`` the publish's pointer is then moved to match the kept value.
A ``parent`` move that loops with a move made on another machine (TM5-171) is listed too,
with its one value: the record stays where it was created, and keeping the move sends the
other moves on the loop back where their records were created.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tik_manager5.core import metadata as md
from tik_manager5.core.annotations import (
    RESERVED_ANNOTATION_FIELDS,
    REVIEW_LABELS,
    input_of,
    tracker_of,
)
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import NotConflicted
from tik_manager5.engine.index import moves_to_undo
from tik_manager5.engine.project import Projects

if TYPE_CHECKING:
    from tik_manager5.engine.publishing import Publishing

__all__ = ["ConflictValue", "FieldConflict", "NotConflicted", "Conflicts", "describe"]

_NOTE_CHARS = 60

#: Fields whose own command moves a pointer after writing them, and that command's action.
_POINTER_FIELDS = {"promoted": "promote_publish_version", "live_set": "set_live_publish_version"}


@dataclass(frozen=True)
class ConflictValue:
    """One competing value: the annotation that set it and who wrote it."""

    annotation_id: str
    value: Any
    by: str
    host: str
    shown: bool
    #: How the value reads in a sentence (“Hero”, deleted, 25...).
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "annotation_id": self.annotation_id,
            "value": self.value,
            "by": self.by,
            "host": self.host,
            "shown": self.shown,
            "text": self.text,
        }


@dataclass(frozen=True)
class FieldConflict:
    """A field of one record with several heads. ``values`` lists the shown one first."""

    target_id: str
    kind: str
    parent_id: str | None
    label: str
    path: tuple[str, ...]
    deleted: bool
    field: str
    values: tuple[ConflictValue, ...]
    #: A ``parent`` move that loops with a move made on another machine: its one value is
    #: not shown, since the record stays where it was created until one of them moves.
    looped: bool = False

    @property
    def key(self) -> str | None:
        """The metadata key when the field is ``metadata.<key>``."""
        return md.key_of(self.field)

    @property
    def shown(self) -> ConflictValue:
        return self.values[0]

    @property
    def text(self) -> str:
        return describe(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "kind": self.kind,
            "parent_id": self.parent_id,
            "label": self.label,
            "path": list(self.path),
            "deleted": self.deleted,
            "field": self.field,
            "key": self.key,
            "shown_id": None if self.looped else self.shown.annotation_id,
            "values": [v.to_dict() for v in self.values],
            "text": self.text,
            "looped": self.looped,
        }


# Plain language ---------------------------------------------------------------------
def _quote(text: str) -> str:
    return f"“{text}”"


def _one_line(text: Any) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= _NOTE_CHARS else text[: _NOTE_CHARS - 1] + "…"


def value_text(field: str, value: Any) -> str:
    """A value as it reads after "to" (or alone for ``deleted``)."""
    if field == "deleted":
        return "deleted" if value is True else "not deleted"
    if field in ("label", "status", "subproject_type", "relay"):
        return "none" if value is None else _quote(str(value))
    if field == "note":
        text = _one_line(value)
        return _quote(text) if text else "nothing"
    if field == "tag":
        tags = value if isinstance(value, list) else [] if value is None else [value]
        return ", ".join(str(t) for t in tags) or "none"
    if md.is_metadata_field(field):
        return "unset" if value is None else md.format_value(value)
    if field == "review":
        if not isinstance(value, dict):
            return "nothing"
        state = str(value.get("state") or "")
        said = REVIEW_LABELS.get(state, state)
        note = _one_line(value.get("note")) if state == "retake" else ""
        return f"{said}: {note}" if note else said
    if field == "resolved":  # of a review note
        return "answered" if value else "open"
    if tracker_of(field) is not None:
        if not isinstance(value, dict):
            return "nothing"
        shown = value.get("name") or value.get("project_name") or value.get("id") or ""
        return _quote(str(shown))
    return str(value)


def _phrase(field: str, value: Any) -> tuple[str, str]:
    """(verb, rest) of one change, e.g. ("renamed", "to “Hero”"). Phrases with the same verb
    are joined as "renamed to A by x and to B by y"."""
    if field == "deleted":
        return ("deleted" if value is True else "restored"), ""
    if field == "label":
        return "renamed", f"to {value_text(field, value)}"
    if field == "resolved":
        return "note marked", value_text(field, value)
    if md.is_metadata_field(field):
        key = md.key_of(field) or field
        if value is None:
            return f"{key} unset", ""
        return f"{key} set", f"to {value_text(field, value)}"
    tracker = tracker_of(field)
    if tracker is not None:
        where = {"ftrack": "ftrack"}.get(tracker, tracker.capitalize())  # its own spelling
        if value is None:
            return f"unlinked from {where}", ""
        return f"linked to {where}", f"as {value_text(field, value)}"
    verb = {
        "status": "status set",
        "subproject_type": "type set",
        "relay": "relay set",
        "note": "notes changed",
        "tag": "tags set",
    }.get(field, f"{field} set")
    return verb, f"to {value_text(field, value)}"


def _showing(conflict: FieldConflict) -> str:
    shown = conflict.shown
    if conflict.field == "deleted":
        return "it shows as deleted" if shown.value is True else "it shows as not deleted"
    if conflict.key is not None and shown.value is None:
        return "showing the inherited value"
    return f"showing {shown.text}"


def _who(values: tuple[ConflictValue, ...]) -> list[str]:
    """Each writer's name; the machine too when one person wrote from two machines."""
    names = [v.by for v in values]
    return [f"{v.by} ({v.host})" if names.count(v.by) > 1 and v.host else v.by for v in values]


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def describe(conflict: FieldConflict) -> str:
    """The conflict in one sentence, e.g. "Renamed to “Hero” by adam and to “Villain” by
    arda at the same time; showing “Villain”." Values are listed by writer name."""
    if conflict.looped:
        value = conflict.values[0]
        return (
            f"Moved under {value.text} by {value.by}, which loops with a move made on "
            "another machine; it stays where it was created until one of them is moved "
            "again."
        )
    pairs = sorted(
        zip_equal(conflict.values, _who(conflict.values)), key=lambda p: (p[1], p[0].text)
    )
    phrases = [(*_phrase(conflict.field, v.value), who) for v, who in pairs]
    verbs = {verb for verb, _, _ in phrases}
    if len(verbs) == 1:
        verb = phrases[0][0]
        body = verb + " " + _join([f"{rest} by {who}".strip() for _, rest, who in phrases])
    else:
        body = _join(
            [" ".join(p for p in (verb, rest, f"by {who}") if p) for verb, rest, who in phrases]
        )
    sentence = f"{body} at the same time; {_showing(conflict)}."
    return sentence if conflict.key is not None else sentence[0].upper() + sentence[1:]


# Queries --------------------------------------------------------------------------------
class Conflicts:
    """Lists and resolves conflicted fields, as one principal sees them."""

    def __init__(
        self, ctx: EngineContext, projects: Projects, publishing: Publishing | None = None
    ):
        self.ctx = ctx
        self.projects = projects
        #: Moves ``live/`` and ``promoted/`` after a ``live_set`` or ``promoted`` is kept.
        self.publishing = publishing

    def _readable(self, principal: Principal, record_id: str) -> bool:
        try:
            self.ctx.authorize(principal, "read", record_id)
        except PermissionDenied:
            return False
        return True

    def _name(self, record_id: str) -> str:
        """The label, or ``v003`` for a version (they have no name)."""
        index = self.ctx.index
        label = index.label(record_id)
        record = index.find(record_id)
        if label or record is None:
            return label
        number = record.body.get("number")
        return f"v{number:03d}" if isinstance(number, int) else record.kind.replace("_", " ")

    def _conflict(self, target: Record, field: str, heads: list[Record]) -> FieldConflict:
        index = self.ctx.index
        lineage = index.lineage(target.id)
        path = tuple(self._name(i) for i in reversed(lineage))
        looped = field == "parent" and len(heads) == 1
        values = tuple(
            ConflictValue(
                annotation_id=r.id,
                value=r.body.get("value"),
                by=r.created_by,
                host=r.host,
                shown=i == 0 and not looped,
                text=self._value_text(field, r.body.get("value")),
            )
            for i, r in enumerate(heads)
        )
        return FieldConflict(
            target_id=target.id,
            kind=target.kind,
            parent_id=target.parent_id,
            label=path[-1] if path else index.label(target.id),
            path=path,
            deleted=index.is_deleted(target.id),
            field=field,
            values=values,
            looped=looped,
        )

    def _value_text(self, field: str, value: Any) -> str:
        """``value_text``, with a ``parent`` read as the label it names."""
        index = self.ctx.index
        if field == "parent" and isinstance(value, str) and index.find(value) is not None:
            return _quote(self._name(value))
        return value_text(field, value)

    def list(
        self, principal: Principal, record_id: str | None = None, *, subtree: bool = False
    ) -> list[FieldConflict]:
        """Conflicted fields of ``record_id`` (and everything under it with ``subtree``), or
        of the whole project when ``record_id`` is None. Ordered by record id, then field.
        Review notes ticked twice at once are left out: whatever answered them, they are
        answered. Records the principal cannot read are left out."""
        index = self.ctx.index
        index.refresh()
        if record_id is not None:
            self.ctx.authorize(principal, "read", record_id)
            self.ctx.get(record_id)  # RecordNotFound for an unknown id
        out: list[FieldConflict] = []
        for target_id, field in index.conflicted_fields():
            if record_id is not None and target_id != record_id:
                if not subtree or record_id not in index.lineage(target_id):
                    continue
            target = index.find(target_id)
            if target is None or target.kind == "annotation":
                continue
            if not self._readable(principal, target_id):
                continue
            heads = index.conflicts(target_id, field)
            if field == "resolved" and len({bool(h.body.get("value")) for h in heads}) == 1:
                continue  # two people ticked it at once: they agree
            if len(heads) > 1 or (field == "parent" and heads):  # one head: a looped move
                out.append(self._conflict(target, field, heads))
        return out

    def resolve(
        self, principal: Principal, target_id: str, field: str, annotation_id: str
    ) -> Record:
        """Keep the value of ``annotation_id`` (one of the competing heads): write it again as
        a new annotation. It supersedes every head, so the field has one value again."""
        index = self.ctx.index
        index.refresh()
        heads = index.conflicts(target_id, field)
        chosen = next((r for r in heads if r.id == annotation_id), None)
        if chosen is None:
            label = index.label(target_id) if index.find(target_id) else target_id
            what = md.key_of(field) or field
            raise NotConflicted(
                f"the {what} of {label!r} has no competing value {annotation_id}; someone "
                f"may have settled it already. Refresh and look again."
            )
        value = chosen.body.get("value")
        if field == "parent" and len(heads) == 1:
            return self._keep_looped_move(principal, index.get(target_id), chosen)
        if field in _POINTER_FIELDS:
            # As Promote and Set Live write it; then the pointer follows the kept value.
            record = self.projects.annotate(
                principal, target_id, field, value, reserved=True, action=_POINTER_FIELDS[field]
            )
            if self.publishing is not None:
                branch = "promoted" if field == "promoted" else "live"
                self.publishing.repair_pointers(target_id, branches=(branch,))
            return record
        # A field its own command writes: the kept value is one that command wrote already.
        reserved = field in RESERVED_ANNOTATION_FIELDS or input_of(field) is not None
        action = self._owning_action(principal, target_id, field, value) if reserved else None
        return self.projects.annotate(
            principal, target_id, field, value, reserved=reserved, action=action
        )

    def _keep_looped_move(self, principal: Principal, target: Record, chosen: Record) -> Record:
        """Keep a move that loops with moves made on another machine: those moves go back
        where their records were created (null ``parent`` annotations), so this one stands.
        Returns the last annotation written."""
        index = self.ctx.index
        undo = moves_to_undo(index, target)
        if not undo:
            where = index.label(index.parent_of(target.id) or "")
            raise ValueError(
                f"{index.label(target.id)!r} cannot move under "
                f"{self._value_text('parent', chosen.body.get('value'))} without looping: "
                f"move it again, or keep it under {where!r}"
            )
        record = chosen
        for record_id in undo:
            record = self.projects.annotate(principal, record_id, "parent", None)
        return record

    def _owning_action(
        self, principal: Principal, target_id: str, field: str, value: Any
    ) -> str | None:
        """The action the command that writes ``field`` checks, where it is not the field's
        own ``annotate.<field>``: a version's author replaces its thumbnail or preview, and
        sends or marks lost their own file, without ``review`` or ``configure``."""
        if field not in ("thumbnail", "preview", "storage"):
            return None
        record = self.ctx.get(target_id)
        if field == "thumbnail":
            from tik_manager5.engine.thumbnails import thumbnail_action

            return thumbnail_action(record, principal)
        if field == "preview":
            from tik_manager5.engine.previews import preview_action

            return preview_action(record, principal)
        # As Send and Mark as Lost check it (localization.send / localization.actions).
        author = str(record.body.get("author") or record.created_by or "")
        if author != principal.id:
            return "configure"
        if isinstance(value, dict) and value.get("state") == "lost":
            return "mark_lost"
        return "publish" if record.kind == "publish_version" else "send_version"
