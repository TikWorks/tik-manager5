"""The hub's automatic tracker sync: a status bar button and the findings to review.

TM4 synced a Kitsu or ShotGrid project every time it opened, with the whole tracker pulled
and nothing said about what changed or vanished. The hub asks the engine
(``tracker.auto_sync``) when a project opens and then every few minutes; the engine pulls
only when the tracker's own event log moved, on one machine at a time. The button says what
happened ("Kitsu: 3 changes, 1 to review", "Kitsu offline since 10:42"), and opens this
dialog: what the last sync found, each with Hide or Restore, and Sync Now.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.trackers import _message, _run, _wait

__all__ = ["INTERVAL_MS", "OFFLINE_INTERVAL_MS", "TrackerFindingsDialog", "chip_text"]

#: How often the hub asks the tracker, and how often while it is unreachable.
INTERVAL_MS = 10 * 60 * 1000
OFFLINE_INTERVAL_MS = 2 * 60 * 1000

_CODES = {
    "missing": "Gone from the tracker",
    "canceled": "Cancelled",
    "back": "Back on the tracker",
    "deleted_here": "Deleted here",
    "moved": "Moved",
    "taken": "Name taken",
    "linked_elsewhere": "Linked elsewhere",
    "duplicate": "Duplicate",
}


def _clock(stamp: str) -> str:
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError):
        return stamp
    return when.strftime("%H:%M")


def actionable(status: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [f for f in (status or {}).get("findings") or [] if f.get("action")]


def chip_text(status: dict[str, Any] | None) -> str:
    """The status bar button's words; empty when the project has no tracker."""
    if not status or status.get("state") == "not_linked":
        return ""
    label = status.get("label") or status.get("tracker") or "Tracker"
    state = status["state"]
    review = len(actionable(status))
    tail = f", {review} to review" if review else ""
    if state == "offline":
        return f"{label} offline since {_clock(status.get('offline_since') or '')}"
    if state == "login":
        return f"{label}: log in to sync"
    if state == "busy":
        return f"{label}: syncing on another machine"
    if state == "failed":
        return f"{label}: sync failed"
    if state == "synced":
        written = sum((status.get("counts") or {}).values())
        return f"{label}: {written} change{'s' if written != 1 else ''}{tail}"
    return f"{label}: up to date{tail}"


