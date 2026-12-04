"""A DCC menu's Publish Scene and New Version (``tik-hub --dialog``): only the hub's dialog,
attached to the DCC, and nothing else of the hub."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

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
    placed = []
    monkeypatch.setattr(scene_dialogs, "place_over", lambda w, h: placed.append((w, h)) or True)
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
    assert placed == [(dialog, 4242)]  # over the DCC, not under the mouse
    dialog.close()
    other.close()
    host.background.shutdown()
    maya_api.dcc = dict(maya_api.dcc, window_handle=None)
    assert not host.own_dialogs()


def test_a_dialog_opens_over_the_dcc_and_fits_its_monitor(qtbot, monkeypatch):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QGuiApplication

    from tik_manager5_hub import owner

    area = QGuiApplication.primaryScreen().availableGeometry()
    dcc = QRect(area.left() + 100, area.top() + 50, 400, 300)
    monkeypatch.setattr(owner, "owner_geometry", lambda handle: dcc)
    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog.resize(200, 100)
    assert owner.place_over(dialog, 4242)
    assert abs(dialog.frameGeometry().center().x() - dcc.center().x()) <= 1
    assert abs(dialog.frameGeometry().center().y() - dcc.center().y()) <= 1
    dialog.resize(area.width() + 500, 100)  # wider than the monitor
    assert owner.place_over(dialog, 4242)
    assert dialog.frameGeometry().width() <= area.width()
    assert area.contains(dialog.frameGeometry().topLeft())
    monkeypatch.setattr(owner, "owner_geometry", lambda handle: None)
    assert not owner.place_over(dialog, 4242)


class _FakeDcc:
    """The sidecar's publish calls, answered at once."""

    def __init__(self, plan):
        self.plan = plan
        self.progress = {"running": True, "events": []}
        self.calls = []

    def call(self, method, **params):
        self.calls.append((method, params))
        if method == "dcc.publish_plan":
            return self.plan
        if method == "dcc.publish_progress":
            return self.progress
        return {"ok": True}


class _Now:
    def run(self, call, done, failed):
        try:
            result = call()
        except Exception as exc:  # noqa: BLE001 - as the real one
            failed(exc)
            return
        done(result)


def _publish_window(qtbot, plan):
    from tik_manager5_hub.views.publish_window import PublishWindow

    api = _FakeDcc(plan)
    window = PublishWindow(api, _Now())
    qtbot.addWidget(window)
    window.load()
    return window, api


PLAN = {
    "ok": True,
    "work_name": "SH0010_Animation_main",
    "category": "Animation",
    "work_version": 3,
    "expected_number": 2,
    "validations": [],
    "trackers": [],
    "extracts": [
        {
            "plugin": "source",
            "label": "Source",
            "optional": False,
            "settings": {"step": {"type": "float", "default": 1.0}},
        },
        {
            "plugin": "alembic",
            "label": "Alembic",
            "optional": True,
            "settings": {"step": {"type": "float", "default": 1.0}},
        },
    ],
}


def _extract_box(window, plugin):
    from PySide6.QtWidgets import QCheckBox

    return window.extracts.cellWidget(window._extract_row(plugin), 0).findChild(QCheckBox)


def test_a_failed_publish_keeps_the_extract_choices(qtbot):
    window, api = _publish_window(qtbot, PLAN)
    _extract_box(window, "alembic").setChecked(False)
    window.extracts.selectRow(window._extract_row("alembic"))
    window.form.editors[("step",)][0].setText("0.5")
    window.extracts.selectRow(window._extract_row("source"))
    window.form.editors[("step",)][0].setText("2")
    window._finished({"ok": False, "message": "boom"})  # reads the plan again
    options = window.options()
    assert options["skip"] == ["alembic"]
    assert options["settings"] == {"alembic": {"step": 0.5}, "source": {"step": 2.0}}
    assert window.form.editors[("step",)][0].text() == "2.0"  # the first row, its value
    # A plan without the alembic forgets it; a required extract is always on.
    source_only = dict(PLAN, extracts=[dict(PLAN["extracts"][0])])
    window.show_plan(source_only)
    assert window.options()["skip"] == [] and set(window.options()["settings"]) == {"source"}


def test_a_running_publish_asks_before_closing(qtbot, monkeypatch):
    window, api = _publish_window(qtbot, PLAN)
    window.notes.setPlainText("Final")
    window.show()
    window.publish()
    assert window._timer.isActive()
    asked = []

    def answer(button):
        def question(*args):
            asked.append(args[1])
            return button

        return question

    monkeypatch.setattr(QMessageBox, "question", answer(QMessageBox.StandardButton.No))
    window.reject()  # Close, Esc and the window's X
    assert asked and window.isVisible() and window._timer.isActive()
    api.progress = {"running": False, "events": [], "result": {"ok": True, "message": "Done"}}
    with qtbot.waitSignal(window.accepted, timeout=1000):
        window._poll()
    assert window.result == {"ok": True, "message": "Done"}
    assert not window.isVisible()

    window, api = _publish_window(qtbot, PLAN)
    window.notes.setPlainText("Final")
    window.show()
    window.publish()
    monkeypatch.setattr(QMessageBox, "question", answer(QMessageBox.StandardButton.Yes))
    with qtbot.waitSignal(window.rejected, timeout=1000):
        window.reject()
    assert not window.isVisible() and not window._timer.isActive()


def test_a_bad_progress_answer_stops_the_polling(qtbot, monkeypatch):
    window, api = _publish_window(qtbot, PLAN)
    window.notes.setPlainText("Final")
    window.show()
    window.publish()
    api.progress = None  # not a dict: .get raises AttributeError
    window._poll()
    assert not window._timer.isActive() and window.problem.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail("asked"))
    window.reject()  # nothing runs any more: closes without asking
    assert not window.isVisible()
