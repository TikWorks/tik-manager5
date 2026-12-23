"""Artist review (TM5-200): sending a work version or publish version for review.

A ``review`` record under the version says what was sent, fixed when it was sent: the
movies, sequences or stills to watch (``media``), hashed, with the scene frames they stand
for, so a later preview never changes what a note was about. The version's reserved
``review`` annotation, ``{state, review, note}``, says how it stands (:data:`STATES`);
the latest change wins as for any annotation, and a version with none was never sent.

The version's author sends and withdraws it with ``write_work_versions`` (``review_own``);
anyone else needs ``review``. It is refused where the project is read-only (the studio
lock), never for a task a production tracker owns: only its status is then left alone.

A ``review_note`` record under the review says what to change: text, a drawing or both, on
one frame of one of the review's ``media``, a range of frames, or the whole version. It is
never edited. A note is open until its ``resolved`` annotation names what answered it, and
a reply, one level deep, is never a thing to do. Notes need ``review``; the version's
author replies to them with ``write_work_versions``, and whoever may save versions there
ticks them.

A reviewer decides ``approved``, which ticks the notes left open up to that version, or
``retake``, which says what to change; not on their own version unless the project setting
``review.self_approve`` allows it. A decision is changed by deciding again.

What waits for a reviewer is :func:`queue`; :func:`reviews_of` is a version's history,
:func:`open_notes` what is left to do on a work. None orders by time, which is only shown:
a version's reviews follow the ``supersedes`` of its ``review`` annotations, notes go by
frame and then by author, the queue by day and then by the tree.
"""

from __future__ import annotations

import heapq
import json
import math
import os
import re
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from tik_manager5 import media as media_files
from tik_manager5.core.annotations import REVIEW_STATES
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine import tasks
from tik_manager5.engine.errors import PublishError, WrongKind
from tik_manager5.engine.previews import VERSION_KINDS, preview_root, previews_of
from tik_manager5.engine.publishing import MANIFEST_NAME, copy_and_hash_file, hash_file
from tik_manager5.engine.sequences import find_sequences
from tik_manager5.engine.thumbnails import current_thumbnail

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = [
    "REVIEW",
    "STATES",
    "TOOLS",
    "add_note",
    "decide",
    "delete_note",
    "frame_label",
    "is_promoted",
    "may_decide",
    "may_mark_done",
    "may_review",
    "may_review_somewhere",
    "media_for",
    "note_dict",
    "open_notes",
    "promotion_after",
    "queue",
    "resolve",
    "review_files",
    "review_state",
    "reviews_folder",
    "reviews_of",
    "send",
    "summary",
    "withdraw",
]

REVIEW = "review"
RESOLVED = "resolved"
#: What a stroke of a drawing is made with.
TOOLS = ("pen", "arrow", "box", "circle", "text")
MAX_TEXT = 4000
MAX_STROKES = 200
MAX_POINTS = 2000
#: A stroke's width is a fraction of the picture's height.
MAX_WIDTH = 0.2
STATES = REVIEW_STATES
#: Images a reviewer can be shown; anything else a preview wrote (sound, data) is not sent.
STILL_EXTENSIONS = (
    ".bmp", ".dpx", ".exr", ".gif", ".hdr", ".jpeg", ".jpg", ".png", ".tga", ".tif", ".tiff",
    ".webp",
)  # fmt: skip
#: What a reviewer decides.
_DECISIONS = ("approved", "retake")
#: The task statuses that sending moves to ``review``; a task marked done stays done.
_MOVES_TO_REVIEW = ("not_started", "in_progress", "retake")


def review_state(index, version_id: str) -> str | None:
    """The version's review state (:data:`STATES`), or None when it was never sent."""
    value = index.value(version_id, REVIEW)
    return value.get("state") if isinstance(value, dict) else None


def _version(engine: Engine, version_id: str) -> Record:
    record = engine.ctx.get(version_id)
    if record.kind not in VERSION_KINDS:
        raise WrongKind(
            f"only work versions and publish versions are reviewed; {version_id} is a {record.kind}"
        )
    if any(engine.index.is_deleted(i) for i in engine.index.lineage(version_id)):
        raise WrongKind(f"{version_id} is deleted: restore it to review it")
    return record


def _action(engine: Engine, version: Record) -> str:
    """``review_own`` for the version's author, ``create_review`` (review) else."""
    author = version.body.get("author") or version.created_by
    return "review_own" if engine.principal.is_me(author) else "create_review"


