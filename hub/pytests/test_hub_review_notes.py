"""A version's review in the hub (TM5-200): the quiet words on its row and the Review block
in the details panel, where the artist reads the notes, ticks them and answers."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QFont, QImage, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyleOptionViewItem,
)

from tik_manager5.engine import Engine, Principal
from tik_manager5_hub import theme
from tik_manager5_hub.api import HubError


@pytest.fixture
def shown(window, project):
    """The hub on the sample's Hero model work, its newest version picked."""
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["hero_model_category_id"], info["hero_model_work_id"])
    window.settle()
    assert window.works_panel.selected_version()["id"] == info["hero_model_latest"]
    return window


@pytest.fixture
def jane(project):
    """Jane Doe reviews on another machine: her own engine on the same project."""
    root, info = project
    arda = Engine.open(root, Principal("arda", "Arda Kutlu", "user"), host="ws-arda")
    person = arda.create_principal(info["project_id"], "Jane Doe", "user", "")
    return Engine.open(root, Principal(person.id, "Jane Doe", "user"), host="ws-jane")


@pytest.fixture
def note_png(tmp_path):
    path = tmp_path / "drawn.png"
    image = QImage(320, 180, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    assert image.save(str(path))
    return path


def _version_id(window) -> str:
    return window.works_panel.selected_version()["id"]


def _reload(window) -> None:
    window.refresh_versions()
    window.settle()


def _retake(window, jane, *texts, note="tighten the landing", image=None) -> list[str]:
    """Send the shown version, then Jane asks for a retake with a note per text."""
    vid = _version_id(window)
    review = window.api.call("reviews.send", version_id=vid)["review"]
    notes = [jane.add_review_note(review["id"], text, image=image).id for text in texts]
    jane.decide_review(vid, "retake", note)
    _reload(window)
    return notes


def _block(window):
    return window.details.review_block


def _texts(widget) -> list[str]:
    return [w.text() for w in widget.findChildren(QLabel) if w.isVisibleTo(widget) and w.text()]


def _tick(window, note_id) -> QCheckBox:
    return _block(window).findChild(QCheckBox, f"review_tick:{note_id}")


def _reply(window, note_id) -> QLineEdit:
    return _block(window).findChild(QLineEdit, f"review_reply:{note_id}")


def _open_notes(window) -> int:
    return window.works_panel.selected_version()["review"]["open_notes"]


class _Recorder(QPainter):
    """Paints, and keeps every text drawn as ``(text, rect, colour)``."""

    def __init__(self, device):
        super().__init__(device)
        self.drawn: list[tuple[str, QRect, str]] = []

    def drawText(self, rect, flags, text):  # noqa: N802 - Qt's name
        self.drawn.append((text, QRect(rect), self.pen().color().name().lower()))
        super().drawText(rect, flags, text)


def _row_texts(window, width=460):
    """What the version row's delegate draws in a row ``width`` wide."""
    view = window.works_panel.versions
    option = QStyleOptionViewItem()
    option.font = QFont(view.font())
    index = view.currentIndex()
    option.rect = QRect(QPoint(0, 0), view.itemDelegate().sizeHint(option, index))
    option.rect.setWidth(width)
    image = QImage(option.rect.size(), QImage.Format.Format_ARGB32)
    painter = _Recorder(image)
    view.itemDelegate().paint(painter, option, index)
    painter.end()
    # Without the number in the thumbnail's place while the image loads.
    return [d for d in painter.drawn if d[1].left() > view.itemDelegate().thumb_w]


@pytest.mark.parametrize("compact", [False, True])
def test_version_row_shows_the_review_words(shown, jane, compact):
    shown.works_panel.set_compact(compact)
    before = _row_texts(shown)
    _retake(shown, jane, "Foot slides", "Elbow pops")
    after = _row_texts(shown)
    text, rect, colour = next(d for d in after if d[0] == "↩ 2 notes")
    assert colour == theme.current()["task_retake"].lower()
    assert rect.right() <= 460 - 10
    # What was there keeps its place, and the words are not drawn over it.
    rest = [d for d in after if d[0] != "↩ 2 notes"]
    assert [(r.topLeft()) for _t, r, _c in rest] == [r.topLeft() for _t, r, _c in before]
    assert not any(r.intersects(rect) for _t, r, _c in rest)


def test_a_version_never_sent_has_no_words(shown):
    vid = _version_id(shown)
    before = [d[0] for d in _row_texts(shown)]
    shown.api.call("reviews.send", version_id=vid)
    _reload(shown)
    assert [d[0] for d in _row_texts(shown) if d[0] not in before] == ["In review"]
    shown.api.call("reviews.withdraw", version_id=vid)
    _reload(shown)
    assert [d[0] for d in _row_texts(shown)] == before


def test_no_block_for_a_version_never_sent(shown):
    assert _block(shown) is None
    assert shown.details.findChild(QPushButton, "review_open") is None


def test_review_block_lists_notes_and_ticks_write_resolved(shown, jane):
    first, second = _retake(shown, jane, "Foot slides", "Elbow pops")
    texts = _texts(_block(shown))
    assert "Jane Doe · Retake · tighten the landing" in texts
    assert texts.index("Foot slides") < texts.index("Elbow pops")
    tick = _tick(shown, first)
    assert tick.isEnabled() and not tick.isChecked() and _open_notes(shown) == 2
    tick.click()
    shown.settle()
    assert _tick(shown, first).isChecked() and not _tick(shown, second).isChecked()
    assert _open_notes(shown) == 1  # the row's words follow
    jane.refresh()
    assert jane.index.value(first, "resolved") == {"by": None}
    _tick(shown, first).click()  # and back
    shown.settle()
    assert not _tick(shown, first).isChecked() and _open_notes(shown) == 2


class _Film(QObject):
    """Every picture of the details panel that reaches the screen, repeats left out."""

    def __init__(self, window):
        super().__init__(window)
        self.window, self.frames, self._busy = window, [], False
        self.shoot()
        QApplication.instance().installEventFilter(self)

    def shoot(self):
        window, details = self.window, self.window.details
        at = details.mapTo(window, QPoint(0, 0))
        size = (details.width(), details.height())
        image = window.screen().grabWindow(window.winId(), at.x(), at.y(), *size).toImage()
        if not self.frames or image != self.frames[-1]:
            self.frames.append(image)

    def eventFilter(self, watched, event):  # noqa: N802 - Qt's name
        if watched is not self.window or event.type() != QEvent.Type.UpdateRequest or self._busy:
            return False
        self._busy = True
        QApplication.sendEvent(watched, event)
        self.shoot()
        self._busy = False
        return True

    def stop(self):
        QApplication.instance().removeEventFilter(self)
        return self.frames


@pytest.mark.parametrize("tab", ["works", "publish"])
def test_a_tick_paints_nothing_but_the_tick(shown, jane, note_png, tab, monkeypatch):
    """The versions are read again after a tick, and the panel is drawn again more than
    once: none of it may show (it flickered, with widgets missing or out of place)."""
    if tab == "publish":
        shown.works_panel.set_tab(shown.works_panel.PUBLISH)
        shown.settle()
    first, _second = _retake(shown, jane, "Foot slides", "Elbow pops", image=note_png)
    transport = shown.api._transport

    def share(method, params):  # a share answers late: what waits for it is painted
        time.sleep(0.03)
        return transport(method, params)

    monkeypatch.setattr(shown.api, "_transport", share)
    shown.settle()
    tick, film = _tick(shown, first), _Film(shown)
    tick.click()
    shown.settle()
    frames = film.stop()
    assert _tick(shown, first) is tick and tick.isChecked()  # the same box, still
    assert _open_notes(shown) == 1
    # Before, ticked, and the note's text greyed.
    assert 2 <= len(frames) <= 3
    above = QRect(0, 0, shown.details.width(), _block(shown).mapTo(shown.details, QPoint(0, 0)).y())
    assert all(f.copy(above) == frames[0].copy(above) for f in frames)


def test_a_reply_never_empties_the_panel(shown, jane, qtbot):
    (note,) = _retake(shown, jane, "Foot slides")
    qtbot.keyClicks(_reply(shown, note), "Fixed")
    film = _Film(shown)
    qtbot.keyClick(_reply(shown, note), Qt.Key.Key_Return)
    shown.settle()
    frames = film.stop()
    head = QRect(0, 0, shown.details.width(), _block(shown).mapTo(shown.details, QPoint(0, 0)).y())
    assert len(frames) > 1 and all(f.copy(head) == frames[0].copy(head) for f in frames)


def test_someone_elses_tick_shows_without_a_rebuild(shown, jane):
    first, second = _retake(shown, jane, "Foot slides", "Elbow pops")
    tick = _tick(shown, second)
    jane.resolve_review_notes([second])
    _reload(shown)
    assert _tick(shown, second) is tick and tick.isChecked()
    assert not _tick(shown, first).isChecked()


def test_a_refused_tick_flips_back_and_says_why(shown, jane, monkeypatch):
    (note,) = _retake(shown, jane, "Foot slides")
    transport = shown.api._transport

    def refuse(method, params):
        if method == "reviews.resolve":
            raise HubError("Ticking notes needs Review.", "PermissionDenied")
        return transport(method, params)

    monkeypatch.setattr(shown.api, "_transport", refuse)
    _tick(shown, note).click()
    shown.settle()
    assert not _tick(shown, note).isChecked()
    assert "Ticking notes needs Review." in _texts(_block(shown))
    monkeypatch.setattr(shown.api, "_transport", transport)
    _tick(shown, note).click()
    shown.settle()
    assert _tick(shown, note).isChecked()
    assert "Ticking notes needs Review." not in _texts(_block(shown))


def test_reply_from_the_block(shown, jane, qtbot):
    (note,) = _retake(shown, jane, "Foot slides")
    field = _reply(shown, note)
    qtbot.keyClicks(field, "Fixed in the next one")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    shown.settle()
    assert _reply(shown, note).text() == ""
    assert any("Fixed in the next one" in text for text in _texts(_block(shown)))
    jane.refresh()
    (review,) = jane.reviews_of(_version_id(shown))
    assert [r["text"] for r in review["notes"][0]["replies"]] == ["Fixed in the next one"]
    qtbot.keyClick(_reply(shown, note), Qt.Key.Key_Return)  # nothing typed, nothing written
    shown.settle()
    jane.refresh()
    assert len(jane.reviews_of(_version_id(shown))[0]["notes"][0]["replies"]) == 1


def test_what_is_typed_while_a_reply_is_sent_stays(shown, jane, qtbot):
    (note,) = _retake(shown, jane, "Foot slides")
    field = _reply(shown, note)
    qtbot.keyClicks(field, "Fixed in the next one")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    field.selectAll()
    qtbot.keyClicks(field, "and the heel")  # before the answer comes back
    shown.settle()
    assert _reply(shown, note).text() == "and the heel"
    jane.refresh()
    replies = jane.reviews_of(_version_id(shown))[0]["notes"][0]["replies"]
    assert [r["text"] for r in replies] == ["Fixed in the next one"]


def test_a_reply_being_typed_survives_a_redraw_and_a_new_note(shown, jane, qtbot):
    (note,) = _retake(shown, jane, "Foot slides")
    qtbot.keyClicks(_reply(shown, note), "Half a sen")
    shown.on_version_selected(shown.works_panel.selected_version())
    assert _reply(shown, note).text() == "Half a sen"
    review = jane.reviews_of(_version_id(shown))[0]["id"]
    jane.add_review_note(review, "One more thing")
    _reload(shown)
    assert "One more thing" in _texts(_block(shown))
    assert _reply(shown, note).text() == "Half a sen"


def test_a_refused_reply_keeps_what_was_typed(shown, jane, qtbot):
    (note,) = _retake(shown, jane, "Foot slides")
    jane.delete_review_note(note)  # meanwhile, on her machine
    qtbot.keyClicks(_reply(shown, note), "Fixed")
    qtbot.keyClick(_reply(shown, note), Qt.Key.Key_Return)
    shown.settle()
    assert _reply(shown, note).text() == "Fixed"
    assert "That note was deleted." in _texts(_block(shown))


def test_an_earlier_review_shows_below_the_current_one(shown, jane):
    (note,) = _retake(shown, jane, "Foot slides")
    vid = _version_id(shown)
    shown.api.call("reviews.send", version_id=vid, note="second go")
    _reload(shown)
    texts = _texts(_block(shown))
    sender = shown.api.call("reviews.get", version_id=vid)["reviews"][0]["by_name"]
    place = [
        texts.index(t)
        for t in (
            f"In review · sent by {sender} · second go",
            "Earlier review",
            "Jane Doe · Retake · tighten the landing",
            "Foot slides",
        )
    ]
    assert place == sorted(place)
    assert _tick(shown, note) is not None  # still open, so it can still be ticked


def test_a_note_shows_its_picture_and_asks_for_the_review_window(shown, jane, qtbot, note_png):
    (note,) = _retake(shown, jane, "Foot slides", image=note_png)
    picture = _block(shown).findChild(QLabel, f"review_picture:{note}")
    qtbot.waitUntil(lambda: not picture.pixmap().isNull(), timeout=5000)
    assert picture.pixmap().deviceIndependentSize().height() == 64
    asked = []
    shown.details.review_requested.connect(lambda v, n: asked.append((v, n)))
    text = next(w for w in _block(shown).findChildren(QLabel) if w.text() == "Foot slides")
    qtbot.mouseClick(text, Qt.MouseButton.LeftButton)
    shown.details.findChild(QPushButton, "review_open").click()
    vid = _version_id(shown)
    assert asked == [(vid, note), (vid, "")]


def test_the_block_grows_with_its_notes(shown, jane, qtbot, note_png):
    """It stays through redraws, and still gets the height its rows need."""
    _retake(shown, jane, "Foot slides", "Elbow pops", image=note_png)
    block = _block(shown)
    qtbot.waitUntil(lambda: block.height() >= block.heightForWidth(block.width()), timeout=5000)


def test_a_publish_version_has_the_block_too(shown, jane):
    shown.works_panel.set_tab(shown.works_panel.PUBLISH)
    shown.settle()
    assert shown.works_panel.selected_version()["kind"] == "publish_version"
    (note,) = _retake(shown, jane, "Wrong scale")
    assert "Wrong scale" in _texts(_block(shown))
    _tick(shown, note).click()
    shown.settle()
    assert _open_notes(shown) == 0


def test_the_block_goes_with_its_version(shown, jane):
    _retake(shown, jane, "Foot slides")
    versions = shown.works_panel.versions
    versions.setCurrentRow(1)
    shown.settle()
    assert _block(shown) is None and "Foot slides" not in _texts(shown.details)
    versions.setCurrentRow(0)
    shown.settle()
    assert "Foot slides" in _texts(_block(shown))


def _panel_with(qtbot, **answer):
    """The block alone, on a made-up answer."""
    from tik_manager5_hub.views.review_block import ReviewBlock

    block = ReviewBlock("v1")
    qtbot.addWidget(block)
    note = {"id": "n1", "text": "Foot slides", "frame": None, "image": None}
    note.update(resolved=False, replies=[], by_name="Jane Doe", at="", **answer.pop("note", {}))
    review = {"id": "r1", "by_name": "John Smith", "note": "", "state": "in_review"}
    review.update(decision=None, notes=[note])
    rights = {"may_review": False, "author_is_me": False, **answer}
    block.set_result({"reviews": [review], "open_notes": [], "may_decide": False, **rights})
    return block


@pytest.mark.parametrize("right", ["", "may_review", "author_is_me"])
def test_who_may_reply_and_everyone_may_try_to_tick(qtbot, right):
    block = _panel_with(qtbot, **({right: True} if right else {}))
    assert block.findChild(QCheckBox, "review_tick:n1").isEnabled()
    assert (block.findChild(QLineEdit, "review_reply:n1") is not None) is bool(right)


def test_a_note_names_its_frame(qtbot):
    assert not any(t.startswith("f") for t in _texts(_panel_with(qtbot)))
    block = _panel_with(qtbot, note={"frame": 1004})
    assert "f1004" in _texts(block)
    assert "In review · sent by John Smith" in _texts(block)
