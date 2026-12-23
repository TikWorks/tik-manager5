"""The review window (TM5-200): a reviewer steps through the versions of a queue frame by
frame, draws on them, writes notes tied to the frame shown and decides Approve or Retake.

Left the queue it was opened with, each row with its state as a word. In the middle the
picture (``DrawCanvas``), the frame bar with a tick on every frame that has a note, the
frame number as the artist's DCC shows it, and the drawing tools. Right the notes of the
review shown, the open notes of the work's earlier reviews folded under "From v012", the
note box, and Retake and Approve with one optional line.

The frame on screen is the frame a note records. A movie's frames are pictures ffmpeg pulled
out by number into this machine's cache (``review_frames.FrameStore``), a window of them at
a time on a worker thread: a frame not pulled yet shows the nearest one that is, with the
thin busy line, and the frame label names the frame shown, never the one asked for. Image
sequences and stills Qt can read are loaded as they are, on a worker thread too: a sequence
keeps the few frames around the playhead in memory. Without the file, or without ffmpeg,
the window says so and everything else works.

What is drawn or typed is never moved to another frame: a press on the picture and the
first key in the note box stop playing, and the picture is not changed under a stroke. Nor is
it lost: a decision saves the note being written first, and closing asks about what is not
saved.

Nothing here reads a file or asks the engine on the UI thread, a movie's frame out of the
cache apart, which is a single picture. ``actions.open_review`` imports this, and only when
a review is opened.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from bisect import bisect_left
from collections.abc import Callable
from itertools import islice
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5 import media
from tik_manager5.engine.reviews import frame_label
from tik_manager5.engine.sequences import find_sequences
from tik_manager5_hub import theme
from tik_manager5_hub.api import HubError
from tik_manager5_hub.review_frames import WINDOW, FrameStore, default_root
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.details_parts import FoldSection
from tik_manager5_hub.views.dialogs import FormDialog, confirm
from tik_manager5_hub.views.display import resized
from tik_manager5_hub.views.draw_canvas import DrawCanvas
from tik_manager5_hub.views.review_block import (
    PICTURE_H,
    PICTURE_W,
    _NoteRow,
    _text,
    decision_line,
)
from tik_manager5_hub.views.review_queue import row_lines
from tik_manager5_hub.views.task_status import STATUS_LABELS, review_words
from tik_manager5_hub.views.thumbs import thumbnails

__all__ = ["ReviewWindow"]

MISSING = "The preview file is missing."
NO_FFMPEG = "ffmpeg was not found"
NO_PICTURE = "Nothing was sent to look at."
UNREADABLE = "This frame cannot be read."
NOTHING_LEFT = "Nothing left to review."
UNSAVED = "What you wrote or drew is not saved."
NOT_IN_REVIEW = "This version is not in review."
OWN_VERSION = "You cannot approve your own version."
NOT_PROMOTED = "Not promoted: you may not promote here, or the version is not at the studio yet."

ROW_ROLE = Qt.ItemDataRole.UserRole + 1
#: The words on the drawing tools, in ``DrawCanvas.TOOLS``' order.
_TOOL_WORDS = ("Pen", "Arrow", "Box", "Circle", "Text", "Eraser")
_THUMB = QSize(56, 32)
#: The frames of an image sequence loaded before they are asked for, after the playhead and
#: before it, how many are kept in memory, and how many are read at a time.
AHEAD, BEHIND = 4, 1
KEEP = 1 + AHEAD + BEHIND
READS = 2


# -- read on a worker thread -------------------------------------------------------------
def _read(api: Any, version_id: str, read_ffmpeg: bool) -> dict[str, Any]:
    """What the window shows of a version: ``reviews.get``'s answer, what its queue row
    says, and why this person may not review it, if they may not."""
    result = api.call("reviews.get", version_id=version_id)
    version = api.call("records.get", record_id=version_id)
    work_id = version["parent_id"]
    if version["kind"] == "publish_version":  # its parent is the publish, under the work
        work_id = api.call("records.get", record_id=work_id)["parent_id"]
    refusal = ""
    if not result["may_review"]:
        checks = [{"action": "annotate.review", "target_id": version_id}]
        refusal = str(api.call("access.can", checks=checks)["results"][0].get("reason") or "")
    pictures = api.call("records.thumbnails", record_id=version_id)["thumbnails"]
    reviews = result["reviews"]
    notes = [note for review in reviews for note in review["notes"]]
    found = {
        "result": result,
        "row": {
            "version_id": version_id,
            "kind": version["kind"],
            "work": api.call("records.label", record_id=work_id)["label"],
            "number": int(version["body"]["number"]),
            "sender": reviews[0]["by_name"] if reviews else "",
            "note": reviews[0]["note"] if reviews else "",
            "thumbnail": next(
                (p["abs_path"] for p in pictures if p.get("current") and p["exists"]), None
            ),
            "summary": {
                "state": reviews[0]["state"] if reviews else None,
                "open_notes": sum(not note["resolved"] for note in notes),
            },
        },
        "refusal": refusal,
    }
    if read_ffmpeg:
        found["ffmpeg"] = _configured_ffmpeg(api)
    return found


def _configured_ffmpeg(api: Any) -> str | None:
    """Settings > Preview > ffmpeg path of the open project, or None."""
    try:
        items = api.call("settings.get").get("items", [])
    except Exception:  # noqa: BLE001 - an older sidecar: ffmpeg is looked for as usual
        return None
    for item in items:
        if item.get("section") == "preview" and item.get("key") == "ffmpeg_path":
            return str(item.get("value") or "") or None
    return None


def _readable(path: str) -> bool:
    """Whether Qt reads this kind of picture (by its extension)."""
    extension = os.path.splitext(path)[1].lstrip(".").lower()
    return extension.encode() in {bytes(f).lower() for f in QImageReader.supportedImageFormats()}


def _load(path: str | None) -> QImage | None:
    if not path or not _readable(path):
        return None
    image = QImage(path)
    return None if image.isNull() else image


def _sequence_files(first: str, count: int) -> list[str]:
    """The files of the image sequence that starts at ``first``, in frame order; empty when
    the folder no longer holds ``count`` of them."""
    folder, name = os.path.split(first)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for sequence in find_sequences(names)[0]:
        frames = sorted(set(sequence.frames))
        if sequence.file(frames[0]) == name and len(frames) == count:
            return [os.path.join(folder, sequence.file(frame)) for frame in frames]
    return []


def _prepare(entry: dict[str, Any], thumbnail: str | None, ffmpeg: str | None) -> dict[str, Any]:
    """How a media entry that exists is shown: ``kind`` is ``frames`` (a movie through its
    ``store``, with the frames ``cached`` already, or a sequence's ``files``) or ``still``
    (``image``, the version's thumbnail where the file itself cannot be shown)."""
    path = str(entry["abs_path"])
    found: dict[str, Any] = {"kind": "still", "image": None, "no_ffmpeg": False}
    if path.lower().endswith(media.VIDEO_EXTENSIONS):
        store = None
        if entry.get("frames"):
            with contextlib.suppress(ValueError):  # sent without a hash: no cache folder
                sha256 = str(entry.get("sha256") or "")
                store = FrameStore(path, sha256, entry["frames"], ffmpeg=ffmpeg)
        if store is not None and store.available():
            FrameStore.trim(store.folder.parent)
            cached: list[int] = []
            with contextlib.suppress(OSError):
                names = [n[:-4] for n in os.listdir(store.folder) if n.endswith(".jpg")]
                cached = sorted(int(name) for name in names if name.isdigit())
            return {"kind": "frames", "store": store, "cached": cached, "no_ffmpeg": False}
        found["no_ffmpeg"] = not media.find_ffmpeg(ffmpeg)
        found["image"] = _load(thumbnail)
        return found
    if entry.get("frames") and _readable(path):
        files = _sequence_files(path, entry["frames"])
        if files:
            return {"kind": "frames", "files": files, "no_ffmpeg": False}
    found["image"] = _load(path) or _load(thumbnail)
    found["unreadable"] = found["image"] is None
    return found


def _frame_at(entry: dict[str, Any], label: int) -> int:
    """The frame of ``entry`` (from 0) that is shown as scene frame ``label``: where a note
    of another version of the work is looked at in this one."""
    frames = entry["frames"]
    first, last = entry["first_frame"], entry.get("last_frame")
    if last is None or frames < 2 or frames == last - first + 1 or last == first:
        frame = label - first
    else:
        frame = round((label - first) * (frames - 1) / (last - first))
    return max(0, min(frames - 1, frame))


def _number(row: dict[str, Any]) -> str:
    return row_lines(row, compact=True)[1] if row.get("number") is not None else ""


# -- small widgets -----------------------------------------------------------------------
class _BusyLine(QWidget):
    """Two pixels high: a mark that runs along it while a frame is being pulled."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(2)
        self._at = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._run)

    def set_busy(self, busy: bool) -> None:
        if busy == self._timer.isActive():
            return
        if busy:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def is_busy(self) -> bool:
        return self._timer.isActive()

    def _run(self) -> None:
        self._at = (self._at + 0.03) % 1.3
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        if not self._timer.isActive():
            return
        painter = QPainter(self)
        wide = self.width() * 0.3
        painter.fillRect(
            QRect(round(self._at * self.width() - wide), 0, round(wide), self.height()),
            QColor(theme.current().muted),
        )


class _FrameBar(QSlider):
    """The frames of what is shown, from 0: a click or a drag goes to the frame under it,
    and each frame that has a note is ticked."""

    #: The reviewer moved it there.
    moved = Signal(int)
    _EDGE = 4

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(22)
        self._ticks: list[int] = []

    def set_ticks(self, frames) -> None:
        self._ticks = sorted(set(frames))
        self.update()

    def ticks(self) -> list[int]:
        return list(self._ticks)

    def _x(self, value: int) -> int:
        span = max(1, self.maximum() - self.minimum())
        wide = self.width() - 2 * self._EDGE
        return self._EDGE + round(wide * (value - self.minimum()) / span)

    def _scrub(self, x: float) -> None:
        span = self.maximum() - self.minimum()
        wide = max(1, self.width() - 2 * self._EDGE)
        value = self.minimum() + round(span * (x - self._EDGE) / wide)
        value = max(self.minimum(), min(self.maximum(), value))
        if value != self.value():
            self.setValue(value)
            self.moved.emit(value)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.LeftButton:
            self._scrub(event.position().x())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._scrub(event.position().x())

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        pass

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt's name
        event.ignore()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        palette = theme.current()
        painter = QPainter(self)
        track = self.rect().adjusted(0, 6, 0, -6)
        painter.fillRect(track, QColor(palette.surface_alt))
        if not self.isEnabled():
            return
        for frame in self._ticks:
            painter.fillRect(
                QRect(self._x(frame) - 1, 3, 2, self.height() - 6), QColor(palette.muted)
            )
        painter.fillRect(
            QRect(self._x(self.value()) - 1, 0, 3, self.height()), QColor(palette.text)
        )


class _Swatch(QPushButton):
    """One pen colour; the one picked has a line around it."""

    def __init__(self, colour: str):
        super().__init__()
        self.colour = colour
        self.setCheckable(True)
        self.setFixedSize(20, 20)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(colour)
        self.setAccessibleName(f"Colour {colour}")

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        palette = theme.current()
        painter = QPainter(self)
        inner = self.rect().adjusted(4, 4, -4, -4)
        painter.fillRect(inner, QColor(self.colour))
        painter.setPen(QColor(palette.border))  # a dark or light one stays visible
        painter.drawRect(inner.adjusted(0, 0, -1, -1))
        if self.isChecked():
            painter.setPen(QColor(palette.text))
            painter.drawRect(self.rect().adjusted(1, 1, -2, -2))


class _NoteBox(QPlainTextEdit):
    """Where a note is typed: Ctrl+Enter saves it, Escape hands the keys back."""

    save = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if enter and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.save.emit()
        elif event.key() == Qt.Key.Key_Escape:
            self.window().setFocus()
        else:
            super().keyPressEvent(event)


class _Note(_NoteRow):
    """A note's row; the one picked is drawn on the hover colour."""

    def __init__(self, note_id: str):
        super().__init__()
        self.note_id = note_id
        self.setObjectName(f"review_note:{note_id}")
        self.picked = False

    def set_picked(self, picked: bool) -> None:
        if picked != self.picked:
            self.picked = picked
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if self.picked:
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(theme.current().hover))
            painter.end()
        super().paintEvent(event)


class _QueueDelegate(QStyledItemDelegate):
    """A queue row: thumbnail, work and version, then its state word and who sent it."""

    def sizeHint(self, _option, _index) -> QSize:  # noqa: N802 - Qt's name
        return QSize(160, _THUMB.height() + 12)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        row: dict[str, Any] = index.data(ROW_ROLE) or {}
        palette = theme.current()
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        rect = option.rect
        box = QRect(rect.left() + 6, rect.center().y() - _THUMB.height() // 2, *_THUMB.toTuple())
        painter.fillRect(box, QColor(palette.thumb))
        pixmap = thumbnails().get(row.get("thumbnail"), _THUMB.width(), _THUMB.height(), fit=True)
        if pixmap is not None:
            target = QRect(0, 0, *pixmap.deviceIndependentSize().toSize().toTuple())
            target.moveCenter(box.center())
            painter.drawPixmap(target, pixmap)
        left, wide = box.right() + 9, rect.right() - 6 - box.right() - 9
        high = rect.height() // 2
        painter.setFont(option.font)
        metrics = painter.fontMetrics()
        name = metrics.elidedText(queue_text(row), Qt.TextElideMode.ElideLeft, wide)
        painter.setPen(QColor(palette.text))
        down = Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRect(left, rect.top() + 2, wide, high), down, name)
        word, colour = queue_word(row)
        painter.setFont(resized(option.font, -1))
        metrics = painter.fontMetrics()
        at = left
        if word:
            painter.setPen(QColor(palette[colour]))
            painter.drawText(QRect(at, rect.top() + high - 2, wide, high), down, word)
            at += metrics.horizontalAdvance(word + "  ")
        sender = metrics.elidedText(str(row.get("sender") or ""), Qt.TextElideMode.ElideRight, wide)
        painter.setPen(QColor(palette.muted))
        painter.drawText(QRect(at, rect.top() + high - 2, left + wide - at, high), down, sender)
        painter.restore()


def queue_text(row: dict[str, Any]) -> str:
    """``charHero_model v003``: what a queue row is called."""
    return f"{row.get('work') or ''} {_number(row)}".strip()


def queue_word(row: dict[str, Any]) -> tuple[str, str]:
    """A queue row's state as a word and the palette key it is drawn in."""
    word, colour = review_words(row.get("summary"))
    if (row.get("summary") or {}).get("state") == "retake":
        word, colour = STATUS_LABELS["retake"], "task_retake"
    return word, colour


def _small_button(text: str, tip: str, name: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    set_role(button, "small")
    return button


def _decision_button(text: str, colour: str, name: str) -> QPushButton:
    """Retake and Approve, each in the colour of its word."""
    palette = theme.current()
    button = QPushButton(text)
    button.setObjectName(name)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setStyleSheet(
        f"QPushButton {{ background: {palette[colour]}; color: {palette.surface}; border: none;"
        " border-radius: 2px; padding: 6px 14px; font-weight: 600; }"
        f"QPushButton:disabled {{ background: {palette.surface_alt}; color: {palette.stale}; }}"
    )
    return button


# -- the window --------------------------------------------------------------------------
class ReviewWindow(QWidget):
    #: The window was closed.
    closed = Signal()

    def __init__(self, main, version_ids: list[str], start: str | None = None):
        super().__init__(main, Qt.WindowType.Window)
        self.main = main
        self.setObjectName("review_window")
        self.setWindowTitle("Review")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        #: The queue, in its order, and the row shown.
        self.version_ids: list[str] = []
        self.version_id: str | None = None
        self._rows: dict[str, dict[str, Any]] = {}
        #: Raised with every read of a version: only the latest one's answer is shown.
        self._token = 0
        #: What was read of the version shown; None until it is.
        self._result: dict[str, Any] | None = None
        self._review: dict[str, Any] | None = None
        self._refusal = ""
        self._thumbnail: str | None = None
        self._ffmpeg: str | None = None
        self._ffmpeg_read = False
        #: The notes shown, by id, and their ids from the top down.
        self._notes: dict[str, dict[str, Any]] = {}
        self._note_order: list[str] = []
        self._note_rows: dict[str, _Note] = {}
        self._folds: dict[str, FoldSection] = {}
        self._pictures: dict[str, tuple[str, QLabel]] = {}
        #: The note picked, and the one to pick once it is read.
        self._note_id: str | None = None
        self._wanted_note: str | None = None
        #: The media entry shown; raised whenever another one is opened.
        self._media = 0
        self._media_token = 0
        #: ``frames`` (a movie or a sequence), ``still``, ``missing`` or ``none``.
        self._kind = "none"
        self._store: FrameStore | None = None
        self._files: list[str] | None = None
        #: The frames that can be shown at once, sorted: the movie's in the cache, or the
        #: sequence's in ``_images``.
        self._cached: list[int] = []
        #: The frames of the sequence in memory, those being read, and those that cannot be.
        self._images: dict[int, QImage] = {}
        self._loading: set[int] = set()
        self._unreadable: set[int] = set()
        #: The frame asked for (the playhead) and the frame whose picture is shown, both
        #: from 0; None while no frame is shown, and for a still.
        self._frame = 0
        self._shown: int | None = None
        #: Another picture waits for the stroke being drawn to end.
        self._held = False
        self._pulling = False
        self._preparing = False
        self._reading = False
        #: Playing waits for the next frame to be pulled.
        self._play_waits = False
        #: Drawings not saved yet, by (version, media entry, frame), and where the one on
        #: the canvas belongs.
        self._drafts: dict[tuple, list[dict[str, Any]]] = {}
        self._drawn_on: tuple | None = None
        #: ``(decision line, note)`` typed and not saved yet, by version.
        self._typed: dict[str, tuple[str, str]] = {}
        #: The note being saved, as ``(version id, its text, its strokes' ids)``, and the
        #: decision that waits for it: what to do once it is saved, or refused, and the name
        #: of the version it is for.
        self._saving: tuple[str, str, set[str]] | None = None
        self._after_note: tuple[Callable[[], None], Callable[[], None], str] | None = None
        #: The version a decision is being written on.
        self._deciding: str | None = None
        #: Closing asks nothing: it was asked, or nobody is there to answer.
        self.leaving = False
        self._asking = False
        #: The window was closed: what comes back later is said in the main window.
        self._gone = False
        #: A movie's frames were pulled into the cache: it is trimmed when the window closes.
        self._used_cache = False
        self._play = QTimer(self)
        self._play.timeout.connect(self._play_tick)
        self._build()
        thumbnails().loaded.connect(self._thumbnail_loaded)
        screen = main.screen().availableGeometry() if main is not None else None
        self.resize(1440, 860)
        if screen is not None:
            self.resize(min(1440, screen.width() - 40), min(860, screen.height() - 60))
        self.set_queue(version_ids, start)

    # -- building ------------------------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setObjectName("body")  # its panes meet at hairlines, as the main window's do
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)
        outer.addWidget(split)
        split.addWidget(self._build_queue())
        split.addWidget(self._build_picture())
        split.addWidget(self._build_notes())
        split.setSizes([250, 850, 340])
        split.setStretchFactor(1, 1)

    def _build_queue(self) -> QWidget:
        pane = QFrame()
        set_role(pane, "panel")
        pane.setMinimumWidth(200)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 10, 0, 8)
        layout.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(10, 0, 10, 0)
        title = QLabel("To review")
        set_role(title, "section")
        head.addWidget(title)
        head.addStretch(1)
        self.count_label = QLabel("")
        set_role(self.count_label, "muted")
        head.addWidget(self.count_label)
        layout.addLayout(head)
        self.queue = QListWidget()
        self.queue.setObjectName("review_queue")
        self.queue.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.queue.setItemDelegate(_QueueDelegate(self.queue))
        self.queue.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.queue.itemClicked.connect(
            lambda item: self.show_version(item.data(ROW_ROLE)["version_id"])
        )
        layout.addWidget(self.queue, 1)
        return pane

    def _build_picture(self) -> QWidget:
        pane = QFrame()
        set_role(pane, "panel")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(10, 8, 10, 8)
        top.setSpacing(6)
        self.title_label = QLabel("")
        set_role(self.title_label, "strong")
        top.addWidget(self.title_label)
        self.cameras = QComboBox()
        self.cameras.setObjectName("review_cameras")
        self.cameras.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cameras.setToolTip("Which of the cameras sent to look at")
        self.cameras.activated.connect(self._camera_picked)
        self.cameras.hide()
        top.addWidget(self.cameras)
        top.addStretch(1)
        tools = QFrame()
        set_role(tools, "segmented")
        row = QHBoxLayout(tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.tool_buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for name, word in zip(DrawCanvas.TOOLS, _TOOL_WORDS):
            button = QPushButton(word)
            button.setObjectName(f"tool:{name}")
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            set_role(button, "segment")
            button.clicked.connect(lambda _checked=False, n=name: self.canvas.set_tool(n))
            group.addButton(button)
            row.addWidget(button)
            self.tool_buttons[name] = button
        self.tool_buttons["pen"].setChecked(True)
        top.addWidget(tools)
        self.swatches: list[_Swatch] = []
        colours = QButtonGroup(self)
        for colour in DrawCanvas.COLOURS:
            swatch = _Swatch(colour)
            swatch.clicked.connect(lambda _checked=False, c=colour: self.canvas.set_colour(c))
            colours.addButton(swatch)
            top.addWidget(swatch)
            self.swatches.append(swatch)
        self.swatches[0].setChecked(True)
        self.undo_button = _small_button("Undo", "Take back the last stroke (Ctrl+Z)", "draw_undo")
        self.undo_button.clicked.connect(lambda: self.canvas.undo())
        top.addWidget(self.undo_button)
        layout.addLayout(top)

        self.canvas = DrawCanvas()
        self.canvas.setObjectName("review_canvas")
        self.canvas.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # its keys are the window's
        self.canvas.pressed.connect(self._stay_here)
        self.canvas.settled.connect(self._show_held)
        layout.addWidget(self.canvas, 1)
        self.busy = _BusyLine()
        layout.addWidget(self.busy)

        under = QVBoxLayout()
        under.setContentsMargins(10, 6, 10, 8)
        under.setSpacing(6)
        self.bar = _FrameBar()
        self.bar.setObjectName("frame_bar")
        self.bar.moved.connect(self._move)
        under.addWidget(self.bar)
        line = QHBoxLayout()
        line.setSpacing(4)
        self.transport: list[QPushButton] = []
        for text, tip, name, slot in (
            ("|\u25c0", "First frame (Home)", "frame_first", lambda: self._move(0)),
            ("\u25c0", "One frame back (Left)", "frame_back", lambda: self._move(self._frame - 1)),
            ("Play", "Play or stop (Space)", "frame_play", lambda: self.toggle_play()),
            ("\u25b6", "One frame on (Right)", "frame_on", lambda: self._move(self._frame + 1)),
            (
                "\u25b6|",
                "Last frame (End)",
                "frame_last",
                lambda: self._move(self._frame_count() - 1),
            ),
        ):
            button = _small_button(text, tip, name)
            button.clicked.connect(lambda _checked=False, s=slot: s())
            line.addWidget(button)
            self.transport.append(button)
        self.play_button = self.transport[2]
        self.frame_label = QLabel("")
        self.frame_label.setObjectName("frame_label")
        set_role(self.frame_label, "strong")
        self.frame_label.setContentsMargins(8, 0, 0, 0)
        line.addWidget(self.frame_label)
        self.range_label = QLabel("")
        set_role(self.range_label, "muted")
        line.addWidget(self.range_label)
        line.addStretch(1)
        keys = QLabel(
            "\u2190 \u2192 a frame \u00b7 Space plays \u00b7 \u2191 \u2193 notes \u00b7 N P queue"
        )
        set_role(keys, "muted")
        keys.setMinimumWidth(1)  # the first to give way in a narrow window
        line.addWidget(keys)
        under.addLayout(line)

        # "ffmpeg was not found", with the way to where its path is set.
        self.ffmpeg_row = QWidget()
        found = QHBoxLayout(self.ffmpeg_row)
        found.setContentsMargins(0, 0, 0, 0)
        found.setSpacing(8)
        said = QLabel(NO_FFMPEG)
        set_role(said, "warning")
        found.addWidget(said)
        self.ffmpeg_link = QPushButton("Settings > Preview")
        self.ffmpeg_link.setObjectName("ffmpeg_settings")
        self.ffmpeg_link.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ffmpeg_link.setCursor(Qt.CursorShape.PointingHandCursor)
        set_role(self.ffmpeg_link, "link")
        self.ffmpeg_link.clicked.connect(self._open_preview_settings)
        found.addWidget(self.ffmpeg_link)
        found.addStretch(1)
        self.ffmpeg_row.hide()
        under.addWidget(self.ffmpeg_row)
        self.status_text = QLabel("")
        self.status_text.setObjectName("review_status")
        self.status_text.setWordWrap(True)
        self.status_text.setMinimumWidth(1)
        self.status_text.hide()
        under.addWidget(self.status_text)
        layout.addLayout(under)
        return pane

    def _build_notes(self) -> QWidget:
        pane = QFrame()
        set_role(pane, "panel")
        pane.setMinimumWidth(280)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)
        self.notes_title = QLabel("Notes")
        set_role(self.notes_title, "section")
        layout.addWidget(self.notes_title)
        self.decision_label = _text("", "muted")
        layout.addWidget(self.decision_label)
        self.notes_area = QScrollArea()
        self.notes_area.setObjectName("review_notes")
        self.notes_area.setWidgetResizable(True)
        self.notes_area.setFrameShape(QFrame.Shape.NoFrame)
        self.notes_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.notes_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.notes_area.setWidget(QWidget())
        layout.addWidget(self.notes_area, 1)

        self.note_box = _NoteBox()
        self.note_box.setObjectName("review_note_box")
        self.note_box.setFixedHeight(72)
        self.note_box.setTabChangesFocus(True)
        self.note_box.save.connect(lambda: self.save_note())
        self.note_box.textChanged.connect(self._stay_here)
        writing = QHBoxLayout()
        writing.setSpacing(6)
        writing.addWidget(self.note_box, 1)
        self.add_note_button = _small_button(
            "Add note", "Save what is typed and drawn as a note (Ctrl+Enter)", "review_add_note"
        )
        self.add_note_button.clicked.connect(lambda: self.save_note())
        writing.addWidget(self.add_note_button, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(writing)

        self.line = QLineEdit()
        self.line.setObjectName("review_line")
        self.line.setPlaceholderText("One line with the decision (optional)")
        self.line.textEdited.connect(lambda _text: self.problem_label.hide())
        layout.addWidget(self.line)
        self.problem_label = _text("", "danger")
        self.problem_label.setObjectName("review_problem")
        self.problem_label.hide()
        layout.addWidget(self.problem_label)
        self.task_done = QCheckBox("Task done")
        self.task_done.setObjectName("review_task_done")
        self.task_done.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.task_done.setToolTip("With Approve: mark the task done")
        self.task_done.hide()
        layout.addWidget(self.task_done)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.retake_button = _decision_button("Retake", "task_retake", "review_retake")
        self.approve_button = _decision_button("Approve", "task_done", "review_approve")
        self.retake_button.clicked.connect(lambda: self.decide("retake"))
        self.approve_button.clicked.connect(lambda: self.decide("approved"))
        row.addWidget(self.retake_button, 1)
        row.addWidget(self.approve_button, 1)
        layout.addLayout(row)
        return pane

    # -- status --------------------------------------------------------------------------

    def set_status(self, text: str, *, error: bool = False) -> None:
        """One line under the picture, as the main window's status line says things."""
        set_role(self.status_text, "danger" if error else "muted")
        self.status_text.setText(text)
        self.status_text.setVisible(bool(text))

    def fail(self, exc: BaseException, doing: str = "") -> None:
        message = exc.message if isinstance(exc, HubError) else str(exc)
        self.set_status(f"{doing}: {message}" if doing else message, error=True)

    def _write_failed(
        self, exc: BaseException, doing: str, version_id: str, name: str, so: str = ""
    ) -> None:
        """Say that something could not be written, and what did not happen for it (``so``):
        in the main window once this one is closed, and with the version's name where
        another one is shown."""
        if self._gone:
            self.main.fail(exc, f"{doing} on {name}{so}")
        elif version_id != self.version_id:
            self.fail(exc, f"{doing} on {name}{so}")
        else:
            self.fail(exc, f"{doing}{so}")

    def _update_busy(self) -> None:
        waits = self._kind == "frames" and (self._shown != self._frame or self._play_waits)
        self.busy.set_busy(self._reading or self._preparing or waits)

    # -- the queue -----------------------------------------------------------------------

    def set_queue(self, version_ids: list[str], start: str | None = None) -> None:
        """Show ``start`` (else the first) of ``version_ids``. They replace the queue,
        unless they are all in it already."""
        asked = list(dict.fromkeys(version_ids))
        if not set(asked) <= set(self.version_ids):
            waiting = {row["version_id"]: row for row in self.main.tree_panel.queue}
            self.version_ids = asked
            self._rows = {
                vid: {"summary": {"state": "in_review"}, **waiting[vid]}
                if vid in waiting
                else self._rows.get(vid, {"version_id": vid})
                for vid in asked
            }
            self.queue.clear()
            for vid in asked:
                self._add_row(vid)
        target = start if start in self.version_ids else (asked[0] if asked else None)
        if target is not None:
            self.show_version(target)

    def _add_row(self, version_id: str) -> None:
        item = QListWidgetItem()
        self.queue.addItem(item)
        self._draw_row(version_id)

    def _draw_row(self, version_id: str) -> None:
        row = self._rows[version_id]
        item = self.queue.item(self.version_ids.index(version_id))
        item.setData(ROW_ROLE, row)
        item.setText(queue_text(row))
        word = queue_word(row)[0]
        item.setToolTip("\n".join(t for t in (queue_text(row), word, row.get("sender")) if t))

    def queue_rows(self) -> list[tuple[str, str]]:
        """``(what, state word)`` of each row, from the top."""
        rows = [self._rows[vid] for vid in self.version_ids]
        return [(queue_text(row), queue_word(row)[0]) for row in rows]

    def next(self) -> None:  # noqa: A003 - the interface's name
        """The row under the one shown."""
        self._step_row(1)

    def previous(self) -> None:
        self._step_row(-1)

    def _step_row(self, by: int) -> None:
        if self.version_id not in self.version_ids:
            return
        at = self.version_ids.index(self.version_id) + by
        if 0 <= at < len(self.version_ids):
            self.show_version(self.version_ids[at])

    def _thumbnail_loaded(self, path: str) -> None:
        self.queue.viewport().update()
        for image, label in self._pictures.values():
            if image == path:
                self._set_picture(image, label)

    # -- showing a version ---------------------------------------------------------------

    def show_version(self, version_id: str) -> None:
        """Show a version of the queue; one that is not in it joins it."""
        if version_id not in self.version_ids:
            self.version_ids.append(version_id)
            self._rows[version_id] = {"version_id": version_id}
            self._add_row(version_id)
        if self.version_id is not None:
            self._typed[self.version_id] = (self.line.text(), self.note_box.toPlainText())
        self.version_id = version_id
        line, note = self._typed.pop(version_id, ("", ""))
        self.line.setText(line)
        self._set_note_text(note)
        self._result = self._review = None
        self._note_id = None
        self._close_media()
        at = self.version_ids.index(version_id)
        self.queue.setCurrentRow(at)
        self.count_label.setText(f"{at + 1} of {len(self.version_ids)}")
        self.title_label.setText(queue_text(self._rows[version_id]))
        self.cameras.hide()
        self.task_done.setChecked(False)
        self.problem_label.hide()
        self.set_status("")
        self._fill_notes()
        self._gate()
        self._load()

    def _set_note_text(self, text: str) -> None:
        if text != self.note_box.toPlainText():
            with QSignalBlocker(self.note_box):  # nobody typed it
                self.note_box.setPlainText(text)

    def _load(self) -> None:
        """Read the version shown off the UI thread. Read already, its picture stays where
        it is. An answer that a later read overtook is dropped."""
        self._token += 1
        api, version_id, token = self.main.api, self.version_id, self._token
        read_ffmpeg = not self._ffmpeg_read
        self._reading = True
        self._update_busy()

        def show(found):
            if token != self._token:
                return
            self._reading = False
            self._loaded(found)
            self._update_busy()

        def failed(exc):
            if token != self._token:
                return
            self._reading = False
            self._update_busy()
            self.fail(exc, "Could not read the review")

        self.main.background.run(lambda: _read(api, version_id, read_ffmpeg), show, failed)

    def _loaded(self, found: dict[str, Any]) -> None:
        keep = self._result is not None
        self._result = found["result"]
        reviews = self._result["reviews"]
        self._review = reviews[0] if reviews else None
        if "ffmpeg" in found:
            self._ffmpeg, self._ffmpeg_read = found["ffmpeg"], True
        self._refusal = found["refusal"]
        self._thumbnail = found["row"]["thumbnail"]
        self._rows[self.version_id].update(found["row"])
        self._draw_row(self.version_id)
        self.title_label.setText(queue_text(self._rows[self.version_id]))
        self._fill_notes(keep)
        self._gate()
        wanted, self._wanted_note = self._wanted_note, None
        if keep:
            self._show_note_drawing()
            if wanted in self._notes:
                self.go_to_note(wanted)
            return
        self._fill_cameras()
        index, frame = None, None
        if wanted in self._notes:  # asked for before it was read: the picture opens on it
            self._pick_note(wanted)
            index, frame = self._place(self._notes[wanted])
        self._open_media(index or 0, frame or 0)

    def _entries(self) -> list[dict[str, Any]]:
        return (self._review or {}).get("media") or []

    def _entry(self) -> dict[str, Any] | None:
        entries = self._entries()
        return entries[self._media] if self._media < len(entries) else None

    def _gate(self) -> None:
        """Offer what this person may do with the version shown, and say why not."""
        result, review = self._result, self._review
        in_review = review is not None and review["state"] not in (None, "withdrawn")
        writes = bool(result and review and result["may_review"])
        decides = bool(result and in_review and result["may_decide"]) and not self._deciding
        why = ""
        if result is not None and not decides and not self._deciding:
            if not in_review:
                why = NOT_IN_REVIEW
            elif not result["may_review"]:
                why = self._refusal or "You may not review here."
            else:
                why = OWN_VERSION
        self.note_box.setEnabled(writes)
        self.add_note_button.setEnabled(writes)
        self.note_box.setToolTip("" if writes or result is None else self._refusal)
        for button in (self.retake_button, self.approve_button):
            button.setEnabled(decides)
            button.setToolTip(why)
        self.line.setEnabled(decides)
        self.task_done.setVisible(decides and result["may_mark_done"])
        self._name_note_box()

    def _name_note_box(self) -> None:
        label = self._label(self._shown)
        at = f" at frame {label}" if label is not None else ""
        hint = f"Add a note{at} (Ctrl+Enter saves)"
        if hint != self.note_box.placeholderText():
            self.note_box.setPlaceholderText(hint)
            self.note_box.viewport().update()  # Qt leaves the old one on the screen

    # -- the notes -----------------------------------------------------------------------

    def _fill_notes(self, keep: bool = False) -> None:
        """This review's notes, then the open notes of the work's other reviews under a
        fold per version, the newest first. ``keep``: they are shown already, and the folds
        that are open and the place scrolled to stay."""
        result, review = self._result, self._review
        shown = set(self._notes) if keep else set()
        opened = {key for key, fold in self._folds.items() if keep and fold.is_open()}
        offset = self.notes_area.verticalScrollBar().value() if keep else 0
        self._notes, self._note_order, self._note_rows = {}, [], {}
        self._folds, self._pictures = {}, {}
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        row = self._rows.get(self.version_id or "", {})
        self.notes_title.setText(f"Notes on {_number(row)}".strip() if result else "Notes")
        self.decision_label.setText(decision_line(review) if review else "")
        self.decision_label.setVisible(review is not None)
        if result is not None and review is None:
            layout.addWidget(_text(NOT_IN_REVIEW, "muted"))
        for note in (review or {}).get("notes") or []:
            layout.addWidget(self._note_row(note))
        earlier: dict[tuple[int, bool], list[dict[str, Any]]] = {}
        for note in (result or {}).get("open_notes") or []:
            if review is not None and note["review_id"] == review["id"]:
                continue
            key = (int(note["version_number"]), note["version_kind"] == "publish_version")
            earlier.setdefault(key, []).append(note)
        for number, publish in sorted(earlier, reverse=True):
            notes = earlier[(number, publish)]
            said = f"From {'publish ' if publish else ''}v{number:03d}"
            key = f"review_from:{'p' if publish else 'w'}{number}"
            fold = FoldSection(key, said, [(f"{len(notes)} open", "muted")], key in opened)
            fold.header.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            fold.body.setContentsMargins(8, 2, 0, 6)
            for note in notes:
                fold.body.addWidget(self._note_row(note, fold=key))
            self._folds[key] = fold
            layout.addWidget(fold)
        layout.addStretch(1)
        old = self.notes_area.takeWidget()
        self.notes_area.setWidget(content)
        if old is not None:
            old.deleteLater()
        content.ensurePolished()
        layout.activate()  # so that there is something to scroll already
        self.notes_area.verticalScrollBar().setValue(offset)
        if self._note_id not in self._notes:
            self._note_id = None
        self._pick_note(self._note_id, reveal=self._note_id not in shown)
        self._frames_changed()

    def _note_row(self, note: dict[str, Any], fold: str = "") -> QWidget:
        """One note: its tick, frame, who wrote it, its text, picture and replies."""
        note_id = note["id"]
        self._notes[note_id] = {**note, "fold": fold}
        self._note_order.append(note_id)
        row = self._note_rows[note_id] = _Note(note_id)
        row.clicked.connect(lambda: self.go_to_note(note_id))
        row.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        row.customContextMenuRequested.connect(
            lambda at: self._note_menu(note_id).exec(row.mapToGlobal(at))
        )
        line = QHBoxLayout(row)
        line.setContentsMargins(4, 5, 4, 5)
        line.setSpacing(8)
        top = Qt.AlignmentFlag.AlignTop
        tick = QCheckBox()
        tick.setObjectName(f"review_tick:{note_id}")
        tick.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        tick.setChecked(note["resolved"])
        tick.setToolTip("Answered")
        tick.setAccessibleName(f"Answered: {note['text']}")
        # clicked, not toggled: setting it from here asks for nothing.
        tick.clicked.connect(lambda _checked=False: self._ticked(note_id, tick))
        line.addWidget(tick, 0, top)
        column = QVBoxLayout()
        column.setSpacing(3)
        line.addLayout(column, 1)
        frame = f" \u00b7 f{note['frame']}" if note["frame"] is not None else ""
        column.addWidget(_text(f"{note['by_name']}{frame}", "muted"))
        column.addWidget(_text(note["text"] or "Drawing", "muted" if note["resolved"] else ""))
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
            column.addWidget(answer)
        return row

    def _set_picture(self, path: str, label: QLabel) -> None:
        scale = self.devicePixelRatioF()
        found = thumbnails().get(path, round(PICTURE_W * scale), round(PICTURE_H * scale), fit=True)
        if found is not None:
            shown = found.copy()  # the cache's own keeps its ratio of 1
            shown.setDevicePixelRatio(scale)
            label.setPixmap(shown)

    def note_ids(self) -> list[str]:
        """The notes shown, from the top down."""
        return list(self._note_order)

    def _note_menu(self, note_id: str) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Delete note", lambda: self.delete_note(note_id))
        return menu

    def _pick_note(self, note_id: str | None, reveal: bool = True) -> None:
        """Mark a note as the one picked; ``reveal``: open its fold and scroll to it."""
        self._note_id = note_id
        for found, row in self._note_rows.items():
            row.set_picked(found == note_id)
        note = self._notes.get(note_id or "")
        if note is None or not reveal:
            return
        if note["fold"]:
            self._folds[note["fold"]].set_open(True)
        self.notes_area.ensureWidgetVisible(self._note_rows[note_id])

    def _place(self, note: dict[str, Any]) -> tuple[int | None, int | None]:
        """``(media entry, frame)`` where a note is looked at in the review shown; a note
        of another version of the work at the same scene frame."""
        entries = self._entries()
        index, frame = note["media"], note["media_frame"]
        if index is None or not entries:
            return None, None
        if note["review_id"] != (self._review or {}).get("id"):
            index = index if index < len(entries) else self._media
            entry = entries[index]
            if note["frame"] is None or not entry.get("frames"):
                return index, None
            return index, _frame_at(entry, note["frame"])
        return index, frame

    def go_to_note(self, note_id: str) -> None:
        """Pick a note: the picture goes to its frame and shows its drawing. One that is
        not read yet is picked once it is."""
        note = self._notes.get(note_id)
        if note is None:
            self._wanted_note = note_id if self._result is None or self._reading else None
            return
        self._stop()
        self.canvas.keep_text()
        self._pick_note(note_id)
        index, frame = self._place(note)
        if index is not None and index != self._media:
            self.cameras.setCurrentIndex(index)
            self._open_media(index, frame or 0)
        elif frame is not None and self._kind == "frames":
            self._go(frame)
        elif frame is not None and self._preparing:
            self._frame = frame  # where the picture opens
        self._show_note_drawing()

    def _step_note(self, by: int) -> None:
        if not self._note_order:
            return
        if self._note_id in self._note_order:
            at = self._note_order.index(self._note_id) + by
        else:
            at = 0 if by > 0 else len(self._note_order) - 1
        if 0 <= at < len(self._note_order):
            self.go_to_note(self._note_order[at])

    def _show_note_drawing(self) -> None:
        """The picked note's drawing, under the reviewer's own, while its frame is shown."""
        note = self._notes.get(self._note_id or "")
        strokes: list[dict[str, Any]] = []
        if note is not None and note["strokes"] and self.canvas.has_image():
            index, frame = self._place(note)
            if index in (None, self._media) and frame in (None, self._shown):
                strokes = note["strokes"]
        self.canvas.set_strokes(strokes, editable=False)

    # -- the picture ---------------------------------------------------------------------

    def _fill_cameras(self) -> None:
        entries = self._entries()
        self.cameras.clear()
        for entry in entries:
            self.cameras.addItem(Path(str(entry["path"])).stem)
        self.cameras.setVisible(len(entries) > 1)

    def _camera_picked(self, index: int) -> None:
        if index != self._media:
            self._pick_note(None)
            self._open_media(index)

    def _stay_here(self) -> None:
        """Something is drawn or typed about the frame shown: playing stops on it."""
        if self._play.isActive():
            self._stop()
            self._update_busy()

    def _show_held(self) -> None:
        """The stroke has ended: show the picture that waited for it."""
        if self._held:
            self._held = False
            self._show_frame()

    def _swap(self, shown: int | None, image: QImage | None, said: str = "") -> None:
        """Show ``image`` as frame ``shown``, or say ``said`` in its place. The drawing made
        on what was shown is kept for when it is shown again, and the one made on this is
        put back. While something is being drawn, the picture under it stays."""
        if self.canvas.is_drawing():
            self._held = True
            self._frames_changed()
            return
        drawn = self.canvas.strokes()
        if self._drawn_on is not None:
            if drawn:
                self._drafts[self._drawn_on] = drawn
            else:
                self._drafts.pop(self._drawn_on, None)
        self._shown = shown
        self._drawn_on = (self.version_id, self._media, shown) if image is not None else None
        self.canvas.set_message(said if image is None else "")
        self.canvas.set_image(image)
        self.canvas.set_strokes(self._drafts.get(self._drawn_on, []), editable=True)
        self._show_note_drawing()
        self._frames_changed()

    def _close_media(self) -> None:
        """Show nothing, and drop what is on its way for what was shown. A stroke that is
        being drawn ends, and is kept with its frame."""
        self._stop()
        self._held = False
        self.canvas.finish()
        self._media_token += 1
        self._kind, self._store, self._files, self._cached = "none", None, None, []
        self._images, self._loading, self._unreadable = {}, set(), set()
        self._frame, self._pulling, self._preparing, self._play_waits = 0, False, False, False
        self._swap(None, None)
        self.ffmpeg_row.hide()

    def _open_media(self, index: int, frame: int = 0) -> None:
        """Show entry ``index`` of what was sent, at ``frame``."""
        self._close_media()
        entries = self._entries()
        self._media = index if index < len(entries) else 0
        self._frame = frame
        self.cameras.setCurrentIndex(self._media)
        self._frames_changed()
        if not entries:
            self.canvas.set_message(NO_PICTURE)
            return
        entry = entries[self._media]
        if not entry["exists"]:
            self._kind = "missing"
            self.canvas.set_message(MISSING)
            return
        token, thumbnail, ffmpeg = self._media_token, self._thumbnail, self._ffmpeg
        self._preparing = True
        self._update_busy()

        def show(found):
            if token != self._media_token:
                return
            self._preparing = False
            self._prepared(found)
            self._update_busy()

        def failed(exc):
            if token != self._media_token:
                return
            self._preparing = False
            self._update_busy()
            self.fail(exc, "Could not read the preview")

        self.main.background.run(lambda: _prepare(entry, thumbnail, ffmpeg), show, failed)

    def _prepared(self, found: dict[str, Any]) -> None:
        self._kind = found["kind"]
        self.ffmpeg_row.setVisible(found["no_ffmpeg"])
        if self._kind == "still":
            self._swap(None, found["image"], UNREADABLE if found.get("unreadable") else NO_PICTURE)
            return
        self._store, self._files = found.get("store"), found.get("files")
        self._cached = list(found.get("cached") or ())
        self._used_cache = self._used_cache or self._store is not None
        self._go(self._frame)

    def _frame_count(self) -> int:
        """How many frames what is shown has, as far as is known."""
        if self._kind != "frames":
            return 1
        if self._files is not None:
            return len(self._files)
        count = int((self._entry() or {}).get("frames") or 1)
        end = self._store.known_end if self._store is not None else None
        return max(1, count if end is None else min(count, end))

    def _label(self, frame: int | None) -> int | None:
        """The number a frame is shown under: the scene's, as the artist's DCC has it."""
        entry = self._entry()
        if frame is None or entry is None or self._kind != "frames":
            return None
        return frame_label(entry, frame)

    def shown_frame(self) -> int | None:
        """The frame whose picture is on the canvas, from 0; None for a still or nothing."""
        return self._shown

    def _frames_changed(self) -> None:
        """Draw the frame bar, the frame label and the range again."""
        entry, frames = self._entry(), self._kind == "frames"
        count = self._frame_count()
        self.bar.setEnabled(frames and count > 1)
        self.bar.setRange(0, count - 1)
        self.bar.setValue(min(self._frame, count - 1))
        ticks = []
        for note in (self._review or {}).get("notes") or []:
            if note["media"] == self._media and note["media_frame"] is not None:
                ticks.append(note["media_frame"])
        self.bar.set_ticks(ticks if frames else [])
        for button in self.transport:
            button.setEnabled(frames and count > 1)
        label = self._label(self._shown)
        self.frame_label.setText("" if label is None else str(label))
        said = ""
        if frames and entry is not None and label is not None:
            said = f"of {self._label(0)} to {self._label(count - 1)}"
            if entry.get("fps"):
                said += f" \u00b7 {entry['fps']:g} fps"
        self.range_label.setText(said)
        self._name_note_box()

    def _has(self, frame: int) -> bool:
        """Whether ``frame`` can be shown at once."""
        at = bisect_left(self._cached, frame)
        return at < len(self._cached) and self._cached[at] == frame

    def _picture(self, frame: int) -> QImage | None:
        """The picture of ``frame``, None when it is not pulled or read yet."""
        if self._files is not None:
            return self._images.get(frame)
        if self._store is None or not self._has(frame):
            return None
        path = self._store.path(frame)
        image = QImage(str(path)) if path is not None else QImage()
        if image.isNull():  # the cache was emptied under it
            self._cached.remove(frame)
            return None
        return image

    def _nearest(self, frame: int) -> tuple[int, QImage] | None:
        """The frame nearest ``frame`` that can be shown at once, with its picture."""
        while self._cached:
            at = bisect_left(self._cached, frame)
            near = self._cached[max(0, at - 1) : at + 1]
            found = min(near, key=lambda cached: abs(cached - frame))
            image = self._picture(found)
            if image is not None:
                return found, image
        return None

    def _go(self, frame: int) -> None:
        """Move the playhead to ``frame`` and show it, or the nearest frame there is while
        it is pulled."""
        if self._kind != "frames":
            return
        self._frame = max(0, min(frame, self._frame_count() - 1))
        self._show_frame()

    def _move(self, frame: int) -> None:
        """The reviewer goes to ``frame``: no note is picked any more."""
        if self._kind != "frames":
            return
        self.canvas.keep_text()
        self._pick_note(None)
        self._go(frame)

    def _show_frame(self) -> None:
        frame = self._frame
        shown, image = frame, self._picture(frame)
        there = image is not None or frame in self._unreadable
        if not there:
            shown, image = self._nearest(frame) or (None, None)
            self._want(frame)
        if shown is not None and shown != self._shown:
            self._swap(shown, image, UNREADABLE)
        else:
            self._frames_changed()
        if there:
            self._play_waits = False
            self._look_ahead()
        self._update_busy()

    def _look_ahead(self) -> None:
        """Pull the frames after the one shown before they are asked for: the next few for
        a step, most of a window while playing, which uses them up as fast as they come."""
        if self._files is not None:
            self._read_files()
            return
        if self._store is None or self._pulling:
            return
        reach = (3 if self._play.isActive() else 1) * WINDOW // 4
        last = self._frame_count() - 1
        ahead = range(self._frame + 1, min(last, self._frame + reach) + 1)
        missing = next((frame for frame in ahead if not self._has(frame)), None)
        if missing is not None:  # a pull starts a quarter of a window before its frame
            self._want(min(last, missing + WINDOW // 4))

    def _want(self, frame: int) -> None:
        """Pull the window of frames around ``frame``; one pull at a time."""
        if self._files is not None:
            self._read_files()
            return
        if self._pulling or self._store is None:
            return
        store, token = self._store, self._media_token
        self._pulling = True

        def done(paths):
            if token != self._media_token:
                return
            self._pulling = False
            self._cached = sorted({*self._cached, *(int(Path(p).stem) for p in paths)})
            self._pulled(frame)

        def failed(exc):
            if token != self._media_token:
                return
            self._pulling = False
            self._stop()
            self._update_busy()
            self.fail(exc, "Could not read the frames")

        self.main.background.run(lambda: store.ensure(frame), done, failed)

    def _pulled(self, asked: int) -> None:
        """A pull for frame ``asked`` came back: show the playhead's frame if it is there,
        else pull for it, unless that was just tried."""
        count = self._frame_count()
        shorter = self._frame >= count  # the movie ends before the frame asked for
        if shorter:
            self._frame = count - 1
        if self._has(self._frame):
            self._show_frame()
        elif shorter or asked != self._frame:
            self._frames_changed()
            self._want(self._frame)
        else:
            self._stop()
            self.set_status(f"Frame {self._label(self._frame)} could not be read.", error=True)
        self._update_busy()

    def _files_wanted(self) -> list[int]:
        """The frames of the sequence to have in memory, the most needed first. Playing
        goes past the ones that cannot be read, so it looks for others after them."""
        end = self._frame_count()
        reach = end if self._play.isActive() else min(end, self._frame + 1 + AHEAD)
        ahead = (f for f in range(self._frame + 1, reach) if f not in self._unreadable)
        behind = range(self._frame - 1, max(-1, self._frame - 1 - BEHIND), -1)
        return [self._frame, *islice(ahead, AHEAD), *behind]

    def _read_files(self) -> None:
        """Read the wanted frames of the sequence that are not in memory, a few at a time."""
        token = self._media_token

        def read(frame: int, path: str) -> None:
            def done(image):
                if token != self._media_token:
                    return
                self._loading.discard(frame)
                self._file_read(frame, image)

            self._loading.add(frame)
            self.main.background.run(lambda: _load(path), done, lambda _exc: done(None))

        for frame in self._files_wanted():
            if len(self._loading) >= READS:
                return
            if not (frame in self._loading or frame in self._unreadable or self._has(frame)):
                read(frame, self._files[frame])

    def _file_read(self, frame: int, image: QImage | None) -> None:
        """A frame of the sequence was read (None: it cannot be): keep it, and drop those
        that are neither wanted nor near when there are more than ``KEEP``."""
        if image is None:
            self._unreadable.add(frame)
        else:
            self._images[frame] = image
            wanted = set(self._files_wanted())
            order = sorted(self._images, key=lambda f: (f not in wanted, abs(f - self._frame)))
            self._images = {f: self._images[f] for f in order[:KEEP]}
            self._cached = sorted(self._images)
        if frame == self._frame:
            self._show_frame()
        else:
            self._read_files()
        self._update_busy()

    # -- playing -------------------------------------------------------------------------

    def is_playing(self) -> bool:
        return self._play.isActive()

    def toggle_play(self) -> None:
        if self._play.isActive():
            self._stop()
        elif self._kind == "frames" and self._frame_count() > 1:
            self.canvas.keep_text()
            if self._frame >= self._frame_count() - 1:
                self._move(0)  # from the end it plays from the start
            self._pick_note(None)
            fps = float((self._entry() or {}).get("fps") or 24)
            self._play.start(max(1, round(1000 / fps)))
            self.play_button.setText("Stop")

    def _stop(self) -> None:
        self._play.stop()
        self._play_waits = False
        self.play_button.setText("Play")

    def _play_tick(self) -> None:
        """Flip to the next frame that can be read if it is there; else wait for it."""
        following = self._frame + 1
        while following in self._unreadable:
            following += 1
        if following >= self._frame_count():
            self._stop()
        elif self._shown != self._frame:
            pass  # the frame asked for is still on its way
        elif self._has(following):
            self._go(following)
        else:
            self._play_waits = True
            self._want(following)
        self._update_busy()

    # -- writing -------------------------------------------------------------------------

    def _written(self, version_id: str) -> None:
        """Something was written to a version's review: the rest of the hub follows, and
        what is shown is read again. The hub comes first: this window may be closed."""
        self.main.review_written(version_id)
        if not self._gone and version_id == self.version_id:
            self._load()

    def _forget_strokes(self, drawn_on: tuple | None, ids: set[str]) -> None:
        """Strokes were saved in a note: only what was drawn since stays on their frame."""
        kept = [s for s in self._drafts.pop(drawn_on, []) if s["id"] not in ids]
        if kept:
            self._drafts[drawn_on] = kept
        if drawn_on == self._drawn_on:
            self.canvas.remove_strokes(ids)

    def _has_note(self) -> bool:
        """Something is typed or drawn on the frame shown that this person may save."""
        if self._review is None or not self.note_box.isEnabled():
            return False
        return bool(self.note_box.toPlainText().strip() or self.canvas.strokes())

    def save_note(self) -> None:
        """Save what is typed and drawn as a note on the frame shown. What was typed stays
        when it cannot be saved."""
        self.canvas.keep_text()
        if self._saving is not None or not self._has_note():
            return
        review = self._review
        text = self.note_box.toPlainText().strip()
        strokes = self.canvas.strokes()
        params: dict[str, Any] = {"review_id": review["id"], "text": text}
        if self._entries():
            params["media"] = self._media
        if self._shown is not None:
            params["media_frame"] = self._shown
        if strokes:
            params["strokes"] = strokes
        image = self.canvas.burned() if strokes else None
        api, version_id, drawn_on = self.main.api, self.version_id, self._drawn_on
        name = queue_text(self._rows[version_id])
        self._saving = (version_id, text, {stroke["id"] for stroke in strokes})

        def write():
            path = None
            try:
                if image is not None:
                    handle, path = tempfile.mkstemp(prefix="tik-review-", suffix=".png")
                    os.close(handle)
                    if not image.save(path, "PNG"):
                        raise OSError("the picture of the drawing could not be written")
                    params["image_path"] = path
                return api.call("reviews.note", **params)["note"]
            finally:
                if path is not None:  # the engine has its copy
                    with contextlib.suppress(OSError):
                        os.unlink(path)

        def done(note):
            self._saving = None
            self.main.review_written(version_id)  # first: this window may be closed
            if not self._gone:
                saved(note)
            waiting, self._after_note = self._after_note, None
            if waiting is not None:
                waiting[0]()

        def saved(note):
            self._forget_strokes(drawn_on, {stroke["id"] for stroke in strokes})
            if version_id != self.version_id:
                line, typed = self._typed.get(version_id, ("", ""))
                if typed.strip() == text:
                    self._typed[version_id] = (line, "")
                return
            if self.note_box.toPlainText().strip() == text:
                self._set_note_text("")
            self.problem_label.hide()  # "Say what to change.": it is said
            if drawn_on == self._drawn_on:
                self._note_id = note["id"]  # its drawing stays on the picture
            self.set_status("")
            self._load()

        def failed(exc):
            self._saving = None
            waiting, self._after_note = self._after_note, None
            so = f", so {waiting[2]} was not decided" if waiting is not None else ""
            self._write_failed(exc, "Could not save the note", version_id, name, so)
            if waiting is not None:
                waiting[1]()

        self.main.background.run(write, done, failed)

    def _ticked(self, note_id: str, tick: QCheckBox) -> None:
        api, version_id, answered = self.main.api, self.version_id, tick.isChecked()
        name = queue_text(self._rows[version_id])

        def failed(exc):
            with contextlib.suppress(RuntimeError):  # its row was drawn again meanwhile
                tick.setChecked(not answered)
            self._write_failed(exc, "Could not tick the note", version_id, name)

        self.main.background.run(
            lambda: api.call("reviews.resolve", note_ids=[note_id], reopen=not answered),
            lambda _result: self._written(version_id),
            failed,
        )

    def delete_note(self, note_id: str) -> None:
        api, version_id = self.main.api, self.version_id
        name = queue_text(self._rows[version_id])
        self.main.background.run(
            lambda: api.call("reviews.delete_note", note_id=note_id),
            lambda _result: self._written(version_id),
            lambda exc: self._write_failed(exc, "Could not delete the note", version_id, name),
        )

    def decide(self, state: str) -> None:
        """Approve the version shown or ask for a retake, then move to the next row that
        waits. A note being written is saved first, and nothing is decided when it cannot
        be. A refusal is said under the line and the window stays where it is."""
        if self._deciding or self.version_id is None:
            return
        self.canvas.keep_text()
        api, version_id = self.main.api, self.version_id
        name = queue_text(self._rows[version_id])
        params = {
            "version_id": version_id,
            "state": state,
            "note": self.line.text().strip(),
            "task_done": state == "approved"
            and not self.task_done.isHidden()
            and self.task_done.isChecked(),
        }
        self._deciding = version_id
        self.problem_label.hide()

        def done(result):
            self._deciding = None
            said = f"{name}: {NOT_PROMOTED}" if result.get("promotion") == "not_promoted" else ""
            self.main.review_written(version_id, decided=True)
            if self._gone:
                if said:
                    self.main.set_status(said)
                return
            if version_id in self._rows:  # the queue may be another one by now
                self._rows[version_id].setdefault("summary", {})["state"] = result["state"]
                self._draw_row(version_id)
            if version_id != self.version_id:
                self._typed[version_id] = ("", self._typed.get(version_id, ("", ""))[1])
                self._gate()
                if said:
                    self.set_status(said)
                return
            self.line.clear()
            self.task_done.setChecked(False)
            following = self._next_waiting()
            if following is not None:
                self.show_version(following)
            else:
                self._load()
                # True of everything that waits for this person, not only of this window's
                # list (one version, when it was opened away from To review).
                if all(row["version_id"] in self._rows for row in self.main.tree_panel.queue):
                    said = f"{said} {NOTHING_LEFT}".strip()
            self.set_status(said)

        def failed(exc):
            self._deciding = None
            if self._gone:
                self.main.fail(exc, f"{name} was not decided")
                return
            self._gate()
            if version_id != self.version_id:
                self.fail(exc, f"{name} was not decided")
                return
            message = exc.message if isinstance(exc, HubError) else str(exc)
            self.problem_label.setText(message)
            self.problem_label.show()

        def write():
            if not self._gone and version_id == self.version_id and self._has_note():
                note_first()  # typed while another one was being saved
                return
            self.main.background.run(lambda: api.call("reviews.decide", **params), done, failed)

        def not_saved():
            self._deciding = None
            if not self._gone:
                self._gate()

        def note_first():
            self._after_note = (write, not_saved, name)
            self.save_note()

        if self._saving is not None or self._has_note():
            note_first()
        else:
            write()
        self._gate()  # last: the note is saved from fields it closes

    def _next_waiting(self) -> str | None:
        """The next row still in review, looking down from the one shown and then from
        the top."""
        at = self.version_ids.index(self.version_id)
        for vid in (*self.version_ids[at + 1 :], *self.version_ids[:at]):
            if (self._rows[vid].get("summary") or {}).get("state") == "in_review":
                return vid
        return None

    def _open_preview_settings(self) -> None:
        self.main.open_settings("project/preview")
        self._ffmpeg_read = False  # its path may have been set there
        if self.version_id is not None:
            self.show_version(self.version_id)

    # -- keys, closing -------------------------------------------------------------------

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        key, held = event.key(), event.modifiers()
        ctrl = bool(held & Qt.KeyboardModifier.ControlModifier)
        other = held & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)
        if ctrl and key == Qt.Key.Key_Z:
            self.canvas.undo()
        elif ctrl or other:
            super().keyPressEvent(event)
        elif key == Qt.Key.Key_Space:
            self.toggle_play()
        elif key == Qt.Key.Key_Left:
            self._move(self._frame - 1)
        elif key == Qt.Key.Key_Right:
            self._move(self._frame + 1)
        elif key == Qt.Key.Key_Home:
            self._move(0)
        elif key == Qt.Key.Key_End:
            self._move(self._frame_count() - 1)
        elif key == Qt.Key.Key_Up:
            self._step_note(-1)
        elif key == Qt.Key.Key_Down:
            self._step_note(1)
        elif key == Qt.Key.Key_N:
            self.next()
        elif key == Qt.Key.Key_P:
            self.previous()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self.setFocus()  # a click beside the fields hands the keys back
        super().mousePressEvent(event)

    def _unsaved(self) -> bool:
        """Something typed or drawn, on any version, is neither saved nor being saved, or a
        decision still waits for its note: closing the hub or the project would lose it."""
        if self._after_note is not None:
            return True
        typed, drawn = dict(self._typed), dict(self._drafts)
        if self.version_id is not None:
            typed[self.version_id] = (self.line.text(), self.note_box.toPlainText())
        if self._drawn_on is not None:
            drawn[self._drawn_on] = self.canvas.strokes()
        on_its_way, text, ids = self._saving or ("", "", set())
        for version_id, (line, note) in typed.items():
            if line.strip() and version_id != self._deciding:
                return True
            if note.strip() and (version_id, note.strip()) != (on_its_way, text):
                return True
        return any(stroke["id"] not in ids for strokes in drawn.values() for stroke in strokes)

    def leave(self) -> None:
        """Let the window close without asking, and take the question away when it is open:
        nothing can be saved any more."""
        self.leaving = True
        if self._asking:
            for dialog in self.findChildren(FormDialog):
                dialog.reject()

    def may_close(self) -> bool:
        """Whether the window may close: asks when that loses something typed or drawn."""
        if self._asking:  # asked again while the question is open
            return False
        self.canvas.keep_text()
        if self.leaving or not self._unsaved():
            return True
        self._asking = True
        try:
            close = confirm(self, "Close Review", UNSAVED, action="Close", cancel="Keep reviewing")
            self.leaving = close or self.leaving  # ``leave`` may have been called meanwhile
        finally:
            self._asking = False
        return self.leaving

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if not self.may_close():
            event.ignore()
            return
        self._stop()
        self._gone = True
        self._token += 1
        self._media_token += 1
        if self._used_cache and not self.main.background.closed:
            root = default_root()
            self.main.background.run(lambda: FrameStore.trim(root))
        self.closed.emit()
        super().closeEvent(event)
