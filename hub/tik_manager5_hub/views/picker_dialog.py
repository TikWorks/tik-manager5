"""Pick a version's path without loading it (TM5-168): ``tik-hub --pick``.

TM4's picker lived inside Trigger and was built from the main window's four trees, with
the buttons that act on the scene hidden by hand. This one is the hub's own, generic and
with no scene-acting buttons at all: a caller (Trigger's file fields, a DCC tool) says
what it takes (a kind for the title, the file extensions, published only) and gets the
chosen version back.

The studio browser layout: the project and its tree on the left (subprojects, tasks,
categories, works; **Everything below** under it, as in the main window), the chosen
work's versions in the middle (its publish's LIVE and PROMOTED, the publish version
elements, then work versions, newest first, as the engine resolves them,
``pick.candidates``), the chosen version's details on the right. Every pane and column
resizes, the columns sort, and both are remembered (``layout_store``). A caller may name
the version it holds now (``current``): the picker starts on it and marks it *in field*.
Another project than the caller's may be picked from, under a warning. **Use** returns
the version: its id, kind, number, role, absolute path, the work and publish it belongs
to, and the project (``project_root``, ``project_id``).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.display import author_name, human_size, local_time
from tik_manager5_hub.views.node_icons import node_icon

__all__ = ["PickerDialog", "layout_store", "tree_rows"]

NODE_ROLE = Qt.ItemDataRole.UserRole + 1
#: What a version column sorts by (the engine's order, bytes, the ISO time).
SORT_ROLE = Qt.ItemDataRole.UserRole + 2
_KINDS = ("project", "subproject", "task", "category", "work")
#: The versions' columns; Work shows only when Everything below lists several works.
COLUMNS = ("Version", "Element", "File", "Size", "By", "When", "Work")
_WORK_COLUMN = COLUMNS.index("Work")
#: The kind filters over the versions: (label, candidate kinds).
FILTERS = (
    ("LIVE / PROMOTED", ("publish",)),
    ("Publish", ("publish_version",)),
    ("Work", ("work_version",)),
)


def tree_rows(nodes: list[dict[str, Any]]) -> dict[str | None, list[dict[str, Any]]]:
    """``{parent id: [child nodes, by label]}`` of the live structure, project down to works."""
    by_parent: dict[str | None, list[dict[str, Any]]] = {}
    for node in nodes:
        if node.get("kind") in _KINDS and not node.get("deleted"):
            by_parent.setdefault(node.get("parent_id"), []).append(node)
    for children in by_parent.values():
        children.sort(key=lambda node: str(node.get("label") or "").lower())
    return by_parent


def layout_store() -> QSettings:
    """Where the picker keeps its pane and column sizes (opaque Qt state): ``picker.ini``
    beside the user's settings file."""
    user = os.environ.get("TIK_USER_SETTINGS")
    if user:
        folder = Path(user).parent
    else:
        from tik_manager5_hub.settings import default_path

        folder = default_path().parent
    return QSettings(str(folder / "picker.ini"), QSettings.Format.IniFormat)


def version_text(candidate: dict[str, Any]) -> str:
    """``LIVE (v003)``, ``publish v002`` or ``work v004``."""
    number = f"v{int(candidate.get('number') or 0):03d}"
    if candidate["kind"] == "publish":
        return f"{str(candidate.get('via') or 'live').upper()} ({number})"
    if candidate["kind"] == "publish_version":
        return f"publish {number}"
    return f"work {number}"


def is_current(candidate: dict[str, Any], current: dict[str, Any] | None) -> bool:
    """Whether ``candidate`` is the version the caller's field names now."""
    if not current or candidate.get("work_id") != current.get("work_id"):
        return False
    if candidate.get("kind") != current.get("kind"):
        return False
    if str(candidate.get("piece") or "") != str(current.get("piece") or ""):
        return False  # one piece of a bundle (a mesh's Shape Joints) is not another
    if candidate["kind"] == "publish":
        return str(candidate.get("via") or "live") == str(current.get("via") or "live")
    return int(candidate.get("number") or 0) == int(current.get("number") or -1)


def _project_of(api: HubApi) -> tuple[str, str]:
    """``(id, label)`` of the project ``api`` has open."""
    found = ((api.project or {}).get("projects") or [{}])[0]
    label = str(found.get("label") or found.get("name") or "")
    return str(found.get("id") or ""), label or Path(api.project_root).name


