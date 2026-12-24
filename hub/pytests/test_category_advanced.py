"""The category window's Advanced publish… (TM5-199): its lists as a graph, and back."""

from __future__ import annotations

import sys
import threading

import pytest
from PySide6.QtWidgets import QLabel

from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.settings import UserSettings
from tik_manager5.workflows import WorkflowLibrary, parse_workflow
from tik_manager5_hub.api import HubError
from tik_manager5_hub.graph.model import BOX
from tik_manager5_hub.views import graph_editor
from tik_manager5_hub.views.category_publish import CategoryPublishDialog
from tik_manager5_hub.views.settings_dialog import SettingsDialog

LISTS = {"validations": ["ngons", "unique_names"], "extracts": ["source", "alembic"]}


def document(name, *plugins):
    steps = [{"id": plugin, "plugin": plugin} for plugin in plugins]
    return {"name": name, "label": name.title(), "version": 1, "steps": steps}


def write(library, name, *plugins):
    workflow, problems = parse_workflow(document(name, *plugins))
    assert not problems
    library.write(workflow, overwrite=True)


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window


@pytest.fixture
def library(project):
    return WorkflowLibrary.for_metadata_root(project[0] / ".tik")


@pytest.fixture
def said(monkeypatch):
    """What message boxes over the graph said."""
    texts: list[str] = []
    monkeypatch.setattr(
        graph_editor, "tell", lambda _parent, title, text: texts.append(f"{title} {text}")
    )
    return texts


@pytest.fixture
def asked(monkeypatch):
    """The questions asked over the graph. ``asked.answers`` are the choices to press, or
    functions that return one; without one the last choice, which changes nothing."""

    class Asked(list):
        answers: list = []

    found = Asked()
    found.answers = []

    def ask(_parent, title, text, *choices):
        found.append(f"{title} {text}")
        answer = found.answers.pop(0) if found.answers else choices[-1]
        answer = answer() if callable(answer) else answer
        assert answer in choices
        return answer

    monkeypatch.setattr(graph_editor, "ask", ask)
    return found


@pytest.fixture
def category(qtbot):
    """Opens the category window on a project."""

    def show(window, name="Model", definition=LISTS, **more):
        catalog = window.api.raw("plugins.catalog", handle=window.api.handle, actions=True)
        dialog = CategoryPublishDialog(name, definition, catalog, api=window.api, **more)
        qtbot.addWidget(dialog)
        return dialog

    return show


def project_id(window):
    nodes = window.api.call("project.tree")["nodes"]
    return next(n["id"] for n in nodes if n["kind"] == "project")


def select(window, name, *categories):
    window.api.call(
        "workflows.select",
        record_id=project_id(window),
        name=name,
        categories=list(categories) or None,
    )


def chosen(window):
    """What the project's own metadata selects."""
    users = window.api.call("workflows.users")["users"]
    return {u["category"]: u["name"] for u in users if u["kind"] == "project"}


def selected(window, name):
    """The workflow a category record called ``name`` publishes with."""
    nodes = window.api.call("project.tree")["nodes"]
    record = next(n["id"] for n in nodes if n["kind"] == "category" and n["label"] == name)
    return window.api.call("workflows.selected", record_id=record)


def task_of(window, name):
    """The task of the category record ``selected`` finds, and its path."""
    nodes = {n["id"]: n for n in window.api.call("project.tree")["nodes"]}
    record = next(n for n in nodes.values() if n["kind"] == "category" and n["label"] == name)
    return record["parent_id"]


def select_on(window, record_id, name, *categories):
    window.api.call("workflows.select", record_id=record_id, name=name, categories=list(categories))


def failing(monkeypatch, window, method, *errors):
    """Let the next calls of ``method`` raise ``errors``, one each."""
    left = list(errors)

    def answers(called, _params):
        if called == method and left:
            raise left.pop(0)

    transport(monkeypatch, window, answers)


def transport(monkeypatch, window, answers):
    """Let ``answers(method, params)`` answer, or refuse, before the engine."""
    real = window.api._transport

    def answering(method, params):
        answer = answers(method, params)
        return real(method, params) if answer is None else answer

    monkeypatch.setattr(window.api, "_transport", answering)


# -- the graph -------------------------------------------------------------------------------


