"""Settings > Project > Production Tracker and Sync with <tracker>, against the local fake
Kitsu, ftrack and Flow servers (nothing reaches a real tracker)."""

from __future__ import annotations

import pytest
from tests.trackers.fake_kitsu import LOGIN, PASSWORD, FakeKitsu
from tests.trackers.fake_trackers import (
    FLOW_SCRIPT,
    FLOW_SCRIPT_KEY,
    FTRACK_KEY,
    FakeFlow,
    FakeFtrack,
)

from tik_manager5_hub.views.settings_dialog import SettingsDialog
from tik_manager5_hub.views.trackers import SyncDialog, pulled_text, tracker_tooltip


@pytest.fixture(autouse=True)
def tracker_config(tmp_path, monkeypatch):
    """A private trackers.json, and no tracker login from the real environment."""
    from tik_manager5.trackers.credentials import env_names

    monkeypatch.setenv("TIK_TRACKERS_CONFIG", str(tmp_path / "config" / "trackers.json"))
    for tracker in ("kitsu", "ftrack", "flow"):
        for name in env_names(tracker).values():
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def kitsu():
    with FakeKitsu() as server:
        yield server


@pytest.fixture
def opened(window, tmp_path):
    """An empty project, as when a show starts from its tracker."""
    root = window.api.raw("project.create", parent_folder=str(tmp_path), name="Sintel")[
        "project_root"
    ]
    window.open_project(root)
    window.settle()
    return root


def _settings(window, qtbot) -> SettingsDialog:
    dialog = SettingsDialog(
        window.api, window.settings, parent=window, page="project/tracker", background=None
    )
    qtbot.addWidget(dialog)
    return dialog


def _connect(page, tracker: str, url: str, login: str, secret: str) -> None:
    page.buttons[tracker].setChecked(True)
    page.server.setText(url)
    page._server_edited(url)
    page.login_field.setText(login)
    page.secret_field.setText(secret)
    page.connect_tracker()
    assert page.wait()


class _Held:
    """A background that runs a job only when told to."""

    def __init__(self):
        self.jobs = []

    def run(self, fn, done, failed):
        self.jobs.append((fn, done, failed))

    def finish(self):
        fn, done, _failed = self.jobs.pop(0)
        done(fn())


def _link_kitsu(window, qtbot, kitsu):
    dialog = _settings(window, qtbot)
    page = dialog.tracker_page
    _connect(page, "kitsu", kitsu.url, LOGIN, PASSWORD)
    page.select_project("Sintel Shorts")
    assert dialog.apply()
    dialog.close()
    window.reload()
    window.settle()


def test_link_a_project_to_kitsu(window, qtbot, opened, kitsu):
    dialog = _settings(window, qtbot)
    assert dialog.current_page() == "project/tracker"
    page = dialog.tracker_page
    assert "Not linked" in page.state_text.text()
    assert page.fields_box.isVisibleTo(page)

    _connect(page, "kitsu", kitsu.url, LOGIN, PASSWORD)
    assert page.login_text.text().startswith("Connected as")
    assert "trackers.json" in page.login_text.text()
    assert not page.fields_box.isVisibleTo(page)
    page.select_project("Sintel Shorts")
    assert "Will link to Kitsu project “Sintel Shorts” on Apply" in page.state_text.text()
    assert dialog.apply_button.isEnabled()

    assert dialog.apply()
    page = dialog.tracker_page
    assert page.links["kitsu"]["project_name"] == "Sintel Shorts"
    assert page.state_text.text().startswith("Linked to Kitsu project “Sintel Shorts”")
    assert page.sync_button.isVisible() or page.sync_button.isVisibleTo(page)
    assert not dialog.apply_button.isEnabled()
    window.reload()
    window.settle()
    assert window.sync_button.text() == "Sync with Kitsu"
    window._fill_projects_menu()
    texts = [a.text() for a in window.projects_menu.actions()]
    assert "Production Tracker..." in texts and "Sync with Kitsu..." in texts


def test_a_refused_login_says_so(window, qtbot, opened, kitsu):
    page = _settings(window, qtbot).tracker_page
    _connect(page, "kitsu", kitsu.url, LOGIN, "wrong")
    assert "refused" in page.login_text.text().lower()
    assert page.fields_box.isVisibleTo(page)
    assert not page.project.isEnabled()


