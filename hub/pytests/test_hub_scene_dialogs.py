"""A DCC menu's Publish Scene and New Version (``tik-hub --dialog``): only the hub's dialog,
attached to the DCC, and nothing else of the hub."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from tik_manager5_hub import app
from tik_manager5_hub.scene_dialogs import SceneDialogs, run_scene_dialog


@pytest.fixture
def maya_api(fake_maya):
    from tik_manager5_hub.api import connect_dcc

    return connect_dcc(str(fake_maya))


def _save_first_version(api, root, info):
    api.open_project(root)
    saved = api.call(
        "dcc.save_new_work", category_id=info["anim_category_id"], name="menu", notes="first"
    )
    assert saved["ok"], saved
    api.close_project()
    return saved


def _no_main_window():
    from tik_manager5_hub.main_window import MainWindow

    return not [w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow)]


def test_dialog_flag_is_parsed():
    assert app.parse_args(["--dialog", "publish"]).dialog == "publish"
    assert app.parse_args(["--dialog", "increment", "--runtime-dir", "x"]).dialog == "increment"
    with pytest.raises(SystemExit):
        app.parse_args(["--dialog", "explode"])


def test_new_version_shows_only_the_increment_dialog(qtbot, maya_api, project, dialogs):
    root, info = str(project[0]), project[1]
    _save_first_version(maya_api, root, info)
    dialogs.answers = [{"notes": "From the Maya menu"}]
    assert run_scene_dialog(maya_api, "increment", root) == 0
    shown = dialogs.seen[0]
    assert shown.windowTitle() == "Increment Version"
    assert isinstance(shown.parentWidget(), SceneDialogs)
    assert _no_main_window()
    maya_api.open_project(root)
    state = maya_api.raw("dcc.state", handle=maya_api.handle)
    assert state["context"]["number"] == 2
    maya_api.close_project()


def test_publish_shows_the_publish_window(qtbot, maya_api, project, monkeypatch):
    root, info = str(project[0]), project[1]
    _save_first_version(maya_api, root, info)
    seen = []

    def drive(window):
        seen.append(window)
        qtbot.waitUntil(lambda: bool(window.plan), timeout=10000)
        return QDialog.DialogCode.Rejected  # the artist looks, then cancels

    from tik_manager5_hub.views.publish_window import PublishWindow

    monkeypatch.setattr(PublishWindow, "exec", drive)
    assert run_scene_dialog(maya_api, "publish", root) == 0
    plan = seen[0].plan
    assert [c["plugin"] for c in plan["validations"]] == ["forbidden_nodes", "turtle"]
    assert [e["plugin"] for e in plan["extracts"]] == ["source", "alembic", "preview"]
    assert isinstance(seen[0].parentWidget(), SceneDialogs)
    assert _no_main_window()


def test_a_scene_that_is_no_work_version_opens_the_full_hub(qtbot, maya_api, project):
    # The stand-in Maya starts on an untitled scene.
    assert run_scene_dialog(maya_api, "publish", str(project[0])) is None
    assert not maya_api.is_open
    assert run_scene_dialog(maya_api, "publish", None) is None


def test_dialogs_come_up_owned_by_the_dcc(qtbot, maya_api, monkeypatch):
    from tik_manager5_hub import scene_dialogs

    owned = []
    monkeypatch.setattr(scene_dialogs, "set_owner", lambda w, h: owned.append((w, h)) or True)
    host = SceneDialogs(maya_api)
    qtbot.addWidget(host)
    maya_api.dcc = dict(maya_api.dcc or {}, window_handle=4242)
    assert host.own_dialogs()
    dialog = QDialog(host)
    dialog.show()
    other = QDialog()
    other.show()
    assert owned == []  # not while showing: Qt would make the host its owner again
    qtbot.waitUntil(lambda: owned == [(dialog, 4242)])
    QApplication.processEvents()
    assert owned == [(dialog, 4242)]
    dialog.close()
    other.close()
    host.background.shutdown()
    maya_api.dcc = dict(maya_api.dcc, window_handle=None)
    assert not host.own_dialogs()
