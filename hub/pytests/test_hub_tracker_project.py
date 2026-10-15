"""New Project from a production tracker (TM5-142): the tracker project browser, against
the fake Kitsu the engine's tracker tests use."""

from __future__ import annotations

import importlib.util
import sys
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
    from tik_manager5.trackers.credentials import env_names, save_credentials

    monkeypatch.setenv("TIK_TRACKERS_CONFIG", str(tmp_path / "trackers.json"))
    for name in env_names("kitsu").values():
        monkeypatch.delenv(name, raising=False)
    fake = _fake_kitsu()
    with fake.FakeKitsu() as server:
        server.project["has_avatar"] = True
        save_credentials("kitsu", server.url, login=fake.LOGIN, password=fake.PASSWORD)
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


def test_new_project_from_a_tracker_project(qtbot, window, kitsu, tmp_path):
    browser = _browser(qtbot, window, kitsu, tmp_path)
    browser.load()
    browser.select("Sintel Shorts")
    browser.use()
    dialog = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog)
    dialog.select_template("Empty Project")
    dialog.set_tracker_source(browser.chosen)
    assert dialog.name.text() == "Sintel Shorts"
    assert dialog.settings["fps"].text() == "24"
    assert dialog.ok_button.isEnabled()
    dialog.create()
    assert dialog.created["project_root"] == str(tmp_path / "Sintel Shorts")
    assert dialog.created["sync"]["failed"] == []
    window.open_project(dialog.created["project_root"])
    window.settle()
    labels = {n["label"] for n in window.nodes}
    assert {"Assets", "Shots", "Hero"} <= labels
    dialog2 = NewProjectDialog(window.api, str(tmp_path), parent=window)
    qtbot.addWidget(dialog2)
    dialog2.set_tracker_source(browser.chosen)
    dialog2.set_tracker_source(None)
    assert dialog2.name.text() == "" and not dialog2.tracker_clear.isVisibleTo(dialog2)
