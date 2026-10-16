"""The header's studio chip (TM5-121): which studio applies, by name and short uid, and its
state. Clicking it opens Settings > Studio."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QPushButton

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.studio_page import studio_state_text


def studio_chip_text(status: dict[str, Any] | None) -> str:
    """The engine's own wording (``tik_manager5.engine.access.studio_chip``), so the hub and
    the DCC panel say the same; the hub may talk to a DCC's engine, so it is mirrored here
    only when the engine package is not importable."""
    try:
        from tik_manager5.engine.access import studio_chip
    except ImportError:  # pragma: no cover - the hub always ships the engine
        return (status or {}).get("name") or "No studio"
    return studio_chip(status)


class StudioChip(QPushButton):
    """Shows ``studio.show`` for the open project (or the user's studio folder)."""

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
        lines = [studio_state_text(status)]
        if status:
            lines.append(status.get("folder", ""))
            if status.get("uid"):
                lines.append(f"Studio id {status['uid']}")
        self.setToolTip("\n".join(line for line in lines if line))
        bad = bool(status) and (not status.get("reachable") or status.get("damaged"))
        set_role(self, "danger" if bad else "chip")
