"""Settings > Localization (TM5-132): the switch, the Local Cache Folder and the policy."""

from __future__ import annotations

import pytest

from tik_manager5.engine.settings import UserSettings
from tik_manager5_hub.views.settings_dialog import SettingsDialog


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window


def _dialog(qtbot, window, page="user/localization"):
    dialog = SettingsDialog(window.api, window.settings, parent=window, page=page)
    qtbot.addWidget(dialog)
    return dialog


def test_sub_options_wait_for_the_switch(qtbot, window, tmp_path):
    dialog = _dialog(qtbot, window)
    page = dialog.pages["user/localization"]
    assert dialog.current_page() == "user/localization"
    assert page.folder.placeholderText()  # the default folder is filled in
    assert page.free.text().endswith("GB free")
    assert not page.works.isEnabled() and not page.limit.isEnabled()
    page.switch.setChecked(True)
    assert page.works.isEnabled() and page.pull.isEnabled()
    assert not page.publishes.isEnabled()  # no project policy lets publishes stay local
    assert dialog.pending == {("user", "local_cache", "enabled"): True}
    assert dialog.apply()
    assert UserSettings.load().get("local_cache", "enabled") is True


def test_a_bad_folder_says_why(qtbot, window, tmp_path):
    dialog = _dialog(qtbot, window)
    page = dialog.pages["user/localization"]
    page.switch.setChecked(True)
    bad = tmp_path / "Dropbox" / "cache"
    page.folder.setText(str(bad))
    page._folder_changed()
    assert "Dropbox" in page.problem.text() and not page.problem.isHidden()
    assert not dialog.apply()  # the engine refuses it too
    assert "Dropbox" in dialog.problem.text()


def test_required_policy_locks_the_switch(qtbot, opened):
    opened.api.call(
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "required"},
            {
                "scope": "project",
                "section": "localization",
                "key": "cache_publishes",
                "value": True,
            },
        ],
    )
    dialog = _dialog(qtbot, opened)
    page = dialog.pages["user/localization"]
    assert page.switch.isChecked() and not page.switch.isEnabled()
    assert page.locked.text() == "Set by the studio"
    assert page.works.isEnabled() and page.publishes.isEnabled()
    assert "required" in page.reason.text()
    assert "project/localization" in dialog.pages


def test_per_project_choice(qtbot, opened):
    opened.api.call(
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "optional"}
        ],
    )
    dialog = _dialog(qtbot, opened)
    page = dialog.pages["user/localization"]
    assert page.switch.isEnabled() and not page.project_choice.isHidden()
    page.project_choice.setCurrentIndex(page.project_choice.findData(True))
    assert page.works.isEnabled()
    assert dialog.apply()
    projects = UserSettings.load().get("local_cache", "projects")
    assert projects == {page.project_id: True}
    status = opened.api.call("local.status")
    assert status["effective"]["enabled"] is True
    assert status["effective"]["source"] == "project"


def test_status_is_read_on_first_show_only(qtbot, opened, monkeypatch):
    calls = []
    raw = opened.api.raw

    def counting(method, **params):
        calls.append(method)
        return raw(method, **params)

    monkeypatch.setattr(opened.api, "raw", counting)
    dialog = _dialog(qtbot, opened, page="user/general")
    page = dialog.pages["user/localization"]
    assert "local.status" not in calls  # the page waits until it is shown
    assert page.fill_later is not None and not dialog.pending
    dialog.select_page("user/localization")
    assert calls.count("local.status") == 1
    assert page.folder.placeholderText() and page.free.text().endswith("GB free")
    dialog.select_page("user/general")
    dialog.stage("user", "local_cache", "cache_limit_gb", 5)
    assert dialog.apply()  # rebuilds every page; Localization is not shown again
    assert calls.count("local.status") == 1
    dialog.search_settings("cache limit")  # a search fills the rebuilt page
    assert calls.count("local.status") == 2
