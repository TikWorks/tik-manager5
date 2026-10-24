"""Deleting from the hub (TM5-148): what a delete hides, a typed confirmation for
published work, restore with parents, batch delete and Purge Deleted Files."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel

from tik_manager5_hub.views.works_panel import ITEM_ROLE


def _node(window, kind, label):
    return next(n for n in window.nodes if n["kind"] == kind and n["label"] == label)


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def test_deleting_published_work_asks_for_its_name(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    hero = _node(window, "subproject", "Hero")
    dialogs.answers = [{"reason": "redesign"}]
    window.delete_node(hero)
    window.settle()
    asked = dialogs.seen[-1]
    texts = [label.text() for label in asked.findChildren(QLabel)]
    assert any(t.startswith("Hides ") and "publish version" in t for t in texts)
    assert not asked.ok_button.isEnabled()  # the name was not typed
    assert any(n["id"] == hero["id"] for n in window.nodes)

    dialogs.answers = [{"reason": "redesign", "typed": "Hero"}]
    window.delete_node(hero)
    window.settle()
    assert all(n["id"] != hero["id"] for n in window.nodes)
    window.tree_panel.show_deleted.setChecked(True)
    window.settle()
    tip = window.tree_panel._items[hero["id"]].toolTip(0)
    assert tip.startswith("Deleted by ") and tip.endswith(": redesign")

    # Restoring a task under it offers to bring Hero back too.
    model = next(
        n
        for n in window.nodes
        if n["kind"] == "task" and n["parent_id"] == hero["id"] and n["label"] == "model"
    )
    window.api.call("structure.delete", record_id=model["id"])
    window.reload()
    window.settle()
    dialogs.answers = [{}]
    window.restore_node(next(n for n in window.nodes if n["id"] == model["id"]))
    window.settle()
    assert dialogs.seen[-1].windowTitle() == "Restore with parents"
    states = {n["id"]: n["deleted"] for n in window.nodes}
    assert states[hero["id"]] is False and states[model["id"]] is False


def test_batch_delete_versions(window, project, dialogs):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    view = window.works_panel.versions
    view.item(1).setSelected(True)
    view.item(2).setSelected(True)
    chosen = window.works_panel.selected_versions()
    assert [v["number"] for v in chosen] == [6, 5, 4]
    menu = _actions(window.build_version_menu(chosen[0]))
    assert "Delete..." not in menu
    dialogs.answers = [{"reason": "bad saves"}]
    menu["Delete 3 versions..."].trigger()
    window.settle()
    left = [view.item(i).data(ITEM_ROLE)["number"] for i in range(view.count())]
    assert left == [3, 2, 1]


def test_purge_deleted_files(window, project, dialogs, monkeypatch):
    from tik_manager5_hub.views.purge_dialog import PurgeDialog

    root, info = project
    window.open_project(str(root))
    window.settle()
    lantern = _node(window, "subproject", "Lantern")
    dialogs.answers = [{"reason": "cut"}]
    window.delete_node(lantern)
    window.settle()
    monkeypatch.setattr(PurgeDialog, "exec", lambda self: 0)
    dialog = window.purge_deleted()
    assert len(dialog.items) == 1 and dialog.items[0]["path"] == "Assets/Lantern"
    assert dialog.list.topLevelItem(0).text(2) == "cut"
    assert "1 of 1 deleted items ticked" in dialog.summary.text()
    dialogs.answers = [{}]
    assert dialog.purge()
    assert dialog.summary.text().startswith("Purged 1 item, ")
    assert dialog.items == []
    window.tree_panel.show_deleted.setChecked(True)
    window.settle()
    tip = window.tree_panel._items[lantern["id"]].toolTip(0)
    assert "Its files were purged by " in tip


def test_purge_plans_once_for_the_cutoff_stopped_on(qtbot, window, project, monkeypatch):
    from tik_manager5_hub.views.purge_dialog import PurgeDialog

    root, _info = project
    window.open_project(str(root))
    window.settle()
    monkeypatch.setattr(PurgeDialog, "exec", lambda self: 0)
    dialog = window.purge_deleted()
    assert not dialog.older_than.keyboardTracking()
    plans = []
    real_call = dialog.api.call

    def counting(method, **kwargs):
        if method == "purge.plan":
            plans.append(kwargs["older_than_days"])
        return real_call(method, **kwargs)

    monkeypatch.setattr(dialog.api, "call", counting)
    for days in (1, 2, 3):
        dialog.older_than.setValue(days)
    assert plans == []
    qtbot.waitUntil(lambda: plans == [3])
    # Purge pressed before a new cutoff's plan ran: that plan runs first.
    dialog.older_than.setValue(4)
    assert dialog.purge() is False  # nothing deleted, so nothing ticked
    assert plans == [3, 4] and not dialog._reload.isActive()
    # Typed but not committed (a Purge click need not take focus): planned first.
    dialog.older_than.lineEdit().selectAll()
    qtbot.keyClicks(dialog.older_than.lineEdit(), "5")
    assert dialog.older_than.value() == 4
    assert dialog.purge() is False
    assert plans == [3, 4, 5]
    # A cutoff changed just before closing plans nothing afterwards.
    dialog.older_than.setValue(6)
    dialog.reject()
    qtbot.wait(500)
    assert plans == [3, 4, 5] and not dialog._reload.isActive()


def test_purge_never_runs_a_plan_the_owner_has_not_seen(qtbot, window, project, monkeypatch):
    from PySide6.QtCore import Qt

    from tik_manager5_hub.views import purge_dialog
    from tik_manager5_hub.views.purge_dialog import PurgeDialog

    root, _info = project
    window.open_project(str(root))
    window.settle()
    monkeypatch.setattr(PurgeDialog, "exec", lambda self: 0)
    dialog = window.purge_deleted()
    plans, runs = [], []

    def fake(method, **kwargs):
        if method == "purge.plan":
            plans.append(kwargs["older_than_days"])
            items = [
                {"record_id": r, "path": f"Assets/{r}", "kind": "subproject", "files": []}
                for r in ("a", "b")
            ]
            return {"items": items}
        runs.append(kwargs)
        return {"purged": [], "freed": 0}

    monkeypatch.setattr(dialog.api, "call", fake)
    monkeypatch.setattr(purge_dialog, "confirm", lambda *_a, **_k: True)
    dialog.load()
    dialog.list.topLevelItem(1).setCheckState(0, Qt.CheckState.Unchecked)
    # Typed but not committed, then Purge: the new plan is shown, nothing is purged.
    dialog.older_than.lineEdit().selectAll()
    qtbot.keyClicks(dialog.older_than.lineEdit(), "30")
    assert dialog.purge() is False
    assert runs == [] and plans[-1] == 30 and not dialog._reload.isActive()
    assert "review the list" in dialog.summary.text()
    # An arrow step just before Purge: the same.
    dialog.older_than.setValue(31)
    assert dialog.purge() is False
    assert runs == [] and plans[-1] == 31
