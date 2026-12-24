"""Settings > Project > Publish Workflows (TM5-199): the project's advanced publishes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel

from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.settings import UserSettings
from tik_manager5.workflows import WorkflowLibrary, parse_workflow
from tik_manager5_hub.api import HubError
from tik_manager5_hub.views import graph_editor
from tik_manager5_hub.views.graph_editor import GraphEditor
from tik_manager5_hub.views.settings_dialog import SettingsDialog


def step(name, **keys):
    return {"id": name, "plugin": name, **keys}


def document(name, *steps, **keys):
    return {"name": name, "label": name.title(), "version": 1, "steps": list(steps), **keys}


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
    """What the editor's message boxes said."""
    texts: list[str] = []
    monkeypatch.setattr(
        graph_editor, "tell", lambda _parent, title, text: texts.append(f"{title} {text}")
    )
    return texts


def write(library, data):
    workflow, problems = parse_workflow(data)
    assert not problems
    library.write(workflow, overwrite=True)


def write_broken(library, name="fx_cache"):
    """A file whose step comes after one that does not exist."""
    library.directory.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document(name, step("alembic", after=["simulate"])))
    library.path(name).write_text(text, encoding="utf-8")


def place(window, *labels):
    """The id of the project, or of the node below it at ``labels``."""
    nodes = window.api.call("project.tree")["nodes"]
    found = next(n["id"] for n in nodes if n["kind"] == "project")
    for label in labels:
        found = next(n["id"] for n in nodes if n["parent_id"] == found and n["label"] == label)
    return found


def select(window, record_id, name, *categories):
    window.api.call(
        "workflows.select", record_id=record_id, name=name, categories=list(categories) or None
    )


def users(window, name=None):
    found = window.api.call("workflows.users", name=name)["users"]
    return [(u["path"], u["category"], u["name"]) for u in found]


def fail(monkeypatch, window, method, error, when=lambda _params: True):
    """Make the sidecar's ``method`` raise ``error``, for the calls ``when`` picks."""
    transport = window.api._transport

    def failing(called, params):
        if called == method and when(params):
            raise error
        return transport(called, params)

    monkeypatch.setattr(window.api, "_transport", failing)


def texts(dialog):
    return " ".join(label.text() for label in dialog.findChildren(QLabel))


def lose_answer(monkeypatch, window, method, error):
    """The sidecar does ``method``, but its answer never comes: ``error`` does."""
    transport = window.api._transport

    def losing(called, params):
        answer = transport(called, params)
        if called == method:
            raise error
        return answer

    monkeypatch.setattr(window.api, "_transport", losing)


def threads(monkeypatch, window):
    """``(method, whether it was on the UI thread)`` of each call from now on."""
    calls, transport = [], window.api._transport

    def noting(method, params):
        calls.append((method, threading.current_thread() is threading.main_thread()))
        return transport(method, params)

    monkeypatch.setattr(window.api, "_transport", noting)
    return calls


def open_page(qtbot, window, background=None):
    dialog = SettingsDialog(
        window.api,
        window.settings,
        parent=window,
        page="project/workflows",
        background=background,
    )
    qtbot.addWidget(dialog)
    return dialog.pages["project/workflows"]


@pytest.fixture
def page(qtbot, opened, library):
    """The page of a project with an unused workflow, ``model``."""
    write(library, document("model", step("ngons"), step("usd")))
    return open_page(qtbot, opened)


def test_the_page_lists_workflows_with_users_and_check(qtbot, opened, library):
    write(library, document("model", step("ngons"), step("usd")))
    write(library, document("rig", step("source")))
    odd = library.path("spare")
    odd.write_text(json.dumps(document("spare", step("usd"))), encoding="utf-8")  # one line
    select(opened, place(opened), "model", "Model")
    select(opened, place(opened, "Assets", "Hero"), "model")
    select(opened, place(opened, "Assets", "Lantern"), "rig", "Rig", "Model")
    page = open_page(qtbot, opened)
    assert page.rows() == [
        {
            "name": "model",
            "steps": 2,
            "used_by": "Model in the whole project; every category in Assets/Hero",
            "check": "OK",
        },
        {
            "name": "rig",
            "steps": 1,
            "used_by": "Model and Rig in Assets/Lantern",
            "check": "OK",
        },
        {"name": "spare", "steps": 1, "used_by": "Nobody yet", "check": "1 warning"},
    ]
    shown = [page.table.item(0, column).text() for column in range(page.table.columnCount())]
    assert shown == list(map(str, page.rows()[0].values()))


