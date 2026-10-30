"""New Project from TM4's structure templates, Save as Template, and Import TM4 Project with
its preview and problems list."""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from tik_manager5_hub.api import HubError
from tik_manager5_hub.views.new_project import ImportTM4Dialog, NewProjectDialog

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "tm4"


def _tops(dialog):
    tree = dialog.preview
    return [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]


def _dialog(qtbot, window, folder):
    dialog = NewProjectDialog(window.api, str(folder), parent=window)
    qtbot.addWidget(dialog)
    return dialog


def test_new_project_checks_the_folder_and_previews_templates(qtbot, window, tmp_path):
    dialog = _dialog(qtbot, window, tmp_path)
    names = [t["name"] for t in dialog.templates]
    assert names[:5] == [
        "Empty Project",
        "Simple Project",
        "Asset Project",
        "Asset-Shot Project",
        "Asset-Sequence Project",
    ]
    assert not dialog.ok_button.isEnabled()
    dialog.name.setText("Spring Short")
    qtbot.waitUntil(dialog.ok_button.isEnabled)  # checked once typing pauses
    assert dialog.folder.text() == str(tmp_path / "Spring Short")

    dialog.select_template("Asset-Shot Project")
    tops = _tops(dialog)
    assert tops == ["Assets", "Shots", "main"]
    assets = dialog.preview.topLevelItem(0)
    assert [assets.child(i).text(0) for i in range(assets.childCount())] == [
        "Characters",
        "Props",
        "Environment",
        "Vehicles",
    ]

    (tmp_path / "Spring Short").mkdir()
    (tmp_path / "Spring Short" / "notes.txt").write_text("x")
    dialog.recheck()
    assert not dialog.ok_button.isEnabled() and dialog.problem.isVisibleTo(dialog)


def test_typing_a_name_checks_the_folder_once_typing_pauses(qtbot, window, tmp_path):
    """The check stats folders on the share: not on every key. OK checks what was typed
    last even before the pause."""
    dialog = _dialog(qtbot, window, tmp_path)
    checks = []
    raw = dialog.api.raw

    def counting(method, **params):
        if method == "project.check_new":
            checks.append(params["name"])
        return raw(method, **params)

    dialog.api = type("Api", (), {"raw": staticmethod(counting)})()
    for typed in ("S", "Sp", "Spr", "Spring"):
        dialog.name.setText(typed)
    assert checks == []
    qtbot.waitUntil(dialog.ok_button.isEnabled)
    assert checks == ["Spring"]

    (tmp_path / "Taken").mkdir()
    (tmp_path / "Taken" / "notes.txt").write_text("x")
    dialog.name.setText("Taken")  # OK was enabled for "Spring": create checks first
    created = []
    dialog.api = type(
        "Api",
        (),
        {"raw": staticmethod(lambda m, **p: created.append(m) or counting(m, **p))},
    )()
    dialog.create()
    assert checks[-1] == "Taken" and "project.create" not in created
    assert not dialog.ok_button.isEnabled()


def test_create_from_a_template_opens_the_project(qtbot, window, tmp_path, monkeypatch):
    def fill(dialog):
        dialog.name.setText("Spring Short")
        dialog.select_template("Asset-Shot Project")
        dialog.settings["fps"].setText("24")
        dialog.settings["end_frame"].setText("1240")
        dialog.create()
        return dialog.result()

    monkeypatch.setattr(NewProjectDialog, "exec", fill)
    window.settings.projects_root = str(tmp_path)
    window.new_project()
    window.settle()
    assert window.api.project_root == str(tmp_path / "Spring Short")
    labels = {n["label"] for n in window.nodes if n["kind"] == "subproject"}
    assert {"Assets", "Characters", "Shots"} <= labels
    root = window.tree_panel.root_node()
    values = window.api.call("metadata.get", record_id=root["id"])["values"]
    assert values["fps"] == 24 and values["end_frame"] == 1240


