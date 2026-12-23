"""``reviews.*`` (TM5-200): sending a version for review, the queue, notes, the decision,
and the review summary on version dicts."""

from __future__ import annotations

import json

import pytest

from tik_manager5 import media
from tik_manager5.engine import Principal
from tik_manager5.engine.errors import WrongKind
from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.store.memory import MemoryStore

from ..engine.conftest import FakeSceneHandler

STROKE = {
    "id": "s1",
    "tool": "pen",
    "colour": "#ff0000",
    "width": 0.01,
    "points": [[0.1, 0.1], [0.5, 0.5]],
}


def _extract(directory):
    (directory / "cache.abc").write_bytes(b"abc")
    return [("cache", directory / "cache.abc")]


@pytest.fixture(autouse=True)
def probed(monkeypatch):
    """Every movie has 10 frames at 24 fps."""
    monkeypatch.setattr(media, "probe", lambda path, ffmpeg=None, timeout=30: (10, 24.0))


@pytest.fixture
def engine(api, opened):
    return api.project(opened["handle"]).engine


@pytest.fixture
def reviewer(backend, opened, engine, tmp_path):
    """John Smith's sidecar on the same project: ``{rpc, handle, call, id}``."""
    john = engine.create_principal(opened["project"]["id"], "John Smith", "user", "")
    api = SidecarApi(
        Principal(john.id, "John Smith", "user"),
        store_factory=lambda root, actor: MemoryStore(actor, backend),
        host="ws2",
    )
    rpc = Dispatcher(api)
    handle = rpc.call("project.open", {"project_root": str(tmp_path)})["handle"]

    def call(method, **params):
        rpc.call("project.refresh", {"handle": handle})
        return rpc.call(method, {"handle": handle, **params})

    return {"rpc": rpc, "handle": handle, "call": call, "id": john.id}


def _version(engine, opened, previews=("main",)):
    """A new work version with one preview run per label, each of one movie."""
    version = engine.new_work_version(opened["work"]["id"], FakeSceneHandler())
    for label in previews:
        folder = engine.new_preview_folder(version.id)
        (folder / f"{label}.mp4").write_bytes(label.encode())
        engine.record_preview(
            version.id,
            folder,
            [("review", folder / f"{label}.mp4")],
            label=label,
            settings={"start_frame": 1001, "end_frame": 1010},
        )
    return version


def test_send_then_queue_then_note_then_decide_round_trip(opened, engine, reviewer):
    arda, john = opened["call"], reviewer["call"]
    version = _version(engine, opened)
    review = arda("reviews.send", version_id=version.id, note="blocking pass")["review"]
    assert (review["state"], review["note"], review["by"]) == ("in_review", "blocking pass", "arda")
    assert review["by_name"] == "arda" and review["decision"] is None
    assert review["media"][0]["exists"] is True
    assert arda("reviews.send", version_id=version.id)["review"]["id"] == review["id"]

    assert arda("reviews.queue") == {"rows": [], "count": 0, "may_review": True}
    queue = john("reviews.queue")
    assert queue["count"] == 1
    row = queue["rows"][0]
    assert (row["version_id"], row["number"], row["note"]) == (version.id, 1, "blocking pass")

    note = john(
        "reviews.note",
        review_id=review["id"],
        text="Lower the arm",
        media=0,
        media_frame=2,
        media_frame_to=4,
        strokes=[STROKE],
    )["note"]
    assert (note["text"], note["frame"], note["media_frame_to"]) == ("Lower the arm", 1003, 4)
    assert note["strokes"] == [STROKE]
    assert (note["by"], note["by_name"]) == (reviewer["id"], "John Smith")
    reply = arda("reviews.note", review_id=review["id"], text="Both?", reply_to=note["id"])["note"]
    assert (reply["reply_to"], reply["by_name"]) == (note["id"], "arda")

    decided = john("reviews.decide", version_id=version.id, state="retake", note="Arms")
    assert decided == {"state": "retake", "promoted": False, "promotion": None}
    assert john("reviews.queue")["count"] == 0

    got = arda("reviews.get", version_id=version.id)
    (seen,) = got["reviews"]
    assert seen["decision"]["by_name"] == "John Smith" and seen["decision"]["note"] == "Arms"
    assert seen["notes"][0]["by_name"] == "John Smith"
    assert [r["by_name"] for r in seen["notes"][0]["replies"]] == ["arda"]
    json.dumps(got)

    work = {"work_id": opened["work"]["id"]}
    (still,) = arda("reviews.open_notes", **work)["notes"]
    assert (still["id"], still["version_number"]) == (note["id"], 1)
    assert still["by_name"] == "John Smith" and got["open_notes"] == [still]
    ticked = arda("reviews.resolve", note_ids=[note["id"]], by=version.id)
    assert ticked == {"written": 1}
    assert arda("reviews.open_notes", **work) == {"notes": []}
    assert arda("reviews.resolve", note_ids=[note["id"]], reopen=True) == {"written": 1}
    assert len(arda("reviews.open_notes", **work)["notes"]) == 1
    assert john("reviews.delete_note", note_id=note["id"]) == {}
    assert arda("project.refresh") is not None
    assert arda("reviews.open_notes", **work) == {"notes": []}

    second = _version(engine, opened)
    arda("reviews.send", version_id=second.id)
    assert arda("reviews.withdraw", version_id=second.id) == {"state": "withdrawn"}