def test_every_other_category_and_hidden_places_are_said(qtbot, opened, library, monkeypatch):
    write(library, document("model", step("usd")))
    write(library, document("rig", step("usd")))
    select(opened, place(opened), "model")
    select(opened, place(opened), "rig", "Rig")
    transport = opened.api._transport

    def hiding(method, params):
        answer = transport(method, params)
        if method == "workflows.users" and params.get("name") in (None, "model"):
            return {**answer, "hidden": 2}
        return answer

    monkeypatch.setattr(opened.api, "_transport", hiding)
    assert [row["used_by"] for row in open_page(qtbot, opened).rows()] == [
        "Every other category in the whole project and 2 selections you may not see",
        "Rig in the whole project",
    ]


def test_a_broken_workflow_is_listed_refused_and_can_be_deleted(
    qtbot, opened, library, said, dialogs
):
    write_broken(library)
    page = open_page(qtbot, opened)
    assert [(row["name"], row["check"]) for row in page.rows()] == [("fx_cache", "1 error")]
    assert "Click 1 error" in page.detail.text()  # nothing is read before that
    page.table.cellClicked.emit(0, 3)
    assert "simulate" in page.detail.text()
    assert "simulate" in page.table.item(0, 3).toolTip()

    assert page.open_graph("fx_cache", exec_dialog=False) is None
    assert "cannot be opened" in said[-1] and "simulate" in said[-1]
    assert page.duplicate("fx_cache") is False
    assert "simulate" in page.problem.text() and not dialogs.seen

    assert page.delete("fx_cache")
    assert page.rows() == []
    assert (library.directory / "_deleted" / "fx_cache-broken.json").is_file()


def test_open_graph_opens_the_file_and_saving_refreshes(page, qtbot, library):
    editor = page.open_graph("model", exec_dialog=False)
    assert isinstance(editor, GraphEditor)
    assert editor.graph.name == "model"
    editor.graph.add("alembic", kind="extractor")
    editor.view.refresh()
    assert editor.save()
    assert page.rows()[0]["steps"] == 3
    editor.reject()


def test_the_window_is_deleted_after_it_was_shown(page, monkeypatch):
    shown = []
    monkeypatch.setattr(GraphEditor, "exec", lambda editor: shown.append(editor))
    page.table.selectRow(0)
    page.open_button.click()
    gone = []
    shown[0].destroyed.connect(lambda: gone.append(True))
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert gone == [True]


def test_new_from_a_category_opens_the_editor_with_its_lists(page, dialogs, library):
    lists = page.api.call("workflows.from_category", category="Model")
    editor = page.new("Model", exec_dialog=False)  # the name left empty
    assert editor.graph.name == lists["name"] == "model_2"  # model is taken
    steps = [s["plugin"] for s in lists["workflow"]["steps"]]
    assert steps and [s["plugin"] for s in editor.graph.to_document()["steps"]] == steps
    assert library.names() == ["model"]  # nothing is written until Save
    assert editor.save()
    assert [row["name"] for row in page.rows()] == ["model", "model_2"]
    editor.reject()


def test_new_empty_needs_a_free_name(page, dialogs):
    form = {}
    dialogs.answers = [
        {
            "name": "model",
            "_before": lambda d: form.update(
                taken=(d.recheck(), d.ok_button.toolTip())[1],
                empty=(d.fields["name"].setText(""), d.ok_button.toolTip())[1],
                default=(d.fields["name"].setText("default"), d.ok_button.toolTip())[1],
                spaces=(d.fields["name"].setText("My Rig"), d.ok_button.toolTip())[1],
                category=(d.fields["name"].setText("rig"), d.fields["category"].isEnabled())[1],
            ),
        }
    ]
    editor = page.new(exec_dialog=False)
    assert "taken" in form["taken"] and "name" in form["empty"]
    assert "every category" in form["default"] and "Lowercase" in form["spaces"]
    assert "starts with a letter or a digit" in form["spaces"]
    assert form["category"] is False  # only a start from a category asks for one
    assert editor.graph.name == "rig" and not editor.graph.to_document()["steps"]
    editor.reject()

    dialogs.answers = [None]
    assert page.new(exec_dialog=False) is None


