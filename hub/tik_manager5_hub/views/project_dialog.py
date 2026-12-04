"""Set Project, as in Tik Manager 4: the projects root as a flat list, plus bookmarks.

The left side lists the folders in the projects root ("Look in"), projects (folders with a
``.tik``) first in strong text and other folders muted, with a filter under it. The right
side is the user's bookmarks: drag a folder onto it from the list (or from Explorer /
Finder), or select one and press +. Double-click either side, or Set Project, to open it.
Recent opens a menu of the last projects.

The folder list is read on a worker thread in two passes (names, then which ones are
projects), so a slow share never freezes the dialog.
"""

from __future__ import annotations

import os
from collections.abc import Callable

from PySide6.QtCore import QMimeData, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.theme import set_role

__all__ = ["ProjectDialog", "is_project", "list_folders"]

PATH_ROLE = Qt.ItemDataRole.UserRole + 1
PROJECT_ROLE = Qt.ItemDataRole.UserRole + 2


def list_folders(root: str) -> list[str]:
    """The folder names in ``root`` (hidden ones left out), sorted case-insensitively."""
    names = []
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.name.startswith(".") or entry.name.startswith("$"):
                continue
            try:
                if entry.is_dir():
                    names.append(entry.name)
            except OSError:
                continue
    return sorted(names, key=str.lower)


def is_project(path: str) -> bool:
    return os.path.isdir(os.path.join(path, ".tik"))


class _FolderList(QListWidget):
    """Drags carry the folder as a file URL, so the bookmarks (or another app) take it."""

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

    def mimeData(self, items):  # noqa: N802 - Qt's name
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(i.data(PATH_ROLE)) for i in items if i.data(PATH_ROLE)])
        return data


class _DropList(QListWidget):
    """Bookmarks: takes folders dropped from the folder list or the file manager."""

    dropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

    def _paths(self, event) -> list[str]:
        mime = event.mimeData()
        if not mime.hasUrls():
            return []
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile() and u.toLocalFile()]

    def dragEnterEvent(self, event):  # noqa: N802
        if self._paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802
        if self._paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):  # noqa: N802
        paths = self._paths(event)
        for path in paths:
            self.dropped.emit(os.path.normpath(path))
        if paths:
            event.acceptProposedAction()


