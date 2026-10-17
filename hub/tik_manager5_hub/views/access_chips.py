"""The header's person chip (TM5-124), studio chip (TM5-121) and the studio lock banner
(TM5-122).

The person chip says who acts, their role in the open project and the access mode
("Anil Yilmaz · Artist · Guardrails"), and warns when TIK_USER or --user, not the login,
named the person.

The chip names the studio that applies, by name and short uid, and its state; clicking it
opens Settings > Studio. A project bound to a studio this machine does not know opens
read-only: the banner says so and offers Locate studio, which accepts only a folder holding
that studio (the same uid).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.status import studio_status_chip, whoami_chip
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.display import set_author_names


def studio_chip_text(status: dict[str, Any] | None) -> str:
    """The engine's own wording (``tik_manager5.engine.access.studio_chip``), so the hub and
    the DCC panel say the same."""
    return studio_status_chip(status)[0]


def _show(chip: QPushButton, words: str, tone: str, tip: str) -> None:
    """Words in a tone, as every status chip of the header (TM5-173)."""
    chip.setText(words)
    chip.setToolTip(tip)
    chip.setProperty("tone", tone)
    set_role(chip, f"status-{tone}")


class StudioChip(QPushButton):
    """The header's one studio chip: ``studio.show`` for the open project (or the user's
    studio folder), its binding, lock state and uid."""

    #: The status just loaded (None: no studio).
    changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__("No studio", parent)
        self.setObjectName("chip:studio")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status: dict[str, Any] | None = None
        self.loaded = False
        _show(self, *studio_status_chip(None))

    def load(self, api: HubApi) -> None:
        try:
            status = api.raw("studio.show", handle=api.handle)
        except HubError:
            status = None
        self.show_status(status)

    def show_status(self, status: dict[str, Any] | None) -> None:
        self.status = status
        self.loaded = True
        _show(self, *studio_status_chip(status))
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


def person_chip_text(whoami: dict[str, Any] | None) -> str:
    """``Anil Yilmaz · Artist · Guardrails``: the engine's chip without the studio part,
    which the studio chip beside it shows."""
    return whoami_chip(whoami)[0]


class PersonChip(QPushButton):
    """The header's one person chip: ``access.whoami`` for the open project (or the user's
    studio), with the person's role rather than the principal's type."""

    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setObjectName("chip:person")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.whoami: dict[str, Any] | None = None
        self.loaded = False
        set_role(self, "status-muted")

    def load(self, api: HubApi) -> None:
        try:
            whoami = api.raw("access.whoami", handle=api.handle)
        except HubError:
            whoami = None
        self.show_whoami(whoami)

    def page(self) -> str:
        studio = (self.whoami or {}).get("studio") or {}
        return "studio/people" if studio.get("exists") else "studio/studio"

    def show_whoami(self, whoami: dict[str, Any] | None) -> None:
        self.whoami = whoami
        self.loaded = whoami is not None
        set_author_names((whoami or {}).get("names"))
        _show(self, *whoami_chip(whoami))