def test_new_and_duplicate_refuse_the_names_no_workflow_may_have(page, dialogs, library):
    said = []

    def look(dialog):
        for name in ("default", "con", "com1", "lpt9"):
            dialog.fields["name"].setText(name)
            said.append((name, dialog.ok_button.isEnabled(), dialog.ok_button.toolTip()))
        dialog.fields["name"].setText("console")  # only the whole name is kept
        assert dialog.ok_button.isEnabled()

    dialogs.answers = [{"_before": look}, {"_before": look}]
    page.new(exec_dialog=False).reject()
    assert page.duplicate("model") and library.names() == ["console", "model"]
    assert len(said) == 8 and said[:4] == said[4:]
    assert not any(enabled for _name, enabled, _why in said)
    assert "every category" in said[0][2]
    assert all("Windows" in why and name in why for name, _enabled, why in said[1:4])


def test_duplicate_saves_a_copy(page, dialogs, library):
    write(library, document("model", step("ngons"), step("usd"), version=7))
    library.write_layout("model", {"nodes": {"usd": [40, 60]}})
    dialogs.answers = [{"name": "model_client"}]
    assert page.duplicate("model")
    assert [row["name"] for row in page.rows()] == ["model", "model_client"]
    assert page.current() == "model_client"
    copy = library.load("model_client")
    assert [s.id for s in copy.steps] == ["ngons", "usd"] and copy.version == 1
    assert library.read_layout("model_client") == library.read_layout("model")
    assert library.load("model").version == 7
    assert page.duplicate("model")  # the name it proposes is free
    assert page.current() == "model_2"


def test_used_by_adds_and_removes_a_selection(page, opened, dialogs):
    used = page.used_by("model", exec_dialog=False)
    assert "Nobody" in used.nobody.text() and not used.nobody.isHidden()
    assert not used.add_button.isEnabled()  # no category ticked yet

    used.pick_place(place(opened, "Assets", "Hero", "model"))
    used.tick("Model", "LookDev")
    used.add_button.click()
    assert users(opened, "model") == [
        ("Assets/Hero/model", "LookDev", "model"),
        ("Assets/Hero/model", "Model", "model"),
    ]
    assert [used.listing.item(i).text() for i in range(used.listing.count())] == [
        "LookDev in Assets/Hero/model",
        "Model in Assets/Hero/model",
    ]
    assert page.rows()[0]["used_by"] == "LookDev and Model in Assets/Hero/model"

    used.listing.setCurrentRow(0)
    used.remove_button.click()
    assert users(opened, "model") == [("Assets/Hero/model", "Model", "model")]

    used.pick_place(place(opened))
    used.every.setChecked(True)
    used.add_button.click()
    assert ("", "*", "model") in users(opened, "model")
    assert not dialogs.seen  # nothing was replaced: nothing to ask


def test_used_by_asks_before_it_replaces_another_choice(page, opened, library, dialogs):
    write(library, document("other", step("usd")))
    select(opened, place(opened), "other", "Rig")
    used = page.used_by("model", exec_dialog=False)
    used.pick_place(place(opened))
    used.every.setChecked(True)
    dialogs.answers = [None]
    used.add_button.click()
    assert users(opened) == [("", "Rig", "other")]
    texts = [label.text() for label in dialogs.seen[-1].findChildren(QLabel)]
    assert any("Rig in the whole project: other" in text for text in texts)
    used.add_button.click()
    assert users(opened) == [("", "*", "model")]


def test_used_by_says_why_a_choice_was_refused(page, opened, monkeypatch):
    used = page.used_by("model", exec_dialog=False)
    used.every.setChecked(True)
    call = opened.api.call

    def refusing(method, **params):
        if method == "workflows.select":
            raise HubError("Create structure needs Lead. Ask Jane Doe.")
        return call(method, **params)

    monkeypatch.setattr(opened.api, "call", refusing)
    used.add_button.click()
    assert "Jane Doe" in used.problem.text() and not used.problem.isHidden()


