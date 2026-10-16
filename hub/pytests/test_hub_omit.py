"""Omit and revive from the hub (TM5-147): tree, works and versions menus, Show omitted."""

from __future__ import annotations

from tik_manager5_hub.views.works_panel import ITEM_ROLE, WorksPanel


def _items(view):
    return [view.item(i).data(ITEM_ROLE) for i in range(view.count())]


def _hero_model(window):
    return next(
        n
        for n in window.nodes
        if n["kind"] == "task"
        and n["label"] == "model"
        and window.breadcrumb(n["id"]).startswith("Assets / Hero")
    )


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def test_omit_and_revive_a_task_from_the_tree(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    task = _hero_model(window)
    panel = window.tree_panel
    dialogs.answers = [{"reason": "Cut from the show"}]
    _actions(panel.build_menu(task))["Omit..."].trigger()
    window.settle()
    assert task["id"] not in panel._items  # hidden until Show omitted
    assert window.status_text.text() == "Omitted model"

    panel.show_omitted.setChecked(True)
    window.settle()
    node = next(n for n in window.nodes if n["id"] == task["id"])
    assert node["status"] == "omitted" and node["omitted"]["reason"] == "Cut from the show"
    tip = panel._items[task["id"]].toolTip(0)
    assert tip.startswith("Omitted by ") and tip.endswith(": Cut from the show")
    menu = _actions(panel.build_menu(node))
    assert "Omit..." not in menu
    menu["Revive"].trigger()
    window.settle()
    assert next(n for n in window.nodes if n["id"] == task["id"])["status"] is None


def test_omit_a_work_and_a_publish(window, project, dialogs):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    work = window.works_panel.selected_work()
    dialogs.answers = [{"reason": ""}]
    _actions(window.build_work_menu(work))["Omit Work..."].trigger()
    window.settle()
    labels = [w["label"] for w in _items(window.works_panel.works)]
    assert work["label"] not in labels

    window.tree_panel.show_omitted.setChecked(True)
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    shown = window.works_panel.selected_work()
    assert shown["status"] == "omitted"
    version = window.works_panel.selected_version()
    _actions(window.build_version_menu(version))["Revive Work"].trigger()
    window.settle()
    assert window.works_panel.selected_work()["status"] is None

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    work = window.works_panel.selected_work()
    menu = _actions(window.build_work_menu(work))
    assert "Omit Work..." not in menu
    dialogs.answers = [{"reason": "Replaced by the new sculpt"}]
    menu["Omit Publish..."].trigger()
    window.settle()
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    work = window.works_panel.selected_work()
    assert work["publish_omitted"]["reason"] == "Replaced by the new sculpt"
    assert work["status"] is None  # the work itself stays open on the Works tab
    version = window.works_panel.selected_version()
    assert "Revive Publish" in _actions(window.build_version_menu(version))
