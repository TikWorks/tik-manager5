"""Artist review (TM5-200): the record kinds, the annotation fields, who may write them and
the project settings."""

from __future__ import annotations

import hashlib

import pytest

from tests.grant_helper import grant
from tik_manager5 import media
from tik_manager5.core.annotations import RESERVED_ANNOTATION_FIELDS, is_annotation_field
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine import GrantPolicy, Principal, reviews
from tik_manager5.engine.auth import capability_for
from tik_manager5.engine.errors import ReadOnlyProject, WrongKind
from tik_manager5.engine.publishing import promoted_pointer
from tik_manager5.engine.reviews import (
    frame_label,
    is_promoted,
    promotion_after,
    reviews_folder,
)
from tik_manager5.engine.tasks import task_status

from .conftest import ADAM
from .test_publishing import _extract


def _note(engine, version, author):
    """A review of ``version`` with one note by ``author``, written straight to the store."""
    review = engine.ctx.write(Record.new("review", version.id, "arda", {"note": ""}))
    return engine.ctx.write(Record.new("review_note", review.id, author, {"text": "x"}))


def _artist(make_engine, engine, project, scope=None):
    """Adam on a granted project: he saves work versions (under ``scope``, else anywhere)
    and does not review."""
    engine.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(engine, project.id, ADAM.id, (scope or project).id, ["write_work_versions"])
    return make_engine(ADAM, policy=GrantPolicy(engine.store))


def _elsewhere(engine, shot):
    """A work of another task of the same shot."""
    task = engine.create_task(shot["shot"].id, "light", ["Animation"])
    (category,) = engine.children(task.id, "category")
    return engine.create_work(category.id, "main", "maya")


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


def test_an_artist_resolves_and_reopens_notes_where_they_save_versions_only(
    make_engine, engine, shot, handler
):
    adam = _artist(make_engine, engine, shot["project"], shot["work"])
    his = adam.new_work_version(shot["work"].id, handler)
    engine.refresh()
    hers = engine.new_work_version(shot["work"].id, handler)
    other = engine.new_work_version(_elsewhere(engine, shot).id, handler)
    on_his, on_hers, on_other = (_note(engine, v, "arda") for v in (his, hers, other))
    adam.refresh()
    for note in (on_his, on_hers):  # whoever made the version
        adam.annotate(note.id, "resolved", {"by": his.id})
        assert adam.index.value(note.id, "resolved") == {"by": his.id}
        adam.annotate(note.id, "resolved", False)
        assert adam.index.value(note.id, "resolved") is False
    with pytest.raises(PermissionDenied, match="write_work_versions"):
        adam.annotate(on_other.id, "resolved", {"by": None})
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


# Sending and withdrawing ------------------------------------------------------------------


@pytest.fixture
def probed(monkeypatch):
    """Every movie has 10 frames at 24 fps."""
    monkeypatch.setattr(media, "probe", lambda path, ffmpeg=None, timeout=30: (10, 24.0))


def _state(engine, version_id):
    from tik_manager5.engine.reviews import review_state

    return review_state(engine.index, version_id)


def _preview(
    engine, version_id, movies=("main",), start=1001, end=1010, images=0, cameras=("cam",)
):
    """One preview run: a movie per name, and ``images`` frames of each of ``cameras``."""
    folder = engine.new_preview_folder(version_id)
    elements = []
    for name in movies:
        (folder / f"{name}.mp4").write_bytes(name.encode())
        elements.append(("review", folder / f"{name}.mp4"))
    if images:
        (folder / "images").mkdir()
        for camera in cameras:
            for frame in range(1001, 1001 + images):
                (folder / "images" / f"{camera}.{frame}.jpg").write_bytes(b"jpg")
        elements.append(("preview", folder / "images"))
    settings = {"start_frame": start, "end_frame": end}
    return engine.record_preview(version_id, folder, elements, settings=settings)


def _reviews(engine):
    return engine.index.records("review")


def test_send_writes_one_review_and_the_state(engine, shot, handler, probed):
    first = engine.new_work_version(shot["work"].id, handler)
    n1, n2 = (_note(engine, first, "arda").id for _ in range(2))
    earlier = {r.id for r in _reviews(engine)}
    v = engine.new_work_version(shot["work"].id, handler)
    preview = _preview(engine, v.id)
    review = engine.send_to_review(v.id, "blocking pass", answered=[n1, n2, n1])
    assert {r.id for r in _reviews(engine)} == earlier | {review.id}
    assert review.kind == "review" and review.parent_id == v.id
    assert review.body["media_from"] == "preview" and review.body["note"] == "blocking pass"
    assert review.body["preview"] == preview.id
    assert review.body["reviewers"] == [] and review.body["open_notes"] == [n1, n2]
    (m,) = review.body["media"]
    assert (m["first_frame"], m["last_frame"], m["frames"], m["fps"]) == (1001, 1010, 10, 24.0)
    recorded = preview.body["value"]["files"][0]
    assert {k: m[k] for k in ("path", "role", "sha256", "size")} == recorded
    assert engine.index.value(v.id, "review") == {
        "state": "in_review",
        "review": review.id,
        "note": "blocking pass",
    }
    assert _state(engine, v.id) == "in_review"
    before = engine.index.count()
    assert engine.send_to_review(v.id).id == review.id  # not sent twice
    assert engine.index.count() == before


def test_a_version_never_sent_has_no_state(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    assert _state(engine, v.id) is None


def test_one_media_entry_per_camera(engine, shot, handler, probed):
    v = engine.new_work_version(shot["work"].id, handler)
    # The images the movies were made from are not a third thing to watch.
    cameras = ("camA", "camB")
    _preview(engine, v.id, movies=cameras, images=3, cameras=cameras)
    entries = engine.send_to_review(v.id).body["media"]
    assert [m["path"].rsplit("/", 1)[-1] for m in entries] == ["camA.mp4", "camB.mp4"]


def test_a_camera_whose_movie_was_not_made_sends_its_sequence(engine, shot, handler, probed):
    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id, movies=("camA",), images=3, end=1003, cameras=("camA", "camB"))
    movie, sequence = engine.send_to_review(v.id).body["media"]
    assert movie["path"].endswith("/camA.mp4") and movie["fps"] == 24.0
    assert sequence["path"].endswith("/images/camB.1001.jpg")
    assert (sequence["first_frame"], sequence["last_frame"]) == (1001, 1003)
    assert (sequence["frames"], sequence["fps"]) == (3, None)