def test_delete_asks_names_the_places_and_moves_the_file(page, opened, library, dialogs):
    write(library, document("other", step("usd")))
    select(opened, place(opened), "model", "Model")
    select(opened, place(opened), "other", "Rig")
    select(opened, place(opened, "Assets", "Hero"), "model")
    page.refresh()
    dialogs.answers = [None]
    assert page.delete("model") is False
    asked = " ".join(label.text() for label in dialogs.seen[-1].findChildren(QLabel))
    assert "Model in the whole project" in asked and "Every category in Assets/Hero" in asked
    assert "category's lists" in asked and "_deleted" in asked
    assert library.names() == ["model", "other"] and len(users(opened, "model")) == 2

    assert page.delete("model")
    assert [row["name"] for row in page.rows()] == ["other"]
    assert len(list((library.directory / "_deleted").glob("model-*.json"))) == 1
    # A place still naming a missing file could not publish: only the others' choice is left.
    assert users(opened) == [("", "Rig", "other")]
    nodes = opened.api.call("project.tree")["nodes"]
    task = place(opened, "Assets", "Hero", "model")
    model = next(n["id"] for n in nodes if n["parent_id"] == task and n["label"] == "Model")
    assert opened.api.call("workflows.selected", record_id=model)["builtin"] is True


def test_delete_changes_nothing_when_a_place_may_not_be_changed(
    page, opened, library, dialogs, monkeypatch
):
    select(opened, place(opened), "model", "Model")
    transport = opened.api._transport

    def refusing(method, params):
        if method == "access.can":
            return {
                "results": [
                    {"allowed": c["action"] != "annotate.metadata", "reason": "Ask Jane Doe."}
                    for c in params["checks"]
                ]
            }
        return transport(method, params)

    monkeypatch.setattr(opened.api, "_transport", refusing)
    problems = []
    dialogs.answers = [{"_before": lambda dialog: dialog.problem_shown.connect(problems.append)}]
    assert page.delete("model") is False
    assert problems and "Ask Jane Doe." in problems[0]
    assert library.names() == ["model"] and len(users(opened, "model")) == 1


def test_delete_keeps_the_choices_when_the_right_was_taken_meanwhile(
    page, opened, library, dialogs, monkeypatch
):
    select(opened, place(opened), "model", "Model")
    transport = opened.api._transport

    def refusing(method, params):
        if method == "access.can":
            return {
                "results": [
                    {"allowed": c["action"] != "manage_settings", "reason": "Ask Jane Doe."}
                    for c in params["checks"]
                ]
            }
        return transport(method, params)

    monkeypatch.setattr(opened.api, "_transport", refusing)
    assert page.delete("model") is False
    assert library.names() == ["model"] and len(users(opened, "model")) == 1


@pytest.mark.parametrize(
    ("error", "why"),
    [
        (HubError("The project is locked by Jane Doe."), "locked by Jane Doe"),
        (PermissionError(13, "The file is open in another program"), "open in another program"),
    ],
)
def test_a_delete_that_fails_keeps_every_choice_and_says_why(
    page, opened, library, dialogs, monkeypatch, error, why
):
    select(opened, place(opened), "model", "Model")
    select(opened, place(opened, "Assets", "Hero"), "model")
    before = users(opened)
    fail(monkeypatch, opened, "workflows.delete", error)
    assert page.delete("model") is False
    dialog = dialogs.seen[-1]
    assert "model was not deleted" in dialog.problem.text() and why in dialog.problem.text()
    assert dialog.ok_button.isEnabled()  # it can be tried again
    assert "model was not deleted" in page.problem.text() and why in page.problem.text()
    assert not page.problem.isHidden()
    assert users(opened) == before and library.names() == ["model"]


