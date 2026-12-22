"""The Plugins view (TM5-110): every validator, extractor, ingestor and hook a studio has.

One row per plugin and scope: where it comes from (Tik Manager's own, the studio's, the
project's, the user's, an installed package), its version, the DCCs it runs in, and
whether a later scope replaces it. Plugins that did not load are listed under it with the
error and the traceback, never left out; a plugin that only loads inside its DCC says so.
"New Plugin..." writes a commented template into a plugin folder (``plugins.new``),
as ``tik plugins new`` does.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role

__all__ = ["NewPluginDialog", "PluginsDialog", "scope_text"]

COLUMNS = ["Kind", "Plugin", "Scope", "Version", "DCCs", "Notes"]
KINDS = ("validator", "extractor", "ingestor", "hook", "extension")
SCOPES = {
    "builtin": "Tik Manager",
    "package": "Installed package",
    "studio": "Studio",
    "project": "Project",
    "user": "User",
}
DCCS = ("*", "maya", "houdini", "nuke", "blender", "3dsmax")


def scope_text(scope: str) -> str:
    return SCOPES.get(scope, scope.title() or "Registered")


def label_text(plugin: dict[str, Any]) -> str:
    """``Studio naming  (naming_v2)``: the name only when the label does not say it."""
    label, name = str(plugin.get("label") or ""), str(plugin.get("name") or "")
    if not label or label.lower().replace(" ", "_") == name.lower():
        return label or name
    return f"{label}  ({name})"


def notes_text(plugin: dict[str, Any]) -> str:
    notes = []
    if plugin.get("replaced_by"):
        notes.append(f"replaced by the {scope_text(plugin['replaced_by']).lower()} one")
    if plugin.get("fast"):
        notes.append("runs after every save")
    if plugin.get("target") == "package":
        notes.append("checks the files")
    if plugin.get("kind") == "hook":
        notes.append(", ".join(plugin.get("records") or []) or "every record")
        if plugin.get("stage"):
            notes.append(str(plugin["stage"]).replace("_", " "))
    if plugin.get("kind") == "extension":
        notes.append(f"Tools > {plugin['menu']}" if plugin.get("menu") else "Tools menu")
    if plugin.get("optional"):
        notes.append("optional")
    return "; ".join(notes)


class PluginsDialog(QDialog):
    """``api`` is the hub's (a project open or not); ``background`` runs the calls."""

    def __init__(self, api: HubApi, background, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Plugins")
        self.resize(1080, 620)
        self.api = api
        self.background = background
        self.overview: dict[str, Any] = {"plugins": [], "errors": [], "folders": []}
        self.shown: list[dict[str, Any]] = []

        outer = QVBoxLayout(self)
        top = QHBoxLayout()
        self.header = QLabel("Loading the plugins...")
        set_role(self.header, "title")
        top.addWidget(self.header, 1)
        self.kind = QComboBox()
        self.kind.setObjectName("plugins_kind")
        self.kind.addItem("All kinds", "")
        for kind in KINDS:
            self.kind.addItem(kind.title() + "s", kind)
        self.kind.currentIndexChanged.connect(lambda _i: self.show_plugins())
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter")
        self.filter.textChanged.connect(lambda _t: self.show_plugins())
        self.new_button = QPushButton("New Plugin...")
        set_role(self.new_button, "primary")
        self.new_button.clicked.connect(self.new_plugin)
        for widget in (self.kind, self.filter, self.new_button):
            top.addWidget(widget)
        outer.addLayout(top)

        split = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("plugins_table")
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self.show_selected)
        split.addWidget(self.table)

        lower = QWidget()
        lower_layout = QHBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        self.detail = QPlainTextEdit()
        self.detail.setObjectName("plugins_detail")
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Pick a plugin to see where it comes from.")
        errors_box = QWidget()
        errors_layout = QVBoxLayout(errors_box)
        errors_layout.setContentsMargins(0, 0, 0, 0)
        self.errors_label = QLabel("Load errors")
        set_role(self.errors_label, "section")
        self.errors = QTableWidget(0, 3)
        self.errors.setObjectName("plugins_errors")
        self.errors.setHorizontalHeaderLabels(["Scope", "File", "Error"])
        self.errors.verticalHeader().hide()
        self.errors.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.errors.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.errors.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.errors.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.errors.itemSelectionChanged.connect(self.show_error)
        errors_layout.addWidget(self.errors_label)
        errors_layout.addWidget(self.errors, 1)
        lower_layout.addWidget(self.detail, 1)
        lower_layout.addWidget(errors_box, 1)
        split.addWidget(lower)
        split.setSizes([400, 220])
        outer.addWidget(split, 1)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        set_role(self.message, "muted")
        outer.addWidget(self.message)
        footer = QHBoxLayout()
        footer.addStretch(1)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(lambda: self.load())
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(refresh)
        footer.addWidget(close)
        outer.addLayout(footer)

    # -- calls -----------------------------------------------------------------------------

    def _call(self, method: str, done: Callable[[Any], None], **params: Any) -> None:
        params.setdefault("handle", self.api.handle)

        def failed(exc: BaseException) -> None:
            text = exc.message if isinstance(exc, HubError) else str(exc)
            self.message.setText(text)
            set_role(self.message, "danger")

        self.background.run(lambda: self.api.raw(method, **params), done, failed)

    def load(self, note: str = "") -> None:
        """Read the plugins again; ``note`` stays above the folders line once they land."""
        self._call("plugins.overview", lambda overview: self.show_overview(overview, note))

    # -- showing ---------------------------------------------------------------------------

    def show_overview(self, overview: dict[str, Any], note: str = "") -> None:
        self.overview = overview
        plugins = overview.get("plugins") or []
        problems = [e for e in overview.get("errors") or [] if not e.get("dcc_only")]
        text = f"{len(plugins)} plugins"
        if problems:
            text += f", {len(problems)} did not load"
        self.header.setText(text)
        folders = overview.get("folders") or []
        folders_text = "Folders: " + "; ".join(
            f"{scope_text(f['scope'])}: {f['path']}" + ("" if f.get("exists") else " (none)")
            for f in folders
        )
        self.message.setText(f"{note}\n{folders_text}" if note else folders_text)
        set_role(self.message, "" if note else "muted")
        self.show_plugins()
        self.show_errors()

    def show_plugins(self) -> None:
        kind = self.kind.currentData()
        needle = self.filter.text().strip().lower()
        self.shown = [
            p
            for p in self.overview.get("plugins") or []
            if (not kind or p["kind"] == kind)
            and (not needle or needle in f"{p['name']} {p['label']} {p['scope']}".lower())
        ]
        self.table.setRowCount(0)
        for plugin in self.shown:
            row = self.table.rowCount()
            self.table.insertRow(row)
            cells = [
                plugin["kind"].title(),
                label_text(plugin),
                scope_text(plugin["scope"]),
                str(plugin.get("version") or ""),
                "any" if plugin.get("dcc") == "*" else ", ".join(plugin.get("dccs") or []),
                notes_text(plugin),
            ]
            for column, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if plugin.get("replaced_by"):
                    item.setForeground(self.palette().placeholderText())
                self.table.setItem(row, column, item)

    def show_errors(self) -> None:
        errors = self.overview.get("errors") or []
        self.errors.setRowCount(0)
        for error in errors:
            row = self.errors.rowCount()
            self.errors.insertRow(row)
            message = error["message"]
            if error.get("dcc_only"):
                message = f"loads only inside the DCC ({error['dcc_only']})"
            for column, value in enumerate(
                (scope_text(error.get("scope") or ""), error["source"], message)
            ):
                item = QTableWidgetItem(value)
                if error.get("dcc_only"):
                    item.setForeground(self.palette().placeholderText())
                self.errors.setItem(row, column, item)
        problems = len([e for e in errors if not e.get("dcc_only")])
        self.errors_label.setText(f"Load errors ({problems})" if problems else "Load errors")
        set_role(self.errors_label, "danger" if problems else "section")

    def show_selected(self) -> None:
        rows = {i.row() for i in self.table.selectedItems()}
        if not rows:
            return
        plugin = self.shown[min(rows)]
        lines = [
            f"{plugin['label']} ({plugin['kind']} {plugin['name']}, version {plugin['version']})",
            "",
            plugin.get("description") or "No description.",
            "",
            f"Scope: {scope_text(plugin['scope'])}",
            f"DCCs: {'any' if plugin.get('dcc') == '*' else ', '.join(plugin.get('dccs') or [])}",
            f"From: {plugin.get('source')}",
            f"sha256: {plugin.get('sha256') or '-'}",
        ]
        if plugin.get("replaced_by"):
            lines.append(f"Replaced by the {scope_text(plugin['replaced_by']).lower()} one.")
        lines += ["", f"Try it: tik plugins test {plugin['name']} <scene>"]
        self.detail.setPlainText("\n".join(lines))

    def show_error(self) -> None:
        rows = {i.row() for i in self.errors.selectedItems()}
        if not rows:
            return
        error = (self.overview.get("errors") or [])[min(rows)]
        self.detail.setPlainText(
            f"{error['source']}\n\n{error['message']}\n\n{error.get('traceback') or ''}"
        )

    # -- new plugin ------------------------------------------------------------------------

    def new_plugin(self) -> None:
        dialog = NewPluginDialog(self.api.is_open, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        def done(result: dict[str, Any]) -> None:
            self.load(
                note=f"Wrote {result['path']}. Edit it, then try it with "
                f"tik plugins test {result['name']} <scene>."
            )

        self._call("plugins.new", done, **dialog.values())


class NewPluginDialog(QDialog):
    """Kind, name, DCC and scope of a new plugin."""

    def __init__(self, project_open: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("New Plugin")
        form = QFormLayout(self)
        self.kind = QComboBox()
        for kind in KINDS:
            if kind != "extension":  # no template yet: see docs/source/developers_guide/plugins.md
                self.kind.addItem(kind.title(), kind)
        self.name = QLineEdit()
        self.name.setPlaceholderText("my_check")
        self.dcc = QComboBox()
        for dcc in DCCS:
            self.dcc.addItem("Any DCC" if dcc == "*" else dcc, dcc)
        self.scope = QComboBox()
        for scope in ("user", "project", "studio"):
            if scope == "project" and not project_open:
                continue
            self.scope.addItem(scope_text(scope), scope)
        form.addRow("Kind", self.kind)
        form.addRow("Name", self.name)
        form.addRow("DCC", self.dcc)
        form.addRow("Folder", self.scope)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> dict[str, Any]:
        kind = self.kind.currentData()
        return {
            "kind": kind,
            "name": self.name.text().strip() or f"my_{kind}",
            "dcc": self.dcc.currentData(),
            "scope": self.scope.currentData(),
        }