def test_the_movie_of_a_single_camera_is_not_named_after_it(engine, shot, handler, probed):
    """The DCCs call a one-camera run's movie ``<work>_review``, its images by camera."""
    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id, movies=("anim_review",), images=3, cameras=("persp",))
    (m,) = engine.send_to_review(v.id).body["media"]
    assert m["path"].endswith("/anim_review.mp4")


def test_a_preview_without_a_movie_sends_its_sequence(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id, movies=(), images=3, end=1003)
    (m,) = engine.send_to_review(v.id).body["media"]
    assert m["path"].endswith("/images/cam.1001.jpg") and m["role"] == "preview"
    assert (m["first_frame"], m["last_frame"], m["frames"], m["fps"]) == (1001, 1003, 3, None)


def test_frames_without_a_range_count_from_one(engine, shot, handler, probed):
    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id, start=None, end=None)
    (m,) = engine.send_to_review(v.id).body["media"]
    assert (m["first_frame"], m["last_frame"]) == (1, 10)


def test_the_chosen_preview_is_sent_else_the_newest(engine, shot, handler, probed):
    v = engine.new_work_version(shot["work"].id, handler)
    first, second = _preview(engine, v.id), _preview(engine, v.id)
    with pytest.raises(WrongKind, match="not a preview of this version"):
        engine.send_to_review(v.id, preview=v.id)
    assert _reviews(engine) == []
    assert engine.send_to_review(v.id, preview=first.id).body["preview"] == first.id
    engine.withdraw_review(v.id)
    assert engine.send_to_review(v.id).body["preview"] == second.id


def test_send_without_a_preview_sends_the_thumbnail(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    review = engine.send_to_review(v.id)
    assert review.body["media_from"] == "thumbnail" and review.body["preview"] is None
    (m,) = review.body["media"]
    assert m["path"] == v.body["thumbnail"] and m["role"] == "thumbnail"
    assert m["size"] == 3 and len(m["sha256"]) == 64
    assert m["frames"] is None and m["fps"] is None


def test_send_with_nothing_to_watch_still_works(engine, shot, handler):
    handler.thumbnail_ok = False
    v = engine.new_work_version(shot["work"].id, handler)
    review = engine.send_to_review(v.id)
    assert review.body["media_from"] == "thumbnail" and review.body["media"] == []


@pytest.mark.parametrize(
    ("name", "found"),
    [("probe", (None, None)), ("find_ffmpeg", None)],
    ids=["ffmpeg fails", "no ffmpeg"],
)
def test_send_without_ffmpeg_makes_stills(engine, shot, handler, monkeypatch, name, found):
    monkeypatch.setattr(media, name, lambda *args, **kwargs: found)
    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id)
    (m,) = engine.send_to_review(v.id).body["media"]
    assert m["frames"] is None and m["fps"] is None
    assert (m["first_frame"], m["last_frame"]) == (1001, 1010)
    assert _state(engine, v.id) == "in_review"


def test_the_configured_ffmpeg_reads_the_movies(engine, shot, handler, monkeypatch, tmp_path):
    ffmpeg = tmp_path / "my_ffmpeg"
    ffmpeg.write_text("")
    engine.set_setting("preview", "ffmpeg_path", str(ffmpeg))
    used = []
    monkeypatch.setattr(media, "probe", lambda path, ffmpeg=None: used.append(ffmpeg) or (1, 24.0))
    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id)
    engine.send_to_review(v.id)
    assert used == [str(ffmpeg)]


def test_send_works_while_the_studio_folder_cannot_be_read(
    engine, shot, handler, monkeypatch, probed
):
    class Unreadable:
        def __getattr__(self, name):
            raise OSError("the share went away")

    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id)
    monkeypatch.setattr(engine, "studio", Unreadable)
    monkeypatch.setattr(engine.ctx, "studio", Unreadable)
    (m,) = engine.send_to_review(v.id).body["media"]
    assert m["frames"] == 10
    assert _state(engine, v.id) == "in_review"


def test_publish_version_uses_its_preview_elements_then_its_work_version(
    engine, shot, handler, probed
):
    v = engine.new_work_version(shot["work"].id, handler)
    own = _extract({"main": ("a.abc", b"x"), "review": ("shot_review.mp4", b"mp4")})
    with_movie = engine.publish(v.id, own, "main")
    without = engine.publish(v.id, _extract({"main": ("a.abc", b"x")}), "main")

    assert engine.send_to_review(without.id).body["media_from"] == "thumbnail"
    engine.withdraw_review(without.id)
    preview = _preview(engine, v.id)

    review = engine.send_to_review(with_movie.id)
    assert review.body["media_from"] == "publish" and review.body["preview"] is None
    (m,) = review.body["media"]
    element = with_movie.body["elements"][1]
    assert {k: m[k] for k in ("path", "role", "sha256", "size")} == {
        k: element[k] for k in ("path", "role", "sha256", "size")
    }
    assert (m["first_frame"], m["last_frame"], m["frames"]) == (1, 10, 10)

    review = engine.send_to_review(without.id)
    assert review.body["media_from"] == "work_version" and review.body["preview"] == preview.id
    assert review.body["media"][0]["first_frame"] == 1001


def test_a_publish_with_a_folder_of_movies_sends_each(engine, shot, handler, probed):
    def run(directory):
        (directory / "a.abc").write_bytes(b"x")
        folder = directory / "shot_review"
        folder.mkdir()
        for camera in ("camA", "camB"):
            (folder / f"{camera}.mp4").write_bytes(camera.encode())
        return [("main", directory / "a.abc"), ("review", folder)]

    v = engine.new_work_version(shot["work"].id, handler)
    published = engine.publish(v.id, run, "main")
    entries = engine.send_to_review(published.id).body["media"]
    base = published.body["elements"][1]["path"]
    assert [m["path"] for m in entries] == [f"{base}/camA.mp4", f"{base}/camB.mp4"]
    assert [m["size"] for m in entries] == [4, 4]


