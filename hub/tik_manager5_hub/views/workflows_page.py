"""Settings > Project > Publish Workflows (TM5-199): the project's advanced publishes.

The page lists the workflow files with the places that use each and what reading the file
found. It opens a workflow in the graph editor, makes a new one (empty, or from a category's
lists), copies one, says who uses one, and deletes one (the file moves to ``_deleted``).
Everything here is written at once, not by the window's Apply: the files and the choices of
who uses them are not settings.

The graph editor is imported when a graph is opened, never with this page.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.core.iters import zip_equal
from tik_manager5.core.settings import category_names
from tik_manager5.workflows.model import DEFAULT_NAME, valid_name
from tik_manager5_hub import theme
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.graph.names import NAME_RULE, workflow_name_problem
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog, confirm
from tik_manager5_hub.views.node_icons import node_icon
from tik_manager5_hub.views.picker_dialog import tree_rows
from tik_manager5_hub.views.settings_dialog import _Page, managed_by
from tik_manager5_hub.workers import Background, Closing, wait_for

if TYPE_CHECKING:
    from tik_manager5_hub.views.graph_editor import GraphEditor

__all__ = ["WorkflowsPage"]

HELP = (
    "An advanced publish is a publish built as a graph. A category uses one when it is "
    "chosen here or in the category's window."
)
#: The column whose click says what is wrong with a file.
CHECK = 3
NOBODY = "Nobody yet"
#: What the places of ``default`` say after those that name it.
EVERYWHERE_ELSE = "every category without a choice of its own"
ID_ROLE = Qt.ItemDataRole.UserRole
#: What a call fails with. In this process a file that cannot be moved or read (open in
#: another program, say) comes as the ``OSError`` itself.
FAILURES = (HubError, OSError)


def _reason(error: Exception) -> str:
    if isinstance(error, HubError):
        return error.message
    return getattr(error, "strerror", None) or str(error)


def _said(api: HubApi, method: str, **params: Any) -> Any:
    """``api.call`` for a form's ``apply``, which shows a :class:`HubError` and no other."""
    try:
        return api.call(method, **params)
    except OSError as error:
        raise HubError(_reason(error)) from error


def _misnamed(name: str) -> str:
    """What to do about a file whose name no workflow may have; "" for a good name."""
    if valid_name(name):
        return ""
    return f"Rename {name}.json in the project's .tik/workflows folder first. {NAME_RULE}"


class _Untold(Exception):
    """A delete failed, and whether the file is still there cannot be read."""


# -- saying who uses a workflow ------------------------------------------------------------


def _count(number: int, what: str) -> str:
    return f"{number} {what}{'s' * (number != 1)}"


def _and(words: Sequence[str]) -> str:
    return " and ".join(x for x in (", ".join(words[:-1]), words[-1]) if x)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _where(user: Mapping[str, Any]) -> str:
    return f"in {user['path'] or 'the whole project'}"


def _places(users: Iterable[Mapping[str, Any]], split: Iterable[str]) -> list[str]:
    """One phrase for each place: "Model and Rig in Assets/Hero". ``split`` are the places
    that also name categories: there, "*" is every *other* category."""
    split = set(split)
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for user in users:
        grouped.setdefault(user["record_id"], []).append(user)
    out = []
    for record_id, here in grouped.items():
        names = [u["category"] for u in here if u["category"] != "*"]
        if len(names) < len(here):
            names.append("every other category" if record_id in split else "every category")
        out.append(f"{_and(names)} {_where(here[0])}")
    return out


def _split(users: Iterable[Mapping[str, Any]]) -> set[str]:
    return {u["record_id"] for u in users if u["category"] != "*"}


def _default_places(users: Sequence[Mapping[str, Any]]) -> tuple[list[str], str]:
    """The places that publish with the project's ``default``, and what is chosen instead of
    it for every category in the whole project ("" when nothing is)."""
    split = _split(users)
    places = _places([u for u in users if u["name"] == DEFAULT_NAME], split)
    every = [u for u in users if u["category"] == "*"]
    chosen = [u for u in every if u["kind"] == "project" and u["name"] != DEFAULT_NAME]
    if not chosen:
        return [*places, EVERYWHERE_ELSE], ""
    # A place's own choice counts whole: where it names no other category, those use default.
    named = {u["record_id"] for u in every}
    alone = {u["record_id"]: u for u in users if u["record_id"] not in named}
    places += [f"every other category {_where(u)}" for u in alone.values()]
    return places, f"{chosen[0]['name']} is chosen for {_places(chosen, split)[0]}"


