"""Offscreen smoke tests of the TM4-style main window. Dialogs are answered by a fake
``exec_`` and message boxes are recorded instead of shown."""

from __future__ import annotations

import os

import pytest

from tik_bridge.session import Session, open_engine
from tik_bridge.user import UserSettings


def _qt_or_skip():
    if not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"  # headless: never open a display
    from tik_bridge import qt

    if not qt.available():
        pytest.skip("no working PySide6/PySide2 here")
    app = qt.QtWidgets.QApplication.instance() or qt.QtWidgets.QApplication([])
    return qt, app


@pytest.fixture
def ui(monkeypatch, tmp_path):
    """Answers dialogs with ``ui.answers[DialogClass](dialog) -> accepted`` and records
    every ``tell``/``ask`` as ``ui.told``."""
    qt, app = _qt_or_skip()
    from tik_bridge.ui import main_window

    class Ui:
        answers: dict = {}
        told: list = []
        asked: list = []
        reply = "Yes"

    def fake_exec(obj, *args):
        answer = Ui.answers.get(type(obj))
        return answer(obj) if answer else 0

    def fake_tell(parent, title, text, critical=False, details=()):
        Ui.told.append((title, text, critical))

    def fake_ask(parent, title, text, buttons=("Yes", "No")):
        Ui.asked.append((title, text))
        return Ui.reply if Ui.reply in buttons else buttons[0]

    monkeypatch.setattr(qt, "exec_", fake_exec)
    monkeypatch.setattr(main_window, "tell", fake_tell)
    monkeypatch.setattr(main_window, "ask", fake_ask)
    Ui.answers, Ui.told, Ui.asked = {}, [], []
    Ui.app = app
    Ui.settings = UserSettings(str(tmp_path / "config"))
    return Ui


def _factory(root, handler):
    return Session(
        open_engine(root, user="arda"), handler, launcher=lambda a, e: None, hub_finder=lambda: None
    )


def _window(ui, handler, root=None):
    from tik_bridge.ui.main_window import TikMainWindow

    window = TikMainWindow(
        handler,
        project_root=root,
        settings=ui.settings,
        session_factory=_factory,
        hub_finder=lambda: None,
    )
    window.show()
    ui.app.processEvents()
    return window


def _texts(tree):
    from tik_bridge.ui.main_window import _iter_items

    return [item.text(0) for item in _iter_items(tree)]


def test_opens_without_a_project(ui, handler, project):
    window = _window(ui, handler)
    assert window.session is None
    assert window.windowTitle() == "Tik Manager 5 - Maya"
    window.on_increment_version()
    assert ui.told[-1][0] == "No project"
    window.on_open_hub()  # the hub opens on its own project picker; none is installed here
    assert ui.told[-1][1].startswith("Could not find the Tik Manager hub")

    from tik_bridge.ui import dialogs

    def pick(dialog):
        dialog.project_root = str(project["root"])
        return 1

    ui.answers[dialogs.SetProjectDialog] = pick
    window.on_set_project()
    assert window.session is not None
    assert window.project_path.text() == str(project["root"])
    assert ui.settings.last_project == str(project["root"])
    assert "SH010" in _texts(window.subproject_tree)
    window.close()


def test_not_a_project_is_refused(ui, handler, tmp_path):
    window = _window(ui, handler)
    assert window.set_project(str(tmp_path)) is False
    assert ui.told[-1][0] == "Cannot set project"
    window.close()


def test_save_increment_publish_load(ui, handler, project):
    from tik_bridge.ui import dialogs

    window = _window(ui, handler, str(project["root"]))
    window.select(project["category"].id)
    ui.app.processEvents()
    assert window._category_id() == project["category"].id

    # Increment Version on a scene that is not a work: TM4's message.
    window.on_increment_version()
    assert ui.told[-1][0] == "Scene file cannot be found."

    def new_work(dialog):
        dialog.label.setText("main")
        dialog.notes.setPlainText("first")
        return 1

    ui.answers[dialogs.NewWorkDialog] = new_work
    window.on_new_work()
    assert handler.scene.endswith("anim_Animation_main_v001.ma")
    assert _texts(window.work_tree) == ["anim_Animation_main"]

    def new_version(dialog):
        dialog.notes.setPlainText("second")
        return 1

    ui.answers[dialogs.NewVersionDialog] = new_version
    window.on_increment_version()
    assert handler.scene.endswith("_v002.ma")
    assert window.current_version().label == "v002"
    assert window.notes_view.toPlainText() == "second"

    def publish(dialog):
        dialog.notes.setPlainText("pub")
        dialog.publish()
        return 1

    ui.answers[dialogs.PublishSceneDialog] = publish
    window.on_publish_scene()
    assert window._publish_mode()
    assert window.current_version().label == "v001 (live)"

    # Load the first work version over a modified scene: asks before discarding.
    window.work_radio.setChecked(True)
    ui.app.processEvents()
    window.version_combo.setCurrentIndex(0)
    handler.modified = True
    ui.reply = "Discard and Continue"
    window.on_load()
    assert ui.asked and handler.scene.endswith("_v001.ma")
    window.close()


def test_ingest_into_selected_work(ui, handler, project, session):
    from tik_bridge.ui import dialogs

    session.new_work(project["category"].id, "main", "first")
    handler.scene = str(project["root"] / "loose.ma")
    window = _window(ui, handler, str(project["root"]))
    window.select(window.browser.works(project["category"].id)[0].id)
    ui.answers[dialogs.NewVersionDialog] = lambda dialog: 1
    window.on_ingest_version()
    assert handler.scene.endswith("anim_Animation_main_v002.ma")
    window.close()


def test_structure_from_the_columns(ui, handler, project):
    from tik_bridge.ui import dialogs

    window = _window(ui, handler, str(project["root"]))
    window.select(project["shot"].parent_id)

    def subproject(dialog):
        dialog.name.setText("SH020")
        dialog.type.setCurrentText("shot")
        return 1

    ui.answers[dialogs.SubprojectDialog] = subproject
    window.on_new_subproject()
    assert "SH020" in _texts(window.subproject_tree)

    def task(dialog):
        dialog.name.setText("layout")
        dialog.extra.setText("Layout")
        return 1

    ui.answers[dialogs.TaskDialog] = task
    window.on_new_task()
    assert "layout" in _texts(window.task_tree)
    window.close()


def test_state_is_remembered(ui, handler, project):
    window = _window(ui, handler, str(project["root"]))
    window.select(project["category"].id)
    window.close()
    assert ui.settings.recent_projects()[0] == str(project["root"])
    again = _window(ui, handler)
    assert again.project_path.text() == str(project["root"])
    assert again._category_id() == project["category"].id
    again.close()
