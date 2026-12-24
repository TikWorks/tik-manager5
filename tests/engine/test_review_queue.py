"""Artist review (TM5-200), the read side: the reviewer's queue, a version's reviews, a
work's open notes and the summary a version row shows."""

from __future__ import annotations

import json

import pytest

from tests.grant_helper import grant
from tik_manager5 import media
from tik_manager5.core import records
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine import Principal, access
from tik_manager5.engine.reviews import may_review, may_review_somewhere

from .conftest import ADAM
from .test_publishing import _extract
from .test_reviews import _artist, _elsewhere, _preview, _reviewer

JOHN = Principal("john", "John Smith", "user")
JANE = Principal("jane", "Jane Doe", "user")


@pytest.fixture(autouse=True)
def probed(monkeypatch):
    """Every movie has 10 frames at 24 fps."""
    monkeypatch.setattr(media, "probe", lambda path, ffmpeg=None, timeout=30: (10, 24.0))


@pytest.fixture
def john(make_engine, engine, shot):
    """A reviewer beside Arda, who sends (an open project). His own work makes him one of
    the project's people, who can be named."""
    john = make_engine(JOHN)
    john.create_work(shot["category"].id, "his", "maya")
    engine.refresh()
    return john


def _sent(engine, work, handler, note="", **kwargs):
    """A new work version of ``work`` sent for review: ``(version, review)``."""
    version = engine.new_work_version(work.id, handler)
    _preview(engine, version.id)
    return version, engine.send_to_review(version.id, note, **kwargs)


def _clock(monkeypatch, stamp):
    monkeypatch.setattr(records, "utc_now", lambda: stamp)


def _ids(rows):
    return [row["version_id"] for row in rows]


# The queue --------------------------------------------------------------------------------


def test_queue_lists_what_i_may_review_and_did_not_send(engine, shot, handler, john):
    version, review = _sent(engine, shot["work"], handler, "blocking pass")
    engine.new_work_version(shot["work"].id, handler)  # never sent
    withdrawn, _ = _sent(engine, shot["work"], handler)
    engine.withdraw_review(withdrawn.id)
    published = engine.publish(version.id, _extract({"main": ("a.abc", b"x")}), "main")
    of_publish = engine.send_to_review(published.id)
    john.refresh()
    first, second = john.review_queue()
    assert first == {
        "version_id": version.id,
        "review_id": review.id,
        "kind": "work_version",
        "at": review.created_at,
        "path": "SEQ01/SH010/anim/Animation",
        "work": "anim_Animation_main",
        "number": 1,
        "sender": "arda",
        "sender_id": "arda",
        "note": "blocking pass",
        "thumbnail": str(engine.ctx.abs_path(version.body["thumbnail"])),
        "for_me": False,
        "mine": False,
    }
    assert (second["version_id"], second["review_id"]) == (published.id, of_publish.id)
    assert (second["kind"], second["path"]) == ("publish_version", first["path"])
    assert (second["work"], second["number"]) == ("anim_Animation_main", 1)
    json.dumps([first, second])
    assert engine.review_queue() == []  # her own
    john.decide_review(version.id, "approved")
    assert _ids(john.review_queue()) == [published.id]


def test_queue_is_empty_for_someone_who_does_not_review(make_engine, engine, shot, handler):
    adam = _artist(make_engine, engine, shot["project"])
    version, _ = _sent(engine, shot["work"], handler)
    adam.refresh()
    assert adam.review_queue() == [] and not may_review(adam, version.id)


def test_may_review_does_not_look_at_who_made_the_version(make_engine, engine, shot, handler):
    version, _ = _sent(engine, shot["work"], handler)
    adam = _reviewer(make_engine, engine, shot["project"])
    adam.refresh()
    assert may_review(engine, version.id) and may_review(adam, version.id)
    assert _ids(adam.review_queue()) == [version.id]


def test_queue_names_the_sender_as_the_project_does(make_engine, engine, shot, handler):
    person = engine.create_principal(shot["project"].id, "Jane Doe")
    jane = make_engine(Principal(person.id, "jane", "user"))
    _sent(jane, shot["work"], handler)
    engine.refresh()
    (row,) = engine.review_queue()
    assert (row["sender"], row["sender_id"]) == ("Jane Doe", person.id)


