"""Help > About and Help > Check for Updates (TM5-162).

About shows the versions an artist is asked for first and copies the full diagnostics.
Check for Updates asks the sidecar (``support.check_updates``) on a background thread, so
a slow or missing network never freezes the hub; when the check is off it says so and
offers to turn it on, and nothing is fetched until then. A studio-approved version is
named as such. An installer is downloaded only when its SHA-256 matches the feed's, then
handed to the system to run.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import BRAND_ORANGE, set_role

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["AboutDialog", "UpdateDialog"]


def _label(text: str, role: str = "", *, selectable: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    if role:
        set_role(label, role)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class AboutDialog(QDialog):
    """Versions, the licence, links, and Copy Diagnostics."""

    def __init__(self, diag: dict[str, Any], parent: QWidget | None = None, *, support=True):
        super().__init__(parent)
        from tik_manager5_hub.help import DOCS_URL, REPO, SUPPORT_URL

        self.window_ = parent
        self.setWindowTitle("About Tik Manager")
        self.resize(560, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(10)
        layout.addWidget(_label("Tik Manager 5", "hero"))
        layout.addWidget(
            _label(
                "Projects, works and publishes for every DCC in a studio: one hub "
                "everywhere, records you can trust offline.",
                "muted",
            )
        )
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(4)
        self.rows: dict[str, QLabel] = {}
        qt = " ".join(
            p
            for p in (
                str(diag.get("pyside_version") or ""),
                f"(Qt {diag['qt_version']})" if diag.get("qt_version") else "",
            )
            if p
        )
        for name, value in (
            ("Hub", diag.get("hub_version")),
            ("Engine", diag.get("engine_version")),
            ("Python", diag.get("python_version")),
            ("PySide6", qt),
            ("System", diag.get("os")),
            ("DCC", diag.get("dcc")),
            ("Log file", diag.get("hub_log_file") or diag.get("log_file")),
        ):
            if not value:
                continue
            label = _label(str(value), selectable=True)
            self.rows[name] = label
            form.addRow(_label(name, "muted"), label)
        layout.addLayout(form)
        color = BRAND_ORANGE

        def link(url: str, text: str) -> str:
            return f'<a href="{url}" style="color:{color}; text-decoration:none">{text}</a>'

        links = _label(
            f"{link(DOCS_URL, 'Documentation')} &nbsp;·&nbsp; "
            f"{link(REPO, 'Source code')} &nbsp;·&nbsp; {link(REPO + '/issues', 'Issues')}"
        )
        links.setOpenExternalLinks(True)
        layout.addWidget(links)
        layout.addWidget(
            _label(
                "Free software under the GNU Lesser General Public License, version 3. "
                "Qt for Python (PySide6) is under the LGPL v3 as well.",
                "muted",
            )
        )
        self.support = None
        if support:
            self.support = _label(
                f"Tik Manager is made by volunteers. {link(SUPPORT_URL, 'Support it')} "
                "if it helps your studio.",
                "muted",
            )
            self.support.setObjectName("support_link")
            self.support.setOpenExternalLinks(True)
            layout.addWidget(self.support)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.copy_button = QPushButton("Copy Diagnostics")
        self.copy_button.clicked.connect(self.copy)
        close = QPushButton("Close")
        set_role(close, "primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def copy(self) -> None:
        if self.window_ is not None and hasattr(self.window_, "copy_diagnostics"):
            self.window_.copy_diagnostics()
        self.copy_button.setText("Copied")


class UpdateDialog(QDialog):
    """Help > Check for Updates."""

    def __init__(self, window: MainWindow):
        super().__init__(window)
        self.window_ = window
        self.result_: dict[str, Any] | None = None
        self.downloaded: str | None = None
        self.setWindowTitle("Check for Updates")
        self.resize(560, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(10)
        layout.addWidget(_label("Check for Updates", "title"))
        self.status = _label("Checking...", selectable=True)
        self.status.setObjectName("update_status")
        layout.addWidget(self.status)
        self.detail = _label("", "muted", selectable=True)
        self.detail.setObjectName("update_detail")
        layout.addWidget(self.detail)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setObjectName("update_notes")
        self.notes.setVisible(False)
        layout.addWidget(self.notes, 1)
        layout.addStretch(0)

        buttons = QHBoxLayout()
        self.turn_on_button = QPushButton("Turn On the Update Check")
        self.turn_on_button.setToolTip(
            "Sets Settings > Updates > Check for updates for you; the studio can still "
            "choose the channel and the version it approves."
        )
        self.turn_on_button.clicked.connect(self.turn_on)
        self.page_button = QPushButton("Release Page")
        self.page_button.clicked.connect(self.open_page)
        self.download_button = QPushButton("Download Installer")
        self.download_button.clicked.connect(self.download)
        self.run_button = QPushButton("Run Installer")
        self.run_button.clicked.connect(self.run_installer)
        self.check_button = QPushButton("Check Again")
        self.check_button.clicked.connect(self.start)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        for button in (
            self.turn_on_button,
            self.page_button,
            self.download_button,
            self.run_button,
            self.check_button,
        ):
            button.setVisible(False)
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    # -- checking ------------------------------------------------------------------------

    def start(self) -> None:
        """Ask the sidecar on a background thread (it makes no call when the check is off)."""
        self.status.setText("Checking...")
        self.detail.setText("")
        for button in (self.turn_on_button, self.page_button, self.download_button):
            button.setVisible(False)
        self.check_button.setEnabled(False)
        api = self.window_.api
        self.window_.background.run(
            lambda: api.raw("support.check_updates", handle=api.handle),
            self.show_result,
            self.show_failure,
        )

    def show_failure(self, exc: BaseException) -> None:
        message = exc.message if isinstance(exc, HubError) else str(exc)
        self.status.setText(f"Could not check: {message}")
        self.check_button.setVisible(True)
        self.check_button.setEnabled(True)

    def show_result(self, result: dict[str, Any]) -> None:
        self.result_ = result
        status = result.get("status")
        release = result.get("release") or {}
        current = result.get("current") or ""
        self.check_button.setEnabled(True)
        self.check_button.setVisible(status != "off")
        self.turn_on_button.setVisible(status == "off")
        if status == "off":
            self.status.setText("The update check is off, so nothing was fetched.")
            self.detail.setText(
                f"You have {current}. Studios that work offline keep the check off. Turn it "
                "on to ask the update feed (Settings > Updates names the channel, the feed "
                "and any version your studio approves)."
            )
        elif status == "newer":
            approved = result.get("approved")
            version = release.get("version", "")
            self.status.setText(
                f"Your studio approved {version}." if approved else f"{version} is available."
            )
            self.detail.setText(
                f"You have {current}. Channel: {result.get('channel', 'stable')}."
                + (
                    " The installer is checked against its SHA-256 before it is offered."
                    if release.get("installer")
                    else ""
                )
            )
        elif status == "current":
            self.status.setText(f"You are up to date ({current}).")
            self.detail.setText(str(result.get("message") or ""))
        else:
            self.status.setText(str(result.get("message") or "Could not check."))
            self.detail.setText(
                "Nothing has changed. Check the network or the feed in Settings > Updates."
            )
        notes = str(release.get("notes") or "").strip() if status == "newer" else ""
        self.notes.setPlainText(notes)
        self.notes.setVisible(bool(notes))
        self.page_button.setVisible(status == "newer" and bool(release.get("url")))
        self.download_button.setVisible(status == "newer" and bool(release.get("installer")))

    def turn_on(self) -> None:
        try:
            self.window_.api.raw(
                "settings.set", scope="user", section="updates", key="check", value=True
            )
        except HubError as exc:
            self.show_failure(exc)
            return
        self.start()

    # -- getting it ----------------------------------------------------------------------

    def open_page(self) -> None:
        release = (self.result_ or {}).get("release") or {}
        if release.get("url"):
            self.window_.open_url(str(release["url"]))

    def download(self) -> None:
        release = (self.result_ or {}).get("release") or {}
        api = self.window_.api
        self.download_button.setEnabled(False)
        self.detail.setText("Downloading and checking the installer...")

        def done(result):
            self.downloaded = str(result.get("path") or "")
            self.detail.setText(
                f"Downloaded {os.path.basename(self.downloaded)}; its SHA-256 "
                f"{str(result.get('sha256', ''))[:16]}... matches. Close Tik Manager and "
                "your DCCs, then run it."
            )
            self.run_button.setVisible(True)

        def failed(exc):
            self.download_button.setEnabled(True)
            message = exc.message if isinstance(exc, HubError) else str(exc)
            self.detail.setText(f"Not downloaded: {message}")

        self.window_.background.run(
            lambda: api.raw("support.download_update", handle=api.handle, release=release),
            done,
            failed,
        )

    def run_installer(self) -> None:
        if self.downloaded:
            opener = getattr(self.window_, "_url_opener", None)
            url = QUrl.fromLocalFile(self.downloaded)
            if opener is not None:
                opener(url.toString())
            else:
                QDesktopServices.openUrl(url)
