"""Remembered layout, the command registry and the first-run card (TM5-161)."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence

from tik_manager5_hub.layout import safe_geometry, ui_state
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.shortcuts import COMMANDS, CommandPalette, ShortcutsDialog

SCREENS = [QRect(0, 0, 1920, 1080)]


def _new_window(qtbot, settings, api=None):
    from tik_manager5_hub.api import local_api
    from tik_manager5_hub.main_window import MainWindow

    if api is None:
        api = local_api()
        api.hello()
    win = MainWindow(api, settings, live_updates=False)
    qtbot.addWidget(win)
    return win


def test_a_saved_window_comes_back_on_a_screen_that_is_there():
    assert safe_geometry([100, 80, 1200, 800], SCREENS) == QRect(100, 80, 1200, 800)
    # Its monitor is gone (it was on the right of this one): centred on the first screen.
    moved = safe_geometry([2500, 100, 1200, 800], SCREENS)
    assert SCREENS[0].contains(moved) and moved.size().width() == 1200
    # Bigger than the screen: shrunk to it. Mostly off the bottom edge: pulled up.
    assert safe_geometry([0, 0, 4000, 3000], SCREENS) == QRect(0, 0, 1920, 1080)
    assert safe_geometry([100, 1000, 800, 600], SCREENS).bottom() <= 1079
    for bad in (None, "x", [1, 2], [0, 0, 10, 10]):
        assert safe_geometry(bad, SCREENS) is None


def test_the_layout_and_view_toggles_are_remembered(qtbot, window, settings):
    window.body_split.setSizes([260, 800, 380])
    window.set_density("compact")
    window.set_header_visible(False)
    window.set_dcc_bar_wanted(False)
    window.resize(1300, 820)
    window.save_window_layout()
    ui = ui_state(HubSettings.load(settings.path))
    assert ui["density"] == "compact" and ui["header"] is False and ui["dcc_bar"] is False
    again = _new_window(qtbot, HubSettings.load(settings.path))
    assert again.density == "compact"
    assert not again.header_bar.isVisibleTo(again)
    screens = [s.availableGeometry() for s in QGuiApplication.screens()]
    assert again.geometry() == safe_geometry(ui["geometry"], screens)  # fitted to this screen
    assert sum(again.body_split.sizes()) > 0
    menu = {a.text(): a for a in again.build_view_menu().actions() if a.text()}
    assert menu["Compact"].isChecked() and not menu["Show the DCC Bar"].isChecked()
    menu["Reset the Layout"].trigger()
    assert again.density == "comfortable" and again.header_bar.isVisibleTo(again)


def test_expanded_nodes_and_toggles_resume_by_project_id(qtbot, window, project, settings):
    root, _info = project
    window.open_project(str(root))
    window.settle()
    tree = window.tree_panel
    hero = next(n for n in window.nodes if n["kind"] == "subproject" and n["label"] == "Hero")
    model = next(
        n
        for n in window.nodes
        if n["kind"] == "task" and n["parent_id"] == hero["id"] and n["label"] == "model"
    )
    tree._items[model["id"]].setExpanded(True)
    tree.show_omitted.setChecked(True)
    window.remember_selection()
    saved = ui_state(HubSettings.load(settings.path))["projects"][window.project_id]
    assert model["id"] in saved["expanded"] and saved["show_omitted"] is True

    # The same project at another path (a remapped drive): resumes by its id.
    fresh = HubSettings.load(settings.path)
    fresh.last_selection.clear()
    fresh.project_ids.clear()
    again = _new_window(qtbot, fresh)
    again.open_project(str(root))
    again.settle()
    assert again.tree_panel._items[model["id"]].isExpanded()
    assert again.tree_panel.show_omitted.isChecked()
    assert again.settings.selection_for(str(root))


def test_each_project_opened_in_one_window_resumes_its_own_layout(qtbot, window, project, tmp_path):
    from tik_manager5.engine import Engine, Principal

    other = tmp_path / "other"
    other.mkdir()
    engine = Engine.open(other, Principal("arda", "Arda Kutlu", "user"), host="ws-arda")
    props = engine.create_subproject(engine.create_project("Other Show").id, "Props", "asset")
    chair = engine.create_subproject(props.id, "Chair", "prop")
    engine.create_task(chair.id, "model")
    tree = window.tree_panel
    window.open_project(str(other))
    window.settle()
    tree._items[props.id].setExpanded(False)
    tree._items[chair.id].setExpanded(False)
    window.open_project(str(project[0]))  # saves Other Show's layout: Props closed
    window.settle()
    first = set(tree.expanded_ids())
    assert first  # the demo's subprojects open on its first fill
    window.open_project(str(other))
    window.settle()
    assert not tree._items[props.id].isExpanded()
    assert not set(tree.expanded_ids()) & first  # nothing carried over from the demo
    tree._items[props.id].setExpanded(True)
    window.open_project(str(project[0]))
    window.settle()
    window.open_project(str(other))
    window.settle()
    assert tree._items[props.id].isExpanded() and not tree._items[chair.id].isExpanded()


def test_commands_have_their_shortcuts_and_rules(window, project, dialogs):
    keys = {c.id: c.shortcut for c in COMMANDS}
    assert keys["refresh"] == "F5" and keys["search"] == "Ctrl+F" and keys["increment"] == "Ctrl+S"
    assert window.command_actions["refresh"].shortcut() == QKeySequence("F5")
    assert window.command_actions["open"].shortcut().isEmpty()  # the version list's Enter
    assert not window.run_command("refresh")  # no project yet
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.command_actions["search"].trigger()
    assert window.search.hasFocus() or window.focusWidget() is window.search
    assert not window.run_command("increment")  # no DCC attached
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.works_panel.versions.setFocus()
    dialogs.answers = [None]  # Delete asks first; cancel
    assert window.run_command("delete")
    assert window.works_panel.selected_version() is not None

    palette = CommandPalette(window)
    texts = [palette.list.item(i).text() for i in range(palette.list.count())]
    assert any(t.startswith("Refresh") for t in texts)
    palette.filter.setText("increment")
    item = palette.list.item(0)
    assert item.text().startswith("Increment Version")
    assert not item.flags() & Qt.ItemFlag.ItemIsEnabled  # no DCC here
    shortcuts = ShortcutsDialog(window)
    assert shortcuts.tree.topLevelItemCount() > len(COMMANDS)


def test_first_run_card_sets_things_up_once(qtbot, tmp_path, monkeypatch):
    settings = HubSettings.load(tmp_path / "first" / "hub.json")
    win = _new_window(qtbot, settings)
    monkeypatch.setattr(type(win), "found_dccs", lambda self: [("Maya", "/opt/maya/bin/maya")])
    card = win.maybe_show_first_run()
    assert card is not None and "Maya" in card.dccs_label.text()
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    studio = tmp_path / "studio"
    studio.mkdir()
    card.projects_root.setText(str(jobs))
    card.studio_folder.setText(str(studio))
    qtbot.waitUntil(lambda: "starts here" in card.studio_note.text())  # once typing pauses
    card.access_buttons["server"].setChecked(True)
    card.done_button.click()
    saved = HubSettings.load(settings.path)
    assert saved.projects_root == str(jobs)
    assert ui_state(saved)["first_run"] == "done" and ui_state(saved)["access_mode"] == "server"
    found = win.api.raw("settings.get")
    assert found["where"]["studio"]["folder"] == str(studio)
    assert win.maybe_show_first_run() is None  # once


def _structure(prefix):
    project = {"id": f"{prefix}p", "kind": "project", "parent_id": None, "label": prefix}
    nodes = [project]
    for n in (1, 2):
        sub = f"{prefix}s{n}"
        nodes.append({"id": sub, "kind": "subproject", "parent_id": project["id"], "label": sub})
        nodes.append(
            {
                "id": f"{sub}t",
                "kind": "task",
                "parent_id": sub,
                "label": f"{sub}t",
                "assignees": [{"id": "me"}],
            }
        )
    return nodes


def test_a_project_opened_in_my_tasks_keeps_its_saved_layout(qtbot):
    """Opening a project while My tasks is on neither loses its saved open nodes nor saves
    an empty layout over them: All shows them, as a first fill there would."""
    from tik_manager5_hub.views.tree_panel import TreePanel

    tree = TreePanel()
    qtbot.addWidget(tree)
    tree.me = "me"
    tree.set_nodes(_structure("A"))
    tree.set_mine(True)
    tree.reset()
    tree.restore_expanded = {"Bs1"}
    tree.set_nodes(_structure("B"))
    assert tree.expanded_ids() == ["Bs1"]  # what save_project_layout writes back
    tree.set_mine(False)
    assert tree.expanded_ids() == ["Bs1"]
    assert tree._items["Bs1"].isExpanded() and not tree._items["Bs2"].isExpanded()

    # No saved layout: the subprojects open, as on a first fill in All.
    tree.set_mine(True)
    tree.reset()
    tree.set_nodes(_structure("C"))
    tree.set_mine(False)
    assert tree.expanded_ids() == ["Cs1", "Cs2"]


def test_compact_shows_clearly_more(window):
    """Arda (2026-12-04): the two densities barely differed. Compact now has shorter work
    and tree rows, small thumbnails and tighter margins."""
    from PySide6.QtWidgets import QStyleOptionViewItem

    panel = window.works_panel
    option = QStyleOptionViewItem()
    rows = lambda: (  # noqa: E731
        panel.works.itemDelegate().sizeHint(option, None).height(),
        panel.versions.itemDelegate().sizeHint(option, None).height(),
    )
    comfortable = rows()
    window.set_density("compact", save=False)
    compact = rows()
    assert compact[0] <= comfortable[0] - 8 and compact[1] <= comfortable[1] - 24
    assert panel.versions.itemDelegate().thumb_h == 40
    assert window.tree_panel.tree.itemDelegate().compact
    window.set_density("comfortable", save=False)
    assert rows() == comfortable
