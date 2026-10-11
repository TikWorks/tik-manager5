"""The main window's dialogs, laid out as Tik Manager 4's.

- ``SetProjectDialog``: "Look in" folder, the folder tree, Bookmarks (+/-), Recent.
- ``NewProjectDialog``: TM4's Create New Project (name, folder, structure template).
- ``NewWorkDialog``: TM4's "Create New Work File" (sub-project, task, category, label,
  file format, notes; the resolved path and name on top).
- ``NewVersionDialog``: TM4's New Version / Ingest Version (path, name, notes, format).
- ``PublishSceneDialog``: what is published, notes, then each step's outcome.
- ``SubprojectDialog`` and ``TaskDialog``: new and edit, with TM4's category choices.
- ``NotesDialog``: edit a version's notes.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
from typing import Callable, List, Optional, Sequence, Tuple

from tik_bridge import qt
from tik_bridge.ui.widgets import (
    ORANGE,
    HeaderLabel,
    ResolvedText,
    TikButton,
    enum,
    tell,
)
from tik_bridge.user import UserSettings, check_project_folder

__all__ = [
    "SUBPROJECT_TYPES",
    "TM4_CATEGORIES",
    "SetProjectDialog",
    "NewProjectDialog",
    "NewWorkDialog",
    "NewVersionDialog",
    "PublishSceneDialog",
    "SubprojectDialog",
    "TaskDialog",
    "NotesDialog",
]

#: The subproject types New Sub-Project offers, TM4's first.
SUBPROJECT_TYPES = ("asset", "shot", "sequence", "episode", "season", "show", "global")

#: TM4's default categories and which subproject type picks them (``""``: any).
TM4_CATEGORIES = (
    ("Model", "asset"),
    ("Assembly", "asset"),
    ("LookDev", "asset"),
    ("Rig", "asset"),
    ("Animation", "shot"),
    ("Layout", "shot"),
    ("Lighting", "shot"),
    ("Fx", "shot"),
    ("Comp", "shot"),
    ("Temp", ""),
)

_Dialog = qt.QtWidgets.QDialog if qt.available() else object


def _button_box(parent, accept: str, reject: str = "Cancel"):
    widgets = qt.QtWidgets
    box = widgets.QDialogButtonBox(parent)
    ok = box.addButton(accept, enum(widgets.QDialogButtonBox, "ButtonRole", "AcceptRole"))
    box.addButton(reject, enum(widgets.QDialogButtonBox, "ButtonRole", "RejectRole"))
    box.accepted.connect(parent.accept)
    box.rejected.connect(parent.reject)
    return box, ok


def _form(parent):
    form = qt.QtWidgets.QFormLayout()
    form.setLabelAlignment(qt.qt_enum("AlignmentFlag", "AlignRight"))
    return form


# --------------------------------------------------------------------------- projects


class SetProjectDialog(_Dialog):  # type: ignore[misc, valid-type]
    """TM4's Set Project. ``project_root`` holds the chosen project after ``accept``."""

    def __init__(self, settings: UserSettings, current: Optional[str] = None, parent=None):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self.settings = settings
        self.project_root: Optional[str] = None
        self._active: Optional[str] = None
        self.setWindowTitle("Set Project")
        self.setModal(True)
        self.setMinimumSize(982, 450)

        layout = widgets.QVBoxLayout(self)
        header = widgets.QHBoxLayout()
        header.addWidget(widgets.QLabel("Look in:", self))
        start = os.path.dirname(current) if current else os.path.expanduser("~")
        self.look_in = widgets.QLineEdit(start, self)
        header.addWidget(self.look_in)
        browse = TikButton("...", self)
        browse.setMaximumWidth(30)
        browse.setToolTip("Browse for the folder that holds your projects")
        header.addWidget(browse)
        recent = TikButton("Recent", self)
        recent.setToolTip("Recent projects")
        header.addWidget(recent)
        layout.addLayout(header)

        splitter = widgets.QSplitter(self)
        left = widgets.QWidget(splitter)
        left_layout = widgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.model = (
            widgets.QFileSystemModel(self)
            if hasattr(widgets, "QFileSystemModel")
            else (qt.QtGui.QFileSystemModel(self))
        )
        self.model.setFilter(
            enum(qt.QtCore.QDir, "Filter", "Dirs")
            | enum(qt.QtCore.QDir, "Filter", "NoDotAndDotDot")
        )
        self.model.setRootPath(start)
        self.tree = widgets.QTreeView(left)
        self.tree.setModel(self.model)
        self.tree.setRootIndex(self.model.index(start))
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, qt.qt_enum("SortOrder", "AscendingOrder"))
        for column in (1, 2, 3):
            self.tree.setColumnHidden(column, column != 3)
        self.tree.setColumnWidth(0, 400)
        left_layout.addWidget(self.tree)
        self.filter = widgets.QLineEdit(left)
        self.filter.setPlaceholderText("Filter")
        left_layout.addWidget(self.filter)

        right = widgets.QWidget(splitter)
        right_layout = widgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(widgets.QLabel("Bookmarks", right))
        self.bookmarks = widgets.QListWidget(right)
        right_layout.addWidget(self.bookmarks)
        marks = widgets.QHBoxLayout()
        self.add_bookmark_btn = TikButton("+", right)
        self.remove_bookmark_btn = TikButton("-", right)
        marks.addWidget(self.add_bookmark_btn)
        marks.addWidget(self.remove_bookmark_btn)
        right_layout.addLayout(marks)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([640, 320])
        layout.addWidget(splitter)

        box, self.set_btn = _button_box(self, "Set")
        box.accepted.disconnect()
        box.accepted.connect(self.set_and_close)
        layout.addWidget(box)

        browse.clicked.connect(self._browse)
        recent.clicked.connect(self.recents_menu)
        self.look_in.editingFinished.connect(lambda: self.set_root(self.look_in.text()))
        self.filter.textChanged.connect(self._filter)
        self.tree.selectionModel().selectionChanged.connect(self._folder_selected)
        self.tree.doubleClicked.connect(lambda _index: self.set_and_close())
        self.bookmarks.currentRowChanged.connect(self._bookmark_selected)
        self.bookmarks.itemDoubleClicked.connect(lambda _item: self.set_and_close())
        self.add_bookmark_btn.clicked.connect(self._add_bookmark)
        self.remove_bookmark_btn.clicked.connect(self._remove_bookmark)
        self._fill_bookmarks()

    def set_root(self, folder: str) -> None:
        if not os.path.isdir(folder):
            return
        self.look_in.setText(folder)
        self.model.setRootPath(folder)
        self.tree.setRootIndex(self.model.index(folder))

    def _browse(self) -> None:
        folder = qt.QtWidgets.QFileDialog.getExistingDirectory(self, "Look in", self.look_in.text())
        if folder:
            self.set_root(folder)

    def _filter(self, text: str) -> None:
        self.model.setNameFilterDisables(False)
        self.model.setNameFilters(["*%s*" % text] if text else ["*"])

    def _folder_selected(self, *_args) -> None:
        index = self.tree.currentIndex()
        if index.isValid():
            self._active = os.path.normpath(self.model.filePath(index))
            self.bookmarks.blockSignals(True)
            self.bookmarks.clearSelection()
            self.bookmarks.blockSignals(False)

    def _bookmark_selected(self, row: int) -> None:
        marks = self.settings.bookmarks()
        if 0 <= row < len(marks):
            self._active = marks[row]
            self.tree.clearSelection()

    def _fill_bookmarks(self) -> None:
        self.bookmarks.clear()
        for mark in self.settings.bookmarks():
            self.bookmarks.addItem(os.path.basename(mark) or mark)
            item = self.bookmarks.item(self.bookmarks.count() - 1)
            item.setToolTip(mark)

    def _add_bookmark(self) -> None:
        index = self.tree.currentIndex()
        if index.isValid():
            self.settings.add_bookmark(self.model.filePath(index))
            self._fill_bookmarks()

    def _remove_bookmark(self) -> None:
        row = self.bookmarks.currentRow()
        marks = self.settings.bookmarks()
        if 0 <= row < len(marks):
            self.settings.remove_bookmark(marks[row])
            self._fill_bookmarks()

    def recents_menu(self) -> bool:
        """TM4's "R" menu: pick a recent project and set it."""
        menu = qt.QtWidgets.QMenu(self)
        for path in self.settings.recent_projects():
            action = menu.addAction(path)
            action.triggered.connect(lambda _checked=False, p=path: self.set_and_close(p))
        if menu.isEmpty():
            menu.addAction("No recent projects").setEnabled(False)
        return bool(qt.exec_(menu, qt.QtGui.QCursor.pos()))

    def set_and_close(self, path: Optional[str] = None) -> None:
        target = path or self._active
        check = check_project_folder(target)
        if not check.ok:
            tell(self, "Cannot set project", check.message or "No project selected.", critical=True)
            return
        self.project_root = check.root
        self.accept()