def test_send_takes_a_preview_reviewers_and_answered_notes(opened, engine, reviewer):
    arda, john = opened["call"], reviewer["call"]
    first = _version(engine, opened)
    review = arda("reviews.send", version_id=first.id)["review"]
    note = john("reviews.note", review_id=review["id"], text="Lower the arm")["note"]
    second = _version(engine, opened, ("front", "side"))
    options = arda("reviews.send_options", version_id=second.id)
    assert [(p["label"], p["movies"]) for p in options["previews"]] == [("side", 1), ("front", 1)]
    assert [n["id"] for n in options["open_notes"]] == [note["id"]]
    assert reviewer["id"] in [p["id"] for p in options["people"]]
    assert options["unsaved"] is None and options["state"] is None

    sent = arda(
        "reviews.send",
        version_id=second.id,
        preview=options["previews"][1]["id"],
        reviewers=[reviewer["id"]],
        answered=[note["id"]],
    )["review"]
    assert sent["media"][0]["path"].endswith("front.mp4")
    assert sent["reviewers"] == [reviewer["id"]]
    assert john("reviews.queue")["rows"][0]["for_me"] is True
    after = arda("reviews.send_options", version_id=second.id)
    assert after["open_notes"] == [] and after["state"] == "in_review"


def test_a_publish_version_shows_its_works_notes_and_says_when_it_was_promoted(
    opened, engine, reviewer
):
    arda, john = opened["call"], reviewer["call"]
    version = _version(engine, opened)
    review = arda("reviews.send", version_id=version.id)["review"]
    note = john("reviews.note", review_id=review["id"], text="Lower the arm")["note"]
    published = engine.publish(version.id, _extract, "cache")
    options = arda("reviews.send_options", version_id=published.id)
    assert options["previews"] == []
    assert [n["id"] for n in options["open_notes"]] == [note["id"]]
    got = arda("reviews.get", version_id=published.id)
    assert got["reviews"] == [] and [n["id"] for n in got["open_notes"]] == [note["id"]]

    arda("reviews.send", version_id=published.id)
    decide = {"version_id": published.id, "state": "approved"}
    approved = {"state": "approved", "promoted": False, "promotion": None}
    assert john("reviews.decide", **decide) == approved
    engine.set_setting("review", "approve_promotes", True)
    promoted = {**approved, "promoted": True, "promotion": "promoted"}
    assert john("reviews.decide", **decide) == promoted
    assert john("reviews.decide", **decide) == {**approved, "promotion": "already"}


