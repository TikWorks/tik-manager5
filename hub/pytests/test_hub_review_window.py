"""The review window (TM5-200): a reviewer steps through what was sent frame by frame,
draws, writes notes tied to the frame shown and decides Approve or Retake.

A movie's frames are faked: ``media.extract_frames`` writes a small JPEG per frame, whose
red says which frame it is."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QLabel

from tik_manager5 import media
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine.tasks import task_status
from tik_manager5_hub.views.details_parts import FoldSection

#: The fake movie: 60 frames shown as scene frames 1001 to 1060, at 24 a second.
FRAMES = 60
FIRST = 1001
LEFT = Qt.MouseButton.LeftButton


def _red(frame: int) -> int:
    return frame * 4


class Pulls(list):
    #: Where the movie really ends; ffmpeg counted ``FRAMES`` packets in it.
    movie_end = FRAMES


@pytest.fixture
def pulls(monkeypatch):
    """ffmpeg faked: ``(start, count)`` of each pull of a movie's frames."""
    calls = Pulls()

    def extract(_movie, folder, start, count, **_options):
        calls.append((start, count))
        Path(folder).mkdir(parents=True, exist_ok=True)
        paths = []
        for frame in range(start, min(start + count, calls.movie_end)):
            image = QImage(64, 36, QImage.Format.Format_RGB32)
            image.fill(QColor(_red(frame), 40, 40))
            path = Path(folder) / f"{frame:06d}.jpg"
            assert image.save(str(path), "JPG", 100)
            paths.append(str(path))
        return paths

    monkeypatch.setattr(media, "extract_frames", extract)
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: "ffmpeg")
    monkeypatch.setattr(media, "probe", lambda path, ffmpeg=None, timeout=30: (FRAMES, 24.0))
    return calls


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window


@pytest.fixture
def jane(project):
    """Jane Doe sends versions from another machine: her own engine on the same project."""
    root, info = project
    arda = Engine.open(root, Principal("arda", "Arda Kutlu", "user"), host="ws-arda")
    person = arda.create_principal(info["project_id"], "Jane Doe", "user", "")
    return Engine.open(root, Principal(person.id, "Jane Doe", "user"), host="ws-jane")


def _latest(engine, work_id) -> str:
    """The id of a work's newest work version."""
    return max(engine.children(work_id, "work_version"), key=lambda v: v.body["number"]).id


def _preview(engine, version_id, *names: str, frames: int = FRAMES) -> list[Path]:
    """Record a preview of ``names`` (movies or stills) on a version; their paths."""
    folder = Path(engine.new_preview_folder(version_id))
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for number, name in enumerate(names or ("shot_review.mp4",)):
        path = folder / name
        if path.suffix == ".png":
            image = QImage(320, 180, QImage.Format.Format_RGB32)
            image.fill(QColor(_red(number), 80, 96))
            assert image.save(str(path))
        else:  # each movie has its own hash, and so its own folder in the frame cache
            path.write_bytes(uuid.uuid4().bytes)
        files.append(path)
    settings = {"start_frame": FIRST, "end_frame": FIRST + frames - 1}
    engine.record_preview(version_id, folder, [("review", p) for p in files], settings=settings)
    return files


def _stroke(**changes) -> dict:
    stroke = {"id": "s1", "tool": "pen", "colour": "#3e63dd", "width": 0.01}
    return {**stroke, "points": [[0.25, 0.5], [0.75, 0.5]], **changes}


@pytest.fixture
def sent(opened, jane, project, pulls) -> dict[str, str]:
    """Two versions Jane sent today, each with a movie: the Hero model, then the anim."""
    info = project[1]
    model = _latest(jane, info["hero_model_work_id"])
    anim = _latest(jane, info["anim_work_id"])
    out = {"model": model, "anim": anim}
    for name, version_id in list(out.items()):
        _preview(jane, version_id)
        out[f"{name}_review"] = jane.send_to_review(version_id, f"look at the {name}").id
    opened.refresh()
    opened.settle()
    assert {row["version_id"] for row in opened.tree_panel.queue} == {anim, model}
    return out


def _open(opened, ids, start=None, note=None):
    """Open the review window as the tree and the details panel do, and let it read."""
    opened.open_review(ids, start, note)
    opened.settle()
    return opened.review_window