class NewProjectDialog(_Dialog):  # type: ignore[misc, valid-type]
    """TM4's Create New Project: name, the folder it goes in and a structure template."""

    def __init__(self, templates: Sequence[Tuple[str, str, str]], folder: str = "", parent=None):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self.setWindowTitle("Create New Project")
        self.setMinimumWidth(560)
        layout = widgets.QVBoxLayout(self)
        layout.addWidget(HeaderLabel("Create New Project", parent=self))
        self.resolved = ResolvedText("", parent=self)
        layout.addWidget(self.resolved)
        form = _form(self)
        self.name = widgets.QLineEdit(self)
        self.name.setPlaceholderText("Project name")
        form.addRow("Name:", self.name)
        row = widgets.QHBoxLayout()
        self.folder = widgets.QLineEdit(folder, self)
        row.addWidget(self.folder)
        browse = TikButton("...", self)
        browse.setMaximumWidth(30)
        row.addWidget(browse)
        form.addRow("Projects Folder:", row)
        self.template = widgets.QComboBox(self)
        for template_id, name, summary in templates:
            self.template.addItem(name, template_id)
            self.template.setItemData(
                self.template.count() - 1, summary, qt.qt_enum("ItemDataRole", "ToolTipRole")
            )
        default = self.template.findData("asset_shot")
        if default >= 0:
            self.template.setCurrentIndex(default)
        form.addRow("Structure Template:", self.template)
        self.summary = ResolvedText("", parent=self)
        form.addRow("", self.summary)
        layout.addLayout(form)
        box, self.create_btn = _button_box(self, "Create Project")
        layout.addWidget(box)
        browse.clicked.connect(self._browse)
        self.name.textChanged.connect(self._update)
        self.folder.textChanged.connect(self._update)
        self.template.currentIndexChanged.connect(self._update)
        self._templates = {t[0]: t for t in templates}
        self._update()

    def _browse(self) -> None:
        folder = qt.QtWidgets.QFileDialog.getExistingDirectory(
            self, "Projects Folder", self.folder.text()
        )
        if folder:
            self.folder.setText(os.path.normpath(folder))

    def _update(self, *_args) -> None:
        name, folder = self.name.text().strip(), self.folder.text().strip()
        self.resolved.setText(os.path.join(folder, name) if name and folder else "")
        template = self._templates.get(self.template.currentData())
        self.summary.setText(template[2] if template else "")
        self.create_btn.setEnabled(bool(name and folder))

    def values(self) -> Tuple[str, str, Optional[str]]:
        return self.folder.text().strip(), self.name.text().strip(), self.template.currentData()