def send(
    engine: Engine,
    version_id: str,
    note: str = "",
    *,
    preview: str | None = None,
    reviewers: Iterable[str] = (),
    answered: Iterable[str] = (),
) -> Record:
    """Send a version for review; returns its ``review`` record. A version already in
    review is not sent twice: its open review is returned and nothing is written.

    ``preview`` is the id of the ``preview`` annotation to send (the newest by default),
    ``reviewers`` the people asked (none: everyone who may review) and ``answered`` the
    ids of earlier notes this version answers, which are ticked. The task moves to Review
    when the sender may move it there."""
    engine.refresh()
    version = _version(engine, version_id)
    action = _action(engine, version)
    engine.authorize(action, version_id)
    if review_state(engine.index, version_id) == "in_review":
        return engine.ctx.get(engine.index.value(version_id, REVIEW)["review"], "review")

    people = list(dict.fromkeys(str(p) for p in reviewers if p))
    if people:
        known = {p["id"] for p in tasks.assignable_people(engine)}
        for person in people:
            if person not in known:
                raise WrongKind(f"{person} is not a person of this project")
    answered = list(dict.fromkeys(str(n) for n in answered if n))
    answered = _check_resolve(engine, answered, {"by": version_id})  # before any write
    media_from, preview_id, media = media_for(engine, version, preview)
    note = str(note or "").strip()
    body = {
        "note": note,
        "media_from": media_from,
        "preview": preview_id,
        "media": media,
        "reviewers": people,
        "open_notes": answered,
    }
    review = engine.ctx.write(Record.new("review", version_id, engine.principal.id, body))
    _set_state(engine, version_id, action, "in_review", review.id, note)
    resolve(engine, answered, by=version_id)
    _move_task(engine, version_id, "review", only_from=_MOVES_TO_REVIEW)
    return review


def withdraw(engine: Engine, version_id: str) -> Record:
    """Take a version back out of review; returns the annotation."""
    engine.refresh()
    version = _version(engine, version_id)
    action = _action(engine, version)
    engine.authorize(action, version_id)
    if review_state(engine.index, version_id) != "in_review":
        raise WrongKind(f"{version_id} is not in review")
    review_id = engine.index.value(version_id, REVIEW)["review"]
    return _set_state(engine, version_id, action, "withdrawn", review_id)


def _set_state(
    engine: Engine, version_id: str, action: str, state: str, review_id: str, note: str = ""
) -> Record:
    value = {"state": state, "review": review_id, "note": note}
    return engine.projects.annotate(
        engine.principal, version_id, REVIEW, value, reserved=True, action=action
    )


def _above(engine: Engine, version_id: str, kind: str) -> str:
    """The id of the version's work or task; empty while it has not synced here."""
    return next((r.id for r in engine.index.ancestors(version_id) if r.kind == kind), "")


def _move_task(
    engine: Engine, version_id: str, status: str, only_from: Iterable[str] | None = None
) -> None:
    """Move the version's task to ``status``, or leave it alone where the principal may not
    (a task a production tracker owns, or one they are not on)."""
    task_id = _above(engine, version_id, "task")
    if not task_id:
        return
    if only_from is not None and tasks.task_status(engine.index, task_id) not in only_from:
        return
    try:
        tasks.set_status(engine, [task_id], status)
    except PermissionDenied:
        pass


# Deciding ---------------------------------------------------------------------------------
def decide(
    engine: Engine, version_id: str, state: str, note: str = "", *, task_done: bool = False
) -> Record:
    """Approve a version sent for review or ask for a retake (``state`` is ``approved`` or
    ``retake``); returns the ``review`` annotation. Deciding again changes it.

    A retake says what to change, in ``note`` or in a note on the review, and moves the
    task to Retake. An approval answers the notes still open on this version and the
    earlier ones, marks the task done with ``task_done``, and promotes a publish version
    where ``review.approve_promotes`` is on. The decision stands where the reviewer may not
    move the task, or the publish version cannot be promoted."""
    if state not in _DECISIONS:
        raise ValueError(f"a decision is approved or retake, not {state!r}")
    engine.refresh()
    version = _version(engine, version_id)
    engine.authorize("annotate.review", version_id)
    if not may_decide(engine, version_id):  # they may review, so it is their own
        raise PermissionDenied("You cannot approve your own version.")
    if review_state(engine.index, version_id) in (None, "withdrawn"):
        raise ValueError("This version is not in review.")
    review_id = engine.index.value(version_id, REVIEW)["review"]
    note = str(note or "").strip()

    if state == "retake":
        if not note and not _top_notes(engine, review_id):
            raise ValueError("Say what to change.")
        written = _set_state(engine, version_id, "annotate.review", state, review_id, note)
        _move_task(engine, version_id, "retake")
        return written

    answered = _notes_answered_by(engine, version)
    _check_resolve(engine, answered, {"by": version_id})  # before anything is written
    written = _set_state(engine, version_id, "annotate.review", state, review_id, note)
    resolve(engine, answered, by=version_id)
    if task_done:
        _move_task(engine, version_id, "done")
    if version.kind == "publish_version" and engine.ctx.shared_setting(
        "review", "approve_promotes"
    ):
        try:
            engine.promote_publish_version(version_id, "Approved in review")
        except (PermissionDenied, PublishError):  # PublishError: not at the studio yet
            pass
    return written


def is_promoted(engine: Engine, version_id: str) -> bool:
    """Whether this is the promoted publish version of its publish, from the index as it
    is; False for a work version."""
    record = engine.index.find(version_id)
    if record is None or record.kind != "publish_version":
        return False
    promoted = engine.resolve(record.parent_id, via="promoted", refresh=False)
    return promoted is not None and promoted.id == version_id


