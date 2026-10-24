"""New Project from a production tracker (TM5-142): the tracker project browser, against
the fake Kitsu the engine's tracker tests use."""

from __future__ import annotations

import importlib.util
import sys
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from tik_manager5_hub.views.new_project import NewProjectDialog
from tik_manager5_hub.views.tracker_browser import TrackerProjectBrowser

_FAKE = Path(__file__).resolve().parents[2] / "tests" / "trackers" / "fake_kitsu.py"


def _fake_kitsu():
    spec = importlib.util.spec_from_file_location("hub_fake_kitsu", _FAKE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def kitsu(tmp_path, monkeypatch):
    from tik_manager5.trackers import sign_in
    from tik_manager5.trackers.credentials import Credentials, env_names

    monkeypatch.setenv("TIK_TRACKERS_CONFIG", str(tmp_path / "trackers.json"))
    for name in env_names("kitsu").values():
        monkeypatch.delenv(name, raising=False)
    fake = _fake_kitsu()
    with fake.FakeKitsu() as server:
        server.project["has_avatar"] = True
        sign_in("kitsu", server.url, Credentials(fake.LOGIN, fake.PASSWORD))
        yield server


def _browser(qtbot, window, kitsu, tmp_path):
    browser = TrackerProjectBrowser(
        window.api, "kitsu", kitsu.url, background=window.background, cache_dir=tmp_path / "c"
    )
    qtbot.addWidget(browser)
    return browser


def test_the_browser_lists_searches_and_hides_closed_projects(qtbot, window, kitsu, tmp_path):
    browser = _browser(qtbot, window, kitsu, tmp_path)
    assert browser.load()
    assert browser.wait()
    shown = [browser.list.item(i) for i in range(browser.list.count())]
    visible = [i.text().splitlines()[0] for i in shown if not i.isHidden()]
    assert visible == ["Sintel Shorts"]
    assert browser.note.text() == "1 project, 1 closed hidden"
    assert "2026-09-01 to 2027-03-31" in browser.items[kitsu.project["id"]].text()
    browser.show_closed.setChecked(True)
    assert browser.note.text() == "2 projects"
    browser.search.setText("arch")
    assert browser.note.text() == "1 project"
    browser.search.clear()
    browser.as_thumbnails.setChecked(True)
    qtbot.waitUntil(lambda: not browser.items[kitsu.project["id"]].icon().isNull(), timeout=5000)
    assert list((tmp_path / "c").iterdir())  # kept for next time
    assert browser.select("Sintel Shorts")
    browser.use()
    assert browser.result() == QDialog.DialogCode.Accepted
    assert browser.chosen["project"]["name"] == "Sintel Shorts"


def test_a_bad_address_says_so(qtbot, window, kitsu, tmp_path):
    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.url.setText("")
    assert not browser.load() and "address" in browser.problem.text()


def test_listing_waits_off_the_ui_thread(qtbot, window, kitsu, tmp_path):
    """A slow or unreachable server does not freeze the hub: the list fills when it
    answers, and List Projects waits meanwhile."""
    gate = threading.Event()

    class Slow:
        def raw(self, method, **params):
            gate.wait(10)
            return window.api.raw(method, **params)

    browser = TrackerProjectBrowser(
        Slow(), "kitsu", kitsu.url, background=window.background, cache_dir=tmp_path / "c"
    )
    qtbot.addWidget(browser)
    started = time.monotonic()
    assert browser.load()
    assert time.monotonic() - started < 2
    assert browser.busy and not browser.list_button.isEnabled()
    assert browser.list.count() == 0
    gate.set()
    assert browser.wait()
    assert browser.list_button.isEnabled()
    assert browser.select("Sintel Shorts")


def test_a_list_from_another_tracker_or_address_cannot_be_used(qtbot, window, kitsu, tmp_path):
    """Use Project pairs a project with the server it was listed from, never with a
    tracker or address changed since."""
    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.load()
    assert browser.wait()
    assert browser.select("Sintel Shorts")
    browser.url.setText("https://other.example.com")
    assert browser.list.count() == 0 and not browser.use_button.isEnabled()
    browser.use()
    assert browser.chosen is None

    browser.url.setText(kitsu.url)
    browser.load()
    assert browser.wait()
    browser.tracker.setCurrentIndex(browser.tracker.findData("ftrack"))
    assert browser.list.count() == 0 and not browser.use_button.isEnabled()

    browser.tracker.setCurrentIndex(browser.tracker.findData("kitsu"))
    browser.load()
    assert browser.wait()
    assert browser.select("Sintel Shorts")
    browser.use()
    assert browser.chosen["tracker"] == "kitsu" and browser.chosen["url"] == kitsu.url
    assert browser.chosen["project"]["id"] == kitsu.project["id"]


def test_closing_the_browser_skips_pictures_not_fetched_yet(qtbot, tmp_path):
    """Pictures queued on a shared pool make no call once the browser closes, so the
    project open that follows does not wait behind them."""
    from tik_manager5_hub.workers import Background

    gate, calls = threading.Event(), []

    class Pictures:
        def raw(self, method, **params):
            calls.append(params["project_id"])
            gate.wait(10)
            return {"data": None}

    background = Background(workers=1)
    try:
        browser = TrackerProjectBrowser(
            Pictures(), "kitsu", "https://k", background=background, cache_dir=tmp_path / "c"
        )
        qtbot.addWidget(browser)
        browser.set_projects(
            [{"id": f"p{i}", "name": f"Show {i}", "thumbnail": True} for i in range(20)]
        )
        # As a finished listing does: the list now belongs to this tracker and address.
        browser._source = {"tracker": "kitsu", "label": "Kitsu", "url": "https://k"}
        browser._load_pictures()
        qtbot.waitUntil(lambda: len(calls) == 1, timeout=5000)
        browser.reject()
        gate.set()
        qtbot.waitUntil(lambda: not background.busy(), timeout=5000)
        assert calls == ["p0"]  # only the fetch already running when it closed
    finally:
        gate.set()
        background.shutdown()


def test_new_project_from_a_tracker_project(qtbot, window, kitsu, tmp_path):
    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.load()
    assert browser.wait()
    browser.select("Sintel Shorts")
    browser.use()
    dialog = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog)
    dialog.select_template("Empty Project")
    dialog.set_tracker_source(browser.chosen)
    assert dialog.name.text() == "Sintel Shorts"
    assert dialog.settings["fps"].text() == "24"
    qtbot.waitUntil(dialog.ok_button.isEnabled)
    dialog.create()
    assert dialog.created["project_root"] == str(tmp_path / "Sintel Shorts")
    assert dialog.created["sync"]["failed"] == []
    window.open_project(dialog.created["project_root"])
    window.settle()
    labels = {n["label"] for n in window.nodes}
    assert {"Assets", "Shots", "Hero"} <= labels

    panel = window.tree_panel  # the tracker owns the structure (the default, TM5-145)
    assert dialog.tracker_owns.isChecked()
    assert panel.structure_owner() == "Kitsu"
    hero = next(n for n in window.nodes if n["label"] == "Hero")
    assert hero["locked_by"] == "Kitsu"
    panel.select(hero["id"])
    assert not panel.add_task_button.isEnabled() and not panel.delete_button.isEnabled()
    assert "Managed by Kitsu" in panel.delete_button.toolTip()
    menu = {a.text(): a.isEnabled() for a in panel.build_menu(hero).actions()}
    assert menu["New category..."] is False and menu["Delete..."] is False
    assert menu["Edit..."] is True
    dialog2 = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog2)
    dialog2.set_tracker_source(browser.chosen)
    dialog2.set_tracker_source(None)
    assert dialog2.name.text() == "" and not dialog2.tracker_clear.isVisibleTo(dialog2)


