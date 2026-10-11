"""The in-DCC main window, laid out as Tik Manager 4's main UI.

From the top: the menu bar (File, UI Elements, Purgatory, Help), the project row (logo,
"Project:" path, SET, R, then "User:"), four columns side by side (Sub-Projects, Tasks, Works
with Work / Publish and the category tabs, Versions), the work buttons (Save New Work,
Increment Version, Ingest Version, Publish Scene) and the status bar. It opens without a
scene and without ``TIK_PROJECT_ROOT``: it sets the last project, or asks for one.

What it does goes through ``Session`` (saving, publishing, opening) and the engine
(structure); what it shows comes from ``ProjectBrowser``. The DCC handler decides what Load,
Import and Reference mean.

Python 3.9 syntax. Building ``TikMainWindow`` needs Qt (``tik_bridge.qt``); importing this
module does not.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional

from tik_bridge import qt
from tik_bridge.browser import ProjectBrowser, create_new_project, project_templates
from tik_bridge.ui import dialogs
from tik_bridge.ui.widgets import (
    SUBPROJECT_COLOR,
    TASK_COLOR,
    VERSION_COLOR,
    WORK_COLOR,
    ColumnHeader,
    FilterWidget,
    TikButton,
    TikIconButton,
    VerticalSeparator,
    ask,
    enum,
    icon,
    pixmap,
    style_sheet,
    tell,
)
from tik_bridge.user import UserSettings, check_project_folder

__all__ = ["WINDOW_NAME", "TikMainWindow"]

LOG = logging.getLogger(__name__)

WINDOW_NAME = "Tik Manager 5"
OBJECT_NAME = "TikManager5MainUI"

_TYPE_ICONS = {"asset": "asset", "shot": "shot", "sequence": "sequence", "episode": "episode"}
_STATE_COLORS = {
    "active": (255, 255, 0),
    "published": (0, 255, 0),
    "omitted": (255, 255, 0),
}
_ID_ROLE = 256  # Qt.UserRole

_Base = qt.QtWidgets.QMainWindow if qt.available() else object


def _default_session(root: str, handler):
    from tik_bridge.session import Session, open_engine

    return Session(open_engine(root), handler)


class TikMainWindow(_Base):  # type: ignore[misc, valid-type]
    """TM4's main window over a TM5 project.

    ``handler`` is the DCC handler. ``project_root`` is set first; otherwise the scene's
    project, then the last project. ``session_factory(root, handler)`` makes the ``Session``
    (tests pass one with a fake launcher).
    """

    def __init__(
        self,
        handler,
        project_root: Optional[str] = None,
        settings: Optional[UserSettings] = None,
        session_factory: Optional[Callable[[str, Any], Any]] = None,
        parent=None,
        hub_finder: Optional[Callable[[], Optional[List[str]]]] = None,
    ):
        qt.require()
        super().__init__(parent)
        self.handler = handler
        self.settings = settings or UserSettings()
        self._session_factory = session_factory or _default_session
        self._hub_finder = hub_finder
        self.session = None
        self.browser: Optional[ProjectBrowser] = None
        self.purgatory = False
        self._restoring = False

        self.setObjectName(OBJECT_NAME)
        self.setWindowTitle("%s - %s" % (WINDOW_NAME, _dcc_title(handler)))
        self.setStyleSheet(style_sheet())
        self.resize(1200, 800)

        central = qt.QtWidgets.QWidget(self)
        self.setCentralWidget(central)
        self.master_layout = qt.QtWidgets.QVBoxLayout(central)
        self._build_project_row()
        self._build_columns()
        self._build_buttons()
        self._build_menus()
        self.setStatusBar(qt.QtWidgets.QStatusBar(self))
        self.status("Ready")

        root = project_root or self._scene_project() or self.settings.last_project
        if root and check_project_folder(root).ok:
            self.set_project(root, quiet=True)
        else:
            self._show_no_project()

    # ================================================================== building

    def _build_project_row(self) -> None:
        widgets = qt.QtWidgets
        row = widgets.QHBoxLayout()
        logo = widgets.QLabel(self)
        logo.setPixmap(pixmap("logo-tik"))
        logo.setScaledContents(True)
        logo.setFixedSize(40, 40)
        self.project_widget = widgets.QWidget(self)
        project_layout = widgets.QHBoxLayout(self.project_widget)
        project_layout.setContentsMargins(0, 0, 0, 0)
        project_layout.addWidget(logo)
        project_layout.addWidget(widgets.QLabel("Project: ", self))
        self.project_path = widgets.QLineEdit(self)
        self.project_path.setReadOnly(True)
        project_layout.addWidget(self.project_path)
        self.set_project_btn = TikButton("SET", self)
        self.set_project_btn.setToolTip("Opens up Set Project Dialog")
        project_layout.addWidget(self.set_project_btn)
        self.recent_btn = TikButton("R", self)
        self.recent_btn.setToolTip("Set recent project")
        self.recent_btn.setMaximumWidth(30)
        project_layout.addWidget(self.recent_btn)
        self.hub_btn = TikButton("Hub", self)
        self.hub_btn.setToolTip("Open the Tik Manager hub: projects, structure, reviews")
        project_layout.addWidget(self.hub_btn)
        row.addWidget(self.project_widget)
        self.user_widget = widgets.QWidget(self)
        user_layout = widgets.QHBoxLayout(self.user_widget)
        user_layout.setContentsMargins(0, 0, 0, 0)
        user_layout.addWidget(VerticalSeparator(parent=self))
        user_label = widgets.QLabel("User: ", self)
        user_label.setStyleSheet("font-weight: bold;")
        user_layout.addWidget(user_label)
        self.user_name = widgets.QLabel("", self)
        user_layout.addWidget(self.user_name)
        row.addWidget(self.user_widget)
        self.master_layout.addLayout(row)
        self.set_project_btn.clicked.connect(self.on_set_project)
        self.recent_btn.clicked.connect(self.on_recent_project)
        self.hub_btn.clicked.connect(self.on_open_hub)

    def _build_columns(self) -> None:
        widgets = qt.QtWidgets
        self.splitter = widgets.QSplitter(qt.qt_enum("Orientation", "Horizontal"), self)
        self.splitter.setHandleWidth(5)

        # Sub-Projects
        column = self._column(SUBPROJECT_COLOR, "Sub-Projects")
        self.subproject_header, layout = column
        self.recursive_cb = widgets.QCheckBox("Get Tasks Recursively", self)
        layout.addWidget(self.recursive_cb)
        self.subproject_tree = self._tree("subview")
        layout.addWidget(self.subproject_tree)
        self.subproject_filter = FilterWidget(self)
        layout.addWidget(self.subproject_filter)

        # Tasks
        self.task_header, layout = self._column(TASK_COLOR, "Tasks")
        self.task_tree = self._tree()
        layout.addWidget(self.task_tree)
        self.task_filter = FilterWidget(self)
        layout.addWidget(self.task_filter)

        # Works
        self.work_header, layout = self._column(WORK_COLOR, "Works")
        radios = widgets.QHBoxLayout()
        radios.setSpacing(6)
        self.work_radio = widgets.QRadioButton("Work", self)
        self.publish_radio = widgets.QRadioButton("Publish", self)
        self.work_radio.setChecked(True)
        radios.addWidget(self.work_radio)
        radios.addWidget(self.publish_radio)
        radios.addStretch()
        layout.addLayout(radios)
        self.category_tabs = widgets.QTabBar(self)
        self.category_tabs.setObjectName("category_tab_widget")
        self.category_tabs.setUsesScrollButtons(True)
        self.category_tabs.setExpanding(False)
        self.category_tabs.setDrawBase(False)
        layout.addWidget(self.category_tabs)
        self.work_tree = self._tree()
        layout.addWidget(self.work_tree)
        self.work_filter = FilterWidget(self)
        layout.addWidget(self.work_filter)

        # Versions
        self.version_header, layout = self._column(VERSION_COLOR, "Versions")
        self._build_version_panel(layout)

        self.master_layout.addWidget(self.splitter, 1)
        self.splitter.setSizes(self.settings.get("split_sizes") or [291, 180, 290, 291])

        self.subproject_tree.itemSelectionChanged.connect(self._on_subproject_selected)
        self.recursive_cb.toggled.connect(lambda _on: self._on_subproject_selected())
        self.task_tree.itemSelectionChanged.connect(self._on_task_selected)
        self.category_tabs.currentChanged.connect(lambda _i: self._on_category_changed())
        self.work_radio.toggled.connect(lambda _on: self._on_category_changed())
        self.work_tree.itemSelectionChanged.connect(self._on_work_selected)
        self.work_tree.itemDoubleClicked.connect(lambda _item, _col: self.on_load())
        self.subproject_filter.textChanged.connect(lambda t: _filter_tree(self.subproject_tree, t))
        self.task_filter.textChanged.connect(lambda t: _filter_tree(self.task_tree, t))
        self.work_filter.textChanged.connect(lambda t: _filter_tree(self.work_tree, t))
        self.subproject_header.refresh_btn.clicked.connect(self.refresh)
        self.task_header.refresh_btn.clicked.connect(self._on_subproject_selected)
        self.work_header.refresh_btn.clicked.connect(self._on_category_changed)
        self.version_header.refresh_btn.clicked.connect(self._on_work_selected)
        for tree, menu in (
            (self.subproject_tree, self._subproject_menu),
            (self.task_tree, self._task_menu),
            (self.work_tree, self._work_menu),
        ):
            tree.setContextMenuPolicy(qt.qt_enum("ContextMenuPolicy", "CustomContextMenu"))
            tree.customContextMenuRequested.connect(menu)

    def _column(self, color, title):
        widget = qt.QtWidgets.QWidget(self.splitter)
        layout = qt.QtWidgets.QVBoxLayout(widget)
        layout.setContentsMargins(2, 2, 2, 2)
        header = ColumnHeader(title, color, widget)
        layout.addWidget(header)
        return header, layout

    def _tree(self, object_name: str = ""):
        tree = qt.QtWidgets.QTreeWidget(self)
        if object_name:
            tree.setObjectName(object_name)
        tree.setHeaderLabels(["name"])
        tree.setRootIsDecorated(object_name == "subview")
        tree.setUniformRowHeights(True)
        tree.setSortingEnabled(False)
        return tree

    def _build_version_panel(self, layout) -> None:
        widgets = qt.QtWidgets
        row = widgets.QHBoxLayout()
        row.addStretch()
        label = widgets.QLabel("Version: ", self)
        label.setFont(qt.QtGui.QFont("Arial", 10))
        row.addWidget(label)
        self.version_combo = widgets.QComboBox(self)
        self.version_combo.setMinimumSize(qt.QtCore.QSize(90, 30))
        row.addWidget(self.version_combo)
        self.live_btn = TikIconButton("star", size=30, circle=False, parent=self)
        self.live_btn.setToolTip("Make the selected publish version the live one.")
        self.live_btn.hide()
        row.addWidget(self.live_btn)
        self.preview_btn = TikIconButton("player", size=30, circle=False, parent=self)
        self.preview_btn.setEnabled(False)
        self.preview_btn.setToolTip("Previews are not made by Tik Manager 5 yet.")
        row.addWidget(self.preview_btn)
        layout.addLayout(row)
        self.date_lbl = widgets.QLabel("---", self)
        self.date_lbl.setStyleSheet("color: grey;")
        self.date_lbl.setAlignment(qt.qt_enum("AlignmentFlag", "AlignRight"))
        layout.addWidget(self.date_lbl)
        owner = widgets.QHBoxLayout()
        owner.addStretch()
        self.owner_lbl = widgets.QLabel("Owner: ", self)
        self.owner_lbl.setFont(qt.QtGui.QFont("Arial", 10))
        owner.addWidget(self.owner_lbl)
        self.info_btn = TikIconButton("info", size=30, circle=False, parent=self)
        self.info_btn.setToolTip("Version details")
        owner.addWidget(self.info_btn)
        layout.addLayout(owner)
        layout.addWidget(widgets.QLabel("Element: ", self))
        element_row = widgets.QHBoxLayout()
        self.element_combo = widgets.QComboBox(self)
        element_row.addWidget(self.element_combo)
        self.element_view_btn = TikIconButton("view", size=30, circle=False, parent=self)
        self.element_view_btn.setToolTip("Show the element's folder")
        element_row.addWidget(self.element_view_btn)
        layout.addLayout(element_row)
        layout.addWidget(widgets.QLabel("Ingest with: ", self))
        self.ingest_combo = widgets.QComboBox(self)
        layout.addWidget(self.ingest_combo)
        layout.addWidget(widgets.QLabel("Notes: ", self))
        self.notes_view = widgets.QPlainTextEdit(self)
        self.notes_view.setReadOnly(True)
        self.notes_view.setToolTip("Right click to edit the notes")
        self.notes_view.setContextMenuPolicy(qt.qt_enum("ContextMenuPolicy", "CustomContextMenu"))
        layout.addWidget(self.notes_view, 1)
        self.thumbnail = widgets.QLabel(self)
        self.thumbnail.setMinimumSize(qt.QtCore.QSize(55, 30))
        self.thumbnail.setFrameShape(enum(widgets.QFrame, "Shape", "Box"))
        self.thumbnail.setAlignment(qt.qt_enum("AlignmentFlag", "AlignCenter"))
        self.thumbnail.setSizePolicy(
            enum(widgets.QSizePolicy, "Policy", "Ignored"),
            enum(widgets.QSizePolicy, "Policy", "Ignored"),
        )
        layout.addWidget(self.thumbnail, 1)
        buttons = widgets.QHBoxLayout()
        self.import_btn = TikButton("Import", self)
        self.load_btn = TikButton("Load", self)
        self.reference_btn = TikButton("Reference", self)
        for button in (self.import_btn, self.load_btn, self.reference_btn):
            button.setEnabled(False)
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.version_combo.currentIndexChanged.connect(lambda _i: self._on_version_changed())
        self.element_combo.currentIndexChanged.connect(lambda _i: self._update_version_buttons())
        self.import_btn.clicked.connect(self.on_import)
        self.load_btn.clicked.connect(self.on_load)
        self.reference_btn.clicked.connect(self.on_reference)
        self.info_btn.clicked.connect(self.on_version_info)
        self.element_view_btn.clicked.connect(self.on_show_element)
        self.live_btn.clicked.connect(self.on_set_live)
        self.notes_view.customContextMenuRequested.connect(self._notes_menu)
        self.version_combo.setContextMenuPolicy(
            qt.qt_enum("ContextMenuPolicy", "CustomContextMenu")
        )
        self.version_combo.customContextMenuRequested.connect(self._version_menu)

    def _build_buttons(self) -> None:
        widgets = qt.QtWidgets
        self.buttons_frame = widgets.QFrame(self)
        self.buttons_frame.setMaximumHeight(50)
        row = widgets.QHBoxLayout(self.buttons_frame)
        row.setContentsMargins(0, 0, 0, 0)
        self.save_new_work_btn = TikButton("Save New Work", self)
        self.increment_version_btn = TikButton("Increment Version", self)
        self.ingest_version_btn = TikButton("Ingest Version", self)
        self.publish_scene_btn = TikButton("Publish Scene", self)
        self.publish_scene_btn.setIcon(icon("published"))
        self.publish_scene_btn.setIconSize(qt.QtCore.QSize(24, 24))
        for button in (
            self.save_new_work_btn,
            self.increment_version_btn,
            self.ingest_version_btn,
            self.publish_scene_btn,
        ):
            button.setMinimumSize(12, 40)
            row.addWidget(button)
        row.addStretch(1)
        self.master_layout.addWidget(self.buttons_frame)
        self.save_new_work_btn.clicked.connect(self.on_new_work)
        self.increment_version_btn.clicked.connect(self.on_increment_version)
        self.ingest_version_btn.clicked.connect(self.on_ingest_version)
        self.publish_scene_btn.clicked.connect(self.on_publish_scene)

    def _build_menus(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("File")
        self._add(file_menu, "&Create New Project", self.on_create_project)
        self._add(file_menu, "&Set Project", self.on_set_project)
        file_menu.addSeparator()
        self._add(file_menu, "Save New Work", self.on_new_work)
        self._add(file_menu, "Increment Version", self.on_increment_version)
        self._add(file_menu, "Ingest Version", self.on_ingest_version)
        self._add(file_menu, "Publish Scene", self.on_publish_scene)
        file_menu.addSeparator()
        self._add(file_menu, "Load", self.on_load)
        self._add(file_menu, "Import", self.on_import)
        file_menu.addSeparator()
        self._add(file_menu, "Open Hub", self.on_open_hub)
        file_menu.addSeparator()
        self._add(file_menu, "Exit", self.close)

        ui_menu = bar.addMenu("UI Elements")
        self.project_visibility = self._toggle(ui_menu, "Show Project Bar", self.project_widget)
        self.user_visibility = self._toggle(ui_menu, "Show User Bar", self.user_widget)
        self.buttons_visibility = self._toggle(ui_menu, "Show Buttons", self.buttons_frame)

        purgatory = bar.addMenu("Purgatory")
        self.show_deleted_action = qt.QAction("Show Deleted Items", self)
        self.show_deleted_action.setCheckable(True)
        self.show_deleted_action.toggled.connect(self._set_purgatory)
        purgatory.addAction(self.show_deleted_action)

        help_menu = bar.addMenu("Help")
        self._add(help_menu, "Open Hub", self.on_open_hub)
        self._add(help_menu, "Online Docs", self._online_docs)

    def _add(self, menu, text: str, slot) -> Any:
        action = qt.QAction(text, self)
        action.triggered.connect(lambda _checked=False: slot())
        menu.addAction(action)
        return action

    def _toggle(self, menu, text: str, widget) -> Any:
        action = qt.QAction(text, self)
        action.setCheckable(True)
        action.setChecked(True)
        action.toggled.connect(widget.setVisible)
        menu.addAction(action)
        visible = (self.settings.get("ui_elements") or {}).get(text, True)
        action.setChecked(bool(visible))
        return action

    # ================================================================== project

    def status(self, message: str) -> None:
        if self.statusBar() is not None:
            self.statusBar().showMessage("Status | %s" % message)

    def _scene_project(self) -> Optional[str]:
        from tik_bridge.session import find_project_root

        try:
            return find_project_root(self.handler.get_scene_file())
        except Exception:
            return None

    def _show_no_project(self) -> None:
        self.project_path.setText("")
        self.project_path.setPlaceholderText(
            "No project set. Press SET, or File > Create New Project."
        )
        self.user_name.setText(_user_name())
        for tree in (self.subproject_tree, self.task_tree, self.work_tree):
            tree.clear()
        self.category_tabs.blockSignals(True)
        while self.category_tabs.count():
            self.category_tabs.removeTab(0)
        self.category_tabs.blockSignals(False)
        self._clear_versions()
        self.status("Set a project to start")

    def set_project(self, root: str, quiet: bool = False) -> bool:
        """Open ``root`` and fill the columns. Returns False (and says why) when it cannot."""
        check = check_project_folder(root)
        if not check.ok:
            if not quiet:
                tell(self, "Cannot set project", check.message, critical=True)
            return False
        try:
            session = self._session_factory(check.root, self.handler)
        except Exception as exc:  # EngineUnavailable on an old DCC Python, a broken .tik...
            tell(self, "Cannot set project", str(exc), critical=True)
            return False
        self._save_state()
        if self.session is not None:
            self.session.close()
        self.session = session
        self.browser = ProjectBrowser(session.engine)
        self.settings.set_project(check.root)
        self.project_path.setText(check.root)
        self.user_name.setText(str(session.engine.principal.id))
        self.refresh()
        self.status("%s set successfully." % self.browser.project_name())
        return True

    def refresh(self) -> None:
        """Reread the project and redraw every column, keeping the selection."""
        if self.browser is None:
            return
        state = self._current_state() if self.subproject_tree.topLevelItemCount() else None
        self.browser.refresh()
        self._fill_subprojects()
        self._restore(state or self._resume_state())

    def _resume_state(self) -> Dict[str, Any]:
        """The open scene's place, else the last selection in this project."""
        ctx = None
        try:
            ctx = self.session.context() if self.session is not None else None
        except Exception:
            ctx = None
        if ctx is not None:
            where = self.browser.locate(ctx.work_version_id)
            where["mode"] = "work"
            return where
        return self.settings.resume(str(self.session.engine.project_root))

    # ================================================================ columns

    def _fill_subprojects(self) -> None:
        tree = self.browser.subproject_tree(include_deleted=self.purgatory)
        self.subproject_tree.blockSignals(True)
        self.subproject_tree.clear()
        if tree is None:
            self.subproject_tree.blockSignals(False)
            self.status("This folder has a .tik folder but no project in it")
            return
        expanded = set(self.settings.get("expanded_subprojects") or [])

        def add(node, parent_item):
            item = qt.QtWidgets.QTreeWidgetItem(parent_item, [node.name])
            item.setData(0, _ID_ROLE, node.id)
            name = (
                "global"
                if node.kind == "project"
                else _TYPE_ICONS.get(node.subproject_type, "global")
            )
            item.setIcon(0, icon(name))
            item.setToolTip(0, node.subproject_type or "project")
            if node.deleted:
                item.setForeground(0, qt.QtGui.QBrush(qt.QtGui.QColor(255, 0, 0)))
            for child in node.children:
                add(child, item)
            item.setExpanded(node.kind == "project" or node.id in expanded)
            return item

        root_item = add(tree, self.subproject_tree)
        root_item.setText(0, "")
        root_item.setToolTip(0, "%s (project root)" % tree.name)
        self.subproject_tree.blockSignals(False)

    def _on_subproject_selected(self) -> None:
        self.task_tree.blockSignals(True)
        self.task_tree.clear()
        subproject_id = _selected_id(self.subproject_tree)
        if subproject_id and self.browser is not None:
            recursive = self.recursive_cb.isChecked()
            for task in self.browser.tasks(
                subproject_id, recursive=recursive, include_deleted=self.purgatory
            ):
                item = qt.QtWidgets.QTreeWidgetItem(self.task_tree, [task.name])
                item.setData(0, _ID_ROLE, task.id)
                font = qt.QtGui.QFont("Arial", 12)
                font.setBold(True)
                item.setFont(0, font)
                if task.path and recursive:
                    item.setToolTip(0, task.path)
                if task.deleted:
                    item.setForeground(0, qt.QtGui.QBrush(qt.QtGui.QColor(255, 0, 0)))
        self.task_tree.blockSignals(False)
        if not self._restoring:
            _select_first(self.task_tree)
        self._on_task_selected()

    def _on_task_selected(self) -> None:
        tabs = self.category_tabs
        previous = tabs.tabText(tabs.currentIndex()) if tabs.count() else ""
        tabs.blockSignals(True)
        while tabs.count():
            tabs.removeTab(0)
        task_id = _selected_id(self.task_tree)
        if task_id and self.browser is not None:
            for category in self.browser.categories(task_id, include_deleted=self.purgatory):
                index = tabs.addTab(category.name)
                tabs.setTabData(index, category.id)
        for i in range(tabs.count()):
            if tabs.tabText(i) == previous:
                tabs.setCurrentIndex(i)
        tabs.blockSignals(False)
        self._on_category_changed()

    def _category_id(self) -> Optional[str]:
        tabs = self.category_tabs
        if not tabs.count() or tabs.currentIndex() < 0:
            return None
        return tabs.tabData(tabs.currentIndex())

    def _publish_mode(self) -> bool:
        return self.publish_radio.isChecked()

    def _on_category_changed(self) -> None:
        self.work_tree.blockSignals(True)
        selected = _selected_id(self.work_tree)
        self.work_tree.clear()
        category_id = self._category_id()
        dcc = (self.handler.name or "").lower()
        if category_id and self.browser is not None:
            for work in self.browser.works(category_id, include_deleted=self.purgatory):
                if self._publish_mode() and not work.publish_version_count:
                    continue
                item = qt.QtWidgets.QTreeWidgetItem(self.work_tree, [work.name])
                item.setData(0, _ID_ROLE, work.id)
                item.setIcon(0, icon(work.dcc.lower() or "standalone"))
                font = qt.QtGui.QFont("Open Sans", 10)
                color = (
                    (255, 0, 0) if work.deleted else _STATE_COLORS.get(work.state, (255, 255, 0))
                )
                font.setStrikeOut(work.state == "omitted")
                if work.dcc.lower() != dcc:
                    font.setItalic(True)
                    color = tuple(int(c * 0.5) for c in color)
                item.setFont(0, font)
                item.setForeground(0, qt.QtGui.QBrush(qt.QtGui.QColor(*color)))
                count = work.publish_version_count if self._publish_mode() else work.version_count
                item.setToolTip(
                    0,
                    "%s\n%s, created by %s %s\n%d %s"
                    % (
                        work.name,
                        work.dcc,
                        work.creator,
                        work.created,
                        count,
                        "publish versions" if self._publish_mode() else "work versions",
                    ),
                )
                if work.id == selected:
                    item.setSelected(True)
                    self.work_tree.setCurrentItem(item)
        self.work_tree.blockSignals(False)
        self._on_work_selected()

    def _on_work_selected(self) -> None:
        self._fill_versions(_selected_id(self.work_tree))
        self._save_state()

    # ================================================================ versions

    def _clear_versions(self) -> None:
        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        self.version_combo.blockSignals(False)
        self._versions: List[Any] = []
        self.element_combo.clear()
        self.ingest_combo.clear()
        self.notes_view.setPlainText("")
        self.owner_lbl.setText("Owner: ")
        self.date_lbl.setText("---")
        self.thumbnail.setPixmap(qt.QtGui.QPixmap())
        self.thumbnail.setText("")
        self.live_btn.hide()
        self._update_version_buttons()

    def _fill_versions(self, work_id: Optional[str], select: Optional[str] = None) -> None:
        self._clear_versions()
        if not work_id or self.browser is None:
            return
        if self._publish_mode():
            versions = self.browser.publish_versions(work_id, include_deleted=self.purgatory)
        else:
            versions = self.browser.work_versions(work_id, include_deleted=self.purgatory)
        self._versions = versions
        self.version_combo.blockSignals(True)
        for version in versions:
            self.version_combo.addItem(version.label, version.id)
        target = len(versions) - 1
        if self._publish_mode():
            live = [i for i, v in enumerate(versions) if v.is_live]
            target = live[0] if live else target
        for i, version in enumerate(versions):
            if version.id == select:
                target = i
        self.version_combo.setCurrentIndex(target)
        self.version_combo.blockSignals(False)
        self._on_version_changed()

    def current_version(self):
        index = self.version_combo.currentIndex()
        versions = getattr(self, "_versions", [])
        return versions[index] if 0 <= index < len(versions) else None

    def _on_version_changed(self) -> None:
        version = self.current_version()
        self.element_combo.blockSignals(True)
        self.element_combo.clear()
        self.ingest_combo.clear()
        if version is None:
            self.element_combo.blockSignals(False)
            self._update_version_buttons()
            return
        self.owner_lbl.setText("Owner: %s" % version.author)
        self.date_lbl.setText(version.created)
        self.notes_view.setPlainText(version.notes)
        publish = self._publish_mode()
        if publish:
            for element in version.elements:
                self.element_combo.addItem(element.role, element.abs_path)
                if element.entry:
                    self.element_combo.setCurrentIndex(self.element_combo.count() - 1)
            self.live_btn.setVisible(True)
            self.live_btn.setEnabled(not version.is_live)
        else:
            self.element_combo.addItem("Source Scene", version.abs_path)
        self.element_combo.blockSignals(False)
        self.ingest_combo.addItem("%s Scene" % _dcc_title(self.handler))
        image = qt.QtGui.QPixmap(version.thumbnail) if version.thumbnail else None
        if image is not None and not image.isNull():
            self.thumbnail.setPixmap(
                image.scaled(
                    self.thumbnail.width() or 280,
                    self.thumbnail.height() or 160,
                    qt.qt_enum("AspectRatioMode", "KeepAspectRatio"),
                    qt.qt_enum("TransformationMode", "SmoothTransformation"),
                )
            )
        else:
            self.thumbnail.setPixmap(
                pixmap("empty_thumbnail").scaled(
                    64,
                    64,
                    qt.qt_enum("AspectRatioMode", "KeepAspectRatio"),
                    qt.qt_enum("TransformationMode", "SmoothTransformation"),
                )
            )
        self._update_version_buttons()

    def _element_path(self) -> str:
        return self.element_combo.currentData() or ""

    def _update_version_buttons(self) -> None:
        path = self._element_path()
        exists = bool(path) and os.path.isfile(path)
        ext = os.path.splitext(path)[1].lower()
        same_dcc = ext in [f.lower() for f in getattr(self.handler, "formats", [])]
        self.load_btn.setEnabled(exists and same_dcc)
        self.import_btn.setEnabled(exists and same_dcc and hasattr(self.handler, "import_scene"))
        self.reference_btn.setEnabled(
            exists and same_dcc and hasattr(self.handler, "reference_scene")
        )
        self.info_btn.setEnabled(self.current_version() is not None)
        self.element_view_btn.setEnabled(exists)

    # ================================================================ state

    def _current_state(self) -> Dict[str, Any]:
        version = self.current_version()
        return {
            "subproject_id": _selected_id(self.subproject_tree),
            "task_id": _selected_id(self.task_tree),
            "category_id": self._category_id(),
            "work_id": _selected_id(self.work_tree),
            "version_id": version.id if version is not None else None,
            "mode": "publish" if self._publish_mode() else "work",
        }

    def _restore(self, state: Dict[str, Any]) -> None:
        """Select ``state``'s subproject, task, category, work and version, falling back to
        the first row of each column like TM4."""
        self._restoring = True
        try:
            self.publish_radio.blockSignals(True)
            self.work_radio.blockSignals(True)
            (self.publish_radio if state.get("mode") == "publish" else self.work_radio).setChecked(
                True
            )
            self.publish_radio.blockSignals(False)
            self.work_radio.blockSignals(False)
            if not _select_id(self.subproject_tree, state.get("subproject_id")):
                _select_first(self.subproject_tree)
            if not _select_id(self.task_tree, state.get("task_id")):
                _select_first(self.task_tree)
            tabs = self.category_tabs
            for i in range(tabs.count()):
                if tabs.tabData(i) == state.get("category_id"):
                    tabs.setCurrentIndex(i)
            self._on_category_changed()
            if _select_id(self.work_tree, state.get("work_id")):
                self._fill_versions(state.get("work_id"), select=state.get("version_id"))
        finally:
            self._restoring = False

    def _save_state(self) -> None:
        if self.session is None or self._restoring:
            return
        self.settings.set_resume(str(self.session.engine.project_root), self._current_state())

    def select(self, record_id: str) -> None:
        """Show ``record_id`` (a work version, work, task...) in the columns."""
        if self.browser is None:
            return
        where = self.browser.locate(record_id)
        record = self.browser.index.find(record_id)
        where["mode"] = (
            "publish" if record is not None and record.kind == "publish_version" else "work"
        )
        self._restore(where)

    def closeEvent(self, event):  # noqa: N802 - Qt override
        self._save_state()
        self.settings.set("split_sizes", self.splitter.sizes())
        self.settings.set(
            "ui_elements",
            {
                "Show Project Bar": self.project_visibility.isChecked(),
                "Show User Bar": self.user_visibility.isChecked(),
                "Show Buttons": self.buttons_visibility.isChecked(),
            },
        )
        self.settings.set("expanded_subprojects", _expanded_ids(self.subproject_tree))
        self.settings.save()
        if self.session is not None:
            self.session.close()
        super().closeEvent(event)

    # ================================================================ actions

    def _need_project(self) -> bool:
        if self.session is None:
            tell(
                self, "No project", "Set a project first: press SET, or File > Create New Project."
            )
            return False
        return True

    def on_set_project(self) -> None:
        current = self.project_path.text() or self.settings.last_project
        dialog = dialogs.SetProjectDialog(self.settings, current, self)
        if qt.exec_(dialog) and dialog.project_root:
            self.set_project(dialog.project_root)
        else:
            self.status("Canceled setting project.")

    def on_recent_project(self) -> None:
        menu = qt.QtWidgets.QMenu(self)
        for path in self.settings.recent_projects():
            action = menu.addAction(path)
            action.triggered.connect(lambda _checked=False, p=path: self.set_project(p))
        if menu.isEmpty():
            menu.addAction("No recent projects").setEnabled(False)
        qt.exec_(menu, qt.QtGui.QCursor.pos())

    def on_create_project(self) -> None:
        folder = os.path.dirname(self.project_path.text()) if self.project_path.text() else ""
        dialog = dialogs.NewProjectDialog(project_templates(), folder, self)
        if not qt.exec_(dialog):
            return
        parent, name, template = dialog.values()
        try:
            root = create_new_project(parent, name, template)
        except Exception as exc:
            tell(self, "Cannot create the project", str(exc), critical=True)
            return
        self.set_project(root)

    def _scene_formats(self) -> List[str]:
        return list(getattr(self.handler, "formats", []) or [])

    def on_new_work(self) -> None:
        if not self._need_project():
            return
        dialog = dialogs.NewWorkDialog(
            self.browser,
            self._scene_formats() or [".ma"],
            self.handler.name,
            _selected_id(self.subproject_tree),
            _selected_id(self.task_tree),
            self._category_id(),
            self,
        )
        if not qt.exec_(dialog):
            return
        category_id, label, file_format, notes = dialog.choice()
        result = self.session.new_work(category_id, label, notes, file_format=file_format)
        self._after(result, "Save New Work")

    def on_increment_version(self) -> None:
        if not self._need_project():
            return
        ctx = self.session.context()
        if ctx is None:
            if not self.handler.get_scene_file():
                tell(
                    self,
                    "Scene file cannot be found.",
                    "Scene file cannot be found. Please either save your scene by creating a "
                    "new work or ingest it into an existing one.",
                    critical=True,
                )
            else:
                tell(
                    self,
                    "Work object cannot be found.",
                    "Work cannot be found. Versions can only be saved on works.\nIf there is "
                    "no work associated with the current scene, either create a work or use "
                    "Ingest Version to save it into an existing one.",
                    critical=True,
                )
            return
        if not self._confirm_metadata(ctx.work_id):
            return
        dialog = dialogs.NewVersionDialog(
            self.browser, ctx.work_id, self._scene_formats(), ctx.file_format, parent=self
        )
        if not qt.exec_(dialog):
            return
        file_format, notes = dialog.choice()
        self._after(
            self.session.increment_version(notes, file_format=file_format), "Increment Version"
        )

    def on_ingest_version(self) -> None:
        if not self._need_project():
            return
        work_id = _selected_id(self.work_tree)
        if not work_id or self._publish_mode():
            tell(
                self,
                "No work selected.",
                "Please select a work to ingest a version into.",
                critical=True,
            )
            return
        if not self._confirm_metadata(work_id):
            return
        dialog = dialogs.NewVersionDialog(
            self.browser, work_id, self._scene_formats(), ingest=True, parent=self
        )
        if not qt.exec_(dialog):
            return
        file_format, notes = dialog.choice()
        self._after(self.session.ingest_version(work_id, notes, file_format), "Ingest Version")

    def _confirm_metadata(self, record_id: str) -> bool:
        for line in self.session.metadata_mismatches(record_id):
            answer = ask(
                self,
                "Metadata Mismatch",
                "%s\n\nDo you want to continue?" % line,
                ("Continue", "Cancel"),
            )
            if answer != "Continue":
                return False
        return True

    def on_publish_scene(self) -> None:
        if not self._need_project():
            return
        ctx = self.session.context()
        if ctx is None:
            tell(
                self,
                "Scene is not a work version",
                "Save this scene as a work (Save New Work) or a new version of one before "
                "publishing.",
                critical=True,
            )
            return
        details = ["/".join(list(ctx.path) + [ctx.category])]
        if self.handler.is_modified():
            details.append("The scene has unsaved changes: they are saved first.")
        dialog = dialogs.PublishSceneDialog(
            "%s  v%03d" % (ctx.work_name, ctx.number), details, self.session.publish, self
        )
        qt.exec_(dialog)
        if dialog.result is not None and dialog.result.ok:
            self.refresh()
            record = dialog.result.publish_version
            if record is not None:
                self.select(record.id)
            self.status(dialog.result.message)

    def _after(self, result, title: str) -> None:
        """Show an action's outcome and select what it saved."""
        if not result.ok:
            tell(self, title, result.message, critical=True, details=result.details)
            self.status(result.message)
            return
        self.refresh()
        if result.work_version is not None:
            self.select(result.work_version.id)
        if result.details:
            tell(self, title, result.message, details=result.details)
        self.status(result.message)

    def _confirm_discard(self) -> bool:
        try:
            modified = self.handler.is_modified()
        except Exception:
            modified = False
        if not modified:
            return True
        answer = ask(
            self,
            "Unsaved changes",
            "The current scene has unsaved changes. Discard them and continue?",
            ("Discard and Continue", "Cancel"),
        )
        return answer != "Cancel"

    def on_load(self) -> None:
        version = self.current_version()
        if version is None or not self.load_btn.isEnabled():
            return
        if not self._confirm_discard():
            return
        if self._publish_mode():
            try:
                self.handler.open(self._element_path(), force=True)
            except Exception as exc:
                tell(self, "Load", str(exc), critical=True)
                return
            self.status("Loaded publish version v%03d." % version.number)
            return
        result = self.session.open_work_version(version.id, force=True)
        if not result.ok:
            tell(self, "Load", result.message, critical=True)
        self.status(result.message)

    def _ingest(self, mode: str) -> None:
        version = self.current_version()
        path = self._element_path()
        if version is None or not path:
            return
        try:
            if self._publish_mode() and hasattr(self.handler, "ingest"):
                self.handler.ingest(path, version.id, version.number, mode=mode)
            elif mode == "reference":
                self.handler.reference_scene(path)
            else:
                self.handler.import_scene(path)
        except Exception as exc:
            tell(self, mode.title(), str(exc), critical=True)
            return
        verb = "Referenced" if mode == "reference" else "Imported"
        self.status("%s %s %s." % (verb, os.path.basename(path), version.label))

    def on_import(self) -> None:
        if self.import_btn.isEnabled():
            self._ingest("import")

    def on_reference(self) -> None:
        if self.reference_btn.isEnabled():
            self._ingest("reference")

    def on_set_live(self) -> None:
        version = self.current_version()
        if version is None or not self._publish_mode():
            return
        try:
            self.session.engine.set_live_publish_version(version.id)
        except Exception as exc:
            tell(self, "Set Live", str(exc), critical=True)
            return
        self._fill_versions(_selected_id(self.work_tree), select=version.id)
        self.status("v%03d is live." % version.number)

    def on_version_info(self) -> None:
        version = self.current_version()
        if version is None:
            return
        lines = ["%s: %s" % (k, v) for k, v in _version_fields(version)]
        tell(self, "Version Details", "\n".join(lines))

    def on_show_element(self) -> None:
        path = self._element_path()
        if path:
            _open_folder(os.path.dirname(path))

    def on_open_hub(self) -> None:
        """The hub on this project, or on its own project picker when none is set."""
        if self.session is not None:
            result = self.session.open_hub()
        else:
            from tik_bridge.session import launch_hub

            result = launch_hub(hub_finder=self._hub_finder)
        if not result.ok:
            tell(self, "Open Hub", result.message, critical=True)
        self.status(result.message)

    def _online_docs(self) -> None:
        qt.QtGui.QDesktopServices.openUrl(
            qt.QtCore.QUrl("https://github.com/masqu3rad3/tik-manager5")
        )

    def _set_purgatory(self, on: bool) -> None:
        self.purgatory = bool(on)
        self.refresh()

    # ================================================================ menus

    def _menu(self, tree, pos):
        menu = qt.QtWidgets.QMenu(self)
        return menu, tree.viewport().mapToGlobal(pos)

    def _subproject_menu(self, pos) -> None:
        if self.browser is None:
            return
        menu, at = self._menu(self.subproject_tree, pos)
        node_id = _selected_id(self.subproject_tree)
        if node_id:
            record = self.browser.index.find(node_id)
            menu.addAction("New Sub-Project").triggered.connect(self.on_new_subproject)
            if record is not None and record.kind == "subproject":
                menu.addAction("Edit Sub-Project").triggered.connect(self.on_edit_subproject)
                menu.addAction("Delete Sub-Project").triggered.connect(
                    lambda: self._delete(node_id, "Sub-Project")
                )
            menu.addSeparator()
            menu.addAction("New Task").triggered.connect(self.on_new_task)
        menu.addSeparator()
        menu.addAction("Refresh").triggered.connect(self.refresh)
        qt.exec_(menu, at)

    def _task_menu(self, pos) -> None:
        if self.browser is None:
            return
        menu, at = self._menu(self.task_tree, pos)
        menu.addAction("New Task").triggered.connect(self.on_new_task)
        task_id = _selected_id(self.task_tree)
        if task_id:
            menu.addAction("Edit Task").triggered.connect(self.on_edit_task)
            menu.addAction("Delete Task").triggered.connect(lambda: self._delete(task_id, "Task"))
        menu.addSeparator()
        menu.addAction("Refresh").triggered.connect(self._on_subproject_selected)
        qt.exec_(menu, at)

    def _work_menu(self, pos) -> None:
        if self.browser is None:
            return
        menu, at = self._menu(self.work_tree, pos)
        menu.addAction("Save New Work").triggered.connect(self.on_new_work)
        work_id = _selected_id(self.work_tree)
        if work_id:
            menu.addAction("Ingest Here").triggered.connect(self.on_ingest_version)
            menu.addSeparator()
            for text, slot, button in (
                ("Load", self.on_load, self.load_btn),
                ("Import To the Scene", self.on_import, self.import_btn),
                ("Reference To the Scene", self.on_reference, self.reference_btn),
            ):
                action = menu.addAction(text)
                action.setEnabled(button.isEnabled())
                action.triggered.connect(slot)
            menu.addSeparator()
            if self.browser.index.is_deleted(work_id):
                menu.addAction("Resurrect").triggered.connect(lambda: self._restore_work(work_id))
            else:
                menu.addAction("Delete").triggered.connect(lambda: self._delete(work_id, "Work"))
            menu.addSeparator()
            menu.addAction("Open Scene Folder").triggered.connect(self.on_show_element)
            menu.addAction("Copy Scene Path").triggered.connect(
                lambda: qt.QtWidgets.QApplication.clipboard().setText(self._element_path())
            )
        qt.exec_(menu, at)

    def _version_menu(self, pos) -> None:
        version = self.current_version()
        if version is None:
            return
        menu = qt.QtWidgets.QMenu(self)
        menu.addAction("Edit Notes").triggered.connect(self.on_edit_notes)
        menu.addAction("Open Scene Folder").triggered.connect(self.on_show_element)
        qt.exec_(menu, self.version_combo.mapToGlobal(pos))

    def _notes_menu(self, pos) -> None:
        if self.current_version() is None:
            return
        menu = qt.QtWidgets.QMenu(self)
        menu.addAction("Edit Notes").triggered.connect(self.on_edit_notes)
        qt.exec_(menu, self.notes_view.mapToGlobal(pos))

    # ================================================================ structure

    def _node_path(self, record_id: Optional[str]) -> str:
        if not record_id or self.browser is None:
            return self.browser.project_name() if self.browser else ""
        index = self.browser.index
        names = [
            index.label(r.id) for r in reversed(index.ancestors(record_id)) if r.kind != "project"
        ]
        record = index.find(record_id)
        if record is not None and record.kind != "project":
            names.append(index.label(record_id))
        return "/".join([self.browser.project_name()] + names)

    def _structure(self, call, what: str):
        try:
            return call()
        except Exception as exc:
            tell(self, what, str(exc), critical=True)
            return None

    def on_new_subproject(self) -> None:
        parent_id = _selected_id(self.subproject_tree)
        if not parent_id:
            return
        dialog = dialogs.SubprojectDialog(
            "New Sub-Project", self._node_path(parent_id), parent=self
        )
        if not qt.exec_(dialog):
            return
        name, kind = dialog.values()
        record = self._structure(
            lambda: self.session.engine.create_subproject(parent_id, name, kind), "New Sub-Project"
        )
        if record is not None:
            self.refresh()
            _select_id(self.subproject_tree, record.id)

    def on_edit_subproject(self) -> None:
        node_id = _selected_id(self.subproject_tree)
        if not node_id:
            return
        index = self.browser.index
        record = index.get(node_id)
        current_type = str(
            index.value(node_id, "subproject_type", record.body.get("subproject_type")) or ""
        )
        dialog = dialogs.SubprojectDialog(
            "Edit Sub-Project",
            self._node_path(record.parent_id),
            index.label(node_id),
            current_type,
            self,
        )
        if not qt.exec_(dialog):
            return
        name, kind = dialog.values()
        engine = self.session.engine
        if name != index.label(node_id):
            self._structure(lambda: engine.rename(node_id, name), "Edit Sub-Project")
        if kind and kind != current_type:
            self._structure(lambda: engine.set_subproject_type(node_id, kind), "Edit Sub-Project")
        self.refresh()

    def on_new_task(self) -> None:
        parent_id = _selected_id(self.subproject_tree)
        if not parent_id:
            return
        index = self.browser.index
        kind = str(index.value(parent_id, "subproject_type", "") or "")
        dialog = dialogs.TaskDialog("New Task", self._node_path(parent_id), kind, parent=self)
        if not qt.exec_(dialog):
            return
        name, categories = dialog.values()
        record = self._structure(
            lambda: self.session.engine.create_task(parent_id, name, categories), "New Task"
        )
        if record is not None:
            self._on_subproject_selected()
            _select_id(self.task_tree, record.id)

    def on_edit_task(self) -> None:
        task_id = _selected_id(self.task_tree)
        if not task_id:
            return
        index = self.browser.index
        existing = [c.name for c in self.browser.categories(task_id)]
        record = index.get(task_id)
        dialog = dialogs.TaskDialog(
            "Edit Task",
            self._node_path(record.parent_id),
            name=index.label(task_id),
            existing=existing,
            parent=self,
        )
        if not qt.exec_(dialog):
            return
        name, added = dialog.values()
        engine = self.session.engine
        if name != index.label(task_id):
            self._structure(lambda: engine.rename(task_id, name), "Edit Task")
        for category in added:
            self._structure(lambda c=category: engine.create_category(task_id, c), "Edit Task")
        self.refresh()

    def _delete(self, record_id: str, what: str) -> None:
        name = self.browser.index.label(record_id)
        answer = ask(
            self,
            "Delete %s" % what,
            "Delete %s %r?\n\nNothing is removed from disk: Purgatory > Show Deleted Items shows "
            "it again, and it can be resurrected." % (what.lower(), name),
            ("Delete", "Cancel"),
        )
        if answer != "Delete":
            return
        engine = self.session.engine
        call = engine.delete_work if what == "Work" else engine.delete
        if self._structure(lambda: call(record_id), "Delete %s" % what) is not None:
            self.refresh()
            self.status("Deleted %s %s." % (what.lower(), name))

    def _restore_work(self, work_id: str) -> None:
        if (
            self._structure(lambda: self.session.engine.restore_work(work_id), "Resurrect")
            is not None
        ):
            self.refresh()

    def on_edit_notes(self) -> None:
        version = self.current_version()
        if version is None:
            return
        dialog = dialogs.NotesDialog("Edit Notes of %s" % version.label, version.notes, self)
        if not qt.exec_(dialog):
            return
        if self._structure(
            lambda: self.session.engine.add_note(version.id, dialog.text()), "Edit Notes"
        ):
            self._fill_versions(_selected_id(self.work_tree), select=version.id)