def test_advanced_publish_opens_the_lists_as_a_graph(opened, category, library):
    dialog = category(opened)
    assert dialog.advanced_button.isEnabled() and dialog.advanced_line.isHidden()
    editor = dialog.open_advanced(exec_dialog=False)
    assert [n.plugin for n in editor.graph.rows] == ["ngons", "unique_names"]
    extracts = [n for n in editor.graph.nodes if n.kind == "extractor"]
    assert [n.plugin for n in extracts] == ["source", "alembic"]
    assert editor.graph.parents(extracts[0].id) == (BOX,)
    assert editor.graph.name == "model"
    assert library.names() == [] and chosen(opened) == {}


def test_unsaved_list_changes_are_in_the_graph(opened, category):
    dialog = category(opened)
    dialog.add_plugin("validator", "empty_groups")
    editor = dialog.open_advanced(exec_dialog=False)
    assert [n.plugin for n in editor.graph.rows] == ["ngons", "unique_names", "empty_groups"]


def test_a_refused_setting_is_said_before_the_graph_opens(opened, category):
    dialog = category(opened, "Animation", {"validations": [], "extracts": ["alembic"]})
    dialog.form.editors[("Animation", "sub_steps")][0].setText("0")
    assert dialog.open_advanced(exec_dialog=False) is None
    assert "Sub Steps: 0 must be at least 1." in dialog.problem.text()
    dialog.form.editors[("Animation", "sub_steps")][0].setText("4")
    editor = dialog.open_advanced(exec_dialog=False)
    assert editor is not None and dialog.problem.isHidden()


def test_saving_from_the_door_selects_the_workflow_for_the_category(opened, category, library):
    write(library, "rig", "source")
    select(opened, "rig", "Rig")
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    assert editor.save()
    assert library.names() == ["model", "rig"]
    assert selected(opened, "Model")["name"] == "model"
    assert chosen(opened) == {"Rig": "rig", "Model": "model"}
    assert not dialog.advanced_line.isHidden()
    assert dialog.advanced_text.text() == (
        "In this project, Model publishes with the advanced publish <i>model</i>."
    )
    # A window opened later shows it, and its lists can still be edited.
    later = category(opened)
    assert not later.advanced_line.isHidden() and later.columns.isEnabled()
    assert category(opened, "Animation").advanced_line.isHidden()


def test_a_later_save_does_not_select_again(opened, category, monkeypatch):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    calls = []
    transport(monkeypatch, opened, lambda method, _params: calls.append(method))
    assert editor.save()
    editor.label.setText("Model for the client")
    assert editor.save()
    assert calls.count("workflows.save") == 2 and calls.count("workflows.select") == 1


def test_a_name_taken_meanwhile_selects_the_new_name(opened, category, library, monkeypatch):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    write(library, "model", "usd")
    monkeypatch.setattr(graph_editor, "ask_name", lambda _parent, _taken: "model_client")
    assert editor.save()
    assert chosen(opened) == {"Model": "model_client"}
    assert "<i>model_client</i>" in dialog.advanced_text.text()


def test_the_workflow_in_use_is_opened(opened, category, library, monkeypatch):
    write(library, "delivery", "usd")
    select(opened, "delivery", "Model")
    dialog = category(opened)
    seen = []
    monkeypatch.setattr(graph_editor.GraphEditor, "exec", lambda self: seen.append(self) or 0)
    dialog.advanced_button.click()
    dialog.open_graph_button.click()
    assert [[n.plugin for n in editor.graph.nodes] for editor in seen] == [["usd"], ["usd"]]


def test_a_file_with_errors_is_not_opened(opened, category, library, said):
    write(library, "delivery", "usd")
    select(opened, "delivery", "Model")
    library.path("delivery").write_text("{", encoding="utf-8")
    dialog = category(opened)
    assert dialog.open_advanced(exec_dialog=False) is None
    assert "delivery cannot be opened" in said[0]
    assert not dialog.advanced_line.isHidden()


def test_the_default_says_who_shares_it_first(opened, category, library, dialogs):
    write(library, "default", "usd")
    dialog = category(opened)
    # It has no choice to take back, and without one it would still be the default.
    assert "<i>default</i>" in dialog.advanced_text.text()
    assert not dialog.use_lists_button.isEnabled()
    assert "without a choice of its own" in dialog.use_lists_button.toolTip()
    dialogs.answers = [None]
    assert dialog.open_advanced(exec_dialog=False) is None
    editor = dialog.open_advanced(exec_dialog=False)
    assert len(dialogs.seen) == 2 and editor.graph.name == "default"
    editor.label.setText("Everyone's")
    assert editor.save() and chosen(opened) == {}


