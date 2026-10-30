"""Studio defaults (TM5-172): the projects root per OS, bookmarked projects and viewers at
studio scope, read live with the user's own on top; every project-level section at studio
scope too; and the default studio a new workstation takes from its installer."""

from __future__ import annotations

import json

import pytest

from tik_manager5.cli import main
from tik_manager5.core import settings as st
from tik_manager5.engine.settings import (
    Studio,
    UserSettings,
    bookmark_entries,
    install_defaults,
    projects_root_key,
    resolve,
    studio_folder,
    write_install_defaults,
)

from .conftest import ARDA


@pytest.fixture
def studio(tmp_path_factory):
    folder = tmp_path_factory.mktemp("studio")
    UserSettings.load().set("general", "studio_folder", str(folder))
    Studio.init(folder, "Studio", ARDA)  # made on purpose (TM5-121)
    return Studio(folder, ARDA, max_age=0)


def test_every_project_level_section_is_set_at_studio_scope_too():
    """A new project-level setting gets studio defaults, the source label and reset with
    no extra work: declare it with PROJECT_SCOPES."""
    lacking = [
        name
        for name, section in st.SECTIONS.items()
        if "project" in section.scopes and "studio" not in section.scopes
    ]
    assert lacking == []
    assert st.PROJECT_SCOPES == ("project", "studio")
    for name in ("projects", "viewers"):
        assert st.section(name).scopes == ("user", "studio")


def test_bookmarks_are_paths_or_paths_with_a_project_id():
    value = [" /p/show ", {"path": "/p/film", "project_id": "019a"}, "/p/show", ""]
    assert st.check_value("projects", "bookmarks", value, "studio") == [
        "/p/show",
        {"path": "/p/film", "project_id": "019a"},
    ]
    with pytest.raises(st.InvalidSetting, match="unknown fields"):
        st.check_value("projects", "bookmarks", [{"path": "/p", "id": "x"}], "user")
    with pytest.raises(st.InvalidSetting, match="folder path or"):
        st.check_value("projects", "bookmarks", [3], "user")
    with pytest.raises(st.InvalidSetting, match="not the project"):
        st.check_value("projects", "bookmarks", [], "project")
    assert bookmark_entries(["/a", {"path": "/b", "project_id": "x"}]) == [
        {"path": "/a", "project_id": ""},
        {"path": "/b", "project_id": "x"},
    ]
    assert bookmark_entries("nonsense") == []


def _marks(resolved):
    """The bookmarks as the hub reads them (an emptied list stays empty)."""
    return bookmark_entries(resolved.get("projects", "bookmarks", []))


def test_the_studio_s_root_bookmarks_and_viewers_reach_everyone_live(studio):
    key = projects_root_key()
    studio.set("projects", key, "/mnt/projects")
    studio.set("projects", "bookmarks", [{"path": "/mnt/projects/show", "project_id": "019a"}])
    studio.set("viewers", "usd_viewer", "usdview")
    resolved = resolve(studio=studio)
    assert resolved.get("projects", key) == "/mnt/projects"
    assert _marks(resolved) == [{"path": "/mnt/projects/show", "project_id": "019a"}]
    assert resolved.get("viewers", "usd_viewer") == "usdview"
    assert resolved.item("projects", key).source == "studio"

    # A later studio change reaches existing users (TM4 copied the defaults once).
    studio.set("projects", key, "/net/projects")
    assert resolve(studio=studio).get("projects", key) == "/net/projects"

    # The user's own come first; an emptied bookmark list stays empty, unset inherits.
    user = UserSettings.load()
    user.set("projects", key, "/home/me/projects")
    user.set("projects", "bookmarks", [])
    user.set("viewers", "usd_viewer", "/opt/usdview")
    mine = resolve(user=UserSettings.load(), studio=studio)
    assert mine.get("projects", key) == "/home/me/projects"
    assert _marks(mine) == []
    assert mine.item("projects", "bookmarks").source == "user"
    assert mine.get("viewers", "usd_viewer") == "/opt/usdview"
    user.unset("projects", "bookmarks")
    assert _marks(resolve(user=UserSettings.load(), studio=studio))[0]["project_id"] == "019a"


def test_the_root_key_follows_the_os():
    assert projects_root_key("win32") == "root_windows"
    assert projects_root_key("darwin") == "root_darwin"
    assert projects_root_key("linux") == "root_linux"


def test_a_new_workstation_takes_the_installers_studio(tmp_path, monkeypatch):
    assert studio_folder() is None and install_defaults() == {}
    path = write_install_defaults(studio_folder=str(tmp_path / "share"))
    assert json.loads(path.read_text()) == {"studio_folder": str(tmp_path / "share")}
    assert studio_folder() == tmp_path / "share"
    # A launcher's TIK_STUDIO, then the person's own choice, come first.
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "launcher"))
    assert studio_folder() == tmp_path / "launcher"
    UserSettings.load().set("general", "studio_folder", str(tmp_path / "mine"))
    assert studio_folder() == tmp_path / "mine"
    write_install_defaults(studio_folder="")
    assert install_defaults() == {}


def test_tik_defaults_sets_and_shows_the_default_studio(tmp_path, capsys):
    assert main(["defaults", "set", "--studio", str(tmp_path / "share")]) == 0
    assert "New workstations use the studio" in capsys.readouterr().out
    assert main(["defaults", "show", "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["studio_folder"] == str(tmp_path / "share")
    assert shown["studio_from"] == "this installation's defaults"
    assert main(["defaults", "show"]) == 0
    assert "from this installation's defaults" in capsys.readouterr().out


def test_a_studio_looks_for_its_store_only_when_it_reads_again(tmp_path_factory, monkeypatch):
    """Inside ``max_age`` a read reuses the last answer to "is there a store" as it reuses
    the data; a write, ``expire`` or no store yet makes the next read look again."""
    folder = tmp_path_factory.mktemp("studio")
    Studio.init(folder, "Studio", ARDA)
    studio = Studio(folder, ARDA, max_age=60)
    studio.values("projects")  # warm
    looked = []
    real = Studio.exists.fget

    def exists(self):
        looked.append(self.folder)
        return real(self)

    monkeypatch.setattr(Studio, "exists", property(exists))
    for _ in range(5):
        studio.values("projects")
        studio.conflicted("projects", "bookmarks")
    assert looked == []
    # Another instance (another tool in this process) writes: seen at once, store looked for.
    Studio(folder, ARDA, max_age=60).set("viewers", "usd_viewer", "usdview")
    looked.clear()
    assert studio.values("viewers") == {"usd_viewer": "usdview"}
    studio.values("viewers")
    assert len(looked) == 1
    studio.expire()
    studio.values("viewers")
    assert len(looked) == 2
    # No store yet is never remembered: one made later is seen on the next read.
    empty = tmp_path_factory.mktemp("empty")
    waiting = Studio(empty, ARDA, max_age=60)
    assert waiting.values("viewers") == {}
    Studio.init(empty, "Later", ARDA)
    assert waiting.name == "Later"
