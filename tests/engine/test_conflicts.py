"""Seeing and settling conflicts: concurrent edits latest change wins broke a tie on.

Every test runs on both index implementations (the ``index_kind`` fixture).
"""

from __future__ import annotations

import pytest

from tests.grant_helper import grant
from tik_manager5.engine import NotConflicted, Principal
from tik_manager5.engine.conflicts import describe, value_text
from tik_manager5.engine.publishing import live_pointer, promoted_pointer

from .conftest import ADAM, FakeSceneHandler


def _offline(monkeypatch, *engines):
    """The engines stop catching up: their writes cannot see each other's (a sync lag)."""
    for eng in engines:
        monkeypatch.setattr(eng.ctx.index, "refresh", lambda: None)


def _concurrently(monkeypatch, write_arda, write_adam, arda, adam):
    _offline(monkeypatch, arda, adam)
    a = write_arda(arda)
    b = write_adam(adam)
    monkeypatch.undo()
    for eng in (arda, adam):
        eng.refresh()
    return a, b


def test_no_conflicts_when_edits_saw_each_other(make_engine, shot):
    arda = make_engine()
    adam = make_engine(ADAM)
    arda.rename(shot["shot"].id, "Hero")
    adam.rename(shot["shot"].id, "Villain")
    assert arda.conflicts() == []
    assert adam.conflicts(shot["project"].id, subtree=True) == []


def test_concurrent_renames_are_listed_with_every_value_and_writer(make_engine, shot, monkeypatch):
    arda = make_engine()
    adam = make_engine(ADAM)
    sh = shot["shot"].id
    a, b = _concurrently(
        monkeypatch, lambda e: e.rename(sh, "Hero"), lambda e: e.rename(sh, "Villain"), arda, adam
    )
    winner, loser = sorted([a, b], key=lambda r: r.id, reverse=True)
    for eng in (arda, adam):
        (conflict,) = eng.conflicts(sh)
        assert (conflict.target_id, conflict.kind, conflict.field) == (sh, "subproject", "label")
        assert conflict.label == winner.body["value"]
        assert conflict.path == ("Demo", "SEQ01", winner.body["value"])
        assert [v.annotation_id for v in conflict.values] == [winner.id, loser.id]
        assert [v.shown for v in conflict.values] == [True, False]
        assert {v.by: v.value for v in conflict.values} == {"arda": "Hero", "adam": "Villain"}
        shown = winner.body["value"]
        assert conflict.text == (
            f"Renamed to “Villain” by adam and to “Hero” by arda at the same time; "
            f"showing “{shown}”."
        )
        # Under the project and the sequence (subtree) but not under the task below it.
        assert eng.conflicts(shot["project"].id, subtree=True) == [conflict]
        assert eng.conflicts(shot["seq"].id) == []
        assert eng.conflicts(shot["task"].id, subtree=True) == []
        assert eng.conflicts() == [conflict]
    d = conflict.to_dict()
    assert d["shown_id"] == winner.id and d["key"] is None and d["text"] == conflict.text


def test_resolving_writes_one_annotation_that_supersedes_both(make_engine, shot, monkeypatch):
    arda = make_engine()
    adam = make_engine(ADAM)
    sh = shot["shot"].id
    a, b = _concurrently(
        monkeypatch, lambda e: e.rename(sh, "Hero"), lambda e: e.rename(sh, "Villain"), arda, adam
    )
    loser = min([a, b], key=lambda r: r.id)  # the value not shown
    settled = adam.resolve_conflict(sh, "label", loser.id)
    assert settled.kind == "annotation" and settled.created_by == "adam"
    assert settled.body["value"] == loser.body["value"]
    assert settled.body["supersedes"] == sorted([a.id, b.id])
    arda.refresh()
    assert arda.label(sh) == loser.body["value"]
    assert arda.conflicts() == [] and adam.conflicts() == []
    # Settled already: choosing again is refused.
    with pytest.raises(NotConflicted, match="settled"):
        arda.resolve_conflict(sh, "label", a.id)