def promotion_after(engine: Engine, version_id: str, state: str, was_promoted: bool) -> str | None:
    """What the decision ``state``, just made with :func:`decide`, did about promoting the
    version; ``was_promoted`` is :func:`is_promoted` from before it. ``promoted``,
    ``already`` (it was before) or ``not_promoted`` (the reviewer may not, or it is not at
    the studio yet); None when the decision promotes nothing: a retake, a work version, or
    ``review.approve_promotes`` off."""
    if state != "approved" or engine.ctx.get(version_id).kind != "publish_version":
        return None
    if not engine.ctx.shared_setting("review", "approve_promotes"):
        return None
    if was_promoted:
        return "already"
    return "promoted" if is_promoted(engine, version_id) else "not_promoted"


def _top_notes(engine: Engine, review_id: str) -> list[Record]:
    """The review's notes that are not deleted, without the replies."""
    notes = engine.index.children(review_id, "review_note")
    return [n for n in notes if not n.body.get("reply_to")]


def _open_note_records(engine: Engine, work_id: str) -> list[Record]:
    """The notes nobody answered yet on any version of a work, the publish versions made
    from it included, in no particular order. Deleted versions are left out."""
    index = engine.index
    versions = index.work_versions(work_id)
    for publish in index.children(work_id, "publish"):
        versions += index.publish_versions(publish.id)
    return [
        note
        for version in versions
        for review in index.children(version.id, "review")
        for note in _top_notes(engine, review.id)
        if not index.value(note.id, RESOLVED)
    ]


def _notes_answered_by(engine: Engine, version: Record) -> list[str]:
    """The ids of the work's open notes on ``version`` or an earlier one. Across the two
    kinds a publish version stands at the number of the work version it was made from;
    where that is gone, only approving a publish version answers its notes."""
    index = engine.index
    upto = {version.kind: int(version.body["number"])}
    if version.kind == "publish_version":
        source = _made_from(engine, version)
        if source is not None:
            upto["work_version"] = int(source.body["number"])
    found = []
    for note in _open_note_records(engine, _above(engine, version.id, "work")):
        on: Record | None = index.get(index.get(note.parent_id).parent_id)
        if version.kind == "work_version" and on.kind == "publish_version":
            on = _made_from(engine, on)
            if on is None or index.is_deleted(on.id):
                continue
        if int(on.body["number"]) <= upto.get(on.kind, 0):
            found.append(note.id)
    return found


def _made_from(engine: Engine, publish_version: Record) -> Record | None:
    """The work version a publish version was made from, a deleted one included; None when
    it is not known here."""
    return engine.index.find(str(publish_version.body.get("work_version_id") or ""))


# Notes ------------------------------------------------------------------------------------
def add_note(
    engine: Engine,
    review_id: str,
    text: str = "",
    *,
    media: int | None = None,
    media_frame: int | None = None,
    media_frame_to: int | None = None,
    strokes: list[dict] | None = None,
    image: str | os.PathLike[str] | None = None,
    reply_to: str | None = None,
) -> Record:
    """Write a note on a review; returns its ``review_note`` record. It says something in
    ``text``, ``strokes`` or both.

    ``media`` is the entry of the review's ``media`` it is about (none: the whole version)
    and ``media_frame`` the frame inside it, counted from 0, up to ``media_frame_to`` for a
    range. ``strokes`` is the drawing, each ``{id, tool, colour, width, points}`` with
    points from 0 to 1 across the picture, and ``image`` a PNG of the frame with the
    drawing burnt in, which is copied. ``reply_to`` is the note this one answers."""
    engine.refresh()
    review = engine.ctx.get(review_id, "review")
    version = _version(engine, review.parent_id or "")
    engine.authorize(_note_action(engine, version, reply_to), version.id)
    if reply_to is not None:
        answers = engine.ctx.get(reply_to, "review_note")
        if answers.parent_id != review_id:
            raise WrongKind(f"{reply_to} is a note of another review")
        if answers.body.get("reply_to"):
            raise WrongKind(f"{reply_to} is a reply: reply to the note it answers")
        if engine.index.is_deleted(reply_to):
            raise WrongKind("That note was deleted.")
    text = str(text or "").strip()
    if not text and not strokes:
        raise ValueError("a note needs text or a drawing")
    if len(text) > MAX_TEXT:
        raise ValueError(f"a note is at most {MAX_TEXT:,} characters, not {len(text):,}")
    frame = _check_frames(review.body.get("media") or [], media, media_frame, media_frame_to)
    if strokes:
        _check_strokes(strokes)

    note_id = new_id()
    body = {
        "text": text,
        "media": media,
        "media_frame": media_frame,
        "media_frame_to": media_frame_to,
        "frame": frame,
        "strokes": strokes or None,
        "image": None if image is None else _copy_image(engine, version.id, note_id, image),
        "reply_to": reply_to,
    }
    return engine.ctx.write(
        Record.new("review_note", review_id, engine.principal.id, body, id=note_id)
    )


def _note_action(engine: Engine, version: Record, reply_to: str | None) -> str:
    """``review_note_own`` for the version's author replying without ``review``,
    ``create_review_note`` (review) else."""
    if reply_to is not None and _action(engine, version) == "review_own":
        if not engine.projects._reviews(engine.principal, version.id):
            return "review_note_own"
    return "create_review_note"