@pytest.mark.parametrize("error", [HubError("Ask Jane Doe."), OSError(5, "Ask Jane Doe.")])
def test_a_choice_that_stays_after_the_delete_is_named(
    page, opened, library, dialogs, monkeypatch, error
):
    project = place(opened)
    select(opened, project, "model", "Model")
    select(opened, place(opened, "Assets", "Hero"), "model")
    select(opened, place(opened, "Assets", "Lantern"), "model", "Rig")
    fail(monkeypatch, opened, "workflows.select", error, lambda p: p["record_id"] == project)
    assert page.delete("model")
    assert library.names() == [] and page.rows() == []
    assert users(opened) == [("", "Model", "model")]  # the others were still removed
    for said in (page.problem.text(), texts(dialogs.seen[-1])):
        assert "model was deleted" in said and "Model in the whole project" in said
        assert "Ask Jane Doe." in said and "Hero" not in said and "Lantern" not in said
        assert "publish from a DCC there is refused until someone chooses again" in said
    assert not page.problem.isHidden()


def test_a_place_chosen_while_the_question_is_open_is_asked_about(page, opened, library, dialogs):
    hero = place(opened, "Assets", "Hero")
    dialogs.answers = [{"_before": lambda _dialog: select(opened, hero, "model", "Rig")}, None]
    assert page.delete("model") is False
    first, second = (texts(dialog) for dialog in dialogs.seen)
    assert "Nobody uses it" in first
    assert "changed" in second and "Rig in Assets/Hero" in second
    assert library.names() == ["model"] and len(users(opened, "model")) == 1
    assert page.rows()[0]["used_by"] == "Rig in Assets/Hero"

    assert page.delete("model")  # asked with the list as it is
    assert library.names() == [] and users(opened) == []


@pytest.mark.parametrize("method", ["workflows.users", "access.can"])
def test_delete_says_when_the_project_cannot_be_read(
    page, opened, library, dialogs, monkeypatch, method
):
    select(opened, place(opened), "model", "Model")
    fail(monkeypatch, opened, method, OSError(5, "The disk is gone"))
    assert page.delete("model") is False
    assert "The disk is gone" in page.problem.text()
    assert library.names() == ["model"]


def test_delete_says_the_places_go_to_the_projects_default(page, opened, library, dialogs):
    write(library, document("default", step("usd")))
    select(opened, place(opened), "model", "Model")
    dialogs.answers = [None]
    page.delete("model")
    asked = texts(dialogs.seen[-1])
    assert "project's default advanced publish" in asked and "category's lists" not in asked


def test_a_misnamed_file_says_it_has_to_be_renamed(qtbot, opened, library, said, dialogs):
    library.directory.mkdir(parents=True)
    file = library.directory / "My Flow.json"
    file.write_text(json.dumps(document("model", step("usd"))), encoding="utf-8")
    write(library, document("rig", step("usd")))
    page = open_page(qtbot, opened)
    assert [(row["name"], row["check"]) for row in page.rows()] == [
        ("My Flow", "1 error"),
        ("rig", "OK"),
    ]
    refused = (page.open_button, page.duplicate_button, page.delete_button)
    page.table.selectRow(0)
    page.table.cellClicked.emit(0, 3)
    for text in (*(b.toolTip() for b in refused), page.detail.text()):
        assert "Rename My Flow.json" in text and ".tik/workflows" in text
        assert "Lowercase letters, digits" in text
    assert "not a valid workflow file name" in page.detail.text()  # the engine's own words
    assert not any(button.isEnabled() for button in refused)

    page.table.cellDoubleClicked.emit(0, 0)
    assert "Rename My Flow.json" in page.problem.text() and not said
    assert page.duplicate("My Flow") is False and page.delete("My Flow") is False
    assert not dialogs.seen and file.is_file()

    page.table.selectRow(1)
    assert all(button.isEnabled() for button in refused)
    assert not any("Rename" in button.toolTip() for button in refused)


def test_duplicate_refused_and_cancelled_lists_what_others_made(page, dialogs, library):
    def taken_meanwhile(dialog):
        dialog.fields["name"].setText("client")
        write(library, document("client", step("usd")))

    dialogs.answers = [{"_before": taken_meanwhile}]
    assert page.duplicate("model") is False
    assert "already exists" in dialogs.seen[-1].problem.text()
    assert [row["name"] for row in page.rows()] == ["client", "model"]


