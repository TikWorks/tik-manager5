"""Local work in a DCC that must be woken (ZBrush, TM5-182): the hub's own engine moves the
files, and no timer asks the DCC."""

from __future__ import annotations

import threading

import pytest

from tik_manager5_hub import api as hub_api
from tik_manager5_hub.api import HubError
from tik_manager5_hub.views.local_files_dialog import LocalFilesDialog


class Attached:
    """The window working through a stand-in ZBrush: every request it gets is noted, and
    every engine the hub makes for itself."""

    def __init__(self, window, info, monkeypatch):
        self.window, self.info = window, info
        self.calls: list[str] = []
        self.engines: list = []
        real, make = window.api._transport, hub_api.local_api

        def transport(method, params):
            self.calls.append(method)
            return real(method, params)

        def local_api(*args, **kwargs):
            assert threading.current_thread() is not threading.main_thread()
            self.engines.append(make(*args, **kwargs))
            return self.engines[-1]

        monkeypatch.setattr(window.api, "_transport", transport)
        monkeypatch.setattr(hub_api, "local_api", local_api)
        window.api.wakes_dcc = True

    def local_calls(self) -> list[str]:
        return [c for c in self.calls if c.startswith("local.")]

    def where(self, record_id: str) -> str:
        return self.window.api.call("local.locate", record_id=record_id)["where"]

    def tick_until(self, qtbot, done, timeout=20000):
        """Fire the hub's polls until ``done()``."""

        def step():
            self.window._jobs_timer.timeout.emit()
            self.window.settle()
            assert done()

        qtbot.waitUntil(step, timeout=timeout)


@pytest.fixture
def zbrush(window, project, monkeypatch):
    root, info = project
    window.open_project(str(root))
    window.settle()
    return Attached(window, info, monkeypatch)


def _save_unsent(zbrush, tmp_path) -> str:
    """Localization on, with one version saved on this machine only."""
    window, info = zbrush.window, zbrush.info
    window.api.call(
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": key, "value": value}
            for key, value in (("policy", "required"), ("send_when_idle_minutes", 10))
        ],
    )
    source = tmp_path / "statue.ztl"
    source.write_text("mine")
    made = window.api.call(
        "works.create_from_file",
        category_id=info["anim_category_id"],
        name="statue",
        file_path=str(source),
    )["work_version"]
    window.reload()
    window.settle()
    assert window._local_enabled() and window.local_overview["mine_here"] == [made["id"]]
    zbrush.calls.clear()
    return made["id"]


@pytest.fixture
def unsent(zbrush, tmp_path):
    return _save_unsent(zbrush, tmp_path)


def test_the_queue_is_worked_without_asking_the_dcc(qtbot, zbrush, unsent, monkeypatch):
    from tik_manager5.localization import queue

    window = zbrush.window
    copying, go_on = threading.Event(), threading.Event()
    run_one = queue._run_one

    def slow(engine, job, progress):
        progress(1)
        copying.set()
        assert go_on.wait(20)
        return run_one(engine, job, progress)

    monkeypatch.setattr(queue, "_run_one", slow)
    window._queue_timer.timeout.emit()  # not idle yet: nothing is queued
    window.settle()
    window._last_input -= 11 * 60
    window._queue_timer.timeout.emit()
    qtbot.waitUntil(copying.is_set, timeout=20000)
    window.settle()
    zbrush.tick_until(qtbot, lambda: "%" in window.local_bar_text.text())
    assert window.local_bar_text.text().startswith("Sending to the studio: ")
    assert window.local_bar_text.text().endswith("(1 to go)")
    assert zbrush.calls == [] and len(zbrush.engines) == 1
    go_on.set()
    zbrush.tick_until(qtbot, lambda: not window.local_jobs.get("running"))
    # Sent: the DCC's engine reads the record and the window shows it, once.
    assert window.status_text.text() == "Sending finished."
    window.settle()
    assert zbrush.calls.count("project.refresh") == 1
    assert zbrush.calls.index("project.refresh") < zbrush.calls.index("project.tree")
    assert set(zbrush.local_calls()) <= {"local.overview", "local.locate"}
    assert window.local_overview["mine_here"] == [] and not window.local_bar.isVisible()
    assert zbrush.where(unsent) == "origin"
    # Nothing left to do: the timers stay silent.
    zbrush.calls.clear()
    window._queue_timer.timeout.emit()
    window.load_local_jobs()
    window.settle()
    window.settle()
    assert zbrush.calls == []


def test_send_all_and_send_run_in_the_hub(qtbot, zbrush, unsent):
    window = zbrush.window
    window.send_all_button.click()
    zbrush.tick_until(qtbot, lambda: not window.local_overview["mine_here"])
    assert set(zbrush.local_calls()) <= {"local.overview", "local.locate"}
    window.send_versions([unsent])  # again: safe, and straight from the hub
    window.settle()
    assert "local.send" not in zbrush.calls
    window.make_available([zbrush.info["layout_work_id"]])
    window.settle()
    assert "copied to this machine" in window.status_text.text()
    assert "local.pull" not in zbrush.calls