# -- the lists again -------------------------------------------------------------------------


def test_use_these_lists_again_unselects_and_keeps_the_file(opened, category, library, dialogs):
    write(library, "model", "usd")
    write(library, "rig", "source")
    select(opened, "rig", "Rig")
    select(opened, "model", "Model")
    dialog = category(opened)
    dialogs.answers = [None]
    dialog.use_lists_button.click()
    assert chosen(opened) == {"Rig": "rig", "Model": "model"}
    dialog.use_lists_button.click()
    assert len(dialogs.seen) == 2
    assert chosen(opened) == {"Rig": "rig"} and library.names() == ["model", "rig"]
    assert selected(opened, "Model")["builtin"] is True
    assert dialog.advanced_line.isHidden()


def test_use_these_lists_again_leaves_the_choice_of_every_category(
    opened, category, library, dialogs
):
    write(library, "studio", "usd")
    select(opened, "studio")
    dialog = category(opened)
    dialog.use_lists_button.click()
    assert selected(opened, "Model")["builtin"] is True and dialog.advanced_line.isHidden()
    assert selected(opened, "Animation")["name"] == "studio"


def test_a_missing_file_is_said_and_can_be_unselected(opened, category, library, dialogs):
    write(library, "model", "usd")
    select(opened, "model", "Model")
    library.remove("model")
    dialog = category(opened)
    assert "its file is missing" in dialog.advanced_text.text()
    assert dialog.open_graph_button.isHidden()
    dialog.use_lists_button.click()
    assert chosen(opened) == {} and dialog.advanced_line.isHidden()


# -- the rights ------------------------------------------------------------------------------


@pytest.fixture
def as_jane(window, tmp_path, monkeypatch):
    """A studio project of John Smith's; ``as_jane(*capabilities)`` opens it as Jane Doe,
    whose role holds those besides reading."""
    login = {"name": "john"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["name"])
    folder = tmp_path / "studio"
    folder.mkdir()
    window.api.raw("studio.init", folder=str(folder), name="Studio X")
    UserSettings.load().set("general", "studio_folder", str(folder))
    root = window.api.raw("project.create", parent_folder=str(tmp_path), name="Show")[
        "project_root"
    ]
    window.open_project(root)
    window.settle()

    def become(*capabilities):
        jane = window.api.raw(
            "principals.create", folder=str(folder), name="Jane Doe", logins=["jane"]
        )
        window.api.raw(
            "settings.set",
            scope="studio",
            section="roles",
            key="td",
            value={"label": "TD", "capabilities": ["read_meta", "read_files", *capabilities]},
        )
        window.api.raw("grants.set_role", folder=str(folder), principal_id=jane["id"], role="td")
        login["name"] = "jane"
        window.open_project(root)
        window.settle()
        return WorkflowLibrary(tmp_path / "Show" / ".tik" / "workflows")

    return become


@pytest.mark.parametrize(
    ("held", "missing"),
    [("manage_settings", "metadata"), ("create_structure", "settings")],
)
def test_a_missing_right_is_named_and_nothing_is_written(window, category, as_jane, held, missing):
    library = as_jane(held)
    dialog = category(window)
    assert dialog.advanced_button.isEnabled() is (missing == "metadata")
    assert dialog.open_advanced(exec_dialog=False) is None
    said = dialog.problem.text()
    assert f"the project's {missing}" in said and "john" in said
    assert not dialog.problem.isHidden()
    if missing == "settings":
        assert dialog.advanced_button.toolTip() == said
    assert library.names() == [] and chosen(window) == {}


def test_the_workflow_in_use_needs_only_the_settings_right(window, category, as_jane):
    root = window.api.project_root
    write(WorkflowLibrary.for_metadata_root(f"{root}/.tik"), "model", "usd")
    select(window, "model", "Model")
    library = as_jane("manage_settings")
    dialog = category(window)
    assert not dialog.use_lists_button.isEnabled()
    assert "john" in dialog.use_lists_button.toolTip()
    editor = dialog.open_advanced(exec_dialog=False)
    editor.label.setText("Model for the client")
    assert editor.save() and library.load("model").label == "Model for the client"
    assert chosen(window) == {"Model": "model"}


# -- a save the category does not use yet ----------------------------------------------------

