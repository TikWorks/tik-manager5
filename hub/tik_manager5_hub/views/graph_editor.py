"""The publish graph's editor (TM5-199): the window around :class:`GraphView`.

The library is on the left, the picked step's panel on the right, checking and saving at the
top. Every edit goes through the :class:`Graph`; the canvas then says ``edited``, and 400 ms
later one ``workflows.preview`` runs on a worker thread. Its answer feeds the problems, the
Save button and "Preview in". A save runs on a worker thread too, with the check it needs:
in a DCC's hub both are calls to that DCC. Saving sends the hash of the file that was
opened, so what somebody else saved meanwhile is never written over without asking.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from PySide6.QtCore import QMimeData, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.graph import Graph
from tik_manager5_hub.graph.names import NAME_RULE, workflow_name_problem
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.category_publish import (
    KIND_ROLE,
    KIND_TITLES,
    NAME_ROLE,
    DccStrip,
    PluginLibrary,
    SettingsForm,
    plugin_sentence,
)
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.graph_canvas import PLUGIN_MIME, GraphView
from tik_manager5_hub.workers import Background

__all__ = ["GraphEditor"]

#: How long after the last edit the graph is checked, in milliseconds.
CHECK_DELAY = 400


def tell(parent: QWidget | None, title: str, text: str) -> None:
    """A message with only OK."""
    ask(parent, title, text, "OK")


def ask(parent: QWidget | None, title: str, text: str, *choices: str) -> str:
    """Ask, and return the choice pressed. The last one changes nothing: it is also what
    Enter, Escape and closing the box mean."""
    box = QMessageBox(QMessageBox.Icon.NoIcon, title, text, parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)  # names and problems are not HTML
    roles = [QMessageBox.ButtonRole.AcceptRole, *[QMessageBox.ButtonRole.DestructiveRole] * 9]
    buttons = {}
    for choice, role in zip(choices[:-1], roles):  # noqa: B905 (there are more roles)
        buttons[choice] = box.addButton(choice, role)
    last = box.addButton(choices[-1], QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(last)
    box.setEscapeButton(last)
    box.exec()
    pressed = box.clickedButton()
    return next((c for c, button in buttons.items() if button is pressed), choices[-1])


def ask_name(parent: QWidget | None, taken: str) -> str:
    """Another name for a new workflow whose own is ``taken``; "" when cancelled."""
    dialog = FormDialog(
        parent,
        f"{taken} already exists",
        "Someone made a publish with this name meanwhile. Save yours under another name.",
        action="Save",
    )
    field = dialog.add_text("name", "Name", taken)
    dialog.add_hint("rule", NAME_RULE)
    dialog.validate = lambda form: workflow_name_problem(form.value("name").strip(), [taken])
    field.selectAll()
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return ""
    return field.text().strip()


class _Closing(Exception):
    """The window closed while it waited for an answer."""


def _count(number: int, what: str) -> str:
    return f"{number} {what}{'s' * (number != 1)}"


# -- the library -----------------------------------------------------------------------


class _GraphLibrary(PluginLibrary):
    """Every plugin a step can run. One can be placed more than once."""

    titles = {**KIND_TITLES, "action": "Actions"}

    def mimeData(self, items) -> QMimeData:  # noqa: N802 (Qt)
        data = super().mimeData(items)
        if items and items[0].data(NAME_ROLE):
            plugin = {"kind": items[0].data(KIND_ROLE), "name": items[0].data(NAME_ROLE)}
            data.setData(PLUGIN_MIME, json.dumps(plugin).encode())
        return data


# -- the side panel --------------------------------------------------------------------


def _section(text: str) -> QLabel:
    return set_role(QLabel(text), "section")


def _wrapped(role: str = "muted") -> QLabel:
    label = QLabel("")
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return set_role(label, role)


class _ConditionFields(QWidget):
    """When a step runs: where the value comes from, "is" or "is not", and the value."""

    changed = Signal()

    #: What a publish knows by itself, by the engine's names for it.
    CONTEXT = {"category": "Category", "name": "Work name", "dcc": "DCC"}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._sources: list[tuple[str, str]] = []  # what each entry of ``source`` means
        self._specs: dict[str, Mapping] = {}  # the settings by their (dotted) key
        self._stored: dict | None = None
        self._filling = False
        self.source = QComboBox()
        self.source.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.key = QLineEdit()
        self.key.setPlaceholderText("Metadata key, such as stage")
        self.op = QComboBox()
        self.op.addItem("is", "equals")
        self.op.addItem("is not", "not_equals")
        self.value = QLineEdit()
        self.hint = _wrapped("warning")
        self.comparison = QWidget()
        row = QHBoxLayout(self.comparison)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.op)
        row.addWidget(self.value, 1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        for widget in (self.source, self.key, self.comparison, self.hint):
            outer.addWidget(widget)
        self.source.currentIndexChanged.connect(self._source_changed)
        self.op.currentIndexChanged.connect(self._told)
        self.key.editingFinished.connect(self._told)
        self.value.editingFinished.connect(self._told)

    def show_condition(
        self, condition: Mapping | None, settings: Mapping, typed: Mapping | None = None
    ) -> None:
        """Show the stored ``condition``, or what was ``typed`` instead and is not one yet."""
        self._filling = True
        self._stored = None if condition is None else dict(condition)
        self._specs = {}
        for key, spec in settings.items():
            if "group" in spec:
                self._specs.update({f"{key}.{k}": s for k, s in spec["group"].items()})
            else:
                self._specs[key] = spec
        self._sources = [("", ""), ("metadata", "")]
        names = ["Always", "Only when metadata"]
        for key, name in self.CONTEXT.items():
            self._sources.append(("context", key))
            names.append(f"Only when {name[0].lower() + name[1:] if key != 'dcc' else name}")
        for key, spec in self._specs.items():
            self._sources.append(("setting", key))
            group = f"{key.rpartition('.')[0]}: " if "." in key else ""
            names.append(f"Only when setting {group}{spec.get('label') or key}")
        shown = typed or condition or {"source": "", "key": "", "op": "equals", "value": ""}
        at = (shown["source"], "" if shown["source"] == "metadata" else shown["key"])
        if at not in self._sources:  # a setting the plugin no longer has
            self._sources.append(at)
            names.append(f"Only when setting {shown['key']}")
        self.source.clear()
        self.source.addItems(names)
        self.source.setCurrentIndex(self._sources.index(at))
        self.key.setText(shown["key"] if shown["source"] == "metadata" else "")
        self.op.setCurrentIndex(self.op.findData(shown["op"]))
        self.value.setText(self._text(shown["value"]))
        self._filling = False
        self._arrange()

    def pick(self, source: str, key: str = "") -> None:
        """Choose where the value comes from, as the first field does."""
        self.source.setCurrentIndex(self._sources.index((source, key)))

    def condition(self) -> dict[str, Any] | None:
        """As ``Graph.set_condition`` takes it. Raises :class:`ValueError`, saying what is
        still to do, while the fields do not make one."""
        source, key = self._sources[self.source.currentIndex()]
        if not source:
            return None
        if source == "metadata":
            key = self.key.text().strip()
            if not key:
                raise ValueError("name the metadata key")
        value = self._value(source, key)
        kept = self._stored is not None and value == self._stored["value"]
        if value == "" and not kept:
            raise ValueError("give the value")
        return {"source": source, "key": key, "op": self.op.currentData(), "value": value}

    def typed(self) -> dict[str, Any]:
        """The fields as they are, for :meth:`show_condition` to show again."""
        source, key = self._sources[self.source.currentIndex()]
        return {
            "source": source,
            "key": self.key.text() if source == "metadata" else key,
            "op": self.op.currentData(),
            "value": self.value.text(),
        }

    @staticmethod
    def _text(value: Any) -> str:
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

    def _value(self, source: str, key: str) -> Any:
        """The typed text as the engine compares it: it tells 25 from "25"."""
        text = self.value.text().strip()
        stored = self._stored
        if stored is not None and (stored["source"], stored["key"]) == (source, key):
            if self.value.text() == self._text(stored["value"]):
                return stored["value"]
        words = source == "setting" and self._specs.get(key, {}).get("type") in ("str", "string")
        if source == "context" or words:
            return text
        if text.lower() in ("true", "false"):
            return text.lower() == "true"
        if re.fullmatch(r"-?(0|[1-9]\d*)(\.\d+)?", text):
            return json.loads(text)
        return text

    def _source_changed(self) -> None:
        if not self._filling:
            self.value.clear()  # it was a value of something else
            self._told()

    def _told(self) -> None:
        if not self._filling:
            self._arrange()
            self.changed.emit()

    def _arrange(self) -> None:
        """Show the fields the first one needs, and what is still missing."""
        source, key = self._sources[self.source.currentIndex()]
        self.key.setVisible(source == "metadata")
        self.comparison.setVisible(bool(source))
        kind = self._specs.get(key, {}).get("type") if source == "setting" else ""
        example = {"dcc": "such as maya"}.get(key, "Value") if source == "context" else "Value"
        self.value.setPlaceholderText("true or false" if kind in ("bool", "boolean") else example)
        self.source.setToolTip(self.source.currentText())
        try:
            self.condition()
            missing = ""
        except ValueError as error:
            missing = f"Not used yet: {error}."
        self.hint.setText(missing)
        self.hint.setVisible(bool(missing))


class _StepPanel(QWidget):
    """The picked step. It writes to the graph through ``edit``, which the window gives:
    ``edit(change)`` calls ``change`` and draws the graph again."""

    def __init__(self, edit: Callable[[Callable[[], None]], None], parent=None) -> None:
        super().__init__(parent)
        self._edit = edit
        self.graph: Graph | None = None
        self.node_id = ""
        #: One panel shows many graphs; the form keeps refused text apart by name.
        self._session = 0
        self._before: dict[tuple[str, ...], Any] = {}
        #: Node id -> what is still to do in its condition, and the fields as they were left.
        self._unfinished: dict[str, tuple[str, dict]] = {}
        self.needs: dict[str, QCheckBox] = {}

        self.title = _wrapped("title")
        self.help, self.dccs = _wrapped(), _wrapped()
        self.no_needs, self.writes = _wrapped(), _wrapped("")
        self.condition = _ConditionFields()
        self.condition.changed.connect(self._keep_condition)
        self.form = SettingsForm()
        self.form.setTitle("")
        # The panel is narrow: a long name goes above its field.
        self.form.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._needs_box = QVBoxLayout()
        self._needs_box.setSpacing(4)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(6)
        for widget in (self.title, self.help, self.dccs):
            outer.addWidget(widget)
        outer.addSpacing(8)
        outer.addWidget(_section("Needs"))
        outer.addWidget(self.no_needs)
        outer.addLayout(self._needs_box)
        outer.addSpacing(8)
        outer.addWidget(_section("Runs"))
        outer.addWidget(self.condition)
        outer.addSpacing(8)
        outer.addWidget(_section("Settings"))
        outer.addWidget(self.form)
        outer.addSpacing(8)
        outer.addWidget(_section("Writes"))
        outer.addWidget(self.writes)
        outer.addStretch(1)

    def show_graph(self, graph: Graph) -> None:
        """Another graph was opened: nothing of the last one is picked."""
        self.graph, self.node_id = graph, ""
        self._session += 1
        self._unfinished = {}

    def start_clean(self, node_id: str) -> None:
        """A step was added under an id that a removed one may have had."""
        self._unfinished.pop(node_id, None)

    def show_step(self, node_id: str) -> None:
        """Fill every field from the graph."""
        self.node_id = node_id
        node, entry = self.graph.node(node_id), self.graph.entry(node_id)
        self.title.setText(node.label)
        self.help.setText(plugin_sentence(entry) if entry else f"{node.plugin} is not installed.")
        self.help.setVisible(bool(self.help.text()))
        self.dccs.setText("In " + ", ".join(map(display_name, node.dccs)))
        self.dccs.setVisible(bool(node.dccs))
        self._show_needs()
        settings = (entry or {}).get("settings") or {}
        _todo, typed = self._unfinished.get(node_id, ("", None))
        self.condition.show_condition(self.graph.condition(node_id), settings, typed)
        self._show_settings(entry)
        self.writes.setText(", ".join(node.outputs) or "No files.")

    def commit(self) -> None:
        """Keep what is typed in a field that still has the cursor."""
        self._keep_condition()
        self._keep_settings()

    def _has_step(self) -> bool:
        """Whether the step shown is in the graph. A field that is hidden loses the cursor
        and says so, also when that is because its step or its graph is gone."""
        return self.graph is not None and any(n.id == self.node_id for n in self.graph.nodes)

    def problems(self) -> list[str]:
        """What is typed and not used: values the plugin does not take, and conditions that
        are not finished."""
        nodes = self.graph.nodes
        return self.form.problems([self._form_name(n.id) for n in nodes]) + [
            f"{n.label}: its condition is not finished. To use it, {self._unfinished[n.id][0]}; "
            'else pick "Always".'
            for n in nodes
            if n.id in self._unfinished
        ]

    # -- needs ---------------------------------------------------------------------------

    def _show_needs(self) -> None:
        for box in self.needs.values():
            self._needs_box.removeWidget(box)
            box.hide()  # deleteLater comes after the next paint
            box.deleteLater()
        self.needs = {}
        node, entry = self.graph.node(self.node_id), self.graph.entry(self.node_id)
        own = tuple((entry or {}).get("requires") or ())
        writers: dict[str, list[str]] = {role: [] for role in (*own, *node.needs)}
        upstream = self.graph.ancestors(self.node_id)
        for other in self.graph.nodes:
            if other.id in upstream:
                for role in other.outputs:
                    writers.setdefault(role, []).append(other.label)
        for role, labels in writers.items():
            source = (
                f"from {', '.join(labels)}" if labels else "(nothing before this step writes it)"
            )
            box = QCheckBox(f"{role}  {source}".replace("&", "&&"))
            box.setChecked(role in own or role in node.needs)
            box.setEnabled(role not in own)
            why = (
                "The plugin always needs this file."
                if role in own
                else "Skip this step when that file is not written."
            )
            box.setToolTip(f"{role} {source}\n{why}")
            # A long list of steps is cut, not a reason to widen the panel.
            box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            box.toggled.connect(lambda on, r=role: self._need(r, on))
            self.needs[role] = box
            self._needs_box.addWidget(box)
        self.no_needs.setText("No step before this one writes a file.")
        self.no_needs.setVisible(not writers)

    def _need(self, role: str, on: bool) -> None:
        needs = [r for r in self.graph.node(self.node_id).needs if r != role]
        self._edit(lambda: self.graph.set_needs(self.node_id, needs + [role] * on))

    # -- condition -----------------------------------------------------------------------

    def _keep_condition(self) -> None:
        if not self._has_step():
            return
        try:
            condition = self.condition.condition()
        except ValueError as error:  # not all of it yet: the fields say what is missing
            self._unfinished[self.node_id] = (str(error), self.condition.typed())
            return
        self._unfinished.pop(self.node_id, None)
        # As JSON: true is not 1 here.
        if json.dumps(condition) != json.dumps(self.graph.condition(self.node_id)):
            self._edit(lambda: self.graph.set_condition(self.node_id, condition))

    # -- settings ------------------------------------------------------------------------

    def _form_name(self, node_id: str) -> str:
        return f"{self._session}/{node_id}"

    def _show_settings(self, entry: Mapping | None) -> None:
        stored = self.graph.node(self.node_id).settings
        plugin = entry and {**entry, "name": self._form_name(self.node_id)}
        self.form.show_plugin(plugin, None, stored)
        if self.form.editors:
            self.form.note.setText("Empty fields keep the project's value.")
        elif entry:
            self.form.note.setText("No settings.")
        else:
            self.form.note.setText("They can be changed where the plugin is installed.")
        # A stored value the form refuses counts as it is stored, so clearing it is a change.
        self._before = {
            path: _at(stored, path) if self._refused(path) else value
            for path, value in self._shown_values().items()
        }
        for editor, _spec in self.form.editors.values():
            changed = (
                editor.currentIndexChanged
                if isinstance(editor, QComboBox)
                else editor.editingFinished
            )
            changed.connect(lambda *_a: self._keep_settings())

    def _shown_values(self) -> dict[tuple[str, ...], Any]:
        values = self.form.values()
        return {path: _at(values, path) for path in self.form.editors}

    def _refused(self, path: tuple[str, ...]) -> bool:
        """Whether a field holds text that is no value."""
        editor = self.form.editors[path][0]
        typed = isinstance(editor, QLineEdit) and bool(editor.text().strip())
        return typed and _at(self.form.values(), path) is None

    def _keep_settings(self) -> None:
        """Write the fields that changed since they were filled. The rest of the step's
        settings stay as the file has them, known to the plugin or not."""
        if not self._has_step():
            return
        shown = self._shown_values()
        changed = {
            path: value
            for path, value in shown.items()
            if value != self._before[path] and not self._refused(path)
        }
        if not changed:
            return
        self._before.update(changed)
        settings = json.loads(json.dumps(self.graph.node(self.node_id).settings))
        for path, value in changed.items():
            _put(settings, path, value)
        self._edit(lambda: self.graph.set_settings(self.node_id, settings))


def _at(values: Any, path: Sequence[str]) -> Any:
    for part in path:
        values = values.get(part) if isinstance(values, Mapping) else None
    return values


def _put(values: dict, path: Sequence[str], value: Any) -> None:
    """Set the value at ``path``, or with None remove it and the group it leaves empty."""
    head, *rest = path
    if rest:
        group = values.get(head)
        group = values[head] = group if isinstance(group, dict) else {}
        _put(group, rest, value)
        if not group:
            del values[head]
    elif value is None:
        values.pop(head, None)
    else:
        values[head] = value


class _DescriptionEdit(QPlainTextEdit):
    left = Signal()

    def focusOutEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().focusOutEvent(event)
        self.left.emit()


class _PublishPanel(QWidget):
    """The whole publish, while no step is picked."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.description = _DescriptionEdit()
        self.description.setPlaceholderText("What this publish is for")
        self.description.setTabChangesFocus(True)
        self.description.setFixedHeight(96)
        self.summary = _wrapped("")
        hint = _wrapped()
        hint.setText("Pick a step to see its settings.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(6)
        outer.addWidget(set_role(QLabel("This publish"), "title"))
        outer.addWidget(hint)
        outer.addSpacing(8)
        outer.addWidget(_section("Description"))
        outer.addWidget(self.description)
        outer.addSpacing(8)
        outer.addWidget(_section("What it does"))
        outer.addWidget(self.summary)
        outer.addStretch(1)

    def show_summary(self, graph: Graph) -> None:
        def named(kind: str, target: str | None = None) -> str:
            return ", ".join(
                n.label
                for n in graph.nodes
                if n.kind == kind and (target is None or (n.target == "package") == bool(target))
            )

        lines = [
            ("Checks the scene", named("validator", "")),
            ("Writes", named("extractor")),
            ("Checks the written files", named("validator", "package")),
            ("Runs", named("action")),
        ]
        text = "\n\n".join(f"{what}: {names}." for what, names in lines if names)
        self.summary.setText(
            text or "Nothing yet. Drag a plugin from the left, or double-click it."
        )


# -- the window ------------------------------------------------------------------------


class GraphEditor(QDialog):
    """Edits one workflow file. Give it a ``plugins.catalog`` answer with the actions. A
    window that was closed is done: make a new one."""

    #: The workflow's name, after each save that wrote something.
    saved = Signal(str)

    def __init__(
        self, api: HubApi, catalog: Mapping, *, parent=None, background: Background | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1400, 820)
        self.api = api
        self._own_background = background is None
        self.background = background or Background(workers=2)
        self._closed = False
        self.plugins = list(catalog.get("plugins") or [])
        # Those that can publish: one without any extract would be a problem of every graph.
        writing = {d for p in self.plugins if p["kind"] == "extractor" for d in p["dccs"]}
        self.dccs = [str(d) for d in catalog.get("dccs") or () if d in writing]
        self.graph = Graph("")
        self.dcc = ""  # the one previewed
        self._hash: str | None = None  # of the file that was opened; None for a new one
        self._from_panel = False
        self._tickets = itertools.count(1)
        self._ticket = 0  # of the check whose answer is waited for
        self._problems: list[Mapping] = []
        self._failed = ""  # why the last check gave no answer
        self._previews: Mapping[str, Mapping] = {}
        self._shown_info = ("", "")
        self._saving = False  # the file is being written

        self.view = GraphView()
        self.panel = _StepPanel(self._edit_from_panel)
        self.info = _PublishPanel()
        self.info.description.left.connect(self._keep_info)
        self.side = QStackedWidget()
        for page in (self.info, self.panel):
            self.side.addWidget(_scrolling(page))

        columns = QSplitter()
        columns.setObjectName("body")
        columns.setHandleWidth(1)
        columns.setChildrenCollapsible(False)
        for column in (self._library_column(), self.view, self.side):
            columns.addWidget(column)
        columns.setStretchFactor(1, 1)
        columns.setSizes([330, 740, 330])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._top_bar(self.dccs))
        outer.addWidget(columns, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(CHECK_DELAY)
        self._timer.timeout.connect(self._start_check)
        self.view.edited.connect(self._edited)
        self.view.moved.connect(self._show_state)
        self.view.picked.connect(self._show_side)
        self.view.dropped.connect(self.panel.start_clean)
        self._show_problems()
        self._show_preview()
        self._show_state()
        self.view.setFocus()

    # -- the parts -----------------------------------------------------------------------

    def _library_column(self) -> QWidget:
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search to add")
        self.search.setClearButtonEnabled(True)
        set_role(self.search, "search")
        self.library = _GraphLibrary({"plugins": self.plugins})
        self.library.chosen.connect(self._add)
        self.search.textChanged.connect(lambda text: self.library.fill((), text, ""))
        self.library.fill((), "", "")
        column = set_role(QFrame(), "panel")
        column.setMinimumWidth(240)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        layout.addWidget(self.search)
        layout.addWidget(self.library, 1)
        return column

    def _top_bar(self, dccs: Sequence[str]) -> QWidget:
        self.label = QLineEdit()
        self.label.setFixedWidth(210)
        self.label.setToolTip("The name people see")
        self.label.editingFinished.connect(self._keep_info)
        self.file_name = set_role(QLabel(""), "muted")
        self.promise = _wrapped()
        self.promise.setFixedWidth(210)
        self.promise.hide()
        self.strip = DccStrip(dccs)
        for dcc, button in self.strip.buttons.items():
            button.setToolTip(f"What runs in {display_name(dcc)}")
        self.strip.picked.connect(self._preview_in)
        self.note = QLabel("")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        set_role(self.note, "muted")
        self.chip = QPushButton("")
        self.chip.clicked.connect(self._open_problems)
        self.problem_menu = QMenu(self)

        def button(text: str, tip: str, act: Callable, keys: Any = None) -> QPushButton:
            made = QPushButton(text)
            made.clicked.connect(lambda: act())
            if keys is not None:
                sequence = QKeySequence(keys)
                tip = f"{tip} ({sequence.toString(QKeySequence.SequenceFormat.NativeText)})"
                # Not the button's own shortcut: that one plays the button being pressed.
                shortcut = QShortcut(sequence, self)
                shortcut.activated.connect(lambda: made.isEnabled() and act())
            made.setToolTip(tip)
            return made

        self.undo_button = button("Undo", "Take back the last change", self.undo, "Ctrl+Z")
        self.redo_button = button("Redo", "Make it again", self.redo, "Ctrl+Shift+Z")
        self.tidy_button = button("Tidy", "Place every step automatically", self.tidy)
        self.save_button = button("Save", "Write the file", self.save, "Ctrl+S")
        set_role(self.save_button, "primary")

        bar = set_role(QFrame(), "bar")
        outer = QHBoxLayout(bar)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(8)
        names = QVBoxLayout()
        preview = QVBoxLayout()
        strip = QHBoxLayout()
        strip.addWidget(QLabel("Preview in"))
        strip.addSpacing(4)
        strip.addWidget(self.strip)
        strip.addStretch(1)
        names.addWidget(self.label)
        names.addWidget(self.file_name)
        names.addWidget(self.promise)
        preview.addLayout(strip)
        preview.addWidget(self.note)
        for column in (names, preview):
            column.setSpacing(4)
        outer.addLayout(names)
        outer.addSpacing(16)
        outer.addLayout(preview, 1)
        for widget in (
            self.chip,
            self.undo_button,
            self.redo_button,
            self.tidy_button,
            self.save_button,
        ):
            outer.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        return bar

    # -- opening ---------------------------------------------------------------------------

    def open_workflow(self, name: str) -> bool:
        """Open the project's workflow ``name``. False, with a message, when it cannot be
        opened; what is open then stays."""
        title = f"{name} cannot be opened"
        try:
            found = self._wait(lambda: self.api.call("workflows.get", name=name))
        except _Closing:
            return False
        except HubError as error:
            tell(self, title, error.message)
            return False
        if found["builtin"]:
            tell(self, title, "This is the built-in default: it has no file to edit.")
            return False
        errors = [p for p in found["problems"] if p["severity"] == "error"]
        if errors or found["hash"] is None:
            # Opening it would drop the steps the engine could not read.
            tell(self, title, "Its file has errors:\n\n" + _listed(errors))
            return False
        try:
            graph = Graph.from_document(found["workflow"], found["layout"], self.plugins)
        except ValueError as error:
            tell(self, title, str(error))
            return False
        self._open(graph, found["hash"])
        return True

    def open_document(self, document: Mapping, *, name: str) -> None:
        """Open a workflow that has no file yet. Nothing is written until it is saved.
        Raises :class:`ValueError` when the engine cannot read it."""
        self._open(Graph.from_document({**document, "name": name}, None, self.plugins), None)

    def _open(self, graph: Graph, file_hash: str | None) -> None:
        self.graph, self._hash = graph, file_hash
        self._problems, self._previews, self._failed = [], {}, ""
        self.panel.show_graph(graph)
        self.view.set_graph(graph)
        self._show_side()
        self._show_info()
        self._show_problems()
        self._show_state()
        self._start_check()

    def show_promise(self, text: str) -> None:
        """Say under the file's name what else saving does; "" for nothing."""
        self.promise.setText(text)
        self.promise.setVisible(bool(text))

    # -- editing ---------------------------------------------------------------------------

    def _add(self, kind: str, name: str) -> None:
        self.commit()
        new = self.graph.add(name, kind=kind)
        self.panel.start_clean(new)
        self.view.refresh()
        self.view.select([new])

    def undo(self) -> None:
        self.commit()
        self.graph.undo()
        self.view.refresh()

    def redo(self) -> None:
        self.commit()
        self.graph.redo()
        self.view.refresh()

    def tidy(self) -> None:
        self.graph.tidy()
        self.view.refresh()
        self.view.frame_all()
        self._show_state()

    def commit(self) -> None:
        """Keep what is typed in a field that still has the cursor."""
        self._keep_info()
        self.panel.commit()

    def _keep_info(self) -> None:
        shown = (self.label.text(), self.info.description.toPlainText())
        if shown != self._shown_info:
            changed = [
                None if now == before else now.strip()
                for now, before in zip(shown, self._shown_info)  # noqa: B905 (both are pairs)
            ]
            self._shown_info = shown
            label, description = changed
            self._edit_from_panel(lambda: self.graph.set_info(label=label, description=description))

    def _edit_from_panel(self, change: Callable[[], None]) -> None:
        """An edit made in a field: it is not filled again under the person's hands."""
        self._from_panel = True
        try:
            change()
            self.view.refresh()
        finally:
            self._from_panel = False

    def _edited(self) -> None:
        self._ticket = 0  # an answer on its way is about the graph before this
        self._timer.start()
        if not self._from_panel:
            self._show_side()
            self._show_info()
        self.info.show_summary(self.graph)
        self._show_chip()
        self._show_state()

    # -- showing ---------------------------------------------------------------------------

    def _show_side(self, _picked: str = "") -> None:
        selected = self.view.selected()
        if len(selected) == 1:
            self.panel.show_step(selected[0])
            self.side.setCurrentIndex(1)
        else:
            self.panel.node_id = ""
            self.info.show_summary(self.graph)
            self.side.setCurrentIndex(0)

    def _show_info(self) -> None:
        self.label.setText(self.graph.label)
        self.info.description.setPlainText(self.graph.description)
        self._shown_info = (self.label.text(), self.info.description.toPlainText())

    def _show_state(self) -> None:
        """The title, and what the buttons can do now."""
        graph = self.graph
        new = self._hash is None
        self.setWindowTitle(f"{graph.label or graph.name}[*] - Advanced publish")
        self.setWindowModified(graph.dirty or graph.layout_dirty)
        self.label.setPlaceholderText(graph.name)
        self.file_name.setText(f"{graph.name}, {'not saved yet' if new else f'v{graph.version}'}")
        self.undo_button.setEnabled(graph.can_undo)
        self.redo_button.setEnabled(graph.can_redo)
        self.save_button.setText("Saving…" if self._saving else "Save")
        self.save_button.setEnabled(not self._saving and not self._errors())

    # -- checking --------------------------------------------------------------------------

    @property
    def checking(self) -> bool:
        """Whether the last edit is still to be checked."""
        return self._timer.isActive() or bool(self._ticket)

    def _start_check(self) -> None:
        ticket, preview = self._new_check()
        self.background.run(
            preview,
            lambda answer: self._answered(ticket, answer),
            lambda error: self._answered(ticket, error),
        )

    def _new_check(self) -> tuple[int, Callable[[], Any]]:
        """The ticket of a check of the graph as it is now, and its call. An answer that is
        still on its way to an earlier one is dropped when it comes."""
        self._timer.stop()
        self._ticket = next(self._tickets)
        self._show_chip()
        api, document, dccs = self.api, self.graph.to_document(), self.dccs
        return self._ticket, lambda: api.call("workflows.preview", workflow=document, dccs=dccs)

    def _answered(self, ticket: int, answer: Any) -> None:
        if ticket != self._ticket:  # stale
            return
        self._ticket = 0
        failed = isinstance(answer, BaseException)
        self._problems = [] if failed else answer["problems"]
        self._previews = {} if failed else answer["previews"]
        self._failed = str(answer) if failed else ""
        self._show_problems()
        self._show_preview()
        self._show_state()

    def _errors(self) -> list[Mapping]:
        return [p for p in self._problems if p["severity"] == "error"]

    def _show_problems(self) -> None:
        by_node: dict[str, list[str]] = {}
        self.problem_menu.clear()
        for problem in self._problems:
            by_node.setdefault(problem["step"], []).append(problem["message"])
            text = self._problem_text(problem)
            action = self.problem_menu.addAction(text.replace("&", "&&"))
            action.triggered.connect(lambda _=False, s=problem["step"]: self._select(s))
        self.view.set_problems(by_node)
        self._show_chip()

    def _show_chip(self) -> None:
        count = len(self._problems)
        if self.checking:
            text, role = "Checking…", "status-muted"
        elif self._failed:
            text, role = "Not checked", "status-warning"
        elif count:
            text = _count(count, "problem")
            role = "status-danger" if self._errors() else "status-warning"
        else:
            text, role = "No problems", "status-live"
        self.chip.setText(text)
        self.chip.setToolTip("" if self.checking else self._failed)
        set_role(self.chip, role)

    def _problem_text(self, problem: Mapping) -> str:
        labels = {n.id: n.label for n in self.graph.nodes}
        text = problem["message"]
        if problem["step"] in labels:
            text = f"{labels[problem['step']]}: {text}"
        dccs = [display_name(d) for d in problem.get("dccs") or ()]
        if dccs and len(dccs) < len(self._previews):
            more = f" and {len(dccs) - 3} more" if len(dccs) > 3 else ""
            text += f" (in {', '.join(dccs[:3])}{more})"
        return text

    def _open_problems(self) -> None:
        if self._problems:
            self.problem_menu.popup(self.chip.mapToGlobal(self.chip.rect().bottomLeft()))

    def _select(self, node_id: str) -> None:
        self.commit()
        if node_id in self.view.node_items:
            self.view.select([node_id])

    def _preview_in(self, dcc: str) -> None:
        self.dcc = dcc
        self._show_preview()

    def _show_preview(self) -> None:
        """Grey what the picked DCC does not run, and say it in a line under the logos."""
        preview = self._previews.get(self.dcc) or {}
        left_out = [*preview.get("unavailable", ()), *preview.get("skipped", ())]
        self.view.set_preview(preview.get("unavailable", ()), preview.get("skipped", ()))
        self.view.set_added(preview.get("added", ()))
        name = display_name(self.dcc) if self.dcc else ""
        if not self.dcc:
            note = "Pick a DCC to see what runs there."
        elif not preview:
            note = ""  # not answered yet; a failed check shows in the chip
        elif self._errors():
            note = f"Fix the problems to see what runs in {name}."
        elif "error" in preview:
            note = f"Does not run in {name}: {preview['error']}"
        elif preview["fallback"]:
            note = f"No extract of this publish runs in {name}: the scene file is published."
        elif left_out:
            verb = "does" if len(left_out) == 1 else "do"
            note = f"{_count(len(left_out), 'step')} {verb} not run in {name}."
        else:
            note = f"Every step runs in {name}."
        self.note.setText(note)
        self.note.setToolTip(note)

    # -- saving ----------------------------------------------------------------------------

    def save(self) -> bool:
        """Write the graph. True when the file now holds it."""
        self.commit()
        refused = self.panel.problems()
        if refused:
            tell(self, "Not saved yet", "\n".join(refused))
            return False
        try:
            if self.checking:  # Save goes by the graph as it is now, not as last checked
                self._check_now()
            if self._errors():
                tell(self, "Not saved yet", _listed(self._errors()))
                return False
            return self._write(self._hash)
        except _Closing:  # nobody is left to tell
            return False

    def _wait(self, call: Callable[[], Any]) -> Any:
        """The answer of ``call``, made on a worker thread. Raises :class:`_Closing` when
        the window closed before there was one, and what ``call`` raised."""

        def answered() -> tuple[Any, Exception | None]:
            try:
                return call(), None
            except Exception as error:  # apart from the RuntimeError of a closed window
                return None, error

        try:
            answer, error = self.background.wait(answered)
        except RuntimeError:
            raise _Closing from None
        if error is not None:
            if self._closed:
                raise _Closing from error
            raise error
        return answer

    def _check_now(self) -> None:
        ticket, preview = self._new_check()
        try:
            answer = self._wait(preview)
        except _Closing:
            raise
        except Exception as error:  # shown in the chip, as after the check of an edit
            answer = error
        if self._closed:
            raise _Closing
        self._answered(ticket, answer)

    def _write(self, expected_hash: str | None, *, overwrite: bool = False, name: str = "") -> bool:
        """Save, asking what to do when the file is not the one that was opened. ``name`` is
        the one to save under when it is not the graph's: that becomes its name once the
        file is written."""
        graph, name = self.graph, name or self.graph.name
        document = {**graph.to_document(), "name": name}
        layout = graph.to_layout() if graph.layout_dirty or expected_hash is None else None
        self._show_saving(True)
        try:
            answer = self._wait(
                lambda: self.api.call(
                    "workflows.save",
                    workflow=document,
                    layout=layout,
                    expected_hash=expected_hash,
                    overwrite=overwrite,
                )
            )
        except HubError as error:
            self._show_saving(False)  # before a question is asked
            reason = error.data.get("reason")
            if reason == "conflict":
                return self._conflict()
            if reason == "deleted":
                text = "Someone deleted this publish since you opened it."
                if ask(self, f"{name} is gone", text, "Save as new", "Cancel") == "Save as new":
                    return self._write(None)
                return False
            if reason == "exists":
                other = ask_name(self, name)
                return bool(other) and self._write(None, name=other)
            tell(self, "Not saved", error.message)
            return False
        finally:
            self._show_saving(False)
        self._hash = answer["hash"]
        graph.name = name  # no edit: undo does not take a file's name back
        graph.mark_saved(answer["version"], document, layout)
        self._show_state()
        if answer["saved"] or layout is not None:
            self.saved.emit(name)
        return True

    def _show_saving(self, saving: bool) -> None:
        if saving != self._saving:
            self._saving = saving
            if not self._closed:
                self._show_state()

    def _conflict(self) -> bool:
        name = self.graph.name
        text = (
            "It was changed by someone else since you opened it. Reload to see their version, "
            "or save yours over it."
        )
        choice = ask(self, f"{name} has changed", text, "Reload", "Save over it", "Cancel")
        if choice == "Save over it":
            return self._write(self._hash, overwrite=True)
        if choice == "Reload":
            text = "Your changes since you opened it are lost."
            if ask(self, f"Reload {name}?", text, "Reload", "Cancel") == "Reload":
                self.open_workflow(name)
        return False

    # -- closing ---------------------------------------------------------------------------

    def reject(self) -> None:
        """Escape and the window's close button come here."""
        self.commit()
        graph = self.graph
        if graph.dirty or graph.layout_dirty:
            text = f"{graph.label or graph.name} has changes that are not saved."
            if not graph.dirty and self._hash is not None:
                text = "You moved steps. Save where they are?"
            choice = ask(self, "Save your changes?", text, "Save", "Discard", "Cancel")
            if choice == "Cancel" or (choice == "Save" and not self.save()):
                return
        super().reject()

    def done(self, result: int) -> None:
        self._closed = True
        self._timer.stop()
        self._ticket = 0
        if self._own_background:
            self.background.shutdown()
        super().done(result)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        # Enter ends a field; a dialog would also press its first button.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)


def _listed(problems: Sequence[Mapping]) -> str:
    return "\n".join(
        f"{p['step']}: {p['message']}" if p["step"] else p["message"] for p in problems
    )


def _scrolling(page: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setMinimumWidth(300)
    frame = set_role(QFrame(), "panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(page)
    area.setWidget(frame)
    return area
