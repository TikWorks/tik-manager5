"""The details panel's Review block (TM5-200): how a version's review ended and its notes
as a checklist, for the artist to read, tick and answer.

It is made only for a version that was sent for review. It is told the answer of
``reviews.get`` (``set_result``) and emits what to write; the main window calls the engine.
The same block stays while its version shows, so a redraw keeps a reply being typed.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.details_parts import NoticeRow, lay_out_now
from tik_manager5_hub.views.display import local_time
from tik_manager5_hub.views.task_status import review_words
from tik_manager5_hub.views.thumbs import thumbnails

__all__ = ["ReviewBlock", "decision_line"]

#: The box a note's picture fits in: 64 px high, as wide as a 16:9 frame that high.
PICTURE_W, PICTURE_H = 114, 64

_DECISIONS = {"approved": "Approved", "retake": "Retake"}


def decision_line(review: dict[str, Any]) -> str:
    """``Jane Doe · Retake · tighten the landing``; before a decision ``In review · sent by
    John Smith``, with the sender's line after it when there is one."""
    decision = review.get("decision")
    if decision:
        said = _DECISIONS.get(decision["state"], decision["state"])
        parts = [decision["by_name"], said, decision["note"]]
    else:
        state = "Withdrawn" if review.get("state") == "withdrawn" else "In review"
        parts = [state, f"sent by {review['by_name']}", review["note"]]
    return " · ".join(part for part in parts if part)


def _unticked(result: dict[str, Any]) -> dict[str, Any]:
    """``reviews.get``'s answer without what a tick changes."""
    reviews = [
        {**r, "notes": [{**n, "resolved": None} for n in r["notes"]]} for r in result["reviews"]
    ]
    return {**result, "reviews": reviews, "open_notes": None}