REFUSED = HubError("Create structure needs Lead. Ask Jane Doe.", "PermissionDenied")
BUSY = HubError("The project is busy. Try again in a moment.", "StoreBusy")


@pytest.mark.parametrize(
    ("error", "reason", "is_right"),
    [
        (REFUSED, "Ask Jane Doe.", True),
        (BUSY, "The project is busy.", False),
        (OSError(5, "The share did not answer"), "The share did not answer", False),
    ],
)
def test_a_choice_that_fails_after_the_save_is_said_with_its_reason(
    opened, category, library, asked, monkeypatch, error, reason, is_right
):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    failing(monkeypatch, opened, "workflows.select", error)
    assert editor.save()
    assert library.names() == ["model"] and chosen(opened) == {}
    assert len(asked) == 1 and "model was saved" in asked[0] and reason in asked[0]
    assert "Model does not publish with it yet" in asked[0]
    who = "Someone who may manage the project's settings and change its metadata"
    assert (who in asked[0]) is is_right
    assert dialog.advanced_line.isHidden()


@pytest.mark.parametrize("error", [REFUSED, OSError(5, "The share did not answer")])
def test_try_again_repeats_the_choice_until_it_succeeds(
    opened, category, asked, monkeypatch, error
):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    failing(monkeypatch, opened, "workflows.select", error, error)
    asked.answers = ["Try again", "Try again"]
    assert editor.save()
    assert len(asked) == 2 and chosen(opened) == {"Model": "model"}
    assert not dialog.advanced_line.isHidden() and dialog.problem.isHidden()


def test_a_choice_that_cannot_be_read_after_the_save_can_be_tried_again(
    opened, category, asked, monkeypatch
):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    failing(monkeypatch, opened, "metadata.get", OSError(5, "The share did not answer"))
    asked.answers = ["Try again"]
    assert editor.save()
    assert len(asked) == 1 and chosen(opened) == {"Model": "model"}


def test_after_not_now_the_door_opens_what_it_saved_and_offers_it_again(
    opened, category, library, asked, monkeypatch
):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    editor.label.setText("Mine")
    failing(monkeypatch, opened, "workflows.select", BUSY)
    assert editor.save() and len(asked) == 1  # Not now
    # Declined again, it still opens that one and not the lists under another name.
    again = dialog.open_advanced(exec_dialog=False)
    assert len(asked) == 2 and "model was saved" in asked[1]
    assert (again.graph.name, again.graph.label) == ("model", "Mine") and chosen(opened) == {}
    asked.answers = ["Use it"]
    assert dialog.open_advanced(exec_dialog=False).graph.name == "model"
    assert chosen(opened) == {"Model": "model"} and not dialog.advanced_line.isHidden()
    dialog.open_advanced(exec_dialog=False)
    assert len(asked) == 3 and library.names() == ["model"]


def test_after_not_now_a_deleted_file_is_forgotten(opened, category, library, asked, monkeypatch):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    failing(monkeypatch, opened, "workflows.select", BUSY)
    assert editor.save() and len(asked) == 1
    library.remove("model")
    assert len(dialog.open_advanced(exec_dialog=False).graph.rows) == 2 and len(asked) == 1


def test_the_door_that_could_not_be_read_still_opens_what_it_saved(
    opened, category, asked, monkeypatch
):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    failing(monkeypatch, opened, "metadata.get", BUSY, BUSY)  # the choice, then the line
    assert editor.save() and len(asked) == 1
    assert dialog.advanced_button.isEnabled() and "busy" in dialog.problem.text()
    asked.answers = ["Use it"]
    assert dialog.open_advanced(exec_dialog=False).graph.name == "model"
    assert chosen(opened) == {"Model": "model"} and dialog.problem.isHidden()


@pytest.mark.parametrize("error", [BUSY, OSError(5, "The share did not answer")])
def test_the_window_opens_when_the_project_cannot_be_read(opened, category, monkeypatch, error):
    failing(monkeypatch, opened, "metadata.get", error)
    dialog = category(opened)
    reason = "The share did not answer" if isinstance(error, OSError) else "busy"
    assert not dialog.advanced_button.isEnabled() and dialog.advanced_line.isHidden()
    assert reason in dialog.advanced_button.toolTip() and reason in dialog.problem.text()
    assert dialog.value() == LISTS


