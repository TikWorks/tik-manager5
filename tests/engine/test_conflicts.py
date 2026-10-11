"""Seeing and settling conflicts: concurrent edits latest change wins broke a tie on.

Every test runs on both index implementations (the ``index_kind`` fixture).
"""

from __future__ import annotations

import pytest

from tik_manager5.engine import NotConflicted
from tik_manager5.engine.conflicts import describe

from .conftest import ANIL


def _offline(monkeypatch, *engines):
    """The engines stop catching up: their writes cannot see each other's (a sync lag)."""
    for eng in engines:
        monkeypatch.setattr(eng.ctx.index, "refresh", lambda: None)


def _concurrently(monkeypatch, write_arda, write_anil, arda, anil):
    _offline(monkeypatch, arda, anil)
    a = write_arda(arda)
    b = write_anil(anil)
    monkeypatch.undo()
    for eng in (arda, anil):
        eng.refresh()
    return a, b


def test_no_conflicts_when_edits_saw_each_other(make_engine, shot):
    arda = make_engine()
    anil = make_engine(ANIL)
    arda.rename(shot["shot"].id, "Hero")
    anil.rename(shot["shot"].id, "Villain")
    assert arda.conflicts() == []
    assert anil.conflicts(shot["project"].id, subtree=True) == []


def test_concurrent_renames_are_listed_with_every_value_and_writer(make_engine, shot, monkeypatch):
    arda = make_engine()
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    a, b = _concurrently(
        monkeypatch, lambda e: e.rename(sh, "Hero"), lambda e: e.rename(sh, "Villain"), arda, anil
    )
    winner, loser = sorted([a, b], key=lambda r: r.id, reverse=True)
    for eng in (arda, anil):
        (conflict,) = eng.conflicts(sh)
        assert (conflict.target_id, conflict.kind, conflict.field) == (sh, "subproject", "label")
        assert conflict.label == winner.body["value"]
        assert conflict.path == ("Demo", "SEQ01", winner.body["value"])
        assert [v.annotation_id for v in conflict.values] == [winner.id, loser.id]
        assert [v.shown for v in conflict.values] == [True, False]
        assert {v.by: v.value for v in conflict.values} == {"arda": "Hero", "anil": "Villain"}
        shown = winner.body["value"]
        assert conflict.text == (
            f"Renamed to “Villain” by anil and to “Hero” by arda at the same time; "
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
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    a, b = _concurrently(
        monkeypatch, lambda e: e.rename(sh, "Hero"), lambda e: e.rename(sh, "Villain"), arda, anil
    )
    loser = min([a, b], key=lambda r: r.id)  # the value not shown
    settled = anil.resolve_conflict(sh, "label", loser.id)
    assert settled.kind == "annotation" and settled.created_by == "anil"
    assert settled.body["value"] == loser.body["value"]
    assert settled.body["supersedes"] == sorted([a.id, b.id])
    arda.refresh()
    assert arda.label(sh) == loser.body["value"]
    assert arda.conflicts() == [] and anil.conflicts() == []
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
            "Status set to “wip” by anil and to “approved” by arda at the same time",
        ),
        ("deleted", True, False, "Deleted by anil and restored by arda at the same time"),
        (
            "subproject_type",
            "asset",
            "shot",
            "Type set to “asset” by anil and to “shot” by arda at the same time",
        ),
        ("note", "one", "two", "Notes changed to “one” by anil and to “two” by arda"),
        ("tag", ["a"], ["b", "c"], "Tags set to a by anil and to b, c by arda"),
        ("metadata.fps", 24, 25, "fps set to 24 by anil and to 25 by arda at the same time"),
        ("metadata.fps", 24, None, "fps set to 24 by anil and fps unset by arda"),
    ],
)
def test_every_annotated_field_reports_its_conflict(
    make_engine, shot, monkeypatch, field, mine, theirs, text
):
    arda = make_engine()
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    if theirs is None:  # unsetting needs a value to unset
        arda.annotate(sh, field, 30)
        anil.refresh()
    _concurrently(
        monkeypatch,
        lambda e: e.annotate(sh, field, theirs),
        lambda e: e.annotate(sh, field, mine),
        arda,
        anil,
    )
    for eng in (arda, anil):
        (conflict,) = eng.conflicts(shot["project"].id, subtree=True)
        assert conflict.field == field
        assert sorted(map(repr, (v.value for v in conflict.values))) == sorted(
            map(repr, (mine, theirs))
        )
        assert conflict.text.startswith(text), conflict.text
        assert conflict.shown.value == eng.index.value(sh, field)
    # Settle on anil's value: one value again, by both indexes.
    choice = next(v for v in conflict.values if v.by == "anil")
    arda.resolve_conflict(sh, field, choice.annotation_id)
    anil.refresh()
    assert anil.conflicts() == []
    assert anil.index.value(sh, field) == mine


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
