"""Move and duplicate subprojects and tasks, reorder categories, from the tree (TM5-171)."""

from __future__ import annotations


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def _node(window, kind, label, under=""):
    return next(
        n
        for n in window.nodes
        if n["kind"] == kind
        and n["label"] == label
        and window.breadcrumb(n["id"]).startswith(under)
    )


def test_move_a_task_with_the_dialog_and_keep_its_folder(window, project, dialogs):
    root, _info = project
    window.open_project(str(root))
    window.settle()
    task = _node(window, "task", "model", "Assets / Hero")
    lantern = _node(window, "subproject", "Lantern")
    rig = _node(window, "task", "rig", "Assets / Hero")
    seen = {}

    def look(dialog):
        combo = dialog.fields["parent"]
        seen["choices"] = [combo.itemText(i) for i in range(combo.count())]

    # model is taken under Lantern: refused, nothing written.
    dialogs.answers = [{"parent": lantern["id"], "_before": look}]
    _actions(window.tree_panel.build_menu(task))["Move to..."].trigger()
    window.settle()
    assert "Assets / Hero" not in seen["choices"]  # where it already is
    assert _node(window, "task", "model", "Assets / Hero")["parent_id"] != lantern["id"]

    dialogs.answers = [{"parent": lantern["id"]}]
    assert window.move_node(rig)
    moved = next(n for n in window.nodes if n["id"] == rig["id"])
    assert moved["parent_id"] == lantern["id"] and moved["created_under"]
    assert window.breadcrumb(rig["id"]).startswith("Assets / Lantern")
    assert window.status_text.text().startswith("Moved rig under Lantern")
    assert "files stay" in window.tree_panel._items[rig["id"]].toolTip(0)
    where = window.api.call("paths.of", record_id=rig["id"])
    assert where["folder"] == "Assets/Hero/rig"


def test_drag_a_subproject_onto_another_and_reorder_categories(window, project, dialogs):
    root, _info = project
    window.open_project(str(root))
    window.settle()
    panel = window.tree_panel
    lantern = _node(window, "subproject", "Lantern")
    hero = _node(window, "subproject", "Hero")
    assets = _node(window, "subproject", "Assets")
    assert panel.drop_plan(assets, hero, "on") is None  # never below itself
    assert panel.drop_plan(lantern, assets, "on") is None  # already there
    plan = panel.drop_plan(lantern, hero, "on")
    assert plan == ("move", lantern, hero)
    dialogs.answers = [{}]  # the confirm
    panel.apply_drop(lantern, hero, "on")
    window.settle()
    assert next(n for n in window.nodes if n["id"] == lantern["id"])["parent_id"] == hero["id"]

    task = _node(window, "task", "model", "Assets / Hero")
    first, second = panel.category_ids(task["id"])[:2]
    cats = {n["id"]: n for n in window.nodes if n["kind"] == "category"}
    plan = panel.drop_plan(cats[second], cats[first], "above")
    assert plan[0] == "order" and plan[2][:2] == [second, first]
    panel.apply_drop(cats[second], cats[first], "above")
    window.settle()
    assert panel.category_ids(task["id"])[:2] == [second, first]
    menu = _actions(panel.build_menu(cats[second]))
    assert not menu["Move Up"].isEnabled() and menu["Move Down"].isEnabled()
    menu["Move Down"].trigger()
    window.settle()
    assert panel.category_ids(task["id"])[:2] == [first, second]


def test_duplicate_a_subproject(window, project, dialogs):
    root, _info = project
    window.open_project(str(root))
    window.settle()
    hero = _node(window, "subproject", "Hero")
    dialogs.answers = [{"name": "Villain"}]
    _actions(window.tree_panel.build_menu(hero))["Duplicate..."].trigger()
    window.settle()
    villain = _node(window, "subproject", "Villain")
    assert villain["parent_id"] == hero["parent_id"]
    tasks = {n["label"] for n in window.nodes if n["parent_id"] == villain["id"]}
    assert tasks == {n["label"] for n in window.nodes if n["parent_id"] == hero["id"]}
    assert window.status_text.text().startswith("Duplicated Hero as Villain")
    assert window.tree_panel.selected_node()["id"] == villain["id"]