# ------------------------------------------------------------------------------ works


class NewWorkDialog(_Dialog):  # type: ignore[misc, valid-type]
    """TM4's "Create New Work File". ``browser`` lists the choices; ``choice()`` returns
    ``(category_id, label, file_format, notes)``."""

    def __init__(
        self,
        browser,
        formats: Sequence[str],
        dcc: str,
        subproject_id: Optional[str] = None,
        task_id: Optional[str] = None,
        category_id: Optional[str] = None,
        parent=None,
    ):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self.browser = browser
        self.dcc = dcc
        self.setWindowTitle("Create New Work File")
        self.resize(760, 330)

        layout = widgets.QVBoxLayout(self)
        layout.addWidget(HeaderLabel("New Work", parent=self))
        self.path_lbl = ResolvedText("", "gray", self)
        layout.addWidget(self.path_lbl)
        self.name_lbl = ResolvedText("", ORANGE, self)
        layout.addWidget(self.name_lbl)

        splitter = widgets.QSplitter(self)
        left = widgets.QWidget(splitter)
        form = _form(left)
        left.setLayout(form)
        self.subproject = widgets.QComboBox(left)
        self.task = widgets.QComboBox(left)
        self.category = widgets.QComboBox(left)
        self.label = widgets.QLineEdit(left)
        self.label.setPlaceholderText("(Optional)")
        self.label.setToolTip("Name of the work file that will be added as a label tag.")
        self.file_format = widgets.QComboBox(left)
        self.file_format.addItems(list(formats))
        form.addRow("Sub-project:", self.subproject)
        form.addRow("Task:", self.task)
        form.addRow("Category:", self.category)
        form.addRow("Label:", self.label)
        form.addRow("File Format:", self.file_format)
        right = widgets.QWidget(splitter)
        right_layout = widgets.QVBoxLayout(right)
        right_layout.setContentsMargins(10, 2, 2, 10)
        right_layout.addWidget(widgets.QLabel("Notes:", right))
        self.notes = widgets.QPlainTextEdit(right)
        right_layout.addWidget(self.notes)
        layout.addWidget(splitter)
        box, self.create_btn = _button_box(self, "Create Work")
        layout.addWidget(box)

        tree = browser.subproject_tree()
        if tree is not None:
            for node, _depth, path in _flatten(tree):
                self.subproject.addItem(path or "(project root)", node.id)
        self.subproject.currentIndexChanged.connect(self._fill_tasks)
        self.task.currentIndexChanged.connect(self._fill_categories)
        self.category.currentIndexChanged.connect(self._update)
        self.label.textChanged.connect(self._update)
        self.file_format.currentIndexChanged.connect(self._update)
        _select(self.subproject, subproject_id)
        self._fill_tasks()
        _select(self.task, task_id)
        self._fill_categories()
        _select(self.category, category_id)
        self._update()
        self.notes.setFocus()

    def _fill_tasks(self, *_args) -> None:
        self.task.blockSignals(True)
        self.task.clear()
        parent = self.subproject.currentData()
        if parent:
            for task in self.browser.tasks(parent):
                self.task.addItem(task.name, task.id)
        self.task.blockSignals(False)
        self._fill_categories()

    def _fill_categories(self, *_args) -> None:
        self.category.blockSignals(True)
        self.category.clear()
        task_id = self.task.currentData()
        if task_id:
            for category in self.browser.categories(task_id):
                self.category.addItem(category.name, category.id)
        self.category.blockSignals(False)
        self._update()

    def _update(self, *_args) -> None:
        category_id = self.category.currentData()
        if not category_id:
            self.path_lbl.setText("Path cannot be resolved")
            self.name_lbl.setText("Name cannot be resolved")
            self.create_btn.setEnabled(False)
            return
        try:
            folder, name = self.browser.new_work_preview(
                category_id, self.label.text(), self.dcc, self.file_format.currentText()
            )
        except Exception as exc:
            self.path_lbl.setText("")
            self.name_lbl.setText("Invalid name: %s" % exc)
            self.create_btn.setEnabled(False)
            return
        self.path_lbl.setText(folder)
        self.name_lbl.setText(name)
        self.create_btn.setEnabled(True)

    def choice(self) -> Tuple[str, str, str, str]:
        return (
            self.category.currentData(),
            self.label.text().strip(),
            self.file_format.currentText(),
            self.notes.toPlainText(),
        )


