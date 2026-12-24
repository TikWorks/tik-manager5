"""Settings, as in Tik Manager 4: User, Project and Studio pages in one window.

The left side lists the pages: User (General, DCC Applications, Viewers), Project (Preview,
Scene Checks, Publishing, Categories, Publish Workflows, Metadata, Plugin Settings, Launch
Profiles, Production Tracker) for the open project, and Studio (the same, without the
workflows and the tracker) for the studio folder. Each value shows where it comes from: set
on this page, inherited from the studio, or the built-in default. Editing a value sets it on
this page; Reset drops this page's value so the inherited one applies again. Nothing is
written until Apply or OK, and Cancel throws the changes away, as in TM4 (decision 0011).
Publish Workflows is the exception: it works on files, at once.

The search field over the page list (TM5-178) narrows the list to the pages holding a
match, each with how many it holds, and narrows those pages to their matching rows. A
page whose own heading or help matches shows whole. Every word typed must match.

User settings that are the hub's own (theme, projects root, DCC executables) go to
``hub.json``; everything else goes through the engine (``settings.apply``): the user's
settings file, or one annotation per change on the project or studio record.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.dccs import (
    KNOWN_DCCS,
    DccResolver,
    display_name,
    executable_key,
    normalise_dcc,
    split_executable_key,
    version_in_path,
)
from tik_manager5_hub.settings import THEMES, HubSettings
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.category_publish import (
    CategoryPublishDialog,
    _SettingsForm,
    summary,
)
from tik_manager5_hub.views.dcc_icons import add_dcc_item
from tik_manager5_hub.views.form_fields import DictEditor, ListEditor, is_visible, number_box
from tik_manager5_hub.views.launch_profile import LaunchProfileDialog, profile_summary

__all__ = ["SettingsDialog"]

#: Scopes after each one, nearest first (what a page inherits from).
_ORDER = ("user", "project", "studio")
_SOURCE_TEXT = {"user": "You", "project": "Project", "studio": "Studio", "default": "Default"}
_METADATA_TYPES = (
    "string",
    "combo",
    "boolean",
    "integer",
    "float",
    "vector2Int",
    "vector2Float",
    "vector3Int",
    "vector3Float",
    "list",
    "dict",
)
PAGE_ROLE = Qt.ItemDataRole.UserRole + 1
LABEL_ROLE = Qt.ItemDataRole.UserRole + 2


def _words(text: str) -> list[str]:
    """A search, as the lower-case words that must all match."""
    return (text or "").lower().split()


def _matches(text: str, words: list[str]) -> bool:
    text = text.lower()
    return all(word in text for word in words)


def _page_text(page: QWidget) -> str:
    """Everything a page shows in words: labels, buttons, check boxes, the choice a combo
    shows, list, tree and table entries. What the person typed in a field, and what the
    page hides, are left out."""

    def shown(kind):
        return [w for w in page.findChildren(kind) if w.isVisibleTo(page)]

    parts: list[str] = []
    for label in shown(QLabel):
        parts.append(label.text())
    for button in shown(QAbstractButton):
        parts.append(button.text())
    for combo in shown(QComboBox):
        parts.append(combo.currentText())
    for box in shown(QGroupBox):
        parts.append(box.title())
    for listing in shown(QListWidget):
        parts.extend(listing.item(i).text() for i in range(listing.count()))
    for table in shown(QTableWidget):
        for column in range(table.columnCount()):
            header = table.horizontalHeaderItem(column)
            parts.append(header.text() if header else "")
            for row in range(table.rowCount()):
                cell = table.item(row, column)
                parts.append(cell.text() if cell else "")
    for tree in shown(QTreeWidget):
        stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            parts.extend(item.text(c) for c in range(tree.columnCount()))
            stack.extend(item.child(i) for i in range(item.childCount()))
    return " ".join(parts)


def inherited(item: dict[str, Any], scope: str) -> tuple[Any, str]:
    """What ``scope`` sees from the scopes past it, and where from."""
    scopes = item.get("scopes") or {}
    for later in _ORDER[_ORDER.index(scope) + 1 :]:
        if later in scopes:
            return scopes[later], later
    return item.get("default"), "default"


def managed_by(resolved: dict[str, Any], scope: str) -> str:
    """Who may change a scope's pages, on those this person may not."""
    who = ", ".join(((resolved.get("managed_by") or {}).get(scope) or [])[:3])
    return "Managed by {}: read-only for you.".format(who or "the studio's admins")


# Editors -----------------------------------------------------------------------------------
class _Editor(QWidget):
    """One value, edited with the widget its type calls for."""

    changed = Signal()

    def __init__(self, definition: dict[str, Any], parent=None):
        super().__init__(parent)
        self.definition = dict(definition)
        self.type = definition.get("type", "string")
        self.choices = list(definition.get("choices") or [])
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.widgets: list[QWidget] = []
        kind = self.type
        if kind == "boolean":
            box = QCheckBox()
            box.toggled.connect(self.changed)
            self.widgets = [box]
        elif kind == "combo":
            combo = QComboBox()
            for choice in self.choices:
                combo.addItem(str(choice), choice)
            combo.currentIndexChanged.connect(self.changed)
            self.widgets = [combo]
        elif kind in ("integer", "float"):
            self.widgets = [self._number(kind == "integer")]
        elif kind.startswith("vector"):
            size, whole = int(kind[6]), kind.endswith("Int")
            self.widgets = [self._number(whole) for _ in range(size)]
        elif kind in ("list", "dict"):
            # TM5-165: lists and objects get editors of their own, never a JSON line.
            holder = ListEditor if kind == "list" else DictEditor
            editor = holder(self.definition.get("placeholder", ""))
            editor.changed.connect(self.changed)
            self.widgets = [editor]
        else:
            edit = QLineEdit()
            edit.setPlaceholderText(self.definition.get("placeholder", ""))
            edit.textEdited.connect(self.changed)
            self.widgets = [edit]
        for i, widget in enumerate(self.widgets):
            if i and kind.startswith("vector"):
                cross = QLabel("x")
                set_role(cross, "muted")
                row.addWidget(cross)
            row.addWidget(widget, 1)
        if kind in ("path", "file"):
            browse = QPushButton("Browse...")
            browse.clicked.connect(self._browse)
            row.addWidget(browse)

    def _number(self, whole: bool) -> QWidget:
        # Kept to the key's min, max and decimals (TM5-165).
        box = number_box(self.definition, whole)
        box.valueChanged.connect(self.changed)
        return box

    def _browse(self) -> None:
        edit = self.widgets[0]
        if self.type == "path":
            found = QFileDialog.getExistingDirectory(self, "Choose a folder", edit.text())
        else:
            found, _ = QFileDialog.getOpenFileName(self, "Choose the program", edit.text())
        if found:
            edit.setText(os.path.normpath(found))
            self.changed.emit()

    def set_value(self, value: Any) -> None:
        for widget in self.widgets:
            widget.blockSignals(True)
        try:
            kind = self.type
            if kind == "boolean":
                self.widgets[0].setChecked(bool(value))
            elif kind == "combo":
                index = self.widgets[0].findData(value)
                self.widgets[0].setCurrentIndex(max(index, 0))
            elif kind in ("integer", "float"):
                self.widgets[0].setValue(value if isinstance(value, (int, float)) else 0)
            elif kind.startswith("vector"):
                values = list(value) if isinstance(value, (list, tuple)) else []
                for i, widget in enumerate(self.widgets):
                    widget.setValue(values[i] if i < len(values) else 0)
            elif kind in ("list", "dict"):
                self.widgets[0].set_value(value)
            else:
                self.widgets[0].setText("" if value is None else str(value))
        finally:
            for widget in self.widgets:
                widget.blockSignals(False)

    def value(self) -> Any:
        kind = self.type
        if kind == "boolean":
            return self.widgets[0].isChecked()
        if kind == "combo":
            return self.widgets[0].currentData()
        if kind in ("integer", "float"):
            return self.widgets[0].value()
        if kind.startswith("vector"):
            return [w.value() for w in self.widgets]
        if kind in ("list", "dict"):
            return self.widgets[0].value()
        return self.widgets[0].text().strip()