def _then_uses(
    user: Mapping[str, Any],
    users: Sequence[Mapping[str, Any]],
    removed: Iterable[Mapping[str, Any]],
    hidden: int,
) -> Mapping[str, Any] | None:
    """The choice that counts for ``user``'s place and category once the ``removed`` ones are
    gone, when that is another advanced publish; None for the lists, the project's
    ``default``, and when it cannot be told in one sentence. ``users`` are all the choices."""
    gone = {(u["record_id"], u["category"]) for u in removed}
    left = [u for u in users if (u["record_id"], u["category"]) not in gone]
    category, path = user["category"].casefold(), user["path"]
    while True:
        here = {u["category"].casefold(): u for u in left if u["path"] == path}
        if here:
            break  # it counts whole: what is above it does not
        if not path or hidden:  # a place that may not be seen may choose in between
            return None
        path = path.rpartition("/")[0]
    if len({u["record_id"] for u in here.values()}) > 1:
        return None  # two places with one path
    if category == "*" and len(here) > 1:
        return None  # not one answer for every category
    found = here.get(category) or here.get("*")
    return None if found is None or found["name"] == DEFAULT_NAME else found


def _then(
    asked: Sequence[Mapping[str, Any]],
    users: Sequence[Mapping[str, Any]],
    hidden: int,
) -> tuple[list[str], int]:
    """Once the choices ``asked`` are removed: a sentence for each place that then publishes
    with another advanced publish, and how many of ``asked`` that leaves unsaid."""
    split = _split(users)
    grouped: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    found = {}
    for user in asked:
        then = _then_uses(user, users, asked, hidden)
        if then is not None:
            key = (user["record_id"], then["record_id"], then["category"])
            grouped.setdefault(key, []).append(user)
            found[key] = then
    one_place = len({u["record_id"] for u in asked}) == 1
    out = []
    for key, here in grouped.items():
        then = found[key]
        who = _places(here, split)[0]
        if one_place:  # it is named beside the sentence
            who = who[: -len(f" {_where(here[0])}")]
        there = then["record_id"] == here[0]["record_id"]
        where = "there for every other category" if there else f"for {_places([then], split)[0]}"
        verb = "publishes" if len(here) == 1 else "publish"
        out.append(f"{_capital(who)} then {verb} with {then['name']}, chosen {where}.")
    return out, len(asked) - sum(map(len, grouped.values()))


def _hidden(number: int) -> str:
    return f"{_count(number, 'selection')} you may not see" if number else ""


def _problem_lines(problems: Iterable[Mapping[str, Any]]) -> str:
    return "\n".join(
        f"{p['step']}: {p['message']}" if p.get("step") else p["message"] for p in problems
    )


class _KeepColour(QStyledItemDelegate):
    """A cell with a colour of its own keeps it in the picked row."""

    def initStyleOption(self, option, index) -> None:  # noqa: N802 (Qt)
        super().initStyleOption(option, index)
        ink = index.data(Qt.ItemDataRole.ForegroundRole)
        if ink is not None:
            option.palette.setBrush(QPalette.ColorRole.HighlightedText, ink)


@dataclass(frozen=True)
class _DeleteQuestion:
    """What Delete asks. Two are equal when the same places would be touched."""

    text: str
    #: The places that use it, a line each.
    lines: tuple[str, ...] = ()
    #: The choices to remove once the file is gone, and what each is called.
    users: tuple[Mapping[str, Any], ...] = ()
    names: tuple[str, ...] = ()
    hidden: int = 0


# -- the page ------------------------------------------------------------------------------


