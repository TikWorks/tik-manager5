"""The publish graph's editor window (TM5-199): library, canvas, side panel and saving."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QTimer
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from tik_manager5.workflows import WorkflowLibrary, parse_workflow
from tik_manager5_hub.api import HubError
from tik_manager5_hub.views import graph_editor
from tik_manager5_hub.views.category_publish import KIND_ROLE, NAME_ROLE
from tik_manager5_hub.views.graph_canvas import PLUGIN_MIME
from tik_manager5_hub.views.graph_editor import GraphEditor
from tik_manager5_hub.workers import Background

PLUGINS = """
from tik_manager5.plugins import Extractor, Hook, Setting, ValidationResult, Validator

class UsdOpens(Validator):
    \"\"\"USD opens: reads the published file again.\"\"\"
    name = "usd_opens"
    label = "USD Opens"
    dcc = "maya"
    target = "package"
    enabled_by_default = False
    requires = ("usd",)

    def check(self, context):
        return ValidationResult.ok()

class Turntable(Extractor):
    \"\"\"Makes a movie of the published USD file.\"\"\"
    name = "turntable"
    label = "Turntable"
    dcc = "maya"
    role = "movie"

    @classmethod
    def settings_schema(cls):
        return {
            "frames": Setting(24, label="Frames", minimum=1, maximum=100),
            "note": Setting("", label="Note"),
            "loop": Setting(False, label="Loop"),
        }

    def extract(self, output_dir, context):
        return []

class Gate(Hook):
    name = "gate"
    label = "Delivery Gate"
    records = ("publish_version",)

    def pre(self, event):
        pass