@pytest.mark.parametrize(
    ("field", "mine", "theirs", "text"),
    [
        (
            "status",
            "wip",
            "approved",
            "Status set to “wip” by adam and to “approved” by arda at the same time",
        ),
        ("deleted", True, False, "Deleted by adam and restored by arda at the same time"),
        (
            "subproject_type",
            "asset",
            "shot",
            "Type set to “asset” by adam and to “shot” by arda at the same time",
        ),
        ("note", "one", "two", "Notes changed to “one” by adam and to “two” by arda"),
        ("tag", ["a"], ["b", "c"], "Tags set to a by adam and to b, c by arda"),
        ("metadata.fps", 24, 25, "fps set to 24 by adam and to 25 by arda at the same time"),
        ("metadata.fps", 24, None, "fps set to 24 by adam and fps unset by arda"),
    ],
)
def test_every_annotated_field_reports_its_conflict(
    make_engine, shot, monkeypatch, field, mine, theirs, text
):
    arda = make_engine()
    adam = make_engine(ADAM)
    sh = shot["shot"].id
    if theirs is None:  # unsetting needs a value to unset
        arda.annotate(sh, field, 30)
        adam.refresh()
    _concurrently(
        monkeypatch,
        lambda e: e.annotate(sh, field, theirs),
        lambda e: e.annotate(sh, field, mine),
        arda,
        adam,
    )
    for eng in (arda, adam):
        (conflict,) = eng.conflicts(shot["project"].id, subtree=True)
        assert conflict.field == field
        assert sorted(map(repr, (v.value for v in conflict.values))) == sorted(
            map(repr, (mine, theirs))
        )
        assert conflict.text.startswith(text), conflict.text
        assert conflict.shown.value == eng.index.value(sh, field)
    # Settle on adam's value: one value again, by both indexes.
    choice = next(v for v in conflict.values if v.by == "adam")
    arda.resolve_conflict(sh, field, choice.annotation_id)
    adam.refresh()
    assert adam.conflicts() == []
    assert adam.index.value(sh, field) == mine


def test_one_person_on_two_machines_is_named_with_the_machine(make_engine, shot, monkeypatch):
    ws1 = make_engine()
    ws2 = make_engine(actor="arda@ws2")
    sh = shot["shot"].id
    _concurrently(monkeypatch, lambda e: e.rename(sh, "A"), lambda e: e.rename(sh, "B"), ws1, ws2)
    (conflict,) = ws1.conflicts(sh)
    assert "by arda (ws)" in describe(conflict) and "by arda (ws2)" in describe(conflict)


def test_conflicts_of_an_unknown_record_raise(make_engine, shot):
    from tik_manager5.core.errors import RecordNotFound

    with pytest.raises(RecordNotFound):
        make_engine().conflicts("01a0db4d-0000-7000-8000-000000000001")


def test_a_conflicted_record_from_a_newer_tm5_is_skipped_not_fatal(
    make_engine, backend, shot, monkeypatch
):
    from tik_manager5.core.errors import SchemaTooNew

    arda = make_engine()
    adam = make_engine(ADAM)
    sh = shot["shot"].id
    _concurrently(
        monkeypatch, lambda e: e.rename(sh, "Hero"), lambda e: e.rename(sh, "Villain"), arda, adam
    )
    backend.records[sh]["kind"] = "frobnicator"  # a kind only a newer TM5 knows
    fresh = make_engine()
    assert fresh.ctx.index.find(sh) is None
    with pytest.raises(SchemaTooNew):
        fresh.ctx.index.get(sh)  # writers still refuse it
    assert fresh.conflicts() == []
    assert fresh.conflicts(shot["project"].id, subtree=True) == []


def _publish_versions(engine, shot, count):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())

    def extract(n):
        def run(directory):
            path = directory / "a.abc"
            path.write_bytes(str(n).encode())
            return [("m", path)]

        return run

    return [engine.publish(wv.id, extract(n), "m") for n in range(1, count + 1)]


@pytest.mark.parametrize(
    ("field", "command", "branch", "pointer"),
    [
        ("live_set", "set_live_publish_version", "live", live_pointer),
        ("promoted", "promote_publish_version", "promoted", promoted_pointer),
    ],
)
def test_resolving_set_live_or_promote_moves_the_pointer_too(
    make_engine, shot, monkeypatch, field, command, branch, pointer
):
    arda = make_engine()
    adam = make_engine(ADAM)
    p1, p2, _p3 = _publish_versions(arda, shot, 3)
    publish = p1.parent_id
    adam.refresh()
    _concurrently(
        monkeypatch,
        lambda e: getattr(e, command)(p1.id),
        lambda e: getattr(e, command)(p2.id),
        arda,
        adam,
    )
    (conflict,) = arda.conflicts(publish)
    assert conflict.field == field
    # Keep the value the pointer does not name now (adam moved it last).
    assert arda.store.read_pointer(pointer(publish)).value == p2.id
    kept = next(v for v in conflict.values if v.value["publish_version_id"] == p1.id)
    settled = arda.resolve_conflict(publish, field, kept.annotation_id)
    assert settled.body["value"]["publish_version_id"] == p1.id
    assert arda.conflicts() == []
    assert arda.store.read_pointer(pointer(publish)).value == p1.id
    assert arda.publishing.expected_pointers(publish)[branch] == p1.id