class ProjectDialog(QDialog):
    """``opener(path)`` opens the project and returns None, or a problem to show."""

    def __init__(
        self,
        settings: HubSettings,
        opener: Callable[[str], str | None],
        background=None,
        current: str = "",
        parent: QWidget | None = None,
        adopter: Callable[[str], bool] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Set Project")
        #: "Make This Folder a Project" (TM5-158): runs New Project on the picked folder;
        #: True when it made and opened the project.
        self.adopter = adopter
        self.setModal(True)
        self.resize(980, 520)
        self.settings = settings
        self.opener = opener
        self.background = background
        self.chosen: str | None = None
        self._token = 0
        self._current = os.path.normcase(os.path.normpath(current)) if current else ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.addWidget(QLabel("Look in:"))
        self.look_in = QLineEdit()
        self.look_in.setPlaceholderText("The folder that holds your projects")
        self.look_in.returnPressed.connect(lambda: self.set_root(self.look_in.text()))
        header.addWidget(self.look_in, 1)
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        header.addWidget(browse)
        self.recent_button = QPushButton("Recent")
        self.recent_button.setToolTip("Projects you opened lately")
        self.recent_button.clicked.connect(self._recent_menu)
        header.addWidget(self.recent_button)
        layout.addLayout(header)

        splitter = QSplitter()
        left = QFrame()
        set_role(left, "panel")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(10, 10, 10, 10)
        title = QLabel("Projects")
        set_role(title, "section")
        left_layout.addWidget(title)
        self.folders = _FolderList()
        self.folders.currentItemChanged.connect(self._folder_picked)
        self.folders.itemDoubleClicked.connect(lambda item: self.set_project(item.data(PATH_ROLE)))
        left_layout.addWidget(self.folders, 1)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter")
        self.filter.textChanged.connect(self._apply_filter)
        left_layout.addWidget(self.filter)
        splitter.addWidget(left)

        right = QFrame()
        set_role(right, "panel")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(10, 10, 10, 10)
        title = QLabel("Bookmarks")
        set_role(title, "section")
        right_layout.addWidget(title)
        self.bookmarks = _DropList()
        self.bookmarks.setToolTip("Drag a project folder here to bookmark it.")
        self.bookmarks.dropped.connect(self.add_bookmark)
        self.bookmarks.currentItemChanged.connect(self._bookmark_picked)
        self.bookmarks.itemDoubleClicked.connect(
            lambda item: self.set_project(item.data(PATH_ROLE))
        )
        right_layout.addWidget(self.bookmarks, 1)
        buttons = QHBoxLayout()
        self.add_button = QPushButton("+")
        self.add_button.setToolTip("Bookmark the project selected on the left")
        self.add_button.clicked.connect(self._add_selected)
        self.remove_button = QPushButton("-")
        self.remove_button.setToolTip("Remove the selected bookmark")
        self.remove_button.clicked.connect(self._remove_selected)
        for button in (self.add_button, self.remove_button):
            set_role(button, "small")
            button.setFixedWidth(36)
            buttons.addWidget(button)
        buttons.addStretch(1)
        # TM5-172: the studio's bookmarks show until the user changes the list.
        self.bookmarks_source = QLabel("")
        set_role(self.bookmarks_source, "muted")
        buttons.addWidget(self.bookmarks_source)
        self.studio_button = QPushButton("Use the studio's")
        set_role(self.studio_button, "small")
        self.studio_button.setToolTip(
            "Drop your own bookmarks: the studio's apply again, with its later changes."
        )
        self.studio_button.clicked.connect(self.use_studio_bookmarks)
        buttons.addWidget(self.studio_button)
        right_layout.addLayout(buttons)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        layout.addWidget(self.problem)
        footer = QHBoxLayout()
        self.selected_label = QLabel("")
        set_role(self.selected_label, "muted")
        footer.addWidget(self.selected_label, 1)
        self.adopt_button = QPushButton("Make This Folder a Project...")
        self.adopt_button.setToolTip(
            "Turn the selected folder into a Tik Manager project, its files staying where "
            "they are: pick its structure, metadata and settings as in New Project"
        )
        self.adopt_button.clicked.connect(self.adopt_selected)
        self.adopt_button.setVisible(adopter is not None)
        footer.addWidget(self.adopt_button)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.set_button = QPushButton("Set Project")
        set_role(self.set_button, "primary")
        self.set_button.setDefault(True)
        self.set_button.clicked.connect(lambda: self.set_project(self._selected))
        footer.addWidget(cancel)
        footer.addWidget(self.set_button)
        layout.addLayout(footer)

        self._selected: str | None = None
        self._update_selected()
        self.populate_bookmarks()
        root = settings.effective_projects_root() or (
            os.path.dirname(os.path.normpath(current)) if current else ""
        )
        if not root and settings.recent_projects:
            root = os.path.dirname(os.path.normpath(settings.recent_projects[0]))
        self.set_root(root, chosen=False)  # derived, not chosen: nothing to remember

    # -- the folder list -----------------------------------------------------------------

    def set_root(self, root: str, chosen: bool = True) -> None:
        """List the folders in ``root``; when the user ``chosen`` it, remember it as the
        projects root."""
        root = os.path.normpath(root.strip()) if root and root.strip() else ""
        self.look_in.setText(root)
        self.folders.clear()
        self._token += 1
        token = self._token
        if not root:
            return
        if chosen and root != os.path.normpath(self.settings.effective_projects_root() or os.sep):
            # A folder the user chose (the studio's stays inherited until then, TM5-172).
            self.settings.projects_root = root
        self._show_message("Reading the folder...")

        def names():
            return list_folders(root)

        def listed(found: list[str]):
            if token != self._token:
                return
            self.folders.clear()
            for name in found:
                item = QListWidgetItem(name)
                item.setData(PATH_ROLE, os.path.join(root, name))
                item.setData(PROJECT_ROLE, None)
                item.setForeground(QColor(theme.current().muted))
                self.folders.addItem(item)
                if os.path.normcase(item.data(PATH_ROLE)) == self._current:
                    self.folders.setCurrentItem(item)
            self._apply_filter(self.filter.text())
            self._show_message("" if found else "No folders here.")
            self._run(lambda: [is_project(os.path.join(root, n)) for n in found], marked)

        def marked(flags: list[bool]):
            if token != self._token:
                return
            bold = QFont(self.folders.font())
            bold.setBold(True)
            for i, flag in enumerate(flags):
                item = self.folders.item(i)
                if item is None:
                    break
                item.setData(PROJECT_ROLE, flag)
                if flag:
                    item.setForeground(QColor(theme.current().text))
                    item.setFont(bold)
                    item.setToolTip(item.data(PATH_ROLE))
                else:
                    item.setToolTip("Not a Tik Manager project (no .tik folder)")

        def failed(exc):
            if token == self._token:
                self._show_message(f"Cannot read {root}: {exc}", error=True)

        self._run(names, listed, failed)

    def _run(self, fn, done, failed=None) -> None:
        if self.background is None:
            try:
                result = fn()
            except Exception as exc:
                if failed is not None:
                    failed(exc)
                return
            done(result)
        else:
            self.background.run(fn, done, failed or (lambda _exc: None))

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(self.folders.count()):
            item = self.folders.item(i)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "The folder that holds your projects", self.look_in.text()
        )
        if folder:
            self.set_root(folder)

    def _recent_menu(self) -> None:
        menu = QMenu(self)
        for root in self.settings.recent_projects:
            menu.addAction(root, lambda r=root: self.set_project(r))
        if not self.settings.recent_projects:
            menu.addAction("No recent projects").setEnabled(False)
        menu.exec(self.recent_button.mapToGlobal(self.recent_button.rect().bottomLeft()))

    # -- bookmarks -----------------------------------------------------------------------

    def populate_bookmarks(self) -> None:
        self.bookmarks.clear()
        for path in self.settings.effective_bookmarks():
            item = QListWidgetItem(os.path.basename(os.path.normpath(path)) or path)
            item.setData(PATH_ROLE, path)
            item.setToolTip(path)
            self.bookmarks.addItem(item)
        inherited = not self.settings.bookmarks_set and bool(self.settings.studio_bookmarks)
        self.bookmarks_source.setText("From the studio" if inherited else "")
        self.studio_button.setVisible(
            self.settings.bookmarks_set and bool(self.settings.studio_bookmarks)
        )

    def use_studio_bookmarks(self) -> None:
        self.settings.inherit_bookmarks()
        self.settings.save()
        self.populate_bookmarks()

    def add_bookmark(self, path: str) -> None:
        if path and self.settings.add_bookmark(path):
            self.settings.save()
            self.populate_bookmarks()

    def _add_selected(self) -> None:
        item = self.folders.currentItem()
        if item is not None:
            self.add_bookmark(item.data(PATH_ROLE))

    def _remove_selected(self) -> None:
        item = self.bookmarks.currentItem()
        if item is not None:
            self.settings.remove_bookmark(item.data(PATH_ROLE))
            self.settings.save()
            self.populate_bookmarks()

    # -- choosing ------------------------------------------------------------------------

    def _folder_picked(self, item, _previous=None) -> None:
        if item is not None:
            self.bookmarks.blockSignals(True)
            self.bookmarks.setCurrentItem(None)
            self.bookmarks.clearSelection()
            self.bookmarks.blockSignals(False)
            self._selected = item.data(PATH_ROLE)
            # The marking pass already looked for its .tik (None until it has finished).
            self._update_selected(item.data(PROJECT_ROLE))
            return
        self._update_selected()

    def _bookmark_picked(self, item, _previous=None) -> None:
        if item is not None:
            self.folders.blockSignals(True)
            self.folders.setCurrentItem(None)
            self.folders.clearSelection()
            self.folders.blockSignals(False)
            self._selected = item.data(PATH_ROLE)
        self._update_selected()

    def _update_selected(self, project: bool | None = None) -> None:
        """``project``: whether the selection is a project, when already known (None:
        look on disk)."""
        self.set_button.setEnabled(bool(self._selected))
        self.selected_label.setText(self._selected or "")
        if project is None:
            project = is_project(self._selected or "")
        plain = bool(self._selected) and not project
        self.adopt_button.setEnabled(plain)
        self.set_button.setDefault(not plain)

    def adopt_selected(self) -> None:
        """Make the selected plain folder a project, then close (it is open by then)."""
        if not self._selected or self.adopter is None or is_project(self._selected):
            return
        if self.adopter(self._selected):
            self.chosen = self._selected
            self.settings.save()
            self.accept()

    def _show_message(self, text: str, error: bool = False) -> None:
        self.problem.setText(text)
        set_role(self.problem, "danger" if error else "muted")
        self.problem.setVisible(bool(text))

    def set_project(self, path: str | None) -> None:
        """Open ``path``; close on success, show why not otherwise."""
        if not path:
            return
        problem = self.opener(path)
        if problem:
            self._show_message(problem, error=True)
            return
        self.chosen = path
        self.settings.save()
        self.accept()