class _Badge(QLabel):
    """Where a value comes from: Set here, Studio, Default... and unsaved changes. Amber
    for a change not applied yet, cyan for set here, grey for inherited (TM5-173: gold
    means promoted and green live, everywhere)."""

    def show_source(self, source: str, *, here: bool, pending: bool = False) -> None:
        if pending:
            self.setText("Changed")
            set_role(self, "badge-warning")
        elif here:
            self.setText("Set here")
            set_role(self, "badge")
        elif source == "default":
            self.setText("Default")
            set_role(self, "muted")
        else:
            self.setText(f"From {_SOURCE_TEXT.get(source, source)}")
            set_role(self, "badge-muted")


# Pages -------------------------------------------------------------------------------------
class _Page(QScrollArea):
    def __init__(self, title: str, help_text: str = "", where: str = ""):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        self.setWidget(body)
        self.layout_ = QVBoxLayout(body)
        self.layout_.setContentsMargins(22, 18, 22, 18)
        self.layout_.setSpacing(10)
        heading = QLabel(title)
        set_role(heading, "title")
        self.layout_.addWidget(heading)
        for text, role in ((where, "mono"), (help_text, "muted")):
            if text:
                label = QLabel(text)
                label.setWordWrap(True)
                set_role(label, role)
                self.layout_.addWidget(label)
        self.layout_.addSpacing(4)
        #: The page's own words: when they match a search, the page shows whole.
        self.own_text = f"{title} {help_text}"
        #: key -> (the words a search matches, the widgets that show the row).
        self.search_rows: dict[str, tuple[str, list[QWidget]]] = {}
        #: The rows a search is showing; None shows every row.
        self.search_hits: set[str] | None = None
        #: A page that reads the sidecar fills itself here on first show or search, not
        #: when the dialog is built (every open and every Apply); None: filled already.
        self.fill_later: Callable[[], None] | None = None

    def ensure_filled(self) -> None:
        fill, self.fill_later = self.fill_later, None
        if fill is not None:
            fill()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self.ensure_filled()
        super().showEvent(event)

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self.layout_.addWidget(widget, stretch)

    def finish(self) -> None:
        self.layout_.addStretch(1)

    def add_search_row(self, key: str, text: str, *widgets: QWidget) -> None:
        """Let a search show or hide one row of the page."""
        self.search_rows[key] = (f"{text} {key.replace('_', ' ')}", list(widgets))

    def apply_search(self, words: list[str]) -> int:
        """Narrow the page to the rows matching every word; returns how many matches the
        page holds (0: none). No words, or a match on the page's own heading or help,
        shows the page whole."""
        if words:
            self.ensure_filled()  # a search sees the rows of a page not shown yet
        if not words or _matches(self.own_text, words):
            self.search_hits = None
            self.show_search_rows()
            return max(len(self.reachable(set(self.search_rows))), 1) if words else 0
        hits = self.reachable(
            {key for key, (text, _w) in self.search_rows.items() if _matches(text, words)}
        )
        self.search_hits = hits or None
        self.show_search_rows()
        if hits:
            return len(hits)
        return 1 if _matches(_page_text(self), words) else 0

    def reachable(self, keys: set[str]) -> set[str]:
        """The keys among ``keys`` the page can show now."""
        return keys

    def show_search_rows(self) -> None:
        for key, (_text, widgets) in self.search_rows.items():
            shown = self.search_hits is None or key in self.search_hits
            for widget in widgets:
                widget.setVisible(shown)


class _PluginsPage(_Page):
    """Plugin Settings at one scope (TM5-169): pick a validator or extractor, set its
    values for every publish of the studio or the project. Empty fields inherit (the
    placeholder shows what), and a setting bound to metadata says which key it follows."""

    def __init__(self, dialog: SettingsDialog, scope: str, section: dict, items: dict, where=""):
        super().__init__(section["label"], section.get("help", ""), where)
        self.dialog, self.scope, self.section = dialog, scope, section["name"]
        self.items = {k: v for (s, k), v in items.items() if s == self.section}
        self.catalog_plugins: list[dict[str, Any]] = []
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        self.plugins = QListWidget()
        self.plugins.setMinimumWidth(220)
        self.plugins.currentItemChanged.connect(lambda _c, _p: self._show())
        row.addWidget(self.plugins)
        self.form = _SettingsForm()
        row.addWidget(self.form, 1)
        self.add(body, 1)
        self.shown: str | None = None
        self.loaded = False

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        self.load()

    def load(self) -> None:
        """List the catalog's plugins that have settings (read once, when first shown)."""
        if self.loaded:
            return
        self.loaded = True
        catalog = self.dialog.catalog() or {}
        self.catalog_plugins = [
            p for p in catalog.get("plugins") or [] if p.get("settings") and p["kind"] != "action"
        ]
        for plugin in self.catalog_plugins:
            set_here = self.scope in (self.items.get(plugin["name"], {}).get("scopes") or {})
            text = f"{plugin['label']}  ·  {plugin['kind']}" + ("  ·  set" if set_here else "")
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, plugin["name"])
            self.plugins.addItem(item)
        if self.plugins.count():
            self.plugins.setCurrentRow(0)

    def select(self, name: str) -> None:
        self.load()
        for row in range(self.plugins.count()):
            if self.plugins.item(row).data(Qt.ItemDataRole.UserRole) == name:
                self.plugins.setCurrentRow(row)

    def _values(self, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """(this scope's values, what it inherits) for one plugin."""
        item = self.items.get(name, {"scopes": {}, "default": None})
        pending = self.dialog.pending_value(self.scope, self.section, name)
        here = (item.get("scopes") or {}).get(self.scope) or {}
        if pending is not _NOTHING:
            here = pending or {}
        return dict(here), dict(inherited(item, self.scope)[0] or {})

    def _show(self) -> None:
        current = self.plugins.currentItem()
        name = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.shown = name
        plugin = next((p for p in self.catalog_plugins if p["name"] == name), None)
        if plugin is None:
            self.form.show_plugin(None, None, {})
            return
        here, above = self._values(name)
        spec = {
            "name": name,
            "label": plugin["label"],
            "settings": _deep_copy(plugin.get("settings") or {}),
        }
        _inherit(spec["settings"], above)
        self.form.show_plugin(spec, None, here)
        for editor, _spec in self.form.editors.values():
            if isinstance(editor, QComboBox):
                editor.currentIndexChanged.connect(lambda _i: self._edited())
            else:
                editor.editingFinished.connect(self._edited)

    def _edited(self) -> None:
        if self.shown is None:
            return
        values = self.form.values()
        self.dialog.stage(self.scope, self.section, self.shown, values or None)


def _deep_copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _deep_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep_copy(v) for v in value]
    return value


def _inherit(schema: dict[str, Any], values: dict[str, Any]) -> None:
    """Show inherited ``values`` (the studio's, on the project page) as the defaults, and
    a bound setting's metadata key in its tooltip."""
    for key, spec in schema.items():
        if "group" in spec:
            _inherit(spec["group"], values.get(key) or {})
            continue
        if key in values:
            spec["default"] = values[key]
        if spec.get("from_metadata"):
            spec["source"] = f"follows {spec['from_metadata']} metadata"


def _unused_here(definition: dict[str, Any], dcc: str | None) -> str:
    """Why the attached DCC ignores this key, or "" when it uses it (or none is attached)."""
    users = [str(d) for d in definition.get("dccs") or []]
    if not dcc or not users or normalise_dcc(dcc) in {normalise_dcc(u) for u in users}:
        return ""
    names = ", ".join(display_name(u) for u in users)
    return f"{display_name(dcc)} does not use this; only {names} does."