def _same_root(first: str, second: str) -> bool:
    return os.path.normcase(os.path.normpath(first)) == os.path.normcase(os.path.normpath(second))


class _Row(QTreeWidgetItem):
    """A version row that sorts by ``SORT_ROLE`` where a column sets it."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        tree = self.treeWidget()
        column = tree.sortColumn() if tree is not None else 0
        mine, theirs = self.data(column, SORT_ROLE), other.data(column, SORT_ROLE)
        if mine is not None and theirs is not None:
            return mine < theirs
        return self.text(column).casefold() < other.text(column).casefold()


class PickerDialog(QDialog):
    """Pick a version of ``kind`` (a word for the title: "guides", "weights") whose file
    has one of ``extensions``.

    ``current`` names the version the caller holds now (``work_id``, ``kind``,
    ``number``, ``via``); ``projects`` are other project roots to offer and
    ``open_project`` opens one (a root to a ``HubApi``), without which the project stays.
    """

    def __init__(
        self,
        api: HubApi,
        kind: str = "",
        extensions=(),
        parent=None,
        published_only=False,
        current: dict[str, Any] | None = None,
        projects: list[str] | None = None,
        open_project: Callable[[str], HubApi] | None = None,
        roles=(),
    ):
        super().__init__(parent)
        #: Elements of these roles only (Shape Author's ``joints``), published only.
        self.roles = [str(role) for role in roles if role]
        self.api = api
        self.home = api.project_root
        self.published_only = bool(published_only) or bool(roles)
        self.kind = kind or "file"
        self.extensions = [
            extension if extension.startswith(".") else f".{extension}"
            for extension in extensions
            if extension
        ]
        self.current = dict(current) if current else None
        self.open_project = open_project
        self.chosen: dict[str, Any] | None = None
        self._path_text = ""
        self.setObjectName("picker")
        self.setWindowTitle(f"Tik Manager - pick {self.kind}")
        self.resize(1240, 640)
        layout = QVBoxLayout(self)

        heading = QHBoxLayout()
        title = QLabel(f"Pick {self.kind}", self)
        set_role(title, "title")
        heading.addWidget(title)
        takes = ", ".join(self.extensions) if self.extensions else "any file"
        shown = "published versions only" if self.published_only else "work versions shown too"
        self.intro = QLabel(
            f"{takes} · {shown}. Nothing is opened: the version goes back to the field "
            "you came from.",
            self,
        )
        set_role(self.intro, "muted")
        heading.addWidget(self.intro, 1)
        layout.addLayout(heading)

        self.banner = QFrame(self)
        set_role(self.banner, "banner")
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.setContentsMargins(8, 4, 8, 4)
        self.banner_label = QLabel(self.banner)
        self.banner_label.setWordWrap(True)
        set_role(self.banner_label, "warning")
        banner_layout.addWidget(self.banner_label)
        self.banner.hide()
        layout.addWidget(self.banner)

        self.split = QSplitter(Qt.Orientation.Horizontal, self)
        self.split.setObjectName("picker:split")
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self._build_tree_pane())
        self.split.addWidget(self._build_versions_pane())
        self.split.addWidget(self._build_details_pane())
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setStretchFactor(2, 0)
        self.split.setSizes([340, 620, 280])
        layout.addWidget(self.split, 1)

        bottom = QHBoxLayout()
        self.path_label = QLabel("Pick a work, then one of its versions.", self)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # A long path never widens the dialog: it is elided at the front (the file name
        # stays readable) and the tooltip shows it whole.
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        set_role(self.path_label, "muted")
        bottom.addWidget(self.path_label, 1)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        self.use_button = QPushButton("Use", self)
        self.use_button.setDefault(True)
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(self._use)
        bottom.addWidget(cancel)
        bottom.addWidget(self.use_button)
        layout.addLayout(bottom)

        self._fill_projects(projects or [])
        self._restore_layout()
        self.finished.connect(lambda _result: self._save_layout())
        self._load_tree()
        if self.current and self.current.get("work_id"):
            self.select_work(str(self.current["work_id"]))

    # -- building --------------------------------------------------------------------------

    def _build_tree_pane(self) -> QWidget:
        pane = QWidget(self)
        column = QVBoxLayout(pane)
        column.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        label = QLabel("Project", pane)
        set_role(label, "muted")
        row.addWidget(label)
        self.project_combo = QComboBox(pane)
        self.project_combo.setObjectName("picker:project")
        self.project_combo.setToolTip(
            "The project to pick from. Another project than the one you are working in "
            "works, but is not advised: the field would read data from that project."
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
        self.filter.setPlaceholderText("Filter works, tasks and folders")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        column.addWidget(self.filter)
        self.tree = QTreeWidget(pane)
        self.tree.setObjectName("picker:tree")
        self.tree.setHeaderLabels(["Project"])
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        # Reading a work's versions stats each one's files, so moving across works only
        # reads the work the artist stops on.
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.setInterval(200)
        self._show_timer.timeout.connect(self._show_work)
        self.tree.currentItemChanged.connect(lambda _now, _before: self._work_changed())
        column.addWidget(self.tree, 1)
        # At the bottom of the tree, as in the main window.
        self.everything_below = QCheckBox("Everything below", pane)
        self.everything_below.setToolTip(
            "A selected subproject, task or category lists the versions of every work "
            "under it, not only a work's own (TM4's Get Tasks Recursively)."
        )
        self.everything_below.toggled.connect(lambda _on: self._work_changed())
        column.addWidget(self.everything_below)
        return pane

    def _build_versions_pane(self) -> QWidget:
        pane = QWidget(self)
        column = QVBoxLayout(pane)
        column.setContentsMargins(0, 0, 0, 0)
        self.work_title = QLabel("", pane)
        set_role(self.work_title, "title")
        column.addWidget(self.work_title)
        row = QHBoxLayout()
        self.breadcrumb = QLabel("", pane)
        set_role(self.breadcrumb, "muted")
        row.addWidget(self.breadcrumb, 1)
        self.filter_buttons: dict[str, QPushButton] = {}
        for label, kinds in FILTERS:
            if self.published_only and "work_version" in kinds:
                continue  # a field that only reads never lists work versions
            button = QPushButton(label, pane)
            set_role(button, "chip")
            button.setCheckable(True)
            button.setChecked(True)
            button.setToolTip(f"Show the {label} versions")
            button.toggled.connect(lambda _on: self._apply_kind_filter())
            self.filter_buttons[label] = button
            row.addWidget(button)
        self.count_label = QLabel("", pane)
        set_role(self.count_label, "muted")
        row.addWidget(self.count_label)
        column.addLayout(row)
        self.versions = QTreeWidget(pane)
        self.versions.setObjectName("picker:versions")
        self.versions.setHeaderLabels(list(COLUMNS))
        self.versions.setRootIsDecorated(False)
        self.versions.setUniformRowHeights(True)
        header = self.versions.header()
        header.setSectionsMovable(True)
        header.setStretchLastSection(False)
        for index in range(len(COLUMNS)):
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)
        for index, width in enumerate((150, 80, 130, 70, 70, 100, 150)):
            header.resizeSection(index, width)
        header.moveSection(header.visualIndex(_WORK_COLUMN), 0)  # which work, first
        self.versions.setColumnHidden(_WORK_COLUMN, True)
        self.versions.setSortingEnabled(True)
        self.versions.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.versions.currentItemChanged.connect(lambda _now, _before: self._refresh())
        self.versions.itemDoubleClicked.connect(lambda _item, _column: self._use())
        column.addWidget(self.versions, 1)
        return pane

    def _build_details_pane(self) -> QWidget:
        pane = QFrame(self)
        set_role(pane, "card")
        column = QVBoxLayout(pane)
        self.details_title = QLabel("", pane)
        set_role(self.details_title, "title")
        self.details_title.setWordWrap(True)
        column.addWidget(self.details_title)
        grid = QGridLayout()
        self.details: dict[str, QLabel] = {}
        for row, name in enumerate(("Saved", "By", "Element", "Work")):
            label = QLabel(name, pane)
            set_role(label, "muted")
            value = QLabel("", pane)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(label, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, row, 1)
            self.details[name] = value
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)
        notes = QLabel("Notes", pane)
        set_role(notes, "muted")
        column.addWidget(notes)
        self.details_notes = QLabel("", pane)
        self.details_notes.setWordWrap(True)
        self.details_notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.details_notes)
        path = QLabel("Path", pane)
        set_role(path, "muted")
        column.addWidget(path)
        self.details_path = QLabel("", pane)
        self.details_path.setWordWrap(True)
        self.details_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.details_path)
        self.copy_button = QPushButton("Copy path", pane)
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self._path_text)
        )
        column.addWidget(self.copy_button, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch(1)
        hint = QLabel("Panes and columns resize by dragging; their sizes are remembered.", pane)
        hint.setWordWrap(True)
        set_role(hint, "muted")
        column.addWidget(hint)
        return pane

    # -- the layout ------------------------------------------------------------------------

    def _restore_layout(self) -> None:
        store = layout_store()
        split = store.value("split")
        if split is not None:
            self.split.restoreState(split)
        columns = store.value("columns")
        if columns is not None:
            self.versions.header().restoreState(columns)
            self.versions.setColumnHidden(_WORK_COLUMN, True)

    def _save_layout(self) -> None:
        store = layout_store()
        store.setValue("split", self.split.saveState())
        store.setValue("columns", self.versions.header().saveState())
        store.sync()

    # -- the project -----------------------------------------------------------------------

    def _fill_projects(self, projects: list[str]) -> None:
        self.project_combo.blockSignals(True)
        _project_id, label = _project_of(self.api)
        self.project_combo.addItem(f"{label} · this session's", self.home)
        for root in projects:
            if root and not any(
                _same_root(root, str(self.project_combo.itemData(index)))
                for index in range(self.project_combo.count())
            ):
                self.project_combo.addItem(Path(root).name or root, root)
        self.project_combo.setEnabled(
            self.open_project is not None and self.project_combo.count() > 1
        )
        self.project_combo.blockSignals(False)
        self.project_combo.currentIndexChanged.connect(self._switch_project)

    def _switch_project(self, index: int) -> None:
        root = str(self.project_combo.itemData(index) or "")
        if not root or self.open_project is None or _same_root(root, self.api.project_root):
            return
        try:
            api = self.open_project(root)
        except HubError as exc:
            self._say(f"Could not open {root}: {exc.message}", "danger")
            return
        self.api = api
        away = not _same_root(root, self.home)
        if away:
            _project_id, label = _project_of(api)
            self.banner_label.setText(
                f"Picking from {label}, not the project you are working in. Not advised: "
                "the field will read its data from that project."
            )
        self.banner.setVisible(away)
        self._load_tree()

    def _reload(self) -> None:
        work = self._current_node()
        self._load_tree()
        if work is not None:
            self.select_work(str(work.get("id")))

    # -- the tree --------------------------------------------------------------------------

    def _load_tree(self) -> None:
        self._show_timer.stop()
        self.versions.clear()
        self.work_title.setText("")
        self.breadcrumb.setText("")
        self.count_label.setText("")
        self.tree.clear()
        self._refresh()
        try:
            nodes = self.api.call("project.tree")["nodes"]
        except HubError as exc:
            self._say(f"Could not read the project: {exc.message}", "danger")
            return
        rows = tree_rows(nodes)
        ratio = self.tree.devicePixelRatioF()

        def add(parent_item, parent_id) -> None:
            for node in rows.get(parent_id, ()):
                label = str(node.get("label") or node.get("name") or "")
                if node["kind"] == "work" and node.get("latest_number"):
                    label = f"{label}  (v{int(node['latest_number']):03d})"
                item = QTreeWidgetItem([label])
                item.setData(0, NODE_ROLE, node)
                icon = node_icon(node, ratio)
                if icon is not None:
                    item.setIcon(0, icon)
                if parent_item is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                add(item, node["id"])

        add(None, None)
        self.tree.expandToDepth(2)

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().casefold()

        def visit(item: QTreeWidgetItem) -> bool:
            below = [visit(item.child(index)) for index in range(item.childCount())]
            show = not needle or needle in item.text(0).casefold() or any(below)
            item.setHidden(not show)
            if needle and any(below):
                item.setExpanded(True)
            return show

        for index in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(index))

    def _current_node(self) -> dict[str, Any] | None:
        item = self.tree.currentItem()
        return item.data(0, NODE_ROLE) if item is not None else None

    def _breadcrumb(self, item: QTreeWidgetItem | None) -> str:
        names = []
        item = item.parent() if item is not None else None
        while item is not None:
            names.append(item.text(0))
            item = item.parent()
        return " / ".join(reversed(names[:-1] if len(names) > 1 else names))

    # -- the versions ----------------------------------------------------------------------

    def select_work(self, work_id: str) -> bool:
        """Select the work ``work_id`` in the tree (a caller's starting point)."""

        def find(item: QTreeWidgetItem):
            node = item.data(0, NODE_ROLE) or {}
            if node.get("id") == work_id:
                return item
            for index in range(item.childCount()):
                found = find(item.child(index))
                if found is not None:
                    return found
            return None

        for index in range(self.tree.topLevelItemCount()):
            found = find(self.tree.topLevelItem(index))
            if found is not None:
                self.tree.setCurrentItem(found)
                self.tree.scrollToItem(found)
                self._show_timer.stop()
                self._show_work()
                return True
        return False

    def _lists_below(self, node: dict[str, Any] | None) -> bool:
        return bool(node) and node.get("kind") != "work" and self.everything_below.isChecked()

    def _work_changed(self) -> None:
        node = self._current_node()
        if not node or (node.get("kind") != "work" and not self._lists_below(node)):
            self._show_work()  # nothing to read
            return
        # The previous work's versions go at once, so Use cannot return one of them.
        self.versions.blockSignals(True)
        self.versions.clear()
        self.versions.blockSignals(False)
        self.use_button.setEnabled(False)
        self._path_text = ""
        self._say("Reading versions...")
        self._show_timer.start()

    def _works_below(self, item: QTreeWidgetItem) -> list[dict[str, Any]]:
        found = []
        for index in range(item.childCount()):
            child = item.child(index)
            node = child.data(0, NODE_ROLE) or {}
            if node.get("kind") == "work":
                found.append(node)
            found.extend(self._works_below(child))
        return found

    def _show_work(self) -> None:
        self._show_timer.stop()
        self.versions.clear()
        item = self.tree.currentItem()
        node = self._current_node()
        self.work_title.setText(str((node or {}).get("label") or ""))
        self.breadcrumb.setText(self._breadcrumb(item))
        if not node:
            self._refresh()
            return
        if node.get("kind") == "work":
            works = [node]
        elif self._lists_below(node):
            works = self._works_below(item)
        else:
            self._refresh()
            return
        self.versions.setColumnHidden(_WORK_COLUMN, node["kind"] == "work")
        found: list[dict[str, Any]] = []
        for work in works:
            try:
                candidates = self.api.call(
                    "pick.candidates",
                    work_id=work["id"],
                    extensions=self.extensions,
                    published_only=self.published_only,
                    roles=self.roles,
                )["candidates"]
            except HubError as exc:
                self._say(f"Could not read the versions: {exc.message}", "danger")
                return
            label = str(work.get("label") or "")
            found.extend({**candidate, "work_label": label} for candidate in candidates)
        self.versions.setSortingEnabled(False)
        pick = None
        for order, candidate in enumerate(found):
            row = self._row(order, candidate)
            self.versions.addTopLevelItem(row)
            if is_current(candidate, self.current):
                pick = row
        self.versions.setSortingEnabled(True)
        self._apply_kind_filter()
        if pick is None:
            pick = next(
                (
                    self.versions.topLevelItem(index)
                    for index in range(self.versions.topLevelItemCount())
                    if not self.versions.topLevelItem(index).isHidden()
                ),
                None,
            )
        if pick is not None:
            self.versions.setCurrentItem(pick)
        self._refresh()

    def _row(self, order: int, candidate: dict[str, Any]) -> _Row:
        path = str(candidate["path"])
        try:
            size = os.path.getsize(path)
        except OSError:
            size = None
        when = str(candidate.get("created_at") or "")
        version = version_text(candidate)
        held = is_current(candidate, self.current)
        if held:
            version = f"{version} · in field"
        element = self._element(candidate)
        row = _Row(
            [
                version,
                element,
                path.rsplit("/", 1)[-1],
                human_size(size) if size is not None else "",
                author_name(str(candidate.get("created_by") or "")),
                local_time(when),
                str(candidate.get("work_label") or ""),
            ]
        )
        row.setData(0, NODE_ROLE, candidate)
        row.setData(0, SORT_ROLE, order)
        row.setData(3, SORT_ROLE, size if size is not None else -1)
        row.setData(5, SORT_ROLE, when)
        row.setToolTip(2, path)
        palette = theme.current()
        colour = {
            "publish": palette.live if candidate.get("via") != "promoted" else palette.promoted,
            "publish_version": palette.contrast,
        }.get(candidate["kind"])
        if colour:
            row.setForeground(0, QColor(colour))
        if held:
            font = row.font(0)
            font.setBold(True)
            for column in range(len(COLUMNS)):
                row.setFont(column, font)
        return row

    def _element(self, candidate: dict[str, Any]) -> str:
        """A publish version's element role; a work version's file is the kind asked for
        (``scene`` for a scene, else the data kind)."""
        if candidate["kind"] != "work_version":
            role, piece = str(candidate.get("role") or ""), str(candidate.get("piece") or "")
            return f"{role} / {piece}" if piece else role
        return self.kind if self.kind != "file" else "scene"

    def _apply_kind_filter(self) -> None:
        hidden_kinds = {
            kind
            for label, kinds in FILTERS
            if label in self.filter_buttons and not self.filter_buttons[label].isChecked()
            for kind in kinds
        }
        shown = 0
        for index in range(self.versions.topLevelItemCount()):
            row = self.versions.topLevelItem(index)
            hide = (row.data(0, NODE_ROLE) or {}).get("kind") in hidden_kinds
            row.setHidden(hide)
            shown += not hide
        total = self.versions.topLevelItemCount()
        self.count_label.setText(
            f"{shown} of {total} versions" if shown != total else f"{total} versions"
        )
        current = self.versions.currentItem()
        if current is not None and current.isHidden():
            self.versions.setCurrentItem(None)
        self._refresh()

    def selected(self) -> dict[str, Any] | None:
        item = self.versions.currentItem()
        if item is None or item.isHidden():
            return None
        return item.data(0, NODE_ROLE)

    def _refresh(self) -> None:
        candidate = self.selected()
        self._path_text = ""
        self.path_label.setToolTip("")
        set_role(self.path_label, "muted")
        self._show_details(candidate)
        if candidate is not None:
            self._show_path(str(candidate["path"]))
        elif self.versions.topLevelItemCount() == 0 and self.tree.currentItem() is not None:
            node = self._current_node() or {}
            takes = ", ".join(self.extensions) if self.extensions else "a file"
            if node.get("kind") == "work":
                self.path_label.setText(
                    f"{node.get('label', 'This work')} has no version with {takes}."
                )
            elif self._lists_below(node):
                self.path_label.setText(
                    f"No work under {node.get('label')} has a version with {takes}."
                )
            else:
                self.path_label.setText(
                    "Pick a work, then one of its versions (or tick Everything below)."
                )
        elif self.versions.topLevelItemCount() == 0:
            self.path_label.setText("Pick a work, then one of its versions.")
        else:
            self.path_label.setText("Pick one of the versions.")
        self.use_button.setEnabled(candidate is not None)
        self.use_button.setText(
            f"Use {version_text(candidate)}" if candidate is not None else "Use"
        )

    def _show_details(self, candidate: dict[str, Any] | None) -> None:
        about = candidate or {}
        title = version_text(candidate) if candidate else ""
        if candidate and is_current(candidate, self.current):
            title = f"{title} · in field"
        self.details_title.setText(title)
        self.details["Saved"].setText(local_time(about.get("created_at")))
        self.details["By"].setText(author_name(str(about.get("created_by") or "")))
        self.details["Element"].setText(self._element(candidate) if candidate else "")
        self.details["Work"].setText(str(about.get("work_label") or ""))
        self.details_notes.setText(str(about.get("notes") or ("—" if candidate else "")))
        self.details_path.setText(str(about.get("path") or ""))
        self.copy_button.setEnabled(candidate is not None)

    def _say(self, text: str, role: str = "muted") -> None:
        self._path_text = ""
        self.path_label.setToolTip("")
        self.path_label.setText(text)
        set_role(self.path_label, role)

    def _show_path(self, path: str) -> None:
        self._path_text = path
        self.path_label.setToolTip(path)
        self._elide_path()

    def _elide_path(self) -> None:
        if not self._path_text:
            return
        width = max(40, self.path_label.width())
        self.path_label.setText(
            self.path_label.fontMetrics().elidedText(
                self._path_text, Qt.TextElideMode.ElideLeft, width
            )
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._elide_path()

    def path_text(self) -> str:
        """The chosen version's whole path ("" before one is chosen)."""
        return self._path_text

    def _use(self) -> None:
        candidate = self.selected()
        if candidate is None:
            return
        project_id, _label = _project_of(self.api)
        self.chosen = {
            **{key: value for key, value in candidate.items() if key != "work_label"},
            "project_root": self.api.project_root,
            "project_id": project_id,
        }
        self.accept()
