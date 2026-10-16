from __future__ import annotations

import json
import os
import sys

import pytest

from tik_manager5.trackers.credentials import (
    config_path,
    forget_credentials,
    load_credentials,
    normalize_url,
    save_credentials,
)


def test_normalize_url():
    assert normalize_url("HTTPS://Kitsu.Example.com/api/") == "https://kitsu.example.com"
    assert normalize_url("https://kitsu.example.com/") == "https://kitsu.example.com"
    assert normalize_url("http://host:8080/kitsu/api") == "http://host:8080/kitsu"


def test_nothing_found(tracker_config):
    found = load_credentials("kitsu", "https://kitsu.example.com")
    assert not found.usable
    assert found.describe() == {"found": False, "login": "", "kind": "", "source": ""}


def test_a_saved_session_is_private_and_found_by_url(tracker_config):
    path = save_credentials(
        "kitsu", "https://Kitsu.example.com/", login="arda", token="acc", refresh_token="ref"
    )
    assert path == tracker_config == config_path()
    if not sys.platform.startswith("win"):
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    found = load_credentials("kitsu", "https://kitsu.example.com/api")
    assert (found.login, found.password, found.token, found.refresh_token) == (
        "arda",
        "",
        "acc",
        "ref",
    )
    assert found.kind == "session" and found.store == "file"
    assert found.source == f"a session kept in trackers.json, readable by you only ({path})"
    # What may be shown never holds the secret.
    assert "acc" not in json.dumps(found.describe())
    assert "ref" not in json.dumps(found.describe())
    assert not load_credentials("kitsu", "https://other.example.com").usable
    assert forget_credentials("kitsu", "https://kitsu.example.com")
    assert not load_credentials("kitsu", "https://kitsu.example.com").usable
    assert not forget_credentials("kitsu", "https://kitsu.example.com")


def test_a_password_is_never_saved(tracker_config):
    with pytest.raises(ValueError, match="never stores a password"):
        save_credentials("kitsu", "https://k.example.com", login="arda", password="pw")
    with pytest.raises(ValueError, match="nothing to remember"):
        save_credentials("kitsu", "https://k.example.com", login="arda")
    assert not tracker_config.exists()


def test_a_password_from_before_still_works_and_says_to_sign_in_again(tracker_config):
    tracker_config.parent.mkdir(parents=True)
    tracker_config.write_text(
        json.dumps({"kitsu": {"https://k.example.com": {"login": "arda", "password": "pw"}}})
    )
    found = load_credentials("kitsu", "https://k.example.com")
    assert (found.login, found.password, found.kind) == ("arda", "pw", "password")
    assert "sign in again" in found.source
    # Signing in again replaces it with the session.
    save_credentials("kitsu", "https://k.example.com", login="arda", refresh_token="r")
    data = json.loads(tracker_config.read_text())
    assert "pw" not in json.dumps(data)


def test_environment_wins(tracker_config, monkeypatch):
    save_credentials("kitsu", "https://k.example.com", login="file", token="filetok")
    monkeypatch.setenv("TIK_KITSU_EMAIL", "env@example.com")
    monkeypatch.setenv("TIK_KITSU_PASSWORD", "envpw")
    found = load_credentials("kitsu", "https://k.example.com")
    assert (found.login, found.source) == ("env@example.com", "environment (TIK_KITSU_EMAIL)")
    monkeypatch.setenv("TIK_KITSU_TOKEN", "tok")
    found = load_credentials("kitsu", "https://k.example.com")
    assert (found.token, found.describe()["kind"]) == ("tok", "token")


def test_a_broken_config_file_is_ignored(tracker_config):
    tracker_config.parent.mkdir(parents=True)
    tracker_config.write_text("{not json", encoding="utf-8")
    assert not load_credentials("kitsu", "https://k.example.com").usable
    save_credentials("kitsu", "https://k.example.com", token="abc")
    assert load_credentials("kitsu", "https://k.example.com").token == "abc"


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_default_config_path(monkeypatch, tmp_path, platform):
    monkeypatch.delenv("TIK_TRACKERS_CONFIG", raising=False)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    path = config_path()
    expected = {
        "win32": tmp_path / "roaming" / "Tik" / "trackers.json",
        "linux": tmp_path / "xdg" / "tik" / "trackers.json",
    }
    if platform == "darwin":
        assert path.parts[-3:] == ("Application Support", "Tik", "trackers.json")
    else:
        assert path == expected[platform]


def test_a_key_is_saved_with_whose_key_it_is(tracker_config):
    """ftrack's API key belongs to an API user, Flow's script key to a script name."""
    save_credentials("ftrack", "https://studio.ftrackapp.com", login="arda", token="key")
    found = load_credentials("ftrack", "https://studio.ftrackapp.com/")
    assert (found.login, found.token, found.password) == ("arda", "key", "")
    data = json.loads(tracker_config.read_text(encoding="utf-8"))
    assert data["ftrack"] == {
        "https://studio.ftrackapp.com": {
            "kind": "key",
            "login": "arda",
            "secret": {"store": "file", "value": '{"token": "key"}'},
        }
    }
    # A file written by hand may use the trackers' own words.
    data["flow"] = {
        "https://studio.shotgrid.autodesk.com": {"script_name": "tik", "script_key": "sk"}
    }
    tracker_config.write_text(json.dumps(data), encoding="utf-8")
    found = load_credentials("flow", "https://studio.shotgrid.autodesk.com")
    assert (found.login, found.token) == ("tik", "sk")


def test_tracker_environment_aliases(tracker_config, monkeypatch):
    monkeypatch.setenv("TIK_FTRACK_API_USER", "arda")
    monkeypatch.setenv("TIK_FTRACK_API_KEY", "key")
    found = load_credentials("ftrack", "https://x.ftrackapp.com")
    assert (found.login, found.token, found.source) == (
        "arda",
        "key",
        "environment (TIK_FTRACK_API_KEY)",
    )
    monkeypatch.setenv("TIK_FTRACK_TOKEN", "primary")  # the generic name wins
    assert load_credentials("ftrack", "https://x.ftrackapp.com").token == "primary"
    # Aliases belong to their tracker only.
    assert not load_credentials("kitsu", "https://k.example.com").usable