class _KeysPage(_Page):
    """A section's fixed keys at one scope (Preview, General, Viewers)."""

    def __init__(self, dialog: SettingsDialog, scope: str, section: dict, items: dict, where=""):
        super().__init__(section["label"], section.get("help", ""), where)
        self.dialog, self.scope, self.section = dialog, scope, section["name"]
        self.rows: dict[str, tuple[_Editor, _Badge, QPushButton, dict]] = {}
        self.labels: dict[str, QLabel] = {}
        self.definitions: dict[str, dict[str, Any]] = {}
        grid_holder = QWidget()
        grid = QGridLayout(grid_holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for row, definition in enumerate(section["keys"]):
            item = items.get((self.section, definition["key"]))
            if item is None:
                continue
            label = QLabel(definition["label"])
            if definition.get("help"):
                label.setToolTip(definition["help"])
            editor = _Editor(definition)
            editor.setToolTip(definition.get("help", ""))
            unused = _unused_here(definition, dialog.attached_dcc())
            if definition.get("dccs"):
                users = ", ".join(display_name(d) for d in definition["dccs"])
                label.setText(f"{definition['label']}  ·  {users} only")
            if unused:
                # A key the attached DCC does not use (TM5-152): greyed, still editable
                # for the DCCs that do.
                set_role(label, "muted")
                editor.setProperty("unused", True)
                label.setToolTip(f"{unused} {definition.get('help', '')}".strip())
            badge = _Badge()
            reset = QPushButton("Reset")
            set_role(reset, "small")
            reset.setToolTip("Drop the value set here; the inherited one applies again.")
            self.labels[definition["key"]] = label
            self.definitions[definition["key"]] = definition
            grid.addWidget(label, row, 0)
            grid.addWidget(editor, row, 1)
            grid.addWidget(badge, row, 2)
            grid.addWidget(reset, row, 3)
            key = definition["key"]
            editor.changed.connect(lambda k=key: self._edited(k))
            reset.clicked.connect(lambda _=False, k=key: self._reset(k))
            self.rows[key] = (editor, badge, reset, item)
            self.add_search_row(
                key, f"{definition['label']} {definition.get('help', '')}", label, editor, badge
            )
            self.show_key(key)
        self.add(grid_holder)
        self.finish()
        self.update_visibility()

    def update_visibility(self) -> None:
        """Show a key only while the keys its ``visible_if`` names hold what it wants
        (TM4's ``disables``): codec and CRF only for a converted video, the viewport
        options only when the playblast does not keep the artist's viewport. A search
        shows only the keys it matched (TM5-178)."""
        usable = self.reachable(set(self.rows))
        for key, (editor, badge, reset, _item) in self.rows.items():
            shown = key in usable and (self.search_hits is None or key in self.search_hits)
            self.labels[key].setVisible(shown)
            editor.setVisible(shown)
            badge.setVisible(shown)
            reset.setVisible(shown and self._here(key))

    def reachable(self, keys: set[str]) -> set[str]:
        """A key hidden by its ``visible_if`` stays hidden while searching, too."""
        values = {key: row[0].value() for key, row in self.rows.items()}
        return {
            key
            for key in keys
            if key not in self.rows or is_visible(self.definitions[key].get("visible_if"), values)
        }

    def show_search_rows(self) -> None:
        if hasattr(self, "labels"):  # still building
            self.update_visibility()
        for key, (_text, widgets) in self.search_rows.items():
            if key in self.rows:
                continue
            shown = self.search_hits is None or key in self.search_hits
            for widget in widgets:
                widget.setVisible(shown)

    def _here(self, key: str) -> bool:
        """True when this page sets ``key`` (or will, once applied)."""
        pending = self.dialog.pending_value(self.scope, self.section, key)
        if pending is not _NOTHING:
            return pending is not None
        return self.scope in (self.rows[key][3].get("scopes") or {})

    def show_key(self, key: str) -> None:
        editor, badge, reset, item = self.rows[key]
        pending = self.dialog.pending_value(self.scope, self.section, key)
        scopes = item.get("scopes") or {}
        if pending is not _NOTHING:
            here = pending is not None
            value = pending if here else inherited(item, self.scope)[0]
            badge.show_source("", here=here, pending=True)
        else:
            here = self.scope in scopes
            value = scopes[self.scope] if here else inherited(item, self.scope)[0]
            badge.show_source(inherited(item, self.scope)[1], here=here)
        editor.set_value(value)
        reset.setVisible(here)

    def _edited(self, key: str) -> None:
        editor = self.rows[key][0]
        value = editor.value()
        if (self.section, key) == ("projects", "bookmarks"):
            value = self.dialog.with_project_ids(value)
        self.dialog.stage(self.scope, self.section, key, value)
        self.show_key(key)
        self.update_visibility()

    def _reset(self, key: str) -> None:
        self.dialog.stage(self.scope, self.section, key, None)
        self.show_key(key)
        self.update_visibility()


class _DefinitionsPage(_Page):
    """A definitions section at one scope: categories, metadata keys or launch profiles,
    one row each."""

    def __init__(self, dialog: SettingsDialog, scope: str, section: dict, items: dict, where=""):
        super().__init__(section["label"], section.get("help", ""), where)
        self.dialog, self.scope, self.section = dialog, scope, section["name"]
        self.items = {k: v for (s, k), v in items.items() if s == self.section}
        self.categories = self.section == "categories"
        self.launch = self.section == "launch"
        columns = (
            ["Name", "Type", "Ticked by default", "Archived", "Publish", "From", ""]
            if self.categories
            else ["Profile", "DCC", "Version", "Environment", "From", ""]
            if self.launch
            else ["Key", "Type", "Default", "Choices", "Range", "From", ""]
        )
        self.table = QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        if not self.categories:
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(360)
        self.add(self.table, 1)
        add_row = QHBoxLayout()
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText(
            "New category, e.g. Groom"
            if self.categories
            else "New profile, e.g. maya or maya_2025"
            if self.launch
            else "New key, e.g. shot_code"
        )
        self.new_name.returnPressed.connect(self._add)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        add_row.addWidget(self.new_name, 1)
        add_row.addWidget(add)
        holder = QWidget()
        holder.setLayout(add_row)
        self.add(holder)
        self.problem = QLabel("")
        set_role(self.problem, "danger")
        self.problem.hide()
        self.add(self.problem)
        self.refresh_rows()

    def _shown(self, key: str) -> tuple[Any, bool, str, bool]:
        """(value, set here, inherited source, pending) for one row."""
        item = self.items.get(key, {"scopes": {}, "default": None})
        pending = self.dialog.pending_value(self.scope, self.section, key)
        source = inherited(item, self.scope)[1]
        if pending is not _NOTHING:
            here = pending is not None
            return (pending if here else inherited(item, self.scope)[0]), here, source, True
        scopes = item.get("scopes") or {}
        here = self.scope in scopes
        return (scopes[self.scope] if here else inherited(item, self.scope)[0]), here, source, False

    def apply_search(self, words: list[str]) -> int:
        """Narrow the table to the rows whose name or shown values match every word."""
        whole = not words or _matches(self.own_text, words)
        hits = 0
        for row in range(self.table.rowCount()):
            texts = [self.table.item(row, 0).text().replace("_", " ")]
            for column in range(1, self.table.columnCount()):
                cell = self.table.cellWidget(row, column)
                if isinstance(cell, QComboBox):
                    texts.append(cell.currentText())
                elif isinstance(cell, (QLineEdit, QPushButton)):
                    texts.append(cell.text())
            matched = whole or _matches(" ".join(texts), words)
            self.table.setRowHidden(row, not matched)
            hits += matched
        if not words:
            return 0
        return max(hits, 1) if whole else hits

    def refresh_rows(self) -> None:
        keys = list(self.items)
        keys += [
            k
            for (scope, section, k) in self.dialog.pending
            if scope == self.scope and section == self.section and k not in keys
        ]
        self.table.setRowCount(0)
        for key in keys:
            value, here, source, pending = self._shown(key)
            if value is None:
                continue
            self._add_row(key, value, here, source, pending)
        self.apply_search(_words(self.dialog.search.text()) if self.dialog.searching() else [])

    def _add_row(self, key: str, value: dict, here: bool, source: str, pending: bool) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        name = QTableWidgetItem(key)
        name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        self.table.setItem(row, 0, name)
        if self.categories:
            kind = QComboBox()
            for text, data in (("Any task", ""), ("Asset tasks", "asset"), ("Shot tasks", "shot")):
                kind.addItem(text, data)
            kind.setCurrentIndex(max(kind.findData(value.get("type", "")), 0))
            ticked = QCheckBox()
            ticked.setChecked(bool(value.get("ticked", True)))
            ticked.setToolTip("New Task starts with this category ticked, in tasks of its type.")
            archived = QCheckBox()
            archived.setChecked(bool(value.get("archived")))
            ticked.setHidden(archived.isChecked())  # New Task does not offer it at all
            archived.toggled.connect(ticked.setHidden)
            ticked.toggled.connect(lambda _on, k=key: self._edited(k))
            kind.currentIndexChanged.connect(lambda _i, k=key: self._edited(k))
            archived.toggled.connect(lambda _on, k=key: self._edited(k))
            self.table.setCellWidget(row, 1, kind)
            self.table.setCellWidget(row, 2, _centered(ticked))
            self.table.setCellWidget(row, 3, _centered(archived))
            publish = QPushButton(summary(value))
            set_role(publish, "small")
            publish.setToolTip("The validations and extracts a publish of this category runs.")
            publish.clicked.connect(lambda _=False, k=key: self.edit_publish(k))
            self.table.setCellWidget(row, 4, publish)
            widgets: list[QWidget] = [kind, ticked, archived]
        elif self.launch:
            dcc = QComboBox()
            for dcc_id in KNOWN_DCCS:
                add_dcc_item(dcc, dcc_id)
            dcc.setCurrentIndex(max(dcc.findData(value.get("dcc", "")), 0))
            version = QLineEdit(str(value.get("version") or ""))
            version.setPlaceholderText("any; 2025, 2025.* or >=20.5,<21")
            version.setToolTip(
                "The version this DCC must be. The hub picks the executable with it and the "
                "scene checks compare the running DCC with it; a version the task's metadata "
                "pins (dcc_versions) wins over it."
            )
            dcc.currentIndexChanged.connect(lambda _i, k=key: self._edited(k))
            version.editingFinished.connect(lambda k=key: self._edited(k))
            more = QPushButton(profile_summary(value))
            set_role(more, "small")
            more.setToolTip("The environment, extra paths and arguments the DCC starts with.")
            more.clicked.connect(lambda _=False, k=key: self.edit_profile(k))
            self.table.setCellWidget(row, 1, dcc)
            self.table.setCellWidget(row, 2, version)
            self.table.setCellWidget(row, 3, more)
            widgets = [dcc, version]
        else:
            kind = QComboBox()
            for t in _METADATA_TYPES:
                kind.addItem(t, t)
            kind.setCurrentIndex(max(kind.findData(value.get("type", "string")), 0))
            default = QLineEdit(_text(value.get("default"), value.get("type", "")))
            choices = QLineEdit(", ".join(value.get("enum") or []))
            choices.setPlaceholderText("combo choices")
            kind.currentIndexChanged.connect(lambda _i, k=key: self._edited(k))
            default.editingFinished.connect(lambda k=key: self._edited(k))
            choices.editingFinished.connect(lambda k=key: self._edited(k))
            self.table.setCellWidget(row, 1, kind)
            self.table.setCellWidget(row, 2, default)
            self.table.setCellWidget(row, 3, choices)
            # The number range a value must keep to (TM5-165): "0..51", "1..", "..100".
            limits = QLineEdit(_range_text(value))
            limits.setPlaceholderText("min..max")
            limits.setToolTip("The smallest and largest number allowed, as min..max.")
            limits.setMaximumWidth(110)
            limits.editingFinished.connect(lambda k=key: self._edited(k))
            self.table.setCellWidget(row, 4, limits)
            widgets = [kind, default, choices, limits]
        name.setData(Qt.ItemDataRole.UserRole, widgets)
        # What the row does not edit (a category's validations and extracts) is kept.
        name.setData(Qt.ItemDataRole.UserRole + 1, dict(value))
        badge = _Badge()
        badge.show_source(source, here=here, pending=pending)
        self.table.setCellWidget(row, self.table.columnCount() - 2, _centered(badge))
        reset = QPushButton("Reset")
        set_role(reset, "small")
        reset.setToolTip("Drop this page's definition; the inherited one (if any) applies.")
        reset.clicked.connect(lambda _=False, k=key: self._reset(k))
        # The table shows the widgets it holds, so the button sits in a holder it can hide in.
        self.table.setCellWidget(row, self.table.columnCount() - 1, _centered(reset))
        reset.setVisible(here)

    def edit_publish(self, key: str, exec_dialog: bool = True) -> CategoryPublishDialog | None:
        """Open the category's publish editor; OK stages the new definition."""
        row = self._row_of(key)
        catalog = self.dialog.catalog()
        if row < 0 or catalog is None:
            return None
        current = self._value_of(key) or {}
        dialog = CategoryPublishDialog(
            key,
            current,
            catalog,
            parent=self,
            api=self.dialog.api,
            background=self.dialog.background,
            no_advanced=self._no_advanced(key),
        )
        dialog.advanced_changed.connect(self.dialog.workflows_changed)
        if exec_dialog and dialog.exec() == QDialog.DialogCode.Accepted:
            self.publish_edited(key, dialog.value())
        return dialog

    def _no_advanced(self, key: str) -> str:
        """Why this page's lists are not the ones the open project publishes with."""
        if self.scope == "project":
            return ""
        pending = self.dialog.pending_value("project", self.section, key)
        own = "project" in (self.items.get(key, {}).get("scopes") or {})
        if not own and (pending is _NOTHING or pending is None):
            return ""
        return (
            "The project has its own version of this category. Open it from the project's "
            "Categories page."
        )

    def edit_profile(self, key: str, exec_dialog: bool = True) -> LaunchProfileDialog | None:
        """Open a launch profile's environment editor; OK stages the new profile."""
        row = self._row_of(key)
        if row < 0:
            return None
        dialog = LaunchProfileDialog(key, self._value_of(key) or {}, parent=self)
        if exec_dialog and dialog.exec() == QDialog.DialogCode.Accepted:
            self.profile_edited(key, dialog.value())
        return dialog

    def profile_edited(self, key: str, value: dict[str, Any]) -> None:
        row = self._row_of(key)
        self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole + 1, dict(value))
        self.table.cellWidget(row, 3).setText(profile_summary(value))
        self._edited(key)

    def publish_edited(self, key: str, value: dict[str, Any]) -> None:
        row = self._row_of(key)
        self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole + 1, dict(value))
        self.table.cellWidget(row, 4).setText(summary(value))
        self._edited(key)

    def _row_of(self, key: str) -> int:
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).text() == key:
                return row
        return -1

    def _value_of(self, key: str) -> dict[str, Any] | None:
        row = self._row_of(key)
        widgets = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if self.categories:
            kind, ticked, archived = widgets
            kept = dict(self.table.item(row, 0).data(Qt.ItemDataRole.UserRole + 1) or {})
            kept.update(type=kind.currentData(), archived=archived.isChecked())
            kept.pop("ticked", None)
            if not ticked.isChecked():  # as stored: ticked is what leaving it out means
                kept["ticked"] = False
            return kept
        if self.launch:
            from tik_manager5.core import settings as st

            dcc, version = widgets
            kept = dict(self.table.item(row, 0).data(Qt.ItemDataRole.UserRole + 1) or {})
            kept.update(dcc=dcc.currentData(), version=version.text().strip())
            try:
                return st.check_value("launch", key, kept, self.scope)
            except st.InvalidSetting as exc:
                self._show_problem(str(exc))
                return None
        kind, default, choices, limits = widgets
        enum = [c.strip() for c in choices.text().split(",") if c.strip()]
        value: dict[str, Any] = {"type": kind.currentData(), "default": None}
        if enum:
            value["enum"] = enum
        text = default.text().strip()
        from tik_manager5.core import forms
        from tik_manager5.core import metadata as md
        from tik_manager5.core import settings as st

        kept = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole + 1) or {}
        # Decimals, placeholder and required are kept as set (in a file or by a script).
        value.update({k: kept[k] for k in ("decimals", "placeholder", "required") if k in kept})
        try:
            value.update(_parse_range(limits.text()))
            rules = forms.rules_from({k: value[k] for k in md.RULE_FIELDS if k in value})
            if text:
                definitions = {
                    key: md.MetadataDefinition(key, value["type"], None, tuple(enum), rules)
                }
                value["default"] = md.parse_text(key, text, definitions)
            return st.check_value("metadata", key, value, self.scope)
        except (md.InvalidMetadata, st.InvalidSetting, forms.InvalidRules, ValueError) as exc:
            self._show_problem(str(exc))
            return None

    def _edited(self, key: str) -> None:
        value = self._value_of(key)
        if value is None:
            return
        self._show_problem("")
        shown, here, _source, _pending = self._shown(key)
        if value == shown and not here:
            return  # left a field without changing it: nothing to set here
        self.dialog.stage(self.scope, self.section, key, value)
        self._update_row(key)

    def _update_row(self, key: str) -> None:
        """Show a row's source again after an edit, keeping its editors (and focus)."""
        row = self._row_of(key)
        if row < 0:
            return
        _value, here, source, pending = self._shown(key)
        badge = self.table.cellWidget(row, self.table.columnCount() - 2).findChild(_Badge)
        badge.show_source(source, here=here, pending=pending)
        self.table.cellWidget(row, self.table.columnCount() - 1).findChild(QPushButton).setVisible(
            here
        )

    def _reset(self, key: str) -> None:
        self.dialog.stage(self.scope, self.section, key, None)
        self.refresh_rows()

    def _add(self) -> None:
        key = self.new_name.text().strip()
        if not key:
            return
        if self._row_of(key) >= 0:
            self._show_problem(f"{key} is already in the list.")
            return
        value = (
            {"type": "", "archived": False}
            if self.categories
            else {"dcc": normalise_dcc(key) or KNOWN_DCCS[0]}
            if self.launch
            else {"type": "string", "default": None}
        )
        self._show_problem("")
        self.dialog.stage(self.scope, self.section, key, value)
        self.new_name.clear()
        self.refresh_rows()

    def _show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))


