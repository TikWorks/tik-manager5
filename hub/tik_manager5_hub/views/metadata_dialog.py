"""Edit Metadata: TM4's metadata of a project, subproject or task (fps, resolution, frame
range, mode and custom keys).

Every key the record sees is a row. An inherited one is greyed and says which record above
sets it; Override gives the record its own value, starting from the inherited one, and Reset
goes back to inheriting. Keys the project defines but nothing sets yet are one click away
below the rows, and any custom key can be typed. Nothing is written until Save, and then
one ``metadata.set`` or ``metadata.unset`` per changed key.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.core import forms
from tik_manager5.core import metadata as md
from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog

__all__ = ["MetadataEditor", "edit_metadata"]

_HINTS = {
    "vector2Int": "e.g. 1920x1080",
    "vector2Float": "e.g. 1.0x1.0",
    "vector3Int": "e.g. 1 2 3",
    "vector3Float": "e.g. 1.0 2.0 3.0",
    "integer": "whole number",
    "float": "number",
    "string": "text",
    "list": "e.g. [1, 2]",
    "dict": 'e.g. {"a": 1}',
}


#: How wide a line of key buttons may get before it wraps (the dialog is 620 wide).
PRESETS_WIDTH = 560


def _rules(definition: dict[str, Any]) -> forms.Rules:
    try:
        return forms.rules_from({k: definition[k] for k in md.RULE_FIELDS if k in definition})
    except forms.InvalidRules:
        return forms.Rules()


class _Row:
    """One key: its editor, the Override / Reset button and where its value comes from."""

    def __init__(self, editor: MetadataEditor, item: dict[str, Any], *, is_new: bool = False):
        self.key: str = item["key"]
        self.type: str = item.get("type") or "custom"
        definition = editor.definitions.get(self.key)
        self.enum: tuple[str, ...] = definition.enum if definition else ()
        own = bool(item.get("overridden")) and not is_new
        self.is_new = is_new
        self.conflicted = bool(item.get("conflicted"))
        if own:
            self.inherited_text = item.get("inherited_text") or ""
            source = item.get("inherited_from")
        elif is_new:
            self.inherited_text, source = "", None
        else:
            self.inherited_text = item.get("text") or ""
            source = item.get("source")
        self.inherited_from: str | None = source["label"] if source else None
        self.original_own = own
        self.original_text = item.get("text", "") if own else self.inherited_text
        self.own = own or is_new

        self.name = QLabel(self.key)
        self.name.setToolTip(_HINTS.get(self.type, self.type))
        font = self.name.font()
        font.setBold(True)
        self.name.setFont(font)
        if self.type == "boolean" or (self.type == "combo" and self.enum):
            self.input: QLineEdit | QComboBox = QComboBox()
            choices = ("true", "false") if self.type == "boolean" else self.enum
            self.input.addItems(list(choices))
            self.input.currentTextChanged.connect(editor._changed)
        else:
            self.input = QLineEdit()
            rules = definition.rules if definition else None
            hint = (rules.placeholder if rules else "") or _HINTS.get(self.type, "")
            if rules and (rules.minimum is not None or rules.maximum is not None):
                low = "" if rules.minimum is None else f"{rules.minimum:g}"
                high = "" if rules.maximum is None else f"{rules.maximum:g}"
                hint = f"{hint} ({low}..{high})".strip()
            self.input.setPlaceholderText(hint)
            self.input.textChanged.connect(editor._changed)
        self.button = QPushButton()
        set_role(self.button, "small")
        self.button.setFixedWidth(84)
        self.button.clicked.connect(lambda: editor.toggle(self.key))
        self.origin = QLabel()
        set_role(self.origin, "muted")
        self.state = QLabel()
        set_role(self.state, "badge-warning")  # a change not applied yet (TM5-173)
        self.line = QWidget()
        under = QHBoxLayout(self.line)
        under.setContentsMargins(2, 0, 0, 8)
        under.addWidget(self.origin)
        under.addWidget(self.state)
        under.addStretch(1)
        self.set_text(item.get("text", "") if own else self.inherited_text)
        if is_new and item.get("text"):
            self.set_text(item["text"])

    # -- value ---------------------------------------------------------------------------

    @property
    def text(self) -> str:
        if isinstance(self.input, QComboBox):
            return self.input.currentText()
        return self.input.text().strip()

    def set_text(self, text: str) -> None:
        if isinstance(self.input, QComboBox):
            index = self.input.findText(text)
            if index < 0 and text:
                self.input.addItem(text)
                index = self.input.findText(text)
            self.input.setCurrentIndex(max(index, 0) if text else -1)
        else:
            self.input.setText(text)

    @property
    def has_inherited(self) -> bool:
        return self.inherited_from is not None

    @property
    def changed(self) -> bool:
        if self.is_new:
            return self.own
        return self.own != self.original_own or (self.own and self.text != self.original_text)

    @property
    def state_text(self) -> str:
        if self.is_new:
            return "new"
        if self.own and not self.original_own:
            return "will override"
        if not self.own and self.original_own:
            return "will reset" if self.has_inherited else "will be removed"
        if self.own and self.text != self.original_text:
            return "changed"
        return ""

    def refresh(self) -> None:
        self.input.setEnabled(self.own)
        if self.own:
            self.button.setText("Reset" if self.has_inherited and not self.is_new else "Remove")
            self.button.setToolTip(
                f"Inherit {self.inherited_text or '“”'} from {self.inherited_from} again"
                if self.has_inherited
                else "Remove this key from here"
            )
        else:
            self.button.setText("Override")
            self.button.setToolTip("Give this one its own value")
        if self.own and self.has_inherited:
            origin = f"Set here; overrides {self.inherited_text or '“”'} from {self.inherited_from}"
        elif self.own:
            origin = "Set here"
        elif self.has_inherited:
            origin = f"Inherited from {self.inherited_from}"
        else:
            origin = "Not set; removed when saved"
        if self.conflicted and not self.changed:
            origin += ". Two edits were made at once; saving keeps this one."
        self.origin.setText(origin)
        self.state.setText(self.state_text)
        self.state.setVisible(bool(self.state_text))

    def widgets(self) -> tuple[QWidget, ...]:
        return (self.name, self.input, self.button, self.line)


class MetadataEditor(QWidget):
    """Every key one project, subproject or task sees, editable. ``changed`` fires on every
    edit; ``apply`` writes what changed."""

    changed = Signal()

    def __init__(self, api, record_id: str, kind: str, parent=None):
        super().__init__(parent)
        self.api = api
        self.record_id = record_id
        self.kind = kind
        self.rows: dict[str, _Row] = {}
        #: Show every value as inherited: the editor stands in for a record not made yet.
        self.inherit_only = False
        self.definitions: dict[str, md.MetadataDefinition] = {}
        self._defaults: dict[str, str] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self.grid = QGridLayout(holder)
        self.grid.setContentsMargins(0, 0, 4, 0)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(2)
        self.grid.setColumnStretch(1, 1)
        self.grid.setColumnMinimumWidth(0, 110)
        self.scroll.setWidget(holder)
        layout.addWidget(self.scroll, 1)
        self.empty = QLabel("Nothing sets any metadata here yet. Add a key below.")
        set_role(self.empty, "muted")
        layout.addWidget(self.empty)

        heading = QLabel("ADD A KEY")
        set_role(heading, "section")
        layout.addSpacing(4)
        layout.addWidget(heading)
        add = QHBoxLayout()
        self.new_key = QLineEdit()
        self.new_key.setPlaceholderText("e.g. look")
        self.new_key.setFixedWidth(130)
        self.new_value = QLineEdit()
        self.new_value.setPlaceholderText("value, e.g. night")
        self.add_button = QPushButton("Add")
        self.add_button.clicked.connect(lambda: self.add_key())
        self.new_key.returnPressed.connect(lambda: self.add_key())
        self.new_value.returnPressed.connect(lambda: self.add_key())
        self.new_key.textChanged.connect(self._update_add)
        add.addWidget(self.new_key)
        add.addWidget(self.new_value, 1)
        add.addWidget(self.add_button)
        layout.addLayout(add)
        self.presets_box = QWidget()
        self.presets = QVBoxLayout(self.presets_box)
        self.presets.setContentsMargins(0, 0, 0, 0)
        self.presets.setSpacing(6)
        self.preset_buttons: dict[str, QPushButton] = {}
        layout.addWidget(self.presets_box)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        layout.addWidget(self.problem)
        self._update_add()

    # -- loading -------------------------------------------------------------------------

    def load(self) -> None:
        resolved = self.api.call("metadata.get", record_id=self.record_id)
        self.definitions = {
            d["key"]: md.MetadataDefinition(
                d["key"],
                d["type"],
                d.get("default"),
                tuple(d.get("enum") or ()),
                # min, max... (TM5-165): the value is checked against them before Save.
                _rules(d),
            )
            for d in resolved.get("definitions", [])
        }
        self._defaults = {
            d["key"]: d.get("default_text") or "" for d in resolved.get("definitions", [])
        }
        for row in list(self.rows.values()):
            self._drop(row)
        # A record not made yet (New Subproject, TM5-158) only inherits its parent's.
        own = resolved.get("owner_id") == self.record_id and not self.inherit_only
        for item in resolved.get("items", []):
            if not own:
                item = {**item, "overridden": False}
            self._place(_Row(self, item))
        self._layout_rows()

    # -- rows ----------------------------------------------------------------------------

    def _place(self, row: _Row) -> None:
        self.rows[row.key] = row

    def _drop(self, row: _Row) -> None:
        self.rows.pop(row.key, None)
        for widget in row.widgets():
            self.grid.removeWidget(widget)
            widget.deleteLater()

    def _layout_rows(self) -> None:
        for row in self.rows.values():
            for widget in row.widgets():
                self.grid.removeWidget(widget)
        for i, row in enumerate(self.rows.values()):
            r = i * 2
            self.grid.addWidget(row.name, r, 0)
            self.grid.addWidget(row.input, r, 1)
            self.grid.addWidget(row.button, r, 2)
            self.grid.addWidget(row.line, r + 1, 1, 1, 2)
            row.refresh()
        self.grid.setRowStretch(len(self.rows) * 2, 1)
        self.empty.setVisible(not self.rows)
        self.scroll.setVisible(bool(self.rows))
        # Tall enough for the usual handful of keys, scrolling past a dozen.
        self.scroll.setMinimumHeight(min(58 * len(self.rows), 470))
        self._fill_presets()
        self._recheck()

    def _fill_presets(self) -> None:
        """One button per defined key not in the rows yet, wrapped into lines that fit."""
        while self.presets.count():
            line = self.presets.takeAt(0).layout()
            while line is not None and line.count():
                widget = line.takeAt(0).widget()
                if widget is not None:
                    widget.deleteLater()
        self.preset_buttons = {}
        line, used = None, PRESETS_WIDTH
        for key in self.definitions:
            if key in self.rows:
                continue
            button = QPushButton(f"+ {key}")
            set_role(button, "small")
            button.setToolTip(f"Set {key} here ({_HINTS.get(self.definitions[key].type, 'text')})")
            button.clicked.connect(lambda _c=False, k=key: self.add_key(k, from_preset=True))
            width = button.sizeHint().width() + 6
            if line is None or used + width > PRESETS_WIDTH:
                line, used = QHBoxLayout(), 0
                line.setSpacing(6)
                line.addStretch(1)
                self.presets.addLayout(line)
            line.insertWidget(line.count() - 1, button)
            used += width
            self.preset_buttons[key] = button
        self.presets_box.setVisible(bool(self.preset_buttons))

    def toggle(self, key: str) -> None:
        """Override an inherited key, or Reset / Remove an own one."""
        row = self.rows[key]
        if row.own:
            if row.is_new:
                self._drop(row)
                self._layout_rows()
                self.changed.emit()
                return
            row.own = False
            row.set_text(row.inherited_text)
        else:
            row.own = True  # starts from the inherited value, as TM4's override box does
            row.input.setFocus()
        row.refresh()
        self._recheck()
        self.changed.emit()

    def add_key(self, key: str | None = None, *, from_preset: bool = False) -> None:
        key = (key if key is not None else self.new_key.text()).strip()
        value = "" if from_preset else self.new_value.text().strip()
        try:
            md.check_key(key)
        except md.InvalidMetadata as exc:
            self._show(str(exc).capitalize() if key else "Type a key, e.g. fps or look.")
            return
        row = self.rows.get(key)
        if row is not None:
            if not row.own:
                self.toggle(key)
            if value:
                row.set_text(value)
        else:
            definition = self.definitions.get(key)
            item = {
                "key": key,
                "type": definition.type if definition else "custom",
                "text": value or self._defaults.get(key, ""),
            }
            self._place(_Row(self, item, is_new=True))
            self._layout_rows()
            self.rows[key].input.setFocus()
        if not from_preset:
            self.new_key.clear()
            self.new_value.clear()
        self._recheck()
        self.changed.emit()

    def _changed(self, *_args) -> None:
        for row in self.rows.values():
            row.refresh()
        self._recheck()
        self.changed.emit()

    def _update_add(self, *_args) -> None:
        self.add_button.setEnabled(bool(self.new_key.text().strip()))

    # -- checking and saving ---------------------------------------------------------------

    def _show(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def problem_text(self) -> str:
        """The first value the engine would refuse, in words; "" when all can be saved."""
        for row in self.rows.values():
            if row.own and row.changed:
                try:
                    md.parse_text(row.key, row.text, self.definitions or None)
                except md.InvalidMetadata as exc:
                    return str(exc)
        return ""

    def _recheck(self) -> None:
        self._show(self.problem_text())

    @property
    def has_changes(self) -> bool:
        return any(row.changed for row in self.rows.values())

    def apply(self) -> list[str]:
        """Write each changed key. A row is marked saved as soon as its write succeeds, so
        Save again after a refusal never repeats a write."""
        done = []
        for row in [r for r in self.rows.values() if r.changed]:
            if row.own:
                self.api.call("metadata.set", record_id=self.record_id, key=row.key, text=row.text)
                done.append(f"{row.key} = {row.text}")
            else:
                self.api.call("metadata.unset", record_id=self.record_id, key=row.key)
                done.append(
                    f"{row.key} reset to {row.inherited_text}"
                    if row.has_inherited
                    else f"{row.key} removed"
                )
            row.is_new = False
            row.original_own = row.own
            row.original_text = row.text
            row.refresh()
        for row in [r for r in self.rows.values() if not r.own and not r.has_inherited]:
            self._drop(row)
        return done


def edit_metadata(window, node: dict[str, Any], where: str) -> str | None:
    """Open Edit Metadata on ``node`` (a project, subproject or task). The status line to
    show after Save, or None when cancelled or the metadata cannot be read."""
    kind = node["kind"]
    label = str(node.get("label", ""))
    if kind == "project":
        title = "Project Metadata"
        explanation = (
            "Values set on the project are inherited by every subproject and task, until "
            "one sets its own."
        )
    else:
        title = f"Edit Metadata: {label}"
        explanation = (
            f"Greyed values come from above. Override one to give this {kind} its own value; "
            "Reset goes back to the inherited one."
        )
    dialog = FormDialog(window, title, where, action="Save")
    dialog.setMinimumWidth(620)
    dialog.add_hint("explanation", explanation)
    editor = MetadataEditor(window.api, node["id"], kind)
    try:
        editor.load()
    except HubError as exc:
        window.fail(exc, f"Could not read the metadata of {label}")
        return None
    dialog.add_widget(editor)
    dialog.editor = editor
    editor.changed.connect(dialog.recheck)

    def validate(_d) -> str:
        return editor.problem_text() or ("" if editor.has_changes else "Nothing changed yet.")

    dialog.validate = validate
    dialog.apply = lambda _d: editor.apply()
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    done = dialog.result_value or []
    return f"Metadata of {label}: {', '.join(done)}" if done else "Nothing changed"
