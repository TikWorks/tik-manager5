"""Send to Review (TM5-200): the dialog that sends a work version or publish version, and
the tick list of open review notes it shares with New Version and Publish Scene.

Imported only when one of them is opened (``actions.ReviewActions``). The dialog is told the
answer of ``reviews.send_options`` and hands back what to send; it never calls the engine.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.details_parts import icon
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.people_picker import PeoplePicker
from tik_manager5_hub.views.thumbs import thumbnails

__all__ = ["OpenNotes", "SendReviewDialog", "note_line"]

#: The box the version's thumbnail fits in.
THUMB_W, THUMB_H = 160, 90
#: A note's row, and how many show before the list scrolls.
ROW_H, MOST_ROWS = 24, 6
#: How many names the "For" button spells out.
MOST_NAMES = 3


def note_line(note: dict[str, Any]) -> str:
    """``v012 · f1004 · arm pops``; ``publish v003 · ...`` for a publish version's note, and
    no frame for a note on the whole version."""
    number = f"v{int(note['version_number']):03d}"
    if note["version_kind"] == "publish_version":
        number = f"publish {number}"
    frame = "" if note.get("frame") is None else f"f{note['frame']}"
    text = " ".join(str(note.get("text") or "").split()) or "Drawing"
    return " · ".join(part for part in (number, frame, text) if part)


class _NoteTick(QCheckBox):
    """A tick box whose text is cut to one line instead of holding its dialog wide."""

    def __init__(self, note: dict[str, Any]):
        super().__init__()
        self.note_id = str(note["id"])
        self.line = note_line(note)
        self.setObjectName(f"open_note:{self.note_id}")
        self.setAccessibleName(self.line)
        self.setToolTip(str(note.get("text") or ""))
        self.setFixedHeight(ROW_H)
        self._cut()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        return QSize(120, ROW_H)

    minimumSizeHint = sizeHint  # noqa: N815 - Qt's name

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._cut()

    def _cut(self) -> None:
        style, metric = self.style(), QStyle.PixelMetric
        room = self.width() - 4
        room -= style.pixelMetric(metric.PM_IndicatorWidth, None, self)
        room -= style.pixelMetric(metric.PM_CheckBoxLabelSpacing, None, self)
        shown = self.fontMetrics().elidedText(self.line, Qt.TextElideMode.ElideRight, room)
        self.setText(shown.replace("&", "&&"))


class OpenNotes(QWidget):
    """The review notes nobody answered yet on a work, each with a tick box for "this version
    answers it". Hidden while there are none."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("open_notes")
        # No taller than its rows: room to spare in the dialog is not put around the heading.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._ticks: list[_NoteTick] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(4)
        heading = QLabel("Open notes on this work")
        set_role(heading, "section")
        layout.addWidget(heading)
        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self._scroll)
        self.hide()

    def set_notes(self, notes: list[dict[str, Any]], ticked: Collection[str] = ()) -> None:
        """Show ``reviews.open_notes``' rows, none ticked but the ids in ``ticked``."""
        rows = QWidget()
        column = QVBoxLayout(rows)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._ticks = [_NoteTick(note) for note in notes]
        for tick in self._ticks:
            tick.setChecked(tick.note_id in ticked)
            column.addWidget(tick)
        column.addStretch(1)
        self._scroll.setWidget(rows)  # deletes the rows shown before
        self._scroll.setFixedHeight(min(len(notes), MOST_ROWS) * ROW_H)
        self.setVisible(bool(notes))

    def ticked(self) -> list[str]:
        """The ids of the ticked notes."""
        return [tick.note_id for tick in self._ticks if tick.isChecked()]


def _own_previews(version: dict[str, Any]) -> bool:
    """A publish version that wrote its own preview: the reviewers get that one."""
    body = (version.get("record") or {}).get("body") or {}
    return version.get("kind") == "publish_version" and bool(body.get("previews"))