@pytest.mark.parametrize("method", ["access.can", "workflows.from_category"])
def test_a_graph_that_cannot_be_read_from_the_disk_is_said(opened, category, monkeypatch, method):
    dialog = category(opened)
    failing(monkeypatch, opened, method, OSError(5, "The share did not answer"))
    assert dialog.open_advanced(exec_dialog=False) is None
    assert "The share did not answer" in dialog.problem.text()
    assert dialog.open_advanced(exec_dialog=False) is not None


def test_a_document_the_editor_cannot_read_is_said(opened, category, monkeypatch):
    dialog = category(opened)

    def refusing(_self, _document, *, name):
        raise ValueError(f"{name} has a step without an id")

    monkeypatch.setattr(graph_editor.GraphEditor, "open_document", refusing)
    closed = []
    done = graph_editor.GraphEditor.done
    monkeypatch.setattr(
        graph_editor.GraphEditor, "done", lambda self, r: (closed.append(self), done(self, r))
    )
    assert dialog.open_advanced(exec_dialog=False) is None
    assert "model has a step without an id" in dialog.problem.text() and len(closed) == 1


def test_going_back_to_the_lists_says_why_the_disk_refused(
    opened, category, library, dialogs, monkeypatch
):
    write(library, "model", "usd")
    select(opened, "model", "Model")
    dialog = category(opened)
    failing(monkeypatch, opened, "workflows.select", OSError(5, "The share did not answer"))
    dialog.use_lists_button.click()
    assert "The share did not answer" in dialogs.seen[0].problem.text()
    assert chosen(opened) == {"Model": "model"} and not dialog.advanced_line.isHidden()


# -- somebody else's choice ------------------------------------------------------------------


def test_saving_a_workflow_that_was_opened_never_chooses_it(opened, category, library, asked):
    write(library, "model", "usd")
    write(library, "delivery", "usd")
    select(opened, "model", "Model")
    editor = category(opened).open_advanced(exec_dialog=False)
    select(opened, "delivery", "Model")
    editor.label.setText("Changed")
    assert editor.save()
    assert chosen(opened) == {"Model": "delivery"} and asked == []


@pytest.mark.parametrize(
    ("answer", "name"), [("Keep delivery", "delivery"), ("Use model", "model")]
)
def test_a_choice_made_meanwhile_is_replaced_only_after_asking(
    opened, category, library, asked, answer, name
):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    write(library, "delivery", "usd")
    select(opened, "delivery", "Model")
    asked.answers = [answer]
    assert editor.save()
    assert len(asked) == 1 and "delivery" in asked[0] and chosen(opened) == {"Model": name}
    assert f"<i>{name}</i>" in dialog.advanced_text.text()
    # Answered once: a later save does not ask again, and the door opens the one in use.
    editor.label.setText("Changed")
    assert editor.save() and len(asked) == 1 and chosen(opened) == {"Model": name}
    assert dialog.open_advanced(exec_dialog=False).graph.name == name


# -- what the line says ----------------------------------------------------------------------

OWN_CHOICE = "except where a subproject or task has its own choice"


def test_a_task_that_keeps_its_own_choice_is_said_before_the_lists_are_back(
    opened, category, library, dialogs
):
    write(library, "model", "usd")
    write(library, "rig", "source")
    select(opened, "model", "Model")
    task = task_of(opened, "Model")
    select_on(opened, task, "rig", "Rig")  # copies Model's down
    dialog = category(opened)
    assert OWN_CHOICE in dialog.advanced_text.text() and "Where…" in dialog.advanced_text.text()
    place = next(
        u["path"] for u in opened.api.call("workflows.users")["users"] if u["kind"] == "task"
    )
    assert place in dialog.advanced_text.toolTip()
    dialog.advanced_text.linkActivated.emit("where")
    dialog.use_lists_button.click()
    words = [" ".join(w.text() for w in d.findChildren(QLabel)) for d in dialogs.seen]
    assert place in words[0] and OWN_CHOICE in words[1] and place in words[1]
    assert chosen(opened) == {} and selected(opened, "Model")["name"] == "model"


def test_a_task_that_chose_before_the_door_is_in_the_line(opened, category, library):
    write(library, "rig", "source")
    select_on(opened, task_of(opened, "Model"), "rig", "Rig")
    dialog = category(opened)
    assert dialog.open_advanced(exec_dialog=False).save()
    assert selected(opened, "Model")["builtin"] is True  # that task's lists
    text = dialog.advanced_text.text()
    assert text.startswith(
        "In this project, Model publishes with the advanced publish <i>model</i>"
    )
    assert OWN_CHOICE in text