class _DccPage(_Page):
    """DCC Applications: the executable the hub starts per DCC and version."""

    def __init__(self, dialog: SettingsDialog):
        super().__init__(
            "DCC Applications",
            "The program the hub starts to open a work version. A version-specific path is "
            "used for scenes saved by that version; a path with no version is used for any. "
            "Detect fills in what is installed on this machine.",
        )
        self.dialog = dialog
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["DCC", "Version", "Executable", ""])
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(300)
        self.add(self.table, 1)
        buttons = QHBoxLayout()
        detect = QPushButton("Detect installed")
        detect.clicked.connect(self.detect)
        add = QPushButton("Add")
        add.clicked.connect(lambda: self._add_row("maya", "", ""))
        remove = QPushButton("Remove")
        remove.clicked.connect(self._remove)
        for button in (detect, add, remove):
            buttons.addWidget(button)
        buttons.addStretch(1)
        holder = QWidget()
        holder.setLayout(buttons)
        self.add(holder)
        self.note = QLabel("")
        set_role(self.note, "muted")
        self.add(self.note)
        for key, path in sorted(dialog.hub.dcc_executables.items()):
            name, version = split_executable_key(key)
            self._add_row(name, version, path)

    def _add_row(self, dcc: str, version: str, path: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        combo = QComboBox()
        combo.setEditable(True)
        for name in KNOWN_DCCS:
            add_dcc_item(combo, name)
        index = combo.findData(dcc)
        if index >= 0:
            combo.setCurrentIndex(index)
        else:
            combo.setEditText(dcc)
        version_edit = QLineEdit(version)
        version_edit.setPlaceholderText("any")
        path_edit = QLineEdit(path)
        browse = QPushButton("Browse...")
        set_role(browse, "small")

        def pick():
            found, _ = QFileDialog.getOpenFileName(self, "Choose the program", path_edit.text())
            if found:
                path_edit.setText(os.path.normpath(found))
                self.dialog.dccs_changed()

        browse.clicked.connect(pick)
        combo.currentIndexChanged.connect(lambda _i: self.dialog.dccs_changed())
        version_edit.textEdited.connect(lambda _t: self.dialog.dccs_changed())
        path_edit.textEdited.connect(lambda _t: self.dialog.dccs_changed())
        self.table.setCellWidget(row, 0, combo)
        self.table.setCellWidget(row, 1, version_edit)
        self.table.setCellWidget(row, 2, path_edit)
        self.table.setCellWidget(row, 3, browse)

    def _remove(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            self.dialog.dccs_changed()

    def rows(self) -> list[tuple[str, str, str]]:
        """Every row as typed (dcc, version, path), in order, incomplete ones too."""
        out: list[tuple[str, str, str]] = []
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, 0)
            index = combo.findText(combo.currentText())
            dcc = combo.itemData(index) if index >= 0 else combo.currentText()
            version = self.table.cellWidget(row, 1).text()
            out.append((dcc, version, self.table.cellWidget(row, 2).text()))
        return out

    def executables(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, 0)
            index = combo.findText(combo.currentText())
            dcc = combo.itemData(index) if index >= 0 else combo.currentText().strip().lower()
            version = self.table.cellWidget(row, 1).text().strip()
            path = self.table.cellWidget(row, 2).text().strip()
            if dcc and path:
                out[executable_key(dcc, version)] = path
        return out

    def detect(self, resolver: DccResolver | None = None) -> int:
        """Add a row for every installed version not listed yet; returns how many."""
        resolver = resolver or DccResolver()
        have = {os.path.normcase(p) for p in self.executables().values()}
        added = 0
        for dcc in KNOWN_DCCS:
            for path in resolver.installed(dcc):
                if os.path.normcase(path) in have:
                    continue
                self._add_row(dcc, version_in_path(path), path)
                added += 1
        self.note.setText(
            f"Found {added} new install{'s' if added != 1 else ''}."
            if added
            else "Nothing new found in the usual install folders."
        )
        if added:
            self.dialog.dccs_changed()
        return added


class _GeneralPage(_KeysPage):
    """User > General: the hub's theme and projects root, then the engine's general keys."""

    def __init__(self, dialog: SettingsDialog, section: dict, items: dict, where: str):
        super().__init__(dialog, "user", section, items, where)
        grid_holder = QWidget()
        grid = QGridLayout(grid_holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setColumnStretch(1, 1)
        self.theme = QComboBox()
        for name in THEMES:
            self.theme.addItem(name.title(), name)
        self.theme.setCurrentIndex(max(self.theme.findData(dialog.hub.theme), 0))
        self.theme.currentIndexChanged.connect(lambda _i: dialog.hub_changed())
        # Empty inherits the studio's projects root for this OS (TM5-172).
        from tik_manager5.engine.settings import projects_root_key

        studio_root = (items.get(("projects", projects_root_key())) or {}).get("value") or ""
        self.projects_root = _Editor(
            {
                "type": "path",
                "placeholder": f"Empty: the studio's, {studio_root}"
                if studio_root
                else "Empty: the folder of the last project opened",
            }
        )
        self.projects_root.set_value(dialog.hub.projects_root)
        self.projects_root.changed.connect(dialog.hub_changed)
        grid.addWidget(QLabel("Theme"), 0, 0)
        grid.addWidget(self.theme, 0, 1)
        grid.addWidget(QLabel("Projects root"), 1, 0)
        grid.addWidget(self.projects_root, 1, 1)
        hint = QLabel("Set Project lists the projects in this folder.")
        set_role(hint, "muted")
        grid.addWidget(hint, 2, 1)
        self.plugin_dirs = QPlainTextEdit("\n".join(dialog.hub.plugin_dirs))
        self.plugin_dirs.setPlaceholderText("One folder per line")
        self.plugin_dirs.setFixedHeight(76)
        self.plugin_dirs.textChanged.connect(dialog.hub_changed)
        grid.addWidget(QLabel("Plugin folders"), 3, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.plugin_dirs, 3, 1)
        plugins_hint = QLabel(
            "Validators, extracts and ingests a DCC started from the hub loads, after the "
            "studio's (<studio folder>/plugins), the project's (.tik/plugins) and your own. "
            "TM4 plugin folders work unchanged."
        )
        plugins_hint.setWordWrap(True)
        set_role(plugins_hint, "muted")
        grid.addWidget(plugins_hint, 4, 1)
        self.layout_.insertWidget(self.layout_.count() - 2, grid_holder)
        labels = [grid.itemAtPosition(row, 0).widget() for row in (0, 1, 3)]
        self.add_search_row("hub_theme", "Theme light dark colours colors", labels[0], self.theme)
        self.add_search_row(
            "hub_projects_root",
            f"Projects root {hint.text()}",
            labels[1],
            self.projects_root,
            hint,
        )
        self.add_search_row(
            "hub_plugin_dirs",
            f"Plugin folders {plugins_hint.text()}",
            labels[2],
            self.plugin_dirs,
            plugins_hint,
        )

    def plugin_dirs_value(self) -> list[str]:
        lines = (line.strip() for line in self.plugin_dirs.toPlainText().splitlines())
        return [line for line in lines if line]


def _range_text(value: dict[str, Any]) -> str:
    low, high = value.get("min"), value.get("max")
    if low is None and high is None:
        return ""
    return (
        f"{'' if low is None else _number_text(low)}..{'' if high is None else _number_text(high)}"
    )


def _number_text(number: float) -> str:
    return str(int(number)) if float(number).is_integer() else str(number)


def _parse_range(text: str) -> dict[str, float]:
    """``"0..51"`` -> ``{"min": 0, "max": 51}``; either side may be empty."""
    text = text.strip()
    if not text:
        return {}
    low, sep, high = text.partition("..")
    if not sep:
        raise ValueError(f"Write the range as min..max, not {text}.")
    out: dict[str, float] = {}
    for name, part in (("min", low.strip()), ("max", high.strip())):
        if part:
            try:
                number = float(part)
            except ValueError:
                raise ValueError(f"{part} in the range is not a number.") from None
            out[name] = int(number) if number.is_integer() else number
    return out


def _centered(widget: QWidget) -> QWidget:
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(4, 0, 4, 0)
    row.addWidget(widget, 0, Qt.AlignmentFlag.AlignCenter)
    return holder


def _text(value: Any, kind: str) -> str:
    if value is None:
        return ""
    from tik_manager5.core import metadata as md

    return md.format_value(value, kind or None)


class _Nothing:
    def __repr__(self) -> str:
        return "<nothing>"


_NOTHING: Any = _Nothing()


# The window --------------------------------------------------------------------------------
class SettingsDialog(QDialog):
    """``api`` answers ``settings.*`` (the hub's own engine, or the DCC's); ``hub`` is the
    hub's own settings file. ``applied`` fires after every successful Apply."""

    applied = Signal()

    def __init__(
        self,
        api: HubApi,
        hub: HubSettings,
        *,
        on_hub_applied: Callable[[], None] | None = None,
        parent: QWidget | None = None,
        page: str = "",
        background=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setModal(True)
        self.resize(1120, 720)
        self.api = api
        self.hub = hub
        self.on_hub_applied = on_hub_applied
        #: Runs tracker calls off the UI thread (``workers.Background``); None runs inline.
        self.background = background
        self.tracker_page = None
        #: True once the project was linked, unlinked or synced with a tracker here.
        self.synced = False
        #: (scope, section, key) -> value (None unsets) waiting for Apply.
        self.pending: dict[tuple[str, str, str], Any] = {}
        self._hub_dirty = False
        self.resolved: dict[str, Any] = {}
        self.pages: dict[str, QWidget] = {}
        self._catalog: dict[str, Any] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 12)
        outer.setSpacing(10)
        split = QSplitter()
        self.nav = QTreeWidget()
        self.nav.setHeaderHidden(True)
        self.nav.setMinimumWidth(230)
        self.nav.currentItemChanged.connect(self._page_picked)
        nav_frame = QFrame()
        set_role(nav_frame, "panel")
        nav_layout = QVBoxLayout(nav_frame)
        nav_layout.setContentsMargins(8, 8, 8, 8)
        # TM5-178: find a setting without knowing its page.
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search settings...")
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Every word must match a setting's name or help. Ctrl+F")
        set_role(self.search, "filter")
        self.search.textChanged.connect(self.search_settings)
        nav_layout.addWidget(self.search)
        # Right under the field, where the eye is, with the list and the page hidden.
        self.no_match = QLabel("No settings match.")
        set_role(self.no_match, "muted")
        self.no_match.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.no_match.hide()
        nav_layout.addWidget(self.no_match)
        nav_layout.addWidget(self.nav)
        self.nothing = QWidget()  # takes the list's room while nothing matches
        self.nothing.hide()
        nav_layout.addWidget(self.nothing, 1)
        QShortcut(QKeySequence.StandardKey.Find, self, self._focus_search)
        self.search.installEventFilter(self)
        self.stack = QStackedWidget()
        body = QFrame()
        set_role(body, "panel")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.addWidget(self.stack)
        split.addWidget(nav_frame)
        split.addWidget(body)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 860])
        outer.addWidget(split, 1)

        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)
        footer = QHBoxLayout()
        self.summary = QLabel("")
        set_role(self.summary, "muted")
        footer.addWidget(self.summary, 1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button = QPushButton("Apply")
        self.apply_button.clicked.connect(self.apply)
        self.ok_button = QPushButton("OK")
        set_role(self.ok_button, "primary")
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self._ok)
        for button in (self.cancel_button, self.apply_button, self.ok_button):
            footer.addWidget(button)
        outer.addLayout(footer)

        self.reload(page)
        self.search.setFocus()

    # -- data ----------------------------------------------------------------------------

    def attached_dcc(self) -> str | None:
        """The DCC the hub was opened from, if any: its preview keys are the ones shown."""
        return (getattr(self.api, "dcc", None) or {}).get("name") or None

    def reload(self, page: str = "") -> None:
        """Read every setting again and rebuild the pages (pending changes are kept)."""
        try:
            self.resolved = self.api.raw("settings.get", handle=self.api.handle)
        except HubError as exc:
            self.show_problem(f"Could not read the settings: {exc.message}")
            self.resolved = {"sections": [], "items": [], "where": {}}
        for (scope, section, key), value in list(self.pending.items()):
            self.stage(scope, section, key, value)  # drops what is stored already
        self._build(page or self.current_page())

    def catalog(self) -> dict[str, Any] | None:
        """:meth:`read_catalog`; None, with the reason, when it cannot be read."""
        try:
            return self.read_catalog()
        except HubError as exc:
            self.show_problem(f"Could not list the publish plugins: {exc.message}")
            return None

    def read_catalog(self) -> dict[str, Any]:
        """``plugins.catalog``: what a category's publish can list and, as kind ``action``,
        what only a graph can run too. Read once for every page and window opened from here."""
        if self._catalog is None:
            self._catalog = self.api.raw("plugins.catalog", handle=self.api.handle, actions=True)
        return self._catalog

    def pending_value(self, scope: str, section: str, key: str) -> Any:
        return self.pending.get((scope, section, key), _NOTHING)

    def stage(self, scope: str, section: str, key: str, value: Any) -> None:
        """Note a change for Apply; a change back to what is stored drops it."""
        item = self._item(section, key)
        stored = (item or {}).get("scopes", {}).get(scope)
        if (value is None and scope not in (item or {}).get("scopes", {})) or (
            value is not None and value == stored
        ):
            self.pending.pop((scope, section, key), None)
        else:
            self.pending[(scope, section, key)] = value
        self._update_buttons()

    def with_project_ids(self, bookmarks: list[Any]) -> list[Any]:
        """A bookmark the hub has opened keeps its project's id beside the path, so the
        project is found again after a move (TM5-172)."""
        out: list[Any] = []
        for entry in bookmarks:
            if isinstance(entry, str):
                key = os.path.normcase(os.path.normpath(entry))
                project_id = self.hub.project_ids.get(key, "")
                entry = {"path": entry, "project_id": project_id} if project_id else entry
            out.append(entry)
        return out

    def hub_changed(self) -> None:
        self._hub_dirty = True
        self._update_buttons()

    def workflows_changed(self) -> None:
        """An advanced publish was saved or chosen in another window: a Publish Workflows
        page that was filled reads them again when it is shown next."""
        page = self.pages.get("project/workflows")
        if page is not None and page.fill_later is None:
            page.fill_later = page.refresh
            if page.isVisible():
                page.ensure_filled()

    def dccs_changed(self) -> None:
        self.hub_changed()

    def _item(self, section: str, key: str) -> dict[str, Any] | None:
        for item in self.resolved.get("items", []):
            if item["section"] == section and item["key"] == key:
                return item
        return None

    def _tracker_dirty(self) -> bool:
        return self.tracker_page is not None and self.tracker_page.has_changes

    def _update_buttons(self) -> None:
        if not hasattr(self, "apply_button"):
            return  # still building
        dirty = self._hub_dirty or self._tracker_dirty()
        count = len(self.pending) + (1 if dirty else 0)
        self.apply_button.setEnabled(count > 0)
        self.summary.setText(
            f"{len(self.pending) or ''} unsaved change{'s' if len(self.pending) != 1 else ''}"
            if self.pending
            else ("Unsaved changes" if dirty else "")
        )

    # -- pages ---------------------------------------------------------------------------

    def current_page(self) -> str:
        item = self.nav.currentItem()
        return item.data(0, PAGE_ROLE) if item is not None else ""

    def _hub_draft(self) -> dict[str, Any] | None:
        """The hub settings the pages show but Apply has not saved yet (None: none)."""
        if not self._hub_dirty or getattr(self, "dcc_page", None) is None:
            return None
        draft: dict[str, Any] = {"dcc_rows": self.dcc_page.rows()}
        general = self.pages.get("user/general")
        if isinstance(general, _GeneralPage):
            draft["theme"] = general.theme.currentData()
            draft["projects_root"] = general.projects_root.value()
            draft["plugin_dirs"] = general.plugin_dirs_value()
        return draft

    def _restore_hub_draft(self, draft: dict[str, Any]) -> None:
        """Show ``draft`` (``_hub_draft`` before a rebuild) on the rebuilt pages."""
        general = self.pages.get("user/general")
        if isinstance(general, _GeneralPage) and "theme" in draft:
            general.theme.setCurrentIndex(max(general.theme.findData(draft["theme"]), 0))
            general.projects_root.set_value(draft["projects_root"])
            general.plugin_dirs.setPlainText("\n".join(draft["plugin_dirs"]))
        self.dcc_page.table.setRowCount(0)
        for dcc, version, path in draft["dcc_rows"]:
            self.dcc_page._add_row(dcc, version, path)
        self._hub_dirty = True

    def _build(self, page: str) -> None:
        hub_draft = self._hub_draft()  # a rebuild keeps unsaved hub settings
        self.nav.blockSignals(True)
        self.nav.clear()
        while self.stack.count():
            widget = self.stack.widget(0)
            self.stack.removeWidget(widget)
            widget.deleteLater()
        self.pages = {}
        if not (self.resolved.get("where") or {}).get("project"):
            self.tracker_page = None
        where = self.resolved.get("where") or {}
        sections = {s["name"]: s for s in self.resolved.get("sections", [])}
        items = {(i["section"], i["key"]): i for i in self.resolved.get("items", [])}
        project = where.get("project")
        studio = where.get("studio")

        user = self._group("User", "")
        if "general" in sections:
            self._add_page(
                user,
                "user/general",
                "General",
                _GeneralPage(self, sections["general"], items, where.get("user", "")),
            )
        self.dcc_page = _DccPage(self)
        self._add_page(user, "user/dccs", "DCC Applications", self.dcc_page)
        if "viewers" in sections:
            self._add_page(
                user, "user/viewers", "Viewers", _KeysPage(self, "user", sections["viewers"], items)
            )
        if "local_cache" in sections:  # Localization (decision 0014)
            from tik_manager5_hub.views.localization_page import LocalizationPage

            self._add_page(
                user,
                "user/localization",
                sections["local_cache"]["label"],
                LocalizationPage(self, sections["local_cache"], items, where.get("user", "")),
            )
        from tik_manager5_hub.views.templates_page import TemplatesPage  # TM5-164

        self._add_page(user, "user/templates", "Templates", TemplatesPage(self.api, "user"))
        for name in ("updates", "help"):  # TM5-162
            if name in sections:
                self._add_page(
                    user,
                    f"user/{name}",
                    sections[name]["label"],
                    _KeysPage(self, "user", sections[name], items),
                )

        groups = (
            ("project", "Project", project["name"] if project else "", project is not None),
            ("studio", "Studio", studio["folder"] if studio else "", studio is not None),
        )
        for scope, label, detail, available in groups:
            short = os.path.basename(os.path.normpath(detail)) if scope == "studio" else detail
            if scope == "studio" and available and studio.get("exists") and studio.get("name"):
                short = studio["name"]
            group = self._group(label, short if available else "")
            if scope == "studio" and available:
                group.setToolTip(0, detail)
            if not available:
                hint = (
                    "Open a project to change its settings."
                    if scope == "project"
                    else "Pick a studio folder under User > General to share settings "
                    "between projects."
                )
                child = QTreeWidgetItem([hint])
                child.setFlags(Qt.ItemFlag.NoItemFlags)
                group.addChild(child)
                continue
            where_text = (
                f"Saved in {detail} for everyone in this project."
                if scope == "project"
                else f"Saved in {detail} for every project of the studio."
            )
            if scope == "studio":
                # The studio's identity first; its settings only once it is a studio (TM5-121).
                from tik_manager5_hub.views.studio_page import StudioPage

                self._add_page(group, "studio/studio", "Studio", StudioPage(self, studio))
                if not studio.get("exists"):
                    continue
                from tik_manager5_hub.views.people_page import PeoplePage, PluginApprovalPage

                self._add_page(group, "studio/people", "People", PeoplePage(self, studio))
                self._add_page(
                    group,
                    "studio/plugin-approval",
                    "Plugin approval",
                    PluginApprovalPage(self, studio),
                )
            if not (self.resolved.get("can_write") or {"project": True, "studio": True}).get(
                scope, True
            ):
                # Pages this person may not change are read-only, naming who can (TM5-124).
                where_text = f"{managed_by(self.resolved, scope)} {where_text}"
            for name in (
                "preview",
                "review",
                "checks",
                "publish",
                "categories",
                "metadata",
                "plugins",
                "launch",
                "localization",
                "updates",
                "help",
            ):
                section = sections.get(name)
                if section is None or scope not in section["scopes"]:
                    continue
                cls = _DefinitionsPage if section["definitions"] else _KeysPage
                if name == "plugins":
                    cls = _PluginsPage
                page_widget = cls(self, scope, section, items, where_text)
                if where_text.startswith("Managed by"):
                    page_widget.widget().setEnabled(False)
                self._add_page(group, f"{scope}/{name}", section["label"], page_widget)
                if scope == "project" and name == "categories":  # TM5-199
                    from tik_manager5_hub.views.workflows_page import WorkflowsPage

                    self._add_page(
                        group, "project/workflows", "Publish Workflows", WorkflowsPage(self)
                    )
            if scope == "project":
                self._add_tracker_page(group, where_text)
                from tik_manager5_hub.views.people_page import AccessPage

                self._add_page(group, "project/access", "Access", AccessPage(self))
            if scope == "studio":
                # TM5-172: everyone's defaults for the user's own settings, read live.
                for name in ("projects", "viewers"):
                    section = sections.get(name)
                    if section is not None and "studio" in section["scopes"]:
                        keys_page = _KeysPage(self, "studio", section, items, where_text)
                        if where_text.startswith("Managed by"):
                            keys_page.widget().setEnabled(False)
                        self._add_page(group, f"studio/{name}", section["label"], keys_page)
                self._add_page(
                    group, "studio/templates", "Templates", TemplatesPage(self.api, "studio")
                )
        if hub_draft is not None:
            self._restore_hub_draft(hub_draft)
        self.nav.expandAll()
        self.nav.blockSignals(False)
        self.select_page(page if page in self.pages else "user/general")
        if self.search.text().strip():
            self.search_settings(self.search.text())
        self._update_buttons()

    def _add_tracker_page(self, group: QTreeWidgetItem, where: str) -> None:
        from tik_manager5_hub.views.trackers import TrackerPage

        previous = self.tracker_page
        if previous is None:
            self.tracker_page = TrackerPage(self, where)
        else:  # a rebuild keeps what was picked and found
            draft = previous.draft()
            self.tracker_page = TrackerPage(
                self, where, previous.tracker, previous.found, previous.connected
            )
            self.tracker_page.restore(draft)
        self._add_page(group, "project/tracker", "Production Tracker", self.tracker_page)

    def _group(self, label: str, detail: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([f"{label}  ·  {detail}" if detail else label])
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        self.nav.addTopLevelItem(item)
        return item

    def _add_page(self, group: QTreeWidgetItem, name: str, label: str, page: QWidget) -> None:
        child = QTreeWidgetItem([label])
        child.setData(0, PAGE_ROLE, name)
        child.setData(0, LABEL_ROLE, label)
        group.addChild(child)
        self.stack.addWidget(page)
        self.pages[name] = page

    def select_page(self, name: str) -> None:
        for i in range(self.nav.topLevelItemCount()):
            group = self.nav.topLevelItem(i)
            for j in range(group.childCount()):
                child = group.child(j)
                if child.data(0, PAGE_ROLE) == name:
                    self.nav.setCurrentItem(child)
                    return

    def _page_picked(self, item: QTreeWidgetItem | None, _previous=None) -> None:
        name = item.data(0, PAGE_ROLE) if item is not None else None
        if name in self.pages:
            page = self.pages[name]
            fill = getattr(page, "ensure_filled", None)
            if fill is not None:
                fill()
            self.stack.setCurrentWidget(page)

    # -- searching -----------------------------------------------------------------------

    def search_settings(self, text: str) -> dict[str, int]:
        """Narrow the page list to the pages matching ``text`` and those pages to their
        matching rows; returns ``{page: matches}`` for the pages left (TM5-178). Empty
        text shows everything again, keeping the page picked."""
        words = _words(text)
        set_role(self.search, "filter-active" if words else "filter")
        found: dict[str, int] = {}
        for i in range(self.nav.topLevelItemCount()):
            group = self.nav.topLevelItem(i)
            group_shown = False
            for j in range(group.childCount()):
                child = group.child(j)
                name = child.data(0, PAGE_ROLE)
                page = self.pages.get(name)
                if page is None:  # "Open a project to..." hints
                    child.setHidden(bool(words))
                    group_shown = group_shown or not words
                    continue
                label = child.data(0, LABEL_ROLE)
                if not words:
                    count = 0
                    if isinstance(page, _Page):
                        page.apply_search([])
                elif _matches(label, words):  # the page's own name: show it whole
                    count = 1
                    if isinstance(page, _Page):
                        page.apply_search([])
                        count = max(len(page.reachable(set(page.search_rows))), 1)
                elif isinstance(page, _Page):
                    count = page.apply_search(words)
                else:
                    fill = getattr(page, "ensure_filled", None)
                    if fill is not None:
                        fill()
                    count = 1 if _matches(_page_text(page), words) else 0
                if count:
                    found[name] = count
                child.setHidden(bool(words) and not count)
                child.setText(0, f"{label}  ({count})" if words and count else label)
                group_shown = group_shown or not child.isHidden()
            group.setHidden(not group_shown)
        none = bool(words) and not found
        self.no_match.setVisible(none)
        self.nothing.setVisible(none)
        self.nav.setVisible(not none)
        self.stack.setVisible(not none)
        current = self.current_page()
        if words and found and current not in found:
            self.select_page(next(iter(found)))
        return found

    def searching(self) -> bool:
        return hasattr(self, "search") and bool(self.search.text().strip())

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's name
        """In the search field Enter goes to the page list and Escape clears the search:
        neither applies nor throws the changes away."""
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape and self.search.text():
                self.search.clear()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.nav.setFocus()
                return True
        return super().eventFilter(watched, event)

    # -- applying ------------------------------------------------------------------------

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def apply(self) -> bool:
        """Write every pending change; True when all of them were written."""
        self.show_problem("")
        for name, page in self.pages.items():
            refused = page.form.problems() if isinstance(page, _PluginsPage) else []
            if refused:  # nothing is written until every value is one the plugin takes
                self.select_page(name)
                page.form.show_problems()
                self.show_problem("Not saved yet. " + " ".join(refused))
                return False
        if self._hub_dirty:
            general = self.pages.get("user/general")
            if isinstance(general, _GeneralPage):
                self.hub.theme = general.theme.currentData()
                self.hub.projects_root = general.projects_root.value()
                self.hub.plugin_dirs = general.plugin_dirs_value()
            self.hub.dcc_executables = self.dcc_page.executables()
            self.hub.save()
            self._hub_dirty = False
            if self.on_hub_applied is not None:
                self.on_hub_applied()
        # Before the settings: writing those rebuilds the pages.
        if self._tracker_dirty():
            problem = self.tracker_page.apply()
            self.synced = True
            if problem:
                self.show_problem(problem)
                self._update_buttons()
                return False
        if self.pending:
            changes = [
                {"scope": scope, "section": section, "key": key, "value": value}
                for (scope, section, key), value in self.pending.items()
            ]
            try:
                self.resolved = self.api.raw(
                    "settings.apply", handle=self.api.handle, changes=changes
                )
            except HubError as exc:
                self.show_problem(exc.message)
                self.reload()  # what did get written shows as stored; the rest stays pending
                self._update_buttons()
                return False
            self.pending.clear()
            self._build(self.current_page())
        self._update_buttons()
        self.applied.emit()
        return True

    def _ok(self) -> None:
        if self.apply():
            self.accept()
