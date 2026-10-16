"""Fixtures for the production tracker tests: a fake Kitsu and a project to link to it.

Nothing here reaches a real tracker: every test talks to ``FakeKitsu`` on 127.0.0.1, and
logins live in a temporary ``trackers.json`` (``TIK_TRACKERS_CONFIG``).
"""

from __future__ import annotations

import socket

import pytest

from tik_manager5.engine import Engine, Principal
from tik_manager5.trackers import link_project, open_tracker, require_link, sign_in
from tik_manager5.trackers.credentials import Credentials, env_names
from tik_manager5.trackers.sessions import SESSIONS
from tik_manager5.trackers.sync import Sync

from .fake_kitsu import LOGIN, PASSWORD, FakeKitsu

ARDA = Principal("arda", "Arda", "user")


@pytest.fixture(autouse=True)
def tracker_config(tmp_path, monkeypatch):
    """A private trackers.json per test, and no tracker login from the real environment."""
    path = tmp_path / "config" / "trackers.json"
    monkeypatch.setenv("TIK_TRACKERS_CONFIG", str(path))
    for tracker in ("kitsu", "ftrack", "flow"):
        for name in env_names(tracker).values():
            monkeypatch.delenv(name, raising=False)
    SESSIONS.clear()
    yield path
    SESSIONS.clear()


@pytest.fixture
def fake():
    with FakeKitsu() as server:
        yield server


@pytest.fixture
def logged_in(fake):
    """The user signed in to the fake Kitsu (the session saved, as the hub does)."""
    sign_in("kitsu", fake.url, Credentials(LOGIN, PASSWORD))
    return fake


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "show"
    path.mkdir()
    return path


@pytest.fixture
def engine(root):
    engine = Engine.open(root, ARDA, host="ws1")
    engine.create_project("Sintel")
    return engine


@pytest.fixture
def linked(engine, logged_in):
    """The project linked to the fake's "Sintel Shorts"."""
    link_project(engine, "kitsu", logged_in.url, logged_in.project["id"], "Sintel Shorts")
    return engine


def make_sync(engine) -> Sync:
    link = require_link(engine, "kitsu")
    return Sync(engine, open_tracker("kitsu", link.url), link)


def sync(engine):
    """A full sync; returns the result."""
    syncer = make_sync(engine)
    return syncer.apply(syncer.plan())


@pytest.fixture
def closed_port():
    """A local port nothing listens on: a Kitsu that is down."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