def test_places_the_person_may_not_see_are_counted(opened, category, library, monkeypatch):
    write(library, "model", "usd")
    select(opened, "model", "Model")
    transport(
        monkeypatch,
        opened,
        lambda method, _p: {"users": [], "hidden": 2} if method == "workflows.users" else None,
    )
    dialog = category(opened)
    assert OWN_CHOICE in dialog.advanced_text.text()
    assert "2 choices you may not see" in dialog.advanced_text.toolTip()


@pytest.mark.parametrize("categories", [(), ("*",)])
def test_a_workflow_for_every_category_says_so_before_it_opens(
    opened, category, library, dialogs, categories
):
    write(library, "studio", "usd")
    write(library, "rig", "usd")
    if categories:
        select(opened, "rig", "Rig")
    select(opened, "studio", *categories)
    dialog = category(opened)
    assert dialog.advanced_text.text() == (
        "In this project, Model publishes with the advanced publish <i>studio</i>, as every "
        "category without a choice of its own does."
    )
    dialogs.answers = [None]
    assert dialog.open_advanced(exec_dialog=False) is None and len(dialogs.seen) == 1
    assert dialog.open_advanced(exec_dialog=False).graph.name == "studio"


def test_a_category_pointed_at_default_does_not_speak_for_the_others(
    opened, category, library, dialogs
):
    write(library, "default", "usd")
    write(library, "studio", "usd")
    select(opened, "studio")
    select(opened, "default", "Model")
    assert chosen(opened) == {"*": "studio", "Model": "default"}
    dialog = category(opened)
    dialog.open_advanced(exec_dialog=False)
    question = " ".join(label.text() for label in dialogs.seen[0].findChildren(QLabel))
    for text in (dialog.advanced_text.text(), dialog.use_lists_button.toolTip(), question):
        assert "studio" in text and "without a choice of its own uses default" not in text
        assert "as every category" not in text and "which every category" not in text
    assert "by name" in dialog.advanced_text.text() and "by name" in question


def test_a_refused_setting_does_not_stop_the_workflow_in_use(opened, category, library):
    write(library, "delivery", "usd")
    select(opened, "delivery", "Animation")
    dialog = category(opened, "Animation", {"validations": [], "extracts": ["alembic"]})
    dialog.form.editors[("Animation", "sub_steps")][0].setText("0")
    assert dialog.open_advanced(exec_dialog=False).graph.name == "delivery"
    assert dialog.problem.isHidden()


# -- without a project, and loading ----------------------------------------------------------


def test_without_a_project_the_button_is_disabled(qtbot, window):
    dialog = CategoryPublishDialog("Model", LISTS, {}, api=window.api)
    qtbot.addWidget(dialog)
    assert not dialog.advanced_button.isHidden() and not dialog.advanced_button.isEnabled()
    assert "Open a project" in dialog.advanced_button.toolTip()
    assert dialog.advanced_line.isHidden() and dialog.open_advanced(exec_dialog=False) is None


def test_the_window_without_an_api_is_unchanged(qtbot):
    dialog = CategoryPublishDialog("Model", LISTS, {})
    qtbot.addWidget(dialog)
    assert dialog.advanced_button.isHidden() and dialog.advanced_line.isHidden()
    assert dialog.open_advanced(exec_dialog=False) is None
    assert dialog.value() == LISTS


def test_the_settings_window_gives_the_door_its_project(qtbot, opened, library, monkeypatch):
    write(library, "model", "usd")
    select(opened, "model", "Model")
    modules = [f"tik_manager5_hub.views.{name}" for name in ("graph_editor", "graph_canvas")]
    for name in modules:
        monkeypatch.delitem(sys.modules, name)  # this file imported them
    settings = SettingsDialog(
        opened.api,
        opened.settings,
        parent=opened,
        page="project/categories",
        background=opened.background,
    )
    qtbot.addWidget(settings)
    dialog = settings.pages["project/categories"].edit_publish("Model", exec_dialog=False)
    assert dialog.advanced_button.isEnabled() and not dialog.advanced_line.isHidden()
    assert dialog.background is opened.background
    # The graph is loaded when it is opened, never with this window.
    assert not [name for name in modules if name in sys.modules]


