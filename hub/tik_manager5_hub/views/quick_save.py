"""Quick Save New Work: the project's tree beside the Save New Work form, for a file a tool
writes itself (Trigger's data, a Face Designer scheme, a Shape Author working file).

The tree is the project's subprojects, tasks and categories, each category listing its
works. A category picked saves v001 of a new work there; a work picked (or its name typed)
saves the file as that work's next version, as Ingest Version does. A task alone is no
place for a work: Save waits for a category. It never makes a category.

The **Project** above the tree starts on the project the caller is working in. Another
project can be picked (a known one, or **Set project…**): the work goes there and the amber
banner says it is not advised; the choice is only this save's, remembered as the last
project used so the next dialog lists it first. Nothing else changes.

The dialog writes nothing: :attr:`QuickSaveDialog.chosen` says where and what name, and the
caller writes the work (``Engine.create_work_from_file``, which gives a live work of that
name and DCC its next version).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.node_icons import node_icon
from tik_manager5_hub.views.picker_dialog import (
    NODE_ROLE,
    _project_of,
    _same_root,
    layout_store,
    tree_rows,
)

__all__ = ["QuickSaveDialog", "last_project", "short_name"]

#: The project combo's last entry: browse for a project folder.
SET_PROJECT = "Set project…"
#: Works of another application than the caller's: listed, never picked.
_DIM = QColor("#6b6f76")


def short_name(full: str, task: str, category: str) -> str:
    """The name the artist typed for a work called ``full`` (``<task>_<category>_<name>``);
    ``""`` for the work named after its task and category alone."""
    prefix = f"{task}_{category}"
    if full == prefix:
        return ""
    if full.startswith(f"{prefix}_"):
        return full[len(prefix) + 1 :]
    return full


def last_project() -> str:
    """The project the last quick save went in, or ``""``."""
    return str(layout_store().value("quick_save/last_project") or "")


class QuickSaveDialog(FormDialog):
    """Where a new ``dcc`` work goes, and its name: the tree, and the Save New Work form.

    ``category_id`` is where it starts (the caller's own work's category; else the last
    save's in that project), ``name`` the name suggested, ``file_format`` the one format the
    tool writes (shown, never chosen). ``projects`` are other project roots to offer and
    ``open_project`` opens one (a root to a ``HubApi``); without it the project stays.
    """

    def __init__(
        self,
        api: HubApi,
        dcc: str,
        category_id: str = "",
        name: str = "",
        file_format: str = "",
        parent: QWidget | None = None,
        projects: list[str] | None = None,
        open_project: Callable[[str], HubApi] | None = None,
    ):
        super().__init__(
            parent, "Save New Work", "Pick where it goes in the tree, then name it.", action="Save"
        )
        self.setObjectName("quick_save")
        self.api = api
        self.home = api.project_root
        self.dcc = dcc
        self.file_format = file_format
        self.open_project = open_project
        self.chosen: dict[str, Any] | None = None
        self._typed = name
        self._nodes: dict[str, dict[str, Any]] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._plan_key: tuple | None = None
        self._plan: dict[str, Any] | None = None

        self.goes_in = QLabel("")
        self.goes_in.setObjectName("quick_save:goes_in")
        self.goes_in.setWordWrap(True)
        set_role(self.goes_in, "muted")
        self._label("Goes in")
        self.add_widget(self.goes_in)
        self.add_name(
            "name",
            "Name",
            name,
            placeholder="main, blocking, proxy...",
            what="work name",
            optional=True,
        )
        self.format_label = QLabel(file_format or "a folder")
        set_role(self.format_label, "muted")
        self._label("File format")
        self.add_widget(self.format_label)
        self.add_notes("notes", "Notes", placeholder="What is this work for?")
        self._add_plan_card()
        self.validate = QuickSaveDialog._validate
        self.apply = QuickSaveDialog._apply

        self.banner = QFrame(self)
        set_role(self.banner, "banner")
        banner_row = QHBoxLayout(self.banner)
        banner_row.setContentsMargins(8, 4, 8, 4)
        self.banner_label = QLabel(self.banner)
        self.banner_label.setWordWrap(True)
        set_role(self.banner_label, "warning")
        banner_row.addWidget(self.banner_label)
        self.banner.hide()

        # The form's body goes right of the tree; the banner above both.
        outer = self.layout()
        index = outer.indexOf(self.body)
        outer.removeItem(self.body)
        right = QWidget(self)
        right_column = QVBoxLayout(right)
        right_column.setContentsMargins(8, 0, 0, 0)
        self.body.setParent(None)
        right_column.addLayout(self.body)
        right_column.addStretch(1)
        self.split = QSplitter(Qt.Orientation.Horizontal, self)
        self.split.setObjectName("quick_save:split")
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self._build_tree_pane())
        self.split.addWidget(right)
        self.split.setSizes([330, 440])
        outer.insertWidget(index, self.banner)
        outer.insertWidget(index + 1, self.split, 1)
        self.resize(820, 600)

        self._fill_projects(projects or [])
        self._restore_layout()
        self.finished.connect(lambda _result: self._save_layout())
        self._load_tree()
        self._start_at(category_id)

    # -- building --------------------------------------------------------------------------

    def _add_plan_card(self) -> None:
        from tik_manager5_hub.actions import DccActions

        DccActions._add_plan_card(self, self)

    def _build_tree_pane(self) -> QWidget:
        pane = QWidget(self)
        column = QVBoxLayout(pane)
        column.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        label = QLabel("Project", pane)
        set_role(label, "muted")
        row.addWidget(label)
        self.project_combo = QComboBox(pane)
        self.project_combo.setObjectName("quick_save:project")
        self.project_combo.setToolTip(
            "The project the work goes in. It starts on the one you are working in; another "
            "is only this save's."
        )
        row.addWidget(self.project_combo, 1)
        self.reload_button = QPushButton(pane)
        self.reload_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload)
        )
        self.reload_button.setToolTip("Read the project again")
        self.reload_button.setFixedWidth(28)
        self.reload_button.clicked.connect(self._reload)
        row.addWidget(self.reload_button)
        column.addLayout(row)
        self.filter = QLineEdit(pane)
        self.filter.setPlaceholderText("Filter subprojects, tasks, categories and works")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        column.addWidget(self.filter)
        self.tree = QTreeWidget(pane)
        self.tree.setObjectName("quick_save:tree")
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.currentItemChanged.connect(lambda _now, _before: self._picked())
        column.addWidget(self.tree, 1)
        return pane

    # -- the layout ------------------------------------------------------------------------

    def _restore_layout(self) -> None:
        split = layout_store().value("quick_save/split")
        if split is not None:
            self.split.restoreState(split)

    def _save_layout(self) -> None:
        store = layout_store()
        store.setValue("quick_save/split", self.split.saveState())
        store.setValue("quick_save/expanded", self._expanded())
        store.sync()

    def _expanded(self) -> list[str]:
        return [node_id for node_id, item in self._items.items() if item.isExpanded()]

    # -- the project -----------------------------------------------------------------------

    def _fill_projects(self, projects: list[str]) -> None:
        self.project_combo.blockSignals(True)
        _project_id, label = _project_of(self.api)
        self.project_combo.addItem(label, self.home)
        remembered = last_project()
        for root in [remembered, *projects]:
            if root and not any(
                _same_root(root, str(self.project_combo.itemData(index)))
                for index in range(self.project_combo.count())
            ):
                self.project_combo.addItem(Path(root).name or root, root)
        if self.open_project is not None:
            self.project_combo.insertSeparator(self.project_combo.count())
            self.project_combo.addItem(SET_PROJECT, "")
        self.project_combo.setEnabled(self.open_project is not None)
        self.project_combo.blockSignals(False)
        self.project_combo.currentIndexChanged.connect(self._switch_project)

    def _switch_project(self, index: int) -> None:
        root = str(self.project_combo.itemData(index) or "")
        if not root and self.project_combo.itemText(index) == SET_PROJECT:
            root = QFileDialog.getExistingDirectory(self, "Which project?", self.home)
            if not root:
                self._show_project(self.api.project_root)
                return
        if not root or self.open_project is None or _same_root(root, self.api.project_root):
            return
        try:
            api = self.open_project(root)
        except HubError as exc:
            self.show_problem(f"Could not open {root}: {exc.message}")
            self._show_project(self.api.project_root)
            return
        self.api = api
        self._show_project(root)
        away = not _same_root(root, self.home)
        if away:
            _project_id, label = _project_of(api)
            self.banner_label.setText(
                f"Saving into {label}, not the project you are working in. Not advised: the "
                "work's files will not be beside the work you came from."
            )
        self.banner.setVisible(away)
        self._load_tree()
        self._start_at("")

    def _show_project(self, root: str) -> None:
        """Point the combo at ``root`` (added when it is new), quietly."""
        self.project_combo.blockSignals(True)
        for index in range(self.project_combo.count()):
            data = str(self.project_combo.itemData(index) or "")
            if data and _same_root(data, root):
                self.project_combo.setCurrentIndex(index)
                break
        else:
            self.project_combo.insertItem(1, Path(root).name or root, root)
            self.project_combo.setCurrentIndex(1)
        self.project_combo.blockSignals(False)

    def _reload(self) -> None:
        here = self._current()
        self._load_tree()
        self._start_at(here["id"] if here else "")

    # -- the tree --------------------------------------------------------------------------

    def _load_tree(self) -> None:
        self.tree.clear()
        self._items.clear()
        try:
            nodes = self.api.call("project.tree")["nodes"]
        except HubError as exc:
            self.show_problem(f"Could not read the project: {exc.message}")
            return
        self._nodes = {node["id"]: node for node in nodes}
        rows = tree_rows(nodes)
        ratio = self.tree.devicePixelRatioF()

        def add(parent_item, parent_id) -> None:
            for node in rows.get(parent_id, ()):
                if node["kind"] == "project":
                    add(parent_item, node["id"])
                    continue
                parent_kind = self._nodes.get(node.get("parent_id") or "", {}).get("kind")
                if node["kind"] == "work" and parent_kind != "category":
                    continue
                item = QTreeWidgetItem([self._row_text(node)])
                item.setData(0, NODE_ROLE, node)
                icon = node_icon(node, ratio)
                if icon is not None:
                    item.setIcon(0, icon)
                if node["kind"] == "work" and not self._ours(node):
                    # Another application's work: never this file's next version.
                    item.setForeground(0, QBrush(_DIM))
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    item.setToolTip(0, f"A {node.get('type') or 'other'} work: not for this file")
                if parent_item is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                self._items[node["id"]] = item
                add(item, node["id"])

        add(None, None)
        expanded = layout_store().value("quick_save/expanded") or []
        if isinstance(expanded, str):
            expanded = [expanded]
        for node_id in expanded:
            if node_id in self._items:
                self._items[node_id].setExpanded(True)
        if not expanded:
            self.tree.expandToDepth(2)

    @staticmethod
    def _row_text(node: dict[str, Any]) -> str:
        label = str(node.get("label") or node.get("name") or "")
        if node["kind"] == "work" and node.get("latest_number"):
            return f"{label}  v{int(node['latest_number']):03d}"
        return label

    def _ours(self, node: dict[str, Any]) -> bool:
        return str(node.get("type") or "").casefold() == self.dcc.casefold()

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().casefold()

        def visit(item: QTreeWidgetItem) -> bool:
            shown = False
            for index in range(item.childCount()):
                shown = visit(item.child(index)) or shown
            mine = not needle or needle in item.text(0).casefold()
            item.setHidden(not (mine or shown))
            if needle and shown:
                item.setExpanded(True)
            return mine or shown

        for index in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(index))

    def _start_at(self, node_id: str) -> None:
        """Select ``node_id`` (the caller's category), else the last save's category in
        this project; open its parents."""
        if node_id not in self._items:
            store = layout_store()
            node_id = str(store.value(self._last_key()) or "")
        item = self._items.get(node_id)
        if item is None:
            self.recheck()
            return
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        item.setExpanded(True)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        self.recheck()

    def _last_key(self) -> str:
        return f"quick_save/last_category/{os.path.normcase(self.api.project_root)}"

    def _current(self) -> dict[str, Any] | None:
        item = self.tree.currentItem()
        return item.data(0, NODE_ROLE) if item is not None else None

    def _category(self) -> dict[str, Any] | None:
        """The category the work goes in: the one picked, or a picked work's."""
        node = self._current()
        if node is None:
            return None
        if node["kind"] == "work":
            node = self._nodes.get(node.get("parent_id") or "")
        return node if node is not None and node["kind"] == "category" else None

    def _breadcrumb(self, node: dict[str, Any] | None) -> str:
        parts = []
        while node is not None and node["kind"] != "project":
            parts.append(str(node.get("label") or ""))
            node = self._nodes.get(node.get("parent_id") or "")
        return " / ".join(reversed(parts))

    def _picked(self) -> None:
        """A work picked locks the name to its own; anything else gives the typed one back."""
        node = self._current()
        field = self.fields["name"]
        if node is not None and node["kind"] == "work":
            if not field.isReadOnly():
                self._typed = field.text()
            category = self._nodes.get(node.get("parent_id") or "", {})
            task = self._nodes.get(category.get("parent_id") or "", {})
            field.setReadOnly(True)
            field.setText(
                short_name(
                    str(node.get("name") or ""),
                    str(task.get("name") or ""),
                    str(category.get("name") or ""),
                )
            )
        elif field.isReadOnly():
            field.setReadOnly(False)
            field.setText(self._typed)
        self.recheck()

    # -- run -------------------------------------------------------------------------------

    def _validate(self) -> str:
        from tik_manager5_hub.actions import DccActions

        self.goes_in.setText(self._breadcrumb(self._current()))
        category = self._category()
        if category is None:
            self.ok_button.setText("Save")
            DccActions._show_plan(self, self, None)
            return "Pick a category (or a work) in the tree."
        typed = self.fields["name"].text().strip()
        key = (self.api.project_root, category["id"], typed)
        if key != self._plan_key:
            try:
                self._plan = self.api.call(
                    "work_versions.plan_new",
                    category_id=category["id"],
                    name=typed,
                    dcc=self.dcc,
                    # what will be saved: a work of another kind (a folder stream
                    # for a .tr session) is refused here, with the window open
                    file_format=self.file_format or None,
                    check_format=True,
                )
            except HubError as exc:
                self._plan = {"ok": False, "problem": exc.message}
            self._plan_key = key
        plan = self._plan or {}
        self.ok_button.setText("Save Version" if plan.get("existing_work_id") else "Save")
        return DccActions._show_plan(self, self, plan)

    def _apply(self) -> dict[str, Any]:
        category = self._category() or {}
        root = self.api.project_root
        store = layout_store()
        store.setValue("quick_save/last_project", root)
        store.setValue(self._last_key(), category.get("id", ""))
        store.sync()
        self.chosen = {
            "root": root,
            "category_id": category.get("id", ""),
            "name": self.value("name").strip(),
            "notes": self.value("notes").strip(),
        }
        return self.chosen

    def ask(self) -> dict[str, Any] | None:
        """Show it; the choice, or None when cancelled."""
        if self.exec() != QDialog.DialogCode.Accepted:
            return None
        return self.result_value