def test_duplicate_of_a_file_that_is_gone_refreshes_the_list(page, dialogs, library):
    library.remove("model")
    assert page.duplicate("model") is False
    assert "model cannot be copied" in page.problem.text() and page.rows() == []


def test_deleting_the_default_keeps_the_places_that_name_it(page, opened, library, dialogs):
    write(library, document("default", step("usd")))
    select(opened, place(opened), "default", "Model")
    page.refresh()
    assert page.rows()[0]["used_by"] == (
        "Model in the whole project; every category without a choice of its own"
    )
    assert page.delete("default")
    assert users(opened) == [("", "Model", "default")]  # now the built-in one


def every_other(opened, library):
    """The project publishes Model with ``model`` and every other category with ``studio``."""
    write(library, document("studio", step("usd")))
    select(opened, place(opened), "studio")
    select(opened, place(opened), "model", "Model")


def test_delete_says_what_is_chosen_there_for_every_other_category(page, opened, library, dialogs):
    every_other(opened, library)
    assert page.delete("model")
    asked = texts(dialogs.seen[0])
    assert "Model then publishes with studio, chosen there for every other category." in asked
    assert "lists" not in asked and "Model in the whole project" in asked
    assert users(opened) == [("", "*", "studio")]  # and no other write


def test_delete_says_what_is_chosen_above_the_place(page, opened, library, dialogs):
    write(library, document("studio", step("usd")))
    select(opened, place(opened), "studio")
    # Lantern keeps a choice of its own, so nothing above it reaches it.
    own = {"Hero": {"Model": "model"}, "Lantern": {"Model": "model", "Rig": "studio"}}
    for label, value in own.items():
        opened.api.call(
            "metadata.set",
            record_id=place(opened, "Assets", label),
            key="publish_workflow",
            value=value,
        )
    dialogs.answers = [None]
    page.delete("model")
    asked = texts(dialogs.seen[0])
    assert (
        "Model in Assets/Hero then publishes with studio, chosen for every category in the "
        "whole project."
    ) in asked
    assert "The other places below go back to their category's lists" in asked
    assert "Model in Assets/Lantern then" not in asked


def test_used_by_says_what_remove_leaves(page, opened, library, dialogs):
    every_other(opened, library)
    used = page.used_by("model", exec_dialog=False)
    assert used.then.text() == (
        "Model then publishes with studio, chosen there for every other category."
    )
    assert not used.then.isHidden()
    used.remove_button.click()
    assert users(opened) == [("", "*", "studio")] and used.then.isHidden()
    select(opened, place(opened), None)
    select(opened, place(opened), "model", "Model")
    used = page.used_by("model", exec_dialog=False)
    assert used.then.isHidden()  # its lists, as the top of the window says


@pytest.mark.parametrize("error", [HubError("No answer from Maya."), OSError(5, "No answer")])
def test_a_delete_whose_answer_was_lost_goes_on(page, opened, library, dialogs, monkeypatch, error):
    write(library, document("rig", step("ngons")))  # an empty list would say nothing
    select(opened, place(opened), "model", "Model")
    lose_answer(monkeypatch, opened, "workflows.delete", error)
    assert page.delete("model")
    assert library.names() == ["rig"] and users(opened) == [] and len(page.rows()) == 1
    for said in (page.problem.text(), texts(dialogs.seen[-1])):
        assert "model was deleted" in said and "No answer" in said and "not deleted" not in said


def test_a_file_removed_outside_the_hub_counts_as_deleted(
    page, opened, library, dialogs, monkeypatch
):
    write(library, document("rig", step("ngons")))  # an empty list would say nothing
    select(opened, place(opened), "model", "Model")
    transport = opened.api._transport

    def gone_first(method, params):
        if method == "workflows.delete":
            library.remove("model")
        return transport(method, params)

    monkeypatch.setattr(opened.api, "_transport", gone_first)
    assert page.delete("model")
    assert users(opened) == [] and "model was deleted" in page.problem.text()


