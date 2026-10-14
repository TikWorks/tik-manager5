"""The hub opened from a DCC's shelf: attached to the sidecar inside a stand-in Maya, it
shows the DCC bar and runs the scene actions in that Maya."""

from __future__ import annotations

import pytest

from tik_manager5_hub.views.works_panel import ITEM_ROLE, WorksPanel


def _items(view):
    return [view.item(i).data(ITEM_ROLE) for i in range(view.count())]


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
    yield win, project[1], fake_maya
    win.background.shutdown()
    api.close_project()


def test_attached_hub_shows_the_dcc_bar(maya_window):
    window, _info, _runtime = maya_window
    assert window.api.dcc["name"] == "maya"
    assert window.dcc_bar.isVisibleTo(window)
    assert window.dcc_bar.name.text() == "Maya 2025"
    assert window.dcc_bar.scene.text() == "Untitled scene"
    assert not window.dcc_bar.increment.isEnabled()
    assert "Maya" in window.windowTitle()
    assert window.save_new_work_button.isVisibleTo(window)


def test_save_new_work_then_increment_then_publish(maya_window, dialogs):
    window, info, runtime = maya_window
    window.reveal(info["anim_category_id"])
    window.settle()
    assert window.save_new_work_button.isEnabled()

    dialogs.answers = [{"name": "hub", "notes": "First save from the hub"}]
    window.save_new_work()
    window.settle()
    work = window.works_panel.selected_work()
    assert work["label"] == "anim_Animation_hub"
    assert window.works_panel.selected_version()["number"] == 1
    assert window.dcc_bar.scene.text() == "anim_Animation_hub v001"
    assert window.dcc_bar.increment.isEnabled()

    dialogs.answers = [{"notes": "Second pass"}]
    window.increment_version()
    window.settle()
    assert window.works_panel.selected_version()["number"] == 2
    assert window.works_panel.selected_version()["notes"] == "Second pass"

    dialogs.answers = [{"notes": "For lighting"}]
    window.publish_scene()
    window.settle()
    assert window.works_panel.tab == WorksPanel.PUBLISH
    published = window.works_panel.selected_version()
    assert published["kind"] == "publish_version" and published["number"] == 1


def test_ingest_version_into_the_selected_work(maya_window, dialogs):
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    dialogs.answers = [{"notes": "Ingested"}]
    window.ingest_version()
    window.settle()
    selected = window.works_panel.selected_version()
    assert selected["number"] == 7 and selected["notes"] == "Ingested"


def test_load_and_import(maya_window, qtbot):
    window, info, runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    version = _items(window.works_panel.versions)[-1]
    window.open_version(version)
    window.settle()
    qtbot.waitUntil(lambda: "v001" in window.dcc_bar.scene.text(), timeout=10000)

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    live = window.works_panel.selected_version()
    window.import_publish(live, reference=True)
    window.settle()
    log = runtime / "maya.log"
    qtbot.waitUntil(lambda: log.exists() and "reference" in log.read_text(), timeout=10000)
    assert log.read_text().strip().endswith("hero.abc")


def test_a_refused_scene_action_shows_why():
    from tik_manager5_hub.actions import _ok, scene_details
    from tik_manager5_hub.api import HubError

    refused = {
        "ok": False,
        "message": "Validation failed; nothing was published.",
        "details": ["no_todo: The scene still says TODO.", ""],
    }
    with pytest.raises(HubError) as info:
        _ok(refused)
    assert info.value.message == (
        "Validation failed; nothing was published.\n• no_todo: The scene still says TODO."
    )
    assert info.value.data["details"][0].startswith("no_todo")
    assert scene_details({"details": ["a", "b"]}) == "a\nb"
