"""The Help menu (TM5-162), mixed into ``MainWindow``.

Help > Documentation, Report a Problem, Keyboard Shortcuts, All Commands, Copy
Diagnostics, Save Diagnostics..., Show Log Folder, Check for Updates..., About, and the
optional support link. Everything here is asked for: nothing opens at start-up, and the
update check never touches the network unless the ``updates.check`` setting is on (the
dialog offers to turn it on). A studio can point Documentation and Report a Problem at its
own wiki and desk (Settings > Help and Support) and turn the support link off.
"""

from __future__ import annotations

import os
import platform
import time
import urllib.parse
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFileDialog, QMenu

from tik_manager5_hub.api import HubError
from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.layout import ui_state

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["DOCS_URL", "ISSUES_URL", "SUPPORT_URL", "HelpActions", "hub_facts"]

REPO = "https://github.com/TikWorks/tik-manager5"
#: Help > Documentation: the documentation index (docs/index.md), read on GitHub (TM5-163).
DOCS_URL = f"{REPO}/blob/main/docs/index.md"
ISSUES_URL = f"{REPO}/issues/new"
SUPPORT_URL = "https://www.patreon.com/c/tikmanager"
#: The automatic check runs at most this often (seconds).
AUTO_EVERY = 24 * 3600


def hub_facts(window: MainWindow) -> dict[str, Any]:
    """What only the hub knows: its version, Qt's, how it is connected and to which DCC."""
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import qVersion

    from tik_manager5.support import logs
    from tik_manager5_hub import __version__

    dcc = window.api.dcc or {}
    facts: dict[str, Any] = {
        "hub_version": __version__,
        "pyside_version": pyside_version,
        "qt_version": qVersion(),
        "hub_python": platform.python_version(),
        "mode": "a DCC's sidecar" if window.api.remote else "this computer (in the hub)",
        "access_mode": str(ui_state(window.settings).get("access_mode") or "shared"),
    }
    if dcc:
        name = display_name(str(dcc.get("name") or dcc.get("dcc") or ""))
        facts["dcc"] = " ".join(p for p in (name, str(dcc.get("version") or "")) if p)
    hub_log = logs.current_log_file()
    if hub_log is not None:
        facts["hub_log_file"] = str(hub_log)
    return facts


