"""A category's publish: which validators run and which extracts it produces, in order,
with the category's own plugin settings (TM5-102, decision 0012).

TM4's category definition is the publish contract: the same list in every DCC, where
plugins a DCC does not have are left out. TM4 left them out silently; here every row shows
the logos of the DCCs that have the plugin, and picking a DCC dims what it leaves out
(TM5-180).

The catalog of plugins comes from ``plugins.catalog`` (Tik Manager's own, the studio's, the
project's and the user's), read once per Settings window.

Advanced publish… opens the lists as a graph (TM5-199). The lists may be the studio's; the
graph is saved in the open project, and only publishes there use it. The graph editor is
imported when a graph is opened, never with this window.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.core.forms import rules_from
from tik_manager5.workflows.library import WORKFLOW_KEY, select_name
from tik_manager5.workflows.model import DEFAULT_NAME, WorkflowError
from tik_manager5_hub import theme
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dcc_icons import dcc_icon, dcc_logo
from tik_manager5_hub.views.dialogs import FormDialog, confirm
from tik_manager5_hub.views.form_fields import DictEditor, is_visible
from tik_manager5_hub.workers import Background, Closing, wait_for

if TYPE_CHECKING:
    from tik_manager5_hub.views.graph_editor import GraphEditor

#: The definition's list per plugin kind.
LISTS = {"validator": "validations", "extractor": "extracts"}

KIND_TITLES = {"validator": "Validations", "extractor": "Extracts"}

NAME_ROLE = Qt.ItemDataRole.UserRole
KIND_ROLE = Qt.ItemDataRole.UserRole + 1
DCCS_ROLE = Qt.ItemDataRole.UserRole + 2
NOTE_ROLE = Qt.ItemDataRole.UserRole + 3  # words in place of the logos
DIM_ROLE = Qt.ItemDataRole.UserRole + 4


def summary(definition: dict[str, Any]) -> str:
    """``2 validations · 3 extracts`` for a category's row."""
    validations = len(definition.get("validations") or [])
    extracts = len(definition.get("extracts") or [])
    if "validations" not in definition and "extracts" not in definition:
        return "Every plugin"
    return f"{validations} validation{'s' * (validations != 1)} · " + (
        f"{extracts} extract{'s' * (extracts != 1)}"
    )


def _sentence(plugin: dict[str, Any]) -> str:
    """The description without the plugin's own name in front of it."""
    text = plugin["description"]
    head, colon, rest = text.partition(": ")
    if colon and head.casefold() == plugin["label"].casefold():
        text = rest[:1].upper() + rest[1:]
    return text


def runs_in(definition: dict[str, Any], catalog: dict[str, Any], dcc: str) -> dict[str, list]:
    """The plugins of ``definition`` that a publish in ``dcc`` runs, per kind."""
    plugins = {(p["kind"], p["name"]): p for p in catalog.get("plugins") or []}
    found: dict[str, list] = {}
    for kind, key in LISTS.items():
        listed = [plugins.get((kind, name)) for name in definition.get(key) or []]
        found[kind] = [p for p in listed if p is not None and dcc in p["dccs"]]
    return found


def runs_text(definition: dict[str, Any], catalog: dict[str, Any], dcc: str) -> str:
    """``Maya: 7 validations, 2 extracts``."""
    found = runs_in(definition, catalog, dcc)
    checks, extracts = len(found["validator"]), len(found["extractor"])
    # The bridge publishes the scene file when no listed extract runs there.
    wrote = f"{extracts} extract{'s' * (extracts != 1)}" if extracts else "the scene file only"
    return f"{display_name(dcc)}: {checks} validation{'s' * (checks != 1)}, {wrote}"


class _RowDelegate(QStyledItemDelegate):
    """One plugin a row: its name, and on the right the logos of the DCCs that have it, or
    while one DCC is previewed, what it writes there. A plugin that DCC lacks is dimmed.
    The row under the mouse, and the current one, end in a button: ``sign`` adds or removes."""

    HEIGHT, LOGO, GAP, MOST, BUTTON = 26, 15, 5, 5, 22

    def __init__(self, sign: str, parent=None):
        super().__init__(parent)
        self.sign = sign

    def on_button(self, view: QListWidget, position) -> bool:
        """Is ``position`` on a row's button?"""
        index = view.indexAt(position)
        if not index.isValid() or index.data(NAME_ROLE) is None:
            return False
        return position.x() >= view.visualRect(index).right() - self.BUTTON

    def sizeHint(self, option, index):  # noqa: N802 (Qt)
        return QSize(60, self.HEIGHT)

    def paint(self, painter, option, index) -> None:
        self.initStyleOption(option, index)
        text, option.text = option.text, ""
        style = option.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        colours = theme.current()
        rect = option.rect.adjusted(8, 0, -8, 0)
        painter.save()
        if index.data(NAME_ROLE) is None:  # a heading in the list of plugins to add
            painter.setPen(QColor(colours.muted))
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, text)
            painter.restore()
            return
        if option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Selected):
            painter.setPen(QColor(colours.muted))
            button = QRect(rect.right() - 12, rect.top(), 14, rect.height())
            painter.drawText(button, Qt.AlignmentFlag.AlignCenter, self.sign)
        rect.adjust(0, 0, -self.BUTTON, 0)
        note, dimmed = index.data(NOTE_ROLE) or "", bool(index.data(DIM_ROLE))
        right = rect.right()
        metrics = option.fontMetrics
        if note:
            width = metrics.horizontalAdvance(note)
            painter.setPen(QColor(colours.muted))
            painter.drawText(
                QRect(right - width, rect.top(), width + 1, rect.height()),
                Qt.AlignmentFlag.AlignVCenter,
                note,
            )
            right -= width + 10
        else:
            right = self._logos(painter, rect, index.data(DCCS_ROLE) or [], metrics)
        painter.setPen(QColor(colours.stale if dimmed else colours.text))
        space = QRect(rect.left(), rect.top(), max(right - rect.left(), 0), rect.height())
        shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, space.width())
        painter.drawText(space, Qt.AlignmentFlag.AlignVCenter, shown)
        painter.restore()

    def _logos(self, painter, rect: QRect, dccs: list[str], metrics) -> int:
        """Draw the first logos, then ``+9`` for the rest. Returns where the name must end."""
        shown = dccs if len(dccs) <= self.MOST else dccs[: self.MOST - 1]
        rest = f"+{len(dccs) - len(shown)}" if len(dccs) > len(shown) else ""
        # Every row keeps the same columns, so a logo is always found in the same place.
        slots = self.MOST - 1
        left = rect.right() - metrics.horizontalAdvance("+99") - slots * (self.LOGO + self.GAP)
        x, y = left, rect.center().y() - self.LOGO // 2
        painter.setRenderHint(painter.RenderHint.SmoothPixmapTransform)
        for dcc in shown:
            logo = dcc_logo(dcc)
            if logo is not None:
                painter.drawPixmap(QRect(x, y, self.LOGO, self.LOGO), logo)
            x += self.LOGO + self.GAP
        if rest:
            painter.setPen(QColor(theme.current().muted))
            painter.drawText(
                QRect(x, rect.top(), rect.right() - x + 1, rect.height()),
                Qt.AlignmentFlag.AlignVCenter,
                rest,
            )
        return left - 10


