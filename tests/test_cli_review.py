"""``tik review`` (TM5-200)."""

from __future__ import annotations

import json
import time
from datetime import datetime

import pytest

from tests.engine.conftest import FakeSceneHandler
from tik_manager5 import media
from tik_manager5.cli import main
from tik_manager5.core import records
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.publishing import Publishing

WORK = "Shots/SH010/anim/Animation/anim_Animation_main"


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def show(tmp_path, capsys, monkeypatch):
    """A project with one work version by John; the commands run as Jane until
    ``login["login"]`` says otherwise."""
    login = {"login": "jane"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    monkeypatch.delenv("TIK_USER", raising=False)
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Shots/SH010", "--type", "shot")
    _run(capsys, "create", "task", root, "Shots/SH010/anim", "--categories", "Animation")
    engine = Engine.open(root, Principal("john", "John Smith"), host="ws1")
    (task,) = engine.index.records("task")
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    version = engine.new_work_version(work.id, FakeSceneHandler())
    return {"root": root, "engine": engine, "version": version, "work": work, "login": login}


def _as(show, login, capsys, *argv):
    show["login"]["login"] = login
    return _run(capsys, "review", *argv, "--project", show["root"])


def _local_day(at):
    return str(datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone().date())


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the time zone cannot be set here")
@pytest.mark.parametrize(
    "zone, at, day",
    [
        ("UTC-3", "2026-12-22T22:30:00.000Z", "2026-12-23"),  # east: 01:30 the next day
        ("UTC+8", "2026-12-23T02:30:00.000Z", "2026-12-22"),  # west: 18:30 the day before
    ],
)
def test_review_list_says_the_local_day(show, capsys, monkeypatch, zone, at, day):
    monkeypatch.setattr(records, "utc_now", lambda: at)
    show["engine"].send_to_review(show["version"].id)
    with monkeypatch.context() as clock:
        clock.setenv("TZ", zone)
        time.tzset()
        try:
            out = _as(show, "jane", capsys, "list")[1]
        finally:
            clock.undo()
            time.tzset()
    assert out.split()[0] == day


def test_review_send_list_show_approve(show, capsys):
    version = show["version"].id
    code, out, _ = _as(show, "jane", capsys, "list")
    assert (code, out) == (0, "Nothing to review.\n")
    code, out, err = _as(show, "john", capsys, "send", version, "-m", "blocking pass")
    assert code == 0, err
    assert "v001" in out and "In review" in out

    code, out, _ = _as(show, "jane", capsys, "list")
    engine = show["engine"]
    engine.refresh()
    (review,) = engine.reviews_of(version)
    path, _, work = WORK.rpartition("/")
    assert code == 0
    assert out.split() == [_local_day(review["at"]), path, work, "v001", "john", "blocking", "pass"]

    first = engine.add_review_note(review["id"], "Lower the arm")
    engine.add_review_note(review["id"], "Which one?", reply_to=first.id)
    engine.resolve_review_notes([first.id])
    engine.add_review_note(review["id"], "Feet slide")
    code, out, _ = _as(show, "jane", capsys, "show", version)
    assert code == 0
    assert "In review" in out and "blocking pass" in out
    assert "[x]" in out and "[ ]" in out
    assert next(line for line in out.splitlines() if "Lower the arm" in line).strip()[:3] == "[x]"
    assert next(line for line in out.splitlines() if "Feet slide" in line).strip()[:3] == "[ ]"
    assert "john: Which one?" in out

    # A work's path is its latest work version, as `tik publish` takes a work.
    code, out, err = _as(show, "jane", capsys, "approve", WORK, "-m", "Lovely", "--task-done")
    assert code == 0, err
    assert "Approved" in out
    code, out, _ = _as(show, "jane", capsys, "show", version)
    assert "Approved by jane" in out and "Lovely" in out
    engine.refresh()
    from tik_manager5.engine.tasks import task_status

    assert task_status(engine.index, engine.index.records("task")[0].id) == "done"
    assert _as(show, "jane", capsys, "list")[1] == "Nothing to review.\n"


def test_review_retake_needs_a_message(show, capsys):
    version = show["version"].id
    code, _, err = _as(show, "jane", capsys, "retake", version, "-m", "Arms")
    assert (code, err) == (1, "tik: error: This version is not in review.\n")
    assert _as(show, "john", capsys, "send", version)[0] == 0
    code, _, err = _as(show, "jane", capsys, "retake", version)
    assert (code, err) == (1, "tik: error: Say what to change.\n")
    code, _, err = _as(show, "john", capsys, "approve", version)
    assert (code, err) == (1, "tik: error: You cannot approve your own version.\n")
    code, out, _ = _as(show, "jane", capsys, "retake", version, "-m", "Lower the arm")
    assert code == 0 and "Retake" in out


def test_review_approve_says_when_the_version_was_not_promoted(show, capsys, monkeypatch):
    def extract(folder):
        (folder / "cache.abc").write_bytes(b"abc")
        return [("cache", folder / "cache.abc")]

    engine = show["engine"]
    published = engine.publish(show["version"].id, extract, "cache")
    assert _as(show, "john", capsys, "send", published.id)[0] == 0
    approved = "anim_Animation_main publish version v001: Approved\n"
    refused = "Not promoted: you may not promote here, or the version is not at the studio yet.\n"
    assert _as(show, "jane", capsys, "approve", published.id) == (0, approved, "")  # it is off
    engine.refresh()
    engine.set_setting("review", "approve_promotes", True)
    with monkeypatch.context() as patch:
        patch.setattr(Publishing, "unsent", lambda self, record: True)
        code, out, err = _as(show, "jane", capsys, "approve", published.id)
        assert (code, out, err) == (0, approved + refused, "")
        code, out, _ = _as(show, "jane", capsys, "retake", published.id, "-m", "Arms")
        assert code == 0 and "promoted" not in out
    for _ in range(2):  # promoted now, then already
        assert _as(show, "jane", capsys, "approve", published.id) == (0, approved, "")


def test_review_list_json_is_the_queue(show, capsys):
    version = show["version"].id
    _as(show, "john", capsys, "send", version, "-m", "blocking pass")
    code, out, _ = _as(show, "jane", capsys, "list", "--json")
    jane = Engine.open(show["root"], Principal("jane"), host="ws1")
    assert code == 0 and json.loads(out) == jane.review_queue()
    assert json.loads(out)[0]["version_id"] == version
    code, out, _ = _as(show, "jane", capsys, "show", version, "--json")
    assert code == 0 and json.loads(out) == jane.reviews_of(version)


def test_review_names_what_it_cannot_find(show, capsys, tmp_path, monkeypatch):
    code, out, err = _as(show, "jane", capsys, "show", show["version"].id)
    assert (code, out) == (0, "Never sent for review.\n")
    code, _, err = _as(show, "jane", capsys, "show", "Nope")
    assert code == 1 and "nothing named 'Nope'" in err
    code, _, err = _as(show, "jane", capsys, "show", "Shots/SH010")
    assert code == 1 and "subproject, not a version" in err
    monkeypatch.chdir(tmp_path)
    code, _, err = _run(capsys, "review", "list")
    assert code == 1 and "pass --project ROOT" in err
    monkeypatch.chdir(show["root"])
    assert _run(capsys, "review", "list")[0] == 0


def test_review_show_names_the_scene_frames_of_a_note(show, capsys, monkeypatch):
    monkeypatch.setattr(media, "probe", lambda path, ffmpeg=None, timeout=30: (10, 24.0))
    engine, version = show["engine"], show["version"].id
    folder = engine.new_preview_folder(version)
    (folder / "main.mp4").write_bytes(b"movie")
    settings = {"start_frame": 1001, "end_frame": 1010}
    engine.record_preview(version, folder, [("review", folder / "main.mp4")], settings=settings)
    review = engine.send_to_review(version)
    engine.add_review_note(review.id, "Hold it", media=0, media_frame=2, media_frame_to=4)
    drawn = {"id": "s", "tool": "pen", "colour": "#ff0000", "width": 0.01, "points": [[0, 0]]}
    engine.add_review_note(review.id, media=0, media_frame=6, strokes=[drawn])
    _, out, _ = _as(show, "jane", capsys, "show", version)
    assert out.splitlines()[1:] == [
        "  [ ] 1003-1005  john: Hold it",
        "  [ ] 1007  john: (a drawing)",
    ]


def test_review_takes_a_scene_file_without_the_project(show, capsys):
    scene = show["root"] / show["version"].body["scene_path"]
    show["login"]["login"] = "john"
    code, out, err = _run(capsys, "review", "send", scene)
    assert (code, out) == (0, "anim_Animation_main work version v001: In review\n"), err