@pytest.fixture
def studio_settings(qtbot, opened, tmp_path):
    """The settings window with a studio folder whose Model has other lists; ``own`` also
    gives the open project a Model of its own."""
    folder = tmp_path / "studio"
    folder.mkdir()
    opened.api.raw("studio.init", folder=str(folder), name="Studio X")
    UserSettings.load().set("general", "studio_folder", str(folder))

    def show(own):
        for scope in ("studio", "project")[: 1 + own]:
            opened.api.raw(
                "settings.set",
                handle=opened.api.handle,
                scope=scope,
                section="categories",
                key="Model",
                value={"type": "asset", "validations": [], "extracts": ["usd"]},
            )
        settings = SettingsDialog(
            opened.api, opened.settings, parent=opened, background=opened.background
        )
        qtbot.addWidget(settings)
        return settings

    return show


def test_the_studios_category_is_no_door_when_the_project_has_its_own(
    opened, studio_settings, library
):
    write(library, "model", "usd")
    select(opened, "model", "Model")
    settings = studio_settings(own=True)
    dialog = settings.pages["studio/categories"].edit_publish("Model", exec_dialog=False)
    for button in (dialog.advanced_button, dialog.open_graph_button, dialog.use_lists_button):
        assert not button.isEnabled()
        assert "The project has its own version of this category" in button.toolTip()
        assert "the project's Categories page" in button.toolTip()
    assert dialog.open_advanced(exec_dialog=False) is None
    own = settings.pages["project/categories"].edit_publish("Model", exec_dialog=False)
    assert own.advanced_button.isEnabled()


def test_the_studios_category_is_a_door_when_the_project_follows_it(studio_settings):
    settings = studio_settings(own=False)
    dialog = settings.pages["studio/categories"].edit_publish("Model", exec_dialog=False)
    assert dialog.advanced_button.isEnabled()
    assert dialog.open_advanced(exec_dialog=False).graph.name == "model"


def test_a_save_from_the_door_shows_on_the_publish_workflows_page(qtbot, opened, dialogs):
    settings = SettingsDialog(
        opened.api, opened.settings, parent=opened, background=opened.background
    )
    qtbot.addWidget(settings)
    page = settings.pages["project/workflows"]
    dialog = settings.pages["project/categories"].edit_publish("Model", exec_dialog=False)
    assert dialog.open_advanced(exec_dialog=False).save()
    assert page.fill_later is not None  # not shown yet: it reads the project when it is
    page.ensure_filled()
    assert [row["used_by"] for row in page.rows()] == ["Model in the whole project"]
    dialog.use_lists_button.click()
    assert page.fill_later is not None  # it is behind this window: read when next shown
    page.ensure_filled()
    assert [row["used_by"] for row in page.rows()] == ["Nobody yet"]
    editor = dialog.open_advanced(exec_dialog=False)
    assert editor.save()
    page.ensure_filled()
    assert [row["name"] for row in page.rows()] == ["model", "model_2"]


# -- off the UI thread -----------------------------------------------------------------------


def on_ui(monkeypatch, window):
    """``(method, whether it was on the UI thread)`` of each call from now on."""
    calls = []

    def note(method, _params):
        calls.append((method, threading.current_thread() is threading.main_thread()))

    transport(monkeypatch, window, note)
    return calls


def test_the_door_calls_the_engine_off_the_ui_thread(opened, category, dialogs, monkeypatch):
    dialog = category(opened, background=opened.background)
    calls = on_ui(monkeypatch, opened)
    editor = dialog.open_advanced(exec_dialog=False)
    assert editor.save() and chosen(opened) == {"Model": "model"}
    calls.pop()  # ``chosen`` asked that one
    editor = dialog.open_advanced(exec_dialog=False)
    assert editor.graph.name == "model"
    dialog.use_lists_button.click()
    methods = [method for method, _ui in calls]
    assert {"access.can", "workflows.from_category", "workflows.save", "workflows.get"} <= set(
        methods
    )
    assert methods.count("workflows.select") == 2
    assert [method for method, ui in calls if ui] == []


def test_a_save_reads_the_choice_once(opened, category, library, monkeypatch):
    """The line shows it as it was read before the choice was made."""
    write(library, "rig", "source")
    select_on(opened, task_of(opened, "Model"), "rig", "Rig")
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    calls = on_ui(monkeypatch, opened)
    assert editor.save()
    methods = [method for method, _ui in calls]
    assert methods.count("metadata.get") == methods.count("workflows.list") == 1
    line = dialog.advanced_text.text()
    assert "<i>model</i>" in line and OWN_CHOICE in line and dialog.advanced_text.toolTip()


