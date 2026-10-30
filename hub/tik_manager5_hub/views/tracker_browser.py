"""Pick a production tracker project for New Project (TM4's create project from Kitsu or
ShotGrid).

TM4 showed a bare list. This browser lists the tracker's projects with their status and
dates, as a list or as thumbnails, with a search box; closed projects are hidden until
"Show closed" is ticked. Pictures load one by one on worker threads, through the sidecar
(``tracker.thumbnail``, which sends the login), and are kept in the hub's cache folder, so
the dialog never waits on them and opens with them next time.
"""

from __future__ import annotations

import base64
import hashlib
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEventLoop, QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.settings import default_path
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.workers import Background

__all__ = ["TRACKERS", "TrackerProjectBrowser", "thumbnail_cache_dir"]

#: The trackers New Project can start from: (name, label, address placeholder).
TRACKERS = (
    ("kitsu", "Kitsu", "https://kitsu.example.com"),
    ("flow", "Flow Production Tracking", "https://studio.shotgrid.autodesk.com"),
    ("ftrack", "ftrack", "https://studio.ftrackapp.com"),
)
PROJECT_ROLE = Qt.ItemDataRole.UserRole
ICON = QSize(160, 90)


def thumbnail_cache_dir() -> Path:
    """Where tracker project pictures are kept, next to the hub's settings."""
    return default_path().parent / "tracker-thumbnails"


def _cache_file(folder: Path, tracker: str, url: str, project_id: str) -> Path:
    key = hashlib.sha1(f"{tracker}|{url}|{project_id}".encode()).hexdigest()
    return folder / f"{key}.img"


def _describe(project: dict[str, Any]) -> str:
    bits = [str(project.get("status") or "")]
    start, end = project.get("start") or "", project.get("end") or ""
    if start or end:
        bits.append(f"{start or '?'} to {end or '?'}")
    return " · ".join(b for b in bits if b)