def test_a_saved_login_is_used_without_typing(window, qtbot, opened, kitsu):
    from tik_manager5.trackers import sign_in
    from tik_manager5.trackers.credentials import Credentials

    sign_in("kitsu", kitsu.url, Credentials(LOGIN, PASSWORD))
    page = _settings(window, qtbot).tracker_page
    page.server.setText(kitsu.url)
    page._server_edited(kitsu.url)
    assert f"login for {LOGIN}" in page.login_text.text()
    assert not page.fields_box.isVisibleTo(page)
    page.connect_tracker()
    assert page.wait()
    assert page.login_text.text().startswith("Connected as")


def test_an_address_changed_while_connecting_drops_the_old_servers_projects(
    window, qtbot, opened, kitsu
):
    """The old server's answer must not list its projects (and so link one of them) under
    the address typed since."""
    page = _settings(window, qtbot).tracker_page
    page.background = held = _Held()
    page.server.setText(kitsu.url)
    page._server_edited(kitsu.url)
    page.login_field.setText(LOGIN)
    page.secret_field.setText(PASSWORD)
    page.connect_tracker()
    assert page.busy and not page.server.isEnabled()
    page.server.setText("https://other.example.com")  # a script, or a restore
    page._server_edited("https://other.example.com")
    held.finish()
    assert not page.busy and page.server.isEnabled()
    assert "kitsu" not in page.found and "kitsu" not in page.connected
    assert not page.project.isEnabled()
    assert page.wanted() is None
    assert not page.login_text.text().startswith("Connected as")
    page.server.setText(kitsu.url)
    page._server_edited(kitsu.url)
    page.connect_tracker()
    held.finish()
    assert page.login_text.text().startswith("Connected as")
    page.select_project("Sintel Shorts")
    assert page.wanted()["url"] == kitsu.url


def test_sync_previews_then_applies(window, qtbot, opened, kitsu):
    _link_kitsu(window, qtbot, kitsu)
    dialog = SyncDialog(window.api, "kitsu", "Kitsu", window.background, parent=window)
    qtbot.addWidget(dialog)
    dialog.start()
    assert dialog.wait()
    assert "Nothing is written until you Apply" in dialog.summary.text()
    assert dialog.pulled.text().startswith("Read from Kitsu:")
    tree = dialog.changes
    paths = [tree.topLevelItem(i).text(1) for i in range(tree.topLevelItemCount())]
    assert "Assets/Character/Hero/Modeling" in paths
    assert dialog.apply_button.text().startswith("Apply ")
    # Nothing was written by the preview.
    window.reload()
    assert not [n for n in window.nodes if n["kind"] == "subproject"]

    dialog.apply()
    assert dialog.wait()
    assert dialog.synced and dialog.result() == dialog.DialogCode.Accepted
    window.reload()
    window.settle()
    hero = next(n for n in window.nodes if n["label"] == "Hero")
    assert tracker_tooltip(hero) == "Linked to Kitsu asset “Hero”"
    assert window.tree_panel._items[hero["id"]].toolTip(0) == "Linked to Kitsu asset “Hero”"

    again = SyncDialog(window.api, "kitsu", "Kitsu", None, parent=window)
    qtbot.addWidget(again)
    again.start()
    assert "in step" in again.summary.text()
    assert not again.apply_button.isVisible()


def test_cancel_waits_for_the_sync_being_written(window, qtbot, opened, kitsu):
    _link_kitsu(window, qtbot, kitsu)
    held = _Held()
    dialog = SyncDialog(window.api, "kitsu", "Kitsu", held, parent=window)
    qtbot.addWidget(dialog)
    dialog.start()
    held.finish()
    dialog.show()
    dialog.apply()
    assert not dialog.cancel_button.isEnabled()
    dialog.reject()  # Esc or the close box while the changes are written
    assert dialog.isVisible()
    held.finish()
    assert dialog.synced and dialog.result() == dialog.DialogCode.Accepted


def test_sync_from_the_window(window, qtbot, opened, kitsu, monkeypatch):
    _link_kitsu(window, qtbot, kitsu)

    def run(dialog):
        assert dialog.wait()
        dialog.apply()
        assert dialog.wait()
        return dialog.result()

    monkeypatch.setattr(SyncDialog, "exec", run)
    window.sync_tracker()
    window.settle()
    assert window.status_text.text().startswith("Synced with Kitsu:")
    assert any(n["label"] == "Shots" for n in window.nodes)


