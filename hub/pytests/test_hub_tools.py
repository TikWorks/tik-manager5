"""The DCC bar's Tools menu (TM5-154): the attached DCC's extensions, nested by their menu
path, enabled by the scene, previewed before they change it, and run in the DCC."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QLabel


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


def _entries(menu, path=""):
    out = {}
    for action in menu.actions():
        if action.menu() is not None:
            out.update(_entries(action.menu(), f"{path}{action.text()}/"))
        elif action.text():
            out[path + action.text()] = action
    return out


def test_the_tools_menu_lists_the_dccs_tools_by_menu(maya_window):
    from tik_manager5_hub.views.tools_menu import load_tools

    window, _info, _runtime = maya_window
    assert window.dcc_bar.tools.isVisibleTo(window)
    load_tools(window)
    entries = _entries(window.dcc_bar.tools_menu)
    assert "Scene/Apply Project Settings..." in entries
    assert "Scene/Set FPS..." in entries and "Scene/Set Frame Range..." in entries
    assert "Inputs/Update All Inputs to Live..." in entries
    assert "Inputs/Reload All Inputs" in entries
    # No work version open yet: the scene tools say why they are off.
    fps = entries["Scene/Set FPS..."]
    assert not fps.isEnabled()
    assert fps.toolTip().startswith("Open or save a work version first.")
    assert "(Tik Manager)" in fps.toolTip()


def test_set_fps_previews_asks_then_applies(maya_window, dialogs):
    from tik_manager5_hub.views.tools_menu import load_tools, run_tool

    window, info, _runtime = maya_window
    dialogs.answers = [{"notes": "Saved for the tools"}]
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.ingest_version()
    window.settle()
    window.api.call("metadata.set", record_id=info["project_id"], key="fps", value=25)
    load_tools(window)
    assert _entries(window.dcc_bar.tools_menu)["Scene/Set FPS..."].isEnabled()

    dialogs.answers = [None]  # Cancel: nothing changes
    assert not run_tool(window, "set_fps")
    shown = " ".join(label.text() for label in dialogs.seen[-1].findChildren(QLabel))
    assert "This changes the open scene" in shown
    assert "24 fps; the project says 25 fps" in shown
    assert [f["key"] for f in window.api.call("dcc.check")["findings"]] == ["fps"]

    dialogs.answers = [{}]
    assert run_tool(window, "set_fps")
    assert window.api.call("dcc.check")["findings"] == []
    assert "fps 25" in window.status_text.text()
    # Nothing left to change: no question, just the status.
    assert run_tool(window, "set_fps")
    assert "nothing to change" in window.status_text.text().lower()


def test_reload_all_inputs_runs_in_the_dcc(maya_window, dialogs):
    from tik_manager5_hub.views.tools_menu import load_tools, run_tool

    window, _info, runtime = maya_window
    load_tools(window)
    assert not run_tool(window, "reload_inputs")  # no inputs yet
    assert "no inputs" in window.status_text.text()
