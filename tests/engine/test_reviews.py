"""Artist review (TM5-200): the record kinds, the annotation fields, who may write them and
the project settings."""

from __future__ import annotations

import pytest

from tests.grant_helper import grant
from tik_manager5.core.annotations import RESERVED_ANNOTATION_FIELDS, is_annotation_field
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine import GrantPolicy
from tik_manager5.engine.auth import capability_for
from tik_manager5.engine.errors import WrongKind

from .conftest import ADAM


def _note(engine, version, author):
    """A review of ``version`` with one note by ``author``, written straight to the store."""
    review = engine.ctx.write(Record.new("review", version.id, "arda", {"note": ""}))
    return engine.ctx.write(Record.new("review_note", review.id, author, {"text": "x"}))


def _artist(make_engine, engine, project):
    """Adam on a granted project: he saves work versions and does not review."""
    engine.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(engine, project.id, ADAM.id, project.id, ["write_work_versions"])
    return make_engine(ADAM, policy=GrantPolicy(engine.store))


def _reviewer(make_engine, engine, project):
    """Adam with ``review`` and no ``write_work_versions``."""
    engine.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(engine, project.id, ADAM.id, project.id, ["read_meta", "review"])
    return make_engine(ADAM, policy=GrantPolicy(engine.store))


def test_new_kinds_round_trip():
    for kind in ("review", "review_note"):
        record = Record.new(kind, new_id(), "arda", {"text": "x"})
        assert Record.from_dict(record.to_dict()).kind == kind


def test_review_is_reserved_and_resolved_is_a_field():
    assert "review" in RESERVED_ANNOTATION_FIELDS
    assert "resolved" not in RESERVED_ANNOTATION_FIELDS
    assert is_annotation_field("resolved") and is_annotation_field("review")


def test_review_cannot_be_written_as_a_plain_annotation(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    with pytest.raises(ValueError, match="written by its own commands"):
        engine.annotate(version.id, "review", {"state": "approved"})


def test_review_settings_default_off(engine, shot):
    assert engine.ctx.shared_setting("review", "self_approve") is False
    assert engine.ctx.shared_setting("review", "approve_promotes") is False
    engine.set_setting("review", "self_approve", True)
    assert engine.ctx.shared_setting("review", "self_approve") is True
    assert engine.ctx.shared_setting("review", "approve_promotes") is False


@pytest.mark.parametrize(
    ("action", "capability"),
    [
        ("review_own", "write_work_versions"),
        ("create_review", "review"),
        ("create_review_note", "review"),
        ("review_note_own", "write_work_versions"),
        ("annotate.review", "review"),
        ("annotate.resolved", "review"),
        ("resolved_own", "write_work_versions"),
        ("review_note_delete_own", "write_work_versions"),
        ("review_note_delete_reviewer", "review"),
    ],
)
def test_what_each_review_action_needs(action, capability):
    assert capability_for(action) == capability


def test_an_artist_resolves_and_reopens_notes_on_their_own_version_only(
    make_engine, engine, shot, handler
):
    adam = _artist(make_engine, engine, shot["project"])
    his = adam.new_work_version(shot["work"].id, handler)
    engine.refresh()
    hers = engine.new_work_version(shot["work"].id, handler)
    on_his, on_hers = _note(engine, his, "arda"), _note(engine, hers, "arda")
    adam.refresh()
    adam.annotate(on_his.id, "resolved", {"by": his.id})
    assert adam.index.value(on_his.id, "resolved") == {"by": his.id}
    adam.annotate(on_his.id, "resolved", False)
    assert adam.index.value(on_his.id, "resolved") is False
    with pytest.raises(PermissionDenied, match="review"):
        adam.annotate(on_hers.id, "resolved", {"by": None})
    engine.refresh()
    engine.annotate(on_his.id, "resolved", {"by": None})  # a reviewer ticks anyone's


def test_people_delete_the_notes_they_wrote_not_other_peoples(make_engine, engine, shot, handler):
    adam = _artist(make_engine, engine, shot["project"])
    version = engine.new_work_version(shot["work"].id, handler)
    his, hers = _note(engine, version, ADAM.id), _note(engine, version, "arda")
    adam.refresh()
    adam.annotate(his.id, "deleted", True)
    assert adam.index.is_deleted(his.id)
    with pytest.raises(PermissionDenied, match="create_structure"):
        adam.annotate(hers.id, "deleted", True)


def test_a_reviewer_who_saves_no_versions_deletes_their_own_note_only(
    make_engine, engine, shot, handler
):
    adam = _reviewer(make_engine, engine, shot["project"])
    version = engine.new_work_version(shot["work"].id, handler)
    his, hers = _note(engine, version, ADAM.id), _note(engine, version, "arda")
    adam.refresh()
    adam.annotate(his.id, "deleted", True)
    assert adam.index.is_deleted(his.id)
    with pytest.raises(PermissionDenied, match="create_structure"):
        adam.annotate(hers.id, "deleted", True)


def test_a_reviewer_who_no_longer_saves_versions_ticks_notes_on_their_own_version(
    make_engine, engine, shot, handler
):
    his = make_engine(ADAM).new_work_version(shot["work"].id, handler)
    adam = _reviewer(make_engine, engine, shot["project"])
    engine.refresh()
    note = _note(engine, his, "arda")
    adam.refresh()
    adam.annotate(note.id, "resolved", {"by": None})
    assert adam.index.value(note.id, "resolved") == {"by": None}
    adam.annotate(note.id, "resolved", False)
    assert adam.index.value(note.id, "resolved") is False


def test_someone_with_neither_capability_cannot_delete_or_tick_their_own(
    make_engine, engine, shot, handler
):
    his = make_engine(ADAM).new_work_version(shot["work"].id, handler)
    engine.create_principal(shot["project"].id, ADAM.id, "user", "adam@studio.test")
    grant(engine, shot["project"].id, ADAM.id, shot["project"].id, ["read_meta"])
    adam = make_engine(ADAM, policy=GrantPolicy(engine.store))
    engine.refresh()
    note = _note(engine, his, ADAM.id)
    adam.refresh()
    for field, value in (("deleted", True), ("resolved", {"by": None})):
        with pytest.raises(PermissionDenied, match="write_work_versions"):
            adam.annotate(note.id, field, value)


def test_resolved_is_only_for_notes_and_names_a_version(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    note = _note(engine, version, "arda")
    with pytest.raises(WrongKind, match="only a review note is resolved"):
        engine.annotate(version.id, "resolved", {"by": None})
    for bad in (True, None, "yes", {}, {"by": "v2"}):
        with pytest.raises(ValueError, match="resolved must be"):
            engine.annotate(note.id, "resolved", bad)


def test_review_is_only_for_versions_and_has_a_known_state(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    review = _note(engine, version, "arda").parent_id
    value = {"state": "retake", "review": review, "note": ""}

    def write(target_id, new):
        return engine.projects.annotate(engine.principal, target_id, "review", new, reserved=True)

    write(version.id, value)
    assert engine.index.value(version.id, "review") == value
    with pytest.raises(WrongKind, match="only a version is reviewed"):
        write(shot["work"].id, value)
    with pytest.raises(ValueError, match="review must be"):
        write(version.id, {**value, "state": "maybe"})
