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
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Iterable, Mapping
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
    "media_for",
    "resolve",
    "review_state",
    "reviews_folder",
    "send",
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
    _check_resolve(engine, answered, {"by": version_id})  # before anything is written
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
    if _action(engine, version) == "review_own":
        if not engine.ctx.shared_setting("review", "self_approve"):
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
    already answered (or already open, for ``reopen``) is left as it is."""
    engine.refresh()
    note_ids = list(dict.fromkeys(note_ids))
    value = False if reopen else {"by": by}
    _check_resolve(engine, note_ids, value)
    return [
        engine.projects.annotate(engine.principal, note_id, RESOLVED, value)
        for note_id in note_ids
        if bool(engine.index.value(note_id, RESOLVED)) is reopen
    ]


def _check_resolve(engine: Engine, note_ids: Iterable[str], value: Any) -> None:
    """Refuse a reply, or a note the principal may not tick."""
    for note_id in note_ids:
        note = engine.ctx.get(note_id, "review_note")
        if note.body.get("reply_to"):
            raise WrongKind(f"{note_id} is a reply: only the note it answers is ticked")
        action = engine.projects.plain_action(engine.principal, note_id, RESOLVED, value)
        engine.authorize(action, note_id)


def delete_note(engine: Engine, note_id: str) -> Record:
    """Delete a note (your own, or anyone's with ``create_structure``); returns the
    annotation."""
    engine.refresh()
    engine.ctx.get(note_id, "review_note")
    return engine.annotate(note_id, "deleted", True)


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