class WorkflowsPage(_Page):
    """The project's workflows. ``dialog`` is the settings window."""

    def __init__(self, dialog):
        super().__init__("Publish Workflows", HELP)
        self.dialog = dialog
        self.api: HubApi = dialog.api
        self.can_edit = (dialog.resolved.get("can_write") or {}).get("project", True)
        self._rows: list[dict[str, Any]] = []
        #: What reading a file found, for those the person asked about.
        self._problems: dict[str, str] = {}

        self.managed = QLabel("" if self.can_edit else managed_by(dialog.resolved, "project"))
        set_role(self.managed, "mono")
        self.managed.setVisible(not self.can_edit)
        self.add(self.managed)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Steps", "Used by", "Check"])
        for column in range(4):
            self.table.horizontalHeaderItem(column).setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(220)
        self.table.setStyleSheet("QTableView::item { padding: 0 5px; }")  # under the headers
        self.table.setItemDelegate(_KeepColour(self.table))
        self.table.itemSelectionChanged.connect(self._picked)
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.cellDoubleClicked.connect(lambda _row, _column: self._run(self.open_graph))
        self.add(self.table, 1)

        self.empty = QLabel("This project has no advanced publish yet. New… makes one.")
        self.detail = QLabel()
        self.problem = QLabel()
        for label in (self.empty, self.detail, self.problem):
            label.setTextFormat(Qt.TextFormat.PlainText)  # names and problems are not HTML
            label.setWordWrap(True)
            set_role(label, "danger" if label is self.problem else "muted")
            label.hide()
            self.add(label)

        #: The buttons that need a file with a proper name, and what each says it does.
        self._tips: dict[QPushButton, str] = {}

        def button(text: str, tip: str, act, *, of_row: bool = True) -> QPushButton:
            made = QPushButton(text)
            made.setToolTip(tip if self.can_edit else self.managed.text())
            made.clicked.connect(lambda: self._run(act) if of_row else act())
            row.addWidget(made)
            return made

        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        self.open_button = button("Open graph", "Edit the picked one as a graph", self.open_graph)
        set_role(self.open_button, "primary")
        self.new_button = button(
            "New…", "Start from nothing or from a category's lists", self.new, of_row=False
        )
        self.duplicate_button = button(
            "Duplicate", "Save a copy under another name", self.duplicate
        )
        self.used_button = button(
            "Used by…", "The places and categories that publish with it", self.used_by
        )
        row.addStretch(1)
        self.delete_button = button(
            "Delete", "Move it to the project's _deleted folder", self.delete
        )
        self.add(holder)
        for made in (self.open_button, self.duplicate_button, self.delete_button):
            self._tips[made] = made.toolTip()
        self._picked()
        self.fill_later = self.refresh

    def apply_search(self, words: list[str]) -> int:
        """A search does not read the workflows: the page fills itself when it is shown."""
        fill, self.fill_later = self.fill_later, None
        try:
            return super().apply_search(words)
        finally:
            self.fill_later = fill

    # -- reading ---------------------------------------------------------------------------

    def refresh(self, name: str = "") -> None:
        """Read the workflows again. ``name`` is the one to pick; else the one picked stays."""
        self.fill_later = None
        keep = name or self.current()
        self.show_problem("")
        self._problems = {}
        try:
            self._rows = self._read()
        except FAILURES as error:
            self._rows = []
            self.show_problem(f"Could not read the project's workflows: {_reason(error)}")
        self._show_rows()
        self.empty.setVisible(not self._rows and self.problem.isHidden())
        names = [row["name"] for row in self._rows]
        if names:
            self.table.selectRow(names.index(keep) if keep in names else 0)
        self._picked()

    def _read(self) -> list[dict[str, Any]]:
        found = self.api.call("workflows.list")["workflows"]
        if not found:
            return []
        everyone = self.api.call("workflows.users")
        users, split = everyone["users"], _split(everyone["users"])
        rows = []
        for flow in found:
            name = flow["name"]
            # The count over all workflows does not say whose they are.
            hidden = everyone["hidden"] and self.api.call("workflows.users", name=name)["hidden"]
            places = _places([u for u in users if u["name"] == name], split)
            instead = ""
            if name == DEFAULT_NAME:
                places, instead = _default_places(users)
            used = " and ".join(x for x in ("; ".join(places), _hidden(hidden)) if x)
            check = "OK"
            if flow["errors"] or flow["warnings"]:
                check = (
                    _count(flow["errors"], "error")
                    if flow["errors"]
                    else _count(flow["warnings"], "warning")
                )
            rows.append(
                {
                    "name": name,
                    "steps": flow["steps"],
                    "used_by": _capital(used) or (f"Nobody: {instead}" if instead else NOBODY),
                    "check": check,
                }
            )
        return rows

    def _cell_clicked(self, at: int, column: int) -> None:
        """A click on Check says what reading that file found. No file is read before."""
        row = self._rows[at]
        name = row["name"]
        if column != CHECK or row["check"] == "OK":
            return
        if name not in self._problems:
            try:
                why = wait_for(self.dialog.background, partial(self._why, name))
            except Closing:
                return
            self._problems[name] = why
            self.table.item(at, CHECK).setToolTip(why)
        self._picked()

    def _why(self, name: str) -> str:
        """The problems reading a file found, a line each."""
        rename = _misnamed(name)
        # workflows.get refuses a name that cannot be a workflow's without reading the file.
        method = "workflows.check" if rename else "workflows.get"
        try:
            found = _problem_lines(self.api.call(method, name=name)["problems"])
        except FAILURES as error:
            found = _reason(error)
        return "\n".join(x for x in (found, rename) if x)

    def _show_rows(self) -> None:
        palette = theme.current()
        self.table.setRowCount(0)
        for at, row in enumerate(self._rows):
            self.table.insertRow(at)
            name, steps, used, check = (str(value) for value in row.values())
            colour = {"OK": "live"}.get(check, "danger" if "error" in check else "warning")
            for column, (text, tip, ink) in enumerate(
                (
                    (name, name, ""),
                    (steps, "", ""),
                    (used, used, "muted" if used.startswith("Nobody") else ""),
                    (check, "" if check == "OK" else "Click to see why", colour),
                )
            ):
                item = QTableWidgetItem(text)
                item.setToolTip(tip)
                if ink:
                    item.setForeground(QColor(palette[ink]))
                self.table.setItem(at, column, item)

    def rows(self) -> list[dict[str, Any]]:
        """What the table shows: name, steps, used_by and check of each workflow."""
        return [dict(row) for row in self._rows]

    def current(self) -> str:
        """The picked workflow's name, "" for none."""
        items = self.table.selectedItems()
        return items[0].text() if items else ""

    def _picked(self) -> None:
        name = self.current()
        for button in (
            self.open_button,
            self.duplicate_button,
            self.used_button,
            self.delete_button,
        ):
            button.setEnabled(self.can_edit and bool(name))
        rename = _misnamed(name) if name and self.can_edit else ""
        for button, tip in self._tips.items():
            button.setToolTip(rename or tip)
            if rename:
                button.setEnabled(False)
        self.new_button.setEnabled(self.can_edit)
        check = next((row["check"] for row in self._rows if row["name"] == name), "OK")
        text = f"Click {check} to see what is wrong with {name}." if check != "OK" else ""
        if name in self._problems:
            text = f"{name}:\n{self._problems[name]}"
        elif rename:
            text = f"{rename}\n{text}"
        self.detail.setText(text)
        self.detail.setVisible(bool(text))

    def _run(self, act) -> None:
        if self.current():
            act(self.current())

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def _refresh_and_say(self, text: str) -> None:
        """Read the workflows again, and say ``text`` after what that had to say."""
        self.refresh()
        self.show_problem("\n".join(x for x in (self.problem.text(), text) if x))

    def _refuse_misnamed(self, name: str) -> bool:
        """Say that the file has to be renamed first, when it has to be."""
        rename = _misnamed(name)
        if rename:
            self.show_problem(rename)
        return bool(rename)

    # -- the graph -------------------------------------------------------------------------

    def _editor(self) -> GraphEditor | None:
        """A new editor window; None, with the reason, when the plugins cannot be listed."""
        from tik_manager5_hub.views.graph_editor import GraphEditor

        self.show_problem("")
        try:
            catalog = wait_for(self.dialog.background, self.dialog.read_catalog)
        except Closing:
            return None
        except FAILURES as error:
            self.show_problem(f"Could not list the publish plugins: {_reason(error)}")
            return None
        editor = GraphEditor(
            self.api, catalog, parent=self.dialog, background=self.dialog.background
        )
        editor.saved.connect(self.refresh)
        return editor

    def open_graph(self, name: str, exec_dialog: bool = True) -> GraphEditor | None:
        """Edit a workflow. None when it cannot be opened: the editor says why. Without
        ``exec_dialog`` the window is returned and not shown."""
        if not self.can_edit or self._refuse_misnamed(name):
            return None
        editor = self._editor()
        if editor is None:
            return None
        if not editor.open_workflow(name):
            editor.done(QDialog.DialogCode.Rejected)
            editor.deleteLater()
            return None
        return self._show(editor, exec_dialog)

    @staticmethod
    def _show(window: QDialog, exec_dialog: bool) -> Any:
        """Show a window until it is closed, so the project cannot change under it."""
        if exec_dialog:
            window.exec()
            window.deleteLater()
        return window

    def new(self, category: str | None = None, exec_dialog: bool = True) -> GraphEditor | None:
        """Ask for a name and what to start from (``category`` picks that one's lists), and
        open the editor on it. Nothing is written until it is saved there."""
        if not self.can_edit:
            return None
        names = self.categories()
        form = FormDialog(
            self,
            "New advanced publish",
            "It opens as a graph. Nothing is written until you save it there.",
            action="Open graph",
        )
        field = form.add_text("name", "Name")
        form.add_hint("rule", NAME_RULE)
        starts = [("Empty", "empty")] + [("From the category", "category")] * bool(names)
        start = form.add_choice(
            "start", "Start", starts, "category" if category is not None else "empty"
        )
        picker = form.add_choice("category", "Category", [(c, c) for c in names], category)

        def problem(_form: FormDialog) -> str:
            from_category = start.currentData() == "category"
            picker.setEnabled(from_category)
            field.setPlaceholderText(
                "Leave empty to name it after the category" if from_category else ""
            )
            if from_category and not field.text().strip():
                return ""
            return self._name_problem(field.text())

        def document(values: FormDialog) -> dict[str, Any]:
            name = values.value("name").strip()
            if values.value("start") == "empty":
                return {"name": name, "version": 1, "steps": []}
            category = values.value("category")
            found = _said(self.api, "workflows.from_category", category=category)
            return {**found["workflow"], "name": name or found["name"]}

        form.validate, form.apply = problem, document
        form.background = self.dialog.background
        accepted = form.exec() == QDialog.DialogCode.Accepted
        form.deleteLater()
        editor = self._editor() if accepted else None
        if editor is None:
            return None
        editor.open_document(form.result_value, name=form.result_value["name"])
        return self._show(editor, exec_dialog)

    def categories(self) -> list[str]:
        """The project's categories, without the archived ones."""
        items = self.dialog.resolved.get("items", [])
        return category_names({i["key"]: i["value"] for i in items if i["section"] == "categories"})

    def _name_problem(self, text: str) -> str:
        return workflow_name_problem(text.strip(), [row["name"] for row in self._rows])

    # -- copying and deleting --------------------------------------------------------------

    def duplicate(self, name: str) -> bool:
        """Save a copy under a name the person gives. Nobody uses the copy yet. After any
        refusal the page is read again: someone else may have changed the files."""
        if not self.can_edit or self._refuse_misnamed(name):
            return False
        self.show_problem("")
        try:
            found = self.api.call("workflows.get", name=name)
        except FAILURES as error:
            self._refresh_and_say(f"{name} cannot be copied: {_reason(error)}")
            return False
        if found["hash"] is None:  # a copy would drop the steps that could not be read
            errors = [p for p in found["problems"] if p["severity"] == "error"]
            self._refresh_and_say(
                f"{name} cannot be copied. Its file has errors:\n{_problem_lines(errors)}"
            )
            return False
        taken = {row["name"] for row in self._rows}
        numbers = range(2, len(taken) + 3)
        free = next(n for n in (f"{name[:60]}_{i}" for i in numbers) if n not in taken)
        form = FormDialog(
            self,
            f"Duplicate {name}",
            "The copy is saved under a new name. Nobody uses it until it is chosen.",
            action="Duplicate",
        )
        field = form.add_text("name", "Name", free)
        form.add_hint("rule", NAME_RULE)
        field.selectAll()
        form.validate = lambda _form: self._name_problem(field.text())
        form.apply = lambda values: _said(
            self.api,
            "workflows.save",
            workflow={**found["workflow"], "name": values.value("name").strip(), "version": 1},
            layout=found["layout"],
        )
        form.background = self.dialog.background
        refused: list[str] = []
        form.problem_shown.connect(refused.append)
        accepted = form.exec() == QDialog.DialogCode.Accepted
        form.deleteLater()
        if accepted:
            self.refresh(form.result_value["name"])
        elif refused:
            self.refresh()
        return accepted

    def delete(self, name: str) -> bool:
        """Ask, then move the file to the ``_deleted`` folder. The places that chose it are
        named first, and their choice is removed after it: a publish does not run while it
        names a file that is gone."""
        if not self.can_edit or self._refuse_misnamed(name):
            return False
        self.show_problem("")
        news = ""
        while True:
            try:
                asked = self._delete_question(name)
            except FAILURES as error:
                self.show_problem(_reason(error))
                return False
            outcome: dict[str, Any] = {}
            accepted = confirm(
                self,
                f"Delete {name}?",
                news + asked.text,
                "\n".join(asked.lines),
                action="Delete",
                danger=True,
                apply=partial(self._delete, name, asked, outcome),
                background=self.dialog.background,
            )
            if not outcome.get("changed"):
                break
            news = "The places that use it changed meanwhile, so nothing was deleted yet. "
        problem = outcome.get("problem", "")
        self._refresh_and_say(problem)
        if accepted and problem:
            self._tell(f"{name} was deleted", problem)
        return accepted

    def _delete_question(self, name: str) -> _DeleteQuestion:
        """What to ask before ``name`` is deleted, from who uses it now."""
        kept = "The file is kept in the project's _deleted folder."
        answer = self.api.call("workflows.users")
        everyone = answer["users"]
        if name == DEFAULT_NAME:  # the places that name it go on with the built-in one
            places, instead = _default_places(everyone)
            text = f"{_capital(EVERYWHERE_ELSE)} goes back to its own lists."
            if instead and not places:
                text = f"Nobody publishes with it: {instead}."
            elif instead:
                text = "The places below go back to their category's lists."
            lines = tuple(map(_capital, places)) if instead else ()
            return _DeleteQuestion(f"{text} {kept}", lines)
        found = self.api.call("workflows.users", name=name)
        users, hidden = found["users"], found["hidden"]
        if users:
            builtin = self.api.call("workflows.get", name=DEFAULT_NAME)["builtin"]
            then = (
                "go back to their category's lists, or to"
                if builtin
                else "then publish with the project's default advanced publish, or with"
            )
            said, unsaid = _then(users, everyone, answer["hidden"])
            if unsaid:
                which = "The other places below" if said else "The places below"
                said.append(f"{which} {then} what is chosen for the place above them.")
            text = " ".join(["It is still used.", *said, kept])
        elif hidden:
            text = f"It is still used. {kept}"
        else:
            text = f"Nobody uses it. {kept}"
        split = _split(everyone)
        lines = [_capital(place) for place in _places(users, split)]
        if hidden:
            lines.append(
                f"{_hidden(hidden)}: publishes there stop until someone who sees the place "
                "chooses again."
            )
        names = tuple(_capital(_places([user], split)[0]) for user in users)
        return _DeleteQuestion(text, tuple(lines), tuple(users), names, hidden)

    def _delete(
        self, name: str, asked: _DeleteQuestion, outcome: dict[str, Any], _form: FormDialog
    ) -> None:
        """Delete ``name`` after the yes to ``asked``. ``outcome`` gets ``changed`` when the
        places are not the ones asked about (nothing is done then), and the ``problem`` to
        show. The choices are removed last, so a delete that fails loses none. It runs off the
        UI thread and reads no widget."""
        outcome.clear()
        lost = ""
        try:
            if self._delete_question(name) != asked:
                outcome["changed"] = True
                return
            self._check_rights(asked.users)
            used = bool(asked.users or asked.hidden)
            lost = self._remove_file(name, used)
        except FAILURES as error:
            still = " The places that use it still do." if asked.users else ""
            outcome["problem"] = f"{name} was not deleted: {_reason(error)}{still}"
            raise HubError(outcome["problem"]) from error
        except _Untold as error:
            outcome["problem"] = str(error)
            raise HubError(outcome["problem"]) from error
        left = []
        for user, place in zip_equal(asked.users, asked.names):
            try:
                self.api.call(
                    "workflows.select",
                    record_id=user["record_id"],
                    name=None,
                    categories=[user["category"]],
                )
            except FAILURES as error:
                left.append(f"{place}: {_reason(error)}")
        if lost:
            outcome["problem"] = lost
        if left:
            outcome["problem"] = "\n".join(
                [
                    *([lost] if lost else []),
                    f"{name} was deleted, but its choice could not be removed everywhere. "
                    "A publish from a DCC there is refused until someone chooses again:",
                    *left,
                ]
            )

    def _remove_file(self, name: str, used: bool) -> str:
        """Delete the file. "" when that was answered; what to say when it was not, but the
        file is gone all the same. Raises when it is still there, or nobody can tell: a share
        that is away lists no workflows, so an empty list does not say that the file is gone."""
        try:
            self.api.call("workflows.delete", name=name, force=used)
            return ""
        except FAILURES as error:
            why = _reason(error).rstrip(".")
            unknown = (
                f"Whether {name} was deleted is not known ({why}). No choice was removed. "
                "Look again when the project's folder answers."
            )
            try:
                found = self.api.call("workflows.list")["workflows"]
            except FAILURES as unread:
                raise _Untold(
                    f"{unknown} The project's workflows could not be read again either: "
                    f"{_reason(unread)}"
                ) from error
            if not found:
                raise _Untold(unknown) from error
            if name in [flow["name"] for flow in found]:
                raise
            return (
                f"{name} was deleted: its file is gone. Whether this delete did it is not "
                f"known ({why})."
            )

    def _check_rights(self, users: Sequence[Mapping[str, Any]]) -> None:
        """Raise when the choice of one of these places may not be removed, or a workflow may
        not be deleted."""
        if not users:
            return
        checks = [{"action": "annotate.metadata", "target_id": i} for i in _records(users)]
        project = ((self.api.project or {}).get("projects") or [{}])[0]
        checks.append({"action": "manage_settings", "target_id": project.get("id")})
        for answer in self.api.call("access.can", checks=checks)["results"]:
            if not answer["allowed"]:
                raise HubError(answer["reason"])

    def _tell(self, title: str, text: str) -> None:
        """A message with only OK."""
        form = FormDialog(self, title, text)
        form.cancel_button.hide()
        form.exec()
        form.deleteLater()

    # -- who uses it -----------------------------------------------------------------------

    def used_by(self, name: str, exec_dialog: bool = True) -> UsedByDialog | None:
        """Show the places that use a workflow, to add and remove some."""
        if not self.can_edit:
            return None
        self.show_problem("")
        try:
            window = UsedByDialog(
                self.api,
                name,
                self.categories(),
                parent=self.dialog,
                background=self.dialog.background,
            )
        except FAILURES as error:
            self.show_problem(_reason(error))
            return None
        window.changed.connect(self.refresh)
        return self._show(window, exec_dialog)


