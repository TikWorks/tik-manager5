"""Pick a version's path without loading it (TM5-168): ``tik-hub --pick``.

TM4's picker lived inside Trigger and was built from the main window's four trees, with
the buttons that act on the scene hidden by hand. This one is the hub's own and has no
scene-acting buttons at all: the project tree on the left (subprojects, tasks,
categories, works), the chosen work's versions on the right (its publish's LIVE and
PROMOTED, the publish version elements, then work versions, newest first) as the engine
resolves them (``pick.candidates``), filtered to the extensions the caller takes; a
caller that only reads asks for published versions only. **Use** returns the version:
its id, kind, number, role, absolute path, and the work and publish it belongs to.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role

__all__ = ["PickerDialog", "tree_rows"]

NODE_ROLE = Qt.ItemDataRole.UserRole + 1
_KINDS = ("project", "subproject", "task", "category", "work")


def tree_rows(nodes: list[dict[str, Any]]) -> dict[str | None, list[dict[str, Any]]]:
    """``{parent id: [child nodes, by label]}`` of the live structure, project down to works."""
    by_parent: dict[str | None, list[dict[str, Any]]] = {}
    for node in nodes:
        if node.get("kind") in _KINDS and not node.get("deleted"):
            by_parent.setdefault(node.get("parent_id"), []).append(node)
    for children in by_parent.values():
        children.sort(key=lambda n: str(n.get("label") or "").lower())
    return by_parent


class PickerDialog(QDialog):
    """Pick a version of ``kind`` (a word for the title: "guides", "session") whose file
    has one of ``extensions``."""

    def __init__(
        self, api: HubApi, kind: str = "", extensions=(), parent=None, published_only=False
    ):
        super().__init__(parent)
        self.api = api
        self.published_only = bool(published_only)
        self.kind = kind or "file"
        self.extensions = [e if e.startswith(".") else "." + e for e in extensions if e]
        self.chosen: dict[str, Any] | None = None
        self.setObjectName("picker")
        self.setWindowTitle(f"Tik Manager - pick {self.kind}")
        self.resize(1000, 560)
        layout = QVBoxLayout(self)
        intro = QLabel(
            f"Pick the {self.kind} to use"
            + (f" ({', '.join(self.extensions)})" if self.extensions else "")
            + ". Nothing is opened: the path goes back to the field you came from."
        )
        intro.setWordWrap(True)
        set_role(intro, "muted")
        layout.addWidget(intro)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter works, tasks and folders")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setObjectName("picker:tree")
        self.tree.setHeaderLabels(["Project"])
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
        split.addWidget(self.tree)
        self.versions = QTreeWidget()
        self.versions.setObjectName("picker:versions")
        self.versions.setHeaderLabels(["Version", "Element", "File"])
        self.versions.setRootIsDecorated(False)
        self.versions.setUniformRowHeights(True)
        header = self.versions.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.versions.currentItemChanged.connect(lambda _now, _before: self._refresh())
        self.versions.itemDoubleClicked.connect(lambda _item, _column: self._use())
        split.addWidget(self.versions)
        split.setSizes([400, 600])
        layout.addWidget(split, 1)

        bottom = QHBoxLayout()
        self.path_label = QLabel("Pick a work, then one of its versions.")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # A long path never widens the dialog: it is elided at the front (the file name
        # stays readable) and the tooltip shows it whole.
        self._path_text = ""
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        set_role(self.path_label, "muted")
        bottom.addWidget(self.path_label, 1)
        self.use_button = QPushButton("Use")
        self.use_button.setDefault(True)
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(self._use)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(self.use_button)
        bottom.addWidget(cancel)
        layout.addLayout(bottom)
        self._load_tree()

    # -- the tree --------------------------------------------------------------------------

    def _load_tree(self) -> None:
        self.tree.clear()
        try:
            nodes = self.api.call("project.tree")["nodes"]
        except HubError as exc:
            self.path_label.setText(f"Could not read the project: {exc.message}")
            set_role(self.path_label, "danger")
            return
        rows = tree_rows(nodes)

        def add(parent_item, parent_id) -> None:
            for node in rows.get(parent_id, ()):
                label = str(node.get("label") or node.get("name") or "")
                if node["kind"] == "work" and node.get("latest_number"):
                    label += f"  (v{int(node['latest_number']):03d})"
                item = QTreeWidgetItem([label])
                item.setData(0, NODE_ROLE, node)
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
            below = [visit(item.child(i)) for i in range(item.childCount())]
            show = not needle or needle in item.text(0).casefold() or any(below)
            item.setHidden(not show)
            if needle and any(below):
                item.setExpanded(True)
            return show

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))

    # -- the versions ----------------------------------------------------------------------

    def select_work(self, work_id: str) -> bool:
        """Select the work ``work_id`` in the tree (a caller's starting point)."""

        def find(item: QTreeWidgetItem):
            node = item.data(0, NODE_ROLE) or {}
            if node.get("id") == work_id:
                return item
            for i in range(item.childCount()):
                found = find(item.child(i))
                if found is not None:
                    return found
            return None

        for i in range(self.tree.topLevelItemCount()):
            found = find(self.tree.topLevelItem(i))
            if found is not None:
                self.tree.setCurrentItem(found)
                self._show_timer.stop()
                self._show_work()
                return True
        return False

    def _work_changed(self) -> None:
        item = self.tree.currentItem()
        node = item.data(0, NODE_ROLE) if item is not None else None
        if not node or node.get("kind") != "work":
            self._show_work()  # nothing to read
            return
        # The previous work's versions go at once, so Use cannot return one of them.
        self.versions.blockSignals(True)
        self.versions.clear()
        self.versions.blockSignals(False)
        self.use_button.setEnabled(False)
        set_role(self.path_label, "muted")
        self.path_label.setToolTip("")
        self._path_text = ""
        self.path_label.setText("Reading versions...")
        self._show_timer.start()

    def _show_work(self) -> None:
        self._show_timer.stop()
        self.versions.clear()
        item = self.tree.currentItem()
        node = item.data(0, NODE_ROLE) if item is not None else None
        if not node or node.get("kind") != "work":
            self._refresh()
            return
        try:
            found = self.api.call(
                "pick.candidates",
                work_id=node["id"],
                extensions=self.extensions,
                published_only=self.published_only,
            )["candidates"]
        except HubError as exc:
            self.path_label.setText(f"Could not read the versions: {exc.message}")
            set_role(self.path_label, "danger")
            return
        for candidate in found:
            number = f"v{int(candidate.get('number') or 0):03d}"
            if candidate["kind"] == "publish":
                via = str(candidate.get("via") or "live").upper()
                version, element = f"{via} ({number})", str(candidate.get("role") or "")
            elif candidate["kind"] == "publish_version":
                version, element = f"publish {number}", str(candidate.get("role") or "")
            else:
                version, element = f"work {number}", "scene"
            row = QTreeWidgetItem([version, element, str(candidate["path"]).rsplit("/", 1)[-1]])
            row.setToolTip(2, str(candidate["path"]))
            row.setData(0, NODE_ROLE, candidate)
            self.versions.addTopLevelItem(row)
        if found:
            self.versions.setCurrentItem(self.versions.topLevelItem(0))
        self._refresh()

    def selected(self) -> dict[str, Any] | None:
        item = self.versions.currentItem()
        return item.data(0, NODE_ROLE) if item is not None else None

    def _refresh(self) -> None:
        candidate = self.selected()
        set_role(self.path_label, "muted")
        self.path_label.setToolTip("")
        self._path_text = ""
        if candidate is not None:
            self._show_path(str(candidate["path"]))
        elif self.versions.topLevelItemCount() == 0 and self.tree.currentItem() is not None:
            node = self.tree.currentItem().data(0, NODE_ROLE) or {}
            self.path_label.setText(
                f"{node.get('label', 'This work')} has no version with "
                + (", ".join(self.extensions) if self.extensions else "a file")
                + "."
                if node.get("kind") == "work"
                else "Pick a work, then one of its versions."
            )
        self.use_button.setEnabled(candidate is not None)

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
        self.chosen = dict(candidate)
        self.accept()
