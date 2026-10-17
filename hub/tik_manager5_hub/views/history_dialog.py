"""History: who changed what on a record, from which machine (TM5-125).

Opens from the History... entry of every tree, work and version menu. The engine lists the
record's creation and each change in causal order (``records.history``); the time shown is
each writer's own clock, so changes made at once on two machines are marked, not sorted.
"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.display import local_time

COLUMNS = ["When", "Who", "Machine", "What", "Value"]

#: Field names as people say them.
FIELD_TEXT = {
    "label": "Renamed",
    "deleted": "Deleted",
    "note": "Notes",
    "status": "Status",
    "tag": "Tags",
    "promoted": "Promoted",
    "live_set": "Moved live",
    "thumbnail": "Thumbnail",
    "subproject_type": "Type",
}


def what_text(entry: dict[str, Any]) -> str:
    if entry["change"] == "created":
        return "Created"
    field = str(entry.get("field", ""))
    if field.startswith("metadata."):
        return f"Metadata {field[len('metadata.') :]}"
    if field.startswith("setting."):
        return f"Setting {field[len('setting.') :]}"
    if field == "deleted" and entry.get("value") is False:
        return "Restored"
    return FIELD_TEXT.get(field, field.replace("_", " ").capitalize())


def value_text(entry: dict[str, Any]) -> str:
    value = entry.get("value")
    if isinstance(value, dict) and "publish_version_id" in value:
        text = f"v{int(value.get('number', 0)):03d}"
        if value.get("reason"):
            text += f": {value['reason']}"
        return text
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return "unset"
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return ", ".join(value) or "none"
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)[:200]
    return str(value)


def who_text(entry: dict[str, Any]) -> str:
    text = str(entry.get("by_name") or entry.get("by"))
    identity = entry.get("identity") or {}
    if identity.get("login"):
        text += f" (login {identity['login']})"
    return text


class HistoryDialog(QDialog):
    def __init__(self, api: HubApi, record: dict[str, Any], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("History")
        self.resize(860, 420)
        name = record.get("label") or record.get("name") or record.get("number_text") or ""
        outer = QVBoxLayout(self)
        title = QLabel(f"History of {name}" if name else "History")
        set_role(title, "title")
        outer.addWidget(title)
        hint = QLabel(
            "Oldest first. Each machine's changes keep their order; changes made at once on "
            "two machines are marked “at the same time”."
        )
        hint.setWordWrap(True)
        set_role(hint, "muted")
        outer.addWidget(hint)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(
            len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch
        )
        outer.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.entries: list[dict[str, Any]] = api.call("records.history", record_id=record["id"])[
            "history"
        ]
        for entry in self.entries:
            row = self.table.rowCount()
            self.table.insertRow(row)
            what = what_text(entry)
            if entry.get("concurrent"):
                what += " (at the same time)"
            if not entry.get("current") and entry["change"] != "created":
                what += ", replaced later"
            for column, text in enumerate(
                [
                    local_time(entry.get("at")),
                    who_text(entry),
                    entry.get("host", ""),
                    what,
                    value_text(entry),
                ]
            ):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(
            len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch
        )