def frame_label(entry: Mapping[str, Any], media_frame: int) -> int | None:
    """The scene frame number shown for frame ``media_frame`` (from 0) of a review's
    ``media`` entry; None for a still. A movie with another number of frames than its
    range (made on twos) is spread evenly over it."""
    frames = entry.get("frames")
    if frames is None:
        return None
    first, last = entry["first_frame"], entry.get("last_frame")
    if last is None or frames < 2 or frames == last - first + 1:
        return first + media_frame
    return round(first + media_frame * (last - first) / (frames - 1))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_frames(
    entries: list[dict[str, Any]], media: Any, media_frame: Any, media_frame_to: Any
) -> int | None:
    """Refuse a place that is not in what was sent; returns the note's scene frame."""
    if media is None:
        if media_frame is not None or media_frame_to is not None:
            raise ValueError("a note on a frame names its media entry")
        return None
    if not _is_int(media) or not 0 <= media < len(entries):
        raise ValueError(f"media must be one of the review's {len(entries)} entries, from 0")
    if media_frame is None:
        if media_frame_to is not None:
            raise ValueError("a range of frames starts at media_frame")
        return None
    frames = entries[media].get("frames")
    if frames is None:
        raise ValueError(f"media {media} is a still: a note on it has no frame")
    if not _is_int(media_frame) or not 0 <= media_frame < frames:
        raise ValueError(f"media_frame must be from 0 to {frames - 1}, not {media_frame}")
    if media_frame_to is not None:
        if not _is_int(media_frame_to) or not media_frame <= media_frame_to < frames:
            raise ValueError(
                f"media_frame_to must be from {media_frame} to {frames - 1}, not {media_frame_to}"
            )
    return frame_label(entries[media], media_frame)


def _check_strokes(strokes: list[dict]) -> None:
    if not isinstance(strokes, (list, tuple)):
        raise ValueError("strokes must be a list")
    if len(strokes) > MAX_STROKES:
        raise ValueError(f"a drawing is at most {MAX_STROKES} strokes, not {len(strokes)}")
    for number, stroke in enumerate(strokes, 1):
        problem = _stroke_problem(stroke)
        if problem:
            raise ValueError(f"stroke {number}: {problem}")