def test_queue_puts_named_reviewers_first_then_tree_order(engine, shot, handler, john, monkeypatch):
    _clock(monkeypatch, "2026-12-23T10:00:00.000Z")
    in_light, _ = _sent(engine, _elsewhere(engine, shot), handler)  # first, later in the tree
    v1, v2, v3 = (engine.new_work_version(shot["work"].id, handler) for _ in range(3))
    for version, people in ((v3, ["john"]), (v2, []), (v1, ["arda"])):
        engine.send_to_review(version.id, reviewers=people)
    john.refresh()
    rows = john.review_queue()
    assert _ids(rows) == [v3.id, v1.id, v2.id, in_light.id]
    assert [row["for_me"] for row in rows] == [True, False, False, False]


def test_queue_groups_by_the_senders_day(engine, shot, handler, john, monkeypatch):
    v1, v2, v3 = (engine.new_work_version(shot["work"].id, handler) for _ in range(3))
    for version, stamp, people in (
        (v1, "2026-12-21T23:59:00.000Z", ["john"]),
        (v3, "2026-12-22T09:00:00.000Z", []),
        (v2, "2026-12-22T18:00:00.000Z", []),
    ):
        _clock(monkeypatch, stamp)
        engine.send_to_review(version.id, reviewers=people)
    john.refresh()
    rows = john.review_queue()
    assert [(r["at"][:10], r["version_id"]) for r in rows] == [
        ("2026-12-22", v2.id),  # inside a day by the tree, not the time
        ("2026-12-22", v3.id),
        ("2026-12-21", v1.id),
    ]


def test_self_approve_puts_my_own_versions_in_my_queue(engine, shot, handler, john):
    version, _ = _sent(engine, shot["work"], handler)
    assert engine.review_queue() == []
    engine.set_setting("review", "self_approve", True)
    (row,) = engine.review_queue()
    assert row["version_id"] == version.id and row["mine"] is True
    john.refresh()
    (row,) = john.review_queue()
    assert row["mine"] is False


@pytest.fixture
def guarded_adam(make_engine, engine, shot):
    """Adam where the access mode is guardrails, under the policy every local engine uses:
    he reviews what is under the task of ``shot`` only."""
    engine.create_principal(shot["project"].id, ADAM.id, "user", "adam@studio.test")
    grant(engine, shot["project"].id, ADAM.id, shot["task"].id, ["review"])
    engine.set_setting("access", "mode", "guardrails")
    return make_engine(ADAM)


def test_the_access_mode_is_asked_once_for_the_whole_queue(
    engine, shot, handler, guarded_adam, monkeypatch
):
    """Working it out reads the studio's choice: not again for every version that waits."""
    versions = [_sent(engine, shot["work"], handler)[0] for _ in range(3)]
    guarded_adam.refresh()
    asked, mode_for = [], access.mode_for
    monkeypatch.setattr(access, "mode_for", lambda eng: asked.append(eng) or mode_for(eng))
    assert _ids(guarded_adam.review_queue()) == [v.id for v in versions]
    assert len(asked) == 1


def test_the_queue_holds_what_may_review_allows(engine, shot, handler, guarded_adam):
    here, _ = _sent(engine, shot["work"], handler)
    elsewhere, _ = _sent(engine, _elsewhere(engine, shot), handler)
    guarded_adam.refresh()
    assert _ids(guarded_adam.review_queue()) == [here.id]
    assert [may_review(guarded_adam, v.id) for v in (here, elsewhere)] == [True, False]
    engine.set_setting("access", "mode", "enforced")  # local engines only read
    guarded_adam.refresh()
    assert guarded_adam.review_queue() == []


def test_who_reviews_a_part_of_the_project_reviews_somewhere(engine, shot, guarded_adam):
    """To review is offered to them while it is still empty."""
    assert may_review_somewhere(engine)  # she made the project
    assert may_review_somewhere(guarded_adam)
    engine.delete(shot["task"].id)
    guarded_adam.refresh()
    assert not may_review_somewhere(guarded_adam)
    assert guarded_adam.review_queue() == []