def _text(text: str, role: str = "") -> QLabel:
    """A wrapped label that a click goes through, to the note under it."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(1)
    if role:
        set_role(label, role)
    return label


class _NoteRow(QWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt's name
        inside = self.rect().contains(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and inside:
            self.clicked.emit()


class ReviewBlock(QWidget):
    #: Open the review window: (version id, note id; "" for the version).
    review_requested = Signal(str, str)
    #: Tick a note as answered, or reopen it: (version id, note id, answered).
    resolve_requested = Signal(str, str, bool)
    #: Answer a note: (version id, review id, note id, text).
    reply_requested = Signal(str, str, str, str)

    def __init__(self, version_id: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.version_id = version_id
        self.setObjectName("review_block")
        self._result: dict[str, Any] | None = None
        #: The notes with a write on its way: a second one waits for its answer.
        self._busy: set[str] = set()
        #: The reply each note's field held when it was sent.
        self._sent: dict[str, str] = {}
        self._columns: dict[str, QVBoxLayout] = {}
        self._texts: dict[str, QLabel] = {}
        self._pictures: dict[str, tuple[str, QLabel]] = {}
        self._problem: NoticeRow | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 8, 0, 8)
        outer.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("Review")
        set_role(title, "section")
        head.addWidget(title)
        head.addStretch(1)
        button = QPushButton("Review")
        button.setObjectName("review_open")
        set_role(button, "small")
        button.setToolTip("Open this version's review")
        button.clicked.connect(lambda: self.review_requested.emit(self.version_id, ""))
        head.addWidget(button)
        outer.addLayout(head)
        self._outer = outer
        self._content = QWidget()
        outer.addWidget(self._content)
        thumbnails().loaded.connect(self._picture_loaded)

    # -- what it shows -------------------------------------------------------------------

    def set_summary(self, summary: dict[str, Any]) -> None:
        """The version's row words, until the first ``reviews.get`` answers."""
        if self._result is None:
            self._replace_content([_text(review_words(summary)[0], "muted")])

    def set_result(self, result: dict[str, Any] | None) -> None:
        """Show ``reviews.get``'s answer; None: it failed, and what shows stays."""
        if result is None:
            if self._result is None:
                self._replace_content([_text("Could not read the review.", "muted")])
            return
        if result == self._result:
            return
        if self._result is not None and _unticked(result) == _unticked(self._result):
            self._result = result
            self._show_ticks()
            return
        # Rebuilt under the artist's hands: keep the replies being typed and the focus.
        typed = {f.objectName(): f.text() for f in self.findChildren(QLineEdit) if f.text()}
        held = self.focusWidget()
        focused = held.objectName() if held is not None and held.hasFocus() else ""
        self._result = result
        rows: list[QWidget] = []
        self._columns, self._texts, self._pictures, self._problem = {}, {}, {}, None
        may_reply = bool(result["may_review"] or result["author_is_me"])
        for index, review in enumerate(result["reviews"]):
            if index:
                earlier = _text("Earlier review", "muted")
                earlier.setContentsMargins(0, 6, 0, 0)
                rows.append(earlier)
            rows.append(_text(decision_line(review)))
            rows += [self._note_row(review["id"], note, may_reply) for note in review["notes"]]
        self._replace_content(rows)
        for field in self.findChildren(QLineEdit):
            field.setText(typed.get(field.objectName(), ""))
        if focused:
            again = self.findChild(QWidget, focused)
            if again is not None:
                again.setFocus()

    def _show_ticks(self) -> None:
        """Only ticks changed: the rows stay as they are, under the artist's pointer."""
        for review in self._result["reviews"]:
            for note in review["notes"]:
                if note["id"] not in self._busy:  # else its own answer is on its way
                    tick = self.findChild(QCheckBox, f"review_tick:{note['id']}")
                    tick.setChecked(note["resolved"])
                set_role(self._texts[note["id"]], "muted" if note["resolved"] else "")
        self._drop_problem()

    def _replace_content(self, rows: list[QWidget]) -> None:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for row in rows:
            layout.addWidget(row)
        old, self._content = self._content, content
        self._outer.replaceWidget(old, content)
        old.hide()
        old.setParent(None)  # at once, so a lookup never finds the rows shown before
        old.deleteLater()
        lay_out_now(self)

    def _note_row(self, review_id: str, note: dict[str, Any], may_reply: bool) -> QWidget:
        """One note: its tick, frame and text, its picture, the replies, a reply field."""
        note_id = note["id"]
        row = _NoteRow()
        row.clicked.connect(lambda: self.review_requested.emit(self.version_id, note_id))
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        top = Qt.AlignmentFlag.AlignTop
        tick = QCheckBox()
        tick.setObjectName(f"review_tick:{note_id}")
        tick.setChecked(note["resolved"])
        tick.setToolTip("Answered")
        tick.setAccessibleName(f"Answered: {note['text']}")
        # clicked, not toggled: setting it from here asks for nothing.
        tick.clicked.connect(lambda _checked=False: self._ticked(note_id, tick))
        line.addWidget(tick, 0, top)
        if note["frame"] is not None:
            frame = QLabel(f"f{note['frame']}")
            set_role(frame, "muted")
            line.addWidget(frame, 0, top)
        column = QVBoxLayout()
        column.setSpacing(4)
        line.addLayout(column, 1)
        self._columns[note_id] = column
        text = _text(note["text"] or "Drawing", "muted" if note["resolved"] else "")
        self._texts[note_id] = text
        when = local_time(note.get("at"))
        text.setToolTip(", ".join(part for part in (note["by_name"], when) if part))
        column.addWidget(text)
        if note["image"]:
            picture = QLabel()
            picture.setObjectName(f"review_picture:{note_id}")
            picture.setFixedHeight(PICTURE_H)
            self._pictures[note_id] = (note["image"], picture)
            self._set_picture(note["image"], picture)
            column.addWidget(picture)
        for reply in note["replies"]:
            answer = _text(f"{reply['by_name']}: {reply['text'] or 'Drawing'}", "muted")
            answer.setContentsMargins(12, 0, 0, 0)
            answer.setToolTip(local_time(reply.get("at")))
            column.addWidget(answer)
        if may_reply:
            field = QLineEdit()
            field.setObjectName(f"review_reply:{note_id}")
            field.setPlaceholderText("Reply")
            field.returnPressed.connect(lambda: self._replied(review_id, note_id, field))
            column.addWidget(field)
        return row

    def _set_picture(self, path: str, label: QLabel) -> None:
        scale = self.devicePixelRatioF()
        found = thumbnails().get(path, round(PICTURE_W * scale), round(PICTURE_H * scale), fit=True)
        if found is not None:
            shown = found.copy()  # the cache's own keeps its ratio of 1
            shown.setDevicePixelRatio(scale)
            label.setPixmap(shown)

    def _picture_loaded(self, path: str) -> None:
        for image, label in self._pictures.values():
            if image == path:
                self._set_picture(image, label)

    # -- writing -------------------------------------------------------------------------

    def _ticked(self, note_id: str, tick: QCheckBox) -> None:
        if note_id in self._busy:
            tick.setChecked(not tick.isChecked())
            return
        self._start(note_id)
        self.resolve_requested.emit(self.version_id, note_id, tick.isChecked())

    def _replied(self, review_id: str, note_id: str, field: QLineEdit) -> None:
        text = field.text().strip()
        if not text or note_id in self._busy:
            return
        self._start(note_id)
        self._sent[note_id] = field.text()
        self.reply_requested.emit(self.version_id, review_id, note_id, text)

    def _start(self, note_id: str) -> None:
        self._busy.add(note_id)
        self._drop_problem()

    def _drop_problem(self) -> None:
        if self._problem is not None:
            self._problem.hide()
            self._problem.deleteLater()
            self._problem = None

    def written(self, note_id: str, reply: bool = False) -> None:
        """The note's tick or ``reply`` was written: a reply's field is empty again, unless
        something else was typed into it meanwhile."""
        self._busy.discard(note_id)
        field = self.findChild(QLineEdit, f"review_reply:{note_id}")
        if reply and field is not None and field.text() == self._sent.pop(note_id, None):
            field.clear()

    def refused(self, note_id: str, message: str) -> None:
        """The note's tick or reply was refused: the box shows what is stored again, and a
        notice under the note says why."""
        self._busy.discard(note_id)
        tick = self.findChild(QCheckBox, f"review_tick:{note_id}")
        if tick is None:
            return
        tick.setChecked(self._stored(note_id))
        self._problem = NoticeRow(message, "warning")
        self._problem.setObjectName("notice:review")
        self._columns[note_id].addWidget(self._problem)

    def _stored(self, note_id: str) -> bool:
        reviews = (self._result or {}).get("reviews") or []
        return any(n["resolved"] for r in reviews for n in r["notes"] if n["id"] == note_id)
