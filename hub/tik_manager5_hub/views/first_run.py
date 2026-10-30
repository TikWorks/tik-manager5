"""The first-run card on the start page (TM5-161).

TM4 opens a blocking dialog asking for its commons folder before anything works. Here a
card beside "Open a project" explains and sets the three things a studio decides once:
where projects live, the studio folder (shared settings, templates and plugins; optional)
and how people are known (a shared folder on the honour system, or a studio server).
It also lists the DCCs it found. Every step can be skipped and the card never shows
again once done or dismissed; it never appears when a DCC starts the hub.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from tik_manager5_hub.theme import set_role

__all__ = ["ACCESS_MODES", "FirstRunCard"]

ACCESS_MODES = (
    (
        "shared",
        "Shared folder (honour system)",
        "Everyone with the folder can work; names come from each computer's login.",
    ),
    (
        "server",
        "Studio server (sign in)",
        "People sign in to the studio's server, which decides who may do what.",
    ),
)


def _heading(text: str) -> QLabel:
    label = QLabel(text)
    set_role(label, "section")
    return label


def _muted(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    set_role(label, "muted")
    return label


class FirstRunCard(QFrame):
    """Emits ``done(choices)`` with ``{projects_root, studio_folder, access_mode}``, or
    ``skipped()``."""

    done = Signal(dict)
    skipped = Signal()

    def __init__(
        self,
        projects_root: str = "",
        studio_folder: str = "",
        found_dccs: list[tuple[str, str]] | None = None,
        describe_studio: Callable[[str], str] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        set_role(self, "panel")
        self.setObjectName("first_run")
        self.setFixedWidth(560)
        self.describe_studio = describe_studio or (lambda folder: "")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 22)
        layout.setSpacing(8)
        title = QLabel("Set up Tik Manager")
        set_role(title, "hero")
        layout.addWidget(title)
        layout.addWidget(
            _muted(
                "Three choices a studio makes once. Each can be skipped and changed later in "
                "Settings."
            )
        )

        layout.addSpacing(4)
        layout.addWidget(_heading("1. WHERE PROJECTS LIVE"))
        layout.addWidget(_muted("The folder Set Project lists, usually on the shared drive."))
        self.projects_root = self._folder_row(layout, projects_root, "projects_root")

        layout.addWidget(_heading("2. STUDIO FOLDER (OPTIONAL)"))
        layout.addWidget(
            _muted(
                "Settings, templates and plugins shared by every project: TM4's commons "
                "folder. Pick the studio's, or an empty folder to start one."
            )
        )
        self.studio_folder = self._folder_row(layout, studio_folder, "studio_folder")
        self.studio_note = _muted("")
        self.studio_note.setObjectName("studio_note")
        layout.addWidget(self.studio_note)
        # Describing stats the folder (a partly typed share path can hang): once typing pauses.
        self._describe_timer = QTimer(self, singleShot=True, interval=250)
        self._describe_timer.timeout.connect(self._describe)
        self.studio_folder.textChanged.connect(lambda _text: self._describe_timer.start())
        self._describe()

        layout.addWidget(_heading("3. HOW PEOPLE ARE KNOWN"))
        self.access = QButtonGroup(self)
        self.access_buttons: dict[str, QRadioButton] = {}
        for key, text, help_text in ACCESS_MODES:
            button = QRadioButton(text)
            button.setToolTip(help_text)
            self.access.addButton(button)
            self.access_buttons[key] = button
            layout.addWidget(button)
        self.access_buttons["shared"].setChecked(True)

        layout.addWidget(_heading("APPLICATIONS FOUND"))
        found = found_dccs or []
        text = (
            ", ".join(f"{name} ({os.path.basename(path)})" for name, path in found)
            if found
            else "None yet. Set their paths in Settings > DCC Applications."
        )
        self.dccs_label = _muted(text)
        self.dccs_label.setObjectName("found_dccs")
        layout.addWidget(self.dccs_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.skip_button = QPushButton("Skip for Now")
        self.skip_button.clicked.connect(self.skipped.emit)
        self.done_button = QPushButton("Done")
        set_role(self.done_button, "primary")
        self.done_button.clicked.connect(lambda: self.done.emit(self.choices()))
        buttons.addWidget(self.skip_button)
        buttons.addWidget(self.done_button)
        layout.addLayout(buttons)

    def _folder_row(self, layout: QVBoxLayout, value: str, name: str) -> QLineEdit:
        row = QHBoxLayout()
        edit = QLineEdit(value)
        edit.setObjectName(name)
        edit.setPlaceholderText("Not set")
        browse = QPushButton("Choose...")
        browse.clicked.connect(lambda: self._browse(edit))
        row.addWidget(edit, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        return edit

    def _browse(self, edit: QLineEdit) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder", edit.text())
        if chosen:
            edit.setText(os.path.normpath(chosen))

    def _describe(self, _text: str = "") -> None:
        folder = self.studio_folder.text().strip()
        self.studio_note.setText(self.describe_studio(folder) if folder else "")
        self.studio_note.setVisible(bool(folder))

    def choices(self) -> dict[str, Any]:
        mode = next((k for k, b in self.access_buttons.items() if b.isChecked()), "shared")
        return {
            "projects_root": self.projects_root.text().strip(),
            "studio_folder": self.studio_folder.text().strip(),
            "access_mode": mode,
        }
