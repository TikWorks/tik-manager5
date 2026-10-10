from __future__ import annotations

import json
import os
import sys

import pytest

from tik.trackers.credentials import (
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


def test_saved_login_is_private_and_found_by_url(tracker_config):
    path = save_credentials("kitsu", "https://Kitsu.example.com/", login="arda", password="pw")
    assert path == tracker_config == config_path()
    if not sys.platform.startswith("win"):
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    found = load_credentials("kitsu", "https://kitsu.example.com/api")
    assert (found.login, found.password, found.token) == ("arda", "pw", "")
    assert found.source == f"config file ({path})"
    # What may be shown never holds the secret.
    assert "pw" not in json.dumps(found.describe())
    assert not load_credentials("kitsu", "https://other.example.com").usable
    assert forget_credentials("kitsu", "https://kitsu.example.com")
    assert not load_credentials("kitsu", "https://kitsu.example.com").usable
    assert not forget_credentials("kitsu", "https://kitsu.example.com")


def test_environment_wins(tracker_config, monkeypatch):
    save_credentials("kitsu", "https://k.example.com", login="file", password="pw")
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