def test_a_promotion_that_was_refused_is_not_reported(opened, engine, reviewer, monkeypatch):
    from tik_manager5.engine import Engine
    from tik_manager5.engine.errors import PublishError

    published = engine.publish(_version(engine, opened).id, _extract, "cache")
    opened["call"]("reviews.send", version_id=published.id)
    engine.set_setting("review", "approve_promotes", True)

    def refuse(self, *args, **kwargs):
        raise PublishError("not at the studio yet")

    monkeypatch.setattr(Engine, "promote_publish_version", refuse)
    decided = reviewer["call"]("reviews.decide", version_id=published.id, state="approved")
    assert decided == {"state": "approved", "promoted": False, "promotion": "not_promoted"}


def test_version_dicts_carry_the_review_summary(opened, engine, reviewer):
    arda = opened["call"]
    work = {"work_id": opened["work"]["id"]}
    version = _version(engine, opened)
    published = engine.publish(version.id, _extract, "cache")
    assert arda("work_versions.details", **work)["work_versions"][0]["review"] is None
    assert arda("publish_versions.details", **work)["publish_versions"][0]["review"] is None

    review = arda("reviews.send", version_id=version.id)["review"]
    reviewer["call"]("reviews.note", review_id=review["id"], text="Lower the arm")
    of_publish = arda("reviews.send", version_id=published.id)["review"]
    arda("project.refresh")
    summary = {"state": "in_review", "review_id": review["id"], "open_notes": 1, "notes": 1}
    assert arda("work_versions.details", **work)["work_versions"][0]["review"] == summary
    summary = {"state": "in_review", "review_id": of_publish["id"], "open_notes": 0, "notes": 0}
    assert arda("publish_versions.details", **work)["publish_versions"][0]["review"] == summary


def test_get_reports_what_i_may_do(opened, engine, reviewer):
    arda, john = opened["call"], reviewer["call"]
    version = _version(engine, opened)
    keys = ("may_review", "may_decide", "author_is_me")

    def rights(call):
        got = call("reviews.get", version_id=version.id)
        return tuple(got[key] for key in keys)

    assert rights(arda) == (True, False, True)  # not on her own version
    assert rights(john) == (True, True, False)
    engine.set_setting("review", "self_approve", True)
    assert rights(arda) == (True, True, True)


def test_get_says_whether_i_may_mark_the_task_done(opened, engine, reviewer):
    """The engine's own rule for setting the task to done, its tracker lock included."""
    version, task = _version(engine, opened), opened["task"]["id"]
    published = engine.publish(version.id, _extract, "cache")

    def may(call):
        found = {
            call("reviews.get", version_id=v.id)["may_mark_done"] for v in (version, published)
        }
        assert len(found) == 1
        return found.pop()

    assert may(opened["call"]) is True and may(reviewer["call"]) is True
    # A task a production tracker owns: its status changes there.
    link = {"id": "k1", "entity": "task"}
    engine.annotate(task, "tracker.kitsu", link)
    engine.annotate(opened["project"]["id"], "tracker.kitsu", {"drives_structure": True})
    assert may(opened["call"]) is False
    engine.annotate(opened["project"]["id"], "tracker.kitsu", {"drives_structure": False})
    assert may(opened["call"]) is True
    # A project that cannot be changed here.
    engine.ctx.read_only = lambda: "locked to another studio"
    assert may(opened["call"]) is False


def test_marking_done_is_the_leads_not_the_assigned_persons(opened, engine, monkeypatch):
    version, task = _version(engine, opened), opened["task"]["id"]
    engine.create_assignment(task, engine.principal.id)
    real = type(engine.ctx.policy).allows
    monkeypatch.setattr(
        type(engine.ctx.policy),
        "allows",
        lambda self, who, needs, target: needs != "assign" and real(self, who, needs, target),
    )
    assert opened["call"]("reviews.get", version_id=version.id)["may_mark_done"] is False
    opened["call"]("tasks.set_status", task_ids=[task], status="review")  # this they may


