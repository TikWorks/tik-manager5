"""Right-click saving, as in TM4: Save New Work, Ingest Version and New Work (from File,
from Template, from Selection) wherever a work can go, in the tree and in the works."""

from __future__ import annotations

import pytest

from tik_manager5_hub.views.works_panel import WorksPanel


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


@pytest.fixture
def maya_window(qtbot, settings, fake_maya, project):
    from tik_manager5_hub.api import connect_dcc
    from tik_manager5_hub.main_window import MainWindow

    api = connect_dcc(str(fake_maya))
    win = MainWindow(api, settings, live_updates=False)
    qtbot.addWidget(win)
    win.show()
    win.attach_dcc()
    assert win.open_project(str(project[0]))
    win.settle()
    yield win, project[1]
    win.background.shutdown()
    api.close_project()


def _node(window, node_id):
    return next(n for n in window.nodes if n["id"] == node_id)


def test_a_category_offers_saving_without_a_dcc(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    category = _node(window, info["anim_category_id"])
    menu = window.tree_panel.build_menu(category)
    texts = [a.text() for a in menu.actions()]
    assert texts[:2] == ["Save New Work...", "New Work"]
    save = _actions(menu)["Save New Work..."]
    assert not save.isEnabled() and save.toolTip().startswith("Needs a DCC")
    new_work = _actions(_actions(menu)["New Work"].menu())
    assert list(new_work) == ["from File...", "from Template...", "from Selection..."]
    assert new_work["from File..."].isEnabled() and new_work["from Template..."].isEnabled()
    assert not new_work["from Selection..."].isEnabled()
    assert "export its selection" in new_work["from Selection..."].toolTip()


def test_new_work_from_file_goes_in_the_right_clicked_category(window, project, dialogs, tmp_path):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["hero_model_category_id"])  # another category is selected
    window.settle()
    plate = tmp_path / "plate.exr"
    plate.write_bytes(b"exr")
    category = _node(window, info["anim_category_id"])
    menu = _actions(window.tree_panel.build_menu(category))
    dialogs.answers = [{"file": str(plate), "name": "plate"}]
    _actions(menu["New Work"].menu())["from File..."].trigger()
    window.settle()
    assert window.works_panel.selected_work()["parent_id"] == info["anim_category_id"]


def test_a_task_offers_new_work_per_category(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    task = _node(window, info["anim_task_id"])
    menu = _actions(window.tree_panel.build_menu(task))
    assert "Save New Work..." in menu
    per_category = _actions(menu["New Work"].menu())
    assert list(per_category) == ["Layout", "Animation"]
    assert "from File..." in _actions(per_category["Animation"].menu())


def test_ingest_is_listed_on_a_work_but_needs_a_dcc(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    menu = _actions(window.build_work_menu(window.works_panel.selected_work()))
    assert not menu["Ingest Version..."].isEnabled()
    assert menu["Ingest Version..."].toolTip().startswith("Needs a DCC")
    blank = [a.text() for a in window.build_works_menu().actions() if a.text()]
    assert blank == ["Save New Work...", "New Work"]
    # The header's New Work button lists only the ways in.
    assert [a.text() for a in window.build_new_work_menu(window.selected_category()).actions()] == [
        "from File...",
        "from Template...",
        "from Selection...",
    ]


def test_save_new_work_from_a_category_in_the_tree(maya_window, dialogs):
    window, info = maya_window
    window.reveal(info["hero_model_category_id"])
    window.settle()
    category = _node(window, info["anim_category_id"])
    menu = _actions(window.tree_panel.build_menu(category))
    save = menu["Save New Work..."]
    assert save.isEnabled() and "Maya scene" in save.toolTip()
    assert _actions(menu["New Work"].menu())["from Selection..."].isEnabled()

    seen = {}

    def look(dialog):
        seen["category"] = dialog.value("category")

    dialogs.answers = [{"name": "fromtree", "notes": "From the tree", "_before": look}]
    save.trigger()
    window.settle()
    assert seen["category"] == info["anim_category_id"]
    work = window.works_panel.selected_work()
    assert work["label"] == "anim_Animation_fromtree" and work["parent_id"] == seen["category"]


def test_ingest_version_from_a_work_and_a_version_menu(maya_window, dialogs):
    window, info = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    work = window.works_panel.selected_work()
    menu = _actions(window.build_work_menu(work))
    assert [a.text() for a in window.build_work_menu(work).actions()][:3] == [
        "Save New Work...",
        "Ingest Version...",
        "New Work",
    ]
    before = info["work_versions_in_anim"]
    dialogs.answers = [{"notes": "Ingested from the menu"}]
    menu["Ingest Version..."].trigger()
    window.settle()
    assert window.works_panel.selected_version()["number"] == before + 1

    version = window.works_panel.selected_version()
    texts = [a.text() for a in window.build_version_menu(version).actions() if a.text()]
    assert texts[0].startswith("Load in this Maya")  # loading stays first on a version
    assert "Ingest Version..." in texts and "Save New Work..." in texts

    window.works_panel.set_tab(WorksPanel.PUBLISH)
    window.settle()
    assert "Ingest Version..." not in _actions(window.build_work_menu(work))


def test_ingest_into_another_dccs_work_says_why_not(maya_window):
    window, info = maya_window
    window.reveal(info["hero_model_category_id"])
    window.settle()
    sculpt = next(w for w in window.works_panel.shown_works() if w.get("dcc") == "blender")
    ingest = _actions(window.build_work_menu(sculpt))["Ingest Version..."]
    assert not ingest.isEnabled()
    assert "is a Blender work" in ingest.toolTip()