def test_save_as_template_offers_it_in_new_project(qtbot, window, project, dialogs, tmp_path):
    window.open_project(str(project[0]))
    window.settle()
    dialogs.answers = [{"name": "Studio Show", "description": "Our usual show"}]
    window.save_as_template()
    assert "Saved the template Studio Show" in window.status_text.text()
    dialog = _dialog(qtbot, window, tmp_path)
    dialog.select_template("Studio Show")
    assert dialog.selected_template()["name"] == "Studio Show"
    tops = _tops(dialog)
    assert "Assets" in tops and "Sequences" in tops


@pytest.fixture
def messy(tmp_path):
    target = tmp_path / "messy_show"
    shutil.copytree(FIXTURES / "messy", target)
    return target


def test_import_previews_problems_then_imports(qtbot, window, messy, monkeypatch):
    dialog = ImportTM4Dialog(window.api, str(messy), parent=window)
    qtbot.addWidget(dialog)
    assert dialog.run_preview()
    assert dialog.summary.text().startswith("“messy_show” will be imported with")
    assert dialog.tiles.count() >= 4
    preview = dialog.preview_result
    assert preview["errors"] and preview["warnings"]
    assert "LEFT OUT" in dialog.problems_title.text()
    assert dialog.ok_button.isEnabled()

    def run(d):
        assert d.background is window.background  # the preview runs off the UI thread
        d.run_preview()
        assert d.wait_preview()
        d.start_import()
        assert d.wait()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ImportTM4Dialog, "exec", run)
    monkeypatch.setattr(ImportTM4Dialog, "__init__", _with_folder(messy))
    window.import_tm4_project()
    window.settle()
    assert window.api.project_root == str(messy)
    assert any(n["kind"] == "subproject" for n in window.nodes)


def _with_folder(folder):
    original = ImportTM4Dialog.__init__

    def init(self, api, folder_=None, parent=None, **kwargs):
        original(self, api, str(folder), parent, **kwargs)

    return init


class _FlakyStatus:
    """The hub's api, but ``tm4.import_status`` refuses the first ``fails`` polls."""

    def __init__(self, api, fails: int, type_name: str = "DccUnreachable"):
        self.api, self.fails, self.type_name = api, fails, type_name

    def raw(self, method, **params):
        if method == "tm4.import_status" and self.fails:
            self.fails -= 1
            raise HubError("The DCC stopped answering (timed out).", self.type_name)
        return self.api.raw(method, **params)


def test_import_rides_out_a_failed_poll(qtbot, window, messy):
    """The import keeps running in the sidecar: one failed poll does not end the dialog."""
    dialog = ImportTM4Dialog(_FlakyStatus(window.api, 2), str(messy), parent=window)
    qtbot.addWidget(dialog)
    assert dialog.run_preview()
    dialog.start_import()
    assert dialog.wait()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert not dialog.problem.text()


@pytest.mark.parametrize(
    "fails, type_name",
    [(ImportTM4Dialog.POLL_RETRIES, "DccUnreachable"), (1, "InvalidParams")],
)
def test_import_gives_up_polling_and_can_be_tried_again(qtbot, window, messy, fails, type_name):
    """Polls failing in a row, or a job the sidecar no longer knows, end the wait; the
    folder and Preview work again."""
    dialog = ImportTM4Dialog(_FlakyStatus(window.api, fails, type_name), str(messy), parent=window)
    qtbot.addWidget(dialog)
    assert dialog.run_preview()
    dialog.start_import()
    assert not dialog.wait()
    assert not dialog._timer.isActive()
    assert "stopped answering" in dialog.problem.text()
    assert dialog.folder.isEnabled() and dialog.preview_button.isEnabled()


class _Running:
    """The hub's api, but ``tm4.import_status`` says "running" for the first ``polls``
    polls, then ``final`` ("failed") or the real status."""

    def __init__(self, api, polls: int, final: str = ""):
        self.api, self.polls, self.final = api, polls, final
        self.calls: list[str] = []

    def raw(self, method, **params):
        self.calls.append(method)
        if method == "tm4.import_status":
            if self.polls:
                self.polls -= 1
                return {"job": params["job"], "state": "running", "total": 0, "done": 0}
            if self.final:
                return {"job": params["job"], "state": self.final, "error": {"message": "Boom"}}
        return self.api.raw(method, **params)