def _reviews(jane, version_id) -> list[dict]:
    jane.refresh()
    return jane.reviews_of(version_id)


def _draw(window, qtbot) -> dict:
    """Drag the pen across the middle of the picture; the stroke it made."""
    qtbot.waitUntil(lambda: window.canvas.picture_rect().width() > 200)
    box = window.canvas.picture_rect()
    start = QPoint(round(box.left() + box.width() * 0.25), round(box.center().y()))
    end = QPoint(round(box.left() + box.width() * 0.75), round(box.center().y()))
    QTest.mousePress(window.canvas, LEFT, pos=start)
    QTest.mouseMove(window.canvas, end)
    QTest.mouseRelease(window.canvas, LEFT, pos=end)
    return window.canvas.strokes()[-1]


def _shown_red(window) -> int:
    """The red of the picture on the canvas: which frame it is."""
    return window.canvas.burned().pixelColor(5, 5).red()


def _texts(widget) -> list[str]:
    return [w.text() for w in widget.findChildren(QLabel) if not w.isHidden() and w.text()]


def _note_row(window, note_id):
    return window.notes_area.widget().findChild(object, f"review_note:{note_id}")


def test_window_opens_on_the_first_row_and_lists_its_notes(opened, jane, sent):
    whole = jane.add_review_note(sent["anim_review"], "Good energy overall")
    framed = jane.add_review_note(sent["anim_review"], "Foot slides", media=0, media_frame=12)
    jane.add_review_note(sent["anim_review"], "I will fix it", reply_to=framed.id)
    window = _open(opened, [sent["anim"], sent["model"]])

    assert window.windowTitle() == "Review"
    assert window.parent() is opened and window.isWindow() and window.isVisible()
    assert window.version_id == sent["anim"]
    assert window.queue.currentRow() == 0 and window.count_label.text() == "1 of 2"
    (anim, word), (model, _word) = window.queue_rows()
    assert anim.startswith(
        opened.api.call("records.label", record_id=jane.get(sent["anim"]).parent_id)["label"]
    )
    assert anim.endswith(f"v{jane.get(sent['anim']).body['number']:03d}")
    assert word == "In review" and model != anim
    # Its notes: the one on the whole version, then by frame, each with who wrote it.
    assert window.note_ids() == [whole.id, framed.id]
    texts = _texts(window.notes_area.widget())
    assert "Good energy overall" in texts and "Foot slides" in texts
    assert "Jane Doe \u00b7 f1013" in texts and "Jane Doe: I will fix it" in texts
    assert window.notes_title.text() == anim.replace(anim.rsplit(" ", 1)[0], "Notes on")
    assert "look at the anim" in window.decision_label.text()
    # The first frame is on the canvas, under its scene number, and the noted frame ticked.
    assert window.shown_frame() == 0 and window.frame_label.text() == "1001"
    assert window.range_label.text() == "of 1001 to 1060 \u00b7 24 fps"
    assert window.bar.ticks() == [12] and window.bar.maximum() == FRAMES - 1
    assert window.canvas.has_image() and not window.busy.is_busy()
    assert not window.cameras.isVisible() and not window.ffmpeg_row.isVisible()


def test_right_key_steps_one_frame_and_the_label_follows(opened, sent, pulls):
    window = _open(opened, [sent["anim"]])
    assert pulls == [(0, 36)]
    QTest.keyClick(window, Qt.Key.Key_Right)
    assert window.shown_frame() == 1 and window.frame_label.text() == "1002"
    assert abs(_shown_red(window) - _red(1)) <= 3 and window.bar.value() == 1
    QTest.keyClick(window, Qt.Key.Key_Right)
    QTest.keyClick(window, Qt.Key.Key_Left)
    assert window.shown_frame() == 1
    # A frame that is not pulled yet: the nearest one shows under its own number, with
    # the busy line, until the pull lands.
    QTest.keyClick(window, Qt.Key.Key_End)
    assert window.bar.value() == FRAMES - 1
    assert window.shown_frame() == 35 and window.frame_label.text() == "1036"
    assert abs(_shown_red(window) - _red(35)) <= 3
    assert window.busy.is_busy()
    opened.settle()
    assert window.shown_frame() == FRAMES - 1 and window.frame_label.text() == "1060"
    assert abs(_shown_red(window) - _red(FRAMES - 1)) <= 3
    assert not window.busy.is_busy()
    QTest.keyClick(window, Qt.Key.Key_Right)  # the end
    assert window.shown_frame() == FRAMES - 1
    QTest.keyClick(window, Qt.Key.Key_Home)
    assert window.shown_frame() == 0 and window.frame_label.text() == "1001"


