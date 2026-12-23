"""Task management in the hub (TM5-176): assign people and set a task's status from the
tree's menu and the task bar, the people picker, My tasks, and "Assigned to me"."""

from __future__ import annotations

from PySide6.QtCore import Qt


def _actions(menu):
    out = {}
    for action in menu.actions():
        if action.text():
            out[action.text()] = action
    return out


def _node(window, kind, label, under=""):
    return next(
        n
        for n in window.nodes
        if n["kind"] == kind
        and n["label"] == label
        and window.breadcrumb(n["id"]).startswith(under)
    )


def _open(window, project):
    root, _info = project
    window.open_project(str(root))
    window.settle()
    return window.me_id()


def test_assign_me_and_set_status_from_the_tree_menu(window, project):
    me = _open(window, project)
    panel = window.tree_panel
    model = _node(window, "task", "model", "Assets / Hero")
    assert model["task_status"] == "not_started" and model["assignees"] == []
    menu = panel.build_menu(model)
    entries = _actions(menu)
    assert {"Assign to Me", "Assign People...", "Status"} <= set(entries)
    entries["Assign to Me"].trigger()
    window.settle()
    model = _node(window, "task", "model", "Assets / Hero")
    assert [p["id"] for p in model["assignees"]] == [me]
    assert not _actions(panel.build_menu(model))["Assign to Me"].isEnabled()  # already on it
    status = _actions(panel.build_menu(model))["Status"].menu()
    _actions(status)["Review"].trigger()
    window.settle()
    model = _node(window, "task", "model", "Assets / Hero")
    assert model["task_status"] == "review"
    assert _actions(_actions(panel.build_menu(model))["Status"].menu())["Review"].isChecked()
    assert "Review" in panel._items[model["id"]].toolTip(0)
    assert panel.mine_button.text() == "My tasks  1"

    # The works filter's "Assigned to me" turns on once anyone is assigned.
    panel.select(model["id"])
    window.settle()
    assert window.works_panel.chips["assigned"].isEnabled()


def test_the_task_bar_shows_status_and_people_and_takes_people_off(window, project):
    me = _open(window, project)
    model = _node(window, "task", "model", "Assets / Hero")
    window.tree_panel.select(model["id"])
    window.settle()
    bar = window.works_panel.task_bar
    assert bar.isVisible() and bar.status_button.text().startswith("Not started")
    assert bar.chips == {}
    assert window.assign_people([model], [me, "adam"])
    window.settle()
    assert set(bar.chips) == {me, "adam"}
    _actions(bar.status_menu)["In progress"].trigger()
    window.settle()
    assert _node(window, "task", "model", "Assets / Hero")["task_status"] == "in_progress"
    assert bar.status_button.text().startswith("In progress")
    bar.unassign.emit("adam")
    window.settle()
    assert set(bar.chips) == {me}

    # A subproject, or several tasks, has no bar.
    window.tree_panel.select(_node(window, "subproject", "Hero")["id"])
    window.settle()
    assert not bar.isVisible()


def test_the_picker_assigns_several_tasks_and_shows_who_is_on_some(window, project):
    me = _open(window, project)
    model = _node(window, "task", "model", "Assets / Hero")
    rig = _node(window, "task", "rig", "Assets / Hero")
    window.assign_people([model], ["adam"])
    window.settle()
    tasks = [_node(window, "task", "model", "Assets / Hero"), rig]
    picker = window.open_people_picker(tasks)
    assert picker is not None
    # A pop-up with no title bar of its own (its heading names it).
    assert picker.windowType() == Qt.WindowType.Popup
    ids = [
        picker.list.item(i).data(Qt.ItemDataRole.UserRole + 7) for i in range(picker.list.count())
    ]
    assert ids[0] == me  # the person acting comes first
    adam = picker.item_for("adam")
    assert adam.checkState() == Qt.CheckState.PartiallyChecked and "on 1 of 2" in adam.text()
    adam.setCheckState(Qt.CheckState.Checked)  # a click goes all the way
    window.settle()
    for label in ("model", "rig"):
        assert "adam" in [
            p["id"] for p in _node(window, "task", label, "Assets / Hero")["assignees"]
        ]
    assert picker.item_for("adam").checkState() == Qt.CheckState.Checked
    picker.item_for("adam").setCheckState(Qt.CheckState.Unchecked)
    window.settle()
    assert _node(window, "task", "rig", "Assets / Hero")["assignees"] == []
    picker.search.setText("zz-nobody")
    assert all(picker.list.item(i).isHidden() for i in range(picker.list.count()))
    picker.close()

    # Several tasks picked in the tree: the menu says how many and acts on all of them.
    panel = window.tree_panel
    panel.select(model["id"])
    panel._items[rig["id"]].setSelected(True)
    menu = panel.build_menu(model)
    assert "2 tasks" in [a.text() for a in menu.actions()]
    _actions(_actions(menu)["Status"].menu())["Done"].trigger()
    window.settle()
    assert {_node(window, "task", t, "Assets / Hero")["task_status"] for t in ("model", "rig")} == {
        "done"
    }