class NewVersionDialog(_Dialog):  # type: ignore[misc, valid-type]
    """TM4's New Version (and Ingest Version): the work's folder, the next file name, notes and
    the file format. ``choice()`` returns ``(file_format, notes)``."""

    def __init__(
        self,
        browser,
        work_id: str,
        formats: Sequence[str],
        current_format: str = "",
        ingest: bool = False,
        parent=None,
    ):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self.browser = browser
        self.work_id = work_id
        title = "Ingest Version" if ingest else "New Version"
        self.setWindowTitle(title)
        layout = widgets.QVBoxLayout(self)
        layout.addWidget(HeaderLabel(title, "pink" if ingest else "orange", self))
        self.path_lbl = ResolvedText("", "gray", self)
        self.name_lbl = ResolvedText("", "rgb(0, 150, 200)", self)
        layout.addWidget(self.path_lbl)
        layout.addWidget(self.name_lbl)
        layout.addWidget(widgets.QLabel("Notes: ", self))
        self.notes = widgets.QPlainTextEdit(self)
        self.notes.setMinimumHeight(50)
        layout.addWidget(self.notes)
        self.file_format = widgets.QComboBox(self)
        self.file_format.addItems(list(formats))
        if current_format and current_format in formats:
            self.file_format.setCurrentText(current_format)
        layout.addWidget(self.file_format)
        separator = widgets.QLabel(self)
        separator.setFrameShape(enum(widgets.QFrame, "Shape", "HLine"))
        separator.setFixedHeight(10)
        layout.addWidget(separator)
        box, self.create_btn = _button_box(self, "Create New Version")
        layout.addWidget(box)
        self.file_format.currentTextChanged.connect(self._update)
        self._update()
        self.resize(max(self.sizeHint().width() + 10, 420), 300)
        self.notes.setFocus()

    def _update(self, *_args) -> None:
        folder, name = self.browser.next_version_preview(
            self.work_id, self.file_format.currentText()
        )
        self.path_lbl.setText(folder)
        self.name_lbl.setText(name)

    def choice(self) -> Tuple[str, str]:
        return self.file_format.currentText(), self.notes.toPlainText()


