"""Edit Metadata on a project, subproject or task: inherited values greyed with their
source, Override, Reset, new keys, and what Save writes (TM4's metadata)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QComboBox

from tik_manager5_hub.views.metadata_dialog import MetadataEditor


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window


def _node(window, label):
    return next(n for n in window.nodes if n.get("label") == label)


def _root(window):
    return window.tree_panel.root_node()


def _resolved(window, label_or_node):
    node = label_or_node if isinstance(label_or_node, dict) else _node(window, label_or_node)
    items = window.api.call("metadata.get", record_id=node["id"])["items"]
    return {i["key"]: i for i in items}


def test_project_values_are_inherited_and_overridden_below(opened, dialogs):
    root = _root(opened)
    dialogs.answers = [
        {"_before": lambda d: (d.editor.add_key("fps", from_preset=True), _type(d, "fps", "25"))},
    ]
    opened.edit_metadata(root)
    assert _resolved(opened, root)["fps"]["value"] == 25
    assert "Metadata of Demo Show: fps = 25" in opened.status_text.text()

    # SH0010 sees 25 from the project, greyed, with Override.
    shot = _node(opened, "SH0010")
    editor = MetadataEditor(opened.api, shot["id"], "subproject")
    editor.load()
    row = editor.rows["fps"]
    assert not row.own and not row.input.isEnabled()
    assert row.text == "25" and row.button.text() == "Override"
    assert row.origin.text() == "Inherited from Demo Show"
    assert "fps" not in editor.preset_buttons and "resolution" in editor.preset_buttons

    def override(e):
        e.toggle("fps")
        assert e.rows["fps"].input.isEnabled() and e.rows["fps"].state.text() == "will override"
        e.rows["fps"].input.setText("24")

    dialogs.answers = [{"_before": lambda d: override(d.editor)}]
    opened.edit_metadata(shot)
    fps = _resolved(opened, shot)["fps"]
    assert (fps["value"], fps["overridden"], fps["inherited_text"]) == (24, True, "25")

    # A task under the shot inherits the shot's 24.
    task = next(n for n in opened.nodes if n["kind"] == "task" and n["parent_id"] == shot["id"])
    assert _resolved(opened, task)["fps"]["source"]["label"] == "SH0010"

    # Reset: the shot inherits 25 again.
    editor = MetadataEditor(opened.api, shot["id"], "subproject")
    editor.load()
    row = editor.rows["fps"]
    assert row.own and row.button.text() == "Reset"
    assert row.origin.text() == "Set here; overrides 25 from Demo Show"
    dialogs.answers = [{"_before": lambda d: d.editor.toggle("fps")}]
    opened.edit_metadata(shot)
    assert _resolved(opened, shot)["fps"]["source"]["label"] == "Demo Show"
    assert "fps reset to 25" in opened.status_text.text()


def _type(dialog, key, text):
    dialog.editor.rows[key].input.setText(text)


def test_custom_keys_combo_keys_and_refused_values(opened, dialogs):
    shot = _node(opened, "SH0020")

    def change(d):
        e = d.editor
        e.new_key.setText("look")
        e.new_value.setText("night")
        e.add_key()
        assert e.rows["look"].state.text() == "new" and e.rows["look"].button.text() == "Remove"
        e.add_key("mode", from_preset=True)
        assert isinstance(e.rows["mode"].input, QComboBox)
        e.rows["mode"].input.setCurrentText("shot")
        e.add_key("resolution", from_preset=True)
        e.rows["resolution"].input.setText("wide")
        assert "resolution" in e.problem_text()
        d.recheck()
        assert not d.ok_button.isEnabled()
        e.rows["resolution"].input.setText("2048x858")

    dialogs.answers = [{"_before": change}]
    opened.edit_metadata(shot)
    got = _resolved(opened, shot)
    assert got["look"]["value"] == "night"
    assert got["mode"]["value"] == "shot"
    assert got["resolution"]["value"] == [2048, 858]


def test_a_new_key_removed_again_writes_nothing(opened, dialogs):
    shot = _node(opened, "SH0020")

    def change(d):
        d.editor.add_key("camera", from_preset=True)
        d.editor.toggle("camera")
        assert "camera" not in d.editor.rows and "camera" in d.editor.preset_buttons
        d.recheck()
        assert d.ok_button.toolTip() == "Nothing changed yet."

    dialogs.answers = [{"_before": change}, None]
    opened.edit_metadata(shot)
    assert "camera" not in _resolved(opened, shot)


def test_menus_offer_edit_metadata(opened):
    tree = opened.tree_panel

    def texts(node):
        return [a.text() for a in tree.build_menu(node).actions()]

    assert "Edit Metadata..." in texts(_node(opened, "SH0010"))
    assert "Edit Metadata..." not in texts(next(n for n in opened.nodes if n["kind"] == "category"))
    assert "Project Metadata..." in texts(None)
    opened._fill_projects_menu()
    assert "Project Metadata..." in [a.text() for a in opened.projects_menu.actions()]
