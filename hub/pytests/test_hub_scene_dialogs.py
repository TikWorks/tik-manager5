"""A DCC menu's Publish Scene and New Version (``tik-hub --dialog``): only the hub's dialog,
attached to the DCC, and nothing else of the hub."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QMessageBox

from tik_manager5_hub import app, theme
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
    assert shown.windowTitle() == "New Version"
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


def _check(step, plugin, label):
    return {
        "step": step,
        "plugin": plugin,
        "label": label,
        "state": "idle",
        "message": "",
        "fixable": True,
        "selectable": False,
        "ignorable": True,
    }


#: A workflow file with two steps of one plugin, twice. As the graph names them, the first has
#: the plugin's own name.
STEPS_PLAN = dict(
    PLAN,
    validations=[
        _check("naming", "naming", "Naming"),
        _check("ngons", "ngons", "N-gons"),
        _check("naming-2", "naming", "Naming"),
    ],
    extracts=[
        dict(PLAN["extracts"][0], step="source"),
        dict(PLAN["extracts"][1], step="alembic"),
        dict(PLAN["extracts"][1], step="alembic-2"),
    ],
)


def test_two_steps_of_one_extract_are_two_rows(qtbot):
    window, api = _publish_window(qtbot, STEPS_PLAN)
    boxes = [_extract_box(window, step) for step in ("source", "alembic", "alembic-2")]
    assert [b.text() for b in boxes] == ["Source", "Alembic (alembic)", "Alembic (alembic-2)"]
    window.extracts.selectRow(window._extract_row("alembic"))
    window.form.editors[("step",)][0].setText("0.5")
    window.extracts.selectRow(window._extract_row("alembic-2"))
    assert window.form.editors[("step",)][0].text() == ""  # the other step's value is not here
    window.form.editors[("step",)][0].setText("0.25")
    boxes[1].setChecked(False)
    window._finished({"ok": False, "message": "boom"})  # reads the plan again
    assert _extract_box(window, "alembic-2").isChecked()
    window.notes.setPlainText("Final")
    window.publish()
    sent = next(params for method, params in api.calls if method == "dcc.publish_start")
    assert sent["skip"] == ["alembic"]
    assert sent["settings"] == {"alembic": {"step": 0.5}, "alembic-2": {"step": 0.25}}
    window._show_event(
        {"step": "alembic-2", "plugin": "alembic", "kind": "extractor", "state": "ok"}
    )
    states = [window.extracts.item(row, 2).text() for row in range(3)]
    assert states == ["Not run", "Not run", "Passed"]
    window._timer.stop()


def test_two_steps_of_one_check_are_run_and_ignored_apart(qtbot):
    window, api = _publish_window(qtbot, STEPS_PLAN)
    assert [window.table.item(row, 0).text() for row in range(3)] == [
        "Naming (naming)",
        "N-gons",
        "Naming (naming-2)",
    ]
    failed = dict(_check("naming-2", "naming", "Naming"), state="failed", message="Bad name")
    window._checked({"checks": [failed, dict(failed, step="naming")]})
    assert window.blocking() == ["Naming (naming)", "Naming (naming-2)"]
    asked = []
    window.ask_reason = lambda label: asked.append(label) or "The rig needs it"
    window.set_ignored("naming-2", True)
    assert asked == ["Naming (naming-2)"]
    assert window.blocking() == ["Naming (naming)"]
    assert window.options()["ignore"] == {"naming-2": "The rig needs it"}
    window.show_plan(STEPS_PLAN)  # read again: the reason stays
    assert window.options()["ignore"] == {"naming-2": "The rig needs it"}
    window.validate("naming-2")
    window.fix("naming")
    assert api.calls[-2:] == [
        ("dcc.validate", {"plugin": "naming-2"}),
        ("dcc.fix", {"plugin": "naming"}),
    ]
    window._show_event({"step": "naming-2", "plugin": "naming", "kind": "validator", "state": "ok"})
    states = {step: check["state"] for step, check in window.checks.items()}
    assert states["naming-2"] == "ok" and states["naming"] != "ok"


def test_a_check_whose_condition_does_not_hold_reads_as_skipped(qtbot):
    why = 'Skipped: metadata stage is "layout".'
    skipped = dict(_check("naming-2", "naming", "Naming"), state="skipped", message=why)
    checks = [*STEPS_PLAN["validations"][:2], skipped]
    window, _api = _publish_window(qtbot, STEPS_PLAN)
    failed = dict(_check("naming-2", "naming", "Naming"), state="failed", message="Bad name")
    window._checked({"checks": [failed]})
    window.ask_reason = lambda _label: "The rig needs it"
    window.set_ignored("naming-2", True)
    window.show_plan(dict(STEPS_PLAN, validations=checks))  # it is no longer for this publish

    def row():
        cell = window.table.cellWidget(2, 1)
        ignore = window.table.cellWidget(2, 4).findChild(QCheckBox)
        text = window.table.item(2, 2)
        muted = text.foreground().color() == QColor(theme.current()["muted"])
        return cell.text(), cell.property("role"), text.text(), muted, ignore.isEnabled()

    assert row() == ("Skipped", "muted", why, True, False)
    assert window.options()["ignore"] == {}
    window._checked({"checks": [skipped]})  # Validate answers the same
    assert row() == ("Skipped", "muted", why, True, False) and window.blocking() == []


def test_two_plugins_with_one_label_keep_it(qtbot):
    """Only two steps of one plugin need more than the label."""
    checks = [_check("naming", "naming", "Naming"), _check("names", "names", "Naming")]
    window, _api = _publish_window(qtbot, dict(PLAN, validations=checks))
    assert [window.table.item(row, 0).text() for row in range(2)] == ["Naming", "Naming"]


def test_progress_of_a_category_publish_finds_its_rows_by_plugin(qtbot):
    """A category's checks are named by plugin, while the run names its steps."""
    plan = dict(PLAN, validations=[_check("AbcCheck", "AbcCheck", "Abc")])
    window, _api = _publish_window(qtbot, plan)
    window._show_event(
        {"step": "abccheck", "plugin": "AbcCheck", "kind": "validator", "state": "ok"}
    )
    window._show_event({"step": "source-2", "plugin": "source", "kind": "extractor", "state": "ok"})
    assert window.checks["AbcCheck"]["state"] == "ok"
    assert window.extracts.item(0, 2).text() == "Passed"