class PublishSceneDialog(_Dialog):  # type: ignore[misc, valid-type]
    """TM4's Publish Scene: what is about to be published, notes, then the outcome of each
    step. ``run`` is called with the notes and returns an ``ActionResult``."""

    def __init__(self, title: str, details: Sequence[str], run: Callable, parent=None):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self._run = run
        self.result = None
        self.setWindowTitle("Publish Scene")
        self.resize(620, 460)
        layout = widgets.QVBoxLayout(self)
        layout.addWidget(HeaderLabel("Publish Scene", parent=self))
        layout.addWidget(ResolvedText(title, ORANGE, self))
        for line in details:
            layout.addWidget(ResolvedText(line, "gray", self))
        layout.addWidget(widgets.QLabel("Publish Notes:", self))
        self.notes = widgets.QPlainTextEdit(self)
        self.notes.setMaximumHeight(90)
        layout.addWidget(self.notes)
        layout.addWidget(widgets.QLabel("Validations and Extracts:", self))
        self.steps = widgets.QListWidget(self)
        self.steps.addItem("Runs when you press Publish.")
        layout.addWidget(self.steps)
        self.status = widgets.QLabel("", self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = widgets.QHBoxLayout()
        buttons.addStretch()
        self.publish_btn = TikButton("Publish", self)
        self.publish_btn.setIcon(_icon("published"))
        self.close_btn = TikButton("Cancel", self)
        buttons.addWidget(self.publish_btn)
        buttons.addWidget(self.close_btn)
        layout.addLayout(buttons)
        self.publish_btn.clicked.connect(self.publish)
        self.close_btn.clicked.connect(self.reject)
        self.notes.setFocus()

    def publish(self) -> None:
        self.publish_btn.setEnabled(False)
        self.status.setText("Publishing...")
        qt.QtWidgets.QApplication.processEvents()
        result = self._run(self.notes.toPlainText())
        self.result = result
        self.steps.clear()
        for line in result.details:
            item = qt.QtWidgets.QListWidgetItem(line, self.steps)
            failed = any(w in line.lower() for w in ("fail", "error"))
            item.setForeground(qt.QtGui.QBrush(qt.QtGui.QColor("#e07070" if failed else "#7fbf7f")))
        if not result.details:
            self.steps.addItem("No validators or extractors ran; the scene file was published.")
        color = "#7fbf7f" if result.ok else "#e07070"
        self.status.setText(result.message)
        self.status.setStyleSheet("color: %s; font-weight: bold;" % color)
        self.close_btn.setText("Close")
        if not result.ok:
            self.publish_btn.setEnabled(True)


# -------------------------------------------------------------------------- structure


class SubprojectDialog(_Dialog):  # type: ignore[misc, valid-type]
    """New Sub-Project (under ``parent_path``) or Edit Sub-Project: name and type."""

    def __init__(
        self, title: str, parent_path: str, name: str = "", subproject_type: str = "", parent=None
    ):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        layout = widgets.QVBoxLayout(self)
        layout.addWidget(HeaderLabel(title, parent=self))
        layout.addWidget(ResolvedText(parent_path, "gray", self))
        form = _form(self)
        self.name = widgets.QLineEdit(name, self)
        form.addRow("Name:", self.name)
        self.type = widgets.QComboBox(self)
        self.type.setEditable(True)
        self.type.addItems(list(SUBPROJECT_TYPES))
        self.type.setCurrentText(subproject_type or "asset")
        form.addRow("Type:", self.type)
        layout.addLayout(form)
        box, self.ok_btn = _button_box(self, "OK")
        layout.addWidget(box)
        self.name.textChanged.connect(lambda t: self.ok_btn.setEnabled(bool(t.strip())))
        self.ok_btn.setEnabled(bool(name.strip()))

    def values(self) -> Tuple[str, str]:
        return self.name.text().strip(), self.type.currentText().strip()


class TaskDialog(_Dialog):  # type: ignore[misc, valid-type]
    """New Task or Edit Task: the name and TM4's categories as check boxes. Categories already
    on the task stay ticked and cannot be unticked here (delete them in the hub)."""

    def __init__(
        self,
        title: str,
        parent_path: str,
        subproject_type: str = "",
        name: str = "",
        existing: Sequence[str] = (),
        parent=None,
    ):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        layout = widgets.QVBoxLayout(self)
        layout.addWidget(HeaderLabel(title, parent=self))
        layout.addWidget(ResolvedText(parent_path, "gray", self))
        form = _form(self)
        self.name = widgets.QLineEdit(name, self)
        form.addRow("Name:", self.name)
        layout.addLayout(form)
        layout.addWidget(widgets.QLabel("Categories:", self))
        self.boxes: List = []
        known = [c for c, _t in TM4_CATEGORIES]
        names = list(existing) + [c for c in known if c not in existing]
        grid = widgets.QGridLayout()
        for i, category in enumerate(names):
            box = widgets.QCheckBox(category, self)
            kind = dict(TM4_CATEGORIES).get(category)
            if category in existing:
                box.setChecked(True)
                box.setEnabled(False)
            elif not existing:
                box.setChecked(kind == (subproject_type or "asset"))
            grid.addWidget(box, i // 3, i % 3)
            self.boxes.append(box)
        layout.addLayout(grid)
        extra = widgets.QHBoxLayout()
        self.extra = widgets.QLineEdit(self)
        self.extra.setPlaceholderText("Other categories, comma separated")
        extra.addWidget(self.extra)
        layout.addLayout(extra)
        box, self.ok_btn = _button_box(self, "OK")
        layout.addWidget(box)
        self.name.textChanged.connect(lambda t: self.ok_btn.setEnabled(bool(t.strip())))
        self.ok_btn.setEnabled(bool(name.strip()))
        self._existing = list(existing)

    def values(self) -> Tuple[str, List[str]]:
        """The name and the categories to add (ones the task does not have yet)."""
        chosen = [b.text() for b in self.boxes if b.isChecked() and b.text() not in self._existing]
        for extra in self.extra.text().split(","):
            extra = extra.strip()
            if extra and extra not in chosen and extra not in self._existing:
                chosen.append(extra)
        return self.name.text().strip(), chosen


class NotesDialog(_Dialog):  # type: ignore[misc, valid-type]
    def __init__(self, title: str, notes: str, parent=None):
        qt.require()
        super().__init__(parent)
        widgets = qt.QtWidgets
        self.setWindowTitle(title)
        self.resize(420, 260)
        layout = widgets.QVBoxLayout(self)
        layout.addWidget(HeaderLabel(title, parent=self))
        self.notes = widgets.QPlainTextEdit(notes, self)
        layout.addWidget(self.notes)
        box, _ok = _button_box(self, "Save Notes")
        layout.addWidget(box)

    def text(self) -> str:
        return self.notes.toPlainText()


# ------------------------------------------------------------------------------ helpers


def _icon(name: str):
    from tik_bridge.ui.widgets import icon

    return icon(name)


def _flatten(tree):
    """``(node, depth, "SEQ01/SH010")`` for the project and every subproject, depth first."""
    out = []

    def walk(node, depth, names):
        path = "/".join(names)
        out.append((node, depth, path))
        for child in node.children:
            walk(child, depth + 1, names + [child.name])

    walk(tree, 0, [])
    return out


def _select(combo, data) -> None:
    if data is None:
        return
    index = combo.findData(data)
    if index >= 0:
        combo.setCurrentIndex(index)
