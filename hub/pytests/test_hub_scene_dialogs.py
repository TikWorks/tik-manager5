"""A DCC menu's Publish Scene, New Version and Send to Review (``tik-hub --dialog``):
only the hub's dialog, attached to the DCC, and nothing else of the hub."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QLabel,
    QMessageBox,
    QPushButton,
)

from tik_manager5_hub import app, theme
from tik_manager5_hub.api import HubError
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
    assert app.parse_args(["--dialog", "review"]).dialog == "review"
    with pytest.raises(SystemExit):
        app.parse_args(["--dialog", "explode"])


def test_new_version_shows_only_the_increment_dialog(qtbot, maya_api, project, dialogs, settings):
    root, info = str(project[0]), project[1]
    _save_first_version(maya_api, root, info)
    dialogs.answers = [{"notes": "From the Maya menu"}]
    assert run_scene_dialog(maya_api, "increment", root, settings) == 0
    shown = dialogs.seen[0]
    assert shown.windowTitle() == "New Version"
    assert isinstance(shown.parentWidget(), SceneDialogs)
    assert _no_main_window()
    maya_api.open_project(root)
    state = maya_api.raw("dcc.state", handle=maya_api.handle)
    assert state["context"]["number"] == 2
    maya_api.close_project()


def test_publish_shows_the_publish_window(qtbot, maya_api, project, monkeypatch, settings):
    root, info = str(project[0]), project[1]
    _save_first_version(maya_api, root, info)
    seen = []

    def drive(window):
        seen.append(window)
        qtbot.waitUntil(lambda: bool(window.plan), timeout=10000)
        return QDialog.DialogCode.Rejected  # the artist looks, then cancels

    from tik_manager5_hub.views.publish_window import PublishWindow

    monkeypatch.setattr(PublishWindow, "exec", drive)
    assert run_scene_dialog(maya_api, "publish", root, settings) == 0
    plan = seen[0].plan
    assert [c["plugin"] for c in plan["validations"]] == ["forbidden_nodes", "turtle"]
    assert [e["plugin"] for e in plan["extracts"]] == ["source", "alembic", "preview"]
    assert isinstance(seen[0].parentWidget(), SceneDialogs)
    assert _no_main_window()


def test_a_scene_that_is_no_work_version_opens_the_full_hub(qtbot, maya_api, project, settings):
    # The stand-in Maya starts on an untitled scene.
    assert run_scene_dialog(maya_api, "publish", str(project[0]), settings) is None
    assert not maya_api.is_open
    assert run_scene_dialog(maya_api, "publish", None, settings) is None


# -- Send to Review ----------------------------------------------------------------------
@pytest.fixture
def boxes(monkeypatch):
    """The text of every message box."""
    said = []
    for kind in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, kind, lambda _parent, _title, text: said.append(text))
    return said


def _texts(dialog):
    return [label.text() for label in dialog.findChildren(QLabel) if not label.isHidden()]


def _offered(dialog):
    names = [button.objectName() for button in dialog.findChildren(QPushButton)]
    return [name for name in names if name.startswith("choice_")]


def _states(api, root, *version_ids):
    api.open_project(root)
    answers = [api.call("reviews.get", version_id=v)["reviews"] for v in version_ids]
    api.close_project()
    return answers


def _scene(api, root):
    api.open_project(root)
    context = api.raw("dcc.state", handle=api.handle)["context"]
    api.close_project()
    return context


PREVIEW = {"start": "1", "end": "2", "label": "blocking"}
CHANGED = "The scene has changes that are not in v001."
NO_PREVIEW = "No preview: reviewers will see the thumbnail."


def test_dialog_review_sends_the_open_scenes_version(
    qtbot, maya_api, project, dialogs, boxes, settings
):
    root, info = str(project[0]), project[1]
    saved = _save_first_version(maya_api, root, info)
    dialogs.answers = [{"note": "Look at the landing"}]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    (shown,) = dialogs.seen
    assert shown.windowTitle() == "Send to Review"
    assert isinstance(shown.parentWidget(), SceneDialogs)
    assert any(text.endswith("menu / v001") for text in _texts(shown))
    assert NO_PREVIEW in _texts(shown) and CHANGED not in _texts(shown)
    assert _offered(shown) == ["choice_preview"]
    assert shown._thumb_path and _no_main_window() and boxes == []
    ((review,),) = _states(maya_api, root, saved["work_version_id"])
    assert review["state"] == "in_review" and review["note"] == "Look at the landing"
    # The scene is neither saved nor versioned by sending it.
    assert _scene(maya_api, root)["number"] == 1
    # Again: it says that it was sent.
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    assert len(dialogs.seen) == 1 and boxes == ["v001 is in review already."]


def test_dialog_review_offers_new_version_when_the_scene_is_dirty(
    qtbot, maya_api, fake_maya, project, dialogs, boxes, settings
):
    root, info = str(project[0]), project[1]
    first = _save_first_version(maya_api, root, info)["work_version_id"]
    (fake_maya / "edited").touch()
    dialogs.answers = [
        {"note": "Look at the landing", "_press": "new_version"},
        {"notes": "Landing"},
        {},
    ]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    ask, version, again = dialogs.seen
    assert CHANGED in _texts(ask)
    assert ask.findChild(QPushButton, "choice_new_version").text() == "New Version first"
    assert version.windowTitle() == "New Version"
    assert any(text.endswith("menu / v002") for text in _texts(again))
    assert _offered(again) == ["choice_preview"]  # nothing unsaved any more
    second = _scene(maya_api, root)["work_version_id"]
    old, (sent,) = _states(maya_api, root, first, second)
    assert old == [] and sent["note"] == "Look at the landing"  # what was typed is kept


def test_dialog_review_sends_the_saved_version_of_a_dirty_scene(
    qtbot, maya_api, fake_maya, project, dialogs, boxes, settings
):
    root, info = str(project[0]), project[1]
    first = _save_first_version(maya_api, root, info)["work_version_id"]
    (fake_maya / "edited").touch()
    # New Version cancelled: back in Send to Review, on the same version.
    dialogs.answers = [{"_press": "new_version"}, None, {}]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    assert CHANGED in _texts(dialogs.seen[2])
    assert len(_states(maya_api, root, first)[0]) == 1
    # In review already, with changes since: New Version comes first.
    dialogs.answers = [{}, {"notes": "More"}, None]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    question, version, again = dialogs.seen[3:]
    assert "v001 is in review already." in _texts(question) and CHANGED in _texts(question)
    assert question.ok_button.text() == "New Version first"
    assert version.windowTitle() == "New Version" and again.windowTitle() == "Send to Review"


def test_dialog_review_ends_when_the_dcc_does_not_say_what_is_open(
    qtbot, maya_api, fake_maya, project, dialogs, boxes, settings, monkeypatch
):
    """After New Version the old version must not be offered: what is open is not known."""
    root, info = str(project[0]), project[1]
    first = _save_first_version(maya_api, root, info)["work_version_id"]
    (fake_maya / "edited").touch()
    transport, made = maya_api._transport, []

    def busy(method, params):
        if method == "dcc.state" and made:
            raise HubError("The DCC is busy.", "DccUnreachable")
        answer = transport(method, params)
        if method == "dcc.increment_version":
            made.append(answer["work_version_id"])
        return answer

    monkeypatch.setattr(maya_api, "_transport", busy)
    dialogs.answers = [{"_press": "new_version"}, {"notes": "Landing"}, {}]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    assert [d.windowTitle() for d in dialogs.seen] == ["Send to Review", "New Version"]
    assert boxes == ["The DCC stopped answering: The DCC is busy."]
    assert _states(maya_api, root, first, *made) == [[], []] and len(made) == 1


def test_dialog_review_in_a_dcc_without_reviews_asks_to_update(
    qtbot, maya_api, project, dialogs, boxes, settings, monkeypatch
):
    root, info = str(project[0]), project[1]
    _save_first_version(maya_api, root, info)
    transport = maya_api._transport

    def older(method, params):
        if method.startswith("reviews."):
            raise HubError(f"method not found: {method}", "MethodNotFound")
        return transport(method, params)

    monkeypatch.setattr(maya_api, "_transport", older)
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    assert dialogs.seen == []
    assert boxes == ["Update Tik Manager in the DCC to send for review"]


def test_dialog_review_makes_a_preview_first(qtbot, maya_api, project, dialogs, boxes, settings):
    from tik_manager5_hub.actions import ui_state

    root, info = str(project[0]), project[1]
    first = _save_first_version(maya_api, root, info)["work_version_id"]
    ui_state(settings)["preview_send_to_review"] = True  # ticked last time in the hub
    dialogs.answers = [{"note": "Look at the landing", "_press": "preview"}, PREVIEW, {}]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    ask, preview, again = dialogs.seen
    assert ask.findChild(QPushButton, "choice_preview").text() == "Create Preview first"
    # Send to Review sends it, with what was typed there.
    assert preview.windowTitle() == "Create Preview" and not preview.value("send_review")
    assert ui_state(settings)["preview_send_to_review"] is True
    assert NO_PREVIEW not in _texts(again) and _offered(again) == []
    ((review,),) = _states(maya_api, root, first)
    assert review["note"] == "Look at the landing" and boxes == []


def test_dialog_review_ends_when_create_preview_sent_it(
    qtbot, maya_api, project, dialogs, boxes, settings
):
    root, info = str(project[0]), project[1]
    first = _save_first_version(maya_api, root, info)["work_version_id"]
    dialogs.answers = [{"_press": "preview"}, dict(PREVIEW, send_review=True)]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    assert len(dialogs.seen) == 2 and boxes == []
    ((review,),) = _states(maya_api, root, first)
    assert review["note"] == "blocking"


def test_dialog_review_with_an_older_bridge_still_sends_the_preview(
    qtbot, maya_api, project, dialogs, boxes, monkeypatch, settings
):
    root, info = str(project[0]), project[1]
    _save_first_version(maya_api, root, info)
    transport = maya_api._transport

    def older(method, params):
        answer = transport(method, params)
        if method == "dcc.create_preview":
            return {k: v for k, v in answer.items() if k not in ("version_id", "preview_id")}
        return answer

    monkeypatch.setattr(maya_api, "_transport", older)
    dialogs.answers = [{"_press": "preview"}, dict(PREVIEW, send_review=True), {}]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    assert boxes == ["Made a preview. Not sent to review: update Tik Manager in this DCC."]
    assert NO_PREVIEW not in _texts(dialogs.seen[2])


def test_dialog_review_offers_no_preview_a_dcc_cannot_make(
    qtbot, maya_api, project, dialogs, boxes, settings
):
    root, info = str(project[0]), project[1]
    _save_first_version(maya_api, root, info)
    maya_api.dcc = dict(maya_api.dcc, can_preview=False)
    dialogs.answers = [None]
    assert run_scene_dialog(maya_api, "review", root, settings) == 0
    assert _offered(dialogs.seen[0]) == [] and NO_PREVIEW in _texts(dialogs.seen[0])


def test_dialog_review_without_a_work_says_so(qtbot, maya_api, project, dialogs, boxes, settings):
    # The stand-in Maya starts on an untitled scene.
    assert run_scene_dialog(maya_api, "review", str(project[0]), settings) == 0
    assert run_scene_dialog(maya_api, "review", None, settings) == 0
    assert boxes == ["Save the scene as a work first."] * 2
    assert dialogs.seen == [] and not maya_api.is_open


def test_dialogs_come_up_owned_by_the_dcc(qtbot, maya_api, monkeypatch, settings):
    from tik_manager5_hub import scene_dialogs

    owned = []
    monkeypatch.setattr(scene_dialogs, "set_owner", lambda w, h: owned.append((w, h)) or True)
    placed = []
    monkeypatch.setattr(scene_dialogs, "place_over", lambda w, h: placed.append((w, h)) or True)
    host = SceneDialogs(maya_api, settings=settings)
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


def _extract_state(window, step):
    """The State cell of an extract's row: its text, and whether it is muted."""
    item = window.extracts.item(window._extract_row(step), 2)
    return item.text(), item.foreground().color() == QColor(theme.current()["muted"])


