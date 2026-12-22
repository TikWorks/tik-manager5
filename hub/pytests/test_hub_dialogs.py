"""The hub's dialogs at TM4 parity (TM5-158): names checked as they are typed, New
Subproject with its metadata, required notes, a prompt before typed notes are lost, every
metadata key in New Project, and Set Project's "Make This Folder a Project"."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QPushButton

from tik_manager5_hub.api import HubError
from tik_manager5_hub.views import dialogs as dialog_module
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.new_project import NewProjectDialog
from tik_manager5_hub.views.project_dialog import ProjectDialog


def _node(window, kind, label):
    return next(n for n in window.nodes if n["kind"] == kind and n["label"] == label)


def test_a_name_says_why_it_cannot_be_a_folder_as_it_is_typed(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    seen = {}

    def look(dialog):
        hint = dialog.findChild(type(dialog.problem), "problem_name")
        seen["problem"] = hint.text() if hint.isVisibleTo(dialog) else ""
        seen["ok"] = dialog.ok_button.isEnabled()
        seen["type_hint"] = dialog.fields["type_hint"].text()
        dialog.fields["type"].setEditText("shot")
        seen["shot_hint"] = dialog.fields["type_hint"].text()

    dialogs.answers = [{"name": "Props/Big", "_before": look}]
    window.new_subproject(None)
    assert "cannot contain /" in seen["problem"] and not seen["ok"]
    assert seen["type_hint"].startswith("Asset:") and seen["shot_hint"].startswith("Shot:")
    assert not any(n["label"] == "Props/Big" for n in window.nodes)


def test_new_subproject_sets_its_metadata_in_the_same_dialog(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()

    def set_fps(dialog):
        dialog.findChild(QPushButton, "metadata_toggle").setChecked(True)
        editor = dialog.metadata_editor
        assert editor.isVisibleTo(dialog)
        assert all(not row.own for row in editor.rows.values())  # only inherited so far
        editor.new_key.setText("fps")
        editor.new_value.setText("30")
        editor.add_key()

    dialogs.answers = [{"name": "Trailer", "type": "sequence", "_before": set_fps}]
    window.new_subproject(None)
    window.settle()
    trailer = _node(window, "subproject", "Trailer")
    found = window.api.call("metadata.get", record_id=trailer["id"])
    assert found["values"]["fps"] == 30


def test_new_subproject_draws_the_tree_once_and_selects_it(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    drawn = []
    window.tree_panel.nodes_changed.connect(lambda *_a: drawn.append(1))
    dialogs.answers = [{"name": "Extras", "type": "asset"}]
    window.new_subproject(None)
    window.settle()
    extras = _node(window, "subproject", "Extras")
    assert len(drawn) == 1  # only the reload's draw, not one of the old tree first
    assert window.tree_panel.selected_node()["id"] == extras["id"]


def test_closing_a_dialog_with_typed_notes_asks_first(qtbot, monkeypatch):
    dialog = FormDialog(None, "New Version")
    qtbot.addWidget(dialog)
    dialog.add_notes("notes", "Notes")
    dialog.show()
    asked = []
    monkeypatch.setattr(dialog_module, "ask_discard", lambda *_a: asked.append(1) or False)
    dialog.reject()  # nothing typed: closes without asking
    assert not asked and not dialog.isVisible()
    dialog.show()
    dialog.fields["notes"].setPlainText("fixed the arm")
    dialog.reject()
    assert asked and dialog.isVisible()
    monkeypatch.setattr(dialog_module, "ask_discard", lambda *_a: True)
    dialog.reject()
    assert not dialog.isVisible()


def test_choice_buttons_wait_while_apply_runs_in_the_background(qtbot):
    class Background:  # holds the job: the DCC is still saving
        def run(self, fetch, done, failed):
            self.done, self.failed = done, failed

    dialog = FormDialog(None, "Unsaved Changes", action="New Version, then Load")
    qtbot.addWidget(dialog)
    dialog.add_choice_button("discard", "Discard and Load", danger=True)
    dialog.background = Background()
    dialog.apply = lambda _d: "saved"
    dialog.show()
    dialog.ok_button.click()
    discard = dialog.findChild(QPushButton, "choice_discard")
    assert not discard.isEnabled()
    discard.clicked.emit()  # a click that slips through still waits
    assert dialog.isVisible() and dialog.choice is None
    dialog.background.failed(HubError("Maya is busy"))
    assert discard.isEnabled()


def test_required_notes_hold_the_button(window, project, dialogs, tmp_path):
    window.open_project(str(project[0]))
    window.settle()
    window.api.call(
        "settings.set", scope="project", section="publish", key="notes_required", value="always"
    )
    window.api.call(
        "settings.set", scope="project", section="publish", key="notes_min_length", value=8
    )
    window.reveal(project[1]["anim_category_id"])
    source = tmp_path / "plate.exr"
    source.write_bytes(b"exr")
    seen = {}

    def look(dialog):
        dialog.fields["notes"].setPlainText("short")
        dialog.recheck()
        seen["short"] = (dialog.ok_button.isEnabled(), dialog.ok_button.toolTip())
        dialog.fields["notes"].setPlainText("from the vendor")

    dialogs.answers = [{"file": str(source), "name": "plate", "_before": look}]
    window.work_from_file()
    window.settle()
    assert seen["short"][0] is False and "at least 8 characters (5 so far)" in seen["short"][1]
    assert window.works_panel.selected_work()["label"] == "anim_Animation_plate"


def test_new_project_offers_every_metadata_key(qtbot, window, tmp_path):
    dialog = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog)
    keys = list(dialog.settings)
    assert keys[:4] == ["fps", "resolution", "start_frame", "end_frame"]
    assert {"colorspace", "pre_roll", "lens"} <= set(keys)
    assert not dialog.enabled["colorspace"].isChecked()
    assert not dialog.settings["colorspace"].isEnabled()
    assert dialog.settings["resolution"].placeholderText() == "1920x1080"
    dialog.name.setText("Keys")
    dialog.select_template("Empty Project")
    dialog.enabled["colorspace"].setChecked(True)
    dialog.settings["colorspace"].setText("acescg")
    dialog.create()
    assert dialog.created
    window.open_project(dialog.created["project_root"])
    window.settle()
    root = window.tree_panel.root_node()
    values = window.api.call("metadata.get", record_id=root["id"])["values"]
    assert values["colorspace"] == "acescg" and "lens" not in values


def test_make_this_folder_a_project(qtbot, window, tmp_path, monkeypatch):
    folder = tmp_path / "jobs" / "old_show"
    (folder / "plates").mkdir(parents=True)
    (folder / "plates" / "a.exr").write_bytes(b"exr")
    (tmp_path / "jobs" / "real").mkdir()
    (tmp_path / "jobs" / "real" / ".tik").mkdir()
    window.settings.projects_root = str(tmp_path / "jobs")
    picker = ProjectDialog(window.settings, lambda _p: None, None, "", window, window.adopt_folder)
    qtbot.addWidget(picker)
    qtbot.waitUntil(lambda: picker.folders.count() == 2)
    picker.folders.setCurrentRow(1)  # real: already a project
    assert not picker.adopt_button.isEnabled()
    picker.folders.setCurrentRow(0)
    assert picker.adopt_button.isEnabled()

    def fill(dialog):
        assert dialog.adopt_folder == str(folder) and dialog.name.text() == "old_show"
        assert not dialog.parent_folder.isVisibleTo(dialog)
        assert dialog.folder.text() == str(folder)
        dialog.select_template("Simple Project")
        dialog.create()
        return dialog.result()

    monkeypatch.setattr(NewProjectDialog, "exec", fill)
    picker.adopt_selected()
    window.settle()
    assert picker.result() == QDialog.DialogCode.Accepted
    assert window.api.project_root == str(folder)
    assert (folder / "plates" / "a.exr").read_bytes() == b"exr"
    assert any(n["kind"] == "task" for n in window.nodes)


def test_subproject_types_offered_are_the_shipped_ones(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    shipped = ["global", "asset", "shot", "sequence", "episode"]
    seen = {}

    def items(dialog):
        combo = dialog.fields["type"]
        return [combo.itemText(i) for i in range(combo.count())]

    def look_new(dialog):
        seen["new"] = items(dialog)

    dialogs.answers = [{"name": "Unused", "_before": look_new}]
    window.new_subproject(None)
    assert seen["new"] == shipped

    # A subproject an older project typed "character" still opens in Edit with its type kept.
    hero = _node(window, "subproject", "Hero")
    assert hero["type"] == "character"

    def look_edit(dialog):
        seen["edit"] = items(dialog)
        seen["edit_text"] = dialog.fields["type"].currentText()

    dialogs.answers = [{"_before": look_edit}]
    window.edit_node(hero)
    window.settle()
    assert seen["edit"] == shipped and seen["edit_text"] == "character"
    assert _node(window, "subproject", "Hero")["type"] == "character"


def test_new_task_ticks_the_shot_categories_for_a_capitalised_shot_type():
    """Found: a Type typed as "Shot" said "ticks the shot categories" but New Task ticked
    the asset ones, since only the hint and the engine lowercased it."""
    from tik_manager5_hub.actions import _presets

    assert _presets("Shot")[1] == ["Layout", "Animation", "Lighting", "Comp"]
    defined = {"Layout": {"type": "shot"}, "Model": {"type": "asset"}}
    assert _presets(" Sequence ", defined)[1] == ["Layout"]
    assert _presets("Asset", defined)[1] == ["Model"]
    mixed = {
        "Groom": {"type": "asset"},
        "Edit": {"type": ""},
        "Old": {"type": "shot", "archived": True},
        "Comp": {"type": "shot"},
    }
    assert _presets("shot", mixed) == (["Edit", "Comp", "Groom"], ["Edit", "Comp"])
    mixed["Comp"]["ticked"] = False  # TM5-194: still among the shot ones, not ticked
    assert _presets("shot", mixed) == (["Edit", "Comp", "Groom"], ["Edit"])


def test_a_long_folder_wraps_at_folders_and_copies_clean(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication

    from tik_manager5_hub.actions import _breakable, _PlanLabel

    folder = r"V:\tik_stress\m2024\Assets\Elf\Model\work\maya"
    shown = _breakable({"abs_folder": folder})
    assert shown.replace("\u200b", "") == folder
    assert "V:\\\u200btik_stress" in shown  # a break after the drive's separator, not before
    label = _PlanLabel("In: " + shown)
    qtbot.addWidget(label)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSelection(0, len(label.text()))
    label._copy()
    assert QGuiApplication.clipboard().text() == "In: " + folder