def test_a_waiting_thumbnail_is_not_looked_for_on_the_share(engine, shot, handler, john):
    """One look per version that waits adds up there; who shows it finds out."""
    version, _ = _sent(engine, shot["work"], handler)
    path = engine.ctx.abs_path(version.body["thumbnail"])
    path.unlink()
    john.refresh()
    assert john.review_queue()[0]["thumbnail"] == str(path)


def test_deleted_version_leaves_the_queue(engine, shot, handler, john):
    version, _ = _sent(engine, shot["work"], handler)
    under = _elsewhere(engine, shot)
    other, _ = _sent(engine, under, handler)
    engine.delete_version(version.id)
    john.refresh()
    assert _ids(john.review_queue()) == [other.id]
    engine.delete(engine.index.lineage(under.id)[2])  # the task above it
    john.refresh()
    assert john.review_queue() == []
    engine.restore_version(version.id)
    john.refresh()
    assert _ids(john.review_queue()) == [version.id]


def test_queue_does_not_walk_versions(engine, shot, handler, john, monkeypatch):
    versions = [engine.new_work_version(shot["work"].id, handler) for _ in range(30)]
    engine.send_to_review(versions[12].id)
    john.refresh()

    def walked(*args, **kwargs):
        raise AssertionError("the queue listed versions")

    for name in ("work_versions", "publish_versions", "children"):
        monkeypatch.setattr(john.index, name, walked)
    assert _ids(john.review_queue()) == [versions[12].id]