def test_send_moves_the_task_to_review_when_allowed(engine, shot, handler):
    task = shot["task"].id
    for before, after in (
        (None, "review"),
        ("in_progress", "review"),
        ("retake", "review"),
        ("done", "done"),
    ):
        engine.set_task_status([task], before)
        v = engine.new_work_version(shot["work"].id, handler)
        engine.send_to_review(v.id)
        assert task_status(engine.index, task) == after


def test_send_leaves_the_task_when_the_sender_may_not_move_it(make_engine, engine, shot, handler):
    adam = _artist(make_engine, engine, shot["project"])  # not assigned to the task
    his = adam.new_work_version(shot["work"].id, handler)
    adam.send_to_review(his.id)
    assert _state(adam, his.id) == "in_review"
    assert task_status(adam.index, shot["task"].id) == "not_started"


def test_send_on_a_tracker_owned_task_works_and_leaves_status(engine, shot, handler):
    link = {"id": "k1", "entity": "task"}
    engine.annotate(shot["task"].id, "tracker.kitsu", link)
    engine.annotate(shot["project"].id, "tracker.kitsu", {"drives_structure": True})
    v = engine.new_work_version(shot["work"].id, handler)
    engine.send_to_review(v.id)
    assert _state(engine, v.id) == "in_review"
    assert task_status(engine.index, shot["task"].id) == "not_started"


def test_someone_elses_version_needs_review(make_engine, engine, shot, handler):
    adam = _artist(make_engine, engine, shot["project"])
    hers = engine.new_work_version(shot["work"].id, handler)
    adam.refresh()
    with pytest.raises(PermissionDenied, match="review"):
        adam.send_to_review(hers.id)
    assert _reviews(adam) == []
    grant(engine, shot["project"].id, ADAM.id, shot["project"].id, ["review"])
    adam.refresh()
    assert adam.send_to_review(hers.id).created_by == ADAM.id


def test_send_is_refused_where_the_project_is_read_only(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    engine.ctx.read_only = lambda: "locked to another studio"
    with pytest.raises(ReadOnlyProject, match="another studio"):
        engine.send_to_review(v.id)
    assert _reviews(engine) == []


def test_reviewers_are_people_of_the_project_named_once(engine, shot, handler):
    john = engine.create_principal(shot["project"].id, "John Smith")
    v = engine.new_work_version(shot["work"].id, handler)
    with pytest.raises(WrongKind, match="nobody"):
        engine.send_to_review(v.id, reviewers=[john.id, "nobody"])
    assert _reviews(engine) == [] and _state(engine, v.id) is None
    review = engine.send_to_review(v.id, reviewers=[john.id, "arda", john.id])
    assert review.body["reviewers"] == [john.id, "arda"]


def test_withdraw_only_from_in_review_and_only_by_author_or_reviewer(
    make_engine, engine, shot, handler
):
    adam = _artist(make_engine, engine, shot["project"])
    his = adam.new_work_version(shot["work"].id, handler)
    engine.refresh()
    hers = engine.new_work_version(shot["work"].id, handler)
    with pytest.raises(WrongKind, match="not in review"):
        engine.withdraw_review(hers.id)
    engine.send_to_review(hers.id)
    first = adam.send_to_review(his.id)
    with pytest.raises(PermissionDenied, match="review"):
        adam.withdraw_review(hers.id)
    written = adam.withdraw_review(his.id)
    assert written.body["value"] == {"state": "withdrawn", "review": first.id, "note": ""}
    assert _state(adam, his.id) == "withdrawn"
    with pytest.raises(WrongKind, match="not in review"):
        adam.withdraw_review(his.id)
    again = adam.send_to_review(his.id)  # sent again: a new review
    assert again.id != first.id
    engine.withdraw_review(his.id)  # a reviewer withdraws anyone's
    assert _state(engine, his.id) == "withdrawn"


def test_send_refuses_a_work_or_a_deleted_version(engine, shot, handler):
    with pytest.raises(WrongKind, match="work"):
        engine.send_to_review(shot["work"].id)
    v = engine.new_work_version(shot["work"].id, handler)
    engine.delete_version(v.id)
    with pytest.raises(WrongKind, match="deleted"):
        engine.send_to_review(v.id)
    under = engine.new_work_version(shot["work"].id, handler)
    engine.delete(shot["task"].id)
    with pytest.raises(WrongKind, match="deleted"):
        engine.send_to_review(under.id)
    assert _reviews(engine) == []


# Notes, drawings and ticks ----------------------------------------------------------------


@pytest.fixture
def sent(engine, shot, handler, probed):
    """A work version sent with one 10-frame movie of frames 1001 to 1010: its review."""
    version = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, version.id)
    return engine.send_to_review(version.id)


@pytest.fixture
def his_sent(make_engine, engine, shot, handler, probed):
    """``(adam, review)``: an artist who only saves versions of the work ``main``, and the
    review of his version."""
    adam = _artist(make_engine, engine, shot["project"], shot["work"])
    version = adam.new_work_version(shot["work"].id, handler)
    _preview(adam, version.id)
    review = adam.send_to_review(version.id)
    engine.refresh()
    return adam, review


def _stroke(**changes):
    stroke = {"id": "s1", "tool": "pen", "colour": "#ff0000", "width": 0.01}
    return {**stroke, "points": [[0, 0.5], [1, 1.0]], **changes}


def _notes(engine):
    return engine.index.records("review_note")


def test_frame_label_maps_one_to_one_and_spreads_otherwise():
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 10}, 3) == 1004
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 5}, 0) == 1001
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 5}, 4) == 1010
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 5}, 2) == 1006
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 1}, 0) == 1001
    assert frame_label({"first_frame": 1, "last_frame": None, "frames": None}, 0) is None