def test_a_send_that_fails_again_does_not_wake_the_dcc(zbrush, unsent):
    window = zbrush.window
    failed = {"job": 1, "ok": False, "state": "queued", "message": "could not reach the studio"}
    window.show_local_jobs({"running": True})
    window.show_local_jobs({"running": False, "results": [failed]})
    window.settle()
    assert zbrush.calls == []
    # One sent before the first look at it is still shown.
    window.show_local_jobs({"running": False, "results": [failed, {"job": 1, "ok": True}]})
    window.settle()
    assert zbrush.calls.count("project.refresh") == 1


def test_local_files_hashes_in_the_hub(qtbot, zbrush, unsent):
    window = zbrush.window
    window.show_local_files()
    window.settle()
    dialog = window.findChild(LocalFilesDialog)
    assert dialog.files.topLevelItemCount() == 1
    dialog.verify()
    window.settle()
    assert dialog.status.text() == "Every local copy is intact."
    assert zbrush.calls == []
    dialog.accept()
    window.settle()
    assert "project.refresh" in zbrush.calls


def test_closing_or_switching_closes_the_hubs_own_project(zbrush, unsent):
    window = zbrush.window
    root = window.api.project_root

    def work():
        window._queue_timer.timeout.emit()
        window.settle()

    work()
    first = zbrush.engines[0]
    assert first.is_open
    window.open_project(root)  # another project, or this one again
    window.settle()
    assert not first.is_open
    work()
    second = zbrush.engines[1]
    assert second.is_open
    window.close_project()
    assert not second.is_open
    window.settle()
    zbrush.calls.clear()
    work()
    assert zbrush.calls == [] and len(zbrush.engines) == 2


def test_beside_a_dcc_in_its_own_process(
    qtbot, settings, fake_maya, project, tmp_path, monkeypatch
):
    """The same project open in the DCC's process and in the hub's: the hub sends, and the
    window, which reads through the DCC, shows it."""
    from tik_manager5.engine import Principal
    from tik_manager5_hub.main_window import MainWindow

    api = hub_api.connect_dcc(str(fake_maya))
    window = MainWindow(api, settings, live_updates=False)
    qtbot.addWidget(window)
    window.show()
    assert window.open_project(str(project[0]))
    window.settle()
    who = Principal(**api.project["principal"])  # the stand-in says who it works as
    make = hub_api.local_api
    monkeypatch.setattr(hub_api, "local_api", lambda: make(principal=who))
    zbrush = Attached(window, project[1], monkeypatch)
    try:
        made = _save_unsent(zbrush, tmp_path)
        window.send_all_button.click()
        zbrush.tick_until(qtbot, lambda: window.local_overview.get("mine_here") == [])
        assert set(zbrush.local_calls()) <= {"local.overview", "local.locate"}
        assert zbrush.where(made) == "origin"
        states = api.call("local.storage_state", record_ids=[made])["states"]
        assert states[made]["where"] == "origin"
    finally:
        window.background.shutdown()
        api.close_project()


def test_no_second_engine_with_localization_off(zbrush):
    window = zbrush.window
    assert not window._local_enabled()
    zbrush.calls.clear()
    window._queue_timer.timeout.emit()
    window.reload_after_transfer()
    window.settle()
    assert zbrush.engines == [] and "local.run_queue" not in zbrush.calls


def test_a_project_the_hub_cannot_open_is_left_alone(zbrush, unsent, monkeypatch):
    window = zbrush.window

    def refuse(*_args, **_kwargs):
        raise HubError("The share is gone.", "ProjectRootNotFound")

    monkeypatch.setattr(hub_api, "local_api", refuse)
    window.set_status("")
    window._last_input -= 11 * 60
    window._queue_timer.timeout.emit()
    window.settle()
    assert zbrush.calls == [] and window.status_text.text() == ""
    window.send_all_button.click()  # asked for: it says why
    window.settle()
    assert zbrush.calls == [] and "The share is gone." in window.status_text.text()


def test_the_hub_never_sends_as_someone_else(zbrush):
    own = hub_api._OwnEngine({**zbrush.window.api.project, "actor": "john.smith@other"})
    with pytest.raises(HubError, match="john.smith@other"):
        zbrush.window.background.wait(lambda: own.call("local.jobs"))
    assert not zbrush.engines[0].is_open


def test_closed_while_it_opens(zbrush, monkeypatch):
    """The project closes while the hub's own engine still opens it: it closes at once."""
    make = hub_api.local_api
    opening, go_on, answers = threading.Event(), threading.Event(), []

    def slow(*args, **kwargs):
        opening.set()
        assert go_on.wait(20)
        return make(*args, **kwargs)

    monkeypatch.setattr(hub_api, "local_api", slow)
    own = hub_api._OwnEngine(zbrush.window.api.project)

    def call():
        try:
            answers.append(own.call("local.jobs"))
        except HubError as exc:
            answers.append(exc.type)

    thread = threading.Thread(target=call)
    thread.start()
    assert opening.wait(20)
    own.close()  # does not wait
    go_on.set()
    thread.join(20)
    assert answers == ["NoProject"] and not zbrush.engines[0].is_open


def test_other_apis_do_their_own_local_work(window, project):
    window.open_project(str(project[0]))
    window.settle()
    assert window.api.local is window.api


def test_the_update_check_after_start_does_not_ask_the_dcc(zbrush):
    """It comes 1.5 s after the window: on a slow machine, in the middle of other work."""
    zbrush.calls.clear()
    zbrush.window._check_updates_later()
    zbrush.window.settle()
    assert zbrush.calls == []
