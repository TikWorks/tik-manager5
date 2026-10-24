"""The header's status chips at work (TM5-173): what fills them and what a click opens.

The project chip copies the project's path, shows its folder or opens its settings; the
studio chip opens the studio's settings (or, with no studio, where to set its folder); the
tracker chip shows the last sync's findings (or the tracker settings when none is linked);
the relay chip says what the relay answered and how to set one up; the person chip opens
the user's settings. The studio and relay states are read off the UI thread when a project
opens, after Settings, and every 30 seconds while live updates run.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMenu, QMessageBox

from tik_manager5_hub.api import HubError
from tik_manager5_hub.status import (
    person_chip,
    project_chip,
    relay_chip,
    studio_chip,
    tracker_tone,
)
from tik_manager5_hub.views.status_chips import ChipRow, LegendDialog
from tik_manager5_hub.views.tracker_sync import chip_text

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["CHIP_REFRESH_MS", "StatusActions"]

#: How often the studio and relay chips are read again while live updates run.
CHIP_REFRESH_MS = 30_000


class StatusActions:
    def build_chip_row(self: MainWindow) -> ChipRow:
        from tik_manager5_hub.views.access_chips import PersonChip, StudioChip

        # One studio chip and one person chip: the studio binding and lock state, and the
        # person's role (TM5-121..124), not the principal's type.
        self.person_chip = PersonChip()
        self.studio_chip = StudioChip()
        self.studio_chip.changed.connect(self._studio_chip_changed)
        self._chip_whoami_fresh = False
        self.chips = ChipRow(custom={"studio": self.studio_chip, "person": self.person_chip})
        self.chips.clicked.connect(self.on_chip)
        self.relay_status: dict[str, Any] | None = None
        self.studio_where: dict[str, Any] | None = None
        self._chip_token = 0
        self._chip_timer = QTimer(self, interval=CHIP_REFRESH_MS)
        self._chip_timer.timeout.connect(self.refresh_status_chips)
        return self.chips

    def _studio_chip_changed(self: MainWindow, _status: Any) -> None:
        # The periodic refresh read the person on the worker already: no second read here.
        if not self._chip_whoami_fresh:
            self.person_chip.load(self.api)

    # -- filling -------------------------------------------------------------------------

    def update_chips(self: MainWindow) -> None:
        """Show what is known now: project, person and tracker at once; the studio and the
        relay as last read."""
        is_open = self.api.is_open
        # The studio and person chips show with or without a project (the user's studio).
        for name in ("project", "tracker", "relay"):
            self.chips[name].setVisible(is_open)
        if not self.person_chip.loaded:
            project = self.api.project or {}
            self.chips.set(
                "person", *person_chip(project.get("principal"), project.get("role") or None)
            )
        if not self.studio_chip.loaded:
            project = self.api.project or {}
            self.chips.set("studio", *studio_chip(self.studio_where, project.get("studio")))
        if not is_open:
            self._chip_timer.stop()
            return
        self.chips.set("project", *project_chip(self._project_name, self.api.project_root))
        self.chips.set("relay", *relay_chip(self.relay_status))
        self.show_tracker_status()

    def show_tracker_status(self: MainWindow) -> None:
        """The tracker chip: the last sync's state in words, or "No tracker"."""
        text = chip_text(self.tracker_status)
        if not text and self.api.is_open:
            self.chips.set(
                "tracker",
                "No tracker",
                "muted",
                "No production tracker is linked. Click to link one in Settings.",
            )
            return
        self.chips.set(
            "tracker",
            text,
            tracker_tone(self.tracker_status),
            "The linked production tracker: what the last sync did. Click for its findings.",
        )

    def refresh_status_chips(self: MainWindow) -> None:
        """Read the studio, the person and the relay off the UI thread, then show them.

        ``studio.show`` and ``access.whoami`` take the project lock, which a DCC holds for a
        whole save, and stat the studio share: read on the UI thread they froze the window
        (TM5-44)."""
        if not self.api.is_open:
            return
        self._chip_token += 1
        token, api, handle = self._chip_token, self.api, self.api.handle

        def work():
            where = None
            try:
                where = (api.raw("settings.get", handle=handle).get("where") or {}).get("studio")
            except HubError:
                pass
            if where and where.get("folder"):
                where = {**where, "reachable": os.path.isdir(where["folder"])}
            try:
                relay = api.call("relay.status", handle=handle)
            except HubError:
                relay = None
            # The binding may have changed elsewhere.
            try:
                studio = api.raw("studio.show", handle=handle)
            except HubError:
                studio = None
            try:
                whoami = api.raw("access.whoami", handle=handle)
            except HubError:
                whoami = None
            return where, relay, studio, whoami

        def done(result):
            if token != self._chip_token or not self.api.is_open:
                return
            self.studio_where, self.relay_status, studio, whoami = result
            self.person_chip.show_whoami(whoami)
            self._chip_whoami_fresh = True
            try:
                self.studio_chip.show_status(studio)  # the banner still follows ``changed``
            finally:
                self._chip_whoami_fresh = False
            self.update_chips()

        self.background.run(work, done, lambda _exc: None)
        # Not every half minute in ZBrush: each read would wake it and stall it a moment.
        wakes = getattr(self.api, "wakes_dcc", False)
        if self.live_updates and not wakes and not self._chip_timer.isActive():
            self._chip_timer.start()

    # -- clicks --------------------------------------------------------------------------

    def on_chip(self: MainWindow, name: str) -> Any:
        if name == "project":
            return self.project_chip_menu(exec_menu=True)
        if name == "studio":
            # Settings > Studio > Studio: its identity, binding and Create studio here.
            return self.open_settings("studio/studio")
        if name == "tracker":
            if self.tracker_status and self.tracker_status.get("state") != "not_linked":
                return self.review_tracker()
            return self.open_settings("project/tracker")
        if name == "relay":
            return self.show_relay_status()
        if name == "person":
            return self.open_settings(self.person_chip.page())
        return None

    def project_chip_menu(self: MainWindow, exec_menu: bool = False) -> QMenu:
        root = self.api.project_root
        menu = QMenu(self)
        menu.addAction("Copy Path", self.copy_project_path)
        menu.addAction("Show in Folder", lambda: self.reveal_path(root))
        menu.addSeparator()
        menu.addAction("Project Settings...", lambda: self.open_settings("project/preview"))
        if exec_menu:
            chip = self.chips["project"]
            menu.exec(chip.mapToGlobal(chip.rect().bottomLeft()))
            menu.deleteLater()  # one per click would pile up under the window
        return menu

    def copy_project_path(self: MainWindow) -> str:
        root = self.api.project_root
        QGuiApplication.clipboard().setText(root)
        self.set_status(f"Copied {root}")
        return root

    def show_relay_status(self: MainWindow, exec_dialog: bool = True) -> QMessageBox:
        words, _tone, tip = relay_chip(self.relay_status)
        box = QMessageBox(self)
        box.setWindowTitle("Version number relay")
        box.setText(words)
        box.setInformativeText(
            tip + "\n\nA relay hands out version numbers from one place, for teams on a sync "
            "folder. Set it up with `tik relay use --url ... --secret-file ...` in the "
            "project; `tik relay status` says the same as this chip."
        )
        if exec_dialog:
            box.exec()
            self.refresh_status_chips()
        return box

    def show_legend(self: MainWindow, exec_dialog: bool = True) -> LegendDialog:
        dialog = LegendDialog(self)
        if exec_dialog:
            dialog.exec()
        return dialog
