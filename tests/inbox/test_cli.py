"""``tik inbox`` on a studio machine, and ``tik seat`` before any seat is joined."""

from __future__ import annotations

import json

from tests.seat_world import UploadedFile
from tik_manager5.cli import main
from tik_manager5.inbox import SubmittedFile, submit
from tik_manager5.workflows import Condition, Step, Workflow, library_for


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _submission(studio, tmp_path, text):
    seat = studio.seat_engine()
    work = seat.create_work(studio.category(studio.anim).id, "jane", "blender")
    scene = tmp_path / "jane.blend"
    scene.write_text("shot")
    wv = seat.new_work_version(work.id, UploadedFile(scene))
    cache = tmp_path / "jane.abc"
    cache.write_text(text)
    return submit(seat, wv.id, [SubmittedFile("cache", cache)], "cache", service=studio.engine)


def test_inbox_show_validate_failure_and_reject(studio, tmp_path, capsys, plugin_dir):
    sub = _submission(studio, tmp_path, "a BAD cache")
    code, out, _ = _run(capsys, "inbox", "list", studio.root, "--json")
    assert code == 0 and json.loads(out)["submissions"][0]["state"] == "quarantined"
    code, out, _ = _run(capsys, "inbox", "show", studio.root, sub.id[:20])
    assert code == 0 and "Jane Doe" in out and "cache: jane.abc" in out
    code, out, _ = _run(
        capsys,
        "inbox",
        "validate",
        studio.root,
        sub.id,
        "--plugins",
        plugin_dir,
        "--no-entry-points",
    )
    assert code == 1 and "says BAD" in out and "stays quarantined" in out
    code, out, _ = _run(capsys, "inbox", "show", studio.root, sub.id)
    assert "validation: failed" in out
    code, _out, err = _run(capsys, "inbox", "accept", studio.root, sub.id)
    assert code == 1 and "validate it before" in err
    code, out, _ = _run(capsys, "inbox", "reject", studio.root, sub.id, "--reason", "Bad words")
    assert code == 0 and "Rejected" in out
    code, out, _ = _run(capsys, "inbox", "list", studio.root, "--state", "rejected")
    assert sub.id[:18] in out
    code, out, _ = _run(capsys, "inbox", "list", studio.root, "--state", "live")
    assert "empty" in out
    code, _out, err = _run(capsys, "inbox", "show", studio.root, "nope")
    assert code == 1 and "no submission" in err


def test_validate_says_once_that_a_step_was_skipped(studio, tmp_path, capsys, plugin_dir):
    never = Condition("metadata", "stage", "equals", "final")
    steps = (
        Step("cache", "cache", "extractor"),
        Step("words", "no_bad_words", "validator", when=never),
    )
    library_for(studio.engine).write(Workflow("anim", steps))
    studio.engine.set_metadata(studio.project.id, "publish_workflow", "anim")
    studio.engine.set_metadata(studio.project.id, "stage", "blocking")
    sub = _submission(studio, tmp_path, "a good cache")
    args = ["inbox", "validate", studio.root, sub.id, "--plugins", plugin_dir]
    code, out, _ = _run(capsys, *args, "--no-entry-points")
    assert code == 0, out
    assert '  words: skipped: metadata stage is "blocking".' in out.splitlines()


def test_seat_commands_need_a_joined_seat(capsys, tmp_path):
    code, _out, err = _run(capsys, "seat", "status")
    assert code == 1 and "joined no seat" in err
    code, _out, err = _run(capsys, "seat", "join", "hello")
    assert code == 1 and "not a Tik invitation" in err
