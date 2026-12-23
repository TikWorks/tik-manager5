"""The category window's Advanced publish… (TM5-199): its lists as a graph, and back."""

from __future__ import annotations

import sys

import pytest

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
def category(qtbot):
    """Opens the category window on a project."""

    def show(window, name="Model", definition=LISTS):
        catalog = window.api.raw("plugins.catalog", handle=window.api.handle)
        dialog = CategoryPublishDialog(name, definition, catalog, api=window.api)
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


def test_a_selection_refused_after_the_save_is_said(opened, category, library, said, monkeypatch):
    dialog = category(opened)
    editor = dialog.open_advanced(exec_dialog=False)

    def refusing(method, _params):
        if method == "workflows.select":
            raise HubError("Create structure needs Lead. Ask Jane Doe.")

    transport(monkeypatch, opened, refusing)
    assert editor.save()
    assert library.names() == ["model"] and chosen(opened) == {}
    assert len(said) == 1 and "model was saved" in said[0]
    assert "Model does not publish with it yet" in said[0] and "Ask Jane Doe." in said[0]
    assert dialog.advanced_line.isHidden()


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