class TrackerFindingsDialog(QDialog):
    """What the last sync found, with Hide and Restore; ``changed`` fires after either."""

    changed = Signal()

    def __init__(self, api, status: dict[str, Any], parent=None, background=None):
        super().__init__(parent)
        self.api = api
        self.status = status
        #: Runs Sync Now off the UI thread (``workers.Background``); None runs inline.
        self.background = background
        #: Sync Now is waiting on the tracker's server.
        self.busy = False
        #: Moves on with each Sync Now and when the dialog closes, so a late answer is dropped.
        self._sync_token = 0
        self.finished.connect(self._drop_sync)
        label = status.get("label") or "Tracker"
        self.setWindowTitle(f"{label} sync")
        self.setMinimumSize(720, 420)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        title = QLabel(f"{label} sync")
        set_role(title, "title")
        outer.addWidget(title)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        set_role(self.summary, "muted")
        outer.addWidget(self.summary)

        self.list = QTreeWidget()
        self.list.setColumnCount(3)
        self.list.setHeaderLabels(["What", "Where", "Why"])
        self.list.setRootIsDecorated(False)
        self.list.setColumnWidth(0, 150)
        self.list.setColumnWidth(1, 220)
        outer.addWidget(self.list, 1)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)

        buttons = QHBoxLayout()
        self.sync_button = QPushButton("Sync Now")
        buttons.addWidget(self.sync_button)
        buttons.addStretch(1)
        self.hide_button = QPushButton("Hide")
        self.hide_button.setToolTip(
            "Hide it here (a reversible delete); later syncs stay quiet until the tracker "
            "brings it back."
        )
        self.restore_button = QPushButton("Restore")
        set_role(self.restore_button, "primary")
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(self.hide_button)
        buttons.addWidget(self.restore_button)
        buttons.addWidget(close)
        outer.addLayout(buttons)

        self.list.currentItemChanged.connect(lambda *_a: self._update_buttons())
        self.hide_button.clicked.connect(lambda: self.resolve("hide"))
        self.restore_button.clicked.connect(lambda: self.resolve("restore"))
        self.sync_button.clicked.connect(self.sync_now)
        self.set_status(status)

    def set_status(self, status: dict[str, Any]) -> None:
        self.status = status
        bits = [status.get("message") or chip_text(status)]
        last = status.get("last")
        if last:
            bits.append(
                f"Last sync #{last['number']} by {last.get('user') or '?'} on "
                f"{last.get('host') or '?'} at {_clock(last.get('at') or '')}."
            )
        self.summary.setText(" ".join(b for b in bits if b))
        self.list.clear()
        for finding in status.get("findings") or []:
            item = QTreeWidgetItem(
                [
                    _CODES.get(finding["code"], finding["code"]),
                    finding.get("path") or "",
                    finding.get("message") or "",
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, finding)
            item.setToolTip(2, finding.get("message") or "")
            self.list.addTopLevelItem(item)
        if self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self._update_buttons()

    def current(self) -> dict[str, Any] | None:
        item = self.list.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None

    def select(self, path: str) -> bool:
        for row in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(row)
            if item.data(0, Qt.ItemDataRole.UserRole).get("path") == path:
                self.list.setCurrentItem(item)
                return True
        return False

    def _update_buttons(self) -> None:
        action = (self.current() or {}).get("action")
        # Not while Sync Now runs: its answer would bring a hidden finding back.
        self.hide_button.setEnabled(action == "hide" and not self.busy)
        self.restore_button.setEnabled(action == "restore" and not self.busy)

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def resolve(self, action: str) -> bool:
        finding = self.current()
        if self.busy or not finding or finding.get("action") != action:
            return False
        params: dict[str, Any] = {
            "tracker": self.status.get("tracker") or None,
            "record_id": finding["record_id"],
            "action": action,
        }
        if action == "hide":
            params["reason"] = "canceled" if finding["code"] == "canceled" else "missing"
        try:
            self.api.call("tracker.resolve_finding", **params)
        except HubError as exc:
            self.show_problem(exc.message)
            return False
        self.show_problem("")
        item = self.list.currentItem()
        self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(item))
        remaining = [
            f
            for f in self.status.get("findings") or []
            if (f.get("record_id"), f.get("code")) != (finding["record_id"], finding["code"])
        ]
        self.status = {**self.status, "findings": remaining}
        self._update_buttons()
        self.changed.emit()
        return True

    def sync_now(self) -> bool:
        """Sync with the tracker now, off the UI thread: the findings show when it answers.
        False when Sync Now is still running."""
        if self.busy:
            return False
        self._sync_token += 1
        token, api, handle = self._sync_token, self.api, self.api.handle
        tracker = self.status.get("tracker") or None

        def done(status):
            if token != self._sync_token:
                return
            self._set_busy(False)
            self.show_problem("")
            self.set_status(status)
            self.changed.emit()

        def failed(exc):
            if token != self._sync_token:
                return
            self._set_busy(False)
            self.show_problem(_message(exc))

        self._set_busy(True)
        _run(
            self.background,
            lambda: api.call("tracker.auto_sync", handle=handle, tracker=tracker, force=True),
            done,
            failed,
        )
        return True

    def _drop_sync(self, _result: int = 0) -> None:
        """Closed: an answer to a Sync Now still running no longer shows anywhere."""
        self._sync_token += 1
        if self.busy:
            self._set_busy(False)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.sync_button.setEnabled(not busy)
        self._update_buttons()
        if busy:
            self.setCursor(Qt.CursorShape.WaitCursor)
        else:
            self.unsetCursor()

    def wait(self, timeout: float = 30.0) -> bool:
        """Process events until Sync Now has answered (tests and scripted use)."""
        return _wait(lambda: not self.busy, timeout)
