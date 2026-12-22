"""A category's publish: which validators run and which extracts it produces, in order,
with the category's own plugin settings (TM5-102, decision 0012).

TM4's category definition is the publish contract: the same list in every DCC, where
plugins a DCC does not have are left out. TM4 left them out silently; here every row says
which DCCs have the plugin, and the preview under the lists says, per DCC, what a publish
of this category runs and produces and what it leaves out.

The catalog of plugins comes from ``plugins.catalog`` (Tik Manager's own, the studio's, the
project's and the user's), read once per Settings window.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.core.forms import rules_from
from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.form_fields import DictEditor, is_visible

#: The definition's list per plugin kind.
LISTS = {"validator": "validations", "extractor": "extracts"}

NAME_ROLE = Qt.ItemDataRole.UserRole


def summary(definition: dict[str, Any]) -> str:
    """``2 validations · 3 extracts`` for a category's row."""
    validations = len(definition.get("validations") or [])
    extracts = len(definition.get("extracts") or [])
    if "validations" not in definition and "extracts" not in definition:
        return "Every plugin"
    return f"{validations} validation{'s' * (validations != 1)} · " + (
        f"{extracts} extract{'s' * (extracts != 1)}"
    )


def preview_lines(category: str, definition: dict[str, Any], catalog: dict[str, Any]) -> list[str]:
    """Per DCC, what a publish of ``category`` runs: ``Model in Maya runs 7 validators and
    produces source (.mb), alembic (.abc).`` plus what that DCC does not have."""
    plugins = {(p["kind"], p["name"]): p for p in catalog.get("plugins") or []}
    lines = []
    for dcc in catalog.get("dccs") or []:
        have = {"validator": [], "extractor": []}
        missing = []
        for kind, key in LISTS.items():
            for name in definition.get(key) or []:
                plugin = plugins.get((kind, name))
                if plugin is not None and dcc in plugin["dccs"]:
                    have[kind].append(plugin)
                else:
                    missing.append(name)
        produced = have["extractor"]
        count = len(have["validator"])
        line = f"{category} in {display_name(dcc)} runs {count} validator{'s' * (count != 1)}"
        if produced:
            outputs = ", ".join(_output(p, dcc) for p in produced)
            line += f" and produces {outputs}"
        else:
            # The bridge publishes the scene file when no listed extract runs there.
            line += " and publishes the scene file as it is"
        if missing:
            line += f"; not in {display_name(dcc)}: {', '.join(missing)}"
        lines.append(line + ".")
    return lines


def _output(plugin: dict[str, Any], dcc: str) -> str:
    """``source (.hip, .hiplc, .hipnc)``: what an extractor writes in ``dcc``."""
    extensions = (plugin.get("dcc_extensions") or {}).get(dcc, plugin.get("extensions") or [])
    return plugin["name"] + (f" ({', '.join(extensions)})" if extensions else "")


class _PluginList(QGroupBox):
    """One ordered list (validations or extracts) with Add, Remove, Up and Down."""

    def __init__(self, title: str, kind: str, names: list[str], catalog: dict, parent=None):
        super().__init__(title, parent)
        self.kind = kind
        self.catalog = {p["name"]: p for p in catalog.get("plugins") or [] if p["kind"] == kind}
        self.list = QListWidget()
        self.list.setMinimumHeight(160)
        self.choice = QComboBox()
        self.choice.setMinimumWidth(200)
        add = QPushButton("Add")
        add.clicked.connect(self.add_choice)
        remove = QPushButton("Remove")
        remove.clicked.connect(self.remove_current)
        up = QPushButton("Up")
        up.clicked.connect(lambda: self.move(-1))
        down = QPushButton("Down")
        down.clicked.connect(lambda: self.move(1))
        for button in (add, remove, up, down):
            set_role(button, "small")
        row = QHBoxLayout()
        row.addWidget(self.choice, 1)
        for button in (add, remove, up, down):
            row.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.list, 1)
        layout.addLayout(row)
        for name in names:
            self._append(name)
        self._refresh_choices()

    def names(self) -> list[str]:
        return [self.list.item(i).data(NAME_ROLE) for i in range(self.list.count())]

    def _append(self, name: str) -> None:
        plugin = self.catalog.get(name)
        if plugin is None:
            text = f"{name}  ·  not installed anywhere"
            tip = f"No DCC has a {self.kind} called {name}."
        else:
            dccs = ", ".join(display_name(d) for d in plugin["dccs"])
            text = f"{plugin['label']}  ·  {dccs}"
            tip = plugin["description"] or plugin["label"]
            if self.kind == "validator" and not plugin["ignorable"]:
                text += "  ·  cannot be ignored"
        item = QListWidgetItem(text)
        item.setData(NAME_ROLE, name)
        item.setToolTip(tip)
        self.list.addItem(item)

    def _refresh_choices(self) -> None:
        taken = set(self.names())
        self.choice.clear()
        for name, plugin in sorted(self.catalog.items(), key=lambda kv: kv[1]["label"].lower()):
            if name not in taken:
                dccs = ", ".join(display_name(d) for d in plugin["dccs"])
                self.choice.addItem(f"{plugin['label']} ({dccs})", name)
                self.choice.setItemData(
                    self.choice.count() - 1, plugin["description"], Qt.ItemDataRole.ToolTipRole
                )

    def add_choice(self, name: str | None = None) -> None:
        name = name or self.choice.currentData()
        if not name or name in self.names():
            return
        self._append(name)
        self.list.setCurrentRow(self.list.count() - 1)
        self._refresh_choices()

    def remove_current(self) -> None:
        row = self.list.currentRow()
        if row >= 0:
            self.list.takeItem(row)
            self._refresh_choices()

    def move(self, step: int) -> None:
        row = self.list.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)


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