def test_new_project_from_a_tracker_syncs_off_the_ui_thread(qtbot, window, kitsu, tmp_path):
    from tik_manager5_hub.api import HubError

    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.load()
    assert browser.wait()
    browser.select("Sintel Shorts")
    browser.use()
    gate = threading.Event()
    refuse = []

    class Gated:  # project.create waits for the gate, as a slow first sync would
        def __getattr__(self, name):
            return getattr(window.api, name)

        def raw(self, method, **params):
            if method == "project.create":
                gate.wait(10)
                if refuse:
                    raise HubError("The tracker did not answer.")
            return window.api.raw(method, **params)

    dialog = NewProjectDialog(Gated(), str(tmp_path), parent=window, background=window.background)
    qtbot.addWidget(dialog)
    dialog.select_template("Empty Project")
    dialog.set_tracker_source(browser.chosen)
    dialog.show()
    qtbot.waitUntil(dialog.ok_button.isEnabled)

    refuse.append(True)  # first, a create that fails
    dialog.create()  # returns at once: the UI thread is free while it syncs
    assert dialog.creating and dialog.created is None
    assert not dialog.ok_button.isEnabled() and not dialog.cancel_button.isEnabled()
    assert "syncing with" in dialog.folder.text()
    dialog.reject()  # Cancel waits for the write
    assert dialog.isVisible()
    dialog.name.setText("Sintel Renamed")  # typed while it runs: checked once it answers
    gate.set()
    assert not dialog.wait_created()
    assert "did not answer" in dialog.problem.text()
    assert dialog.ok_button.isEnabled() and dialog.cancel_button.isEnabled()
    assert dialog.folder.text().startswith(str(tmp_path / "Sintel Renamed"))
    dialog.name.setText("Sintel Shorts")
    dialog.recheck()

    gate.clear()
    refuse.clear()
    dialog.create()
    assert dialog.creating
    gate.set()
    assert dialog.wait_created()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.created["project_root"] == str(tmp_path / "Sintel Shorts")
    assert dialog.created["sync"]["failed"] == []