@pytest.mark.parametrize("optional", [True, False])
def test_an_extract_whose_condition_does_not_hold_reads_as_skipped(qtbot, optional):
    why = 'Skipped: metadata stage is "blocking".'
    skipped = dict(
        STEPS_PLAN["extracts"][2], state="skipped", message=why, optional=optional, step="abc"
    )
    plan = dict(STEPS_PLAN, extracts=[*STEPS_PLAN["extracts"][:2], skipped])
    window, api = _publish_window(qtbot, plan)
    assert _extract_state(window, "abc") == (why, True)
    assert _extract_state(window, "alembic") == ("Not run", False)
    box = _extract_box(window, "abc")
    assert not box.isEnabled() and not box.isChecked()
    window.extracts.selectRow(window._extract_row("abc"))
    assert not window.form.isEnabled()  # a value could make a condition on it hold
    window.extracts.selectRow(window._extract_row("alembic"))
    assert window.form.isEnabled()
    # The publish says why it is skipped: the artist did not switch it off.
    assert window.options()["skip"] == []
    window._show_event(
        {"step": "abc", "plugin": "alembic", "kind": "extractor", "state": "skipped"}
        | {"message": why}
    )
    assert _extract_state(window, "abc") == (why, True)
    window.show_plan(STEPS_PLAN | {"extracts": [dict(skipped, state="idle", message="")]})
    assert _extract_box(window, "abc").isChecked()  # its condition holds now
    assert _extract_state(window, "abc") == ("Not run", False)


