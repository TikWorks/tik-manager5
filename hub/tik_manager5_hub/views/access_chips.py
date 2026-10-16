"""The header's studio chip (TM5-121) and the studio lock banner (TM5-122).

The chip names the studio that applies, by name and short uid, and its state; clicking it
opens Settings > Studio. A project bound to a studio this machine does not know opens
read-only: the banner says so and offers Locate studio, which accepts only a folder holding
that studio (the same uid).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.studio_page import studio_state_text


def studio_chip_text(status: dict[str, Any] | None) -> str:
    """The engine's own wording (``tik_manager5.engine.access.studio_chip``), so the hub and
    the DCC panel say the same."""
    from tik_manager5.engine.access import studio_chip

    choice = (status or {}).get("choice") or {}
    if choice.get("locked"):
        return f"{status.get('name') or 'Studio'} · {status.get('short_uid', '')} · not found"
    return studio_chip(status)


class StudioChip(QPushButton):
    """Shows ``studio.show`` for the open project (or the user's studio folder)."""

    #: The status just loaded (None: no studio).
    changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__("No studio", parent)
        self.setFlat(True)
        self.status: dict[str, Any] | None = None
        set_role(self, "chip")

    def load(self, api: HubApi) -> None:
        try:
            status = api.raw("studio.show", handle=api.handle)
        except HubError:
            status = None
        self.show_status(status)

    def show_status(self, status: dict[str, Any] | None) -> None:
        self.status = status
        self.setText(studio_chip_text(status))
        choice = (status or {}).get("choice") or {}
        lines = [choice.get("text") or studio_state_text(status)]
        if status:
            lines.append(status.get("folder", ""))
            if status.get("uid"):
                lines.append(f"Studio id {status['uid']}")
        self.setToolTip("\n".join(line for line in lines if line))
        bad = bool(status) and (
            bool(choice.get("locked")) or not status.get("reachable") or status.get("damaged")
        )
        set_role(self, "danger" if bad else "chip")
        self.changed.emit(status)


class StudioLockBanner(QFrame):
    """Shown while the open project is read-only because its studio is unknown here."""

    located = Signal()

    def __init__(self, api: HubApi, parent=None):
        super().__init__(parent)
        self.api = api
        set_role(self, "banner")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 8, 16, 8)
        self.text = QLabel("")
        self.text.setWordWrap(True)
        self.locate_button = QPushButton("Locate studio...")
        self.locate_button.clicked.connect(lambda: self.locate())
        row.addWidget(self.text, 1)
        row.addWidget(self.locate_button)
        self.hide()

    def show_for(self, status: dict[str, Any] | None) -> None:
        locked = ((status or {}).get("choice") or {}).get("locked") or ""
        self.text.setText(locked)
        self.setVisible(bool(locked) and self.api.is_open)

    def locate(self, folder: str | None = None) -> bool:
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "Where is the studio folder?")
        if not folder:
            return False
        try:
            self.api.call("studio.locate", folder=folder)
        except HubError as exc:
            self.text.setText(exc.message)
            return False
        self.located.emit()
        return True