def test_a_movie_shorter_than_it_says_ends_on_its_last_frame(opened, sent, pulls):
    """A movie cut without encoding it again has fewer frames than were counted: End
    lands on the last one there is, under its own number."""
    pulls.movie_end = 50
    window = _open(opened, [sent["anim"]])
    QTest.keyClick(window, Qt.Key.Key_End)
    assert window.bar.value() == FRAMES - 1 and window.frame_label.text() == "1036"
    opened.settle()
    assert window.shown_frame() == 49 and window.frame_label.text() == "1050"
    assert abs(_shown_red(window) - _red(49)) <= 3
    assert window.bar.maximum() == 49 and window.bar.value() == 49
    assert window.range_label.text() == "of 1001 to 1050 \u00b7 24 fps"
    assert not window.busy.is_busy() and window.status_text.text() == ""
    QTest.keyClick(window, Qt.Key.Key_Right)
    opened.settle()
    assert window.shown_frame() == 49


def test_space_plays_and_stops(opened, sent, qtbot):
    window = _open(opened, [sent["anim"]])
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert window.is_playing() and window.play_button.text() == "Stop"
    qtbot.waitUntil(lambda: (window.shown_frame() or 0) >= 3)
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert not window.is_playing() and window.play_button.text() == "Play"
    at = window.shown_frame()
    assert window.frame_label.text() == str(FIRST + at)
    # It plays through the frames that were not pulled yet, to the end, and stops there.
    window.bar.moved.emit(FRAMES - 8)  # a click on the frame bar
    opened.settle()
    assert window.shown_frame() == FRAMES - 8
    QTest.keyClick(window, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: not window.is_playing(), timeout=20000)
    assert window.shown_frame() == FRAMES - 1