def test_values_set_for_an_extract_that_is_now_skipped_are_not_sent(qtbot):
    window, _api = _publish_window(qtbot, STEPS_PLAN)
    window.extracts.selectRow(window._extract_row("alembic"))
    window.form.editors[("step",)][0].setText("0.5")
    source, abc, _second = STEPS_PLAN["extracts"]
    skipped = dict(abc, state="skipped", message="Skipped: setting step is 1.0.")
    window.show_plan(dict(STEPS_PLAN, extracts=[source, skipped]))
    assert window.options()["settings"] == {}


def test_a_refused_value_of_a_skipped_extract_does_not_stop_the_publish(qtbot):
    window, api = _publish_window(qtbot, STEPS_PLAN)
    window.notes.setPlainText("Final")
    window.extracts.selectRow(window._extract_row("alembic"))
    window.form.editors[("step",)][0].setText("fast")
    window.publish()
    assert "fast is not a number" in window.problem.text()
    assert "dcc.publish_start" not in [method for method, _params in api.calls]
    source, abc, second = STEPS_PLAN["extracts"]
    skipped = dict(abc, state="skipped", message='Skipped: metadata stage is "blocking".')
    api.plan = dict(STEPS_PLAN, extracts=[source, skipped, second])
    window.load()
    for shown in ("source", "alembic"):  # the refused text is remembered, or in the form
        window.extracts.selectRow(window._extract_row(shown))
        window.publish()
        assert api.calls[-1][0] == "dcc.publish_start" and api.calls[-1][1]["settings"] == {}
        assert window.problem.text() == ""
        window._timer.stop()
        window._set_busy(False)


