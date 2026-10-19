"""What the hub shows while it reads a project: its name and a busy bar, nothing to click.

The hub opens straight into the last project; the start page ("Set Project") shows only
when there is no project to open or opening it failed."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget

from tik_manager5_hub.theme import set_role

__all__ = ["OpeningPage"]


class OpeningPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        self.label = QLabel("")
        set_role(self.label, "muted")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.label)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # busy, no percentage
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(320, 4)
        layout.addWidget(self.progress, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(2)

    def set_project(self, name: str) -> None:
        self.label.setText(f"Opening {name}...")