def test_a_template_picked_after_the_tracker_project_keeps_its_settings(
    qtbot, window, kitsu, tmp_path
):
    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.load()
    assert browser.wait()
    browser.select("Sintel Shorts")
    browser.use()
    dialog = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog)
    dialog.set_tracker_source(browser.chosen)
    others = [t["name"] for t in dialog.templates if t["name"] != "Empty Project"]
    dialog.select_template(others[0])
    dialog.select_template("Empty Project")  # sets no fps: the tracker project's stays
    assert dialog.settings["fps"].text() == "24"
    assert dialog.enabled["fps"].isChecked()


def _linked_project(qtbot, window, kitsu, tmp_path):
    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.load()
    assert browser.wait()
    browser.select("Sintel Shorts")
    browser.use()
    dialog = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog)
    dialog.select_template("Empty Project")
    dialog.set_tracker_source(browser.chosen)
    dialog.create()
    return dialog.created["project_root"]


def test_the_hub_syncs_a_linked_project_and_reviews_findings(qtbot, window, kitsu, tmp_path):
    from tik_manager5_hub.views.tracker_sync import TrackerFindingsDialog

    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.load()
    assert browser.wait()
    browser.select("Sintel Shorts")
    browser.use()
    dialog = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog)
    dialog.select_template("Empty Project")
    dialog.set_tracker_source(browser.chosen)
    dialog.create()

    kitsu.cancel(kitsu.find("Sword")["id"])
    window.open_project(dialog.created["project_root"])
    qtbot.waitUntil(lambda: window.tracker_status is not None, timeout=10000)
    window.settle()
    assert window.tracker_status["state"] == "up_to_date"  # cancelling changes nothing here
    assert window.chips["tracker"].text() == "Kitsu: up to date, 1 to review"
    assert window._tracker_timer.isActive()

    review = window.review_tracker()
    assert isinstance(review, TrackerFindingsDialog)
    assert review.select("Assets/Prop/Sword")
    assert review.hide_button.isEnabled() and not review.restore_button.isEnabled()
    assert review.resolve("hide")
    window.reload()
    assert "Sword" not in {n["label"] for n in window.nodes}
    assert window.chips["tracker"].text() == "Kitsu: up to date"

    kitsu.cancel(kitsu.find("Sword")["id"], canceled=False)
    assert review.sync_now()
    assert review.wait()
    assert review.select("Assets/Prop/Sword")
    assert review.restore_button.isEnabled()
    assert review.resolve("restore")
    window.reload()
    assert "Sword" in {n["label"] for n in window.nodes}
    review.close()

    kitsu.fail_with(503)
    window.auto_sync_tracker()
    qtbot.waitUntil(lambda: window.tracker_status["state"] == "offline", timeout=10000)
    assert window.chips["tracker"].text().startswith("Kitsu offline since ")
    assert window._tracker_timer.interval() == 2 * 60 * 1000
    window.close_project()
    assert not window.chips["tracker"].isVisible()