def test_resolving_a_field_its_own_command_writes(make_engine, shot, monkeypatch):
    arda = make_engine()
    adam = make_engine(ADAM)
    wv = arda.new_work_version(shot["work"].id, FakeSceneHandler())
    adam.refresh()

    def save_over(digit):
        # As a save over the work version records its new scene hash.
        def write(engine):
            return engine.projects.annotate(
                engine.principal, wv.id, "scene_sha256", digit * 64, reserved=True
            )

        return write

    a, b = _concurrently(monkeypatch, save_over("a"), save_over("b"), arda, adam)
    (conflict,) = arda.conflicts(wv.id)
    assert conflict.field == "scene_sha256"
    loser = min([a, b], key=lambda r: r.id)
    settled = arda.resolve_conflict(wv.id, "scene_sha256", loser.id)
    assert settled.body["value"] == loser.body["value"]
    assert arda.conflicts() == []


def test_the_author_resolves_their_own_thumbnail_without_review(make_engine, shot, monkeypatch):
    from tik_manager5.engine import GrantPolicy
    from tik_manager5.engine.auth import actor_for

    admin = make_engine()
    project = shot["project"]
    grant(admin, project.id, ADAM.id, project.id, ["write_work_versions"])
    desk = make_engine(ADAM, policy=GrantPolicy(admin.store))
    laptop = make_engine(ADAM, actor=actor_for(ADAM, "laptop"), policy=GrantPolicy(admin.store))
    mine = desk.new_work_version(shot["work"].id, FakeSceneHandler())
    laptop.refresh()

    def replace(name):
        def run(engine):
            path = engine.project_root / "incoming" / f"{name}.png"
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(name.encode())
            return engine.replace_thumbnail(mine.id, path, "file")

        return run

    a, _b = _concurrently(monkeypatch, replace("desk"), replace("laptop"), desk, laptop)
    (conflict,) = desk.conflicts(mine.id)
    assert conflict.field == "thumbnail"
    settled = desk.resolve_conflict(mine.id, "thumbnail", a.id)  # thumbnail_own, not review
    assert settled.body["value"] == a.body["value"]
    assert desk.conflicts() == []


def _in_review(arda, shot):
    version = arda.new_work_version(shot["work"].id, FakeSceneHandler())
    return version, arda.send_to_review(version.id)


def test_two_decisions_at_once_read_as_words(make_engine, shot, monkeypatch):
    arda = make_engine()
    version, _ = _in_review(arda, shot)
    john = make_engine(Principal("john", "John Smith", "user"))
    jane = make_engine(Principal("jane", "Jane Doe", "user"))
    _concurrently(
        monkeypatch,
        lambda e: e.decide_review(version.id, "approved"),
        lambda e: e.decide_review(version.id, "retake", "too\nfast"),
        john,
        jane,
    )
    (conflict,) = john.conflicts(version.id)
    assert conflict.field == "review"
    assert {v.by: v.text for v in conflict.values} == {
        "john": "Approved",
        "jane": "Retake: too fast",
    }
    assert conflict.text == (
        "Review set to Retake: too fast by jane and to Approved by john at the same time; "
        f"showing {conflict.shown.text}."
    )


def test_the_states_of_a_review_read_as_words():
    assert value_text("review", {"state": "in_review", "review": "r"}) == "In review"
    assert value_text("review", {"state": "withdrawn", "review": "r"}) == "Withdrawn"
    assert value_text("review", {"state": "retake", "review": "r", "note": ""}) == "Retake"
    assert value_text("review", {"state": "retake", "note": "x" * 500}).endswith("\u2026")
    assert value_text("review", None) == "nothing"


def test_ticks_that_agree_are_no_conflict(make_engine, shot, monkeypatch):
    arda = make_engine()
    version, review = _in_review(arda, shot)
    john = make_engine(Principal("john", "John Smith", "user"))
    jane = make_engine(Principal("jane", "Jane Doe", "user"))
    note = john.add_review_note(review.id, "Lower the arm")
    jane.refresh()
    _concurrently(
        monkeypatch,
        lambda e: e.resolve_review_notes([note.id], version.id),
        lambda e: e.resolve_review_notes([note.id]),
        john,
        jane,
    )
    assert len(john.index.conflicts(note.id, "resolved")) == 2
    assert john.conflicts() == [] and john.conflicts(note.id) == []


def test_a_tick_against_a_reopening_reads_as_words(make_engine, shot, monkeypatch):
    arda = make_engine()
    _version, review = _in_review(arda, shot)
    john = make_engine(Principal("john", "John Smith", "user"))
    jane = make_engine(Principal("jane", "Jane Doe", "user"))
    note = john.add_review_note(review.id, "Lower the arm")
    john.resolve_review_notes([note.id])
    jane.refresh()
    _concurrently(
        monkeypatch,
        lambda e: e.annotate(note.id, "resolved", {"by": None}),
        lambda e: e.resolve_review_notes([note.id], reopen=True),
        john,
        jane,
    )
    (conflict,) = john.conflicts(note.id)
    assert {v.by: v.text for v in conflict.values} == {"john": "answered", "jane": "open"}
    assert conflict.text == (
        "Note marked open by jane and answered by john at the same time; "
        f"showing {conflict.shown.text}."
    )