class SendReviewDialog(FormDialog):
    """``options`` is ``reviews.send_options``' answer. ``chosen`` holds ``values()`` as they
    were when Send was pressed, for ``apply``, which runs off the UI thread.

    From a DCC's menu (``scene_dialogs``): ``changed`` names the version the scene has
    unsaved changes on top of, and offers New Version first; ``can_preview`` offers Create
    Preview first when there is no preview. Either closes the dialog with its ``choice``, and
    ``kept``, the ``values()`` it had, fills the one that opens after it."""

    def __init__(
        self,
        parent: QWidget | None,
        options: dict[str, Any],
        version: dict[str, Any],
        *,
        changed: str = "",
        can_preview: bool = False,
        kept: dict[str, Any] | None = None,
    ):
        kept = kept or {}
        name = str(version.get("label") or version.get("number_text") or "")
        super().__init__(parent, "Send to Review", name, action="Send")
        self.busy_text = "Sending..."
        self.chosen: dict[str, Any] = {}
        #: The ids of the people asked; none: everyone.
        self.reviewers: list[str] = list(kept.get("reviewers") or [])
        self._people = list(options.get("people") or [])
        self._picker: PeoplePicker | None = None
        self._thumb_path = str(version.get("thumb") or version.get("thumbnail_path") or "")
        self._thumb = QLabel()
        self._thumb.hide()
        self.body.addWidget(self._thumb)
        if changed:
            # What it says matters more than a hint does: in the text's own colour.
            set_role(
                self.add_hint("changed", f"The scene has changes that are not in {changed}."), ""
            )
            self.add_choice_button("new_version", "New Version first")

        previews = list(options.get("previews") or [])
        self._only_preview = previews[0]["id"] if len(previews) == 1 else None
        if len(previews) > 1:
            count = len(previews)
            names = [p.get("label") or f"Preview {count - i}" for i, p in enumerate(previews)]
            names[0] += " (newest)"
            choices = [(text, p["id"]) for text, p in zip(names, previews)]
            self.add_choice("preview", "Preview", choices, kept.get("preview"))
        elif not previews and not _own_previews(version):
            self.add_hint("no_preview", "No preview: reviewers will see the thumbnail.")
            if can_preview:
                self.add_choice_button("preview", "Create Preview first")
        self.add_text("note", "Note", str(kept.get("note") or ""), "What to look at")

        self._label("For")
        self.people_button = QPushButton()
        self.people_button.setObjectName("review_for")
        self.people_button.setIcon(icon("chevron-down", None, 14))
        self.people_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        set_role(self.people_button, "small-menu")
        self.people_button.clicked.connect(self.pick_people)
        row = QHBoxLayout()
        row.addWidget(self.people_button)
        row.addStretch(1)
        self.body.addLayout(row)
        self._extras.append(self.people_button)
        self._show_people()

        self.open_notes = OpenNotes()
        self.add_widget(self.open_notes)
        self.open_notes.set_notes(list(options.get("open_notes") or []), kept.get("answered") or ())
        # Last: a thumbnail read while icons load on this thread can hang both (views.thumbs).
        if self._thumb_path:
            thumbnails().loaded.connect(self._thumbnail_loaded)
            self._show_thumbnail()

    def values(self) -> dict[str, Any]:
        """What ``reviews.send`` takes beside the version."""
        return {
            "note": self.value("note").strip(),
            "preview": self.value("preview") if "preview" in self.fields else self._only_preview,
            "reviewers": list(self.reviewers),
            "answered": self.open_notes.ticked(),
        }

    def _on_ok(self) -> None:
        self.chosen = self.values()  # widgets are read here, on the UI thread
        super()._on_ok()

    # -- who it is for -------------------------------------------------------------------

    def pick_people(self) -> PeoplePicker:
        """The people list under the "For" button: a tick asks that person."""
        if self._picker is None:
            me = next((p["id"] for p in self._people if p.get("me")), "")
            self._picker = PeoplePicker(self._people, [{}], me, parent=self, title="For")
            self._picker.toggled.connect(lambda person, on: self._ask(person, on))
        self._picker.move(self.people_button.mapToGlobal(self.people_button.rect().bottomLeft()))
        self._picker.show()
        return self._picker

    def _ask(self, person_id: str, on: bool) -> None:
        self.reviewers = [p for p in self.reviewers if p != person_id]
        if on:
            self.reviewers.append(person_id)
        self._show_people()

    def _show_people(self) -> None:
        by_id = {p["id"]: str(p.get("name") or p["id"]) for p in self._people}
        names = [by_id[person] for person in self.reviewers]
        text = ", ".join(names[:MOST_NAMES]) or "Everyone"
        if len(names) > MOST_NAMES:
            text += f" +{len(names) - MOST_NAMES}"
        self.people_button.setText(text.replace("&", "&&"))
        self.people_button.setToolTip(", ".join(names) or "Everyone who may review")

    # -- the thumbnail -------------------------------------------------------------------

    def _show_thumbnail(self) -> None:
        scale = self.devicePixelRatioF()
        size = round(THUMB_W * scale), round(THUMB_H * scale)
        found = thumbnails().get(self._thumb_path, *size, fit=True)
        if found is not None:
            shown = found.copy()  # the cache's own keeps its ratio of 1
            shown.setDevicePixelRatio(scale)
            self._thumb.setPixmap(shown)
            self._thumb.show()

    def _thumbnail_loaded(self, path: str) -> None:
        if path == self._thumb_path:
            self._show_thumbnail()