def _stroke_problem(stroke: Any) -> str | None:
    if not isinstance(stroke, dict):
        return "it must be {id, tool, colour, width, points}"
    if not isinstance(stroke.get("id"), str) or not stroke["id"]:
        return "it needs an id"
    tool = stroke.get("tool")
    if tool not in TOOLS:
        return f"tool must be one of {', '.join(TOOLS)}, not {tool!r}"
    colour = stroke.get("colour")
    if not isinstance(colour, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
        return f"colour must be #rrggbb, not {colour!r}"
    width = stroke.get("width")
    if not _is_number(width) or not 0 < width <= MAX_WIDTH:
        return f"width must be above 0 and at most {MAX_WIDTH}, not {width!r}"
    points = stroke.get("points")
    if not isinstance(points, (list, tuple)) or not points:
        return "it needs points"
    if len(points) > MAX_POINTS:
        return f"it is at most {MAX_POINTS:,} points, not {len(points):,}"
    for point in points:
        if (
            not isinstance(point, (list, tuple))
            or len(point) != 2
            or not all(_is_number(p) and 0 <= p <= 1 for p in point)
        ):
            return f"a point must be [x, y], each from 0 to 1, not {point!r}"
    if tool == "text" and not (isinstance(stroke.get("text"), str) and stroke["text"].strip()):
        return "a text stroke needs text"
    return None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def reviews_folder(engine: Engine, version_id: str) -> Path:
    """The folder of the pictures of a version's notes, beside its preview run folders;
    made here when it is not there yet."""
    folder = preview_root(engine, engine.ctx.get(version_id)) / "reviews"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _copy_image(
    engine: Engine, version_id: str, note_id: str, image: str | os.PathLike[str]
) -> dict[str, Any]:
    source = Path(image)
    if source.suffix.lower() != ".png" or not source.is_file():
        raise ValueError(f"a note's picture must be a PNG file: {source}")
    target = reviews_folder(engine, version_id) / f"{note_id}.png"
    sha, size = copy_and_hash_file(source, target)
    return {"path": engine.ctx.rel_path(target), "sha256": sha, "size": size}


def resolve(
    engine: Engine, note_ids: Iterable[str], by: str | None = None, *, reopen: bool = False
) -> list[Record]:
    """Tick notes as answered, by the version ``by`` or by hand (None), or ``reopen`` them;
    all of them or, when one is refused, none. Returns the annotations written: a note
    already answered (or already open, for ``reopen``) is left as it is, and so is a deleted
    one."""
    engine.refresh()
    value = False if reopen else {"by": by}
    note_ids = _check_resolve(engine, dict.fromkeys(note_ids), value)
    return [
        engine.projects.annotate(engine.principal, note_id, RESOLVED, value)
        for note_id in note_ids
        if bool(engine.index.value(note_id, RESOLVED)) is reopen
    ]


def _check_resolve(engine: Engine, note_ids: Iterable[str], value: Any) -> list[str]:
    """Refuse a reply, or a note the principal may not tick; returns the notes to tick, the
    deleted ones left out."""
    found = []
    for note_id in note_ids:
        note = engine.ctx.get(note_id, "review_note")
        if note.body.get("reply_to"):
            raise WrongKind(f"{note_id} is a reply: only the note it answers is ticked")
        if engine.index.is_deleted(note_id):
            continue
        action = engine.projects.plain_action(engine.principal, note_id, RESOLVED, value)
        engine.authorize(action, note_id)
        found.append(note_id)
    return found


def delete_note(engine: Engine, note_id: str) -> Record:
    """Delete a note (your own, or anyone's with ``create_structure``); returns the
    annotation."""
    engine.refresh()
    engine.ctx.get(note_id, "review_note")
    return engine.annotate(note_id, "deleted", True)


# Reading ----------------------------------------------------------------------------------
def may_review(engine: Engine, version_id: str) -> bool:
    """Whether the principal holds ``review`` on the version, whoever made it."""
    return engine.projects._reviews(engine.principal, version_id)


def may_decide(engine: Engine, version_id: str) -> bool:
    """Whether the principal may approve the version or ask for a retake (:func:`decide`):
    they may review it, and it is not their own unless ``review.self_approve`` is on."""
    if not may_review(engine, version_id):
        return False
    if _action(engine, engine.ctx.get(version_id)) != "review_own":
        return True
    return bool(engine.ctx.shared_setting("review", "self_approve"))


def _may_review_each(engine: Engine) -> Callable[[str | None], bool]:
    """:func:`may_review` for one version after another, the access mode worked out once."""
    allows_each = getattr(engine.ctx.policy, "allows_each", None)
    if allows_each is None:  # the gateway's policy: it has no mode to work out
        return lambda target_id: engine.ctx.policy.allows(engine.principal, "review", target_id)
    return allows_each(engine.principal, "review")


def may_review_somewhere(engine: Engine) -> bool:
    """Whether the principal holds ``review`` on the project or on a part of it they were
    given a role on, whether or not anything waits there. From the index as it is."""
    from tik_manager5.engine.grants import Rights

    index, allows = engine.index, _may_review_each(engine)
    if allows(engine.ctx.project_id()):
        return True
    rights = getattr(engine.ctx.policy, "rights", lambda: Rights(None, engine))()
    return any(
        allows(scope)
        for scope in rights.granted_scopes(engine.principal)
        if index.find(scope) is not None and not any(map(index.is_deleted, index.lineage(scope)))
    )


def may_mark_done(engine: Engine, version_id: str) -> bool:
    """Whether the principal may mark the version's task done (:func:`decide` with
    ``task_done``)."""
    task_id = _above(engine, version_id, "task")
    return bool(task_id) and tasks.may_set_status(engine, task_id, "done")


def reviews_of(engine: Engine, version_id: str) -> list[dict[str, Any]]:
    """The version's reviews, newest first: ``{id, version_id, by, at, note, media_from,
    media, reviewers, state, decision, notes}``. Each ``media`` entry also has its
    ``abs_path`` and whether it ``exists``; ``state`` is the review's own, which a later
    review of the version leaves alone; ``decision`` is ``{state, by, at, note}`` or None;
    ``notes`` are :func:`note_dict` rows, without the deleted ones."""
    reviews = {r.id: r for r in engine.index.children(version_id, "review")}
    followed = _current_chain(engine.index, version_id)
    latest = _latest_changes(engine.index, version_id)
    chain = dict.fromkeys(change.body["value"].get("review") for change in followed)
    order = [i for i in chain if i in reviews]
    order += sorted(i for i in reviews if i not in chain)
    return [_review_dict(engine, reviews[i], latest.get(i)) for i in order]


def open_notes(engine: Engine, work_id: str) -> list[dict[str, Any]]:
    """The notes nobody answered yet on any version of a work and on the publish versions
    made from it, by version number: :func:`note_dict` rows with ``version_number`` and
    ``version_kind``."""
    index = engine.index
    found = []
    for note in _open_note_records(engine, work_id):
        review = index.get(note.parent_id)
        version = index.get(review.parent_id)
        number = int(version.body["number"])
        found.append(((number, version.kind != "work_version"), note, review, version))
    found.sort(key=lambda f: (*f[0], *_note_order(index, f[1])))
    return [
        {
            **note_dict(engine, note, version.id, _replies(engine, review.id)),
            "version_number": number,
            "version_kind": version.kind,
        }
        for (number, _), note, review, version in found
    ]


def summary(engine: Engine, version_id: str) -> dict[str, Any] | None:
    """What a version's row says about its review: ``{state, review_id, open_notes,
    notes}``, the notes of all its reviews counted without the replies; None when it was
    never sent."""
    value = engine.index.value(version_id, REVIEW)
    if not isinstance(value, dict):
        return None
    change = _latest_changes(engine.index, version_id)[value.get("review")]
    reviews = engine.index.children(version_id, "review")
    notes = [n for review in reviews for n in _top_notes(engine, review.id)]
    return {
        "state": change.body["value"].get("state"),
        "review_id": value.get("review"),
        "open_notes": sum(not engine.index.value(n.id, RESOLVED) for n in notes),
        "notes": len(notes),
    }


def queue(engine: Engine) -> list[dict[str, Any]]:
    """What waits for the principal: the versions in review that they may review and did not
    make (their own too with ``review.self_approve``, marked ``mine``), the newest day
    first, inside it the ones that name them (``for_me``) and then by the tree. ``at`` is
    when it was sent, in UTC, and the days sorted by are UTC's: which day it was where the
    reader is, is the reader's to say. ``path`` is the labels from the project down to the
    category."""
    index = engine.index
    self_approve = engine.ctx.shared_setting("review", "self_approve")
    reviews_there: Callable[[str | None], bool] | None = None
    found = []
    for version_id in index.annotation_targets(REVIEW):
        value = index.value(version_id, REVIEW)
        if not isinstance(value, dict) or value.get("state") != "in_review":
            continue
        version, review = index.find(version_id), index.find(str(value.get("review") or ""))
        if version is None or review is None:  # not synced here yet
            continue
        mine = _action(engine, version) == "review_own"
        if mine and not self_approve:
            continue
        if reviews_there is None:  # nothing in review asks nothing
            reviews_there = _may_review_each(engine)
        if not reviews_there(version_id):
            continue
        lineage = index.lineage(version_id)
        if any(index.is_deleted(i) for i in lineage):
            continue
        found.append((version, review, mine, lineage))
    if not found:
        return []

    names = {p["id"]: p["name"] for p in tasks._named(engine)}
    rows = []
    for version, review, mine, lineage in found:
        labels = _tree_labels(index, lineage)
        thumbnail = current_thumbnail(index, version)
        sender = review.created_by
        row = {
            "version_id": version.id,
            "review_id": review.id,
            "kind": version.kind,
            "at": review.created_at,
            "path": "/".join(labels[:-1]),
            "work": labels[-1] if labels else "",
            "number": int(version.body["number"]),
            "sender": names.get(sender) or tasks.login_name(sender),
            "sender_id": sender,
            "note": review.body.get("note") or "",
            # Not looked for: one look per version that waits adds up on a slow share.
            "thumbnail": str(engine.ctx.abs_path(thumbnail)) if thumbnail else None,
            "for_me": any(engine.principal.is_me(p) for p in review.body.get("reviewers") or ()),
            "mine": mine,
        }
        folded = [label.casefold() for label in labels]
        place = (folded, row["number"], version.kind != "work_version", version.id)
        rows.append((row, place))
    rows.sort(key=lambda r: (not r[0]["for_me"], r[1]))
    rows.sort(key=lambda r: r[0]["at"][:10], reverse=True)  # stable: a day keeps its order
    return [row for row, _ in rows]


def _tree_labels(index, lineage: list[str]) -> list[str]:
    """The labels from the top subproject or task down to the work."""
    records = [index.get(i) for i in reversed(lineage)]
    skipped = ("project", "publish", *VERSION_KINDS)
    return [index.label(r.id) for r in records if r.kind not in skipped]


def _changes(index, version_id: str) -> dict[str, Record]:
    """The version's ``review`` annotations by id."""
    return {
        a.id: a
        for a in index.annotations(version_id, REVIEW)
        if isinstance(a.body.get("value"), dict)
    }


def _leads_to(changes: Mapping[str, Record], change_id: str) -> set[str]:
    """``change_id`` and every change it supersedes, directly or through another."""
    reached: set[str] = set()
    waiting = [change_id]
    while waiting:
        found = waiting.pop()
        if found in changes and found not in reached:
            reached.add(found)
            waiting += changes[found].body.get("supersedes") or ()
    return reached


def _latest_changes(index, version_id: str) -> dict[str | None, Record]:
    """``{review id: the annotation that says how that review stands}``: of the ones naming
    it, the one no other of them supersedes. Between several (written by people who had not
    seen each other's) the version's current one, then one it leads back to, then the
    greatest id."""
    changes = _changes(index, version_id)
    current = index.current(version_id, REVIEW)
    current_id = current.id if current is not None else ""
    followed = _leads_to(changes, current_id)
    naming: dict[str | None, list[str]] = {}
    for change_id, change in changes.items():
        naming.setdefault(change.body["value"].get("review"), []).append(change_id)
    latest = {}
    for review_id, ids in naming.items():
        superseded = {old for i in ids for old in _leads_to(changes, i) - {i}}
        heads = [i for i in ids if i not in superseded] or ids  # ids: only in a cycle
        latest[review_id] = changes[max(heads, key=lambda i: (i == current_id, i in followed, i))]
    return latest


def _current_chain(index, version_id: str) -> list[Record]:
    """The version's current ``review`` annotation and those it leads back to, each before
    the ones it supersedes."""
    changes = _changes(index, version_id)
    current = index.current(version_id, REVIEW)
    reached = _leads_to(changes, current.id) if current is not None else set()
    return _superseding_first([changes[i] for i in reached])


def _superseding_first(changes: list[Record]) -> list[Record]:
    """Each change after every one that supersedes it; the greatest id first between two
    that had not seen each other, as the index picks the one to show."""
    found = {c.id: c for c in changes}
    older = {
        c.id: {i for i in c.body.get("supersedes") or () if i in found and i != c.id}
        for c in changes
    }
    newer = dict.fromkeys(found, 0)
    for ids in older.values():
        for change_id in ids:
            newer[change_id] += 1

    def place(change_id: str) -> tuple[int, str]:
        """A UUIDv7 as a number, negated: the greatest id comes off the heap first."""
        return -int(change_id.replace("-", ""), 16), change_id

    ready = [place(i) for i, count in newer.items() if not count]
    heapq.heapify(ready)
    out = []
    while ready:
        change_id = heapq.heappop(ready)[1]
        out.append(found[change_id])
        for i in older[change_id]:
            newer[i] -= 1
            if not newer[i]:
                heapq.heappush(ready, place(i))
    return out


def _review_dict(engine: Engine, review: Record, change: Record | None) -> dict[str, Any]:
    """One row of :func:`reviews_of`; ``change`` is the latest annotation naming it."""
    body = review.body
    media = []
    for entry in body.get("media") or ():
        path = engine.ctx.abs_path(entry["path"])
        media.append({**entry, "abs_path": str(path), "exists": path.is_file()})
    state = change.body["value"].get("state") if change is not None else None
    decision = None
    if change is not None and state in _DECISIONS:
        decision = {
            "state": state,
            "by": change.created_by,
            "at": change.created_at,
            "note": change.body["value"].get("note") or "",
        }
    replies = _replies(engine, review.id)
    notes = sorted(_top_notes(engine, review.id), key=lambda n: _note_order(engine.index, n))
    return {
        "id": review.id,
        "version_id": review.parent_id,
        "by": review.created_by,
        "at": review.created_at,
        "note": body.get("note") or "",
        "media_from": body.get("media_from"),
        "media": media,
        "reviewers": list(body.get("reviewers") or ()),
        "state": state,
        "decision": decision,
        "notes": [note_dict(engine, note, review.parent_id, replies) for note in notes],
    }


def _replies(engine: Engine, review_id: str) -> dict[str, list[Record]]:
    """``{note id: its replies}`` of a review, by author and that author's order."""
    found: dict[str, list[Record]] = {}
    for note in engine.index.children(review_id, "review_note"):
        if note.body.get("reply_to"):
            found.setdefault(note.body["reply_to"], []).append(note)
    for replies in found.values():
        replies.sort(key=lambda n: _note_order(engine.index, n))
    return found


def _note_order(index, note: Record) -> tuple:
    """The whole version first, then by media entry and frame, then by author and that
    author's own sequence: never by time."""
    media, frame = note.body.get("media"), note.body.get("media_frame")
    actor, seq = index.event_of(note.id)
    return (
        -1 if media is None else media,
        -1 if frame is None else frame,
        actor,
        seq is None,  # not in its author's log here yet: after the ones that are
        seq or 0,
        note.id,
    )


def note_dict(
    engine: Engine, note: Record, version_id: str, replies: Mapping[str, list[Record]] = {}
) -> dict[str, Any]:
    """``{id, review_id, version_id, by, at, text, media, media_frame, media_frame_to,
    frame, strokes, image, reply_to, resolved, resolved_by, replies}``: ``image`` is the
    absolute path of its picture, ``resolved_by`` the version that answered it (None: by
    hand) and ``replies`` the same dicts."""
    body = note.body
    image = body.get("image")
    value = engine.index.value(note.id, RESOLVED)
    keys = ("media", "media_frame", "media_frame_to", "frame", "strokes")
    return {
        "id": note.id,
        "review_id": note.parent_id,
        "version_id": version_id,
        "by": note.created_by,
        "at": note.created_at,
        "text": body.get("text") or "",
        **{key: body.get(key) for key in keys},
        "image": str(engine.ctx.abs_path(image["path"])) if image else None,
        "reply_to": body.get("reply_to"),
        "resolved": bool(value),
        "resolved_by": value.get("by") if isinstance(value, dict) else None,
        "replies": [note_dict(engine, r, version_id) for r in replies.get(note.id, ())],
    }


def review_files(index, record: Record) -> list[dict[str, Any]]:
    """The pictures of every note on the version (``{path, sha256, size}``), deleted notes
    included, for a purge."""
    return [
        dict(note.body["image"])
        for review in index.children(record.id, "review", include_deleted=True)
        for note in index.children(review.id, "review_note", include_deleted=True)
        if note.body.get("image")
    ]


# What is sent -----------------------------------------------------------------------------
def media_for(
    engine: Engine, version: Record, preview: str | None = None
) -> tuple[str, str | None, list[dict[str, Any]]]:
    """What a reviewer of ``version`` watches: ``(media_from, preview annotation id,
    media)``, each entry ``{path, role, sha256, size, first_frame, last_frame, frames,
    fps}`` with ``path`` relative to the project root.

    A work version's preview (``preview``, else the newest); a publish version's own
    preview elements, else the preview of the work version it was made from; else the
    thumbnail. Naming a ``preview`` of a publish version's work version sends that one."""
    source, media_from = version, "preview"
    if version.kind == "publish_version":
        if preview is None:
            media = _entries(engine, _published_files(engine, version), {}, version)
            if media:
                return "publish", None, media
        source = engine.index.find(str(version.body.get("work_version_id") or ""))
        media_from = "work_version"
    previews = previews_of(engine.index, source) if source is not None else []
    if preview is not None:
        previews = [p for p in previews if p["annotation_id"] == preview]
        if not previews:
            raise WrongKind(f"{preview} is not a preview of this version")
    for found in previews:
        media = _entries(engine, found["files"], found["settings"])
        if media:
            return media_from, found["annotation_id"], media
    return "thumbnail", None, _thumbnail(engine, version)


def _entries(
    engine: Engine,
    files: list[dict[str, Any]],
    settings: Mapping[str, Any],
    published: Record | None = None,
) -> list[dict[str, Any]]:
    """The movies among ``files`` and the image sequences no movie was made of; without
    any movie, the stills too. A sequence is named by its first file, and ``frames``
    counts its files."""
    movies = [f for f in files if f["path"].lower().endswith(media_files.VIDEO_EXTENSIONS)]
    out = []
    if movies:
        configured = engine.ctx.shared_setting("preview", "ffmpeg_path")
        ffmpeg = media_files.find_ffmpeg(str(configured or "") or None)
        for movie in movies:
            if published is not None:  # an unsent package is on this machine
                path = engine.ctx.file_path(published, movie["path"])
            else:
                path = engine.ctx.abs_path(movie["path"])
            out.append(_entry(movie, settings, *media_files.probe(path, ffmpeg)))

    images = {f["path"]: f for f in files if f["path"].lower().endswith(STILL_EXTENSIONS)}
    folders: dict[str, list[str]] = {}
    for path in images:
        folder, _, name = path.rpartition("/")
        folders.setdefault(folder, []).append(name)
    sequences, stills = [], []
    for folder, names in folders.items():
        prefix = f"{folder}/" if folder else ""
        found, singles = find_sequences(names)
        sequences += [(s.name, prefix + s.file(s.frames[0]), len(s.frames)) for s in found]
        stills += [prefix + name for name in singles]
    # The DCCs' extractors name a movie after its sequence (the camera), except in a run
    # of one camera, whose movie is ``<work>_review``: there the one is of the other.
    if len(movies) == len(sequences) == 1:
        sequences = []
    made = {PurePosixPath(m["path"]).stem for m in movies}
    out += [
        _entry(images[first], settings, count)
        for name, first, count in sequences
        if name not in made
    ]
    if not movies:
        out += [_entry(images[path], settings) for path in stills]
    return out


def _entry(
    file: Mapping[str, Any],
    settings: Mapping[str, Any],
    frames: int | None = None,
    fps: float | None = None,
) -> dict[str, Any]:
    """One media entry: the file as it was recorded and the scene frames it stands for."""
    first = _frame(settings.get("start_frame"))
    last = _frame(settings.get("end_frame"))
    if first is None:
        first = 1
    if last is None and frames is not None:
        last = first + frames - 1
    return {
        "path": file["path"],
        "role": file.get("role"),
        "sha256": file.get("sha256"),
        "size": file.get("size"),
        "first_frame": first,
        "last_frame": last,
        "frames": frames,
        "fps": fps,
    }


def _frame(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(value)


def _published_files(engine: Engine, version: Record) -> list[dict[str, Any]]:
    """The files of a publish version's preview elements, ``{path, role, sha256, size}``;
    a folder element's are read from the package's manifest, which lists them."""
    roles = version.body.get("previews") or ()
    elements = [e for e in version.body.get("elements") or () if e.get("role") in roles]
    if not any(e.get("bundled") for e in elements):
        return elements
    trees = _manifest_trees(engine, version)
    files = []
    for element in elements:
        if not element.get("bundled"):
            files.append(element)
            continue
        for rel, (sha, size) in (trees.get(element["role"]) or {}).items():
            files.append(
                {
                    "path": f"{element['path']}/{rel}",
                    "role": element["role"],
                    "sha256": sha,
                    "size": size,
                }
            )
    return files


def _manifest_trees(engine: Engine, version: Record) -> dict[str, Any]:
    """``{role: {relative path: [sha256, size]}}`` of the package's folder elements; empty
    when the manifest is not on this machine."""
    rel = engine.ctx.rel_path(engine.publishing.package_dir(version) / MANIFEST_NAME)
    try:
        manifest = json.loads(engine.ctx.file_path(version, rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    trees = manifest.get("files") if isinstance(manifest, dict) else None
    return trees if isinstance(trees, dict) else {}


def _thumbnail(engine: Engine, version: Record) -> list[dict[str, Any]]:
    """The version's thumbnail as one still; nothing when it has none."""
    path = current_thumbnail(engine.index, version)
    if path is None:
        return []
    try:
        sha, size = hash_file(engine.ctx.file_path(version, path))
    except OSError:  # not on this machine: the review still names it
        sha, size = None, None
    return [_entry({"path": path, "role": "thumbnail", "sha256": sha, "size": size}, {})]
