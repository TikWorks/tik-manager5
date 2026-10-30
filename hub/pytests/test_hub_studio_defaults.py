"""Studio defaults in the hub (TM5-172): the studio's projects root, bookmarks and viewers,
read live, with the user's own on top; an emptied bookmark list stays empty."""

from __future__ import annotations

import json
import os
import shutil

import pytest
from PySide6.QtWidgets import QDialog

from tik_manager5.engine.settings import UserSettings, projects_root_key
from tik_manager5_hub.settings import HubSettings, _key
from tik_manager5_hub.studio_defaults import load_studio_defaults, viewers
from tik_manager5_hub.views import project_dialog as pd
from tik_manager5_hub.views.settings_dialog import SettingsDialog


@pytest.fixture
def studio(tmp_path):
    folder = tmp_path / "studio"
    folder.mkdir()
    UserSettings.load().set("general", "studio_folder", str(folder))
    from tik_manager5.engine.identity import login_principal
    from tik_manager5.engine.settings import Studio

    Studio.init(folder, "Studio", login_principal())  # made on purpose (TM5-121)
    return folder


def _studio_set(window, section, key, value):
    window.api.raw("settings.set", scope="studio", section=section, key=key, value=value)


def test_hub_json_tells_unset_bookmarks_from_emptied_ones(tmp_path):
    path = tmp_path / "hub.json"
    path.write_text(json.dumps({"bookmarks": []}))  # a file from before: never set
    settings = HubSettings.load(path)
    assert not settings.bookmarks_set
    settings.studio_bookmarks = [
        {"path": "/p/show", "project_id": "019a"},
        {"path": "/p/film", "project_id": ""},
    ]
    settings.project_ids = {_key("/mnt/show"): "019a"}  # opened here at another mount
    # Paths come back as this OS writes them.
    assert settings.effective_bookmarks() == [
        os.path.normpath("/mnt/show"),
        os.path.normpath("/p/film"),
    ]

    # The first change starts from the studio's list; emptied, it stays empty.
    settings.remove_bookmark("/mnt/show")
    settings.remove_bookmark("/p/film")
    assert settings.bookmarks_set and settings.effective_bookmarks() == []
    settings.save()
    again = HubSettings.load(path)
    assert again.bookmarks_set and again.bookmarks == []
    again.studio_bookmarks = settings.studio_bookmarks
    assert again.effective_bookmarks() == []
    again.inherit_bookmarks()
    assert again.effective_bookmarks() == [os.path.normpath(p) for p in ("/mnt/show", "/p/film")]
    # Before TM5-172 a non-empty list was the user's own.
    path.write_text(json.dumps({"bookmarks": ["/mine"]}))
    assert HubSettings.load(path).bookmarks_set


def test_studio_bookmarks_keep_their_case_on_windows(tmp_path, monkeypatch):
    """The project ids are kept under normcased roots, lowercase on Windows: a studio
    bookmark of an opened project still shows, opens and is copied as it was spelled."""
    import ntpath

    from tik_manager5_hub import settings as hub_settings

    monkeypatch.setattr(hub_settings.os, "path", ntpath)
    settings = HubSettings.load(tmp_path / "hub.json")
    settings.studio_bookmarks = [
        {"path": "P:\\Jobs\\Demo", "project_id": "x"},
        {"path": "P:\\Jobs\\Other", "project_id": ""},
        {"path": "p:/jobs/other", "project_id": ""},
        {"path": "P:\\Jobs\\Gone", "project_id": "y"},
    ]
    settings.remember_project("P:\\Jobs\\Demo", "x")
    settings.project_ids[_key("P:\\Jobs\\Gone")] = "y"  # opened once, not recent now
    assert settings.effective_bookmarks() == [
        "P:\\Jobs\\Demo",
        "P:\\Jobs\\Other",
        "P:\\Jobs\\Gone",
    ]
    settings.remove_bookmark("P:\\Jobs\\Other")
    assert settings.bookmarks == ["P:\\Jobs\\Demo", "P:\\Jobs\\Gone"]


def test_set_project_starts_in_the_studios_root_with_its_bookmarks(
    qtbot, window, project, studio, tmp_path, monkeypatch
):
    root, _info = project
    shows = tmp_path / "shows"
    shows.mkdir()
    shutil.move(str(root), shows / "demo")
    _studio_set(window, "projects", projects_root_key(), str(shows))
    _studio_set(window, "projects", "bookmarks", [str(shows / "demo")])
    shown = {}

    def fake_exec(dialog):
        shown["root"] = dialog.look_in.text()
        marks = dialog.bookmarks
        shown["bookmarks"] = [marks.item(i).text() for i in range(marks.count())]
        shown["source"] = dialog.bookmarks_source.text()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(pd.ProjectDialog, "exec", fake_exec)
    window.choose_project()
    assert shown == {"root": str(shows), "bookmarks": ["demo"], "source": "From the studio"}
    assert window.settings.projects_root == ""  # inherited, not copied (TM4 copied once)

    # A later studio change reaches this user at once.
    _studio_set(window, "projects", "bookmarks", [])
    window.choose_project()
    assert shown["bookmarks"] == [] and shown["source"] == ""


def test_studio_pages_set_viewers_and_projects_for_everyone(qtbot, window, studio):
    window.settings.project_ids = {_key("/p/show"): "019a"}  # as remember_project keys it
    dialog = SettingsDialog(window.api, window.settings, parent=window, page="studio/projects")
    qtbot.addWidget(dialog)
    page = dialog.pages["studio/projects"]
    editor = page.rows["bookmarks"][0]
    editor.widgets[0].add("/p/show")
    editor.widgets[0].add("/p/new")
    viewers_page = dialog.pages["studio/viewers"]
    usd = viewers_page.rows["usd_viewer"][0]
    usd.widgets[0].setText("/opt/usdview")
    usd.changed.emit()
    assert dialog.apply()
    load_studio_defaults(window.api, window.settings)
    assert window.settings.studio_bookmarks == [
        {"path": "/p/show", "project_id": "019a"},  # the id finds it after a move
        {"path": "/p/new", "project_id": ""},
    ]
    assert viewers(window.api)["usd_viewer"] == "/opt/usdview"
    # The user's own viewer comes first.
    UserSettings.load().set("viewers", "usd_viewer", "/home/me/usdview")
    assert viewers(window.api)["usd_viewer"] == "/home/me/usdview"

    # User > General shows the studio's projects root as what empty means.
    _studio_set(window, "projects", projects_root_key(), "/net/projects")
    dialog = SettingsDialog(window.api, window.settings, parent=window)
    qtbot.addWidget(dialog)
    general = dialog.pages["user/general"]
    assert general.projects_root.widgets[0].placeholderText() == (
        "Empty: the studio's, /net/projects"
    )