def test_an_extract_switched_off_stays_off_after_its_condition_skipped_it(qtbot):
    window, api = _publish_window(qtbot, STEPS_PLAN)
    source, abc, second = STEPS_PLAN["extracts"]
    why = 'Skipped: metadata stage is "blocking".'
    skipped = dict(STEPS_PLAN, extracts=[source, dict(abc, state="skipped", message=why), second])

    def failed_publish(plan):
        api.plan = plan
        window._finished({"ok": False, "message": "boom"})  # reads the plan again

    _extract_box(window, "alembic").setChecked(False)
    for _again in range(2):
        failed_publish(skipped)
        assert _extract_state(window, "alembic") == (why, True)
        assert window.options()["skip"] == []  # its condition skips it, not the artist
    failed_publish(STEPS_PLAN)
    assert not _extract_box(window, "alembic").isChecked()
    assert _extract_box(window, "alembic-2").isChecked()
    assert window.options()["skip"] == ["alembic"]
    # Switched on again by the artist, it stays on the same way.
    _extract_box(window, "alembic").setChecked(True)
    failed_publish(skipped)
    failed_publish(STEPS_PLAN)
    assert _extract_box(window, "alembic").isChecked() and window.options()["skip"] == []


@pytest.mark.parametrize(
    ("message", "shown"),
    [
        ('Skipped: metadata stage is "blocking".', 'Skipped: metadata stage is "blocking".'),
        ("Skipped: USD did not run.", "Skipped: USD did not run."),
        ("Switched off for this publish.", "Skipped: Switched off for this publish."),
        ("No camera.", "Skipped: No camera."),
    ],
)
def test_a_skipped_extract_says_skipped_once(qtbot, message, shown):
    window, _api = _publish_window(qtbot, STEPS_PLAN)
    window._show_event(
        {"step": "alembic", "plugin": "alembic", "kind": "extractor"}
        | {"state": "skipped", "message": message}
    )
    assert _extract_state(window, "alembic") == (shown, True)  # muted, as if the plan had said it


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
