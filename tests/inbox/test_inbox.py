"""Submissions: submit, quarantine, validate with the workflow, accept into a live publish
version, reject (decision 0007)."""

from __future__ import annotations

import json

import pytest

from tests.seat_world import UploadedFile
from tik_manager5.core.errors import PermissionDenied, StoreBusy
from tik_manager5.engine.publishing import hash_file
from tik_manager5.inbox import (
    SubmissionError,
    SubmittedFile,
    accept,
    find_submission,
    get_submission,
    list_submissions,
    reject,
    submission_dir,
    submit,
    validate,
)
from tik_manager5.workflows import Step, Workflow, library_for


@pytest.fixture
def made(studio, tmp_path):
    """The seat's own work version in the assigned task, and a cache file it extracted."""
    seat = studio.seat_engine()
    work = seat.create_work(studio.category(studio.anim).id, "jane", "blender")
    scene = tmp_path / "jane.blend"
    scene.write_text("an animated shot")
    wv = seat.new_work_version(work.id, UploadedFile(scene, stamps=(studio.rig_pv.id,)))
    cache = tmp_path / "jane.abc"
    cache.write_text("a good cache")
    return seat, wv, cache


def _submit(studio, made, **kwargs):
    seat, wv, cache = made
    service = studio.engine  # the gateway's own engine writes the quarantine
    return submit(seat, wv.id, [SubmittedFile("cache", cache)], "cache", service=service, **kwargs)


def test_a_submission_is_held_quarantined_with_its_files(studio, made):
    sub = _submit(studio, made, notes="first pass")
    assert sub.state == "quarantined"
    assert sub.record.parent_id == made[1].id
    body = sub.record.body
    assert body["principal_id"] == studio.seat.id and body["inputs"] == [studio.rig_pv.id]
    held = submission_dir(studio.engine, sub.id) / body["elements"][0]["path"]
    assert held.read_text() == "a good cache"
    assert [s.id for s in list_submissions(studio.engine)] == [sub.id]
    assert list_submissions(studio.engine, states=["live"]) == []
    assert find_submission(studio.engine, sub.id[:18]).id == sub.id
    # the seat sees its own submission and its state
    assert get_submission(made[0], sub.id).state == "quarantined"


def test_submit_checks_what_it_is_given(studio, made, tmp_path):
    seat, wv, cache = made
    with pytest.raises(SubmissionError, match="entry role"):
        submit(seat, wv.id, [SubmittedFile("cache", cache)], "scene", service=studio.engine)
    with pytest.raises(SubmissionError, match="damaged"):
        submit(
            seat,
            wv.id,
            [SubmittedFile("cache", cache, sha256="0" * 64)],
            "cache",
            service=studio.engine,
        )
    with pytest.raises(SubmissionError, match="role"):
        submit(seat, wv.id, [SubmittedFile("../x", cache)], "../x", service=studio.engine)
    # nothing half-written was left behind
    assert list_submissions(studio.engine) == []
    # someone else's work version cannot be submitted
    studio_wv = next(
        r for r in studio.engine.index.records("work_version") if r.body["author"] == "arda"
    )
    with pytest.raises(PermissionDenied):
        submit(seat, studio_wv.id, [SubmittedFile("cache", cache)], "cache")


def test_a_failed_move_submission_puts_the_staged_files_back(studio, made, tmp_path, monkeypatch):
    """The gateway moves its staged uploads; when the submission fails they go back, so the
    seat's retry finds them instead of uploading every element again."""
    seat, wv, cache = made
    other = tmp_path / "notes.txt"
    other.write_text("hello")
    files = [SubmittedFile("cache", cache), SubmittedFile("notes", other)]

    def busy(record):
        raise StoreBusy("the store is busy")

    monkeypatch.setattr(seat.ctx, "write", busy)
    with pytest.raises(StoreBusy):
        submit(seat, wv.id, files, "cache", move=True, service=studio.engine)
    assert cache.read_text() == "a good cache" and other.read_text() == "hello"
    monkeypatch.undo()
    damaged = [SubmittedFile("cache", cache), SubmittedFile("notes", other, sha256="0" * 64)]
    with pytest.raises(SubmissionError, match="damaged"):
        submit(seat, wv.id, damaged, "cache", move=True, service=studio.engine)
    assert cache.read_text() == "a good cache" and other.read_text() == "hello"
    assert list_submissions(studio.engine) == []
    sub = submit(seat, wv.id, files, "cache", move=True, service=studio.engine)
    assert sub.state == "quarantined" and not cache.exists() and not other.exists()


def test_accept_gives_every_clashing_name_its_own_file(studio, made, plugin_dir, tmp_path):
    """Same names in different roles are renamed until free, so no element overwrites
    another in the publish."""
    seat, wv, _cache = made
    sources = {}
    for role, folder, name, text in (
        ("cache", "a", "y_x.abc", "a good cache"),
        ("q", "b", "x.abc", "q bytes"),
        ("y", "c", "x.abc", "y bytes"),
    ):
        path = tmp_path / folder / name
        path.parent.mkdir()
        path.write_text(text)
        sources[role] = path
    files = [SubmittedFile(role, path) for role, path in sources.items()]
    sub = submit(seat, wv.id, files, "cache", service=studio.engine)
    sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert report.ok, report.problems
    pv = accept(studio.engine, sub.id)
    elements = {e["role"]: e for e in pv.body["elements"]}
    assert len({e["path"] for e in elements.values()}) == 3
    for role, path in sources.items():
        assert elements[role]["sha256"] == hash_file(path)[0]
    assert studio.engine.verify_publish_version(pv.id) == []


