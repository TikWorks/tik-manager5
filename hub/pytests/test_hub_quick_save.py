"""Quick Save New Work: the project's tree beside the Save New Work form (TW-152 spec,
``2026-12-13-tm5-designers-and-quick-save-design.md`` §1)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from tik_manager5_hub.views import quick_save
from tik_manager5_hub.views.picker_dialog import NODE_ROLE
from tik_manager5_hub.views.quick_save import QuickSaveDialog, short_name


@pytest.fixture
def api(project):
    from tik_manager5_hub.api import local_api

    found = local_api()
    found.hello()
    found.open_project(str(project[0]))
    yield found
    found.close_project()


def _dialog(
    qtbot, api, dcc="trigger3", category_id="", name="weights", file_format=".trw", **options
):
    dialog = QuickSaveDialog(api, dcc, category_id, name, file_format, **options)
    qtbot.addWidget(dialog)
    return dialog


def _item(dialog, node_id):
    return dialog._items[node_id]


def test_a_category_saves_a_new_work_and_nothing_is_made(qtbot, api, project):
    _root, info = project
    before = api.call("project.tree")["nodes"]
    dialog = _dialog(qtbot, api, category_id=info["anim_category_id"])
    assert dialog.tree.currentItem() is _item(dialog, info["anim_category_id"])
    assert dialog.ok_button.isEnabled() and dialog.ok_button.text() == "Save"
    assert "of a new work" in dialog.plan_text.text()
    assert dialog.goes_in.text().endswith(_item(dialog, info["anim_category_id"]).text(0))
    dialog.fields["notes"].setPlainText("body weights")
    dialog._on_ok()
    assert dialog.result_value == {
        "root": api.project_root,
        "category_id": info["anim_category_id"],
        "name": "weights",
        "notes": "body weights",
    }
    assert api.call("project.tree")["nodes"] == before  # it writes nothing


def test_a_task_alone_cannot_be_saved_into(qtbot, api, project):
    _root, info = project
    dialog = _dialog(qtbot, api, category_id=info["anim_category_id"])
    dialog.tree.setCurrentItem(_item(dialog, info["anim_task_id"]))
    assert not dialog.ok_button.isEnabled()
    assert "category" in dialog.ok_button.toolTip()
    assert not dialog.plan_card.isVisible()


def test_picking_a_work_saves_its_next_version(qtbot, api, project):
    _root, info = project
    dialog = _dialog(
        qtbot, api, dcc="maya", category_id=info["anim_category_id"], file_format=".mb"
    )
    work = _item(dialog, info["anim_work_id"])
    dialog.tree.setCurrentItem(work)
    field = dialog.fields["name"]
    node = work.data(0, NODE_ROLE)
    assert field.isReadOnly() and info["anim_work_name"].endswith(field.text())
    assert dialog.ok_button.text() == "Save Version"
    assert "the next version of the work" in dialog.plan_text.text()
    assert info["anim_work_name"] in dialog.plan_text.text()
    dialog._on_ok()
    assert dialog.result_value["category_id"] == node["parent_id"]
    # back on the category: the typed name returns, a new work again
    dialog.tree.setCurrentItem(_item(dialog, info["anim_category_id"]))
    assert not field.isReadOnly() and field.text() == "weights"
    assert dialog.ok_button.text() == "Save"


def test_typing_an_existing_work_s_name_saves_its_next_version(qtbot, api, project):
    _root, info = project
    dialog = _dialog(
        qtbot, api, dcc="maya", category_id=info["anim_category_id"], file_format=".mb"
    )
    work = _item(dialog, info["anim_work_id"])
    dialog.tree.setCurrentItem(work)
    typed = dialog.fields["name"].text()
    dialog.tree.setCurrentItem(_item(dialog, info["anim_category_id"]))
    dialog.fields["name"].setText(typed)
    assert dialog.ok_button.text() == "Save Version"


def test_a_work_of_another_kind_is_refused_with_the_window_open(qtbot, api, project):
    # Arda's case: the picked (or typed) work's versions are not what this saves (a
    # Maya scene work for a folder of data): Save is disabled, saying why, and the
    # window stays for another pick instead of closing on a refusal.
    _root, info = project
    dialog = _dialog(qtbot, api, dcc="maya", category_id=info["anim_category_id"], file_format="")
    work = _item(dialog, info["anim_work_id"])
    dialog.tree.setCurrentItem(work)
    assert not dialog.ok_button.isEnabled()
    assert "a folder" in dialog.ok_button.toolTip()
    assert dialog.isVisible() or not dialog.result_value  # nothing chosen
    typed = dialog.fields["name"].text()
    dialog.tree.setCurrentItem(_item(dialog, info["anim_category_id"]))
    assert dialog.ok_button.isEnabled()  # a new work is fine
    dialog.fields["name"].setText(typed)  # typing the name hits the same check
    assert not dialog.ok_button.isEnabled()
    # A Maya .ma work still takes a .mb version, as in TM4.
    other = _dialog(qtbot, api, dcc="maya", category_id=info["anim_category_id"], file_format=".ma")
    other.tree.setCurrentItem(_item(other, info["anim_work_id"]))
    assert other.ok_button.isEnabled()


def test_a_work_of_another_application_is_listed_but_never_picked(qtbot, api, project):
    _root, info = project
    dialog = _dialog(qtbot, api, dcc="trigger3", category_id=info["anim_category_id"])
    work = _item(dialog, info["anim_work_id"])  # a Maya scene
    assert not work.flags() & Qt.ItemFlag.ItemIsSelectable
    assert "maya" in work.toolTip(0)


def test_another_project_is_only_this_save_s_and_said(qtbot, api, project, tmp_path):
    import shutil

    from tik_manager5_hub.api import local_api

    root, info = project
    other_root = tmp_path / "other"
    # The hub may be writing its snapshot in the background: its temporary file comes and goes.
    shutil.copytree(root, other_root, ignore=shutil.ignore_patterns(".snapshot*.tmp"))
    other = local_api()
    other.hello()
    other.open_project(str(other_root))
    try:
        dialog = _dialog(
            qtbot,
            api,
            category_id=info["anim_category_id"],
            projects=[str(other_root)],
            open_project=lambda _root: other,
        )
        assert not dialog.banner.isVisibleTo(dialog)
        index = dialog.project_combo.findData(str(other_root))
        dialog.project_combo.setCurrentIndex(index)
        assert dialog.banner.isVisibleTo(dialog) and "Not advised" in dialog.banner_label.text()
        dialog.tree.setCurrentItem(_item(dialog, info["anim_category_id"]))
        dialog._on_ok()
        assert dialog.result_value["root"] == other.project_root
        assert quick_save.last_project() == other.project_root
        # the next dialog starts on the caller's project, and lists the last one first
        again = _dialog(qtbot, api)
        assert again.project_combo.currentData() == api.project_root
        assert again.project_combo.itemData(1) == other.project_root
    finally:
        other.close_project()


def test_it_starts_on_the_last_save_s_category_and_keeps_its_layout(qtbot, api, project):
    _root, info = project
    first = _dialog(qtbot, api, category_id=info["hero_model_category_id"])
    first.split.setSizes([200, 600])
    sizes = first.split.sizes()
    first._on_ok()
    again = _dialog(qtbot, api)  # no category from the caller
    assert again.tree.currentItem() is _item(again, info["hero_model_category_id"])
    assert again.split.sizes() == sizes


def test_short_name():
    assert short_name("face_Rig_weights", "face", "Rig") == "weights"
    assert short_name("face_Rig", "face", "Rig") == ""
    assert short_name("other", "face", "Rig") == "other"


def test_the_tree_shows_the_main_window_s_icons(qtbot, api, project):
    from tik_manager5_hub.views.picker_dialog import NODE_ROLE, PickerDialog

    _root, info = project
    dialog = _dialog(qtbot, api, category_id=info["anim_category_id"])
    picker = PickerDialog(api, "cache", ["abc"])
    qtbot.addWidget(picker)
    for tree in (dialog.tree, picker.tree):
        seen = {}
        stack = [tree.topLevelItem(index) for index in range(tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            node = item.data(0, NODE_ROLE)
            seen.setdefault(node["kind"], []).append(not item.icon(0).isNull())
            stack += [item.child(index) for index in range(item.childCount())]
        # a subproject's TM4 icon, a task's box, a category's ring, a work's DCC logo;
        # the picker's works are the list beside its tree, as in the main window
        kinds = ("subproject", "task", "category", "work")
        for kind in kinds if tree is dialog.tree else kinds[:-1]:
            assert seen.get(kind) and all(seen[kind]), kind
        if tree is picker.tree:
            assert "work" not in seen


def test_a_task_s_box_takes_its_type_s_colour_and_a_check_when_done(qapp):
    from PySide6.QtGui import QColor

    from tik_manager5_hub.views import node_icons
    from tik_manager5_hub.views.icons import ICON_COLORS

    shot = {"kind": "task", "task_kind": "shot", "task_status": "in_progress"}
    box = node_icons.task_icon_of(shot).toImage()
    done = node_icons.task_icon_of(dict(shot, task_status="done")).toImage()
    assert box != done  # the check mark
    colours = {
        box.pixelColor(x, y).name()
        for x in range(box.width())
        for y in range(box.height())
        if box.pixelColor(x, y).alpha() == 255
    }
    assert colours == {QColor(ICON_COLORS["shot"]).name()}  # tinted, nothing else
    assert node_icons.task_colour({"task_kind": "character"}) == ICON_COLORS["asset"]
