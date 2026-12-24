"""Assign people (TM5-176): a pop-up list of who can be put on the picked tasks, with a
search. Ticking someone assigns them at once, unticking takes them off; on several tasks a
person on some of them shows half ticked ("on 1 of 3").
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
)

from tik_manager5_hub import theme
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.task_status import avatar_pixmap

__all__ = ["PeoplePicker"]

PERSON_ROLE = Qt.ItemDataRole.UserRole + 7


class _TickDelegate(QStyledItemDelegate):
    """The themed box gets a tick when ticked and a dash when half ticked, so the state
    reads from its mark, not only its fill."""

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        value = index.data(Qt.ItemDataRole.CheckStateRole)
        state = Qt.CheckState(value) if isinstance(value, int) else value  # Qt hands an int
        if state not in (Qt.CheckState.Checked, Qt.CheckState.PartiallyChecked):
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else None
        if style is None:
            return
        box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, widget)
        if box.isEmpty():
            return
        c = QPointF(box.center()) + QPointF(0.5, 0.5)
        r = min(box.width(), box.height()) / 2
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = theme.current()
        ticked = state == Qt.CheckState.Checked
        pen = QPen(QColor(palette.on_accent if ticked else palette.accent), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        path = QPainterPath()
        if ticked:
            path.moveTo(c.x() - r * 0.5, c.y())
            path.lineTo(c.x() - r * 0.12, c.y() + r * 0.4)
            path.lineTo(c.x() + r * 0.55, c.y() - r * 0.42)
        else:
            path.moveTo(c.x() - r * 0.45, c.y())
            path.lineTo(c.x() + r * 0.45, c.y())
        painter.drawPath(path)
        painter.restore()


class PeoplePicker(QDialog):
    """``toggled(principal id, on)`` fires as a person is ticked or unticked."""

    toggled = Signal(str, bool)

    def __init__(
        self,
        people: list[dict[str, Any]],
        tasks: list[dict[str, Any]],
        me: str = "",
        parent=None,
        *,
        title: str = "Assign people",
    ):
        super().__init__(parent)
        # Only Popup: added to a dialog's flags it makes a tool window with a title bar.
        self.setWindowFlags(Qt.WindowType.Popup)
        self.setWindowTitle(title)
        self.people = people
        self.tasks = tasks
        self.me = me
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        head = QHBoxLayout()
        heading = QLabel(title)
        heading.setStyleSheet("font-weight: 600;")
        head.addWidget(heading, 1)
        if len(tasks) > 1:
            count = QLabel(f"{len(tasks)} tasks")
            set_role(count, "muted")
            head.addWidget(count)
        layout.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a person")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.list = QListWidget()
        set_role(self.list, "people")
        self.list.setItemDelegate(_TickDelegate(self.list))
        self.list.setMinimumWidth(300)
        self.list.setMinimumHeight(min(360, 44 * max(3, len(people)) + 8))
        layout.addWidget(self.list, 1)
        self._fill()
        self.list.itemChanged.connect(self._changed)

    def on_tasks(self, person_id: str) -> int:
        """How many of the picked tasks ``person_id`` is on."""
        return sum(
            any(p.get("id") == person_id for p in t.get("assignees") or ()) for t in self.tasks
        )

    def _fill(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        total = len(self.tasks)
        for person in self.people:
            on = self.on_tasks(person["id"])
            name = str(person.get("name") or person["id"])
            lines = [name + (" (you)" if person.get("me") else "")]
            sub = []
            if person.get("type") == "external":
                sub.append("External")
            if not person.get("active", True):
                sub.append("Deactivated")
            if 0 < on < total:
                sub.append(f"on {on} of {total}")
            if sub:
                lines.append(" · ".join(sub))
            item = QListWidgetItem(QIcon(avatar_pixmap(person, self.me, 24)), "\n".join(lines))
            item.setData(PERSON_ROLE, person["id"])
            flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            if not person.get("active", True) and not on:
                flags = Qt.ItemFlag.ItemIsUserCheckable  # nobody new goes on as inactive
            item.setFlags(flags)
            if on == total and total:
                item.setCheckState(Qt.CheckState.Checked)
            elif on:
                item.setCheckState(Qt.CheckState.PartiallyChecked)
            else:
                item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.blockSignals(False)
        self._filter(self.search.text())

    def _filter(self, text: str) -> None:
        words = text.casefold().split()
        for i in range(self.list.count()):
            item = self.list.item(i)
            hay = item.text().casefold()
            item.setHidden(bool(words) and not all(w in hay for w in words))

    def item_for(self, person_id: str) -> QListWidgetItem | None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(PERSON_ROLE) == person_id:
                return item
        return None

    def _changed(self, item: QListWidgetItem) -> None:
        state = item.checkState()
        if state == Qt.CheckState.PartiallyChecked:  # a click goes all the way
            self.list.blockSignals(True)
            item.setCheckState(Qt.CheckState.Checked)
            self.list.blockSignals(False)
            state = Qt.CheckState.Checked
        self.toggled.emit(str(item.data(PERSON_ROLE)), state == Qt.CheckState.Checked)

    def set_tasks(self, tasks: list[dict[str, Any]]) -> None:
        """The picked tasks as the tree now reads them (after a change)."""
        self.tasks = tasks
        self._fill()