def test_a_delete_nobody_can_tell_about_promises_nothing(
    page, opened, library, dialogs, monkeypatch
):
    select(opened, place(opened), "model", "Model")
    failed = []
    transport = opened.api._transport

    def broken(method, params):
        if method == "workflows.delete":
            failed.append(method)
        if failed and method in ("workflows.delete", "workflows.list"):
            raise OSError(5, "The share did not answer")
        return transport(method, params)

    monkeypatch.setattr(opened.api, "_transport", broken)
    assert page.delete("model") is False
    assert "Whether model was deleted is not known" in dialogs.seen[-1].problem.text()
    assert len(users(opened, "model")) == 1


def test_an_empty_list_after_a_failed_delete_does_not_say_the_file_is_gone(
    page, opened, library, dialogs, monkeypatch
):
    """The share is away while the page deletes and looks again, then it is back."""
    select(opened, place(opened), "model", "Model")
    away = library.directory.with_name("workflows_away")
    transport = opened.api._transport

    def unreachable(method, params):
        if method == "workflows.delete":
            library.directory.rename(away)
            raise OSError(53, "The network path was not found")
        answer = transport(method, params)
        if method == "workflows.list" and away.exists():
            assert answer["workflows"] == []
            away.rename(library.directory)
        return answer

    monkeypatch.setattr(opened.api, "_transport", unreachable)
    assert page.delete("model") is False
    assert library.names() == ["model"]
    assert users(opened) == [("", "Model", "model")]
    for said in (page.problem.text(), dialogs.seen[-1].problem.text()):
        assert "Whether model was deleted is not known" in said and "network path" in said
        assert "No choice was removed" in said
        assert "Look again when the project's folder answers" in said
        assert "model was deleted:" not in said and "its file is gone" not in said


def test_the_writes_run_off_the_ui_thread(qtbot, opened, library, dialogs, monkeypatch):
    write(library, document("model", step("ngons"), step("usd")))
    select(opened, place(opened), "model", "Model")
    page = open_page(qtbot, opened, opened.background)
    calls = threads(monkeypatch, opened)
    assert page.duplicate("model") and page.current() == "model_2"
    editor = page.new("Model", exec_dialog=False)
    editor.reject()
    used = page.used_by("model", exec_dialog=False)
    used.remove_button.click()
    assert users(opened, "model") == []
    assert page.delete("model") and library.names() == ["model_2"]
    written = {
        "workflows.save",
        "workflows.from_category",
        "workflows.select",
        "workflows.delete",
        "plugins.catalog",
    }
    assert {method for method, _ui in calls} >= written
    assert [method for method, ui in calls if ui and method in written] == []


def test_the_problems_of_a_file_are_read_when_they_are_asked_for(
    qtbot, opened, library, monkeypatch
):
    write_broken(library)
    write_broken(library, "other")
    calls = threads(monkeypatch, opened)
    page = open_page(qtbot, opened)
    assert "workflows.get" not in [method for method, _ui in calls]
    page.table.cellClicked.emit(1, 0)
    assert "workflows.get" not in [method for method, _ui in calls]
    for _ in range(2):
        page.table.cellClicked.emit(1, 3)
    assert [method for method, _ui in calls].count("workflows.get") == 1


def test_a_share_that_does_not_answer_is_said_everywhere(page, opened, monkeypatch, dialogs):
    used = page.used_by("model", exec_dialog=False)
    used.every.setChecked(True)
    error = OSError(5, "The share did not answer")
    methods = ("workflows.select", "workflows.users", "workflows.get", "plugins.catalog")
    for method in methods:
        fail(monkeypatch, opened, method, error)
    used.add_button.click()
    assert "The share did not answer" in used.problem.text() and not used.problem.isHidden()
    for act in (page.used_by, page.duplicate, page.open_graph):
        page.show_problem("")
        assert not act("model")
        assert "The share did not answer" in page.problem.text()


