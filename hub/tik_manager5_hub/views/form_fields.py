"""The hub's side of the one form schema (``tik_manager5.core.forms``, TM5-165).

Every declared form (Settings keys, plugin options, metadata definitions) draws its fields
with these: a number box that keeps to the field's ``min``, ``max`` and ``decimals``, a
list editor and an object (dict) editor, and ``visible_if``, which shows a field only while
the fields it names hold the values it wants.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.core.forms import is_visible
from tik_manager5_hub.theme import set_role

__all__ = ["DictEditor", "ListEditor", "is_visible", "number_box"]

_LIMIT = 10_000_000


def number_box(definition: Mapping[str, Any], whole: bool) -> QSpinBox | QDoubleSpinBox:
    """A spin box kept to the definition's ``min``, ``max`` and ``decimals``."""
    low = definition.get("min")
    high = definition.get("max")
    box: QSpinBox | QDoubleSpinBox
    if whole:
        box = QSpinBox()
        box.setRange(
            int(low) if low is not None else -_LIMIT, int(high) if high is not None else _LIMIT
        )
    else:
        box = QDoubleSpinBox()
        decimals = definition.get("decimals")
        box.setDecimals(int(decimals) if decimals is not None else 3)
        box.setRange(
            float(low) if low is not None else -float(_LIMIT),
            float(high) if high is not None else float(_LIMIT),
        )
    if low is not None or high is not None:
        box.setToolTip(_range_text(low, high))
    box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    box.setMinimumWidth(90)
    return box


def _range_text(low: Any, high: Any) -> str:
    if low is not None and high is not None:
        return f"From {low} to {high}"
    return f"At least {low}" if low is not None else f"At most {high}"


def _small(text: str) -> QPushButton:
    button = QPushButton(text)
    set_role(button, "small")
    return button


class ListEditor(QWidget):
    """A list of text values: edit one in place (double-click), Add, Remove, Up, Down."""

    changed = Signal()
    #: The same as ``changed``, for forms that listen to line edits.
    editingFinished = Signal()  # noqa: N815 - matches QLineEdit's name

    def __init__(self, placeholder: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setMaximumHeight(110)
        self.list.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.list.itemChanged.connect(lambda _i: self._emit())
        if placeholder:
            self.list.setToolTip(placeholder)
        row.addWidget(self.list, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(4)
        for text, slot in (
            ("Add", self.add),
            ("Remove", self.remove),
            ("Up", lambda: self.move(-1)),
            ("Down", lambda: self.move(1)),
        ):
            button = _small(text)
            button.clicked.connect(lambda _=False, s=slot: s())
            buttons.addWidget(button)
        buttons.addStretch(1)
        row.addLayout(buttons)

    def _emit(self) -> None:
        self.changed.emit()
        self.editingFinished.emit()

    def _item(self, text: str) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | item.flags().ItemIsEditable)
        return item

    def set_value(self, value: Any) -> None:
        #: An entry that is an object (a bookmark's ``{path, project_id}``) shows its
        #: ``path`` and comes back whole while its text is unchanged.
        self.objects: dict[str, Any] = {}
        self.list.blockSignals(True)
        self.list.clear()
        for entry in value if isinstance(value, (list, tuple)) else []:
            text = str(entry.get("path", entry)) if isinstance(entry, dict) else str(entry)
            if isinstance(entry, dict):
                self.objects[text] = entry
            self.list.addItem(self._item(text))
        self.list.blockSignals(False)

    def value(self) -> list[Any]:
        texts = (self.list.item(i).text().strip() for i in range(self.list.count()))
        objects = getattr(self, "objects", {})
        return [objects.get(t, t) for t in texts if t]

    def add(self, text: str = "") -> None:
        item = self._item(text or "new")
        self.list.addItem(item)
        self.list.setCurrentItem(item)
        if not text:
            self.list.editItem(item)
        self._emit()

    def remove(self) -> None:
        row = self.list.currentRow()
        if row >= 0:
            self.list.takeItem(row)
            self._emit()

    def move(self, step: int) -> None:
        row = self.list.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)
        self._emit()


class DictEditor(QWidget):
    """An object: one row per key and value. A value that was a number, true/false, a list
    or an object stays one when its text still reads as one (JSON); text stays text."""

    changed = Signal()
    editingFinished = Signal()  # noqa: N815 - matches QLineEdit's name

    def __init__(self, placeholder: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.original: dict[str, Any] = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Key", "Value"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setMaximumHeight(130)
        self.table.itemChanged.connect(lambda _i: self._emit())
        if placeholder:
            self.table.setToolTip(placeholder)
        row.addWidget(self.table, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(4)
        add, remove = _small("Add"), _small("Remove")
        add.clicked.connect(lambda: self.add())
        remove.clicked.connect(lambda: self.remove())
        buttons.addWidget(add)
        buttons.addWidget(remove)
        buttons.addStretch(1)
        row.addLayout(buttons)

    def _emit(self) -> None:
        self.changed.emit()
        self.editingFinished.emit()

    def set_value(self, value: Any) -> None:
        self.original = dict(value) if isinstance(value, Mapping) else {}
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for key, entry in self.original.items():
            self._append(str(key), entry if isinstance(entry, str) else json.dumps(entry))
        self.table.blockSignals(False)

    def _append(self, key: str, text: str) -> int:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(key))
        self.table.setItem(row, 1, QTableWidgetItem(text))
        return row

    def value(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for row in range(self.table.rowCount()):
            key_item, value_item = self.table.item(row, 0), self.table.item(row, 1)
            key = key_item.text().strip() if key_item else ""
            if not key:
                continue
            text = value_item.text() if value_item else ""
            out[key] = self._read(key, text)
        return out

    def _read(self, key: str, text: str) -> Any:
        before = self.original.get(key)
        if isinstance(before, str) or key not in self.original:
            return text
        try:
            return json.loads(text)
        except ValueError:
            return text

    def add(self, key: str = "", value: str = "") -> None:
        self.table.blockSignals(True)
        row = self._append(key or f"key{self.table.rowCount() + 1}", value)
        self.table.blockSignals(False)
        self.table.setCurrentCell(row, 0)
        if not key:
            self.table.editItem(self.table.item(row, 0))
        self._emit()

    def remove(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            self._emit()