def test_tracker_down_shows_why(window, qtbot, opened, kitsu):
    _link_kitsu(window, qtbot, kitsu)
    kitsu.fail_with(503)
    dialog = SyncDialog(window.api, "kitsu", "Kitsu", None, parent=window)
    qtbot.addWidget(dialog)
    dialog.start()
    assert dialog.problem.text()
    assert dialog.summary.text() == "Could not sync with Kitsu."
    assert not dialog.apply_button.isEnabled()


def test_a_rebuild_keeps_unsaved_tracker_picks(window, qtbot, opened, kitsu):
    _link_kitsu(window, qtbot, kitsu)
    dialog = _settings(window, qtbot)
    page = dialog.tracker_page
    page.toggle_unlink()
    dialog.reload()  # as a People or Studio action does
    page = dialog.tracker_page
    assert page.unlinking == {"kitsu"}
    assert "Will unlink from Kitsu on Apply" in page.state_text.text()
    page.toggle_unlink()
    page.publish_status.setText("Waiting For Approval")
    page._changed()
    dialog.reload()
    page = dialog.tracker_page
    assert page.publish_status.text() == "Waiting For Approval"
    assert page.has_changes and dialog.apply_button.isEnabled()
    assert dialog.apply()
    assert dialog.tracker_page.links["kitsu"]["publish_status"] == "Waiting For Approval"


def _count_calls(window, monkeypatch) -> dict[str, int]:
    calls: dict[str, int] = {}
    transport = window.api._transport

    def counting(method, params):
        calls[method] = calls.get(method, 0) + 1
        return transport(method, params)

    monkeypatch.setattr(window.api, "_transport", counting)
    return calls


def test_the_page_reads_the_links_and_the_login_once(window, qtbot, opened, kitsu, monkeypatch):
    """The login is read from the OS secret store (a subprocess): once per build, rebuild
    and Connect, not once per path that shows it."""
    _link_kitsu(window, qtbot, kitsu)
    calls = _count_calls(window, monkeypatch)
    dialog = _settings(window, qtbot)
    assert (calls.get("tracker.status"), calls.get("tracker.credentials")) == (1, 1)
    calls.clear()
    dialog.reload()  # as Apply or a People or Studio action does
    assert (calls.get("tracker.status"), calls.get("tracker.credentials")) == (1, 1)
    page = dialog.tracker_page
    assert page.tracker == "kitsu" and page.server.text() == kitsu.url
    calls.clear()
    page.connect_tracker()
    assert page.wait()
    assert calls.get("tracker.credentials") == 1
    assert page.login_text.text().startswith("Connected as")


def test_unlink_on_apply(window, qtbot, opened, kitsu):
    _link_kitsu(window, qtbot, kitsu)
    dialog = _settings(window, qtbot)
    page = dialog.tracker_page
    page.toggle_unlink()
    assert "Will unlink from Kitsu on Apply" in page.state_text.text()
    assert dialog.apply()
    assert "kitsu" not in dialog.tracker_page.links
    window.reload()
    window.settle()
    assert not window.sync_button.isVisible()


def test_ftrack_and_flow_logins(window, qtbot, opened):
    with FakeFtrack() as ftrack, FakeFlow() as flow:
        dialog = _settings(window, qtbot)
        page = dialog.tracker_page
        _connect(page, "ftrack", ftrack.url, "arda", FTRACK_KEY)
        assert page.login_field.placeholderText() == "API user"
        assert page.login_text.text().startswith("Connected as")
        page.select_project("Sintel Shorts")

        page.buttons["flow"].setChecked(True)
        assert page.flow_mode.currentData() == "script"
        _connect(page, "flow", flow.url, FLOW_SCRIPT, FLOW_SCRIPT_KEY)
        assert page.login_text.text().startswith("Connected as"), page.login_text.text()
        page.select_project("Sintel Shorts")
        assert dialog.apply()
        assert set(dialog.tracker_page.links) == {"flow"}


def test_pulled_text():
    assert pulled_text("Kitsu", {}) == ""
    assert pulled_text("ftrack", {"asset_type": 3, "asset": 1, "shot": 2}) == (
        "Read from ftrack: 3 asset types, 1 asset, 2 shots"
    )