"""


def step(name, **keys):
    return {"id": name, "plugin": name, **keys}


def document(*steps, name="model", **keys):
    return {"name": name, "label": "Model", "version": 1, "steps": list(steps), **keys}


SAMPLE = document(
    step("ngons"),
    step("usd"),
    step("usd_opens", after=["usd"]),
    step("turntable", after=["usd"]),
)


@pytest.fixture
def opened(window, project):
    plugins = project[0] / ".tik" / "plugins" / "graph_plugins.py"
    plugins.parent.mkdir(parents=True, exist_ok=True)
    plugins.write_text(PLUGINS, encoding="utf-8")
    window.open_project(str(project[0]))
    window.settle()
    return window


@pytest.fixture
def library(project):
    return WorkflowLibrary.for_metadata_root(project[0] / ".tik")


@pytest.fixture
def boxes(monkeypatch):
    """The editor's messages and questions: what was said, and the answers to give. A
    question with no answer left is cancelled at the end of a test, never left open."""

    class Boxes:
        said: list[str] = []
        asked: list[tuple[str, tuple[str, ...]]] = []
        answers: list[str] = []

    found = Boxes()
    found.said, found.asked, found.answers = [], [], []

    def ask(_parent, title, text, *choices):
        found.asked.append((f"{title} {text}", choices))
        answer = found.answers.pop(0) if found.answers else "Discard"
        return answer if answer in choices else choices[-1]

    monkeypatch.setattr(graph_editor, "ask", ask)
    monkeypatch.setattr(
        graph_editor, "tell", lambda _parent, title, text: found.said.append(f"{title} {text}")
    )
    return found


@pytest.fixture
def editor(qtbot, opened, boxes):
    catalog = opened.api.call("plugins.catalog", actions=True)
    made = GraphEditor(opened.api, catalog, parent=opened)
    qtbot.addWidget(made)
    made.resize(1400, 800)
    made.show()
    qtbot.waitExposed(made)
    return made


def write(library, data):
    workflow, problems = parse_workflow(data)
    assert not problems
    library.write(workflow, overwrite=True)


def edit_file(library, name, **changes):
    path = library.path(name)
    write(library, {**json.loads(path.read_text(encoding="utf-8")), **changes})


@pytest.fixture
def model(editor, library):
    """The editor with the sample workflow open."""
    write(library, SAMPLE)
    assert editor.open_workflow("model")
    return editor


def on_disk(library, name="model"):
    return json.loads(library.path(name).read_text(encoding="utf-8"))


def saved_step(editor, node_id):
    return next(s for s in editor.graph.to_document()["steps"] if s["id"] == node_id)


def settled(editor):
    return not editor.checking


def type_into(field, text):
    field.setText(text)
    field.editingFinished.emit()


def rename(editor, text="Hero model"):
    type_into(editor.label, text)


def library_item(editor, kind, name):
    rows = (editor.library.item(i) for i in range(editor.library.count()))
    return next(i for i in rows if (i.data(KIND_ROLE), i.data(NAME_ROLE)) == (kind, name))


# -- opening ---------------------------------------------------------------------------


def test_opens_a_workflow_and_draws_it(model):
    assert model.graph.name == "model"
    assert set(model.view.node_items) == {"ngons", "usd", "usd_opens", "turntable"}
    assert model.label.text() == "Model"
    assert not model.undo_button.isEnabled() and not model.redo_button.isEnabled()
    assert not model.graph.dirty


def test_a_workflow_with_errors_is_not_opened(editor, library, boxes):
    library.directory.mkdir(parents=True, exist_ok=True)
    broken = document(step("usd", after=["gone"]), name="broken")
    library.path("broken").write_text(json.dumps(broken), encoding="utf-8")
    assert editor.open_workflow("broken") is False
    assert "gone" in boxes.said[-1]
    assert not editor.view.node_items
    assert editor.open_workflow("missing") is False
    assert "missing" in boxes.said[-1]


def test_the_built_in_default_has_no_file_to_open(editor, boxes):
    assert editor.open_workflow("default") is False
    assert "built-in" in boxes.said[-1]


def test_nothing_imports_the_editor_with_the_hub():
    code = (
        "import sys, tik_manager5_hub.main_window; print('views.graph_' in ' '.join(sys.modules))"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "False"


# -- the library -----------------------------------------------------------------------


def test_double_click_in_the_library_adds_a_node_and_enables_undo(model):
    item = library_item(model, "extractor", "alembic")
    model.library.itemDoubleClicked.emit(item)
    assert "alembic" in model.view.node_items
    assert model.view.selected() == ["alembic"]
    assert model.undo_button.isEnabled()
    model.undo_button.click()
    assert "alembic" not in model.view.node_items
    assert model.redo_button.isEnabled() and not model.undo_button.isEnabled()


def test_the_library_has_three_groups_searches_and_drags(model):
    rows = [model.library.item(i) for i in range(model.library.count())]
    assert [r.text() for r in rows if r.data(NAME_ROLE) is None] == [
        "Validations",
        "Extracts",
        "Actions",
    ]
    gate = library_item(model, "action", "gate")
    data = model.library.mimeData([gate])
    assert json.loads(bytes(data.data(PLUGIN_MIME))) == {"kind": "action", "name": "gate"}
    model.search.setText("turnt")
    names = [model.library.item(i).data(NAME_ROLE) for i in range(model.library.count())]
    assert names == [None, "turntable"]


# -- the side panel --------------------------------------------------------------------


def test_needs_condition_and_settings_write_to_the_model(model):
    model.view.select(["turntable"])
    panel = model.panel
    assert panel.title.text() == "Turntable"
    assert "movie" in panel.writes.text()
    assert "Maya" in panel.dccs.text()

    assert not panel.needs["usd"].isChecked()
    panel.needs["usd"].click()

    panel.condition.pick("metadata")
    type_into(panel.condition.key, "stage")
    panel.condition.op.setCurrentIndex(1)
    type_into(panel.condition.value, "blocking")

    type_into(panel.form.editors[("frames",)][0], "48")

    written = saved_step(model, "turntable")
    assert written["requires"] == ["usd"]
    assert written["when"] == {"metadata": "stage", "not_equals": "blocking"}
    assert written["settings"] == {"frames": 48}
    assert model.view.node_items["turntable"].condition == "Only when stage is not blocking"

    panel.condition.pick("")
    panel.needs["usd"].click()
    type_into(panel.form.editors[("frames",)][0], "")
    assert set(saved_step(model, "turntable")) == {"id", "plugin", "after"}


def test_what_the_plugin_itself_needs_is_ticked_and_locked(model):
    model.view.select(["usd_opens"])
    box = model.panel.needs["usd"]
    assert box.isChecked() and not box.isEnabled()


def test_a_condition_on_a_setting_keeps_the_kind_of_value(model):
    model.view.select(["turntable"])
    condition = model.panel.condition
    condition.pick("setting", "loop")
    type_into(condition.value, "true")
    assert saved_step(model, "turntable")["when"] == {"setting": "loop", "equals": True}
    condition.pick("setting", "note")
    type_into(condition.value, "24")
    assert saved_step(model, "turntable")["when"] == {"setting": "note", "equals": "24"}
    condition.pick("context", "dcc")
    assert condition.hint.isVisible()  # no value yet: the last one still holds
    assert saved_step(model, "turntable")["when"] == {"setting": "note", "equals": "24"}
    type_into(condition.value, "maya")
    assert saved_step(model, "turntable")["when"] == {"context": "dcc", "equals": "maya"}
    assert not condition.hint.isVisible()


def test_looking_at_a_step_changes_nothing(editor, library):
    """Values the panel cannot show as they are, or has no field for, stay in the file."""
    odd = {"frames": 5000, "loop": True, "from_a_newer_plugin": {"a": [1]}}
    when = {"metadata": "take", "equals": "25"}
    write(library, document(step("usd"), step("turntable", settings=odd, when=when)))
    assert editor.open_workflow("model")
    editor.view.select(["turntable"])
    editor.view.select(["usd"])
    editor.view.select(["turntable"])
    assert not editor.graph.dirty and not editor.graph.can_undo
    type_into(editor.panel.form.editors[("note",)][0], "hello")
    assert saved_step(editor, "turntable")["settings"] == {**odd, "note": "hello"}
    assert saved_step(editor, "turntable")["when"] == when


def test_undo_shows_the_old_values_in_the_panel(model):
    model.view.select(["turntable"])
    type_into(model.panel.form.editors[("frames",)][0], "48")
    QTest.keyClick(model.view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert model.panel.form.editors[("frames",)][0].text() == ""
    modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    QTest.keyClick(model.view, Qt.Key.Key_Z, modifiers)
    assert model.panel.form.editors[("frames",)][0].text() == "48"


def test_with_nothing_picked_the_panel_describes_the_publish(model):
    assert "Turntable" in model.info.summary.text()
    model.info.description.setPlainText("For hero assets.")
    model.commit()
    assert model.graph.to_document()["description"] == "For hero assets."
    model.undo_button.click()
    assert model.info.description.toPlainText() == ""


# -- saving ----------------------------------------------------------------------------


def test_save_writes_the_file_and_bumps_the_version(qtbot, model, library):
    rename(model)
    with qtbot.waitSignal(model.saved) as heard:
        assert model.save()
    assert heard.args == ["model"]
    assert (on_disk(library)["label"], on_disk(library)["version"]) == ("Hero model", 2)
    assert not model.graph.dirty
    rename(model, "Again")  # the hash of the file just written is the one it now expects
    assert model.save()
    assert on_disk(library)["version"] == 3


def test_what_is_still_being_typed_is_saved_too(model, library):
    model.label.setFocus()
    model.label.selectAll()
    QTest.keyClicks(model.label, "Typed")
    QTest.keyClick(model.label, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert on_disk(library)["label"] == "Typed"


def test_saving_without_a_change_writes_nothing(model, library):
    before = library.path("model").stat().st_mtime_ns
    heard = []
    model.saved.connect(heard.append)
    assert model.save()
    assert library.path("model").stat().st_mtime_ns == before
    assert not heard and not library.layout_path("model").exists()


def test_a_hand_written_workflow_gets_no_layout_file_until_a_node_moves(model, library):
    rename(model)
    assert model.save()
    assert not library.layout_path("model").exists()
    model.graph.move("usd", (500, 40))
    model.view.refresh()
    assert model.save()
    assert library.read_layout("model")["positions"]["usd"] == [500, 40]
    assert on_disk(library)["version"] == 2


def test_a_new_workflow_is_saved_with_its_layout(qtbot, editor, library):
    editor.open_document(document(step("usd")), name="layout_2")
    assert not library.exists("layout_2")
    with qtbot.waitSignal(editor.saved):
        assert editor.save()
    assert on_disk(library, "layout_2")["name"] == "layout_2"
    assert library.layout_path("layout_2").exists()


def test_a_conflict_offers_reload_or_save_over(model, library, boxes):
    edit_file(library, "model", description="Theirs", version=2)
    rename(model, "Mine")
    boxes.answers = ["Cancel"]
    assert model.save() is False
    assert "someone else" in boxes.asked[-1][0]
    assert boxes.asked[-1][1] == ("Reload", "Save over it", "Cancel")
    assert on_disk(library)["description"] == "Theirs"

    boxes.answers = ["Reload", "Cancel"]  # the second question: drop the edits?
    assert model.save() is False
    assert model.graph.label == "Mine"

    boxes.answers = ["Reload", "Reload"]
    assert model.save() is False
    assert (model.graph.label, model.graph.description) == ("Model", "Theirs")
    assert not model.graph.dirty

    edit_file(library, "model", description="Theirs again", version=3)
    rename(model, "Mine")
    boxes.answers = ["Save over it"]
    assert model.save()
    assert on_disk(library)["label"] == "Mine"
    assert "description" in on_disk(library) and on_disk(library)["description"] == "Theirs"
    assert on_disk(library)["version"] == 4


def test_a_deleted_workflow_can_be_saved_as_new(model, library, boxes):
    library.remove("model")
    rename(model, "Mine")
    boxes.answers = ["Cancel"]
    assert model.save() is False
    assert not library.exists("model")
    boxes.answers = ["Save as new"]
    assert model.save()
    assert on_disk(library)["label"] == "Mine"
    assert library.layout_path("model").exists()


def test_another_refusal_is_told_and_nothing_is_written(model, library, boxes, monkeypatch):
    rename(model)
    real = model.api.call

    def refuse(method, **params):
        if method == "workflows.save":
            raise HubError("John Smith may not manage the settings.", "PermissionDenied")
        return real(method, **params)

    monkeypatch.setattr(model.api, "call", refuse)
    assert model.save() is False
    assert "John Smith may not" in boxes.said[-1]
    assert on_disk(library)["version"] == 1 and model.graph.dirty


def test_a_value_the_plugin_does_not_take_stops_the_save(model, library, boxes):
    model.view.select(["turntable"])
    type_into(model.panel.form.editors[("frames",)][0], "5000")
    assert model.save() is False
    assert "Frames" in boxes.said[-1]
    assert on_disk(library)["version"] == 1


def focus(qtbot, editor, field):
    editor.activateWindow()
    qtbot.waitActive(editor)
    field.setFocus()
    qtbot.waitUntil(field.hasFocus)


@pytest.mark.parametrize("which", ["condition", "setting"])
def test_reload_after_a_conflict_with_the_cursor_in_a_field(qtbot, model, library, boxes, which):
    model.view.select(["turntable"])
    panel = model.panel
    panel.condition.pick("metadata")
    type_into(panel.condition.key, "stage")
    field = panel.condition.value if which == "condition" else panel.form.editors[("frames",)][0]
    if which == "setting":
        panel.condition.pick("")
    edit_file(library, "model", description="Theirs", version=2)
    focus(qtbot, model, field)
    QTest.keyClicks(field, "48")
    boxes.answers = ["Reload", "Reload"]
    QTest.keyClick(field, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert len(boxes.asked) == 2
    assert model.graph.description == "Theirs" and not model.graph.dirty
    assert model.view.selected() == [] and not field.isVisible()


@pytest.mark.parametrize("which", ["condition", "setting"])
def test_opening_another_workflow_drops_what_is_being_typed(qtbot, model, which):
    model.view.select(["turntable"])
    panel = model.panel
    panel.condition.pick("metadata")
    type_into(panel.condition.key, "stage")
    field = panel.condition.value if which == "condition" else panel.form.editors[("frames",)][0]
    focus(qtbot, model, field)
    QTest.keyClicks(field, "48")
    assert model.open_workflow("model")
    assert not model.graph.dirty and not model.graph.can_undo


def test_an_unfinished_condition_stops_the_save(model, library, boxes):
    model.view.select(["turntable"])
    condition = model.panel.condition
    condition.pick("metadata")
    type_into(condition.key, "stage")
    assert model.save() is False
    assert "Turntable" in boxes.said[-1] and "value" in boxes.said[-1]
    assert on_disk(library)["version"] == 1
    type_into(condition.value, "final")
    assert model.save()
    assert on_disk(library)["steps"][-1]["when"] == {"metadata": "stage", "equals": "final"}


def test_an_unfinished_condition_is_still_there_after_looking_at_another_step(
    model, library, boxes
):
    """As a refused setting is: else the message names a step that shows nothing wrong."""
    model.view.select(["turntable"])
    condition = model.panel.condition
    condition.pick("metadata")
    type_into(condition.key, "stage")
    condition.op.setCurrentIndex(1)
    model.view.select(["usd"])
    assert condition.source.currentText() == "Always"
    assert model.save() is False
    assert "Turntable" in boxes.said[-1]
    model.view.select(["turntable"])
    assert condition.key.text() == "stage" and condition.op.currentData() == "not_equals"
    assert condition.hint.isVisible()
    condition.pick("")
    assert model.save()
    assert on_disk(library)["version"] == 1  # it says what the file says


def test_the_unfinished_condition_of_a_removed_step_stops_nothing(model, library):
    model.view.select(["turntable"])
    model.panel.condition.pick("metadata")
    model.graph.remove(["turntable"])
    model.view.refresh()
    assert model.save()
    assert "turntable" not in [s["id"] for s in on_disk(library)["steps"]]


# -- a name taken meanwhile --------------------------------------------------------------


@pytest.fixture
def taken(editor, library):
    """A new workflow, edited; another person saved ones called hero and hero_2 meanwhile."""
    editor.open_document(document(step("usd")), name="hero")
    rename(editor, "Mine")
    for name in ("hero", "hero_2"):
        write(library, document(step("alembic"), name=name))
    return editor


def test_a_taken_name_asks_for_another_until_one_is_free(taken, library, boxes, dialogs):
    heard = []
    taken.saved.connect(heard.append)
    fields = []

    def look(dialog):
        fields.append(dialog.fields["name"])

    dialogs.answers = [{"name": "hero_2", "_before": look}, {"name": "hero_3", "_before": look}]
    assert taken.save()
    assert heard == ["hero_3"] and not boxes.said
    assert [d.windowTitle() for d in dialogs.seen] == [
        "hero already exists",
        "hero_2 already exists",
    ]
    assert on_disk(library, "hero_3")["label"] == "Mine"
    assert library.layout_path("hero_3").exists()
    for name in ("hero", "hero_2"):
        assert on_disk(library, name)["steps"][0]["plugin"] == "alembic"
    assert not taken.graph.dirty and "hero_3" in taken.file_name.text()
    rename(taken, "Again")  # it is the file's editor now
    assert taken.save()
    assert on_disk(library, "hero_3")["version"] == 2


def test_the_new_name_is_no_undo_step(taken, dialogs):
    dialogs.answers = [{"name": "hero_3"}]
    assert taken.save()
    taken.undo_button.click()
    assert taken.graph.label == "Model" and taken.graph.name == "hero_3"
    assert not taken.undo_button.isEnabled()


def test_cancelling_the_new_name_keeps_the_graph_unsaved(taken, library, boxes, dialogs):
    dialogs.answers = [None]
    assert taken.save() is False
    assert taken.graph.dirty and taken.graph.name == "hero"
    assert not boxes.said and not boxes.asked
    assert library.names() == ["hero", "hero_2"]


def test_the_new_name_is_prefilled_selected_and_must_be_a_file_name(taken, monkeypatch):
    seen = []

    def look(dialog):
        field, ok = dialog.fields["name"], dialog.ok_button
        dialog.recheck()
        seen.append((field.text(), field.selectedText(), ok.isEnabled()))
        for text in ("Hero 3", "", "hero_3"):
            field.setText(text)
            seen.append((text, ok.isEnabled()))
        return 0

    monkeypatch.setattr("tik_manager5_hub.views.dialogs.FormDialog.exec", look)
    assert taken.save() is False
    assert seen == [("hero", "hero", False), ("Hero 3", False), ("", False), ("hero_3", True)]


def test_the_new_name_is_none_that_no_workflow_may_have(taken, monkeypatch):
    seen = {}

    def look(dialog):
        for text in ("default", "con", "lpt9"):
            dialog.fields["name"].setText(text)
            assert not dialog.ok_button.isEnabled()
            seen[text] = dialog.ok_button.toolTip()
        return 0

    monkeypatch.setattr("tik_manager5_hub.views.dialogs.FormDialog.exec", look)
    assert taken.save() is False
    assert "every category" in seen["default"]
    assert "Windows" in seen["con"] and "Windows" in seen["lpt9"]


def test_a_step_added_again_starts_without_the_old_condition(model, library, boxes):
    model.view.select(["turntable"])
    model.panel.condition.pick("metadata")  # and no key: not finished
    model.graph.remove(["turntable"])
    model.view.refresh()
    model.library.chosen.emit("extractor", "turntable")
    assert model.view.selected() == ["turntable"]  # the same id
    assert model.panel.condition.source.currentText() == "Always"
    assert model.save() and not boxes.said


def test_a_step_dropped_again_starts_without_the_old_condition(model, library, boxes):
    model.view.select(["turntable"])
    model.panel.condition.pick("metadata")
    model.graph.remove(["turntable"])
    model.view.refresh()
    data = QMimeData()
    data.setData(PLUGIN_MIME, json.dumps({"kind": "extractor", "name": "turntable"}).encode())
    left = Qt.MouseButton.LeftButton
    where = QPointF(model.view.viewport().width() - 20, 20)
    model.view.dropEvent(
        QDropEvent(where, Qt.DropAction.CopyAction, data, left, Qt.KeyboardModifier.NoModifier)
    )
    assert model.view.selected() == ["turntable"]
    assert model.panel.condition.source.currentText() == "Always"
    assert model.save() and not boxes.said


# -- closing ---------------------------------------------------------------------------


def test_closing_after_only_moving_steps_asks(model, library, boxes):
    model.graph.move("turntable", (900, 40))
    model.view.refresh()
    boxes.answers = ["Cancel", "Save"]
    model.close()
    assert model.isVisible()
    assert "You moved steps. Save where they are?" in boxes.asked[0][0]
    assert boxes.asked[0][1] == ("Save", "Discard", "Cancel")
    model.close()
    assert not model.isVisible()
    assert library.read_layout("model")["positions"]["turntable"] == [900, 40]
    assert on_disk(library)["version"] == 1


def test_a_new_graph_nobody_touched_closes_without_a_question(editor, boxes):
    editor.open_document(SAMPLE, name="model")
    editor.close()
    assert not editor.isVisible() and not boxes.asked


def test_a_new_graph_whose_steps_moved_asks_as_for_any_change(editor, boxes):
    editor.open_document(SAMPLE, name="model")
    editor.graph.move("turntable", (900, 40))
    editor.view.refresh()
    editor.close()
    assert len(boxes.asked) == 1 and "not saved" in boxes.asked[0][0]


def test_closing_with_changes_asks(model, library, boxes):
    rename(model)
    boxes.answers = ["Cancel", "Cancel"]
    QTest.keyClick(model.view, Qt.Key.Key_Escape)
    assert model.isVisible() and len(boxes.asked) == 1
    assert boxes.asked[-1][1] == ("Save", "Discard", "Cancel")
    model.close()
    assert model.isVisible() and len(boxes.asked) == 2
    boxes.answers = ["Discard"]
    model.close()
    assert not model.isVisible()
    assert on_disk(library)["version"] == 1


def test_closing_can_save_first(model, library, boxes):
    model.label.setText("Typed, not entered")
    boxes.answers = ["Save"]
    model.close()
    assert not model.isVisible()
    assert on_disk(library)["label"] == "Typed, not entered"


def test_closing_without_changes_asks_nothing(model, boxes):
    QTest.keyClick(model.view, Qt.Key.Key_Escape)
    assert not model.isVisible() and not boxes.asked


def test_enter_in_a_field_presses_no_button(model):
    model.label.setFocus()
    QTest.keyClicks(model.label, "!")
    QTest.keyClick(model.label, Qt.Key.Key_Return)
    assert model.isVisible()
    assert model.graph.label == "Model!"
    assert model.graph.can_undo


# -- checking and previewing -----------------------------------------------------------


def test_the_preview_greys_what_a_dcc_cannot_run(qtbot, model):
    model.strip.pick("houdini")
    items = model.view.node_items
    qtbot.waitUntil(lambda: model.view.node_items["turntable"].dimmed, timeout=10000)
    assert not items["usd"].dimmed
    assert "do not run in Houdini" in model.note.text()
    # The hook that runs in every publish is drawn beside the steps.
    assert [i.label for i in model.view.added_items] == ["Delivery Gate"]
    model.strip.pick("")
    assert not model.view.node_items["turntable"].dimmed and not model.view.added_items


def test_the_note_says_when_only_the_scene_file_is_published(qtbot, editor):
    editor.open_document(document(step("turntable")), name="fresh")
    editor.strip.pick("houdini")
    said = "No extract of this publish runs in Houdini: the scene file is published."
    qtbot.waitUntil(lambda: editor.note.text() == said, timeout=10000)


def test_an_error_disables_save_and_the_chip_selects_the_node(qtbot, model):
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    assert model.save_button.isEnabled() and model.chip.text() == "No problems"
    model.graph.disconnect("usd", "usd_opens")
    model.view.refresh()
    qtbot.waitUntil(lambda: not model.save_button.isEnabled(), timeout=10000)
    assert model.chip.text() == "1 problem"
    assert model.view.node_items["usd_opens"].problems
    model.problem_menu.actions()[0].trigger()
    assert model.view.selected() == ["usd_opens"]
    model.undo_button.click()
    qtbot.waitUntil(lambda: model.save_button.isEnabled(), timeout=10000)


def test_save_waits_for_the_check_of_the_last_edit(model, library, boxes):
    model.graph.disconnect("usd", "usd_opens")
    model.view.refresh()
    assert model.save() is False  # right after the edit, before the 400 ms are over
    assert "usd" in boxes.said[-1]
    assert on_disk(library)["version"] == 1


def test_the_chip_says_checking_until_the_answer_arrives(qtbot, model):
    chip = model.chip
    assert (chip.text(), chip.property("role")) == ("Checking\u2026", "status-muted")
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    assert (chip.text(), chip.property("role")) == ("No problems", "status-live")
    rename(model)
    assert chip.text() == "Checking\u2026"
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    assert chip.text() == "No problems"


def test_saving_calls_the_engine_off_the_ui_thread(model, library, monkeypatch):
    calls, chips, real = [], [], model.api.call

    def wrapped(method, **params):
        calls.append((method, threading.current_thread() is threading.main_thread()))
        chips.append(model.chip.text())
        return real(method, **params)

    monkeypatch.setattr(model.api, "call", wrapped)
    rename(model)
    assert model.save()  # right after the edit: Save needs its own check
    assert calls == [("workflows.preview", False), ("workflows.save", False)]
    assert chips == ["Checking\u2026", "No problems"]
    assert on_disk(library)["label"] == "Hero model"


def test_save_says_so_while_it_waits(qtbot, model, library, monkeypatch):
    release, real, seen = threading.Event(), model.api.call, []

    def slow(method, **params):
        if method == "workflows.save":
            model.background.on_ui(look)
            assert release.wait(10)
            if not seen[1:]:
                raise HubError("The project is locked.")
        return real(method, **params)

    def look():
        seen.append((model.save_button.text(), model.save_button.isEnabled()))
        release.set()

    monkeypatch.setattr(model.api, "call", slow)
    rename(model)
    for saved in (False, True):
        release.clear()
        assert model.save() is saved
        assert (model.save_button.text(), model.save_button.isEnabled()) == ("Save", True)
    assert seen == [("Saving\u2026", False)] * 2


def test_the_window_goes_on_while_save_waits_for_a_slow_check(model, monkeypatch):
    release, real = threading.Event(), model.api.call

    def slow(method, **params):
        if method == "workflows.preview":
            assert release.wait(10)
        return real(method, **params)

    monkeypatch.setattr(model.api, "call", slow)
    rename(model)
    QTimer.singleShot(50, release.set)  # only runs if the window's thread is not blocked
    assert model.save()


def test_a_save_interrupted_by_the_hub_closing_says_nothing(qtbot, opened, library, boxes):
    write(library, SAMPLE)
    background, hold = Background(workers=1), threading.Event()
    catalog = opened.api.call("plugins.catalog", actions=True)
    editor = GraphEditor(opened.api, catalog, parent=opened, background=background)
    qtbot.addWidget(editor)
    assert editor.open_workflow("model")
    qtbot.waitUntil(lambda: settled(editor), timeout=10000)
    rename(editor)
    background.run(lambda: hold.wait(10))  # the one worker is taken
    QTimer.singleShot(50, background.shutdown)
    assert editor.save() is False
    assert editor.save() is False  # and once it is closed
    hold.set()
    assert not boxes.said and not boxes.asked
    assert on_disk(library)["version"] == 1 and editor.graph.dirty


def test_a_window_closed_while_save_checks_writes_nothing(model, library, boxes, monkeypatch):
    release, real = threading.Event(), model.api.call

    def slow(method, **params):
        if method == "workflows.preview":
            assert release.wait(10)
        return real(method, **params)

    monkeypatch.setattr(model.api, "call", slow)
    rename(model)

    def close():
        model.done(0)
        release.set()

    QTimer.singleShot(50, close)
    assert model.save() is False
    assert not boxes.said and on_disk(library)["version"] == 1


def test_closing_ends_the_windows_own_workers_and_no_others(qtbot, opened, boxes):
    catalog = opened.api.call("plugins.catalog", actions=True)
    shared = Background()
    for given in (None, shared):
        editor = GraphEditor(opened.api, catalog, parent=opened, background=given)
        qtbot.addWidget(editor)
        editor.show()
        assert not editor.background.closed
        editor.close()
        assert editor.background.closed is (given is None)
    shared.shutdown()


def test_edits_in_a_row_are_checked_once(qtbot, model, monkeypatch):
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    calls, real = [], model.api.call

    def counted(method, **params):
        calls.append((method, threading.current_thread() is threading.main_thread()))
        return real(method, **params)

    monkeypatch.setattr(model.api, "call", counted)
    for text in ("a", "b", "c"):
        rename(model, text)
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    assert calls == [("workflows.preview", False)]


def slow_preview(model, monkeypatch):
    """Hold every check until ``release``; returns it and the labels checked."""
    release, seen, real = threading.Event(), [], model.api.call

    def held(method, **params):
        if method == "workflows.preview":
            seen.append(params["workflow"]["label"])
            if len(seen) == 1:
                release.wait(20)
                return {
                    "previews": {},
                    "problems": [{"code": "x", "message": "Old", "step": "", "severity": "error"}],
                }
        return real(method, **params)

    monkeypatch.setattr(model.api, "call", held)
    return release, seen


def test_a_late_answer_is_dropped(qtbot, model, monkeypatch):
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    release, seen = slow_preview(model, monkeypatch)
    rename(model, "First")
    qtbot.waitUntil(lambda: seen == ["First"], timeout=10000)
    rename(model, "Second")
    release.set()
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    assert seen == ["First", "Second"]
    assert model.chip.text() == "No problems"


def test_deleting_the_window_during_a_check_is_safe(qtbot, opened, library, boxes, monkeypatch):
    write(library, SAMPLE)
    catalog = opened.api.call("plugins.catalog", actions=True)
    editor = GraphEditor(opened.api, catalog, parent=opened)
    release, seen = slow_preview(editor, monkeypatch)
    assert editor.open_workflow("model")
    qtbot.waitUntil(lambda: bool(seen), timeout=10000)
    background = editor.background
    editor.close()
    editor.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    with qtbot.captureExceptions() as failures:
        release.set()
        qtbot.waitUntil(lambda: not background.busy(), timeout=10000)
    assert not failures


def test_a_check_that_fails_says_so_and_does_not_block_saving(qtbot, model, monkeypatch):
    qtbot.waitUntil(lambda: settled(model), timeout=10000)
    real = model.api.call

    def broken(method, **params):
        if method == "workflows.preview":
            raise HubError("The DCC stopped answering.", "DccUnreachable")
        return real(method, **params)

    monkeypatch.setattr(model.api, "call", broken)
    rename(model)
    qtbot.waitUntil(lambda: model.chip.text() == "Not checked", timeout=10000)
    assert "stopped answering" in model.chip.toolTip()
    assert model.save_button.isEnabled()


# -- the message boxes themselves ------------------------------------------------------


def test_ask_returns_the_button_and_escape_is_the_last_one(qtbot):
    def press(label):
        def act():
            box = QApplication.activeModalWidget()
            assert isinstance(box, QMessageBox)
            if label is None:
                QTest.keyClick(box, Qt.Key.Key_Escape)
            else:
                next(b for b in box.buttons() if b.text() == label).click()

        QTimer.singleShot(0, act)

    press("Discard")
    assert graph_editor.ask(None, "Save?", "Text", "Save", "Discard", "Cancel") == "Discard"
    press(None)
    assert graph_editor.ask(None, "Save?", "Text", "Save", "Discard", "Cancel") == "Cancel"


# -- through a DCC -----------------------------------------------------------------------


def test_edits_a_workflow_through_a_dcc_and_meets_a_conflict(
    qtbot, fake_maya, project, library, boxes
):
    """The hub opened from a DCC: every call goes to the sidecar inside it."""
    from tik_manager5_hub.api import connect_dcc

    write(library, document(step("usd")))
    api = connect_dcc(str(fake_maya))
    api.open_project(str(project[0]))
    try:
        editor = GraphEditor(api, api.call("plugins.catalog", actions=True))
        qtbot.addWidget(editor)
        assert editor.open_workflow("model")
        rename(editor)
        assert editor.save() and on_disk(library)["version"] == 2
        edit_file(library, "model", label="Theirs")
        rename(editor, "Mine")
        assert editor.save() is False
        assert "changed by someone else" in boxes.asked[-1][0]
        assert on_disk(library)["label"] == "Theirs"
        boxes.answers = ["Save over it"]
        assert editor.save() and on_disk(library)["label"] == "Mine"
        editor.close()
    finally:
        api.close_project()