def _plugin_item(kind: str, name: str, plugin: dict[str, Any] | None) -> QListWidgetItem:
    """A row for a plugin; ``None`` when no DCC has one of that name."""
    item = QListWidgetItem(plugin["label"] if plugin else name)
    item.setData(NAME_ROLE, name)
    item.setData(KIND_ROLE, kind)
    item.setData(DCCS_ROLE, list(plugin["dccs"]) if plugin else [])
    _preview_item(item, plugin, "")
    return item


def _preview_item(item: QListWidgetItem, plugin: dict[str, Any] | None, dcc: str) -> None:
    """Show ``item`` as it is in ``dcc``, or in every DCC when that is empty."""
    if plugin is None:
        note, dimmed = "not installed", True
        tip = f"No DCC has a {item.data(KIND_ROLE)} called {item.data(NAME_ROLE)}."
    else:
        dimmed = bool(dcc) and dcc not in plugin["dccs"]
        note = "\u2013" if dimmed else ""
        if dcc and not dimmed:
            extensions = (plugin.get("dcc_extensions") or {}).get(dcc) or plugin["extensions"]
            note = " ".join(extensions[:3]) or " "  # a space: no logos either
        tip = _sentence(plugin) or plugin["label"]
        if dimmed:
            tip = f"Not in {display_name(dcc)}. {tip}"
    item.setData(NOTE_ROLE, note)
    item.setData(DIM_ROLE, dimmed)
    item.setToolTip(tip)