class CategoryPublishDialog(QDialog):
    """Edit one category's label, description, validations, extracts and plugin settings.
    ``value()`` is the category definition to stage."""

    def __init__(
        self, category: str, definition: dict[str, Any], catalog: dict[str, Any], parent=None
    ):
        super().__init__(parent)
        self.setWindowTitle(f"{category} publish")
        self.resize(980, 720)
        self.category = category
        self.definition = dict(definition)
        self.catalog = catalog
        self.plugins = {(p["kind"], p["name"]): p for p in catalog.get("plugins") or []}
        self.settings: dict[str, dict] = {
            k: dict(v) for k, v in (definition.get("settings") or {}).items()
        }
        self._shown: tuple[str, str] | None = None

        outer = QVBoxLayout(self)
        intro = QLabel(
            "What a publish of this category runs, in this order, in every DCC. A plugin a "
            "DCC does not have is left out there; the preview says where."
        )
        intro.setWordWrap(True)
        set_role(intro, "muted")
        outer.addWidget(intro)
        names = QFormLayout()
        self.label = QLineEdit(definition.get("label", ""))
        self.label.setPlaceholderText(category)
        self.description = QLineEdit(definition.get("description", ""))
        self.description.setPlaceholderText("What this category is for")
        names.addRow("Display name", self.label)
        names.addRow("Description", self.description)
        outer.addLayout(names)

        grid = QGridLayout()
        self.validations = _PluginList(
            "Validations", "validator", list(definition.get("validations") or []), catalog
        )
        self.extracts = _PluginList(
            "Extracts", "extractor", list(definition.get("extracts") or []), catalog
        )
        self.form = _SettingsForm()
        grid.addWidget(self.validations, 0, 0)
        grid.addWidget(self.extracts, 1, 0)
        grid.addWidget(self.form, 0, 1, 2, 1)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        outer.addLayout(grid, 1)
        for plugin_list in (self.validations, self.extracts):
            plugin_list.list.currentItemChanged.connect(
                lambda item, _prev, kind=plugin_list.kind: self._picked(kind, item)
            )
            model = plugin_list.list.model()
            model.rowsInserted.connect(self._update_preview)
            model.rowsRemoved.connect(self._update_preview)
            model.rowsMoved.connect(self._update_preview)

        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self.preview)
        self.everything = QCheckBox("No lists: run every plugin a DCC loads")
        self.everything.setToolTip(
            "For a category whose publish is not curated yet: every validator and extractor "
            "loaded in the DCC runs, as for a category nobody defined."
        )
        self.everything.setChecked("validations" not in definition and "extracts" not in definition)
        self.everything.toggled.connect(self._everything_toggled)
        outer.addWidget(self.everything)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self._everything_toggled(self.everything.isChecked())

    def accept(self) -> None:
        """OK, unless a listed plugin has a value it does not take: say which instead."""
        if not self.everything.isChecked():
            lists = self._lists()
            names = {
                f"{kind}/{name}" for kind, key in LISTS.items() for name in lists.get(key) or []
            }
            problems = self.form.problems(names)
            if problems:
                self.form.show_problems()
                self.problem.setText("Not saved yet. " + " ".join(problems))
                self.problem.show()
                return
        super().accept()

    def _everything_toggled(self, on: bool) -> None:
        for widget in (self.validations, self.extracts, self.form):
            widget.setEnabled(not on)
        self._update_preview()

    def _keep_form(self) -> None:
        if self._shown is None:
            return
        _kind, name = self._shown
        values = self.form.values()
        if values:
            self.settings[name] = values
        else:
            self.settings.pop(name, None)

    def _picked(self, kind: str, item: QListWidgetItem | None) -> None:
        self._keep_form()
        if item is None:
            self._shown = None
            self.form.show_plugin(None, self.category, {})
            return
        name = item.data(NAME_ROLE)
        self._shown = (kind, name)
        plugin = self.plugins.get((kind, name))
        self.form.show_plugin(
            plugin and {**plugin, "name": f"{kind}/{name}"},
            self.category,
            self.settings.get(name, {}),
        )

    def _update_preview(self, *_args) -> None:
        if self.everything.isChecked():
            self.preview.setText("Every validator and extractor a DCC loads runs.")
            return
        lines = preview_lines(self.category, self._lists(), self.catalog)
        self.preview.setText("\n".join(lines))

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