def test_the_publish_window_offers_the_tracker_status(qtbot, window):
    from tik_manager5_hub.views.publish_window import PublishWindow

    publish = PublishWindow(window.api, window.background)
    qtbot.addWidget(publish)
    plan = {
        "ok": True,
        "work_name": "SH0010_Animation_main",
        "category": "Animation",
        "work_version": 3,
        "expected_number": 2,
        "validations": [],
        "extracts": [],
        "trackers": [
            {
                "tracker": "kitsu",
                "label": "Kitsu",
                "task_id": "t1",
                "task": "Animation",
                "status": "Work In Progress",
                "statuses": ["Todo", "Work In Progress", "Waiting For Approval"],
                "default": "Waiting For Approval",
            }
        ],
    }
    publish.show_plan(plan)
    combo = publish.tracker_rows["kitsu"]
    assert combo.currentText() == "Waiting For Approval"
    assert publish.options()["tracker"] == {"kitsu": "Waiting For Approval"}
    combo.setCurrentIndex(combo.findData(""))
    publish.show_plan(plan)  # read again after a failed publish: the choice stays
    assert publish.options()["tracker"] == {"kitsu": ""}
    publish.show_plan(dict(plan, trackers=[]))
    assert "tracker" not in publish.options()


def test_a_sync_now_answer_after_closing_the_findings_is_dropped(qtbot, window, kitsu, tmp_path):
    """Sync Now runs off the UI thread: closing the findings drops its late answer, so the
    hub's tracker status is not overwritten with it."""
    window.open_project(_linked_project(qtbot, window, kitsu, tmp_path))
    qtbot.waitUntil(lambda: window.tracker_status is not None, timeout=10000)
    window.settle()
    before = window.tracker_status
    gate, call = threading.Event(), window.api.call

    def slow(method, **params):
        if method == "tracker.auto_sync" and params.get("force"):
            gate.wait(10)
        return call(method, **params)

    window.api.call = slow
    review = window.review_tracker()
    assert review.sync_now() and review.busy
    review.reject()
    gate.set()
    assert window.settle()
    assert window.tracker_status is before


def test_hide_and_restore_wait_for_sync_now(qtbot, window, kitsu, tmp_path):
    """A finding hidden while Sync Now runs would come back with its older answer: Hide
    and Restore wait for it."""
    window.open_project(_linked_project(qtbot, window, kitsu, tmp_path))
    kitsu.cancel(kitsu.find("Sword")["id"])
    window.auto_sync_tracker()
    qtbot.waitUntil(lambda: window.tracker_status is not None, timeout=10000)
    window.settle()
    gate, call = threading.Event(), window.api.call

    def slow(method, **params):
        if method == "tracker.auto_sync" and params.get("force"):
            gate.wait(10)
        return call(method, **params)

    window.api.call = slow
    review = window.review_tracker()
    assert review.select("Assets/Prop/Sword")
    assert review.hide_button.isEnabled()
    assert review.sync_now() and review.busy
    assert not review.hide_button.isEnabled() and not review.restore_button.isEnabled()
    assert review.resolve("hide") is False
    gate.set()
    assert review.wait()
    assert review.select("Assets/Prop/Sword")
    assert review.hide_button.isEnabled()
    assert review.resolve("hide")
    review.close()
