"""What the hub shows before a project is open: open a project folder or a recent one,
make a new project, or import a Tik Manager 4 project."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.theme import set_role

__all__ = ["StartPage"]


class StartPage(QWidget):
    open_folder_requested = Signal()
    open_recent_requested = Signal(str)
    forget_recent_requested = Signal(str)
    #: A recent project that cannot be reached: the user points at where it is now.
    locate_requested = Signal(str)
    new_project_requested = Signal()
    import_tm4_requested = Signal()

    def show_side_card(self, card) -> None:
        """A card beside "Open a project" (the first-run setup, TM5-161)."""
        self.cards_row.insertWidget(1, card, 0, Qt.AlignmentFlag.AlignTop)
        self.cards_row.insertSpacing(2, 16)

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        card = QFrame()
        set_role(card, "panel")
        card.setFixedWidth(560)
        row.addWidget(card, 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        self.cards_row = row
        outer.addLayout(row)
        outer.addStretch(2)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(28, 26, 28, 24)
        layout.setSpacing(10)
        title = QLabel("Open a project")
        set_role(title, "hero")
        layout.addWidget(title)
        hint = QLabel(
            "Pick a project from your projects folder or your bookmarks, or one you opened before."
        )
        hint.setWordWrap(True)
        set_role(hint, "muted")
        layout.addWidget(hint)
        self.open_button = QPushButton("Set Project...")
        set_role(self.open_button, "primary")
        self.open_button.clicked.connect(self.open_folder_requested.emit)
        layout.addWidget(self.open_button)
        more = QHBoxLayout()
        self.new_button = QPushButton("New Project...")
        self.new_button.clicked.connect(self.new_project_requested.emit)
        self.import_button = QPushButton("Import TM4 Project...")
        self.import_button.clicked.connect(self.import_tm4_requested.emit)
        more.addWidget(self.new_button, 1)
        more.addWidget(self.import_button, 1)
        layout.addLayout(more)

        self.recent_title = QLabel("RECENT PROJECTS")
        set_role(self.recent_title, "section")
        layout.addSpacing(8)
        layout.addWidget(self.recent_title)
        self.recent = QListWidget()
        self.recent.setMinimumHeight(140)
        self.recent.itemActivated.connect(
            lambda item: self.open_recent_requested.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        self.recent.itemClicked.connect(
            lambda item: self.open_recent_requested.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        layout.addWidget(self.recent)
        self.opening = QLabel("")
        set_role(self.opening, "muted")
        self.opening.hide()
        layout.addWidget(self.opening)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # busy, no percentage
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        layout.addWidget(self.problem)
        self._missing = ""
        self.locate_button = QPushButton("Moved? Locate it...")
        self.locate_button.setToolTip(
            "Pick the project's folder where it is now. It replaces the old entry in your "
            "recent projects and bookmarks."
        )
        self.locate_button.clicked.connect(lambda: self.locate_requested.emit(self._missing))
        self.locate_button.hide()
        layout.addWidget(self.locate_button)

    def set_recent(self, roots: list[str]) -> None:
        self.recent.clear()
        for root in roots:
            name = os.path.basename(os.path.normpath(root)) or root
            item = QListWidgetItem(f"{name}\n{root}")
            item.setData(Qt.ItemDataRole.UserRole, root)
            item.setToolTip(root)
            self.recent.addItem(item)
        self.recent_title.setVisible(bool(roots))
        self.recent.setVisible(bool(roots))

    def set_problem(self, text: str, missing: str = "") -> None:
        """Show ``text``; with ``missing`` (a project that cannot be reached) also offer
        to locate it."""
        self.problem.setText(text)
        self.problem.setVisible(bool(text))
        self._missing = missing if text else ""
        self.locate_button.setVisible(bool(self._missing))

    def set_opening(self, text: str) -> None:
        """Show that a project is being read (empty text: done)."""
        self.opening.setText(text)
        self.opening.setVisible(bool(text))
        self.progress.setVisible(bool(text))
        self.open_button.setEnabled(not text)
        self.new_button.setEnabled(not text)
        self.import_button.setEnabled(not text)
        self.recent.setEnabled(not text)