class _Library(QListWidget):
    """The plugins the category does not list yet, under a heading per kind. The row's
    button, a double-click or Enter adds one; it can also be dragged into its list."""

    chosen = Signal(str, str)  # kind, name
    #: The headings, in order; a plugin of another kind is not listed.
    titles = KIND_TITLES

    def __init__(self, catalog: dict[str, Any], parent=None):
        super().__init__(parent)
        set_role(self, "plugin-list")
        self.setItemDelegate(_RowDelegate("+", self))
        self.setMouseTracking(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.plugins = sorted(
            catalog.get("plugins") or [], key=lambda p: (p["label"].lower(), p["name"])
        )
        self.itemDoubleClicked.connect(self._choose)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem():
            self._choose(self.currentItem())
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().mouseReleaseEvent(event)
        position = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton and self.itemDelegate().on_button(
            self, position
        ):
            self._choose(self.itemAt(position))

    def _choose(self, item: QListWidgetItem) -> None:
        if item.data(NAME_ROLE):
            self.chosen.emit(item.data(KIND_ROLE), item.data(NAME_ROLE))

    def fill(self, taken: Collection[tuple[str, str]], text: str, dcc: str) -> None:
        """List what is not ``taken``, matches every word of ``text`` and is in ``dcc``."""
        words = text.casefold().split()
        self.clear()
        for kind, title in self.titles.items():
            rows = [
                p
                for p in self.plugins
                if p["kind"] == kind
                and (kind, p["name"]) not in taken
                and (not dcc or dcc in p["dccs"])
                and all(w in _search_text(p) for w in words)
            ]
            if not rows:
                continue
            heading = QListWidgetItem(title)
            heading.setFlags(Qt.ItemFlag.NoItemFlags)
            self.addItem(heading)
            for plugin in rows:
                item = _plugin_item(kind, plugin["name"], plugin)
                _preview_item(item, plugin, dcc)
                self.addItem(item)
        if not self.count():
            nothing = QListWidgetItem("Nothing found" if words else "Nothing left to add")
            nothing.setFlags(Qt.ItemFlag.NoItemFlags)
            self.addItem(nothing)


def _search_text(plugin: dict[str, Any]) -> str:
    """What the search looks in: the names, the file types and the DCCs."""
    names = [display_name(d) for d in plugin["dccs"]]
    parts = [plugin["label"], plugin["name"], *plugin["extensions"], *names]
    return " ".join(parts).casefold()


class _PluginList(QListWidget):
    """The category's validations or its extracts, in the order they run. Drag to reorder,
    drop one here from the library, Delete or the row's button to take one out."""

    changed = Signal()

    def __init__(self, kind: str, names: list[str], catalog: dict, parent=None):
        super().__init__(parent)
        set_role(self, "plugin-list")
        self.kind = kind
        self.catalog = {p["name"]: p for p in catalog.get("plugins") or [] if p["kind"] == kind}
        self.dcc = ""
        self.setItemDelegate(_RowDelegate("\u00d7", self))
        self.setMouseTracking(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        for name in names:
            self.addItem(_plugin_item(kind, name, self.catalog.get(name)))

    def names(self) -> list[str]:
        return [self.item(i).data(NAME_ROLE) for i in range(self.count())]

    def preview(self, dcc: str) -> None:
        self.dcc = dcc
        for i in range(self.count()):
            item = self.item(i)
            _preview_item(item, self.catalog.get(item.data(NAME_ROLE)), dcc)

    def add(self, name: str, row: int | None = None) -> None:
        if not name or name in self.names():
            return
        item = _plugin_item(self.kind, name, self.catalog.get(name))
        _preview_item(item, self.catalog.get(name), self.dcc)
        self.insertItem(self.count() if row is None else row, item)
        self.setCurrentItem(item)
        self.changed.emit()

    def remove_current(self) -> None:
        if self.currentRow() >= 0:
            self.takeItem(self.currentRow())
            self.changed.emit()

    def move(self, step: int) -> None:
        self._move_to(self.currentRow(), self.currentRow() + step)

    def _move_to(self, row: int, target: int) -> None:
        if row < 0 or row == target or not 0 <= target < self.count():
            return
        item = self.takeItem(row)
        self.insertItem(target, item)
        self.setCurrentRow(target)
        self.changed.emit()

    def event(self, event) -> bool:
        # Delete is ours here, never the main window's "Delete the Selection".
        if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Delete:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        alt = event.modifiers() & Qt.KeyboardModifier.AltModifier
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove_current()
        elif alt and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.move(-1 if event.key() == Qt.Key.Key_Up else 1)
        else:
            super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().mouseReleaseEvent(event)
        position = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton and self.itemDelegate().on_button(
            self, position
        ):
            self.setCurrentItem(self.itemAt(position))
            self.remove_current()

    def _menu(self, position) -> None:
        if self.itemAt(position) is None:
            return
        row, menu = self.currentRow(), QMenu(self)
        menu.addAction("Move Up", lambda: self.move(-1)).setEnabled(row > 0)
        menu.addAction("Move Down", lambda: self.move(1)).setEnabled(row < self.count() - 1)
        menu.addSeparator()
        menu.addAction("Remove", self.remove_current)
        menu.exec(self.viewport().mapToGlobal(position))

    # -- drag and drop -----------------------------------------------------------------------

    def _dragged(self, event) -> QListWidgetItem | None:
        """The row being dragged, when it may land here: one of ours, or one of the
        library's of this kind."""
        source = event.source()
        if source is not self and not isinstance(source, _Library):
            return None
        item = source.currentItem()
        return item if item is not None and item.data(KIND_ROLE) == self.kind else None

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self._dragged(event) is None:
            event.ignore()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self._dragged(event) is None:
            event.ignore()
        else:
            super().dragMoveEvent(event)  # draws the line where it lands
            event.accept()

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt)
        item = self._dragged(event)
        if item is None:
            event.ignore()
            return
        self.drop(item, event.source(), self._drop_row(event.position().toPoint()))
        # The rows are moved here; a move action would make Qt remove the dragged one too.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.viewport().update()

    def drop(self, item: QListWidgetItem, source: QListWidget, row: int) -> None:
        if source is self:
            old = self.row(item)
            self._move_to(old, row - 1 if row > old else row)
        else:
            self.add(item.data(NAME_ROLE), row)

    def _drop_row(self, position) -> int:
        index = self.indexAt(position)
        if not index.isValid():
            return self.count()
        below = position.y() > self.visualRect(index).center().y()
        return index.row() + below


class _DccStrip(QWidget):
    """The DCCs' logos. Clicking one previews the publish there; again shows them all."""

    picked = Signal(str)

    def __init__(self, dccs: list[str], parent=None):
        super().__init__(parent)
        self.buttons: dict[str, QPushButton] = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        for dcc in dccs:
            button = QPushButton()
            icon = dcc_icon(dcc)
            if icon is None:
                button.setText(display_name(dcc))
            else:
                button.setIcon(icon)
                button.setIconSize(QSize(18, 18))
                button.setFixedSize(28, 26)
            set_role(button, "dcc-toggle")
            button.setCheckable(True)
            button.setAccessibleName(display_name(dcc))
            button.clicked.connect(lambda on, d=dcc: self.pick(d if on else ""))
            self.buttons[dcc] = button
            row.addWidget(button)

    def pick(self, dcc: str) -> None:
        for name, button in self.buttons.items():
            button.setChecked(name == dcc)
        self.picked.emit(dcc)


class _SettingsForm(QGroupBox):
    """The category's own values for one plugin's settings. Empty means the plugin's
    default (shown as the placeholder)."""

    def __init__(self, parent=None):
        super().__init__("Settings", parent)
        self.form = QFormLayout()
        self.note = QLabel("Pick a plugin to set its values for this category.")
        set_role(self.note, "muted")
        self.note.setWordWrap(True)
        self.form.addRow(self.note)
        #: What is wrong with the shown plugin's fields, under them.
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        self.editors: dict[tuple[str, ...], tuple[QWidget, dict]] = {}
        self.fields: dict[tuple[str, ...], QWidget] = {}
        self._name = ""  # the shown plugin
        self._label = ""
        #: Text that is no value, per plugin left with it: shown again when it comes back.
        self._refused: dict[str, tuple[str, dict[tuple[str, ...], str]]] = {}
        outer = QVBoxLayout(self)
        outer.addLayout(self.form)
        outer.addWidget(self.problem)
        outer.addStretch(1)

    def show_plugin(self, plugin: dict | None, category: str | None, values: dict) -> None:
        """Show ``plugin``'s fields. Its ``name`` keeps it apart from the others."""
        self._keep_refused()
        self._name = self._label = ""
        self.problem.hide()
        while self.form.rowCount() > 1:
            self.form.removeRow(1)
        self.editors = {}
        self.fields: dict[tuple[str, ...], QWidget] = {}
        if plugin is None:
            self.note.setText("Pick a plugin to set its values for this category.")
            return
        self._label = plugin["label"]
        self._name = str(plugin.get("name") or self._label)
        settings = plugin.get("settings") or {}
        fields: list[tuple[tuple[str, ...], dict]] = []
        # No category (the Plugin Settings page): every group's fields, labelled by group.
        group_label = category is None
        for key, spec in settings.items():
            if "group" in spec:
                # TM4 kept per-category options in groups named after the category.
                if group_label or key.casefold() == category.casefold():
                    fields += [((key, k), s) for k, s in spec["group"].items() if "group" not in s]
            else:
                fields.append(((key,), spec))
        if not fields:
            self.note.setText(
                f"{plugin['label']} has no settings" + ("." if group_label else f" for {category}.")
            )
            return
        self.note.setText(
            f"{plugin['label']}"
            + ("" if group_label else f" for {category}")
            + ". Empty fields keep the default."
        )
        for path, spec in fields:
            current = values
            for part in path:
                current = current.get(part, {}) if isinstance(current, dict) else {}
            editor = self._editor(spec, current if current != {} else None)
            self.editors[path] = (editor, spec)
            label = spec.get("label") or path[-1]
            if group_label and len(path) > 1:
                label = f"{path[0]}: {label}"
            if spec.get("help"):
                editor.setToolTip(spec["help"])
            field: QWidget = editor
            if spec.get("source"):
                # Where the value comes from (TM5-169): "from SH010's start_frame".
                field = QWidget()
                row = QHBoxLayout(field)
                row.setContentsMargins(0, 0, 0, 0)
                row.addWidget(editor, 1)
                source = QLabel(spec["source"])
                source.setObjectName("source")
                set_role(source, "muted")
                row.addWidget(source)
            self.form.addRow(label, field)
            self.fields[path] = field
            signal = (
                editor.currentIndexChanged
                if isinstance(editor, QComboBox)
                else editor.editingFinished
            )
            signal.connect(lambda *_a: self.update_visibility())
        for path, text in self._refused.pop(self._name, ("", {}))[1].items():
            if path in self.editors:
                self.editors[path][0].setText(text)
        self.update_visibility()

    def _effective(self, path: tuple[str, ...]) -> Any:
        editor, spec = self.editors[path]
        value = self._read(editor, spec)
        return spec.get("default") if value is None else value

    def update_visibility(self) -> None:
        """Hide a field while the sibling its ``visible_if`` names does not hold what it
        wants (TM5-165); a hidden field keeps its value."""
        for path, (_editor, spec) in self.editors.items():
            siblings = {
                other[-1]: self._effective(other)
                for other in self.editors
                if other[:-1] == path[:-1]
            }
            field = self.fields.get(path)
            if field is not None:
                self.form.setRowVisible(field, is_visible(spec.get("visible_if"), siblings))
        self.show_problems()

    def _editor(self, spec: dict, value: Any) -> QWidget:
        kind = spec.get("type")
        if spec.get("choices"):
            box = QComboBox()
            box.addItem(f"Default ({spec['default']})", None)
            for choice in spec["choices"]:
                box.addItem(str(choice), choice)
            if value is not None:
                box.setCurrentIndex(max(box.findData(value), 0))
            return box
        if kind in ("bool", "boolean"):
            box = QComboBox()
            box.addItem(f"Default ({'on' if spec['default'] else 'off'})", None)
            box.addItem("On", True)
            box.addItem("Off", False)
            if value is not None:
                box.setCurrentIndex(1 if value else 2)
            return box
        if kind == "dict":
            # An object gets rows of keys and values (TM5-165); empty keeps the default.
            table = DictEditor(spec.get("placeholder", ""))
            table.set_value(value if value is not None else spec.get("default"))
            table.original_value = value
            return table
        edit = QLineEdit("" if value is None else _text(value))
        default = spec.get("default")
        hint = spec.get("placeholder") or ""
        empty = default is None or default == "" or default == [] or default == {}
        edit.setPlaceholderText((hint or "Default") if empty else _text(default))
        limits = [spec.get(k) for k in ("min", "max")]
        if any(v is not None for v in limits):
            low, high = limits
            span = f"{'' if low is None else low}..{'' if high is None else high}"
            edit.setToolTip(f"{spec.get('help', '')} Allowed: {span}".strip())
        return edit

    @staticmethod
    def _read(editor: QWidget, spec: dict) -> Any:
        if isinstance(editor, QComboBox):
            return editor.currentData()
        if isinstance(editor, DictEditor):
            value = editor.value()
            return value if value != (spec.get("default") or {}) else editor.original_value
        try:
            value = _parse(editor.text(), spec.get("type"))
        except (ValueError, OverflowError):  # not a number (or inf): the default stays
            return None
        if value is not None and rules_from(
            {k: spec[k] for k in ("min", "max") if spec.get(k) is not None}
        ).problem(value):
            return None  # outside the allowed range: the default stays
        return value

    def _problem_of(self, path: tuple[str, ...]) -> str:
        """Why a field's text is not used, or "" (an empty or hidden field is fine)."""
        editor, spec = self.editors[path]
        if not isinstance(editor, QLineEdit) or not editor.text().strip():
            return ""
        field = self.fields.get(path)
        if field is not None and not self.form.isRowVisible(field):
            return ""
        if self._read(editor, spec) is not None:
            return ""
        label = spec.get("label") or path[-1]
        text = editor.text().strip()
        try:
            value = _parse(text, spec.get("type"))
        except (ValueError, OverflowError):
            many = str(spec.get("type")).startswith("vector")
            return f"{label}: {text} is not " + ("a list of numbers." if many else "a number.")
        limits = {k: spec[k] for k in ("min", "max") if spec.get(k) is not None}
        return f"{label}: {text} {rules_from(limits).problem(value)}."

    def problems(self, only: Collection[str] | None = None) -> list[str]:
        """The fields whose text is not used: out of range or not a number. Plugins shown
        before and left with such a field count too; ``only`` limits it to those named."""
        out = []
        if self._name and (only is None or self._name in only):
            out = [p for p in map(self._problem_of, self.editors) if p]
        for name, (label, texts) in self._refused.items():
            if name != self._name and (only is None or name in only):
                out += [f"{label}: {text} is not a value it takes." for text in texts.values()]
        return out

    def show_problems(self) -> None:
        """Mark the shown plugin's refused fields and say why, under them."""
        found = {path: self._problem_of(path) for path in self.editors}
        for path, (editor, _spec) in self.editors.items():
            if isinstance(editor, QLineEdit):
                set_role(editor, "invalid" if found[path] else "")
        self.problem.setText("\n".join(p for p in found.values() if p))
        self.problem.setVisible(any(found.values()))

    def _keep_refused(self) -> None:
        """Remember what the shown plugin's refused fields hold before it goes."""
        texts = {
            path: self.editors[path][0].text() for path in self.editors if self._problem_of(path)
        }
        if texts:
            self._refused[self._name] = (self._label, texts)

    def values(self) -> dict:
        """``{key: value}`` (``{group: {key: value}}`` in a group) of the fields set."""
        out: dict = {}
        for path, (editor, spec) in self.editors.items():
            value = self._read(editor, spec)
            if value is None:
                continue
            target = out
            for part in path[:-1]:
                target = target.setdefault(part, {})
            target[path[-1]] = value
        return out


def _text(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


def _parse(text: str, kind: str | None) -> Any:
    text = text.strip()
    if not text:
        return None
    if kind in ("int", "integer"):
        return int(float(text))
    if kind == "float":
        return float(text)
    if kind == "list" or (kind or "").startswith("vector"):
        parts = [p.strip() for p in text.split(",") if p.strip()]
        if (kind or "").startswith("vector"):
            return [float(p) if "Float" in kind else int(float(p)) for p in parts]
        return parts
    return text


#: What a call fails with. In this process a file that cannot be read or written comes as
#: the ``OSError`` itself; ``select_name`` refuses a value that names no workflow.
_FAILURES = (HubError, OSError, WorkflowError)

#: Where a choice on the project does not reach.
_ELSEWHERE = "except where a subproject or task has its own choice"


def _reason(error: Exception) -> str:
    if isinstance(error, HubError):
        return error.message
    return getattr(error, "strerror", None) or str(error)


@dataclass(frozen=True)
class _Choice:
    """What a category publishes with by the project's own metadata, and who may change it."""

    #: Why the person may not save an advanced publish, and why they may not choose one.
    may_not_save: str
    may_not_choose: str
    #: The project's workflows.
    names: tuple[str, ...]
    #: The workflow the category publishes with; "" for its lists.
    name: str = ""
    #: What the categories without a choice of their own publish with; "" for their lists.
    others: str = ""
    #: Whether the project chooses ``others``: it is not just its ``default``.
    others_chosen: bool = False
    #: The subprojects and tasks with a choice of their own, a line each. The project's does
    #: not reach them, whichever categories they name: their value takes its place whole.
    places: tuple[str, ...] = ()

    @property
    def exists(self) -> bool:
        return self.name in self.names

    @property
    def shared(self) -> bool:
        """Whether every category without a choice of its own publishes with it too."""
        return bool(self.name) and self.name == self.others


@dataclass
class _Made:
    """A workflow this window made from the lists."""

    #: What the category published with when it was opened; "" for its lists.
    before: str
    #: The name it was saved under, "" before that.
    name: str = ""
    #: The name whose question is settled: the category uses it, or the person kept another.
    settled: str = ""


class CategoryPublishDialog(QDialog):
    """Design one category's publish: pick from the library on the left, order what runs in
    the middle, set the picked plugin's values on the right. ``value()`` is the category
    definition to stage. ``catalog`` is ``plugins.catalog``'s answer, with the actions for the
    graph. With ``api`` the lists also open as a graph, in its project;
    ``no_advanced`` says why not, when these are not the lists that project uses."""

    #: An advanced publish was saved, or what the category publishes with was changed.
    advanced_changed = Signal()

    def __init__(
        self,
        category: str,
        definition: dict[str, Any],
        catalog: dict[str, Any],
        parent=None,
        *,
        api: HubApi | None = None,
        background: Background | None = None,
        no_advanced: str = "",
    ):
        super().__init__(parent)
        self.api = api
        self.no_advanced = no_advanced
        #: Saved from here, but the category does not publish with it yet.
        self._waiting: _Made | None = None
        self._choice: _Choice | None = None
        #: Runs the door's calls, and the graph's, off the UI thread. None: here, and the
        #: graph's on the editor's own.
        self.background = background
        self.setWindowTitle(f"{category} publish")
        self.resize(1080, 680)
        self.category = category
        self.definition = dict(definition)
        self.catalog = catalog
        self.plugins = {(p["kind"], p["name"]): p for p in catalog.get("plugins") or []}
        self.settings: dict[str, dict] = {
            k: dict(v) for k, v in (definition.get("settings") or {}).items()
        }
        self._shown: tuple[str, str] | None = None
        self.dcc = ""

        outer = QVBoxLayout(self)
        outer.setSpacing(10)
        names = QHBoxLayout()
        self.label = QLineEdit(definition.get("label", ""))
        self.label.setPlaceholderText(category)
        self.label.setMaximumWidth(220)
        self.description = QLineEdit(definition.get("description", ""))
        self.description.setPlaceholderText("What this category is for")
        for text, field in (("Display name", self.label), ("Description", self.description)):
            names.addWidget(QLabel(text))
            names.addWidget(field, field is self.description)
            names.addSpacing(8)
        outer.addLayout(names)

        # Actions are not in the lists, so they are no reason to preview a DCC.
        used = {d for (kind, _), p in self.plugins.items() if kind != "action" for d in p["dccs"]}
        self.strip = _DccStrip([d for d in catalog.get("dccs") or [] if d in used])
        self.strip.picked.connect(self.preview_in)
        self.preview = QLabel("")
        set_role(self.preview, "muted")
        strip = QHBoxLayout()
        strip.addWidget(QLabel("Preview in"))
        strip.addWidget(self.strip)
        strip.addSpacing(8)
        strip.addWidget(self.preview, 1)
        outer.addLayout(strip)
        outer.addWidget(self._advanced_line())

        self.validations = _PluginList(
            "validator", list(definition.get("validations") or []), catalog
        )
        self.extracts = _PluginList("extractor", list(definition.get("extracts") or []), catalog)
        self.columns = QSplitter()
        self.columns.setHandleWidth(10)
        self.columns.setChildrenCollapsible(False)
        self.columns.addWidget(self._library_column())
        self.columns.addWidget(self._publish_column())
        self.columns.addWidget(self._settings_column())
        self.columns.setSizes([310, 390, 340])
        outer.addWidget(self.columns, 1)

        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)
        self.everything = QCheckBox("Run every plugin")
        self.everything.setToolTip(
            "No lists: every validator and extractor the DCC has runs, as for a category "
            "nobody set up."
        )
        self.everything.setChecked("validations" not in definition and "extracts" not in definition)
        self.everything.toggled.connect(self._everything_toggled)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        set_role(buttons.button(QDialogButtonBox.StandardButton.Ok), "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self.everything)
        self.advanced_button = self._door("Advanced publish…", self.open_advanced)
        footer.addSpacing(8)
        footer.addWidget(self.advanced_button)
        footer.addStretch(1)
        footer.addWidget(buttons)
        outer.addLayout(footer)

        for plugin_list in (self.validations, self.extracts):
            plugin_list.currentItemChanged.connect(
                lambda item, _prev, which=plugin_list: self._picked(which, item)
            )
            plugin_list.changed.connect(self._update)
        self._show(None)
        (self.validations if self.validations.count() else self.extracts).setCurrentRow(0)
        self._everything_toggled(self.everything.isChecked())
        self._show_advanced(opening=True)
        self.search.setFocus()

    # -- the three columns -------------------------------------------------------------------

    @staticmethod
    def _column(*parts: QWidget | tuple[QWidget, int]) -> QWidget:
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for part in parts:
            widget, stretch = part if isinstance(part, tuple) else (part, 0)
            layout.addWidget(widget, stretch)
        return column

    def _library_column(self) -> QWidget:
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search to add")
        self.search.setClearButtonEnabled(True)
        set_role(self.search, "search")
        self.library = _Library(self.catalog)
        self.library.chosen.connect(self.add_plugin)
        self.search.textChanged.connect(lambda _text: self._fill_library())
        return self._column(self.search, (self.library, 1))

    def _publish_column(self) -> QWidget:
        parts: list = []
        for kind, plugin_list in (("validator", self.validations), ("extractor", self.extracts)):
            title = set_role(QLabel(KIND_TITLES[kind]), "section")
            parts += [title, (plugin_list, 3 if kind == "validator" else 2)]
        return self._column(*parts)

    def _settings_column(self) -> QWidget:
        self.plugin_title = set_role(QLabel(""), "strong")
        self.plugin_help = QLabel("")
        self.plugin_help.setWordWrap(True)
        set_role(self.plugin_help, "muted")
        self.form = _SettingsForm()
        self.form.setTitle("")
        return self._column(self.plugin_title, self.plugin_help, (self.form, 1))

    # -- what the person does ----------------------------------------------------------------

    def add_plugin(self, kind: str, name: str) -> None:
        self._list_of(kind).add(name)

    def preview_in(self, dcc: str) -> None:
        """Show the publish as it is in ``dcc``: what it lacks is dimmed, and the library
        offers only what it has. Empty shows every DCC."""
        self.dcc = dcc
        for plugin_list in (self.validations, self.extracts):
            plugin_list.preview(dcc)
        self._update()

    def accept(self) -> None:
        """OK, unless a listed plugin has a value it does not take: say which instead."""
        problems = self._refused_values()
        if problems:
            self._show_problem("Not saved yet. " + problems)
            return
        super().accept()

    def _refused_values(self) -> str:
        """What is wrong with the listed plugins' values, marked in the form; "" for none."""
        if self.everything.isChecked():
            return ""
        names = {f"{kind}/{n}" for kind, key in LISTS.items() for n in self._lists()[key]}
        problems = self.form.problems(names)
        if problems:
            self.form.show_problems()
        return " ".join(problems)

    def _show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def _list_of(self, kind: str) -> _PluginList:
        return self.validations if kind == "validator" else self.extracts

    def _everything_toggled(self, on: bool) -> None:
        self.columns.setEnabled(not on)
        self.strip.setEnabled(not on)
        self._update()

    def _keep_form(self) -> None:
        if self._shown is None:
            return
        _kind, name = self._shown
        values = self.form.values()
        if values:
            self.settings[name] = values
        else:
            self.settings.pop(name, None)

    def _picked(self, plugin_list: _PluginList, item: QListWidgetItem | None) -> None:
        self._keep_form()
        self._shown = None
        if item is None:
            self._show(None)
            return
        # One selection for both lists: the settings on the right belong to it.
        other = self.extracts if plugin_list is self.validations else self.validations
        blocked = other.blockSignals(True)
        other.setCurrentRow(-1)
        other.blockSignals(blocked)
        name = item.data(NAME_ROLE)
        self._shown = (plugin_list.kind, name)
        self._show(self.plugins.get(self._shown))

    def _show(self, plugin: dict[str, Any] | None) -> None:
        self.plugin_title.setText(plugin["label"] if plugin else "")
        help_text = _sentence(plugin) if plugin else ""
        if plugin and plugin["kind"] == "validator" and not plugin["ignorable"]:
            help_text += " Artists cannot ignore it."
        self.plugin_help.setText(help_text)
        self.form.show_plugin(
            plugin and {**plugin, "name": f"{plugin['kind']}/{plugin['name']}"},
            self.category,
            self.settings.get(plugin["name"], {}) if plugin else {},
        )
        if plugin is None:
            self.form.note.setText("Select a validation or an extract to see its settings.")
        elif not self.form.editors:
            self.form.note.setText("No settings.")
        else:
            self.form.note.setText("Empty fields keep the default.")

    def _fill_library(self) -> None:
        taken = {("validator", n) for n in self.validations.names()}
        taken |= {("extractor", n) for n in self.extracts.names()}
        self.library.fill(taken, self.search.text(), self.dcc)

    def _update(self) -> None:
        self._fill_library()
        lists = self._lists()
        for dcc, button in self.strip.buttons.items():
            button.setToolTip(runs_text(lists, self.catalog, dcc))
        if self.everything.isChecked():
            self.preview.setText("Runs everything the DCC has.")
        else:
            self.preview.setText(runs_text(lists, self.catalog, self.dcc) if self.dcc else "")

    def _lists(self) -> dict[str, Any]:
        return {"validations": self.validations.names(), "extracts": self.extracts.names()}

    def value(self) -> dict[str, Any]:
        self._keep_form()
        out = {
            k: v
            for k, v in self.definition.items()
            if k not in ("validations", "extracts", "settings", "label", "description")
        }
        if self.label.text().strip():
            out["label"] = self.label.text().strip()
        if self.description.text().strip():
            out["description"] = self.description.text().strip()
        if not self.everything.isChecked():
            out.update(self._lists())
            listed = set(out["validations"]) | set(out["extracts"])
            settings = {k: v for k, v in self.settings.items() if k in listed and v}
            if settings:
                out["settings"] = settings
        return out

    # -- the lists as a graph (TM5-199) ------------------------------------------------------

    @staticmethod
    def _door(text: str, act) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)  # Enter in a field is OK's
        button.clicked.connect(lambda: act())
        return button

    def _advanced_line(self) -> QWidget:
        self.advanced_line = set_role(QFrame(), "notice")
        self.advanced_text = QLabel("")
        self.advanced_text.setTextFormat(Qt.TextFormat.RichText)
        self.advanced_text.setWordWrap(True)
        self.advanced_text.linkActivated.connect(lambda _link: self.show_places())
        self.open_graph_button = self._door("Open graph", lambda: self.open_advanced(in_use=True))
        self.use_lists_button = self._door("Use these lists again", self.use_lists_again)
        row = QHBoxLayout(self.advanced_line)
        row.setContentsMargins(10, 6, 6, 6)
        row.addWidget(self.advanced_text, 1)
        row.addWidget(self.open_graph_button)
        row.addWidget(self.use_lists_button)
        return self.advanced_line

    def _project_id(self) -> str | None:
        """The open project's record; None without a project."""
        if self.api is None or not self.api.is_open:
            return None
        return ((self.api.project or {}).get("projects") or [{}])[0].get("id")

    def _wait(self, call: Callable[[], Any]) -> Any:
        """The answer of ``call``, which reads no widget, made off the UI thread. Raises
        ``Closing`` when the hub closed meanwhile."""
        return wait_for(self.background, call)

    def _show_advanced(self, choice: _Choice | None = None, *, opening: bool = False) -> None:
        """What the person may do here, and the line above the lists, from ``choice`` when it
        was just read. When it cannot be read the reason is shown; if that is while the window
        is ``opening``, there is no door."""
        self.advanced_button.setVisible(self.api is not None)
        self.advanced_line.hide()
        self._choice = None
        why_not = self.no_advanced
        if self._project_id() is None:
            why_not = "Open a project first: an advanced publish belongs to a project."
        else:
            try:
                if choice is not None:
                    self._choice = choice
                elif opening:  # not shown yet: nothing to keep answering
                    self._choice = self._read_choice()
                else:
                    self._choice = self._wait(self._read_choice)
            except Closing:
                return
            except _FAILURES as error:
                problem = (
                    f"Could not read what {self.category} publishes with in this project: "
                    f"{_reason(error)}"
                )
                self._show_problem(problem)
                why_not = why_not or (problem if opening else "")
            else:
                why_not = why_not or self._choice.may_not_save
        self.advanced_button.setEnabled(not why_not)
        self.advanced_button.setToolTip(why_not or "Edit this category's publish as a graph")
        self.open_graph_button.setEnabled(not why_not)
        self.open_graph_button.setToolTip(why_not)
        if self._choice is not None and self._choice.name:
            try:
                self._show_line(self._choice)
            except Exception as error:  # noqa: BLE001 - a line never stops the category window
                self._show_problem(
                    f"Could not say what {self.category} publishes with in this project: {error}"
                )

    def _missing_rights(self) -> tuple[str, str]:
        """Why the person may not save an advanced publish, and why they may not choose
        what a category publishes with, each with who may; "" for what they may do."""
        checks = [
            {"action": action, "target_id": self._project_id()}
            for action in ("manage_settings", "annotate.metadata")
        ]
        settings, metadata = self.api.call("access.can", checks=checks)["results"]
        return (
            ""
            if settings["allowed"]
            else "Saving an advanced publish needs the right to change the project's settings. "
            + settings["reason"],
            ""
            if metadata["allowed"]
            else f"Choosing what {self.category} publishes with needs the right to change the "
            f"project's metadata. {metadata['reason']}",
        )

    def _read_choice(self, *, whole: bool = False) -> _Choice:
        """Read what the category publishes with by the project's own metadata. What the
        others use and choose is read for a category with an advanced publish, or with
        ``whole``. Raises one of ``_FAILURES``."""
        may_not_save, may_not_choose = self._missing_rights()
        values = self.api.call("metadata.get", record_id=self._project_id())["values"]
        name, _why = select_name(values, self.category)
        found = self.api.call("workflows.list")
        names = tuple(w["name"] for w in found["workflows"])
        rights = (may_not_save, may_not_choose, names)
        shared = "" if found["default_builtin"] else DEFAULT_NAME
        if name == DEFAULT_NAME and not shared:  # its lists
            name = ""
            if not whole:
                return _Choice(*rights)
        held = values.get(WORKFLOW_KEY)
        everyone = held.get("*") if isinstance(held, Mapping) else held
        everyone = str(everyone or "")  # written by hand, it may be anything
        return _Choice(
            *rights,
            name=name,
            others=everyone if everyone and everyone != DEFAULT_NAME else shared,
            others_chosen=bool(everyone),
            places=self._own_choices(),
        )

    def _own_choices(self, most: int = 15) -> tuple[str, ...]:
        """The subprojects and tasks that choose for themselves, a line each. Past ``most``,
        and for those the person may not see, a count."""
        found = self.api.call("workflows.users")
        places = list(
            dict.fromkeys(
                f"{user['path']} ({user['kind']})"
                for user in found["users"]
                if user["kind"] != "project"
            )
        )
        more, hidden = len(places) - most, found["hidden"]
        lines = places[:most]
        if more > 0:
            lines.append(f"and {more} more")
        if hidden:
            lines.append(f"{hidden} choice{'s' * (hidden != 1)} you may not see")
        return tuple(lines)

    def _show_line(self, choice: _Choice) -> None:
        """Say what the category publishes with, and offer to open or leave it."""
        name, others = html.escape(choice.name), html.escape(choice.others)
        text = (
            f"In this project, {html.escape(self.category)} publishes with the advanced "
            f"publish <i>{name}</i>"
        )
        if choice.shared:
            text += ", as every category without a choice of its own does"
        elif choice.name == DEFAULT_NAME:
            text += (
                f", chosen for it by name; the categories without a choice of their own use "
                f"<i>{others}</i>"
            )
        if not choice.exists:
            text += ", but its file is missing, so it cannot be published until this is changed"
        if choice.places:
            colour = theme.current()["accent"]
            text += f', {_ELSEWHERE}. <a href="where" style="color: {colour}">Where…</a>'
        else:
            text += "."
        self.advanced_text.setText(text)
        places = "<br>".join(html.escape(place) for place in choice.places)
        self.advanced_text.setToolTip(f"<qt>{places}</qt>" if places else "")
        self.open_graph_button.setVisible(choice.exists)
        why_not = self.no_advanced or choice.may_not_choose
        if not why_not and DEFAULT_NAME in choice.names:
            why_not = f"This project has an advanced publish called {DEFAULT_NAME}. " + (
                "Every category without a choice of its own uses it instead of its lists."
                if choice.others == DEFAULT_NAME
                else f"{self.category} would use that one instead of its lists. The categories "
                f"without a choice of their own use {choice.others}."
            )
        self.use_lists_button.setEnabled(not why_not)
        self.use_lists_button.setToolTip(why_not or f"Publish {self.category} with the lists below")
        self.advanced_line.show()

    def show_places(self) -> None:
        """Name the subprojects and tasks the line above the lists is not about."""
        if self._choice is None or not self._choice.places:
            return
        form = FormDialog(
            self,
            "Places with their own choice",
            "These subprojects and tasks choose their advanced publish themselves. What is "
            "chosen for the whole project does not reach them.",
        )
        form.add_hint("places", "\n".join(self._choice.places))
        form.cancel_button.hide()
        form.exec()
        form.deleteLater()

    def open_advanced(
        self, exec_dialog: bool = True, *, in_use: bool = False
    ) -> GraphEditor | None:
        """Open the graph the category publishes with in this project, else its lists as they
        stand here as a new one. One saved from here that the category does not use yet comes
        first, unless ``in_use``. None, with the reason, when it cannot be saved or opened.
        Without ``exec_dialog`` the editor is returned and not shown."""
        if self._project_id() is None:
            return None
        self._show_problem(self.no_advanced)
        if self.no_advanced:
            return None
        try:
            choice = self._wait(self._read_choice)
            if choice.may_not_save:
                self._show_problem(choice.may_not_save)
                return None
            name = "" if in_use else self._offer_waiting(choice)
            if not name and choice.exists:
                name = choice.name
                if not self._agreed_to_share(choice):
                    return None
            found = None if name else self._from_lists(choice)
            if not name and found is None:
                return None
        except Closing:
            return None
        except _FAILURES as error:
            self._show_problem(f"The graph was not opened: {_reason(error)}")
            return None
        return self._open_editor(name, found, choice, exec_dialog)

    def _from_lists(self, choice: _Choice) -> Mapping[str, Any] | None:
        """The lists as they stand here as a new workflow. None, with the reason, when the
        category could not use it or a value in the lists is refused: both are said before a
        graph is built."""
        problem = choice.may_not_choose
        if not problem:
            refused = self._refused_values()
            problem = f"The graph was not opened. {refused}" if refused else ""
        if problem:
            self._show_problem(problem)
            return None
        lists = self.value()
        return self._wait(
            lambda: self.api.call(
                "workflows.from_category", category=self.category, definition=lists
            )
        )

    def _agreed_to_share(self, choice: _Choice) -> bool:
        """Whether to open the workflow in use, asked when other categories follow it."""
        name = choice.name
        if choice.shared:
            title = f"{name} is shared"
            text = (
                f"{self.category} publishes with the project's {name}, which every category "
                "without a choice of its own shares: what you save there changes them all."
            )
        elif name == DEFAULT_NAME:
            title = f"{name} may be shared"
            text = (
                f"{self.category} was pointed at the project's {name} by name. What you save "
                "there changes every category pointed at it. The categories without a choice "
                f"of their own use {choice.others}."
            )
        else:
            return True
        return confirm(self, title, text, action="Open graph")

    def _offer_waiting(self, choice: _Choice) -> str:
        """The workflow saved from here that the category does not use yet, after offering to
        choose it; "" when there is none."""
        made = self._waiting
        if made is None:
            return ""
        if made.name not in choice.names or made.name == choice.name:
            self._waiting = None  # deleted, or chosen meanwhile
            return ""
        from tik_manager5_hub.views import graph_editor

        text = (
            f"{made.name} was saved, but {self.category} does not publish with it yet. "
            f"Choose it for {self.category} now?"
        )
        if graph_editor.ask(self, f"Use {made.name}?", text, "Use it", "Not now") == "Use it":
            self._choose(made, self)
            self.advanced_changed.emit()
        return made.name

    def _open_editor(
        self,
        name: str,
        found: Mapping[str, Any] | None,
        choice: _Choice,
        exec_dialog: bool,
    ) -> GraphEditor | None:
        """Open the workflow ``name``, or ``workflows.from_category``'s answer as a new one."""
        from tik_manager5_hub.views.graph_editor import GraphEditor

        editor = GraphEditor(self.api, self.catalog, parent=self, background=self.background)
        # Only what is made from the lists here is chosen when it is saved.
        made = None if name else _Made(before=choice.name)
        if made is not None:
            editor.show_promise(f"Saving makes {self.category} publish with this in this project.")
        editor.saved.connect(lambda saved: self._saved(saved, made, editor))
        try:
            if name:
                opened = editor.open_workflow(name)  # it says why not
            else:
                editor.open_document(found["workflow"], name=found["name"])
                opened = True
        except (*_FAILURES, ValueError) as error:
            self._show_problem(f"The graph was not opened: {_reason(error)}")
            opened = False
        if not opened:
            editor.done(QDialog.DialogCode.Rejected)
            editor.deleteLater()
            return None
        if exec_dialog:
            editor.exec()
            editor.deleteLater()
        return editor

    def _saved(self, name: str, made: _Made | None, editor: GraphEditor) -> None:
        """The graph was saved as ``name``. One ``made`` here is chosen for the category."""
        self._show_problem("")
        if made is None or made.settled == name:
            self._show_advanced()
        else:
            made.name = name
            self._choose(made, editor)
            if made.settled:
                editor.show_promise("")
        self.advanced_changed.emit()

    def _choose(self, made: _Made, parent: QWidget) -> None:
        """Make the category publish with a workflow made here. Somebody else's choice is
        replaced only after asking. A failure is said, and tried again for as long as the
        person wants; else the door offers it later."""
        from tik_manager5_hub.views import graph_editor

        self._waiting = made
        while True:
            try:
                choice = self._wait(lambda: self._read_choice(whole=True))
                now = choice.name
                if now and now not in (made.name, made.before):
                    text = (
                        f"{self.category} publishes with the advanced publish {now} now. That "
                        "was changed after you opened your graph.\n\n"
                        f"{made.name} is saved either way, and can be chosen later in "
                        "Settings > Publish Workflows."
                    )
                    keep = f"Keep {now}"
                    title = f"Replace {now}?"
                    if graph_editor.ask(parent, title, text, f"Use {made.name}", keep) == keep:
                        break
                    made.before = now
                if now != made.name:
                    self._wait(lambda: self._select(made.name))
                    choice = replace(choice, name=made.name)
                break
            except Closing:
                return
            except _FAILURES as error:
                text = (
                    f"The advanced publish {made.name} was saved, but {self.category} does not "
                    f"publish with it yet: {_reason(error)}"
                )
                if isinstance(error, HubError) and error.type == "PermissionDenied":
                    text += (
                        "\n\nSomeone who may manage the project's settings and change its "
                        "metadata can choose it in Settings > Publish Workflows, with Used by…."
                    )
                title = f"{self.category} does not use {made.name} yet"
                if graph_editor.ask(parent, title, text, "Try again", "Not now") == "Not now":
                    self._show_advanced()
                    return
        made.settled, self._waiting = made.name, None
        self._show_advanced(choice)

    def _select(self, name: str | None) -> None:
        """Choose what the category publishes with in the whole project. The other
        categories keep theirs."""
        self.api.call(
            "workflows.select",
            record_id=self._project_id(),
            name=name,
            categories=[self.category],
        )

    def use_lists_again(self) -> None:
        """Ask, then publish the category with its lists. The workflow's file is kept."""
        self._show_problem("")
        self._show_advanced()  # what is asked has to be true now
        choice = self._choice
        if choice is None or not choice.name or not self.use_lists_button.isEnabled():
            return
        text = f"In this project, {self.category} publishes with its lists again"
        text += f", {_ELSEWHERE}." if choice.places else "."
        if choice.exists:
            text += (
                f" The advanced publish {choice.name} is kept, and can be chosen again in "
                "Settings > Publish Workflows."
            )

        def apply(_form: FormDialog) -> None:
            try:
                # Without a choice of its own it would follow the one for every category.
                self._select(DEFAULT_NAME if choice.others_chosen else None)
            except OSError as error:  # the question shows a HubError
                raise HubError(_reason(error)) from error

        if confirm(
            self,
            "Use these lists again?",
            text,
            "\n".join(choice.places),
            action="Use the lists",
            apply=apply,
            background=self.background,
        ):
            self._show_advanced()
            self.advanced_changed.emit()


#: The parts the publish graph's editor shares (``graph_editor``).
PluginLibrary = _Library
DccStrip = _DccStrip
SettingsForm = _SettingsForm
plugin_sentence = _sentence