def test_ctrl_enter_saves_a_note_on_the_shown_frame_with_drawing_and_picture(
    opened, jane, sent, qtbot, monkeypatch
):
    window = _open(opened, [sent["anim"]])
    sent_paths, real = [], opened.api.call

    def spying(method, **params):
        if method == "reviews.note":
            sent_paths.append(params.get("image_path"))
            assert os.path.isfile(params["image_path"])
        return real(method, **params)

    monkeypatch.setattr(opened.api, "call", spying)
    for _ in range(5):
        QTest.keyClick(window, Qt.Key.Key_Right)
    drawn = _draw(window, qtbot)
    window.note_box.setPlainText("Push the arc out")
    QTest.keyClick(window.note_box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    opened.settle()

    (review,) = _reviews(jane, sent["anim"])
    (note,) = review["notes"]
    assert note["text"] == "Push the arc out"
    assert (note["media"], note["media_frame"], note["frame"]) == (0, 5, 1006)
    assert note["strokes"] == [drawn]
    # Its picture is the frame at its own size with the drawing on it; the one sent is gone.
    burned = QImage(note["image"])
    assert (burned.width(), burned.height()) == (64, 36)
    assert burned.pixelColor(32, 18).red() > 90 and burned.pixelColor(32, 4).red() < 40
    assert len(sent_paths) == 1 and not os.path.exists(sent_paths[0])
    assert Path(sent_paths[0]).parent != Path(note["image"]).parent
    # The window shows it: the box is empty again, the note is listed and its frame ticked.
    assert window.note_box.toPlainText() == ""
    assert window.note_ids() == [note["id"]] and window.bar.ticks() == [5]
    assert window.canvas.strokes() == [] and window.canvas.shown_strokes() == [drawn]
    assert window.status_text.text() == ""


def test_what_was_typed_stays_when_saving_fails(opened, sent, monkeypatch):
    window = _open(opened, [sent["anim"]])
    real = opened.api.call

    def failing(method, **params):
        if method == "reviews.note":
            raise OSError("the share is gone")
        return real(method, **params)

    monkeypatch.setattr(opened.api, "call", failing)
    window.note_box.setPlainText("Push the arc out")
    QTest.keyClick(window.note_box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    opened.settle()
    assert window.note_box.toPlainText() == "Push the arc out"
    assert window.status_text.text() == "Could not save the note: the share is gone"
    assert window.status_text.property("role") == "danger" and not window.status_text.isHidden()
    assert window.note_ids() == []


def test_a_drawing_stays_with_its_frame_until_it_is_saved(opened, sent, qtbot):
    window = _open(opened, [sent["anim"], sent["model"]])
    drawn = _draw(window, qtbot)
    QTest.keyClick(window, Qt.Key.Key_Right)
    assert window.canvas.strokes() == []
    QTest.keyClick(window, Qt.Key.Key_Left)
    assert window.canvas.strokes() == [drawn]
    # Another version and back: it is still on its frame.
    window.next()
    opened.settle()
    assert window.canvas.strokes() == []
    window.previous()
    opened.settle()
    assert window.shown_frame() == 0 and window.canvas.strokes() == [drawn]
    # Ctrl+Z takes back the last stroke; the tools and colours are the canvas's.
    window.tool_buttons["box"].click()
    window.swatches[3].click()
    box = _draw(window, qtbot)
    assert (box["tool"], box["colour"]) == ("box", window.canvas.COLOURS[3])
    QTest.keyClick(window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert window.canvas.strokes() == [drawn]


def test_clicking_a_note_jumps_to_its_frame_and_shows_its_drawing(opened, jane, sent, qtbot):
    review = sent["anim_review"]
    early = jane.add_review_note(review, "Hip pops", media=0, media_frame=3)
    late = jane.add_review_note(review, "", media=0, media_frame=50, strokes=[_stroke()])
    window = _open(opened, [sent["anim"]])
    assert window.note_ids() == [early.id, late.id] and window.bar.ticks() == [3, 50]
    row = _note_row(window, late.id)
    qtbot.waitUntil(lambda: row.height() > 10)
    QTest.mouseClick(row, LEFT, pos=QPoint(row.width() - 8, row.height() - 4))
    opened.settle()
    assert window.shown_frame() == 50 and window.frame_label.text() == "1051"
    assert abs(_shown_red(window) - _red(50)) <= 3
    assert window.canvas.shown_strokes() == [_stroke()] and window.canvas.strokes() == []
    assert row.picked and not _note_row(window, early.id).picked
    # Up and Down move between the notes; a frame step leaves the note and its drawing.
    QTest.keyClick(window, Qt.Key.Key_Up)
    assert window.shown_frame() == 3 and _note_row(window, early.id).picked
    assert window.canvas.shown_strokes() == []
    QTest.keyClick(window, Qt.Key.Key_Down)
    assert window.shown_frame() == 50 and window.canvas.shown_strokes() == [_stroke()]
    QTest.keyClick(window, Qt.Key.Key_Left)
    assert window.shown_frame() == 49 and window.canvas.shown_strokes() == []
    assert not row.picked


def test_the_window_opens_at_the_note_asked_for(opened, jane, sent):
    note = jane.add_review_note(sent["model_review"], "Collar", media=0, media_frame=41)
    window = _open(opened, [sent["model"]], sent["model"], note.id)
    assert window.version_id == sent["model"]
    assert window.shown_frame() == 41 and _note_row(window, note.id).picked
    # A note that is not there (deleted meanwhile) opens the version all the same.
    window.close()
    window = _open(opened, [sent["model"]], sent["model"], "no-such-note")
    assert window.shown_frame() == 0


def test_a_second_request_moves_the_window_that_is_open(opened, jane, sent):
    note = jane.add_review_note(sent["model_review"], "Collar", media=0, media_frame=20)
    window = _open(opened, [sent["anim"], sent["model"]])
    opened.details.review_requested.emit(sent["model"], note.id)
    opened.settle()
    assert opened.review_window is window
    assert window.version_ids == [sent["anim"], sent["model"]]
    assert window.version_id == sent["model"] and window.shown_frame() == 20
    # N and P move through the queue.
    QTest.keyClick(window, Qt.Key.Key_P)
    opened.settle()
    assert window.version_id == sent["anim"] and window.count_label.text() == "1 of 2"
    QTest.keyClick(window, Qt.Key.Key_P)
    QTest.keyClick(window, Qt.Key.Key_N)
    opened.settle()
    assert window.version_id == sent["model"] and window.shown_frame() == 0
    # Closed, the next request makes a new one.
    window.close()
    assert opened.review_window is None
    assert _open(opened, [sent["anim"]]).version_ids == [sent["anim"]]


def test_approve_moves_to_the_next_row(opened, jane, sent, project):
    window = _open(opened, [sent["anim"], sent["model"]])
    assert window.approve_button.isEnabled() and window.retake_button.isEnabled()
    assert window.task_done.isVisible() and not window.task_done.isChecked()
    window.line.setText("Lovely")
    window.approve_button.click()
    opened.settle()
    (review,) = _reviews(jane, sent["anim"])
    assert review["state"] == "approved" and review["decision"]["note"] == "Lovely"
    assert task_status(jane.index, project[1]["anim_task_id"]) != "done"
    assert window.version_id == sent["model"] and window.line.text() == ""
    assert [word for _what, word in window.queue_rows()] == ["Approved", "In review"]
    assert window.status_text.text() == ""
    # The rest of the hub follows: To review lists what is left.
    assert [row["version_id"] for row in opened.tree_panel.queue] == [sent["model"]]

    window.approve_button.click()
    opened.settle()
    assert _reviews(jane, sent["model"])[0]["state"] == "approved"
    assert window.isVisible() and window.version_id == sent["model"]
    assert window.status_text.text() == "Nothing left to review."
    assert [word for _what, word in window.queue_rows()] == ["Approved", "Approved"]
    assert opened.tree_panel.queue == []


def test_an_approval_that_could_not_promote_says_so(opened, sent, monkeypatch):
    """``reviews.decide`` says when the reviewer may not promote what they approved."""
    window = _open(opened, [sent["anim"]])
    real = opened.api.call

    def not_promoting(method, **params):
        answer = real(method, **params)
        return {**answer, "promotion": "not_promoted"} if method == "reviews.decide" else answer

    monkeypatch.setattr(opened.api, "call", not_promoting)
    window.approve_button.click()
    opened.settle()
    assert window.status_text.text() == (
        "Not promoted: you may not promote here, or the version is not at the studio yet. "
        "Nothing left to review."
    )
    assert window.status_text.property("role") == "muted"


def test_task_done_tick_marks_the_task_done(opened, jane, sent, project):
    window = _open(opened, [sent["anim"]])
    window.task_done.setChecked(True)
    window.approve_button.click()
    opened.settle()
    jane.refresh()
    assert task_status(jane.index, project[1]["anim_task_id"]) == "done"
    assert not window.task_done.isChecked()  # off each time


def test_retake_without_a_reason_says_what_to_change(opened, jane, sent):
    window = _open(opened, [sent["anim"], sent["model"]])
    window.retake_button.click()
    opened.settle()
    assert window.problem_label.text() == "Say what to change."
    assert not window.problem_label.isHidden()
    assert window.problem_label.property("role") == "danger"
    assert window.version_id == sent["anim"] and window.retake_button.isEnabled()
    assert _reviews(jane, sent["anim"])[0]["state"] == "in_review"
    # With a line it is a retake, and the window moves on.
    window.line.setText("Tighten the landing")
    window.retake_button.click()
    opened.settle()
    review = _reviews(jane, sent["anim"])[0]
    assert review["state"] == "retake" and review["decision"]["note"] == "Tighten the landing"
    assert window.version_id == sent["model"] and window.problem_label.isHidden()
    assert window.queue_rows()[0][1] == "Retake"


def test_missing_movie_says_so_and_notes_still_work(opened, jane, sent, project):
    movie = Path(_reviews(jane, sent["anim"])[0]["media"][0]["abs_path"])
    movie.unlink()
    window = _open(opened, [sent["anim"]])
    assert window.canvas.message() == "The preview file is missing."
    assert not window.canvas.has_image() and not window.ffmpeg_row.isVisible()
    assert window.shown_frame() is None and window.frame_label.text() == ""
    assert not window.bar.isEnabled() and not window.busy.is_busy()
    window.note_box.setPlainText("Cannot see it, but the timing was off")
    QTest.keyClick(window.note_box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    opened.settle()
    (note,) = _reviews(jane, sent["anim"])[0]["notes"]
    assert (note["media"], note["media_frame"], note["frame"]) == (0, None, None)
    assert window.note_ids() == [note["id"]] and window.note_box.toPlainText() == ""
    assert window.approve_button.isEnabled()


def test_no_ffmpeg_shows_stills_and_the_settings_link(opened, jane, sent, project, monkeypatch):
    still = _latest(jane, project[1]["layout_work_id"])
    _preview(jane, still, "frame.png")
    jane.send_to_review(still)
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: None)
    asked = []
    monkeypatch.setattr(opened, "open_settings", lambda page="": asked.append(page))
    window = _open(opened, [sent["anim"], still])
    # A movie: its thumbnail stands in, as a still, and the line says why.
    assert not window.ffmpeg_row.isHidden()
    assert "ffmpeg was not found" in _texts(window.ffmpeg_row)
    assert window.canvas.has_image() and window.shown_frame() is None
    assert window.frame_label.text() == "" and not window.bar.isEnabled()
    window.ffmpeg_link.click()
    opened.settle()
    assert asked == ["project/preview"]
    window.note_box.setPlainText("Timing")
    QTest.keyClick(window.note_box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    opened.settle()
    (note,) = _reviews(jane, sent["anim"])[0]["notes"]
    assert (note["media"], note["media_frame"]) == (0, None)
    # A still Qt can read is shown as it is, with nothing to say about ffmpeg.
    window.next()
    opened.settle()
    assert window.version_id == still and window.ffmpeg_row.isHidden()
    assert window.canvas.burned().size().toTuple() == (320, 180)
    assert window.canvas.burned().pixelColor(5, 5).name() == "#005060"
    assert window.shown_frame() is None and not window.bar.isEnabled()


def test_an_image_sequence_is_stepped_through_as_it_is(opened, jane, project, monkeypatch):
    """Qt reads its files: no ffmpeg, no cache, and a note is on the frame shown."""
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: None)
    version = _latest(jane, project[1]["layout_work_id"])
    _preview(jane, version, "cam.1001.png", "cam.1002.png", "cam.1003.png", frames=3)
    review = jane.send_to_review(version)
    window = _open(opened, [version])
    assert window.ffmpeg_row.isHidden() and window.bar.maximum() == 2
    assert window.shown_frame() == 0 and window.frame_label.text() == "1001"
    assert window.range_label.text() == "of 1001 to 1003"
    QTest.keyClick(window, Qt.Key.Key_End)
    assert window.shown_frame() == 2 and window.frame_label.text() == "1003"
    assert _shown_red(window) == _red(2) and not window.busy.is_busy()
    window.note_box.setPlainText("Horizon tilts")
    QTest.keyClick(window.note_box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    opened.settle()
    jane.refresh()
    (note,) = jane.reviews_of(version)[0]["notes"]
    assert note["review_id"] == review.id
    assert (note["media"], note["media_frame"], note["frame"]) == (0, 2, 1003)


def test_buttons_disabled_without_the_right(opened, project, pulls, tmp_path):
    """Nobody approves their own version (the setting ``review.self_approve`` is off)."""
    source = tmp_path / "mine.ma"
    source.write_text("mine")
    made = opened.api.call(
        "works.create_from_file",
        category_id=project[1]["anim_category_id"],
        name="mine",
        file_path=str(source),
    )
    own = made["work_version"]["id"]
    opened.api.call("reviews.send", version_id=own)
    window = _open(opened, [own])
    for button in (window.approve_button, window.retake_button):
        assert not button.isEnabled()
        assert button.toolTip() == "You cannot approve your own version."
    assert not window.line.isEnabled() and not window.task_done.isVisible()
    assert window.note_box.isEnabled()  # a note is still theirs to write
    # A version that is not in review has nothing to decide.
    opened.api.call("reviews.withdraw", version_id=own)
    window.show_version(own)
    opened.settle()
    assert window.approve_button.toolTip() == "This version is not in review."
    assert not window.approve_button.isEnabled()


def test_several_cameras_show_a_menu_and_notes_keep_their_media(opened, jane, project, pulls):
    version = _latest(jane, project[1]["layout_work_id"])
    _preview(jane, version, "camA.mp4", "camB.mp4")
    review = jane.send_to_review(version)
    on_a = jane.add_review_note(review.id, "On A", media=0, media_frame=7)
    window = _open(opened, [version])
    assert window.cameras.isVisible()
    assert [window.cameras.itemText(i) for i in range(window.cameras.count())] == ["camA", "camB"]
    assert window.bar.ticks() == [7]
    window.cameras.setCurrentIndex(1)
    window.cameras.activated.emit(1)
    opened.settle()
    assert window.shown_frame() == 0 and window.bar.ticks() == []
    QTest.keyClick(window, Qt.Key.Key_Right)
    window.note_box.setPlainText("On B")
    QTest.keyClick(window.note_box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    opened.settle()
    notes = {n["text"]: n for n in _reviews(jane, version)[0]["notes"]}
    assert (notes["On B"]["media"], notes["On B"]["media_frame"]) == (1, 1)
    assert window.bar.ticks() == [1]
    # A note of the other camera takes the picture there.
    window.go_to_note(on_a.id)
    opened.settle()
    assert window.cameras.currentIndex() == 0 and window.shown_frame() == 7
    assert window.bar.ticks() == [7]


def test_earlier_versions_open_notes_are_folded_under_their_version(opened, jane, project, pulls):
    work = project[1]["hero_model_work_id"]
    versions = sorted(jane.children(work, "work_version"), key=lambda v: v.body["number"])
    earlier, latest = versions[-2], versions[-1]
    _preview(jane, earlier.id)
    first = jane.send_to_review(earlier.id)
    answered = jane.add_review_note(first.id, "Scale is off")
    left = jane.add_review_note(first.id, "Collar clips", media=0, media_frame=30)
    jane.resolve_review_notes([answered.id], latest.id)
    jane.decide_review(earlier.id, "retake")
    _preview(jane, latest.id)
    jane.send_to_review(latest.id)
    window = _open(opened, [latest.id])
    # Only what is still open comes along, under a fold that starts closed.
    assert window.note_ids() == [left.id]
    (fold,) = window.notes_area.widget().findChildren(FoldSection)
    said = f"From v{earlier.body['number']:03d}"
    assert said in _texts(fold.header) and fold.summary_text() == "1 open"
    assert not fold.is_open()
    # Picked, it opens, and the picture goes to the same scene frame of this version.
    window.go_to_note(left.id)
    opened.settle()
    assert fold.is_open() and window.shown_frame() == 30
    assert window.bar.ticks() == []  # the bar ticks this review's own notes


def test_ticks_and_deleting_write_and_the_hub_follows(opened, jane, sent, project, qtbot):
    info = project[1]
    note = jane.add_review_note(sent["model_review"], "Collar clips")
    other = jane.add_review_note(sent["model_review"], "Typo")
    opened.reveal(info["hero_model_category_id"], info["hero_model_work_id"], sent["model"])
    opened.settle()
    block = opened.details.review_block
    assert not block.findChild(QCheckBox, f"review_tick:{note.id}").isChecked()
    window = _open(opened, [sent["model"]])
    tick = window.notes_area.widget().findChild(QCheckBox, f"review_tick:{note.id}")
    tick.click()
    opened.settle()
    notes = {n["id"]: n for n in _reviews(jane, sent["model"])[0]["notes"]}
    assert notes[note.id]["resolved"] and not notes[other.id]["resolved"]
    assert opened.details.review_block.findChild(QCheckBox, f"review_tick:{note.id}").isChecked()
    # Delete is on a note's menu.
    menu = window._note_menu(other.id)
    assert [a.text() for a in menu.actions()] == ["Delete note"]
    menu.actions()[0].trigger()
    opened.settle()
    assert [n["id"] for n in _reviews(jane, sent["model"])[0]["notes"]] == [note.id]
    assert window.note_ids() == [note.id]
    assert opened.details.review_block.findChild(QCheckBox, f"review_tick:{other.id}") is None


def test_the_window_closes_with_its_project(opened, sent):
    window = _open(opened, [sent["anim"]])
    assert opened.review_window is window
    opened.close_project()
    assert opened.review_window is None


def test_review_modules_load_only_with_the_window():
    """Nothing of the review window is imported when the hub starts."""
    code = (
        "import sys, tik_manager5_hub.main_window\n"
        "names = ('review_window', 'draw_canvas', 'review_frames')\n"
        "print([n for n in names if any(m.endswith('.' + n) for m in sys.modules)])"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "[]"
