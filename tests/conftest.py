"""Fixtures for every test."""

from __future__ import annotations

import pytest

#: Shared fixtures for external seats, the inbox and the gateway (decision 0007).
pytest_plugins = ["tests.seat_world"]


@pytest.fixture(autouse=True)
def _private_relay_settings(tmp_path_factory, monkeypatch):
    """Never read or write this user's real relay settings (secrets, offline mode)."""
    path = tmp_path_factory.mktemp("relay-settings") / "relay.json"
    monkeypatch.setenv("TIK_RELAY_CONFIG", str(path))
    monkeypatch.delenv("TIK_RELAY_SECRET", raising=False)
    monkeypatch.delenv("TIK_RELAY_OFFLINE", raising=False)


@pytest.fixture(autouse=True)
def _private_workflow_runs(tmp_path_factory, monkeypatch):
    """Publish workflow run directories go to a temporary folder, not the user's cache."""
    monkeypatch.setenv("TIK_RUNS_DIR", str(tmp_path_factory.mktemp("workflow-runs")))


@pytest.fixture(autouse=True)
def _private_seat_settings(tmp_path_factory, monkeypatch):
    """Never read or write this user's real seats file (gateway refresh tokens)."""
    path = tmp_path_factory.mktemp("seat-settings") / "seats.json"
    monkeypatch.setenv("TIK_SEATS_CONFIG", str(path))


@pytest.fixture(autouse=True)
def _private_templates(tmp_path_factory, monkeypatch):
    """Project templates: an empty user folder of our own and no studio folders."""
    monkeypatch.setenv("TIK_USER_TEMPLATES", str(tmp_path_factory.mktemp("user-templates")))
    monkeypatch.delenv("TIK_TEMPLATES_PATH", raising=False)


@pytest.fixture(autouse=True)
def _private_project_caches(tmp_path_factory, monkeypatch):
    """Project index caches go to a temporary folder, not the user's cache."""
    monkeypatch.setenv("TIK_CACHE_DIR", str(tmp_path_factory.mktemp("project-caches")))


@pytest.fixture(autouse=True)
def _private_user_settings(tmp_path_factory, monkeypatch):
    """Settings: a user settings file of our own and no studio folder."""
    path = tmp_path_factory.mktemp("user-settings") / "settings.json"
    monkeypatch.setenv("TIK_USER_SETTINGS", str(path))
    monkeypatch.delenv("TIK_STUDIO", raising=False)
    # No installer-given default studio (TM5-172).
    monkeypatch.setenv("TIK_INSTALL_DEFAULTS", str(path.parent / "defaults.json"))
    monkeypatch.delenv("TIK_PLUGIN_PATH", raising=False)
    # Tracker sessions in trackers.json, never the real Keychain or keyring (TM5-146).
    monkeypatch.setenv("TIK_SECRET_STORE", "file")


@pytest.fixture(autouse=True)
def _log_folder(tmp_path_factory, monkeypatch):
    """Log files (TM5-162) go to a scratch folder, and no test leaves a handler behind."""
    monkeypatch.setenv("TIK_LOG_DIR", str(tmp_path_factory.mktemp("logs")))
    yield
    from tik_manager5.support import logs

    logs.shutdown()