def _records(users: Iterable[Mapping[str, Any]]) -> list[str]:
    return list(dict.fromkeys(u["record_id"] for u in users))


def _framed(*widgets: QWidget) -> QFrame:
    card = set_role(QFrame(), "card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(8, 8, 8, 8)
    for widget in widgets:
        layout.addWidget(widget)
    return card


class UsedByDialog(QDialog):
    """The places that publish with the workflow ``name``. Each change is written at once,
    off the UI thread with a ``background``. Raises one of ``FAILURES`` when the project cannot
    be read."""

    changed = Signal()

    def __init__(
        self,
        api: HubApi,
        name: str,
        categories: Sequence[str],
        *,
        parent=None,
        background: Background | None = None,
    ):
        super().__init__(parent)
        self.api, self.name, self.background = api, name, background
        self.setWindowTitle(f"Used by - {name}")
        self.resize(720, 640)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(8)

        def label(text: str, role: str) -> QLabel:
            made = QLabel(text)
            made.setTextFormat(Qt.TextFormat.PlainText)
            made.setWordWrap(True)
            return set_role(made, role)

        outer.addWidget(label(f"Used by: {name}", "title"))
        outer.addWidget(
            label("These places publish with it instead of their category's lists.", "muted")
        )
        self.listing = QListWidget()
        set_role(self.listing, "plugin-list")
        self.listing.setMaximumHeight(150)
        self.listing.itemSelectionChanged.connect(self._show_buttons)
        outer.addWidget(self.listing)
        self.nobody = label("Nobody uses it yet.", "muted")
        outer.addWidget(self.nobody)
        self.hidden = label("", "muted")
        outer.addWidget(self.hidden)
        self.remove_button = QPushButton("Remove")
        self.remove_button.setToolTip("This place no longer chooses it")
        self.remove_button.clicked.connect(self.remove)
        #: What the picked place publishes with after Remove, when it is not its lists.
        self.then = label("", "muted")
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.remove_button)
        row.addWidget(self.then, 99)
        row.addStretch(1)  # the button keeps its size when there is nothing to say
        outer.addLayout(row)

        outer.addSpacing(10)
        outer.addWidget(label("Use it in another place", "title"))
        columns = QHBoxLayout()
        columns.setSpacing(14)
        where, what = QVBoxLayout(), QVBoxLayout()
        columns.addLayout(where, 3)
        columns.addLayout(what, 2)
        where.addWidget(label("Place", "section"))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setToolTip("The whole project, or one subproject or task and all below it")
        self.tree.itemSelectionChanged.connect(self._show_buttons)
        where.addWidget(_framed(self.tree), 1)
        what.addWidget(label("Categories", "section"))
        self.every = QCheckBox("Every category")
        self.every.toggled.connect(self._every_toggled)
        self.boxes = QListWidget()
        set_role(self.boxes, "people")  # a list of ticks
        for category in categories:
            item = QListWidgetItem(category, self.boxes)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
        self.boxes.itemChanged.connect(lambda _item: self._show_buttons())
        what.addWidget(_framed(self.every, self.boxes), 1)
        outer.addLayout(columns, 1)

        self.problem = label("", "danger")
        self.problem.hide()
        outer.addWidget(self.problem)
        footer = QHBoxLayout()
        self.add_button = set_role(QPushButton("Use it here"), "primary")
        self.add_button.setAutoDefault(False)
        self.add_button.clicked.connect(self.add)
        footer.addWidget(self.add_button)
        footer.addStretch(1)
        close = QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        outer.addLayout(footer)

        self._items: dict[str, QTreeWidgetItem] = {}
        self._everyone: Sequence[Mapping[str, Any]] = ()
        self._hidden_choices = 0
        self._show_tree()
        self._read()

    # -- showing ---------------------------------------------------------------------------

    def _show_tree(self) -> None:
        nodes = tree_rows(self.api.call("project.tree")["nodes"], ("project", "subproject", "task"))

        def add(parent: QTreeWidget | QTreeWidgetItem, parent_id: str | None) -> None:
            for node in nodes.get(parent_id, ()):
                whole = node["kind"] == "project"
                item = QTreeWidgetItem(parent, ["The whole project" if whole else node["label"]])
                item.setData(0, ID_ROLE, node["id"])
                icon = node_icon(node, self.devicePixelRatioF())
                if icon is not None:
                    item.setIcon(0, icon)
                self._items[node["id"]] = item
                add(item, node["id"])

        add(self.tree, None)
        self.tree.expandToDepth(1)
        self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _read(self) -> None:
        everyone = self.api.call("workflows.users")
        self._hidden_choices = everyone["hidden"]
        hidden = self.api.call("workflows.users", name=self.name)["hidden"]
        self.hidden.setText(f"{_hidden(hidden)}.")
        self.hidden.setVisible(bool(hidden))
        self._show_users(everyone["users"])

    def _show_users(self, everyone: Sequence[Mapping[str, Any]]) -> None:
        """List the places among ``everyone`` that use this workflow."""
        self._everyone = everyone
        users = [user for user in everyone if user["name"] == self.name]
        split = _split(everyone)
        self.listing.clear()
        for user in users:
            item = QListWidgetItem(_capital(_places([user], split)[0]), self.listing)
            item.setData(ID_ROLE, user)
        self.listing.setCurrentRow(0)
        self.listing.setVisible(bool(users))
        self.nobody.setVisible(not users and self.hidden.isHidden())
        self._show_buttons()

    def _show_buttons(self) -> None:
        self.remove_button.setVisible(self.listing.count() > 0)
        picked = [item.data(ID_ROLE) for item in self.listing.selectedItems()]
        self.remove_button.setEnabled(bool(picked))
        said, _unsaid = _then(picked, self._everyone, self._hidden_choices)
        self.then.setText(" ".join(said))
        self.then.setVisible(bool(said))
        ready = bool(self.tree.selectedItems()) and (self.every.isChecked() or self.ticked())
        self.add_button.setEnabled(bool(ready))
        self.add_button.setToolTip("" if ready else "Pick a place and tick its categories.")

    def _every_toggled(self, on: bool) -> None:
        self.boxes.setEnabled(not on)
        self._show_buttons()

    # -- choosing --------------------------------------------------------------------------

    def pick_place(self, record_id: str) -> None:
        self.tree.setCurrentItem(self._items[record_id])

    def tick(self, *categories: str) -> None:
        for item in self._boxes():
            on = item.text() in categories
            item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def ticked(self) -> list[str]:
        return [i.text() for i in self._boxes() if i.checkState() == Qt.CheckState.Checked]

    def _boxes(self) -> list[QListWidgetItem]:
        return [self.boxes.item(i) for i in range(self.boxes.count())]

    def add(self) -> bool:
        """Make the picked place publish with this workflow, in the ticked categories."""
        record_id = self.tree.currentItem().data(0, ID_ROLE)
        categories = None if self.every.isChecked() else self.ticked()
        chosen = {c.casefold() for c in categories or ()}
        replaced = [
            f"{_places([user], _split(self._everyone))[0]}: {user['name']}"
            for user in self._everyone
            if user["record_id"] == record_id
            and user["name"] != self.name
            and (categories is None or user["category"].casefold() in chosen)
        ]
        if replaced and not confirm(
            self,
            "Replace what is chosen?",
            f"This place already chooses another advanced publish. {self.name} replaces it:",
            "\n".join(_capital(line) for line in replaced),
            action="Replace",
        ):
            return False
        return self._select(record_id, self.name, categories)

    def remove(self) -> bool:
        """Remove the picked choice. What the place inherits then counts again."""
        items = self.listing.selectedItems()
        if not items:
            return False
        user = items[0].data(ID_ROLE)
        return self._select(user["record_id"], None, [user["category"]])

    def _select(self, record_id: str, name: str | None, categories: list[str] | None) -> bool:
        problem = ""
        try:
            answer = wait_for(
                self.background,
                lambda: self.api.call(
                    "workflows.select", record_id=record_id, name=name, categories=categories
                ),
            )
            self._show_users(answer["users"])
        except Closing:
            return False
        except FAILURES as error:
            problem = _reason(error)
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        if not problem:
            self.tick()
            self.every.setChecked(False)
            self.changed.emit()
        return not problem