def test_a_settings_window_reads_the_catalog_once(qtbot, opened, monkeypatch):
    calls = []
    transport(monkeypatch, opened, lambda method, params: calls.append((method, params)))
    settings = SettingsDialog(
        opened.api, opened.settings, parent=opened, background=opened.background
    )
    qtbot.addWidget(settings)
    dialog = settings.pages["project/categories"].edit_publish("Model", exec_dialog=False)
    editor = dialog.open_advanced(exec_dialog=False)
    assert settings.pages["project/workflows"]._editor() is not None
    asked = [params for method, params in calls if method == "plugins.catalog"]
    assert len(asked) == 1 and asked[0]["actions"] is True
    assert editor.library.plugins


HOOK = """
from tik_manager5.plugins import Hook, Setting

class Gate(Hook):
    name = "gate"
    label = "Delivery Gate"
    records = ("publish_version",)
    settings = {"strict": Setting(True, type="bool")}

    def pre(self, event):
        pass
"""


def test_actions_show_in_the_graph_and_not_in_the_lists(qtbot, opened, project):
    plugins = project[0] / ".tik" / "plugins" / "gate.py"
    plugins.parent.mkdir(parents=True, exist_ok=True)
    plugins.write_text(HOOK, encoding="utf-8")
    settings = SettingsDialog(opened.api, opened.settings, parent=opened)
    qtbot.addWidget(settings)
    dialog = settings.pages["project/categories"].edit_publish("Model", exec_dialog=False)
    rows = [dialog.library.item(i).text() for i in range(dialog.library.count())]
    assert rows and not [text for text in rows if "Delivery Gate" in text]
    page = settings.pages["project/plugins"]
    page.load()
    names = [page.plugins.item(i).text() for i in range(page.plugins.count())]
    assert names and not [text for text in names if "Delivery Gate" in text]
    editor = dialog.open_advanced(exec_dialog=False)
    assert "gate" in [plugin["name"] for plugin in editor.plugins]


def test_actions_add_no_dcc_to_preview_in(qtbot):
    def plugin(kind, name, *dccs):
        said = {"label": name, "description": "", "settings": {}}
        return {"kind": kind, "name": name, "dccs": list(dccs), **said}

    catalog = {
        "dccs": ["maya", "houdini", "nuke"],
        "plugins": [
            plugin("validator", "ngons", "maya"),
            plugin("extractor", "alembic", "maya", "houdini"),
            plugin("action", "gate", "maya", "houdini", "nuke"),
        ],
    }
    dialog = CategoryPublishDialog("Model", {}, catalog)
    qtbot.addWidget(dialog)
    assert list(dialog.strip.buttons) == ["maya", "houdini"]


# -- after the final review ------------------------------------------------------------------


def set_value(window, value):
    window.api.call(
        "metadata.set", record_id=project_id(window), key="publish_workflow", value=value
    )


def test_a_value_that_is_no_name_does_not_stop_the_window(opened, category, library):
    write(library, "model", "usd")
    set_value(opened, {"Model": "model", "*": 3})
    dialog = category(opened)
    assert "<i>model</i>" in dialog.advanced_text.text() and dialog.advanced_button.isEnabled()


def test_a_line_that_cannot_be_built_does_not_stop_the_window(
    opened, category, library, monkeypatch
):
    write(library, "model", "usd")
    select(opened, "model", "Model")

    def broken(_self, _choice):
        raise TypeError("no such colour")

    monkeypatch.setattr(CategoryPublishDialog, "_show_line", broken)
    dialog = category(opened)
    assert dialog.value() == LISTS and dialog.advanced_line.isHidden()
    assert "no such colour" in dialog.problem.text()


def test_the_editor_says_what_saving_chooses_until_it_is_chosen(
    opened, category, asked, monkeypatch
):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)
    assert editor.promise.text() == "Saving makes Model publish with this in this project."
    assert not editor.promise.isHidden()
    failing(monkeypatch, opened, "workflows.select", BUSY)
    assert editor.save() and not editor.promise.isHidden()  # Not now: a later save does
    editor.label.setText("Mine")
    assert editor.save() and editor.promise.isHidden()
    assert chosen(opened) == {"Model": "model"}
    # The one in use is only edited.
    assert dialog.open_advanced(exec_dialog=False).promise.isHidden()
