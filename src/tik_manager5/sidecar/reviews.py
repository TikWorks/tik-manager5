"""``reviews.*`` sidecar methods (TM5-200): sending a version for review, the reviewer's
queue, notes on a review and the decision. ``work_versions.details`` and
``publish_versions.details`` show each version's ``review`` summary.

The rules are ``tik_manager5.engine.reviews``'s, imported when a method is called. Beside
each principal id (``by``) goes the person's name (``by_name``).

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tik_manager5.engine import Engine
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.previews import VERSION_KINDS
from tik_manager5.engine.tasks import assignable_people, person_namer
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, _require_kind, method

VERSION = Param("version_id", "id", description="A work version or publish version.")


def _optional(name: str, type_name: str, description: str) -> Param:
    return Param(name, type_name, False, nullable=True, description=description)


def _name_note(note: dict[str, Any], name: Callable[[str], str]) -> dict[str, Any]:
    replies = [_name_note(reply, name) for reply in note["replies"]]
    return {**note, "by_name": name(note["by"]), "replies": replies}


def _name_review(review: dict[str, Any], name: Callable[[str], str]) -> dict[str, Any]:
    decision = review["decision"]
    return {
        **review,
        "by_name": name(review["by"]),
        "decision": decision and {**decision, "by_name": name(decision["by"])},
        "notes": [_name_note(note, name) for note in review["notes"]],
    }


def _reviews(engine: Engine, version_id: str) -> list[dict[str, Any]]:
    name = person_namer(engine)
    return [_name_review(review, name) for review in engine.reviews_of(version_id)]


def _version(engine: Engine, version_id: str):
    record = engine.get(version_id)
    if record.kind not in VERSION_KINDS:
        raise WrongKind(f"{version_id} is a {record.kind}, not a version")
    return record


def _open_notes(engine: Engine, work_id: str) -> list[dict[str, Any]]:
    name = person_namer(engine)
    return [_name_note(note, name) for note in engine.open_review_notes(work_id)]


def _open_notes_of_version(engine: Engine, version_id: str) -> list[dict[str, Any]]:
    """The open notes of the version's work (a publish version's: the one it is made from)."""
    work = next((r for r in engine.index.ancestors(version_id) if r.kind == "work"), None)
    return [] if work is None else _open_notes(engine, work.id)


def _state(engine: Engine, version_id: str) -> str | None:
    from tik_manager5.engine.reviews import review_state

    return review_state(engine.index, version_id)


@method(
    "reviews.send",
    "Send a work version or publish version for review. The task moves to Review where the "
    "sender may move it. A version already in review is not sent twice: its open review "
    "comes back. The author needs write_work_versions, anyone else review.",
    (
        HANDLE,
        VERSION,
        Param("note", "string", required=False, default="", description="One line for them."),
        _optional("preview", "id", "The preview to send (default: the newest)."),
        Param(
            "reviewers",
            "array",
            required=False,
            default=(),
            description="Principal ids of the people asked (none: everyone who may review).",
        ),
        Param(
            "answered",
            "array",
            required=False,
            default=(),
            description="Ids of the open notes this version answers; they are ticked.",
        ),
    ),
    result="{review: Review}",
)
def _reviews_send(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        sent = engine.send_to_review(
            p["version_id"],
            p["note"],
            preview=p["preview"],
            reviewers=p["reviewers"],
            answered=p["answered"],
        )
        found = _reviews(engine, p["version_id"])
        return {"review": next(review for review in found if review["id"] == sent.id)}


@method(
    "reviews.withdraw",
    "Take a version back out of review.",
    (HANDLE, VERSION),
    result="{state: string}",
)
def _reviews_withdraw(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.withdraw_review(p["version_id"])
        return {"state": _state(engine, p["version_id"])}


@method(
    "reviews.queue",
    "The versions waiting for this person's review: the newest day first, inside it the "
    "ones that name them and then by the tree. at is when it was sent, in UTC: the days here "
    "are UTC's, and the client shows its own. may_review: they may review something in the "
    "project, whether or not anything waits.",
    (HANDLE,),
    result="{rows: ReviewQueueRow[], count: number, may_review: boolean}",
)
def _reviews_queue(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.reviews import may_review_somewhere

    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        rows = engine.review_queue()
        may_review = bool(rows) or may_review_somewhere(engine)
        return {"rows": rows, "count": len(rows), "may_review": may_review}


@method(
    "reviews.get",
    "A version's reviews with their notes, newest first, the open notes of its work, and "
    "what this person may do: may_review (write notes), may_decide (approve or ask for a "
    "retake; not on their own version unless review.self_approve is on), may_mark_done (mark "
    "the version's task done; never one a production tracker owns).",
    (HANDLE, VERSION),
    result="{reviews: Review[], open_notes: ReviewNote[], may_review: boolean, "
    "may_decide: boolean, may_mark_done: boolean, author_is_me: boolean}",
)
def _reviews_get(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.reviews import may_decide, may_mark_done, may_review

    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        version = _version(engine, p["version_id"])
        return {
            "reviews": _reviews(engine, version.id),
            "open_notes": _open_notes_of_version(engine, version.id),
            "may_review": may_review(engine, version.id),
            "may_decide": may_decide(engine, version.id),
            "may_mark_done": may_mark_done(engine, version.id),
            "author_is_me": engine.principal.is_me(
                version.body.get("author") or version.created_by
            ),
        }


@method(
    "reviews.open_notes",
    "The review notes nobody answered yet on a work's versions and on the publish versions "
    "made from it, by version number.",
    (HANDLE, Param("work_id", "id")),
    result="{notes: ReviewNote[]}",
)
def _reviews_open_notes(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        _require_kind(engine, p["work_id"], "work")
        return {"notes": _open_notes(engine, p["work_id"])}


@method(
    "reviews.note",
    "Write a note on a review: text, a drawing or both, on one frame of what was sent, a "
    "range of frames or the whole version. Needs review; the version's author replies with "
    "write_work_versions.",
    (
        HANDLE,
        Param("review_id", "id"),
        Param("text", "string", required=False, default=""),
        _optional("media", "integer", "The entry of the review's media, from 0."),
        _optional("media_frame", "integer", "The frame inside that entry, from 0."),
        _optional("media_frame_to", "integer", "The last frame of a range."),
        _optional("strokes", "array", "The drawing: {id, tool, colour, width, points}[]."),
        _optional(
            "image_path",
            "string",
            "A PNG on this machine of the frame with the drawing on it; it is copied.",
        ),
        _optional("reply_to", "id", "The note this one answers."),
    ),
    result="{note: ReviewNote}",
)
def _reviews_note(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.reviews import note_dict

    project, engine = _engine(api, p)
    with project.lock:
        written = engine.add_review_note(
            p["review_id"],
            p["text"],
            media=p["media"],
            media_frame=p["media_frame"],
            media_frame_to=p["media_frame_to"],
            strokes=p["strokes"],
            image=p["image_path"],
            reply_to=p["reply_to"],
        )
        note = note_dict(engine, written, engine.index.get(p["review_id"]).parent_id)
        return {"note": _name_note(note, person_namer(engine))}


@method(
    "reviews.resolve",
    "Tick notes as answered by a version, or by hand without one, or reopen them; all of "
    "them or, when one is refused, none. Whoever may save versions there, or review.",
    (
        HANDLE,
        Param("note_ids", "array", description="The notes' ids."),
        _optional("by", "id", "The version that answers them (null: ticked by hand)."),
        Param("reopen", "boolean", required=False, default=False),
    ),
    result="{written: number}",
)
def _reviews_resolve(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        written = engine.resolve_review_notes(p["note_ids"], p["by"], reopen=p["reopen"])
        return {"written": len(written)}


@method(
    "reviews.delete_note",
    "Delete a note: your own, or anyone's with create_structure.",
    (HANDLE, Param("note_id", "id")),
    result="{}",
)
def _reviews_delete_note(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.delete_review_note(p["note_id"])
        return {}


@method(
    "reviews.decide",
    "Approve a version sent for review, or ask for a retake, which says what to change in "
    "note or in a note on the review. Deciding again changes it. Needs review. promoted: "
    "this approval made the publish version the promoted one (review.approve_promotes). "
    "promotion: promoted, already (it was before), not_promoted (this person may not promote "
    "it, or it is not at the studio yet), or null when nothing was to be promoted.",
    (
        HANDLE,
        VERSION,
        Param("state", "string", description="approved or retake."),
        Param("note", "string", required=False, default=""),
        Param(
            "task_done",
            "boolean",
            required=False,
            default=False,
            description="With approved: mark the task done.",
        ),
    ),
    result="{state: string, promoted: boolean, "
    "promotion: 'promoted' | 'already' | 'not_promoted' | null}",
)
def _reviews_decide(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.reviews import is_promoted, promotion_after

    project, engine = _engine(api, p)
    version_id = p["version_id"]
    with project.lock:
        engine.refresh()
        before = is_promoted(engine, version_id)
        engine.decide_review(version_id, p["state"], p["note"], task_done=p["task_done"])
        promotion = promotion_after(engine, version_id, p["state"], before)
        return {
            "state": _state(engine, version_id),
            "promoted": promotion == "promoted",
            "promotion": promotion,
        }


@method(
    "reviews.send_options",
    "What the Send to Review dialog offers for a version: its previews, newest first (none "
    "for a publish version without one: what is sent is then picked for it), the people to "
    "ask, the open notes of its work and its review state. unsaved is null here; a DCC says "
    "whether its scene has unsaved changes.",
    (HANDLE, VERSION),
    result="{previews: {id, label, movies: number}[], people: {id, name, initials, type, "
    "active, me}[], open_notes: ReviewNote[], unsaved: null, state: string | null}",
)
def _reviews_send_options(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        version = _version(engine, p["version_id"])
        return {
            "previews": [
                {"id": e["annotation_id"], "label": e["label"], "movies": len(e["movies"])}
                for e in engine.previews_of(version.id)
            ],
            "people": assignable_people(engine),
            "open_notes": _open_notes_of_version(engine, version.id),
            "unsaved": None,
            "state": _state(engine, version.id),
        }