def test_a_review_that_has_not_synced_yet_is_left_out(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    value = {"state": "in_review", "review": new_id(), "note": ""}
    engine.set_setting("review", "self_approve", True)
    engine.projects.annotate(engine.principal, version.id, "review", value, reserved=True)
    assert engine.review_queue() == [] and engine.reviews_of(version.id) == []


# The reviews of a version -----------------------------------------------------------------


def test_a_review_as_a_dict(engine, shot, handler, john, tmp_path):
    version, review = _sent(engine, shot["work"], handler, "blocking pass", reviewers=["john"])
    john.refresh()
    picture = tmp_path / "burnt.png"
    picture.write_bytes(b"a png")
    stroke = {"id": "s1", "tool": "pen", "colour": "#ff0000", "width": 0.01, "points": [[0, 1]]}
    note = john.add_review_note(
        review.id, "the hand", media=0, media_frame=2, strokes=[stroke], image=picture
    )
    engine.refresh()
    reply = engine.add_review_note(review.id, "which one?", reply_to=note.id)
    (found,) = engine.reviews_of(version.id)
    json.dumps(found)
    (entry,) = found["media"]
    (sent,) = review.body["media"]
    movie = engine.ctx.abs_path(sent["path"])
    assert entry == {**sent, "abs_path": str(movie), "exists": True}
    assert "abs_path" not in sent  # the record is left as it is
    (shown,) = found.pop("notes")
    del found["media"]
    assert found == {
        "id": review.id,
        "version_id": version.id,
        "by": "arda",
        "at": review.created_at,
        "note": "blocking pass",
        "media_from": "preview",
        "reviewers": ["john"],
        "state": "in_review",
        "decision": None,
    }
    (answer,) = shown.pop("replies")
    assert (answer["id"], answer["reply_to"], answer["replies"]) == (reply.id, note.id, [])
    assert shown == {
        "id": note.id,
        "review_id": review.id,
        "version_id": version.id,
        "by": "john",
        "at": note.created_at,
        "text": "the hand",
        "media": 0,
        "media_frame": 2,
        "media_frame_to": None,
        "frame": 1003,
        "strokes": [stroke],
        "image": str(engine.ctx.abs_path(note.body["image"]["path"])),
        "reply_to": None,
        "resolved": False,
        "resolved_by": None,
    }


def test_ticked_notes_say_what_answered_them(engine, shot, handler, john):
    version, review = _sent(engine, shot["work"], handler)
    john.refresh()
    notes = [john.add_review_note(review.id, text) for text in ("a", "b", "c", "d")]
    john.resolve_review_notes([notes[0].id], by=version.id)
    john.resolve_review_notes([notes[1].id, notes[2].id])
    john.resolve_review_notes([notes[2].id], reopen=True)
    john.delete_review_note(notes[3].id)
    (found,) = john.reviews_of(version.id)
    assert [(n["text"], n["resolved"], n["resolved_by"]) for n in found["notes"]] == [
        ("a", True, version.id),
        ("b", True, None),
        ("c", False, None),
    ]


def test_reviews_of_orders_by_supersedes_not_clock(engine, shot, handler, john, monkeypatch):
    version, first = _sent(engine, shot["work"], handler)
    john.decide_review(version.id, "retake", "too fast")
    engine.refresh()
    _clock(monkeypatch, "2000-01-01T00:00:00.000Z")  # the clock went back
    second = engine.send_to_review(version.id)
    monkeypatch.undo()
    assert second.created_at < first.created_at
    newest, oldest = engine.reviews_of(version.id)
    assert (newest["id"], oldest["id"]) == (second.id, first.id)
    assert (newest["state"], newest["decision"]) == ("in_review", None)
    assert oldest["state"] == "retake"  # sending again does not change it
    decision = oldest["decision"]
    assert decision.pop("at")
    assert decision == {"state": "retake", "by": "john", "note": "too fast"}


def test_a_review_shows_its_latest_state(engine, shot, handler, john):
    version, _ = _sent(engine, shot["work"], handler)
    john.decide_review(version.id, "retake", "x")
    john.decide_review(version.id, "approved")
    engine.refresh()
    second = engine.send_to_review(version.id)
    engine.withdraw_review(version.id)
    third = engine.send_to_review(version.id)
    found = engine.reviews_of(version.id)
    assert [r["state"] for r in found] == ["in_review", "withdrawn", "approved"]
    assert [r["id"] for r in found[:2]] == [third.id, second.id]
    assert found[1]["decision"] is None and found[2]["decision"]["state"] == "approved"


def test_reviews_sent_on_two_machines_at_once_are_all_listed(
    make_engine, engine, shot, handler, john, monkeypatch
):
    version = engine.new_work_version(shot["work"].id, handler)
    jane = make_engine(JANE)
    john.refresh()
    for eng in (john, jane):  # they stop catching up: a sync lag
        eng.ctx.index.refresh = lambda: None  # on the instance; taken off again below
    sent = [john.send_to_review(version.id), jane.send_to_review(version.id)]
    for eng in (john, jane):
        del eng.ctx.index.refresh
        eng.refresh()
    current = john.index.value(version.id, "review")["review"]
    for eng in (john, jane):
        found = eng.reviews_of(version.id)
        assert found[0]["id"] == current and {r["id"] for r in found} == {r.id for r in sent}
        assert [r["state"] for r in found] == ["in_review", "in_review"]


@pytest.mark.parametrize("last", ["sent again", "decided"])
def test_a_decision_changed_while_the_version_is_sent_again_stands(
    make_engine, engine, shot, handler, john, monkeypatch, last
):
    version, first = _sent(engine, shot["work"], handler)
    retake = john.decide_review(version.id, "retake", "too fast")
    jane = make_engine(JANE)
    engine.refresh()
    for eng in (engine, jane):  # they stop catching up: a sync lag
        eng.ctx.index.refresh = lambda: None  # on the instance; taken off again below
    if last == "sent again":
        approved = jane.decide_review(version.id, "approved")
        second = engine.send_to_review(version.id)
    else:
        second = engine.send_to_review(version.id)
        approved = jane.decide_review(version.id, "approved")
    assert retake.id in approved.body["supersedes"]
    for eng in (engine, jane):
        del eng.ctx.index.refresh
    for eng in (engine, jane, john):
        eng.refresh()
        assert len(eng.index.conflicts(version.id, "review")) == 2
        found = {r["id"]: r for r in eng.reviews_of(version.id)}
        assert set(found) == {first.id, second.id}
        assert found[first.id]["state"] == "approved"
        assert found[first.id]["decision"]["by"] == "jane"
        assert (found[second.id]["state"], found[second.id]["decision"]) == ("in_review", None)
        shown = second if last == "sent again" else first  # the later one wins the version
        row = eng.review_summary(version.id)
        assert (row["review_id"], row["state"]) == (shown.id, found[shown.id]["state"])


def test_notes_order_by_frame_then_author_sequence(engine, shot, handler, john, monkeypatch):
    version = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, version.id, movies=("camA", "camB"))
    review = engine.send_to_review(version.id)
    john.refresh()

    def note(eng, text, media=None, frame=None):
        eng.add_review_note(review.id, text, media=media, media_frame=frame)

    note(john, "B 0", 1, 0)
    note(john, "A 5 john 1", 0, 5)
    _clock(monkeypatch, "2000-01-01T00:00:00.000Z")
    note(john, "A 5 john 2", 0, 5)
    note(engine, "A 5 arda", 0, 5)
    monkeypatch.undo()
    monkeypatch.setattr(media, "probe", lambda path, ffmpeg=None, timeout=30: (10, 24.0))
    note(john, "A 0", 0, 0)
    note(john, "A", 0)
    note(john, "all")
    engine.refresh()
    john.refresh()
    for eng in (engine, john):
        (found,) = eng.reviews_of(version.id)
        assert [n["text"] for n in found["notes"]] == [
            "all",
            "A",
            "A 0",
            "A 5 arda",
            "A 5 john 1",
            "A 5 john 2",
            "B 0",
        ]