class HelpActions:
    # -- the menu ------------------------------------------------------------------------

    def build_help_menu(self: MainWindow, menu: QMenu | None = None) -> QMenu:
        menu = menu or QMenu(self)
        menu.clear()
        menu.addAction("Documentation", self.open_documentation)
        menu.addAction("Report a Problem...", self.report_problem)
        menu.addSeparator()
        menu.addAction("Keyboard Shortcuts", self.show_shortcuts)
        menu.addAction("All Commands...", self.show_palette)
        menu.addAction("Colours and Badges...", lambda: self.show_legend())  # TM5-173
        menu.addSeparator()
        menu.addAction("Copy Diagnostics", self.copy_diagnostics)
        menu.addAction("Save Diagnostics...", self.save_diagnostics)
        menu.addAction("Show Log Folder", self.show_log_folder)
        menu.addSeparator()
        menu.addAction("Check for Updates...", self.check_for_updates)
        if self.help_setting("help", "support_link", True) is not False:
            menu.addAction("Support Tik Manager", self.open_support)
        menu.addAction("About Tik Manager", self.show_about)
        return menu

    def help_setting(
        self: MainWindow,
        section: str,
        key: str,
        default: Any = None,
        resolved: dict[str, Any] | None = None,
    ) -> Any:
        """One resolved setting (user, then project, then studio), from ``resolved``
        (``settings.get``) or read now; ``default`` when it cannot be read."""
        if resolved is None:
            try:
                resolved = self.api.raw("settings.get", handle=self.api.handle)
            except HubError:
                return default
        for item in resolved.get("items", []):
            if item.get("section") == section and item.get("key") == key:
                value = item.get("value")
                return default if value is None else value
        return default

    def open_url(self: MainWindow, url: str) -> bool:
        """Open ``url`` in the browser (tests replace ``_url_opener``)."""
        opener = getattr(self, "_url_opener", None)
        if opener is not None:
            return bool(opener(url))
        return QDesktopServices.openUrl(QUrl(url))

    def open_documentation(self: MainWindow) -> None:
        self.open_url(str(self.help_setting("help", "docs_url", "") or DOCS_URL))

    def open_support(self: MainWindow) -> None:
        self.open_url(SUPPORT_URL)

    def report_problem(self: MainWindow) -> None:
        """Copy the diagnostics, then open the studio's desk or a prefilled issue."""
        text = self.copy_diagnostics(status=False)
        target = str(self.help_setting("help", "issues_url", "") or "")
        if not target:
            facts = self.diagnostics()
            body = (
                "**What happened**\n\n\n**What you expected**\n\n\n**Steps**\n\n\n"
                "**Versions**\n"
                f"- Hub {facts.get('hub_version', '')}, engine {facts.get('engine_version', '')}\n"
                f"- Python {facts.get('python_version', '')}, PySide6 "
                f"{facts.get('pyside_version', '')}\n- {facts.get('os', '')}\n"
                + (f"- {facts['dcc']}\n" if facts.get("dcc") else "")
                + "\nThe full diagnostics are on your clipboard: paste them below, or attach "
                "the zip from Help > Save Diagnostics."
            )
            target = f"{ISSUES_URL}?{urllib.parse.urlencode({'body': body})}"
        self.open_url(target)
        if text:
            self.set_status("The diagnostics are on the clipboard: paste them in the report")

    # -- diagnostics ---------------------------------------------------------------------

    def diagnostics(self: MainWindow) -> dict[str, Any]:
        try:
            facts = dict(self.api.raw("support.diagnostics", handle=self.api.handle))
        except HubError as exc:
            facts = {"engine_error": exc.message}
        facts.update(hub_facts(self))
        return facts

    def copy_diagnostics(self: MainWindow, *, status: bool = True) -> str:
        from tik_manager5.support.diagnostics import as_text

        text = as_text(self.diagnostics())
        QGuiApplication.clipboard().setText(text)
        if status:
            self.set_status("Copied the diagnostics: versions, paths and the log's last lines")
        return text

    def save_diagnostics(self: MainWindow, path: str | None = None) -> None:
        """A zip with the diagnostics, every log file, settings (secrets redacted) and a
        tik verify summary, for the artist to attach to a report."""
        if path is None:
            default = os.path.join(
                os.path.expanduser("~"), f"tik-diagnostics-{time.strftime('%Y%m%d-%H%M')}.zip"
            )
            path, _ = QFileDialog.getSaveFileName(
                self, "Save Diagnostics", default, "Zip files (*.zip)"
            )
            if not path:
                return
        extra = hub_facts(self)
        self.set_status("Writing the diagnostics zip (checking the project too)...")

        def done(result):
            self.last_diagnostics_zip = result.get("path")
            self.set_status(f"Saved the diagnostics: {result.get('path')}")

        self.background.run(
            lambda: self.api.raw(
                "support.bundle", handle=self.api.handle, path=str(path), extra=extra
            ),
            done,
            lambda exc: self.fail(exc, "Could not save the diagnostics"),
        )

    def show_log_folder(self: MainWindow) -> str:
        from tik_manager5.support import logs

        found = logs.current_log_file()
        folder = str(found.parent if found is not None else logs.log_dir())
        os.makedirs(folder, exist_ok=True)
        opener = getattr(self, "_url_opener", None)
        if opener is not None:
            opener(QUrl.fromLocalFile(folder).toString())
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        self.set_status(f"Logs: {folder}")
        return folder

    # -- about and updates ---------------------------------------------------------------

    def show_about(self: MainWindow) -> None:
        from tik_manager5_hub.views.help_dialogs import AboutDialog

        dialog = AboutDialog(
            self.diagnostics(),
            self,
            support=self.help_setting("help", "support_link", True) is not False,
        )
        self.about_dialog = dialog
        dialog.exec()

    def check_for_updates(self: MainWindow) -> None:
        from tik_manager5_hub.views.help_dialogs import UpdateDialog

        dialog = UpdateDialog(self)
        self.update_dialog = dialog
        dialog.start()
        dialog.exec()

    def _check_updates_later(self: MainWindow) -> None:
        """``maybe_check_updates`` with the settings read off the UI thread."""
        if self.api.dcc:
            return
        api = self.api
        self.background.run(
            lambda: api.raw("settings.get", handle=api.handle),
            self.maybe_check_updates,
            lambda _exc: None,
        )

    def maybe_check_updates(self: MainWindow, resolved: dict[str, Any] | None = None) -> bool:
        """At start-up of the standalone hub: check once a day when both updates.check and
        updates.automatic are on. Only a status line; nothing pops up."""
        if self.api.dcc or self.help_setting("updates", "check", False, resolved) is not True:
            return False
        if self.help_setting("updates", "automatic", False, resolved) is not True:
            return False
        ui = ui_state(self.settings)
        last = ui.get("last_update_check")
        now = time.time()
        if isinstance(last, (int, float)) and 0 <= now - last < AUTO_EVERY:
            return False
        ui["last_update_check"] = now
        self.settings.save()

        def done(result):
            if result.get("status") == "newer":
                self.set_status(f"{result.get('message')} Help > Check for Updates.")

        self.background.run(
            lambda: self.api.raw("support.check_updates", handle=self.api.handle),
            done,
            lambda _exc: None,
        )
        return True