def test_import_cannot_be_cancelled_or_changed_while_it_runs(
    qtbot, window, messy, tmp_path, monkeypatch
):
    """The import cannot be stopped: Cancel, Esc and Browse wait for it, so its project
    still opens; a second folder never starts a second import."""
    api = _Running(window.api, 3)
    dialog = ImportTM4Dialog(api, str(messy), parent=window)
    qtbot.addWidget(dialog)
    assert dialog.run_preview()
    dialog.start_import()
    assert dialog._timer.isActive()
    assert not dialog.cancel_button.isEnabled() and not dialog.browse_button.isEnabled()
    dialog.reject()
    assert dialog._timer.isActive() and dialog.result() == 0
    monkeypatch.setattr(
        "tik_manager5_hub.views.new_project.QFileDialog.getExistingDirectory",
        lambda *a, **k: str(tmp_path),
    )
    dialog._browse()
    assert dialog.folder.text() == str(messy) and not dialog.ok_button.isEnabled()
    assert api.calls.count("tm4.import") == 1 and api.calls.count("tm4.preview") == 1
    assert dialog.wait()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_a_failed_import_can_be_cancelled_and_tried_again(qtbot, window, messy):
    dialog = ImportTM4Dialog(_Running(window.api, 1, "failed"), str(messy), parent=window)
    qtbot.addWidget(dialog)
    assert dialog.run_preview()
    dialog.start_import()
    assert not dialog.wait()
    assert "Boom" in dialog.problem.text()
    assert dialog.cancel_button.isEnabled() and dialog.browse_button.isEnabled()
    assert dialog.folder.isEnabled() and dialog.preview_button.isEnabled()
    dialog.reject()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_a_closed_import_dialog_stops_polling(qtbot, window, messy):
    dialog = ImportTM4Dialog(_Running(window.api, 100), str(messy), parent=window)
    qtbot.addWidget(dialog)
    assert dialog.run_preview()
    dialog.start_import()
    assert dialog._timer.isActive()
    dialog.done(QDialog.DialogCode.Rejected)
    assert not dialog._timer.isActive()


def test_import_preview_runs_off_the_ui_thread(qtbot, window, messy, tmp_path):
    """The preview reads the whole TM4 project: with the window's workers the dialog
    stays responsive meanwhile, and an answer for a folder no longer shown is dropped."""
    gate = threading.Event()

    class Slow:
        def raw(self, method, **params):
            gate.wait(10)
            return window.api.raw(method, **params)

    dialog = ImportTM4Dialog(Slow(), str(messy), parent=window, background=window.background)
    qtbot.addWidget(dialog)
    started = time.monotonic()
    assert not dialog.run_preview()
    assert time.monotonic() - started < 2
    assert dialog.previewing and dialog.summary.text() == "Reading the TM4 project..."
    assert not dialog.ok_button.isEnabled() and not dialog.preview_button.isEnabled()
    gate.set()
    assert dialog.wait_preview()
    assert dialog.summary.text().startswith("“messy_show” will be imported with")
    assert dialog.tiles.count() >= 4
    assert dialog.ok_button.isEnabled() and dialog.preview_button.isEnabled()

    gate.clear()
    dialog.run_preview()
    dialog.folder.setText(str(tmp_path))  # changed while the old preview runs
    assert dialog.summary.text() == ""
    gate.set()
    qtbot.waitUntil(lambda: not window.background.busy(), timeout=10000)
    assert dialog.preview_result is None
    assert not dialog.ok_button.isEnabled() and dialog.preview_button.isEnabled()


def test_import_refuses_a_folder_that_is_not_tm4(qtbot, window, tmp_path):
    dialog = ImportTM4Dialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog)
    assert not dialog.run_preview()
    assert "not a Tik Manager 4 project" in dialog.problem.text()
    assert not dialog.ok_button.isEnabled()


def test_start_page_offers_new_and_import(window):
    page = window.start_page
    assert page.new_button.text() == "New Project..."
    assert page.import_button.text() == "Import TM4 Project..."
    window._fill_projects_menu()
    texts = [a.text() for a in window.projects_menu.actions()]
    assert "New Project..." in texts and "Import TM4 Project..." in texts
