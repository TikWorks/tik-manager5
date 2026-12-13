"""The version picker (TM5-168): ``tik-hub --pick`` shows the project and the chosen work's
versions and prints the one picked as JSON; nothing is opened."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from tik_manager5_hub import app
from tik_manager5_hub.views.picker_dialog import (
    NODE_ROLE,
    STRUCTURE,
    PickerDialog,
    tree_rows,
)
from tik_manager5_hub.views.works_panel import ITEM_ROLE


@pytest.fixture
def api(project):
    from tik_manager5_hub.api import local_api

    found = local_api()
    found.hello()
    found.open_project(str(project[0]))
    yield found
    found.close_project()


def _rows(dialog):
    view = dialog.versions
    return [
        tuple(view.topLevelItem(i).text(c) for c in range(3))
        for i in range(view.topLevelItemCount())
    ]


def test_tree_rows_keep_the_live_structure():
    nodes = [
        {"id": "p", "kind": "project", "parent_id": None, "label": "Demo"},
        {"id": "b", "kind": "subproject", "parent_id": "p", "label": "b"},
        {"id": "a", "kind": "subproject", "parent_id": "p", "label": "A"},
        {"id": "x", "kind": "subproject", "parent_id": "p", "label": "x", "deleted": True},
        {"id": "v", "kind": "work_version", "parent_id": "b", "label": "v001"},
    ]
    rows = tree_rows(nodes)
    assert [n["id"] for n in rows["p"]] == ["a", "b"] and "b" not in rows
    nodes.append({"id": "w", "kind": "work", "parent_id": "a", "label": "w"})
    assert [n["id"] for n in tree_rows(nodes)["a"]] == ["w"]  # Quick Save's tree
    assert "a" not in tree_rows(nodes, STRUCTURE)  # the picker's


def test_pick_a_publish_or_a_work_version(qtbot, api, project):
    _root, info = project
    dialog = PickerDialog(api, "cache", ["abc"])
    qtbot.addWidget(dialog)
    assert dialog.extensions == [".abc"] and "pick cache" in dialog.windowTitle()
    assert not dialog.use_button.isEnabled()
    assert dialog.select_work(info["anim_work_id"])
    assert _rows(dialog) == [
        ("LIVE (v001)", "cache", "anim.abc"),  # follows the publish's LIVE
        ("publish v001", "cache", "anim.abc"),
    ]
    assert dialog.path_text().endswith("/anim.abc") and dialog.use_button.isEnabled()
    assert dialog.path_label.toolTip() == dialog.path_text()
    dialog.versions.setCurrentItem(dialog.versions.topLevelItem(1))
    dialog.use_button.click()
    assert dialog.chosen["kind"] == "publish_version" and dialog.chosen["role"] == "cache"
    assert dialog.chosen["work_id"] == info["anim_work_id"] and dialog.chosen["publish_id"]

    live = PickerDialog(api, "cache", ["abc"])
    qtbot.addWidget(live)
    live.select_work(info["anim_work_id"])
    live.use_button.click()
    assert (live.chosen["kind"], live.chosen["via"]) == ("publish", "live")

    scenes = PickerDialog(api, "scene", [".ma"])
    qtbot.addWidget(scenes)
    scenes.select_work(info["anim_work_id"])
    rows = _rows(scenes)
    assert [r[0] for r in rows] == [f"work v{n:03d}" for n in range(6, 0, -1)]
    assert {r[1] for r in rows} == {"scene"}

    published = PickerDialog(api, "scene", [".ma"], published_only=True)
    qtbot.addWidget(published)
    published.select_work(info["anim_work_id"])
    assert _rows(published) == []  # its scenes are work versions only

    frames = PickerDialog(api, "preview", [".jpg"])
    qtbot.addWidget(frames)
    frames.select_work(info["layout_work_id"])
    assert _rows(frames)[-1] == ("publish v001", "preview", "persp.1001.jpg")  # in the bundle

    nothing = PickerDialog(api, "session", [".tr"])
    qtbot.addWidget(nothing)
    # A work with no version the field takes is not listed at all.
    assert not nothing.select_work(info["anim_work_id"])
    assert _rows(nothing) == [] and nothing.works.count() == 0
    assert nothing.path_label.text().endswith("has a version with .tr.")
    assert not nothing.select_work("no-such-work")


def _tree_item(dialog, node_id):
    def find(item):
        if (item.data(0, NODE_ROLE) or {}).get("id") == node_id:
            return item
        return next((f for f in (find(item.child(i)) for i in range(item.childCount())) if f), None)

    return find(dialog.tree.topLevelItem(0))


def _category_of(info, api, work_id):
    nodes = {n["id"]: n for n in api.call("project.tree")["nodes"]}
    return nodes[work_id]["parent_id"]


def test_the_tree_holds_the_structure_and_the_works_are_beside_it(qtbot, api, project):
    # Arda (13 Dec 2026): the main window's layout. The tree stops at categories; the
    # selection's works are listed on the right above the chosen work's versions.
    _root, info = project
    dialog = PickerDialog(api, "file")
    qtbot.addWidget(dialog)
    kinds = set()

    def visit(item):
        kinds.add((item.data(0, NODE_ROLE) or {}).get("kind"))
        for i in range(item.childCount()):
            visit(item.child(i))

    visit(dialog.tree.topLevelItem(0))
    assert "work" not in kinds and "category" in kinds
    assert dialog.select_work(info["anim_work_id"])
    category = _category_of(info, api, info["anim_work_id"])
    assert dialog._current_node()["id"] == category
    assert dialog.selected_work()["id"] == info["anim_work_id"]
    assert dialog.works_title.text().startswith("Works (")
    assert dialog.work_title.text().endswith(dialog.selected_work()["label"])
    assert dialog.use_button.isEnabled()


def test_moving_across_the_tree_reads_only_the_node_stopped_on(qtbot, api, project):
    _root, info = project
    dialog = PickerDialog(api, "file")
    qtbot.addWidget(dialog)
    calls = []
    real_call = dialog.api.call

    def counting(method, **kwargs):
        if method == "pick.candidates":
            calls.append(kwargs["work_id"])
        return real_call(method, **kwargs)

    dialog.api.call = counting
    anim = _category_of(info, api, info["anim_work_id"])
    layout = _category_of(info, api, info["layout_work_id"])
    assert anim != layout
    dialog.tree.setCurrentItem(_tree_item(dialog, layout))
    dialog.tree.setCurrentItem(_tree_item(dialog, anim))
    dialog.tree.setCurrentItem(_tree_item(dialog, layout))
    assert dialog.works.count() == 0 and _rows(dialog) == []
    assert not dialog.use_button.isEnabled()
    assert dialog.path_label.text() == "Reading works..."
    qtbot.waitUntil(lambda: dialog.works.count() > 0)
    assert info["layout_work_id"] in calls and info["anim_work_id"] not in calls
    assert dialog.use_button.isEnabled() and dialog.path_text()
    # Each work is read once: going back and across reads nothing again.
    dialog.tree.setCurrentItem(_tree_item(dialog, anim))
    qtbot.waitUntil(lambda: dialog.works.count() > 0)
    dialog.tree.setCurrentItem(_tree_item(dialog, layout))
    qtbot.waitUntil(lambda: dialog.works.count() > 0)
    assert info["anim_work_id"] in calls and len(calls) == len(set(calls))


def test_filter_hides_what_does_not_match(qtbot, api):
    dialog = PickerDialog(api, "file")
    qtbot.addWidget(dialog)
    dialog.filter.setText("lantern")
    top = dialog.tree.topLevelItem(0)
    shown = []

    def visit(item):
        if not item.isHidden():
            shown.append(item.text(0))
        for i in range(item.childCount()):
            visit(item.child(i))

    visit(top)
    assert "Lantern" in shown and "Hero" not in shown


def test_app_pick_prints_the_choice(qtbot, project, settings, monkeypatch, capsys):
    root, info = project

    def choose(dialog):
        dialog.select_work(info["anim_work_id"])
        dialog._use()
        return 1

    monkeypatch.setattr(PickerDialog, "exec", choose)
    assert app.pick(str(root), "cache", ".abc", settings=settings) == 0
    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert printed["role"] == "cache" and printed["path"].endswith("anim.abc")

    monkeypatch.setattr(PickerDialog, "exec", lambda dialog: 0)
    assert app.pick(str(root), "cache", ".abc", settings=settings) == 1
    assert capsys.readouterr().out == ""
    assert app.pick(None, "cache", "", settings=settings) == 1  # no project, none recent
    assert app.parse_args(["--pick", "guides", "--extensions", ".trg", "/p"]).pick == "guides"
    assert app.parse_args(["--pick", "weights", "--published"]).published

    seen = []
    monkeypatch.setattr(
        PickerDialog, "exec", lambda dialog: seen.append(dialog.published_only) or 0
    )
    app.pick(str(root), "cache", ".abc", settings=settings, published_only=True)
    assert seen == [True]


def test_it_starts_on_the_field_s_version_and_marks_it(qtbot, api, project):
    _root, info = project
    held = {"work_id": info["anim_work_id"], "kind": "publish_version", "number": 1}
    dialog = PickerDialog(api, "cache", ["abc"], current=held)
    qtbot.addWidget(dialog)
    assert dialog.selected()["kind"] == "publish_version"  # not the first row, LIVE
    assert dialog.versions.currentItem().text(0) == "publish v001 · in field"
    assert dialog.details_title.text() == "publish v001 · in field"
    assert dialog.details["Element"].text() == "cache" and dialog.details_path.text()
    assert dialog.use_button.text() == "Use publish v001"


def test_kind_filters_sorting_and_everything_below(qtbot, api, project):
    _root, info = project
    dialog = PickerDialog(api, "scene", [".ma"])
    qtbot.addWidget(dialog)
    dialog.select_work(info["anim_work_id"])
    dialog.filter_buttons["Work"].setChecked(False)
    assert dialog.count_label.text() == "0 of 6 versions" and dialog.selected() is None
    assert not dialog.use_button.isEnabled()
    dialog.filter_buttons["Work"].setChecked(True)
    dialog.versions.sortByColumn(0, Qt.SortOrder.DescendingOrder)  # the engine's order, reversed
    assert dialog.versions.topLevelItem(0).text(0) == "work v001"
    dialog.versions.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    assert dialog.versions.topLevelItem(0).text(0) == "work v006"

    branch = dialog.tree.topLevelItem(0)  # the project: no tasks of its own
    dialog.tree.setCurrentItem(branch)
    dialog._show_node()
    assert dialog.works.count() == 0  # the project lists only its own tasks' works
    assert "Everything below" in dialog.path_label.text()
    dialog.everything_below.setChecked(True)
    dialog._show_node()
    listed = {dialog.works.item(i).data(ITEM_ROLE)["id"] for i in range(dialog.works.count())}
    assert info["anim_work_id"] in listed
    # Two works of one name under Everything below say where each is.
    lines = [dialog.works.item(i).data(ITEM_ROLE) for i in range(dialog.works.count())]
    by_name = {}
    for work in lines:
        by_name.setdefault(work["label"], []).append(work["category_label"])
    assert all(len(set(places)) == len(places) for places in by_name.values())
    assert all(
        dialog.works.item(i).data(ITEM_ROLE)["category_label"] for i in range(dialog.works.count())
    )


def test_another_project_warns_and_is_returned(qtbot, api, project, sample_template, tmp_path):
    import shutil

    from tik_manager5_hub.api import local_api

    other = tmp_path / "other"
    shutil.copytree(sample_template[0], other)
    opened = []

    def open_project(root):
        found = local_api()
        found.hello()
        found.open_project(root)
        opened.append(found)
        return found

    dialog = PickerDialog(api, "file", projects=[str(other)], open_project=open_project)
    qtbot.addWidget(dialog)
    assert dialog.project_combo.count() == 2 and dialog.project_combo.isEnabled()
    assert dialog.banner.isHidden()
    dialog.project_combo.setCurrentIndex(1)
    assert opened and dialog.api is opened[0] and not dialog.banner.isHidden()
    assert "Not advised" in dialog.banner_label.text()
    dialog.select_work(project[1]["anim_work_id"])
    dialog._use()
    assert Path(dialog.chosen["project_root"]) == other and dialog.chosen["project_id"]
    dialog.project_combo.setCurrentIndex(0)
    assert dialog.banner.isHidden()
    assert dialog.versions.topLevelItemCount() == 0  # the other project's rows went
    assert dialog.path_text() == "" and not dialog.use_button.isEnabled()
    for each in opened:
        each.close_project()
    alone = PickerDialog(api, "file")
    qtbot.addWidget(alone)
    assert not alone.project_combo.isEnabled()


def test_pane_and_column_sizes_are_remembered(qtbot, api):
    dialog = PickerDialog(api, "file")
    qtbot.addWidget(dialog)
    dialog.versions.header().resizeSection(2, 333)
    dialog.split.setSizes([200, 700, 300])
    dialog.right.setSizes([150, 450])
    wanted = dialog.split.sizes()
    wanted_right = dialog.right.sizes()
    dialog.reject()
    again = PickerDialog(api, "file")
    qtbot.addWidget(again)
    assert again.versions.header().sectionSize(2) == 333
    assert again.split.sizes() == wanted
    assert again.right.sizes() == wanted_right
