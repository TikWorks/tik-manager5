"""A version's Info view (TM5-160): every field of the record, its history and links.

TM4's version information shows the owner, the date and a few fields read from the file
system (``st_ctime``, which is not even a creation time on Linux). This view reads the
record itself (``records.info``): the facts an artist asks for first (who, which
workstation, which application and version, where), then every envelope, body and meta
field (``meta.tm4`` of an imported record included), then every annotation made on it
(notes, deletes, live, promote, conflicts) and the records it names. Dates are the
writer's clock and say so; the writer's own count (``seq``) orders one writer's changes.
"Copy as JSON" copies the whole record for support.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.display import author_name

__all__ = ["InfoDialog", "clock_text", "info_json", "value_text"]

HISTORY_COLUMNS = ["Field", "Value", "Writer", "Change #", "Writer's clock", "State"]


def clock_text(iso: str | None) -> str:
    """``2026-10-16 18:22:05`` in this machine's zone, from the writer's ISO time."""
    if not iso:
        return ""
    try:
        when = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return str(iso)
    return when.strftime("%Y-%m-%d %H:%M:%S")


def value_text(value: Any) -> str:
    """One line for a value: strings as they are, everything else as compact JSON."""
    if value is None:
        return "(none)"
    if isinstance(value, str):
        return value.replace("\n", " ⏎ ")
    return json.dumps(value, sort_keys=True, default=str)


def info_json(info: dict[str, Any]) -> str:
    return json.dumps(info, indent=2, sort_keys=True, default=str)


def _fill(parent: QTreeWidgetItem, value: Any) -> None:
    """Nested dicts and lists as child rows; scalars in the value column."""
    if isinstance(value, dict):
        for key in sorted(value):
            child = QTreeWidgetItem(parent, [str(key), ""])
            _fill(child, value[key])
    elif isinstance(value, list) and value and any(isinstance(v, (dict, list)) for v in value):
        for i, item in enumerate(value):
            child = QTreeWidgetItem(parent, [f"[{i}]", ""])
            _fill(child, item)
    else:
        parent.setText(1, value_text(value))
        parent.setToolTip(1, value_text(value))


def _facts(info: dict[str, Any], dcc: str = "", came_from: str = "") -> list[tuple[str, str]]:
    body = info.get("body") or {}
    envelope = info.get("envelope") or {}
    written = info.get("written") or {}
    where = info.get("where") or {}
    rows = [
        ("Saved by", author_name(str(body.get("author") or written.get("by") or ""))),
        ("Workstation", str(written.get("host") or "")),
    ]
    dcc = str(body.get("dcc") or dcc or "")
    application = " ".join(
        p for p in (display_name(dcc) if dcc else "", str(body.get("dcc_version") or "")) if p
    )
    if application:
        rows.append(("Application", application))
    seq = written.get("seq")
    rows.append(
        (
            "Written",
            f"{clock_text(written.get('clock'))}  (the writer's clock)"
            + (f", {written.get('actor')} change #{seq}" if seq else ""),
        )
    )
    if came_from:
        rows.append(("Came from", came_from))
    rows.append(("Id", str(envelope.get("id") or "")))
    path = where.get("abs_file") or where.get("abs_folder")
    if path:
        rows.append(("File" if where.get("abs_file") else "Folder", str(path)))
    return rows


class InfoDialog(QDialog):
    """Shows ``records.info`` for one record."""

    def __init__(
        self,
        info: dict[str, Any],
        title: str = "",
        parent: QWidget | None = None,
        *,
        dcc: str = "",
        came_from: str = "",
    ):
        super().__init__(parent)
        self.info = info
        envelope = info.get("envelope") or {}
        kind = str(envelope.get("kind") or "").replace("_", " ")
        self.setWindowTitle(f"Info: {title}" if title else "Info")
        self.resize(820, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        heading = QLabel(title or str(info.get("label") or kind))
        set_role(heading, "title")
        layout.addWidget(heading)
        caption = QLabel(kind.capitalize() if kind else "")
        set_role(caption, "muted")
        layout.addWidget(caption)

        facts = QFormLayout()
        facts.setHorizontalSpacing(16)
        facts.setVerticalSpacing(4)
        self.fact_labels: dict[str, QLabel] = {}
        for name, text in _facts(info, dcc, came_from):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            name_label = QLabel(name)
            set_role(name_label, "muted")
            facts.addRow(name_label, label)
            self.fact_labels[name] = label
        layout.addLayout(facts)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._fields_tab(info), "Fields")
        history = info.get("history") or []
        self.tabs.addTab(self._history_tab(history), f"History ({len(history)})")
        refs = info.get("references") or []
        self.tabs.addTab(self._references_tab(refs), f"Links ({len(refs)})")
        layout.addWidget(self.tabs, 1)

        buttons = QHBoxLayout()
        note = QLabel(
            "Times are each writer's own clock. Changes are ordered per writer by its own "
            "count, never across machines by clock."
        )
        note.setWordWrap(True)
        set_role(note, "muted")
        buttons.addWidget(note, 1)
        self.copy_button = QPushButton("Copy as JSON")
        self.copy_button.setObjectName("copy_json")
        self.copy_button.clicked.connect(self.copy_json)
        buttons.addWidget(self.copy_button)
        close = QPushButton("Close")
        set_role(close, "primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def copy_json(self) -> None:
        QGuiApplication.clipboard().setText(info_json(self.info))
        self.copy_button.setText("Copied")

    @staticmethod
    def _tree(columns: list[str], name: str) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setObjectName(name)
        tree.setColumnCount(len(columns))
        tree.setHeaderLabels(columns)
        tree.setUniformRowHeights(True)
        header = tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        return tree

    def _fields_tab(self, info: dict[str, Any]) -> QTreeWidget:
        tree = self._tree(["Field", "Value"], "info_fields")
        self.fields_tree = tree
        sections = (
            ("Envelope", info.get("envelope") or {}),
            ("Body", info.get("body") or {}),
            ("Meta", info.get("meta") or {}),
            ("Current values", info.get("current") or {}),
        )
        for name, value in sections:
            top = QTreeWidgetItem(tree, [name, "" if value else "(empty)"])
            if value:
                _fill(top, value)
            top.setExpanded(name != "Meta" or len(value) < 6)
        tree.header().resizeSection(0, 220)
        return tree

    def _history_tab(self, history: list[dict[str, Any]]) -> QWidget:
        tree = self._tree(HISTORY_COLUMNS, "info_history")
        self.history_tree = tree
        if not history:
            QTreeWidgetItem(tree, ["", "Nothing changed since it was written."])
        for entry in history:
            states = []
            if entry.get("current"):
                states.append("current")
            if entry.get("conflicted"):
                states.append("conflict")
            seq = entry.get("seq")
            QTreeWidgetItem(
                tree,
                [
                    str(entry.get("field") or ""),
                    value_text(entry.get("value")),
                    str(entry.get("by") or entry.get("actor") or ""),
                    "" if seq is None else str(seq),
                    f"{clock_text(entry.get('clock'))} on {entry.get('host') or '?'}",
                    ", ".join(states),
                ],
            )
        for column, width in enumerate((130, 230, 90, 60, 210)):
            tree.header().resizeSection(column, width)
        return tree

    def _references_tab(self, refs: list[dict[str, Any]]) -> QWidget:
        tree = self._tree(["Role", "What", "Id"], "info_links")
        self.links_tree = tree
        for ref in refs:
            kind = str(ref.get("kind") or "").replace("_", " ")
            what = f"{kind} {ref.get('label') or ''}".strip()
            QTreeWidgetItem(tree, [str(ref.get("role") or ""), what, str(ref.get("id") or "")])
        tree.header().resizeSection(0, 200)
        tree.header().resizeSection(1, 220)
        return tree
