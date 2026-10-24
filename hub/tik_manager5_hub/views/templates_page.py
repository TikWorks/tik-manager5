"""Settings > User > Templates and Settings > Studio > Templates: the template manager (TM5-164).

TM4 kept structure templates in the commons' ``structures.json`` and offered no way to
rename or remove one. Here each scope lists its own template files with the tree a project
made from one starts with, and Rename, Duplicate and Delete act on the file at once (Delete
moves it to the folder's ``.trash``). The user's page also lists the built-in templates, to
duplicate one as a start. Changing the studio's templates needs the right to configure the
studio.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog, confirm

__all__ = ["TemplatesPage"]

_ORIGIN_TEXT = {"builtin": "Built in", "studio": "Studio", "user": "Yours"}


class TemplatesPage(QScrollArea):
    """The template files of one scope (``user`` or ``studio``)."""

    def __init__(self, api: HubApi, scope: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.api = api
        self.scope = scope
        self.templates: list[dict[str, Any]] = []
        self.folder = ""
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        heading = QLabel("Templates")
        set_role(heading, "title")
        layout.addWidget(heading)
        self.where = QLabel("")
        self.where.setWordWrap(True)
        set_role(self.where, "mono")
        layout.addWidget(self.where)
        help_text = QLabel(
            "Project structure templates New Project offers: Save as Template (Projects menu) "
            "adds one. Rename, Duplicate and Delete change the files at once; Delete moves "
            "the file to .trash in the same folder."
            + (
                " Changing these needs the right to configure the studio."
                if scope == "studio"
                else ""
            )
        )
        help_text.setWordWrap(True)
        set_role(help_text, "muted")
        layout.addWidget(help_text)

        split = QSplitter()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Name", "From", "Makes"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(False)
        self.table.itemSelectionChanged.connect(self._show)
        split.addWidget(self.table)
        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(8, 0, 0, 0)
        self.description = QLabel("")
        self.description.setWordWrap(True)
        set_role(self.description, "muted")
        side_layout.addWidget(self.description)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Starts with", "Type or categories"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        side_layout.addWidget(self.tree, 1)
        self.settings_text = QLabel("")
        self.settings_text.setWordWrap(True)
        set_role(self.settings_text, "muted")
        side_layout.addWidget(self.settings_text)
        split.addWidget(side)
        split.setSizes([480, 320])
        split.setMinimumHeight(380)
        layout.addWidget(split, 1)

        buttons = QHBoxLayout()
        self.rename_button = QPushButton("Rename...")
        self.rename_button.clicked.connect(lambda: self.rename())
        self.duplicate_button = QPushButton("Duplicate...")
        self.duplicate_button.clicked.connect(lambda: self.duplicate())
        self.delete_button = QPushButton("Delete")
        set_role(self.delete_button, "danger")
        self.delete_button.clicked.connect(lambda: self.delete())
        for button in (self.rename_button, self.duplicate_button, self.delete_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        set_role(self.message, "muted")
        layout.addWidget(self.message)
        #: Listing reads every template file: done on first show or search, not when
        #: Settings builds its pages (both Templates pages, on every open and Apply).
        self.filled = False

    def ensure_filled(self) -> None:
        if not self.filled:
            self.load()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self.ensure_filled()
        super().showEvent(event)

    # -- data ------------------------------------------------------------------------------

    def load(self, select: str | None = None) -> None:
        self.filled = True
        self.show_message("")
        try:
            found = self.api.raw("project.templates")
        except HubError as exc:
            self.show_message(f"Could not list the templates: {exc.message}", True)
            found = {"templates": []}
        if self.scope == "studio":
            self.folder = str(found.get("studio_folder") or "")
            wanted = {"studio"}
        else:
            self.folder = str(found.get("user_folder") or "")
            wanted = {"user", "builtin"}
        self.where.setText(f"Saved in {self.folder}" if self.folder else "")
        self.templates = [t for t in found.get("templates") or [] if t.get("origin") in wanted]
        self.table.setRowCount(0)
        for template in self.templates:
            row = self.table.rowCount()
            self.table.insertRow(row)
            name = QTableWidgetItem(template["name"])
            name.setData(Qt.ItemDataRole.UserRole, template["id"])
            name.setToolTip(template.get("source") or "Built into Tik Manager")
            self.table.setItem(row, 0, name)
            origin = _ORIGIN_TEXT.get(template.get("origin"), template.get("origin", ""))
            self.table.setItem(row, 1, QTableWidgetItem(origin))
            makes = QTableWidgetItem(template.get("summary", ""))
            makes.setToolTip(template.get("summary", ""))
            self.table.setItem(row, 2, makes)
        if not self.templates:
            self.show_message(
                "No templates here yet. Open a project and use Projects > Save as Template."
            )
        ids = [t["id"] for t in self.templates]
        target = select if select in ids else (ids[0] if ids else None)
        for row, template in enumerate(self.templates):
            if template["id"] == target:
                self.table.selectRow(row)
        self._show()

    def selected(self) -> dict[str, Any] | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.templates[rows[0].row()]

    def _show(self) -> None:
        template = self.selected()
        editable = bool(template and template.get("editable") == self.scope)
        self.rename_button.setEnabled(editable)
        self.delete_button.setEnabled(editable)
        self.duplicate_button.setEnabled(template is not None)
        if template is not None and template.get("origin") != "builtin" and not editable:
            self.rename_button.setToolTip("This file holds several TM4 structures.")
        self.tree.clear()
        if template is None:
            self.description.setText("")
            self.settings_text.setText("")
            return
        self.description.setText(template.get("description") or template.get("summary", ""))
        parents: list[QTreeWidgetItem] = []
        for row in template.get("preview") or []:
            detail = row.get("type") or ", ".join(row.get("categories") or [])
            item = QTreeWidgetItem([row["name"], detail])
            depth = int(row.get("depth", 0))
            parents = parents[:depth]
            if parents:
                parents[-1].addChild(item)
            else:
                self.tree.addTopLevelItem(item)
            if row.get("kind") == "subproject":
                parents.append(item)
        self.tree.expandAll()
        settings = template.get("settings") or {}
        lines = [f"{section}: {', '.join(sorted(keys))}" for section, keys in settings.items()]
        self.settings_text.setText(
            "Project settings it sets: " + "; ".join(lines)
            if lines
            else "Sets no project settings."
        )

    def show_message(self, text: str, problem: bool = False) -> None:
        self.message.setText(text)
        set_role(self.message, "danger" if problem else "muted")

    # -- actions ---------------------------------------------------------------------------

    def _run(self, method: str, **params: Any) -> dict[str, Any] | None:
        try:
            return self.api.raw(method, **params)
        except HubError as exc:
            self.show_message(exc.message, True)
            return None

    def rename(self, name: str | None = None, description: str | None = None) -> bool:
        template = self.selected()
        if template is None or template.get("editable") != self.scope:
            return False
        if name is None:
            dialog = FormDialog(self, "Rename Template", template["name"], action="Rename")
            dialog.add_text("name", "Name", template["name"])
            dialog.add_text("description", "Description", template.get("description", ""))
            dialog.validate = lambda d: "" if d.value("name").strip() else "Give it a name."
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            name, description = dialog.value("name").strip(), dialog.value("description")
        done = self._run(
            "templates.rename", source=template["source"], name=name, description=description
        )
        if done is None:
            return False
        self.load(done["template"]["id"])
        self.show_message(f"Renamed to {name}.")
        return True

    def duplicate(self, name: str | None = None, scope: str | None = None) -> bool:
        template = self.selected()
        if template is None:
            return False
        if name is None:
            dialog = FormDialog(self, "Duplicate Template", template["name"], action="Duplicate")
            dialog.add_text("name", "New name", f"{template['name']} copy")
            choices = [("Me", "user")]
            if self.scope == "studio" or self.api.raw("project.templates").get("studio_folder"):
                choices.append(("Studio", "studio"))
            dialog.add_choice("scope", "Save for", choices, self.scope)
            dialog.validate = lambda d: "" if d.value("name").strip() else "Give it a name."
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            name, scope = dialog.value("name").strip(), dialog.value("scope")
        source = template.get("source") or template["id"]
        done = self._run("templates.duplicate", source=source, name=name, scope=scope or "user")
        if done is None:
            return False
        where = "the studio" if (scope or "user") == "studio" else "you"
        self.load(done["template"]["id"])
        self.show_message(f"Saved a copy, {name}, for {where}.")
        return True

    def delete(self, ask: bool = True) -> bool:
        template = self.selected()
        if template is None or template.get("editable") != self.scope:
            return False
        if ask and not confirm(
            self,
            "Delete Template",
            f"Delete {template['name']}?",
            "New Project stops offering it. The file moves to .trash in its folder, so it "
            "can be put back.",
            action="Delete",
            danger=True,
        ):
            return False
        done = self._run("templates.delete", source=template["source"])
        if done is None:
            return False
        self.load()
        self.show_message(f"Deleted {template['name']} (moved to {done['trashed']}).")
        return True
