"""The task bar above a task's works (TM5-176): its status (a button with the four
statuses) and the people on it (a chip each, × takes them off, + opens the picker).

A task a production tracker owns shows both read only, with "From <tracker>".
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolButton,
    QWidget,
)

from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.task_status import (
    STATUS_LABELS,
    STATUSES,
    avatar_pixmap,
    status_icon,
    status_of,
)

__all__ = ["TaskBar"]


class TaskBar(QWidget):
    """``status_picked(status)``, ``unassign(principal id)`` and ``assign_clicked()``."""

    status_picked = Signal(str)
    unassign = Signal(str)
    assign_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.node: dict[str, Any] | None = None
        self.locked = ""
        self.chips: dict[str, QFrame] = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(6)
        self.status_button = QPushButton("")
        set_role(self.status_button, "task-status")
        self.status_menu = QMenu(self.status_button)
        for status in STATUSES:
            action = self.status_menu.addAction(
                status_icon(status), STATUS_LABELS[status], lambda s=status: self._pick(s)
            )
            action.setCheckable(True)
            action.setData(status)
        self.status_button.setMenu(self.status_menu)
        row.addWidget(self.status_button)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        set_role(divider, "divider")
        divider.setFixedHeight(18)
        row.addWidget(divider)
        self.people_row = QHBoxLayout()
        self.people_row.setSpacing(6)
        row.addLayout(self.people_row)
        self.add_button = QPushButton("+")
        set_role(self.add_button, "round")
        self.add_button.setToolTip("Assign people")
        self.add_button.setAccessibleName("Assign people")
        self.add_button.clicked.connect(self.assign_clicked.emit)
        row.addWidget(self.add_button)
        row.addStretch(1)
        self.lock_label = QLabel("")
        set_role(self.lock_label, "muted")
        row.addWidget(self.lock_label)
        self.hide()

    def _pick(self, status: str) -> None:
        if self.node is not None and status != status_of(self.node):
            self.status_picked.emit(status)

    def set_task(self, node: dict[str, Any] | None, me: str = "", locked: str = "") -> None:
        """Show ``node``'s status and people (None hides the bar). ``locked``: the tracker
        that owns the task; then nothing here can be changed."""
        self.node = node
        self.locked = locked
        self.setVisible(node is not None)
        if node is None:
            return
        status = status_of(node)
        self.status_button.setIcon(status_icon(status))
        self.status_button.setText(STATUS_LABELS[status] + ("" if locked else "  ▾"))
        for action in self.status_menu.actions():
            action.setChecked(action.data() == status)
        self.status_button.setEnabled(not locked)
        while self.people_row.count():
            widget = self.people_row.takeAt(0).widget()
            if widget is not None:  # gone now, not at the next event loop turn
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.chips = {}
        for person in node.get("assignees") or []:
            chip = self._chip(person, me, removable=not locked)
            self.people_row.addWidget(chip)
            self.chips[person["id"]] = chip
        self.add_button.setVisible(not locked)
        tip = f"Assignments and status come from {locked}. Change them there, then sync."
        self.lock_label.setText(f"Managed by {locked}" if locked else "")
        self.lock_label.setToolTip(tip if locked else "")
        self.status_button.setToolTip(tip if locked else "Set this task's status")

    def _chip(self, person: dict[str, Any], me: str, removable: bool) -> QFrame:
        chip = QFrame()
        set_role(chip, "person-chip")
        layout = QHBoxLayout(chip)
        layout.setContentsMargins(3, 2, 6 if not removable else 2, 2)
        layout.setSpacing(5)
        avatar = QLabel()
        avatar.setPixmap(avatar_pixmap(person, me))
        layout.addWidget(avatar)
        name = str(person.get("name") or person.get("id"))
        layout.addWidget(QLabel(name + (" (you)" if me and person.get("id") == me else "")))
        if removable:
            remove = QToolButton()
            remove.setText("×")
            set_role(remove, "chip-x")
            remove.setToolTip(f"Unassign {name}")
            remove.setAccessibleName(f"Unassign {name}")
            remove.setCursor(Qt.CursorShape.PointingHandCursor)
            remove.clicked.connect(lambda _c=False, pid=person["id"]: self.unassign.emit(pid))
            layout.addWidget(remove)
        return chip
