"""The scene inventory: what the attached DCC's open scene uses (TM5-112).

TM4 had none: LIVE and PRO were its only answer to version drift. Here every publish
version stamped in the scene is one row, with how it came in, the version it is on and
the live one, and Update, Switch, Reload (where the DCC can), Select and Remove. A
reference or cache moves to the new version in place, so the artist's edits on it stay; an
import is removed and brought in again the way it first came in.

Tik Manager also records every ingest itself (TM5-175). An input it tracks for the scene
but whose stamp is gone (merged, flattened, renamed) is listed as "Not found in scene":
kept, never dropped silently, and Remove is the way to drop it from the record.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role

__all__ = ["InventoryDialog", "how_text", "version_text"]

COLUMNS = ["Publish", "How", "Version", "Live", "", "Switch to", ""]


def how_text(entry: dict[str, Any]) -> str:
    """``"Reference, alembic"``: how an input came in, as far as the scene says."""
    if entry.get("in_scene") is False:
        return "Not found in scene (tracked)"
    mode = str(entry.get("mode") or "").title() or "Brought in"
    if entry.get("unsafe"):  # a work version, not a publish (TM5-166)
        return f"{mode}, work version (unprotected)"
    role = str(entry.get("role") or "")
    return f"{mode}, {role}" if role else mode


def version_text(entry: dict[str, Any]) -> str:
    number = entry.get("number")
    text = f"v{number:03d}" if isinstance(number, int) and number else "?"
    follows = str(entry.get("follows") or "pinned")
    return text + ("  (pinned)" if follows == "pinned" else f"  (follows {follows.upper()})")


class InventoryDialog(QDialog):
    """``api`` is attached to the DCC's sidecar; ``background`` runs the calls.
    ``changed`` fires after anything in the scene changed."""

    changed = Signal()

    def __init__(self, api: HubApi, background, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Scene Inventory")
        self.resize(980, 460)
        self.api = api
        self.background = background
        self.inputs: list[dict[str, Any]] = []
        self.loaded = False
        self._busy = False

        outer = QVBoxLayout(self)
        top = QHBoxLayout()
        self.header = QLabel("Reading the scene...")
        set_role(self.header, "title")
        top.addWidget(self.header, 1)
        self.update_all = QPushButton("Update All")
        set_role(self.update_all, "primary")
        self.update_all.setToolTip("Move every out-of-date input to its live version.")
        self.update_all.clicked.connect(self.update_everything)
        top.addWidget(self.update_all)
        outer.addLayout(top)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        outer.addWidget(self.table, 1)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        set_role(self.message, "muted")
        outer.addWidget(self.message)
        footer = QHBoxLayout()
        footer.addStretch(1)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.load)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(self.refresh_button)
        footer.addWidget(close)
        outer.addLayout(footer)

    # -- calls -----------------------------------------------------------------------------

    def _call(self, method: str, done: Callable[[Any], None], **params: Any) -> None:
        self._set_busy(True)

        def finished(result: Any) -> None:
            self._set_busy(False)
            done(result)

        def failed(exc: BaseException) -> None:
            self._set_busy(False)
            self.show_message(exc.message if isinstance(exc, HubError) else str(exc), True)

        self.background.run(lambda: self.api.call(method, **params), finished, failed)

    def _stale(self) -> list[str]:
        """Out-of-date inputs the scene has (an input not found in it cannot move)."""
        return [
            e["publish_version_id"]
            for e in self.inputs
            if e["out_of_date"] and e.get("in_scene") is not False
        ]

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.update_all.setEnabled(not busy and bool(self._stale()))
        self.refresh_button.setEnabled(not busy)  # one scene call at a time
        for widget in self.table.findChildren(QPushButton) + self.table.findChildren(QComboBox):
            widget.setEnabled(not busy and widget.property("usable") is not False)

    def show_message(self, text: str, problem: bool = False) -> None:
        self.message.setText(text)
        set_role(self.message, "danger" if problem else "muted")

    def load(self) -> None:
        self._call("dcc.inventory", self.show_inventory)

    def show_inventory(self, result: dict[str, Any]) -> None:
        self.inputs = list(result.get("inputs") or [])
        self.loaded = True
        updates = int(result.get("updates") or 0)
        unseen = sum(1 for e in self.inputs if e.get("in_scene") is False)
        if not self.inputs:
            self.header.setText("This scene uses no publish versions")
        else:
            count = len(self.inputs) - unseen
            text = f"This scene uses {count} publish version{'s' if count != 1 else ''}"
            if updates:
                text += f", {updates} out of date"
            if unseen:
                text += f"; {unseen} tracked but not found in it"
            self.header.setText(text)
        self.table.setRowCount(0)
        for entry in self.inputs:
            self._add_row(entry)
        self._set_busy(False)

    def _add_row(self, entry: dict[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        pv = entry["publish_version_id"]
        label = entry["label"] if entry.get("known") else "Not in this project"
        missing = entry.get("in_scene") is False
        item = QTableWidgetItem(label)
        item.setToolTip(
            "\n".join(entry.get("nodes") or [])
            or (
                "Tik Manager recorded this ingest, but the scene shows no stamp of it "
                "(merged, flattened or renamed). Remove drops it from the record."
                if missing
                else ""
            )
        )
        self.table.setItem(row, 0, item)
        self.table.setItem(row, 1, QTableWidgetItem(how_text(entry)))
        version = QLabel(version_text(entry))
        set_role(version, "warning" if entry["out_of_date"] else "")
        self.table.setCellWidget(row, 2, version)
        promoted = entry.get("follows") == "promoted"
        live = entry.get("target_number" if promoted else "live_number")
        live_text = f"v{live:03d}" if live else "none"
        self.table.setItem(
            row, 3, QTableWidgetItem(live_text + (" (promoted)" if promoted else ""))
        )

        update = QPushButton("Update" if entry["out_of_date"] else "Up to date")
        set_role(update, "small")
        update.setProperty("usable", bool(entry["out_of_date"]) and not missing)
        update.setObjectName(f"update:{pv}")
        update.setToolTip(
            f"Move it to the {'promoted' if promoted else 'live'} version {live_text}"
        )
        update.clicked.connect(lambda _=False, p=pv: self.update_input(p))
        self.table.setCellWidget(row, 4, update)

        switch = QComboBox()
        switch.setObjectName(f"switch:{pv}")
        switch.addItem("Switch to...", None)
        for v in reversed(entry.get("versions") or []):
            if v["id"] != pv:
                marker = "  (live)" if v["id"] == entry.get("live_id") else ""
                switch.addItem(f"v{v['number']:03d}{marker}", v["id"])
        switch.setProperty("usable", switch.count() > 1 and not missing)
        switch.activated.connect(
            lambda index, p=pv, box=switch: (
                box.itemData(index) and self.update_input(p, box.itemData(index))
            )
        )
        self.table.setCellWidget(row, 5, switch)

        actions = QWidget()
        layout = QHBoxLayout(actions)
        layout.setContentsMargins(0, 0, 0, 0)
        buttons = [("Select", "dcc.select_input"), ("Remove", "dcc.remove_input")]
        if "reload" in ((self.api.dcc or {}).get("capabilities") or []):
            buttons.insert(0, ("Reload", "dcc.reload_input"))  # read it again (TM5-154)
        for text, method in buttons:
            button = QPushButton(text)
            set_role(button, "small")
            button.setObjectName(f"{text.lower()}:{pv}")
            if missing and text != "Remove":
                button.setProperty("usable", False)  # nothing in the scene to act on
            button.clicked.connect(lambda _=False, m=method, p=pv: self.act(m, p))
            layout.addWidget(button)
        self.table.setCellWidget(row, 6, actions)

    # -- actions ---------------------------------------------------------------------------

    def update_input(self, publish_version_id: str, to: str | None = None) -> None:
        params = {"publish_version_id": publish_version_id}
        if to:
            params["to"] = to
        self._call("dcc.update_input", self._acted, **params)

    def update_everything(self) -> None:
        stale = self._stale()
        if not stale:
            return
        messages: list[str] = []

        def step(result: dict[str, Any] | None = None) -> None:
            if result is not None:
                messages.append(result.get("message") or "")
            if stale:
                self._call("dcc.update_input", step, publish_version_id=stale.pop(0))
            else:
                self.show_message(" ".join(m for m in messages if m))
                self.changed.emit()
                self.load()

        step()

    def act(self, method: str, publish_version_id: str) -> None:
        done = self._acted if method != "dcc.select_input" else self._selected
        self._call(method, done, publish_version_id=publish_version_id)

    def _selected(self, result: dict[str, Any]) -> None:
        self.show_message(result.get("message") or "", not result.get("ok"))

    def _acted(self, result: dict[str, Any]) -> None:
        self.show_message(result.get("message") or "", not result.get("ok"))
        self.changed.emit()
        self.load()