def test_a_note_keeps_its_media_frame_and_label(engine, sent):
    note = engine.add_review_note(sent.id, "  hand pops ", media=0, media_frame=3, media_frame_to=5)
    assert note.kind == "review_note" and note.parent_id == sent.id
    assert note.created_by == "arda"
    assert note.body == {
        "text": "hand pops",
        "media": 0,
        "media_frame": 3,
        "media_frame_to": 5,
        "frame": 1004,
        "strokes": None,
        "image": None,
        "reply_to": None,
    }
    assert engine.index.get(note.id).body == note.body


def test_a_note_on_the_whole_version_has_no_frame(engine, sent):
    body = engine.add_review_note(sent.id, "nice").body
    assert (body["media"], body["media_frame"], body["frame"]) == (None, None, None)
    with pytest.raises(ValueError, match="media"):
        engine.add_review_note(sent.id, "x", media_frame=3)


def test_a_note_on_a_sequence_has_a_frame(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    _preview(engine, v.id, movies=(), images=3, end=1003)
    review = engine.send_to_review(v.id)
    assert engine.add_review_note(review.id, "x", media=0, media_frame=2).body["frame"] == 1003
    with pytest.raises(ValueError, match="frame"):
        engine.add_review_note(review.id, "x", media=0, media_frame=3)


def test_a_note_on_a_still_has_no_frame(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    review = engine.send_to_review(v.id)  # the thumbnail
    note = engine.add_review_note(review.id, "x", media=0, strokes=[_stroke()])
    assert note.body["media"] == 0 and note.body["frame"] is None
    with pytest.raises(ValueError, match="still"):
        engine.add_review_note(review.id, "x", media=0, media_frame=0)


def test_a_note_needs_text_or_a_drawing(engine, sent):
    for text, strokes in (("", None), ("  \n", []), (None, None)):
        with pytest.raises(ValueError, match="text or a drawing"):
            engine.add_review_note(sent.id, text, strokes=strokes)
    assert _notes(engine) == []
    drawn = [_stroke()]
    note = engine.add_review_note(sent.id, media=0, media_frame=0, strokes=drawn)
    assert note.body["text"] == "" and note.body["strokes"] == drawn


@pytest.mark.parametrize(
    "where",
    [
        {"media": 0, "media_frame": 10},
        {"media": 0, "media_frame": -1},
        {"media": 0, "media_frame": 1.5},
        {"media": 0, "media_frame": True},
        {"media": 0, "media_frame": 3, "media_frame_to": 2},
        {"media": 0, "media_frame": 3, "media_frame_to": 10},
        {"media": 0, "media_frame_to": 2},
        {"media": 1},
        {"media": -1},
        {"media": False},
    ],
    ids=str,
)
def test_a_frame_outside_the_movie_is_refused(engine, sent, where):
    with pytest.raises(ValueError, match="media|frame"):
        engine.add_review_note(sent.id, "x", **where)
    assert _notes(engine) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"points": [[0.5, 1.2]]},
        {"points": [[-0.1, 0.5]]},
        {"points": [[float("nan"), 0.5]]},
        {"points": [[0.5]]},
        {"points": [["a", 0.5]]},
        {"points": []},
        {"points": None},
        {"points": [[0.5, 0.5]] * 2001},
        {"tool": "spray"},
        {"tool": ["pen"]},
        {"tool": "text"},
        {"tool": "text", "text": "  "},
        {"colour": "red"},
        {"colour": "#ff00zz"},
        {"width": 0},
        {"width": 0.21},
        {"width": "0.1"},
        {"id": None},
    ],
    ids=lambda changes: str(changes)[:40],
)
def test_strokes_are_checked(engine, sent, changes):
    with pytest.raises(ValueError, match="stroke 2"):
        engine.add_review_note(
            sent.id, "x", media=0, media_frame=0, strokes=[_stroke(), _stroke(**changes)]
        )
    assert _notes(engine) == []


def test_every_tool_draws_up_to_the_limits(engine, sent):
    strokes = [_stroke(id=tool, tool=tool) for tool in ("pen", "arrow", "box", "circle")]
    strokes.append(_stroke(id="text", tool="text", text="here", points=[[0.5, 0.5]], width=0.2))
    strokes.append(_stroke(id="long", points=[[0.5, 0.5]] * 2000))
    note = engine.add_review_note(sent.id, media=0, media_frame=0, strokes=strokes)
    assert engine.index.get(note.id).body["strokes"] == strokes
    engine.add_review_note(sent.id, strokes=[_stroke()] * 200)
    with pytest.raises(ValueError, match="200 strokes"):
        engine.add_review_note(sent.id, strokes=[_stroke()] * 201)
    with pytest.raises(ValueError, match="stroke 1"):
        engine.add_review_note(sent.id, strokes=["pen"])


def test_the_picture_is_copied_once_with_its_hash(engine, sent, tmp_path):
    source = tmp_path / "burnt.png"
    source.write_bytes(b"a png")
    note = engine.add_review_note(sent.id, "x", media=0, media_frame=0, image=source)
    image = note.body["image"]
    assert image["sha256"] == hashlib.sha256(b"a png").hexdigest() and image["size"] == 5
    run = engine.previews_of(sent.parent_id)[0]["folder"]
    folder = f"{run.rpartition('/')[0]}/reviews"  # beside the preview run folders
    assert image["path"] == f"{folder}/{note.id}.png"
    assert engine.ctx.abs_path(image["path"]).read_bytes() == b"a png"
    assert source.read_bytes() == b"a png"
    assert reviews_folder(engine, sent.parent_id) == engine.ctx.abs_path(folder)


def test_a_picture_that_is_not_a_png_or_not_there_is_refused(engine, sent, tmp_path):
    (tmp_path / "burnt.jpg").write_bytes(b"jpg")
    (tmp_path / "folder.png").mkdir()
    for name in ("burnt.jpg", "missing.png", "folder.png"):
        with pytest.raises(ValueError, match="PNG"):
            engine.add_review_note(sent.id, "x", image=tmp_path / name)
    assert _notes(engine) == []