# ---------------------------------------------------------------------------- helpers


def _dcc_title(handler) -> str:
    name = str(getattr(handler, "name", "") or "standalone")
    return name.title() if name != "standalone" else "Standalone"


def _user_name() -> str:
    import getpass

    return os.environ.get("TIK_USER") or getpass.getuser()


def _selected_id(tree) -> Optional[str]:
    items = tree.selectedItems()
    return items[0].data(0, _ID_ROLE) if items else None


def _iter_items(tree):
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop(0)
        yield item
        stack.extend(item.child(i) for i in range(item.childCount()))


def _select_id(tree, record_id: Optional[str]) -> bool:
    if not record_id:
        return False
    for item in _iter_items(tree):
        if item.data(0, _ID_ROLE) == record_id:
            parent = item.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
            tree.setCurrentItem(item)
            item.setSelected(True)
            return True
    return False


def _select_first(tree) -> None:
    if tree.topLevelItemCount():
        item = tree.topLevelItem(0)
        tree.setCurrentItem(item)
        item.setSelected(True)


def _expanded_ids(tree) -> List[str]:
    return [i.data(0, _ID_ROLE) for i in _iter_items(tree) if i.isExpanded()]


def _filter_tree(tree, text: str) -> None:
    needle = text.lower().strip()
    for item in _iter_items(tree):
        if not needle:
            item.setHidden(False)
            continue
        match = needle in item.text(0).lower() or needle in (item.toolTip(0) or "").lower()
        item.setHidden(not match and item.childCount() == 0)


def _version_fields(version):
    fields = [("Version", version.label), ("Owner", version.author), ("Created", version.created)]
    if hasattr(version, "abs_path"):
        fields += [("Absolute Path", version.abs_path), ("File Format", version.file_format)]
        fields.append(("Published", "yes" if version.published else "no"))
    else:
        fields += [("DCC", version.dcc), ("Live", "yes" if version.is_live else "no")]
        fields += [("Element %s" % e.role, e.abs_path) for e in version.elements]
    fields.append(("Id", version.id))
    return fields


def _open_folder(path: str) -> None:
    if not os.path.isdir(path):
        return
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606 - opens Explorer
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
