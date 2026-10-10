"""Fixtures for every test."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _private_relay_settings(tmp_path_factory, monkeypatch):
    """Never read or write this user's real relay settings (secrets, offline mode)."""
    path = tmp_path_factory.mktemp("relay-settings") / "relay.json"
    monkeypatch.setenv("TIK_RELAY_CONFIG", str(path))
    monkeypatch.delenv("TIK_RELAY_SECRET", raising=False)
    monkeypatch.delenv("TIK_RELAY_OFFLINE", raising=False)