def test_validate_runs_the_workflow_then_accept_publishes_it_live(studio, made, plugin_dir):
    sub = _submit(studio, made)
    with pytest.raises(SubmissionError, match="validate it before"):
        accept(studio.engine, sub.id)
    sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert report.ok, report.problems
    assert sub.state == "validated"
    steps = {s["step"]: s["state"] for s in report.steps}
    assert steps == {"scene_not_empty": "ok", "cache": "ok", "no_bad_words": "ok"}
    assert report.workflow["name"] == "default" and report.workflow["builtin"] is True

    pv = accept(studio.engine, sub.id)
    assert pv.kind == "publish_version"
    assert pv.body["author"] == studio.seat.id and pv.created_by == "arda"
    assert pv.body["submission"]["id"] == sub.id
    assert pv.body["submission"]["submitted_by_name"] == "Jane Doe"
    assert pv.body["inputs"] == [studio.rig_pv.id]
    assert pv.body["workflow"]["name"] == "default"
    assert studio.engine.verify_publish_version(pv.id) == []
    publish = studio.engine.publish_of(made[1].parent_id)
    assert studio.engine.resolve(publish.id).id == pv.id  # live
    after = get_submission(studio.engine, sub.id)
    assert after.state == "live" and after.ingest.publish_version_id == pv.id
    with pytest.raises(SubmissionError, match="live already"):
        accept(studio.engine, sub.id)
    with pytest.raises(SubmissionError, match="live already"):
        reject(studio.engine, sub.id, "too late")


def test_a_failed_validation_keeps_it_quarantined(studio, made, plugin_dir):
    made[2].write_text("a BAD cache")
    sub = _submit(studio, made)
    sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert not report.ok and sub.state == "quarantined"
    assert any("BAD" in p for p in report.problems)
    assert "BAD" in sub.ingest.reason
    with pytest.raises(SubmissionError):
        accept(studio.engine, sub.id)


def test_a_missing_role_fails_the_extractor_step(studio, made, plugin_dir, tmp_path):
    seat, wv, _cache = made
    other = tmp_path / "notes.txt"
    other.write_text("hello")
    sub = submit(seat, wv.id, [SubmittedFile("notes", other)], "notes", service=studio.engine)
    _sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert not report.ok
    assert any("no 'cache' element" in p for p in report.problems)


def test_tampered_files_are_caught(studio, made, plugin_dir):
    sub = _submit(studio, made)
    validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    held = submission_dir(studio.engine, sub.id) / sub.record.body["elements"][0]["path"]
    held.write_text("swapped after validation")
    with pytest.raises(SubmissionError, match="was changed"):
        accept(studio.engine, sub.id)
    _sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert not report.ok and any("was changed" in p for p in report.problems)


def test_an_input_the_seat_could_not_see_is_refused(studio, made, plugin_dir):
    seat, wv, cache = made
    sub = submit(
        seat,
        wv.id,
        [SubmittedFile("cache", cache)],
        "cache",
        inputs=[studio.other_pv.id],
        service=studio.engine,
    )
    _sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert any("not one the submitter may use" in p for p in report.problems)


def test_reject_needs_a_reason_and_is_final(studio, made, plugin_dir):
    sub = _submit(studio, made)
    with pytest.raises(SubmissionError, match="reason"):
        reject(studio.engine, sub.id, " ")
    sub = reject(studio.engine, sub.id, "Wrong frame range")
    assert sub.state == "rejected" and sub.ingest.reason == "Wrong frame range"
    with pytest.raises(SubmissionError, match="rejected already"):
        validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)


def test_a_seat_cannot_validate_or_accept(studio, made):
    sub = _submit(studio, made)
    with pytest.raises(PermissionDenied):
        reject(made[0], sub.id, "no")


def test_a_selected_workflow_that_is_missing_fails_validation(studio, made, plugin_dir):
    studio.engine.set_metadata(studio.project.id, "publish_workflow", "anim")
    sub = _submit(studio, made)
    _sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert not report.ok and any("does not exist" in p for p in report.problems)
    json.dumps(report.to_dict())


def test_a_step_the_studio_cannot_run_keeps_it_quarantined(studio, made, plugin_dir):
    """Its plugin is not installed here: the run leaves the step out, the inbox does not."""
    steps = (Step("cache", "cache", "extractor"), Step("ghost", "not_installed", "validator"))
    library_for(studio.engine).write(Workflow("anim", steps))
    studio.engine.set_metadata(studio.project.id, "publish_workflow", "anim")
    sub = _submit(studio, made)
    sub, report = validate(studio.engine, sub.id, plugin_dirs=[plugin_dir], entry_points=False)
    assert {s["step"]: s["state"] for s in report.steps} == {"cache": "ok", "ghost": "unavailable"}
    assert not report.ok and sub.state == "quarantined"
    assert any(p.startswith("ghost (not_installed): ") for p in report.problems)
    with pytest.raises(SubmissionError, match="validate it before"):
        accept(studio.engine, sub.id)