def test_the_default_says_when_nobody_uses_it(page, opened, library, dialogs):
    write(library, document("default", step("usd")))
    select(opened, place(opened), "model")
    page.refresh()
    assert page.rows()[0]["used_by"] == (
        "Nobody: model is chosen for every category in the whole project"
    )
    dialogs.answers = [None, None]
    page.delete("default")
    asked = texts(dialogs.seen[-1])
    assert "Nobody publishes with it: model is chosen for every category in the whole" in asked
    assert "goes back to its own lists" not in asked

    select(opened, place(opened), "default", "Rig")
    opened.api.call(  # its own choice, which says nothing of the other categories
        "metadata.set",
        record_id=place(opened, "Assets", "Hero"),
        key="publish_workflow",
        value={"Model": "model"},
    )
    page.refresh()
    assert page.rows()[0]["used_by"] == (
        "Rig in the whole project; every other category in Assets/Hero"
    )
    page.delete("default")
    asked = texts(dialogs.seen[-1])
    assert "Rig in the whole project" in asked and "Every other category in Assets/Hero" in asked
    assert "The places below go back to their category's lists." in asked


def test_a_project_without_workflows_says_so(qtbot, opened):
    page = open_page(qtbot, opened)
    assert page.rows() == [] and not page.empty.isHidden()
    assert page.new_button.isEnabled() and not page.open_button.isEnabled()


def test_read_only_without_the_right(qtbot, window, tmp_path, monkeypatch, dialogs):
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
    write(
        WorkflowLibrary.for_metadata_root(os.path.join(root, ".tik")),
        document("model", step("usd")),
    )
    page = open_page(qtbot, window)
    assert page.new_button.isEnabled() and page.managed.isHidden()

    login["name"] = "jane"
    window.open_project(root)
    window.settle()
    page = open_page(qtbot, window)
    assert page.managed.text().startswith("Managed by john: read-only for you.")
    assert [row["name"] for row in page.rows()] == ["model"]  # still there to read
    page.table.selectRow(0)
    buttons = (
        page.open_button,
        page.new_button,
        page.duplicate_button,
        page.used_button,
        page.delete_button,
    )
    assert not any(button.isEnabled() for button in buttons)
    page.table.cellDoubleClicked.emit(0, 0)
    assert page.new() is None and page.delete("model") is False
    assert not dialogs.seen


def test_the_page_reads_nothing_until_it_is_shown(qtbot, opened, library, monkeypatch):
    write(library, document("model", step("usd")))
    calls = []
    transport = opened.api._transport

    def counting(method, params):
        calls.append(method)
        return transport(method, params)

    monkeypatch.setattr(opened.api, "_transport", counting)
    dialog = SettingsDialog(opened.api, opened.settings, parent=opened)
    qtbot.addWidget(dialog)
    assert not [c for c in calls if c.startswith("workflows.")]
    dialog.select_page("project/workflows")
    assert "workflows.list" in calls
    assert not {"workflows.preview", "plugins.catalog"} & set(calls)


def test_searching_the_settings_reads_no_workflows(qtbot, opened, library, monkeypatch):
    write(library, document("model", step("usd")))
    calls = []
    transport = opened.api._transport

    def counting(method, params):
        calls.append(method)
        return transport(method, params)

    monkeypatch.setattr(opened.api, "_transport", counting)
    dialog = SettingsDialog(opened.api, opened.settings, parent=opened)
    qtbot.addWidget(dialog)
    for text in ("codec", "model", "no such setting", ""):
        dialog.search.setText(text)
        dialog.search_settings(text)
    assert not [c for c in calls if c.startswith("workflows.")]
    dialog.select_page("project/workflows")  # shown, it still fills itself
    assert dialog.pages["project/workflows"].rows()


def test_opening_the_settings_does_not_load_the_editor(qtbot, opened, library, monkeypatch):
    write(library, document("model", step("usd")))
    modules = [f"tik_manager5_hub.views.{name}" for name in ("graph_editor", "graph_canvas")]
    for name in modules:
        monkeypatch.delitem(sys.modules, name)  # this file imported them
    page = open_page(qtbot, opened)
    assert page.rows()
    assert not [name for name in modules if name in sys.modules]


@pytest.mark.parametrize(
    ("opened_first", "never"),
    [("views.workflows_page", "views.graph_"), ("main_window", "views.workflows_page")],
)
def test_what_is_imported_only_when_it_is_opened(opened_first, never):
    code = f"import sys, tik_manager5_hub.{opened_first}; print({never!r} in ' '.join(sys.modules))"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "False"