def test_missing_media_is_reported_not_raised(engine, shot, handler):
    version, review = _sent(engine, shot["work"], handler)
    engine.ctx.abs_path(review.body["media"][0]["path"]).unlink()
    (found,) = engine.reviews_of(version.id)
    assert found["media"][0]["exists"] is False


# Open notes and the summary ---------------------------------------------------------------


def test_open_notes_follow_the_work_across_versions_and_its_publish(engine, shot, handler, john):
    v1, first = _sent(engine, shot["work"], handler)
    v2, second = _sent(engine, shot["work"], handler)
    published = engine.publish(v1.id, _extract({"main": ("a.abc", b"x")}), "main")
    of_publish = engine.send_to_review(published.id)
    elsewhere, other = _sent(engine, _elsewhere(engine, shot), handler)
    john.refresh()
    late = john.add_review_note(second.id, "late")
    whole = john.add_review_note(first.id, "early")
    ticked = john.add_review_note(first.id, "ticked")
    gone = john.add_review_note(first.id, "gone")
    john.add_review_note(first.id, "a reply", reply_to=whole.id)
    on_publish = john.add_review_note(of_publish.id, "published")
    john.add_review_note(other.id, "another work")
    john.resolve_review_notes([ticked.id])
    john.delete_review_note(gone.id)
    engine.refresh()
    found = engine.open_review_notes(shot["work"].id)
    assert [(n["id"], n["version_id"], n["version_number"], n["version_kind"]) for n in found] == [
        (whole.id, v1.id, 1, "work_version"),
        (on_publish.id, published.id, 1, "publish_version"),
        (late.id, v2.id, 2, "work_version"),
    ]
    assert [r["text"] for r in found[0]["replies"]] == ["a reply"]
    json.dumps(found)
    engine.delete_version(v2.id)
    assert [n["id"] for n in engine.open_review_notes(shot["work"].id)] == [
        whole.id,
        on_publish.id,
    ]


def test_summary_counts(engine, shot, handler, john):
    version, review = _sent(engine, shot["work"], handler)
    john.refresh()
    notes = [john.add_review_note(review.id, text) for text in ("a", "b", "c", "gone")]
    john.add_review_note(review.id, "a reply", reply_to=notes[0].id)
    john.delete_review_note(notes[3].id)
    john.decide_review(version.id, "retake")
    john.resolve_review_notes([notes[1].id])
    engine.refresh()
    assert engine.review_summary(version.id) == {
        "state": "retake",
        "review_id": review.id,
        "open_notes": 2,
        "notes": 3,
    }
    again = engine.send_to_review(version.id)  # what is still open on it still counts
    john.refresh()
    john.add_review_note(again.id, "d")
    engine.refresh()
    assert engine.review_summary(version.id) == {
        "state": "in_review",
        "review_id": again.id,
        "open_notes": 3,
        "notes": 4,
    }


def test_a_version_never_sent_has_no_summary(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    assert engine.review_summary(version.id) is None and engine.reviews_of(version.id) == []


def test_a_review_whose_state_was_never_written_is_still_listed(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    review = engine.ctx.write(Record.new("review", version.id, ADAM.id, {"note": ""}))
    (found,) = engine.reviews_of(version.id)
    assert (found["id"], found["state"], found["media"]) == (review.id, None, [])
