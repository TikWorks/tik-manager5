"""Tracker sign-in in the hub (TM5-146): the session, never the password; Sign out; Flow's
Sign in with browser; Open in Kitsu from the tree, the works and the publish versions."""

from __future__ import annotations

import pytest
from tests.trackers.fake_kitsu import LOGIN, PASSWORD, FakeKitsu
from tests.trackers.fake_trackers import FakeFlow

from tik_manager5_hub import actions
from tik_manager5_hub.views import trackers as tracker_views
from tik_manager5_hub.views.settings_dialog import SettingsDialog


@pytest.fixture(autouse=True)
def tracker_config(tmp_path, monkeypatch):
    from tik_manager5.trackers.credentials import env_names
    from tik_manager5.trackers.sessions import SESSIONS

    path = tmp_path / "config" / "trackers.json"
    monkeypatch.setenv("TIK_TRACKERS_CONFIG", str(path))
    for tracker in ("kitsu", "ftrack", "flow"):
        for name in env_names(tracker).values():
            monkeypatch.delenv(name, raising=False)
    SESSIONS.clear()
    return path


class Browser:
    """QDesktopServices: records what would open in the browser."""

    opened: list[str] = []

    @classmethod
    def openUrl(cls, url):  # noqa: N802 - Qt's name
        cls.opened.append(url.toString())
        return True


@pytest.fixture
def browser(monkeypatch):
    Browser.opened = []
    monkeypatch.setattr(tracker_views, "QDesktopServices", Browser)
    monkeypatch.setattr(actions, "QDesktopServices", Browser)
    return Browser.opened


@pytest.fixture
def opened(window, tmp_path):
    root = window.api.raw("project.create", parent_folder=str(tmp_path), name="Sintel")[
        "project_root"
    ]
    window.open_project(root)
    window.settle()
    return root


def _page(window, qtbot):
    dialog = SettingsDialog(
        window.api, window.settings, parent=window, page="project/tracker", background=None
    )
    qtbot.addWidget(dialog)
    return dialog, dialog.tracker_page


def _server(page, tracker, url):
    page.buttons[tracker].setChecked(True)
    page.server.setText(url)
    page._server_edited(url)


def test_connect_keeps_the_session_and_sign_out_forgets_it(window, qtbot, opened, tracker_config):
    with FakeKitsu() as kitsu:
        _dialog, page = _page(window, qtbot)
        _server(page, "kitsu", kitsu.url)
        assert not page.sign_out_button.isVisibleTo(page)
        assert not page.web_button.isVisibleTo(page)  # Flow only
        assert "never your password" in page.login_hint.text()
        page.login_field.setText(LOGIN)
        page.secret_field.setText(PASSWORD)
        page.connect_tracker()
        assert page.wait()
        assert page.login_text.text().startswith("Connected as Arda Kutlu")
        assert PASSWORD not in tracker_config.read_text()
        assert page.sign_out_button.isVisibleTo(page)
        assert "readable by you only" in page.login_hint.text()

        page.sign_out()
        assert page.login_text.text().startswith("Signed out of Kitsu on this computer.")
        assert page.fields_box.isVisibleTo(page)
        assert not page.sign_out_button.isVisibleTo(page)
        assert not page.project.isEnabled()
        found = window.api.raw("tracker.credentials", tracker="kitsu", url=kitsu.url)
        assert found["found"] is False


def test_flow_sign_in_with_browser(window, qtbot, opened, browser):
    with FakeFlow() as flow:
        _dialog, page = _page(window, qtbot)
        _server(page, "flow", flow.url)
        assert page.web_button.isVisibleTo(page)
        page.web_sign_in()
        (url,) = browser
        assert "/app_session_request/" in url
        assert page.web_timer.isActive() and not page.web_button.isEnabled()
        assert page.login_text.text().startswith("Approve Tik Manager in the browser")
        page.poll_web()  # not approved yet: still waiting
        assert page.web_request is not None
        flow.approve(url.rsplit("/", 1)[-1])
        page.poll_web()
        assert page.wait()
        assert not page.web_timer.isActive() and page.web_button.isEnabled()
        assert page.login_text.text().startswith("Connected as")
        page.select_project("Sintel Shorts")
        found = window.api.raw("tracker.credentials", tracker="flow", url=flow.url)
        assert found["kind"] == "session"

        # A refused sign-in says so and stops waiting.
        page.web_sign_in()
        flow.deny(browser[-1].rsplit("/", 1)[-1])
        page.poll_web()
        assert "refused or has expired" in page.login_text.text()
        assert page.web_request is None and not page.web_timer.isActive()


def test_open_in_kitsu_from_the_tree_works_and_publish_versions(window, qtbot, opened, browser):
    with FakeKitsu() as kitsu:
        dialog, page = _page(window, qtbot)
        _server(page, "kitsu", kitsu.url)
        page.login_field.setText(LOGIN)
        page.secret_field.setText(PASSWORD)
        page.connect_tracker()
        assert page.wait()
        page.select_project("Sintel Shorts")
        assert dialog.apply()
        dialog.close()
        window.reload()
        window.settle()

        root = window.tree_panel.root_node()
        menu = window.tree_panel.build_menu(root)
        (action,) = [a for a in menu.actions() if a.text() == "Open in Kitsu"]
        action.trigger()
        assert browser == [f"{kitsu.url}/productions/{kitsu.project['id']}"]
        assert window.open_in_tracker(root["id"], "kitsu") == browser[-1]

        version_menu = actions.QMenu()
        window.add_tracker_menu(version_menu, root["id"], "the Category ")
        assert [a.text() for a in version_menu.actions() if a.text()] == [
            "Open the Category in Kitsu"
        ]