def test_a_publish_version_keeps_its_pictures_apart(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    published = engine.publish(v.id, _extract({"main": ("a.abc", b"x")}), "main")
    folder = reviews_folder(engine, published.id)
    assert folder.is_dir() and folder == engine.new_preview_folder(published.id).parent / "reviews"
    assert folder != reviews_folder(engine, v.id)


def test_an_author_may_reply_but_not_open_a_note(engine, his_sent, shot, handler):
    adam, review = his_sent
    with pytest.raises(PermissionDenied, match="review"):
        adam.add_review_note(review.id, "my own note")
    note = engine.add_review_note(review.id, "fix the hand")
    adam.refresh()
    reply = adam.add_review_note(review.id, "done", reply_to=note.id)
    assert reply.body["reply_to"] == note.id and reply.created_by == ADAM.id

    hers = engine.send_to_review(engine.new_work_version(shot["work"].id, handler).id)
    on_hers = engine.add_review_note(hers.id, "x")
    adam.refresh()
    with pytest.raises(PermissionDenied, match="review"):
        adam.add_review_note(hers.id, "me too", reply_to=on_hers.id)


def test_a_reviewer_who_no_longer_saves_versions_replies_on_their_own_version(
    make_engine, engine, shot, handler
):
    his = make_engine(ADAM).new_work_version(shot["work"].id, handler)
    adam = _reviewer(make_engine, engine, shot["project"])
    engine.refresh()
    review = engine.send_to_review(his.id)
    note = engine.add_review_note(review.id, "x")
    adam.refresh()
    assert adam.add_review_note(review.id, "y", reply_to=note.id).created_by == ADAM.id


def test_replies_are_one_level(engine, sent, shot, handler):
    note = engine.add_review_note(sent.id, "x")
    reply = engine.add_review_note(sent.id, "y", reply_to=note.id)
    with pytest.raises(WrongKind, match="reply"):
        engine.add_review_note(sent.id, "z", reply_to=reply.id)
    other = engine.send_to_review(engine.new_work_version(shot["work"].id, handler).id)
    with pytest.raises(WrongKind, match="another review"):
        engine.add_review_note(other.id, "z", reply_to=note.id)
    with pytest.raises(WrongKind, match="expected a review_note"):
        engine.add_review_note(sent.id, "z", reply_to=sent.id)


def test_a_note_goes_on_a_review_of_a_version_that_is_there(engine, sent):
    with pytest.raises(WrongKind, match="expected a review"):
        engine.add_review_note(sent.parent_id, "x")
    engine.delete_version(sent.parent_id)
    with pytest.raises(WrongKind, match="deleted"):
        engine.add_review_note(sent.id, "x")


def test_tick_and_reopen(engine, sent, shot, handler):
    v2 = engine.new_work_version(shot["work"].id, handler)
    a, b = (engine.add_review_note(sent.id, text) for text in "ab")
    reply = engine.add_review_note(sent.id, "c", reply_to=a.id)
    with pytest.raises(WrongKind, match="reply"):
        engine.resolve_review_notes([b.id, reply.id], v2.id)
    assert engine.index.value(b.id, "resolved") is None  # all of them or none

    assert engine.resolve_review_notes([a.id], reopen=True) == []  # already open
    (tick,) = engine.resolve_review_notes([a.id, a.id], v2.id)
    assert tick.body["value"] == {"by": v2.id}
    (by_hand,) = engine.resolve_review_notes([a.id, b.id])  # a is already answered
    assert by_hand.parent_id == b.id and by_hand.body["value"] == {"by": None}
    assert engine.index.value(a.id, "resolved") == {"by": v2.id}
    (again,) = engine.resolve_review_notes([a.id], reopen=True)
    assert again.body["value"] is False
    assert engine.resolve_review_notes([a.id], reopen=True) == []
    assert len(engine.resolve_review_notes([a.id], v2.id)) == 1


def test_an_artist_ticks_notes_where_they_save_versions_and_not_elsewhere(
    engine, his_sent, shot, handler
):
    adam, review = his_sent
    on_his = engine.add_review_note(review.id, "x")
    hers = engine.send_to_review(engine.new_work_version(shot["work"].id, handler).id)
    on_hers = engine.add_review_note(hers.id, "x")
    other = engine.new_work_version(_elsewhere(engine, shot).id, handler)
    on_other = engine.add_review_note(engine.send_to_review(other.id).id, "x")
    adam.refresh()
    with pytest.raises(PermissionDenied, match="write_work_versions"):
        adam.resolve_review_notes([on_his.id, on_other.id])
    assert adam.index.value(on_his.id, "resolved") is None
    ticks = adam.resolve_review_notes([on_his.id, on_hers.id])
    assert [t.body["value"] for t in ticks] == [{"by": None}, {"by": None}]


def test_whoever_takes_over_a_work_answers_its_notes(make_engine, engine, shot, handler):
    project = shot["project"]
    people = [Principal("john", "John Smith", "user"), Principal("jane", "Jane Doe", "user")]
    for person in people:
        engine.create_principal(project.id, person.id, "user", f"{person.id}@studio.test")
        grant(engine, project.id, person.id, project.id, ["write_work_versions"])
    john, jane = (make_engine(p, policy=GrantPolicy(engine.store)) for p in people)
    v1 = john.new_work_version(shot["work"].id, handler)
    review = john.send_to_review(v1.id)
    note = engine.add_review_note(review.id, "fix the hand")
    jane.refresh()
    v2 = jane.new_work_version(shot["work"].id, handler)
    sent = jane.send_to_review(v2.id, answered=[note.id])
    assert sent.body["open_notes"] == [note.id]
    assert jane.index.value(note.id, "resolved") == {"by": v2.id}


def test_send_ticks_the_notes_it_answers(engine, sent, shot, handler):
    note, left = (engine.add_review_note(sent.id, text) for text in "ab")
    v2 = engine.new_work_version(shot["work"].id, handler)
    review = engine.send_to_review(v2.id, answered=[note.id])
    assert review.body["open_notes"] == [note.id]
    assert engine.index.value(note.id, "resolved") == {"by": v2.id}
    assert engine.index.value(left.id, "resolved") is None


def test_send_writes_nothing_when_a_note_it_answers_cannot_be_ticked(
    engine, his_sent, shot, handler
):
    adam, _ = his_sent
    other = engine.new_work_version(_elsewhere(engine, shot).id, handler)
    hers = engine.send_to_review(other.id)
    note = engine.add_review_note(hers.id, "x")
    adam.refresh()
    v2 = adam.new_work_version(shot["work"].id, handler)
    before = len(_reviews(adam))
    with pytest.raises(PermissionDenied, match="write_work_versions"):
        adam.send_to_review(v2.id, answered=[note.id])
    with pytest.raises(WrongKind, match="expected a review_note"):
        adam.send_to_review(v2.id, answered=[hers.id])
    assert len(_reviews(adam)) == before and _state(adam, v2.id) is None


def test_a_note_is_deleted_by_its_author(engine, his_sent):
    adam, review = his_sent
    note = engine.add_review_note(review.id, "x")
    adam.refresh()
    reply = adam.add_review_note(review.id, "y", reply_to=note.id)
    with pytest.raises(PermissionDenied, match="create_structure"):
        adam.delete_review_note(note.id)
    adam.delete_review_note(reply.id)
    assert adam.index.is_deleted(reply.id)
    engine.delete_review_note(note.id)
    assert engine.index.is_deleted(note.id)
    with pytest.raises(WrongKind, match="expected a review_note"):
        engine.delete_review_note(review.id)
    assert not engine.index.is_deleted(review.id)


def test_a_reply_to_a_deleted_note_is_refused_before_anything_is_written(
    engine, his_sent, tmp_path
):
    adam, review = his_sent
    note = engine.add_review_note(review.id, "x")
    engine.delete_review_note(note.id)
    picture = tmp_path / "drawn.png"
    picture.write_bytes(b"png")
    with pytest.raises(WrongKind, match=r"^That note was deleted\.$"):
        adam.add_review_note(review.id, "y", reply_to=note.id, image=picture)
    assert [n.id for n in engine.store.iter_records("review_note")] == [note.id]
    assert list(reviews_folder(engine, review.parent_id).iterdir()) == []


def test_a_deleted_note_is_not_ticked(engine, sent, shot, handler):
    gone, note = (engine.add_review_note(sent.id, text) for text in "ab")
    engine.delete_review_note(gone.id)
    (tick,) = engine.resolve_review_notes([gone.id, note.id])
    assert tick.parent_id == note.id
    assert _resolved(engine, gone) is None
    (again,) = engine.resolve_review_notes([gone.id, note.id], reopen=True)
    assert again.parent_id == note.id
    v2 = engine.new_work_version(shot["work"].id, handler)
    review = engine.send_to_review(v2.id, answered=[gone.id, note.id])
    assert review.body["open_notes"] == [note.id]  # what it did answer
    assert _resolved(engine, gone) is None


def test_unicode_and_long_text(engine, sent):
    for text in ("El çok hızlı, 手が速い", "ü" * 4000):
        note = engine.add_review_note(sent.id, f" {text} ")
        assert engine.index.get(note.id).body["text"] == text
    with pytest.raises(ValueError, match="4,000"):
        engine.add_review_note(sent.id, "ü" * 4001)


# Deciding ---------------------------------------------------------------------------------


def _resolved(engine, note):
    return engine.index.value(note.id, "resolved")


@pytest.fixture
def adam_reviews(make_engine, engine, shot):
    """Adam as a reviewer beside Arda (an open project)."""
    return make_engine(ADAM)


def test_approve_needs_nothing_and_closes_open_notes(engine, adam_reviews, shot, handler):
    adam, work = adam_reviews, shot["work"].id
    first = engine.send_to_review(engine.new_work_version(work, handler).id)
    note = adam.add_review_note(first.id, "fix the hand")
    by_hand = adam.add_review_note(first.id, "done already")
    gone = adam.add_review_note(first.id, "never mind")
    reply = adam.add_review_note(first.id, "the left one", reply_to=note.id)
    adam.resolve_review_notes([by_hand.id])
    adam.delete_review_note(gone.id)
    adam.decide_review(first.parent_id, "retake")
    engine.refresh()
    second = engine.send_to_review(engine.new_work_version(work, handler).id)
    later = engine.send_to_review(engine.new_work_version(work, handler).id)
    adam.refresh()
    on_second = adam.add_review_note(second.id, "nice")
    on_later = adam.add_review_note(later.id, "too fast")
    written = adam.decide_review(second.parent_id, "approved", " good ")
    assert written.kind == "annotation" and written.parent_id == second.parent_id
    assert written.body["value"] == {"state": "approved", "review": second.id, "note": "good"}
    engine.refresh()
    for eng in (engine, adam):
        assert _state(eng, second.parent_id) == "approved"
        assert _resolved(eng, note) == _resolved(eng, on_second) == {"by": second.parent_id}
        assert _resolved(eng, by_hand) == {"by": None}
        assert _resolved(eng, gone) is None and _resolved(eng, reply) is None
        assert _resolved(eng, on_later) is None  # a later version's notes stay open


def test_approving_a_publish_version_closes_the_notes_behind_it(
    engine, adam_reviews, shot, handler
):
    adam, work = adam_reviews, shot["work"].id
    versions = [engine.new_work_version(work, handler) for _ in range(3)]
    extract = _extract({"main": ("a.abc", b"x")})
    published = [engine.publish(versions[i].id, extract, "main") for i in (0, 1, 2)]
    notes = {}
    for record in (*versions, *published):
        review = engine.send_to_review(record.id)
        adam.refresh()
        notes[record.id] = adam.add_review_note(review.id, "x")
    adam.decide_review(published[1].id, "approved")
    closed = {i for i, note in notes.items() if _resolved(adam, note) == {"by": published[1].id}}
    assert closed == {versions[0].id, versions[1].id, published[0].id, published[1].id}


def test_approving_a_work_version_closes_the_notes_on_earlier_publishes(
    engine, adam_reviews, shot, handler
):
    adam, work = adam_reviews, shot["work"].id
    first = engine.new_work_version(work, handler)
    published = engine.publish(first.id, _extract({"main": ("a.abc", b"x")}), "main")
    review = engine.send_to_review(published.id)
    adam.refresh()
    note = adam.add_review_note(review.id, "fix the hand")
    adam.decide_review(published.id, "retake")
    engine.refresh()
    second = engine.new_work_version(work, handler)
    engine.send_to_review(second.id)
    adam.decide_review(second.id, "approved")
    assert _resolved(adam, note) == {"by": second.id}


def test_approving_a_work_version_leaves_the_notes_on_other_publishes(
    engine, adam_reviews, shot, handler
):
    """One made from a later work version, and one whose work version is deleted."""
    adam, work = adam_reviews, shot["work"].id
    versions = [engine.new_work_version(work, handler) for _ in range(3)]
    extract = _extract({"main": ("a.abc", b"x")})
    notes = []
    for version in (versions[2], versions[0]):
        review = engine.send_to_review(engine.publish(version.id, extract, "main").id)
        adam.refresh()
        notes.append(adam.add_review_note(review.id, "x"))
    engine.delete_version(versions[0].id)
    engine.send_to_review(versions[1].id)
    adam.decide_review(versions[1].id, "approved")
    assert [_resolved(adam, note) for note in notes] == [None, None]


def test_approving_a_work_leaves_the_notes_of_other_works(engine, adam_reviews, shot, handler):
    adam = adam_reviews
    other = engine.send_to_review(engine.new_work_version(_elsewhere(engine, shot).id, handler).id)
    mine = engine.send_to_review(engine.new_work_version(shot["work"].id, handler).id)
    adam.refresh()
    note = adam.add_review_note(other.id, "x")
    adam.decide_review(mine.parent_id, "approved")
    assert _resolved(adam, note) is None


def test_retake_without_a_reason_is_refused(engine, adam_reviews, sent):
    adam, version_id = adam_reviews, sent.parent_id
    with pytest.raises(ValueError, match="Say what to change."):
        adam.decide_review(version_id, "retake", "  ")
    note = adam.add_review_note(sent.id, "x")
    adam.delete_review_note(note.id)
    with pytest.raises(ValueError, match="Say what to change."):
        adam.decide_review(version_id, "retake")
    assert _state(adam, version_id) == "in_review"
    adam.add_review_note(sent.id, "y")
    written = adam.decide_review(version_id, "retake")
    assert written.body["value"] == {"state": "retake", "review": sent.id, "note": ""}


def test_a_note_of_an_earlier_review_is_no_reason(engine, adam_reviews, sent):
    adam = adam_reviews
    adam.add_review_note(sent.id, "x")
    engine.withdraw_review(sent.parent_id)
    engine.send_to_review(sent.parent_id)
    with pytest.raises(ValueError, match="Say what to change."):
        adam.decide_review(sent.parent_id, "retake")


def test_retake_with_only_a_line_is_enough(engine, adam_reviews, sent):
    written = adam_reviews.decide_review(sent.parent_id, "retake", " too fast ")
    assert written.body["value"]["note"] == "too fast"
    assert _state(adam_reviews, sent.parent_id) == "retake"


def test_retake_moves_the_task_to_retake(engine, adam_reviews, shot, sent):
    assert task_status(engine.index, shot["task"].id) == "review"
    adam_reviews.decide_review(sent.parent_id, "retake", "x")
    assert task_status(adam_reviews.index, shot["task"].id) == "retake"


def test_a_decision_leaves_a_task_the_reviewer_may_not_move(
    make_engine, engine, shot, handler, sent
):
    adam = _reviewer(make_engine, engine, shot["project"])
    adam.decide_review(sent.parent_id, "retake", "x")
    assert _state(adam, sent.parent_id) == "retake"
    adam.decide_review(sent.parent_id, "approved", task_done=True)
    assert _state(adam, sent.parent_id) == "approved"
    assert task_status(adam.index, shot["task"].id) == "review"


def test_a_decision_leaves_the_status_of_a_tracker_owned_task(engine, adam_reviews, shot, sent):
    engine.annotate(shot["task"].id, "tracker.kitsu", {"id": "k1", "entity": "task"})
    engine.annotate(shot["project"].id, "tracker.kitsu", {"drives_structure": True})
    adam_reviews.decide_review(sent.parent_id, "retake", "x")
    adam_reviews.decide_review(sent.parent_id, "approved", task_done=True)
    assert _state(adam_reviews, sent.parent_id) == "approved"
    assert task_status(adam_reviews.index, shot["task"].id) == "review"


def test_nobody_approves_their_own_version_unless_the_project_allows(engine, sent):
    for state in ("approved", "retake"):
        with pytest.raises(PermissionDenied, match="You cannot approve your own version."):
            engine.decide_review(sent.parent_id, state, "x")
    assert _state(engine, sent.parent_id) == "in_review"
    engine.set_setting("review", "self_approve", True)
    engine.decide_review(sent.parent_id, "approved")
    assert _state(engine, sent.parent_id) == "approved"


def test_may_decide_is_what_decide_asks(engine, adam_reviews, sent, monkeypatch):
    version_id = sent.parent_id
    adam_reviews.refresh()
    assert reviews.may_decide(adam_reviews, version_id)
    assert not reviews.may_decide(engine, version_id)  # her own
    engine.set_setting("review", "self_approve", True)
    assert reviews.may_decide(engine, version_id)
    monkeypatch.setattr(reviews, "may_decide", lambda eng, vid: False)
    with pytest.raises(PermissionDenied, match="You cannot approve your own version."):
        engine.decide_review(version_id, "approved")


def test_deciding_needs_review(engine, his_sent, shot, handler):
    adam, review = his_sent
    engine.set_setting("review", "self_approve", True)
    hers = engine.send_to_review(engine.new_work_version(shot["work"].id, handler).id)
    adam.refresh()
    for version_id in (review.parent_id, hers.parent_id):
        with pytest.raises(PermissionDenied, match="review"):
            adam.decide_review(version_id, "approved")
        assert _state(adam, version_id) == "in_review"


def test_approve_leaves_the_task_unless_task_done(engine, adam_reviews, shot, sent):
    adam, task = adam_reviews, shot["task"].id
    adam.decide_review(sent.parent_id, "approved")
    assert task_status(adam.index, task) == "review"
    adam.decide_review(sent.parent_id, "approved", task_done=True)
    assert task_status(adam.index, task) == "done"


def test_a_decision_can_be_changed(engine, adam_reviews, sent):
    adam, version_id = adam_reviews, sent.parent_id
    adam.decide_review(version_id, "retake", "x")
    adam.decide_review(version_id, "approved")
    assert _state(adam, version_id) == "approved"
    states = [r.body["value"]["state"] for r in adam.index.annotations(version_id, "review")]
    assert sorted(states) == ["approved", "in_review", "retake"]
    assert adam.index.conflicts(version_id, "review") == []


def test_send_again_after_retake_starts_a_new_review(engine, adam_reviews, sent):
    adam_reviews.decide_review(sent.parent_id, "retake", "x")
    again = engine.send_to_review(sent.parent_id)
    assert again.id != sent.id and _state(engine, sent.parent_id) == "in_review"


def test_approve_promotes_only_when_set_and_allowed(make_engine, engine, shot, handler):
    def publish():
        v = engine.new_work_version(shot["work"].id, handler)
        published = engine.publish(v.id, _extract({"main": ("a.abc", b"x")}), "main")
        engine.send_to_review(published.id)
        return published

    def promoted(publish_id):
        pointer = engine.store.read_pointer(promoted_pointer(publish_id))
        return pointer.value if pointer else None

    lead = make_engine(ADAM)
    first = publish()
    lead.decide_review(first.id, "approved")
    assert promoted(first.parent_id) is None  # off by default
    engine.set_setting("review", "approve_promotes", True)
    lead.decide_review(first.id, "retake", "x")
    assert promoted(first.parent_id) is None
    lead.decide_review(first.id, "approved")
    assert promoted(first.parent_id) == first.id
    value = lead.index.value(first.parent_id, "promoted")
    assert value["reason"] == "Approved in review"

    second = publish()
    adam = _reviewer(make_engine, engine, shot["project"])  # without ``promote``
    adam.decide_review(second.id, "approved")
    assert _state(adam, second.id) == "approved"
    assert promoted(first.parent_id) == first.id


def test_approving_a_publish_version_not_at_the_studio_yet_does_not_promote_it(
    engine, adam_reviews, shot, handler, monkeypatch
):
    engine.set_setting("review", "approve_promotes", True)
    v = engine.new_work_version(shot["work"].id, handler)
    published = engine.publish(v.id, _extract({"main": ("a.abc", b"x")}), "main")
    engine.send_to_review(published.id)
    monkeypatch.setattr(adam_reviews.publishing, "unsent", lambda record: True)
    adam_reviews.decide_review(published.id, "approved")
    assert _state(adam_reviews, published.id) == "approved"
    assert engine.store.read_pointer(promoted_pointer(published.parent_id)) is None


def test_promotion_after_says_what_an_approval_did(make_engine, engine, shot, handler):
    lead = make_engine(ADAM)

    def decide(eng, version_id, state="approved"):
        eng.refresh()
        before = is_promoted(eng, version_id)
        eng.decide_review(version_id, state, "x")
        return promotion_after(eng, version_id, state, before)

    v = engine.new_work_version(shot["work"].id, handler)
    first, second = (
        engine.publish(v.id, _extract({"main": ("a.abc", b"x")}), "main") for _ in range(2)
    )
    for version in (v, first, second):
        engine.send_to_review(version.id)
    assert decide(lead, first.id) is None  # the setting is off
    engine.set_setting("review", "approve_promotes", True)
    assert decide(lead, v.id) is None
    assert decide(lead, first.id, "retake") is None
    assert decide(lead, first.id) == "promoted"
    assert decide(lead, first.id) == "already"
    reviewer = _reviewer(make_engine, engine, shot["project"])  # without ``promote``
    assert decide(reviewer, second.id) == "not_promoted"
    assert decide(reviewer, first.id) == "already"


def test_two_deciders_conflict_the_existing_way(make_engine, engine, sent, monkeypatch):
    john = make_engine(Principal("john", "John Smith", "user"))
    jane = make_engine(Principal("jane", "Jane Doe", "user"))
    version_id = sent.parent_id
    for eng in (john, jane):  # they stop catching up: a sync lag
        eng.ctx.index.refresh = lambda: None  # on the instance; taken off again below
    decided = [
        john.decide_review(version_id, "approved"),
        jane.decide_review(version_id, "retake", "too fast"),
    ]
    for eng in (john, jane):
        del eng.ctx.index.refresh
        eng.refresh()
    winner = max(decided, key=lambda r: r.id)
    for eng in (john, jane):
        assert _state(eng, version_id) == winner.body["value"]["state"]
        found = eng.index.conflicts(version_id, "review")
        assert {r.id for r in found} == {r.id for r in decided}


def test_decide_on_a_never_sent_version_is_refused(engine, adam_reviews, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler)
    adam_reviews.refresh()
    for state in ("approved", "retake"):
        with pytest.raises(ValueError, match="This version is not in review."):
            adam_reviews.decide_review(v.id, state, "x")
    engine.send_to_review(v.id)
    engine.withdraw_review(v.id)
    with pytest.raises(ValueError, match="This version is not in review."):
        adam_reviews.decide_review(v.id, "approved")
    assert _state(adam_reviews, v.id) == "withdrawn"


def test_a_decision_is_approved_or_retake(adam_reviews, sent):
    adam_reviews.refresh()
    for state in ("in_review", "withdrawn", "", None):
        with pytest.raises(ValueError, match="approved or retake"):
            adam_reviews.decide_review(sent.parent_id, state, "x")
    assert _state(adam_reviews, sent.parent_id) == "in_review"