def test_my_tasks_lists_mine_by_status_and_comes_back_to_the_structure(window, project):
    me = _open(window, project)
    panel = window.tree_panel
    model = _node(window, "task", "model", "Assets / Hero")
    anim = next(n for n in window.nodes if n["kind"] == "task" and n["label"] == "anim")
    window.assign_people([model, anim], [me])
    window.set_task_status([anim], "in_progress")
    window.settle()
    panel.set_mine(True)
    assert panel.mine and not panel.buttons_row.isVisible()
    headings = [panel.tree.topLevelItem(i).text(0) for i in range(panel.tree.topLevelItemCount())]
    assert headings == ["In progress", "Not started"]
    heading = panel.tree.topLevelItem(0).data(0, panel_role())
    assert panel.build_menu(heading).isEmpty()  # a heading is no node: no Edit or Delete
    assert set(panel._items) == {model["id"], anim["id"]}
    assert panel._items[model["id"]].data(0, panel_role())["mine_path"] == "Assets › Hero"
    panel.select(model["id"])
    window.settle()
    assert window.works_panel.title.text() == "model"  # its works, as from the tree
    panel.filter.setText("anim")
    assert panel._items[model["id"]].isHidden() and not panel._items[anim["id"]].isHidden()
    panel.filter.setText("")
    rig = _node(window, "task", "rig", "Assets / Hero")
    panel.select(rig["id"])  # not mine: back to the structure to show it
    assert not panel.mine and panel.selected_node()["id"] == rig["id"]


def test_a_tracker_owned_task_is_read_only(window, project):
    _open(window, project)
    panel = window.tree_panel
    model = {**_node(window, "task", "model", "Assets / Hero"), "locked_by": "Kitsu"}
    entries = _actions(panel.build_menu(model))
    assert not entries["Assign to Me"].isEnabled()
    assert not entries["Assign People..."].isEnabled()
    assert not entries["Status"].isEnabled()
    assert "Kitsu" in entries["Assign People..."].toolTip()
    bar = window.works_panel.task_bar
    bar.set_task(model, window.me_id(), "Kitsu")
    assert not bar.status_button.isEnabled() and not bar.add_button.isVisible()
    assert bar.lock_label.text() == "Managed by Kitsu"


def panel_role():
    from tik_manager5_hub.views.tree_panel import NODE_ROLE

    return NODE_ROLE


def test_pickers_and_menus_opened_again_and_again_do_not_pile_up(window, project, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QMenu

    from tik_manager5_hub.views.people_picker import PeoplePicker

    _open(window, project)
    tasks = [_node(window, "task", "model", "Assets / Hero")]
    first = window.open_people_picker(tasks)
    first.close()
    last = window.open_people_picker(tasks)
    from tik_manager5_hub import launching, status_actions

    class Menu(QMenu):
        def exec(self, *args):  # the artist closes it at once
            return None

    monkeypatch.setattr(launching, "QMenu", Menu)
    monkeypatch.setattr(status_actions, "QMenu", Menu)
    menus = len(window.findChildren(QMenu))
    for _ in range(3):
        window.show_launch_menu()
        window.project_chip_menu(exec_menu=True)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert window.findChildren(PeoplePicker) == [last]
    assert len(window.findChildren(QMenu)) == menus
    # The picker still follows the tasks after the old one went.
    assert window.assign_people(tasks, ["adam"]) and window.people_picker is last
    last.close()


def test_review_words():
    from tik_manager5_hub.views.task_status import review_words

    def words(state, open_notes=0):
        return review_words({"state": state, "open_notes": open_notes, "notes": 2})

    assert review_words(None) == ("", "")
    assert words("in_review") == ("In review", "task_review")
    assert words("approved") == ("Approved", "task_done")
    assert words("retake", 2) == ("↩ 2 notes", "task_retake")
    assert words("retake", 1) == ("↩ 1 note", "task_retake")
    assert words("retake", 0) == ("↩ answered", "muted")  # nothing is left to do
    # Said in the decision's own line, with no note to answer: still to do.
    assert review_words({"state": "retake", "open_notes": 0, "notes": 0})[1] == "task_retake"
    assert words("withdrawn") == ("", "")


def test_retake_is_a_status_with_its_own_shape_and_colour(qtbot):
    from tik_manager5.core.annotations import TASK_STATUSES
    from tik_manager5_hub import theme
    from tik_manager5_hub.views.task_status import STATUS_LABELS, STATUSES, status_icon, status_of

    assert STATUSES == TASK_STATUSES and STATUS_LABELS["retake"] == "Retake"
    assert status_of({"task_status": "retake"}) == "retake"
    for palette in (theme.DARK, theme.LIGHT):
        used = [palette[k] for k in palette if k != "task_retake"]
        assert palette["task_retake"] not in used

    def shape(status):  # which pixels are painted, whatever their colour
        image = status_icon(status).pixmap(14, 14).toImage()
        return {
            (x, y)
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() > 127
        }

    for other in ("not_started", "in_progress", "review"):
        assert len(shape("retake") ^ shape(other)) > 10


def test_my_tasks_lists_retake_first(window, project):
    me = _open(window, project)
    panel = window.tree_panel
    model = _node(window, "task", "model", "Assets / Hero")
    rig = _node(window, "task", "rig", "Assets / Hero")
    anim = next(n for n in window.nodes if n["kind"] == "task" and n["label"] == "anim")
    window.assign_people([model, rig, anim], [me])
    window.set_task_status([anim], "in_progress")
    window.set_task_status([rig], "retake")
    window.settle()
    panel.set_mine(True)
    headings = [panel.tree.topLevelItem(i).text(0) for i in range(panel.tree.topLevelItemCount())]
    assert headings == ["Retake", "In progress", "Not started"]
