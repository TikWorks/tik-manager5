"""The dependency tree: what a version used, and who uses its work's publish (TM5-30).

Two tabs. "Uses" follows the version's inputs, then their inputs, each one saying
whether it is still its publish's live version. "Used by" lists the works that use this
work's publish, one row per work with the publish version its newest work version and
publish version use, then the works using theirs. A work on an older publish version
reads "behind" in the warning colour, and "Only behind" hides the rest, so a lead can
see which shots still need an update before or after changing an asset.

Double-click a row to go to that work. Nothing here reads a file: the tree comes from
the records' inputs (``publish_versions.dependencies``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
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

from tik_manager5_hub import theme
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role

__all__ = ["DependenciesDialog", "node_texts"]

COLUMNS = ["Work", "Where", "Version", "Live", "State"]
NODE_ROLE = Qt.ItemDataRole.UserRole + 1


def _v(number: Any) -> str:
    return f"v{int(number):03d}" if isinstance(number, int) and number else "-"


def node_texts(node: dict[str, Any], direction: str) -> list[str]:
    """The row of one node: work, where, version, live, state."""
    if node.get("kind") == "unknown":
        return [str(node.get("id", "")), "", "", "", "not in this project"]
    name = str(node.get("work_name") or "")
    if node.get("category"):
        name += f" ({node['category']})"
    where = str(node.get("path") or "")
    live = _v(node.get("live_number"))
    if direction == "up":
        version = _v(node.get("number"))
        state = "behind" if node.get("out_of_date") else "live"
        if node.get("unsafe"):  # a work version brought in, not a publish (TM5-166)
            version = f"work {version}"
            state = ("behind its newest" if node.get("out_of_date") else "newest") + (
                ", unprotected work version"
            )
        if node.get("deleted"):
            state += ", deleted"
    else:
        used = node.get("work_version") or node.get("publish_version") or {}
        version = _v(used.get("uses_number"))
        parts = []
        wv, pv = node.get("work_version"), node.get("publish_version")
        if wv:
            parts.append(f"work {_v(wv.get('number'))}")
        if pv:
            parts.append(f"publish {_v(pv.get('number'))}")
        state = ("behind" if node.get("out_of_date") else "up to date") + (
            f" (in {', '.join(parts)})" if parts else ""
        )
        if node.get("unsafe"):
            state += ", uses a work version (unprotected)"
        if wv and not node.get("current"):
            state += f", newest is {_v(node.get('latest_work_version_number'))}"
    if node.get("repeated"):
        state += ", shown above"
    return [name, where, version, live, state]


class _TreeTab(QWidget):
    def __init__(self, direction: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.direction = direction
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        top = QHBoxLayout()
        self.summary = QLabel("Reading...")
        set_role(self.summary, "muted")
        self.summary.setWordWrap(True)
        top.addWidget(self.summary, 1)
        self.only_behind = QCheckBox("Only behind")
        self.only_behind.setToolTip(
            "Show only rows on an older publish version (and the way to them)"
        )
        self.only_behind.toggled.connect(self._filter)
        top.addWidget(self.only_behind)
        layout.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setObjectName(f"dependencies:{direction}")
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        layout.addWidget(self.tree, 1)
        self.result: dict[str, Any] | None = None

    def show_result(self, result: dict[str, Any]) -> None:
        self.result = result
        self.tree.clear()
        root = result.get("root") or {}
        palette = theme.current()
        for child in root.get("children") or ():
            self.tree.addTopLevelItem(self._item(child, palette))
        self.tree.expandAll()
        self.summary.setText(self._summary(result))
        self._filter()

    def show_error(self, text: str) -> None:
        self.tree.clear()
        self.summary.setText(text)
        set_role(self.summary, "danger")

    def _item(self, node: dict[str, Any], palette) -> QTreeWidgetItem:
        item = QTreeWidgetItem(node_texts(node, self.direction))
        item.setData(0, NODE_ROLE, node)
        item.setToolTip(1, str(node.get("path") or ""))
        if node.get("out_of_date"):
            for column in (2, 4):
                item.setForeground(column, QColor(palette.warning))
        elif node.get("kind") == "unknown" or node.get("repeated"):
            for column in range(len(COLUMNS)):
                item.setForeground(column, QColor(palette.muted))
        for child in node.get("children") or ():
            item.addChild(self._item(child, palette))
        return item

    def _summary(self, result: dict[str, Any]) -> str:
        root = result.get("root") or {}
        count = len(root.get("children") or ())
        behind = int(result.get("out_of_date") or 0)
        if self.direction == "up":
            text = (
                f"Uses {count} publish version{'s' if count != 1 else ''} directly"
                if count
                else "Nothing recorded: the scene had no stamped inputs."
            )
            if behind:
                text += f"; {behind} in the tree {'is' if behind == 1 else 'are'} behind live."
        else:
            if root.get("id") is None:
                text = "This work has no publish yet, so nothing can use it."
            elif not count:
                text = "No work uses this publish yet."
            else:
                text = f"{count} work{'s' if count != 1 else ''} use{'s' if count == 1 else ''} it"
                text += (
                    f"; {behind} in the tree {'is' if behind == 1 else 'are'} on an older version."
                    if behind
                    else ", all on the live version."
                )
        hidden = int(result.get("hidden") or 0)
        if hidden:
            text += f" {hidden} you cannot see {'is' if hidden == 1 else 'are'} left out."
        return text

    def _filter(self, _checked: bool = False) -> None:
        only = self.only_behind.isChecked()

        def visit(item: QTreeWidgetItem) -> bool:
            node = item.data(0, NODE_ROLE) or {}
            below = [visit(item.child(i)) for i in range(item.childCount())]
            show = not only or bool(node.get("out_of_date")) or any(below)
            item.setHidden(not show)
            return show

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))


class DependenciesDialog(QDialog):
    """The dependency tree of ``version`` (a work version or publish version of
    ``work``), read through ``api`` on ``background``. ``go_to(node)`` is called on a
    double-click."""

    def __init__(
        self,
        api: HubApi,
        background,
        work: dict[str, Any],
        version: dict[str, Any],
        go_to: Callable[[dict[str, Any]], None] | None = None,
        start: str = "up",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.api = api
        self.background = background
        self.version = version
        self.go_to = go_to
        label = str(work.get("label", ""))
        self.setWindowTitle(f"Dependencies of {label} {version.get('number_text', '')}")
        self.resize(980, 520)
        outer = QVBoxLayout(self)
        title = QLabel(f"{label} {version.get('number_text', '')}")
        set_role(title, "title")
        outer.addWidget(title)
        self.tabs = QTabWidget()
        self.up = _TreeTab("up")
        self.down = _TreeTab("down")
        self.tabs.addTab(self.up, "Uses")
        self.tabs.addTab(self.down, "Used by")
        self.tabs.setCurrentWidget(self.down if start == "down" else self.up)
        outer.addWidget(self.tabs, 1)
        footer = QHBoxLayout()
        hint = QLabel("Double-click a row to go to that work.")
        set_role(hint, "muted")
        footer.addWidget(hint, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        outer.addLayout(footer)
        for tab in (self.up, self.down):
            tab.tree.itemDoubleClicked.connect(self._activated)
            self._load(tab)

    def _load(self, tab: _TreeTab) -> None:
        api, record_id = self.api, self.version["id"]

        def fetch():
            return api.call(
                "publish_versions.dependencies", record_id=record_id, direction=tab.direction
            )

        def failed(exc: BaseException) -> None:
            tab.show_error(exc.message if isinstance(exc, HubError) else str(exc))

        self.background.run(fetch, tab.show_result, failed)

    def _activated(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        node = item.data(0, NODE_ROLE) or {}
        if self.go_to is not None and node.get("work_id") and node.get("category_id"):
            self.go_to(node)
            self.accept()