def test_someone_who_may_not_review_may_not_decide(opened, engine, reviewer, monkeypatch):
    from tik_manager5.engine import reviews

    version = _version(engine, opened)
    engine.set_setting("review", "self_approve", True)
    monkeypatch.setattr(reviews, "may_review", lambda engine, version_id: False)
    got = opened["call"]("reviews.get", version_id=version.id)
    assert (got["may_review"], got["may_decide"]) == (False, False)


def test_get_asks_the_engine_whether_i_may_decide(opened, engine, monkeypatch):
    from tik_manager5.engine import reviews

    version = _version(engine, opened)
    asked = []
    monkeypatch.setattr(reviews, "may_decide", lambda eng, vid: asked.append(vid) or True)
    assert opened["call"]("reviews.get", version_id=version.id)["may_decide"] is True
    assert asked == [version.id]


def test_the_queue_after_the_tree_does_not_read_the_project_again(opened, engine, monkeypatch):
    """What the hub asks after its tree, for To review, costs no event log on the share."""
    monkeypatch.setattr(engine, "read_max_age", 60.0)
    call, refreshed, refresh = opened["call"], [], engine.index.refresh
    engine._refresh_began = None
    monkeypatch.setattr(engine.index, "refresh", lambda: refreshed.append(1) or refresh())
    call("project.tree")
    assert call("reviews.queue") == {"rows": [], "count": 0, "may_review": True}
    assert len(refreshed) == 1


def test_note_with_a_picture_path(opened, engine, reviewer, tmp_path):
    version = _version(engine, opened)
    review = opened["call"]("reviews.send", version_id=version.id)["review"]
    picture = tmp_path / "drawn.png"
    picture.write_bytes(b"png")
    note = reviewer["call"](
        "reviews.note",
        review_id=review["id"],
        media=0,
        media_frame=0,
        strokes=[STROKE],
        image_path=str(picture),
    )["note"]
    copied = engine.project_root / note["image"]
    assert copied != picture and copied.read_bytes() == b"png"


def test_a_reply_to_a_note_deleted_meanwhile_is_refused(opened, engine, reviewer, rpc):
    version = _version(engine, opened)
    review = opened["call"]("reviews.send", version_id=version.id)["review"]
    note = reviewer["call"]("reviews.note", review_id=review["id"], text="Lower the arm")["note"]
    reviewer["call"]("reviews.delete_note", note_id=note["id"])
    params = {"review_id": review["id"], "text": "Both?", "reply_to": note["id"]}
    request = {"jsonrpc": "2.0", "id": 1, "method": "reviews.note"}
    found = rpc.handle({**request, "params": {"handle": opened["handle"], **params}})["error"]
    assert found["message"] == "That note was deleted."
    assert (found["code"], found["data"]["type"]) == (codes.INVALID_VALUE, "WrongKind")
    assert len(list(engine.store.iter_records("review_note"))) == 1


def test_errors_come_back_as_sidecar_errors_not_crashes(opened, engine, reviewer, rpc):
    version = _version(engine, opened)
    review = opened["call"]("reviews.send", version_id=version.id)["review"]

    def error(who, handle, method, **params):
        request = {"jsonrpc": "2.0", "id": 1, "method": method}
        return who.handle({**request, "params": {"handle": handle, **params}})["error"]

    john = (reviewer["rpc"], reviewer["handle"])
    arda = (rpc, opened["handle"])
    found = error(*john, "reviews.decide", version_id=version.id, state="retake")
    assert found["message"] == "Say what to change."
    assert found["code"] == codes.INVALID_PARAMS
    found = error(*arda, "reviews.decide", version_id=version.id, state="approved")
    assert found["message"] == "You cannot approve your own version."
    assert found["code"] == codes.PERMISSION_DENIED
    found = error(*john, "reviews.note", review_id=review["id"])
    assert found["message"] == "a note needs text or a drawing"
    for method in ("reviews.get", "reviews.send_options", "reviews.send"):
        found = error(*arda, method, version_id=opened["task"]["id"])
        assert (found["code"], found["data"]["type"]) == (codes.INVALID_VALUE, "WrongKind")
    with pytest.raises(WrongKind):
        opened["call"]("reviews.open_notes", work_id=opened["task"]["id"])