class TrackerProjectBrowser(QDialog):
    """``chosen`` holds ``{tracker, url, project}`` after Use Project."""

    def __init__(
        self,
        api,
        tracker: str = "kitsu",
        url: str = "",
        background: Background | None = None,
        cache_dir: Path | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.api = api
        self.setWindowTitle("Pick a tracker project")
        self.setModal(True)
        self.setMinimumSize(720, 520)
        self.chosen: dict[str, Any] | None = None
        self.projects: list[dict[str, Any]] = []
        self._own_background = background is None
        self.background = background or Background(workers=3)
        self.cache_dir = cache_dir or thumbnail_cache_dir()
        self._token = 0
        #: Bumped by each listing or login, and on close: an older answer lands nowhere.
        self._list_token = 0
        #: A listing or login is waiting on the tracker's server.
        self.busy = False
        self.items: dict[str, QListWidgetItem] = {}
        #: The tracker and address the shown list came from (None: nothing listed).
        self._source: dict[str, str] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        title = QLabel("Pick a tracker project")
        set_role(title, "title")
        outer.addWidget(title)
        hint = QLabel(
            "The new project is named after it, linked to it and synced: its assets, "
            "sequences, shots and task types arrive as subprojects, tasks and categories."
        )
        hint.setWordWrap(True)
        set_role(hint, "muted")
        outer.addWidget(hint)

        server = QHBoxLayout()
        self.tracker = QComboBox()
        for name, label, _placeholder in TRACKERS:
            self.tracker.addItem(label, name)
        index = self.tracker.findData(tracker)
        self.tracker.setCurrentIndex(max(index, 0))
        self.url = QLineEdit(url)
        self.list_button = QPushButton("List Projects")
        set_role(self.list_button, "primary")
        self.login_button = QPushButton("Log In...")
        server.addWidget(self.tracker)
        server.addWidget(self.url, 1)
        server.addWidget(self.login_button)
        server.addWidget(self.list_button)
        outer.addLayout(server)

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search projects")
        self.search.setClearButtonEnabled(True)
        self.show_closed = QCheckBox("Show closed")
        self.as_thumbnails = QCheckBox("Thumbnails")
        filters.addWidget(self.search, 1)
        filters.addWidget(self.show_closed)
        filters.addWidget(self.as_thumbnails)
        outer.addLayout(filters)

        self.list = QListWidget()
        self.list.setIconSize(QSize(64, 36))
        self.list.setUniformItemSizes(True)
        outer.addWidget(self.list, 1)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        set_role(self.note, "muted")
        outer.addWidget(self.note)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.use_button = QPushButton("Use Project")
        set_role(self.use_button, "primary")
        self.use_button.setEnabled(False)
        buttons.addWidget(cancel)
        buttons.addWidget(self.use_button)
        outer.addLayout(buttons)

        self.tracker.currentIndexChanged.connect(self._tracker_changed)
        self.list_button.clicked.connect(self.load)
        self.login_button.clicked.connect(self.log_in)
        self.url.returnPressed.connect(self.load)
        self.url.textChanged.connect(self._source_changed)
        self.search.textChanged.connect(self.apply_filter)
        self.show_closed.toggled.connect(self.apply_filter)
        self.as_thumbnails.toggled.connect(self._set_view)
        self.list.currentItemChanged.connect(
            lambda item, _old: self.use_button.setEnabled(item is not None and not item.isHidden())
        )
        self.list.itemDoubleClicked.connect(lambda _item: self.use())
        self.use_button.clicked.connect(self.use)
        self._tracker_changed()

    # -- state -------------------------------------------------------------------------------

    @property
    def tracker_name(self) -> str:
        return str(self.tracker.currentData())

    def _tracker_changed(self, *_args) -> None:
        placeholder = next(p for n, _l, p in TRACKERS if n == self.tracker_name)
        self.url.setPlaceholderText(placeholder)
        self._source_changed()

    def _source_changed(self, *_args) -> None:
        """Clear a list made from another tracker or address: its projects are not on the
        server the dialog now shows, so Use Project must not pair them with it."""
        source = self._source
        if source is None:
            return
        if (self.tracker_name, self.url.text().strip()) != (source["tracker"], source["url"]):
            self.set_projects([])

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def done(self, result: int) -> None:  # noqa: A003 - QDialog's name
        self._token += 1  # pictures still loading land nowhere
        self._list_token += 1  # ... and so does a listing
        if self._own_background:
            self.background.shutdown()
        super().done(result)

    # -- listing -------------------------------------------------------------------------------

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for widget in (self.list_button, self.login_button, self.url, self.tracker):
            widget.setEnabled(not busy)
        if busy:
            self.setCursor(Qt.CursorShape.WaitCursor)
        else:
            self.unsetCursor()

    def _ask(self, fn, done, failed) -> None:
        """Run ``fn`` (a call to the tracker's server) off the UI thread; ``done`` or
        ``failed`` follow on it unless the dialog closed or another call started."""
        self._list_token += 1
        token = self._list_token

        def answered(result):
            if token == self._list_token:
                self._set_busy(False)
                done(result)

        def refused(exc):
            if token == self._list_token:
                self._set_busy(False)
                failed(exc)

        self._set_busy(True)
        self.background.run(fn, answered, refused)

    def wait(self, timeout: float = 15.0) -> bool:
        """Process events until a listing or login has answered (tests and scripted use)."""
        app = QApplication.instance()
        deadline = time.monotonic() + timeout
        while self.busy and time.monotonic() < deadline:
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            time.sleep(0.005)
        return not self.busy

    def load(self) -> bool:
        """Start listing the tracker's projects; the list fills when the server answers, off
        the UI thread. False (with the reason shown) when it cannot start."""
        url = self.url.text().strip()
        if not url:
            self.show_problem("Type the tracker's address first.")
            return False
        api, tracker, label = self.api, self.tracker_name, self.tracker.currentText()

        def listed(found):
            self.show_problem("")
            self.set_projects(found.get("projects") or [])
            self._source = {"tracker": tracker, "label": label, "url": url}
            self._source_changed()  # changed while listing: the list is stale already
            self._load_pictures()

        def failed(exc):
            message = exc.message if isinstance(exc, HubError) else str(exc)
            hint = " Use Log In to sign in." if "login" in message.lower() else ""
            self.show_problem(message + hint)

        self._ask(lambda: api.raw("tracker.projects", tracker=tracker, url=url), listed, failed)
        return True

    def log_in(self) -> bool:
        """Ask for a login, sign in off the UI thread, then list again."""
        url = self.url.text().strip()
        if not url:
            self.show_problem("Type the tracker's address first.")
            return False
        label = self.tracker.currentText()
        login, ok = QInputDialog.getText(self, f"Log in to {label}", "Login (email or user):")
        if not ok or not login.strip():
            return False
        secret, ok = QInputDialog.getText(
            self,
            f"Log in to {label}",
            "API key:" if self.tracker_name == "ftrack" else "Password:",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return False
        key = {"token": secret} if self.tracker_name == "ftrack" else {"password": secret}
        api, tracker, login = self.api, self.tracker_name, login.strip()

        def failed(exc):
            self.show_problem(exc.message if isinstance(exc, HubError) else str(exc))

        self._ask(
            lambda: api.raw("tracker.login", tracker=tracker, url=url, login=login, **key),
            lambda _result: self.load(),
            failed,
        )
        return True

    def set_projects(self, projects: list[dict[str, Any]]) -> None:
        self._token += 1
        self._source = None
        self.projects = list(projects)
        self.list.clear()
        self.items = {}
        for project in self.projects:
            item = QListWidgetItem(f"{project['name']}\n{_describe(project)}")
            item.setData(PROJECT_ROLE, project)
            item.setToolTip(f"{project['name']}  ({project['id']})")
            self.list.addItem(item)
            self.items[project["id"]] = item
        self.apply_filter()

    def apply_filter(self, *_args) -> None:
        text = self.search.text().strip().casefold()
        show_closed = self.show_closed.isChecked()
        hidden_closed = shown = 0
        for row in range(self.list.count()):
            item = self.list.item(row)
            project = item.data(PROJECT_ROLE)
            matches = not text or text in str(project["name"]).casefold()
            closed = bool(project.get("closed"))
            if closed and not show_closed and matches:
                hidden_closed += 1
            visible = matches and (show_closed or not closed)
            item.setHidden(not visible)
            shown += visible
        bits = [f"{shown} project{'s' if shown != 1 else ''}"]
        if hidden_closed:
            bits.append(f"{hidden_closed} closed hidden")
        self.note.setText(", ".join(bits) if self.projects else "")
        current = self.list.currentItem()
        self.use_button.setEnabled(current is not None and not current.isHidden())

    def _set_view(self, thumbnails: bool) -> None:
        if thumbnails:
            self.list.setViewMode(QListView.ViewMode.IconMode)
            self.list.setIconSize(ICON)
            self.list.setGridSize(QSize(ICON.width() + 24, ICON.height() + 52))
            self.list.setWordWrap(True)
        else:
            self.list.setViewMode(QListView.ViewMode.ListMode)
            self.list.setIconSize(QSize(64, 36))
            self.list.setGridSize(QSize())
        self.list.setResizeMode(QListView.ResizeMode.Adjust)

    # -- pictures --------------------------------------------------------------------------

    def _load_pictures(self) -> None:
        if self._source is None:
            return
        token, tracker, url = self._token, self._source["tracker"], self._source["url"]
        folder = self.cache_dir
        for project in self.projects:
            if not project.get("thumbnail"):
                continue
            pid = project["id"]
            cached = _cache_file(folder, tracker, url, pid)

            def fetch(pid=pid, cached=cached) -> bytes | None:
                if token != self._token:
                    # The dialog closed or the list changed: the picture would land nowhere,
                    # so a queued fetch leaves the (often shared) workers free at once.
                    return None
                if cached.is_file():
                    return cached.read_bytes()
                answer = self.api.raw("tracker.thumbnail", tracker=tracker, url=url, project_id=pid)
                data = answer.get("data") if isinstance(answer, dict) else None
                raw = base64.b64decode(data) if data else None
                if raw:
                    try:
                        folder.mkdir(parents=True, exist_ok=True)
                        cached.write_bytes(raw)
                    except OSError:
                        pass  # a cache that cannot be written only means fetching again
                return raw

            self.background.run(
                fetch,
                lambda raw, pid=pid: self._show_picture(token, pid, raw),
                lambda _exc: None,  # no picture: the row keeps its text
            )

    def _show_picture(self, token: int, project_id: str, raw: bytes | None) -> None:
        if token != self._token or not raw:
            return
        item = self.items.get(project_id)
        pixmap = QPixmap()
        if item is not None and pixmap.loadFromData(raw):
            item.setIcon(QIcon(pixmap))

    # -- choosing -----------------------------------------------------------------------------

    def select(self, name_or_id: str) -> bool:
        for row in range(self.list.count()):
            item = self.list.item(row)
            project = item.data(PROJECT_ROLE)
            if name_or_id in (project["id"], project["name"]) and not item.isHidden():
                self.list.setCurrentItem(item)
                return True
        return False

    def use(self) -> None:
        item = self.list.currentItem()
        if item is None or item.isHidden() or self._source is None:
            return
        self.chosen = {**self._source, "project": item.data(PROJECT_ROLE)}
        self.accept()
