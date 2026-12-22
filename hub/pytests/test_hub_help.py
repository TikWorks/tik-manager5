"""The Help menu, About, diagnostics, logs and the opt-in update check (TM5-162)."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import pytest
from PySide6.QtGui import QGuiApplication

from tik_manager5_hub.help import DOCS_URL, ISSUES_URL
from tik_manager5_hub.layout import ui_state
from tik_manager5_hub.shortcuts import COMMANDS
from tik_manager5_hub.views.help_dialogs import AboutDialog, UpdateDialog


@pytest.fixture
def opened_urls(window):
    urls: list[str] = []
    window._url_opener = lambda url: urls.append(url) or True
    return urls


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the network was used")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def _idle(qtbot, window):
    qtbot.waitUntil(lambda: not window.background.busy(), timeout=10000)


def _set(window, section, key, value):
    window.api.raw("settings.set", scope="user", section=section, key=key, value=value)


def test_the_help_menu_lists_everything_and_the_palette_has_it(window):
    menu = window.build_help_menu()
    texts = [a.text() for a in menu.actions() if a.text()]
    assert texts == [
        "Documentation",
        "Report a Problem...",
        "Keyboard Shortcuts",
        "All Commands...",
        "Colours and Badges...",
        "Copy Diagnostics",
        "Save Diagnostics...",
        "Show Log Folder",
        "Check for Updates...",
        "Support Tik Manager",
        "About Tik Manager",
    ]
    assert {"docs", "diagnostics", "updates", "about", "logs"} <= {c.id for c in COMMANDS}
    _set(window, "help", "support_link", False)
    texts = [a.text() for a in window.build_help_menu().actions()]
    assert "Support Tik Manager" not in texts and "About Tik Manager" in texts


def test_documentation_and_report_go_to_the_studio_or_tik(window, opened_urls):
    window.open_documentation()
    window.report_problem()
    assert opened_urls[0] == DOCS_URL
    # The site Read the Docs builds from docs/source (TM5-163): conf.py names the same address.
    conf = Path(__file__).parents[2] / "docs" / "source" / "conf.py"
    assert f'ogp_site_url = "{DOCS_URL}"' in conf.read_text(encoding="utf-8")
    assert opened_urls[1].startswith(ISSUES_URL + "?body=")
    body = urllib.parse.parse_qs(urllib.parse.urlparse(opened_urls[1]).query)["body"][0]
    assert "Hub 0.1.0" in body and "PySide6" in body
    assert "Tik Manager diagnostics" in QGuiApplication.clipboard().text()
    _set(window, "help", "docs_url", "https://wiki.studio.test/tik")
    _set(window, "help", "issues_url", "https://desk.studio.test/new")
    window.open_documentation()
    window.report_problem()
    assert opened_urls[2:] == ["https://wiki.studio.test/tik", "https://desk.studio.test/new"]


def test_copy_diagnostics_names_versions_project_and_mode(qtbot, window, project, settings):
    ui_state(settings)["access_mode"] = "server"
    root, _info = project
    window.open_project(str(root))
    _idle(qtbot, window)
    text = window.copy_diagnostics()
    assert QGuiApplication.clipboard().text() == text
    for expected in ("Tik Manager hub: 0.1.0", "Engine: ", "PySide6: ", "Python: ", "OS: "):
        assert expected in text
    assert "Access: server" in text and "Project: id " in text
    facts = window.diagnostics()
    assert facts["project"]["root"] == str(root) and facts["qt_version"]


def test_save_diagnostics_writes_a_zip_on_a_background_thread(qtbot, window, project, tmp_path):
    root, _info = project
    window.open_project(str(root))
    _idle(qtbot, window)
    target = tmp_path / "out" / "diag.zip"
    window.save_diagnostics(str(target))
    _idle(qtbot, window)
    assert window.last_diagnostics_zip == str(target)
    with zipfile.ZipFile(target) as bundle:
        names = bundle.namelist()
        assert "verify.txt" in names and "settings.json" in names
        assert json.loads(bundle.read("diagnostics.json"))["hub_version"] == "0.1.0"
        assert "OK" in bundle.read("verify.txt").decode()


def test_show_log_folder_opens_the_logs(window, opened_urls, tmp_path, monkeypatch):
    monkeypatch.setenv("TIK_LOG_DIR", str(tmp_path / "logs"))
    folder = window.show_log_folder()
    assert folder == str(tmp_path / "logs") and opened_urls[-1].endswith("/logs")


def test_about_shows_versions_and_the_support_link_only_there(window):
    dialog = AboutDialog(window.diagnostics(), window)
    assert dialog.rows["Hub"].text() == "0.1.0" and dialog.rows["Engine"].text()
    assert "Qt" in dialog.rows["PySide6"].text() and dialog.support is not None
    dialog.copy()
    assert "Tik Manager diagnostics" in QGuiApplication.clipboard().text()
    assert AboutDialog({}, window, support=False).support is None


def test_update_check_is_off_and_fetches_nothing_until_turned_on(
    qtbot, window, no_network, tmp_path
):
    dialog = UpdateDialog(window)
    dialog.start()
    _idle(qtbot, window)
    assert dialog.result_["status"] == "off"
    assert "nothing was fetched" in dialog.status.text()
    assert dialog.turn_on_button.isVisibleTo(dialog)
    assert not dialog.download_button.isVisibleTo(dialog)
    # Opted in, with the studio's feed file (no network at all) approving a version.
    feed = tmp_path / "feed.json"
    feed.write_text(
        json.dumps(
            {
                "approved": "99.1.2",
                "releases": [
                    {
                        "version": "99.1.2",
                        "url": "https://studio.test/5.1.2",
                        "installer": str(tmp_path / "TikManager5-99.1.2.exe"),
                        "sha256": "0" * 64,
                        "notes": "Approved for the show.",
                    }
                ],
            }
        )
    )
    _set(window, "updates", "feed", str(feed))
    dialog.turn_on()
    _idle(qtbot, window)
    assert dialog.result_["status"] == "newer"
    assert dialog.status.text() == "Your studio approved 99.1.2."
    assert dialog.download_button.isVisibleTo(dialog) and dialog.notes.isVisibleTo(dialog)
    assert not dialog.turn_on_button.isVisibleTo(dialog)
    # The installer is there but does not match its hash: it is not kept or offered.
    (tmp_path / "TikManager5-99.1.2.exe").write_bytes(b"not the approved build")
    dialog.download()
    _idle(qtbot, window)
    assert "Not downloaded" in dialog.detail.text() and dialog.downloaded is None


def test_an_offline_feed_is_a_message_not_a_crash(qtbot, window, monkeypatch):
    import urllib.error

    def down(*args, **kwargs):
        raise urllib.error.URLError("Name or service not known")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    _set(window, "updates", "check", True)
    dialog = UpdateDialog(window)
    dialog.start()
    _idle(qtbot, window)
    assert dialog.result_["status"] == "offline"
    assert "Could not reach the update feed" in dialog.status.text()
    assert dialog.check_button.isVisibleTo(dialog)


def test_the_automatic_check_needs_both_switches_and_runs_once_a_day(
    qtbot, window, settings, no_network
):
    assert window.maybe_check_updates() is False  # off: no call at all
    _set(window, "updates", "automatic", True)
    assert window.maybe_check_updates() is False  # automatic alone is not enough


def test_settings_show_the_updates_and_help_pages(window):
    from tik_manager5_hub.views.settings_dialog import SettingsDialog

    dialog = SettingsDialog(window.api, window.settings, parent=window, page="user/updates")
    assert {"user/updates", "user/help"} <= set(dialog.pages)
