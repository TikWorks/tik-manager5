"""Where several works of one tool go, set in one window.

A tool that makes several files in one run (tikworks' Auto Face: a model, a Shape Author
file, a Face Designer scheme and a rig's session) asks once, before it starts, where each
goes: a **slot** a file, a row a slot. The tree is the project's subprojects, tasks and
categories. The first category picked fills every row; after that a pick changes the
selected row only, so the rows that belong elsewhere are set one by one. A task alone is no
place for a work, and no category is ever made or chosen for the artist.

The places are remembered for the tool and the project, so its next run opens on them.
The window writes nothing: :attr:`SlotsDialog.result_value` says where, and the caller
makes the works.
"""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QLineEdit,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.node_icons import node_icon
from tik_manager5_hub.views.picker_dialog import NODE_ROLE, STRUCTURE, layout_store, tree_rows

__all__ = ["SlotsDialog"]

#: The row a slot's key is kept on.
KEY_ROLE = Qt.ItemDataRole.UserRole + 2


class SlotsDialog(FormDialog):
    """Where each of ``tool``'s ``slots`` goes, and the one name their works share.

    A slot is ``{"key", "label", "dcc", "file_format"}``: what the caller calls it, what
    the artist reads, and the work it becomes (the application and the one format the
    tool writes). ``name`` is the works' name, suggested.
    """

    def __init__(
        self,
        api: HubApi,
        tool: str,
        slots: list[dict[str, Any]],
        name: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(
            parent,
            "Save Works",
            "Pick a category in the tree. The first pick fills every row; then select a "
            "row to change where it goes.",
            action="Save",
        )
        self.setObjectName("slots")
        self.api = api
        self.tool = tool
        self.slots = [dict(slot) for slot in slots]
        self._places: dict[str, str] = {}
        self._plans: dict[tuple, dict[str, Any]] = {}
        self._nodes: dict[str, dict[str, Any]] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._row_items: dict[str, QTreeWidgetItem] = {}

        self._label("Name")
        self.name = QLineEdit(name, self)
        self.name.setObjectName("slots:name")
        self.name.setPlaceholderText("The works' name")
        self.name.textChanged.connect(self._refresh)
        self.fields["name"] = self.name
        self.body.addWidget(self.name)

        self.rows = QTreeWidget(self)
        self.rows.setObjectName("slots:rows")
        self.rows.setRootIsDecorated(False)
        self.rows.setHeaderLabels(["Slot", "Goes in", "Saves"])
        self.rows.setUniformRowHeights(True)
        for slot in self.slots:
            item = QTreeWidgetItem([str(slot.get("label") or slot["key"]), "", ""])
            item.setData(0, KEY_ROLE, slot["key"])
            self.rows.addTopLevelItem(item)
            self._row_items[slot["key"]] = item
        self.rows.currentItemChanged.connect(lambda _now, _before: self._show_row_place())
        self._add_extra(self.rows)

        pane = QWidget(self)
        column = QVBoxLayout(pane)
        column.setContentsMargins(0, 0, 0, 0)
        self.filter = QLineEdit(pane)
        self.filter.setPlaceholderText("Filter subprojects, tasks and categories")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        column.addWidget(self.filter)
        self.tree = QTreeWidget(pane)
        self.tree.setObjectName("slots:tree")
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.currentItemChanged.connect(lambda _now, _before: self._picked())
        column.addWidget(self.tree, 1)

        # The form goes right of the tree, as in the quick Save New Work.
        outer = self.layout()
        index = outer.indexOf(self.body)
        outer.removeItem(self.body)
        right = QWidget(self)
        right_column = QVBoxLayout(right)
        right_column.setContentsMargins(8, 0, 0, 0)
        self.body.setParent(None)
        right_column.addLayout(self.body)
        self.split = QSplitter(Qt.Orientation.Horizontal, self)
        self.split.setObjectName("slots:split")
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(pane)
        self.split.addWidget(right)
        self.split.setSizes([320, 560])
        outer.insertWidget(index, self.split, 1)
        self.resize(920, 560)

        self.validate = SlotsDialog._validate
        self.apply = SlotsDialog._apply
        self._load_tree()
        self._restore()
        if self.slots:
            self.rows.setCurrentItem(self._row_items[self.slots[0]["key"]])
        self._refresh()

    def _add_extra(self, widget: QWidget) -> None:
        self._extras.append(widget)
        self.body.addWidget(widget, 1)

    # -- the tree --------------------------------------------------------------------------

    def _load_tree(self) -> None:
        try:
            nodes = self.api.call("project.tree")["nodes"]
        except HubError as exc:
            self.show_problem(f"Could not read the project: {exc.message}")
            return
        self._nodes = {node["id"]: node for node in nodes}
        rows = tree_rows(nodes, STRUCTURE)
        ratio = self.tree.devicePixelRatioF()

        def add(parent_item, parent_id) -> None:
            for node in rows.get(parent_id, ()):
                if node["kind"] == "project":
                    add(parent_item, node["id"])
                    continue
                item = QTreeWidgetItem([str(node.get("label") or node.get("name") or "")])
                item.setData(0, NODE_ROLE, node)
                icon = node_icon(node, ratio)
                if icon is not None:
                    item.setIcon(0, icon)
                if parent_item is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                self._items[node["id"]] = item
                add(item, node["id"])

        add(None, None)
        self.tree.expandAll()

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().casefold()

        def visit(item: QTreeWidgetItem) -> bool:
            shown = False
            for index in range(item.childCount()):
                shown = visit(item.child(index)) or shown
            mine = not needle or needle in item.text(0).casefold()
            item.setHidden(not (mine or shown))
            return mine or shown

        for index in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(index))

    def label_of(self, category_id: str) -> str:
        """Where ``category_id`` is, as the artist reads it: subproject / task / category."""
        parts = []
        node = self._nodes.get(category_id)
        while node is not None and node["kind"] != "project":
            parts.append(str(node.get("label") or node.get("name") or ""))
            node = self._nodes.get(node.get("parent_id") or "")
        return " / ".join(reversed(parts))

    # -- the rows --------------------------------------------------------------------------

    def select(self, key: str) -> None:
        """Make ``key``'s row the one the next pick is for."""
        self.rows.setCurrentItem(self._row_items[key])

    def place(self, key: str) -> str:
        """The category ``key``'s work goes in, or ``""``."""
        return self._places.get(key, "")

    def _selected(self) -> str:
        item = self.rows.currentItem()
        return str(item.data(0, KEY_ROLE)) if item is not None else ""

    def _show_row_place(self) -> None:
        """Point the tree at the selected row's place, without picking."""
        item = self._items.get(self.place(self._selected()))
        self.tree.blockSignals(True)
        self.tree.setCurrentItem(item)
        self.tree.blockSignals(False)
        if item is not None:
            self.tree.scrollToItem(item)

    def _picked(self) -> None:
        item = self.tree.currentItem()
        node = item.data(0, NODE_ROLE) if item is not None else None
        if node is None or node["kind"] != "category":
            return
        if not self._places:
            self._places = {slot["key"]: node["id"] for slot in self.slots}
        elif self._selected():
            self._places[self._selected()] = node["id"]
        self._refresh()

    def _plan(self, slot: dict[str, Any], category_id: str, name: str) -> dict[str, Any]:
        key = (slot["key"], category_id, name)
        if key not in self._plans:
            try:
                self._plans[key] = self.api.call(
                    "work_versions.plan_new",
                    category_id=category_id,
                    name=name,
                    dcc=slot["dcc"],
                    file_format=slot.get("file_format") or None,
                    check_format=True,
                )
            except HubError as exc:
                self._plans[key] = {"ok": False, "problem": exc.message}
        return self._plans[key]

    @staticmethod
    def _saves(plan: dict[str, Any]) -> str:
        if not plan.get("ok"):
            return str(plan.get("problem") or "It cannot be saved here.")
        number = int(plan.get("number") or 0)
        if plan.get("existing_work_id"):
            return f"v{number:03d}, the next version of {plan.get('work_name')}"
        return f"v{number:03d} of a new work, {plan.get('work_name')}"

    def _refresh(self, *_args) -> None:
        self.recheck()

    def _validate(self) -> str:
        name = self.name.text().strip()
        problem = ""
        for slot in self.slots:
            row = self._row_items[slot["key"]]
            category_id = self.place(slot["key"])
            label = str(slot.get("label") or slot["key"])
            row.setText(1, self.label_of(category_id) if category_id else "")
            if not category_id:
                row.setText(2, "")
                problem = problem or f"Pick where the {label} goes."
                continue
            if not name:
                row.setText(2, "")
                continue
            plan = self._plan(slot, category_id, name)
            row.setText(2, self._saves(plan))
            row.setToolTip(2, row.text(2))
            if not plan.get("ok"):
                problem = problem or f"{label}: {row.text(2)}"
        if not problem and not name:
            problem = "Type a name."
        return problem

    # -- memory and the answer -------------------------------------------------------------

    def _memory_key(self) -> str:
        return f"slots/{self.tool}/{os.path.normcase(self.api.project_root)}"

    def _restore(self) -> None:
        remembered = layout_store().value(self._memory_key()) or {}
        if not isinstance(remembered, dict):
            return
        for slot in self.slots:
            category_id = str(remembered.get(slot["key"]) or "")
            if self._nodes.get(category_id, {}).get("kind") == "category":
                self._places[slot["key"]] = category_id

    def _apply(self) -> dict[str, Any]:
        store = layout_store()
        store.setValue(self._memory_key(), dict(self._places))
        store.sync()
        return {
            "root": self.api.project_root,
            "name": self.name.text().strip(),
            "places": {
                slot["key"]: {
                    "category_id": self.place(slot["key"]),
                    "label": self.label_of(self.place(slot["key"])),
                }
                for slot in self.slots
            },
        }

    def ask(self) -> dict[str, Any] | None:
        """Show it; the answer, or None when cancelled."""
        if self.exec() != QDialog.DialogCode.Accepted:
            return None
        return self.result_value
