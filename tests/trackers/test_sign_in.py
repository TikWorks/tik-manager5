"""Tracker sign-in done right (TM5-146): the session a sign-in opens is kept, never the
password; in the OS secret store when there is one (the Keychain, the Secret Service,
DPAPI), else in the user-only trackers.json; renewed sessions are kept again; a signed-in
adapter is reused; Flow's browser sign-in; sign-out; and "Open in tracker" links."""

from __future__ import annotations

import base64
import json
import shlex
import subprocess
from types import SimpleNamespace

import pytest

from tik_manager5.cli import main
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.trackers import (
    TrackerAuthError,
    entity_url,
    open_tracker,
    sign_in,
    sign_out,
)
from tik_manager5.trackers import flow as flow_module
from tik_manager5.trackers.credentials import (
    Credentials,
    forget_credentials,
    load_credentials,
    save_credentials,
)
from tik_manager5.trackers.secret_store import (
    SERVICE,
    FileStore,
    KeychainStore,
    SecretServiceStore,
    SecretStoreError,
    default_store,
    store_for,
)
from tik_manager5.trackers.sessions import SESSIONS, SessionCache

from .conftest import sync
from .fake_kitsu import LOGIN, PASSWORD
from .fake_trackers import FLOW_LOGIN, FakeFlow
from .test_sync import find


class FakeOsStore:
    """A command line secret tool: ``run`` answers like ``security`` or ``secret-tool``."""

    def __init__(self):
        self.secrets: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.stdin_commands: list[list[str]] = []
        self.argv: list[list[str]] = []  # what other processes could see

    def run(self, args, input=None, **_kwargs):  # noqa: A002 - subprocess.run's name
        self.argv.append(list(args))
        if list(args[1:]) == ["-i"]:  # ``security -i``: the command comes on stdin
            assert input.count("\n") == 1
            args, input = [args[0], *shlex.split(input)], None
            self.stdin_commands.append(args)
        self.calls.append(list(args))
        verb = args[1]
        key = args[args.index("-a") + 1] if "-a" in args else args[-1]
        if verb in ("add-generic-password", "store"):
            self.secrets[key] = args[args.index("-w") + 1] if "-w" in args else input
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if verb in ("find-generic-password", "lookup"):
            found = self.secrets.get(key)
            code = 0 if found is not None else 44
            return SimpleNamespace(returncode=code, stdout=(found or "") + "\n", stderr="")
        self.secrets.pop(key, None)
        return SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.mark.parametrize("kind", [KeychainStore, SecretServiceStore])
def test_the_os_store_keeps_the_session_and_trackers_json_only_where(kind, tracker_config):
    tool = FakeOsStore()
    store = kind(run=tool.run, which=lambda name: "/usr/bin/" + name)
    save_credentials(
        "kitsu",
        "https://k.example.com",
        login="arda",
        token="acc",
        refresh_token="ref",
        store=store,
    )
    text = tracker_config.read_text()
    assert "acc" not in text and "ref" not in text
    record = json.loads(text)["kitsu"]["https://k.example.com"]
    secret = {"store": store.name, "key": "kitsu https://k.example.com"}
    if kind is KeychainStore:
        secret["encoding"] = "base64"
    assert record == {"kind": "session", "login": "arda", "secret": secret}
    kept = tool.secrets["kitsu https://k.example.com"]
    if kind is KeychainStore:  # base64 on security's stdin, never in its arguments
        assert tool.stdin_commands and all(kept not in c for c in tool.argv)
        assert all("acc" not in " ".join(c) for c in tool.calls)
        kept = base64.b64decode(kept).decode()
    assert json.loads(kept) == {
        "token": "acc",
        "refresh_token": "ref",
    }
    assert all(SERVICE in call for call in tool.calls)

    # Loading asks the same tool (the store is named in trackers.json).
    import tik_manager5.trackers.credentials as credentials

    original = credentials.store_for
    credentials.store_for = lambda name: kind(run=tool.run)
    try:
        found = load_credentials("kitsu", "https://k.example.com")
        assert (found.token, found.refresh_token, found.store) == ("acc", "ref", store.name)
        assert found.source.startswith(f"a session kept in {store.label}")
        assert forget_credentials("kitsu", "https://k.example.com")
    finally:
        credentials.store_for = original
    assert tool.secrets == {}  # signing out empties the OS store too


def test_a_store_that_refuses_falls_back_to_the_user_only_file(tracker_config):
    def broken(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("security", 20)

    store = KeychainStore(run=broken)
    save_credentials("ftrack", "https://f.example.com", login="arda", token="key", store=store)
    ref = json.loads(tracker_config.read_text())["ftrack"]["https://f.example.com"]["secret"]
    assert ref["store"] == "file"
    assert load_credentials("ftrack", "https://f.example.com").token == "key"
    with pytest.raises(SecretStoreError):
        store.get({"key": "x"})


def test_the_store_is_picked_by_os_or_by_tik_secret_store(monkeypatch):
    monkeypatch.setenv("TIK_SECRET_STORE", "keychain")
    assert isinstance(default_store(), KeychainStore)
    monkeypatch.delenv("TIK_SECRET_STORE")
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    fallback = default_store()  # no session bus: no Secret Service, so the file, and says so
    assert isinstance(fallback, FileStore) and "readable by you only" in fallback.warning
    assert isinstance(store_for("nonsense"), FileStore)


def test_signing_in_keeps_the_session_and_renewals_never_the_password(fake, tracker_config):
    user, _port = sign_in("kitsu", fake.url, Credentials(LOGIN, PASSWORD))
    assert user.name == "Arda Kutlu"
    assert PASSWORD not in tracker_config.read_text()
    saved = load_credentials("kitsu", fake.url)
    assert saved.kind == "session" and not saved.password

    fake.tokens.clear()  # the access token expired: the refresh token renews it
    port = open_tracker("kitsu", fake.url)
    assert port.project(fake.project["id"]).name == "Sintel Shorts"
    renewed = load_credentials("kitsu", fake.url)
    assert renewed.token != saved.token  # kept again, for the next program
    assert fake.requests.count(("POST", "/api/auth/login")) == 1

    assert sign_out("kitsu", fake.url)
    assert not load_credentials("kitsu", fake.url).usable
    assert not sign_out("kitsu", fake.url)


def test_a_password_from_before_is_replaced_by_its_session_on_first_use(fake, tracker_config):
    tracker_config.parent.mkdir(parents=True)
    old = {"kitsu": {fake.url: {"login": LOGIN, "password": PASSWORD}}}
    tracker_config.write_text(json.dumps(old))
    open_tracker("kitsu", fake.url).connect()
    assert PASSWORD not in tracker_config.read_text()
    assert load_credentials("kitsu", fake.url).kind == "session"


def test_a_plain_key_from_before_moves_into_the_secret_store(tracker_config):
    tracker_config.parent.mkdir(parents=True)
    old = {"ftrack": {"https://f.example.com": {"login": "arda", "token": "key"}}}
    tracker_config.write_text(json.dumps(old))
    open_tracker("ftrack", "https://f.example.com")
    record = json.loads(tracker_config.read_text())["ftrack"]["https://f.example.com"]
    assert record["kind"] == "key" and record["secret"]["store"] == "file"
    assert load_credentials("ftrack", "https://f.example.com").token == "key"


def test_a_signed_in_adapter_is_reused_until_refused_or_stale(logged_in):
    first = open_tracker("kitsu", logged_in.url, reuse=True)
    first.projects()
    again = open_tracker("kitsu", logged_in.url, reuse=True)
    again.projects()
    assert again is first
    assert logged_in.requests.count(("GET", "/api/auth/refresh-token")) == 0
    logins = logged_in.requests.count(("POST", "/api/auth/login"))

    # Refused: dropped, the next call signs in afresh.
    logged_in.tokens.clear()
    logged_in.refresh_tokens.clear()
    with pytest.raises(TrackerAuthError):
        again.projects()
    assert len(SESSIONS) == 0
    assert open_tracker("kitsu", logged_in.url, reuse=True) is not first
    assert logged_in.requests.count(("POST", "/api/auth/login")) == logins

    now = [0.0]
    cache = SessionCache(ttl=10, clock=lambda: now[0])
    key = ("kitsu", "https://k", "arda", "session")
    cache.put(key, object())
    assert cache.get(key) is not None
    now[0] = 10.0
    assert cache.get(key) is None


@pytest.fixture
def flow():
    with FakeFlow() as server:
        yield server


def test_flow_browser_sign_in_keeps_a_refresh_token(flow, tracker_config):
    started = flow_module.web_login_start(flow.url)
    assert started.browser_url.endswith("/app_session_request/" + started.request_id)
    assert flow_module.web_login_poll(flow.url, started.request_id) is None  # not yet
    flow.approve(started.request_id)
    creds = flow_module.web_login_poll(flow.url, started.request_id)
    assert creds.login == FLOW_LOGIN and creds.kind == "session"
    user, _port = sign_in("flow", flow.url, creds)
    assert user.id == f"HumanUser:{flow.user['id']}"
    saved = load_credentials("flow", flow.url)
    assert saved.refresh_token and not saved.session_token
    # The next program signs in with the refresh token alone, as the person.
    flow.tokens.clear()
    assert open_tracker("flow", flow.url).connect().id == f"HumanUser:{flow.user['id']}"
    # A refused or expired request says so.
    again = flow_module.web_login_start(flow.url)
    flow.deny(again.request_id)
    with pytest.raises(TrackerAuthError, match="refused or has expired"):
        flow_module.web_login_poll(flow.url, again.request_id)


def test_the_sidecar_signs_in_with_the_browser_and_out(flow, tracker_config):
    rpc = Dispatcher(SidecarApi())
    started = rpc.call("tracker.web_login", {"tracker": "flow", "url": flow.url})
    poll = {"tracker": "flow", "url": flow.url, "request_id": started["request_id"]}
    assert rpc.call("tracker.web_login_poll", poll) == {"state": "pending"}
    flow.approve(started["request_id"])
    done = rpc.call("tracker.web_login_poll", poll)
    assert done["state"] == "signed_in" and done["credentials"]["kind"] == "session"
    out = rpc.call("tracker.logout", {"tracker": "flow", "url": flow.url})
    assert out["forgotten"] is True and out["credentials"]["found"] is False


def test_the_cli_signs_in_with_the_browser_and_out(flow, tracker_config, capsys, monkeypatch):
    monkeypatch.setattr("webbrowser.open", lambda url: flow.approve(url.rsplit("/", 1)[-1]))
    monkeypatch.setattr("tik_manager5.commands.tracker.WEB_POLL", 0.0)
    assert main(["tracker", "login", "--tracker", "flow", "--url", flow.url, "--web"]) == 0
    out = capsys.readouterr().out
    assert "Approve the sign-in in your browser" in out
    assert "Kept the session, never the password" in out
    assert load_credentials("flow", flow.url).kind == "session"
    assert main(["tracker", "logout", "--tracker", "flow", "--url", flow.url]) == 0
    assert "Signed out of Flow" in capsys.readouterr().out
    assert main(["tracker", "logout", "--tracker", "flow", "--url", flow.url]) == 0
    assert "There was no Flow session" in capsys.readouterr().out


def test_open_in_kitsu_links_come_from_the_links_alone(linked, logged_in):
    sync(linked)
    base = f"{logged_in.url}/productions/{logged_in.project['id']}"
    project = linked.index.records("project")[0]
    assert entity_url(linked, project.id) == [{"tracker": "kitsu", "label": "Kitsu", "url": base}]
    hero = find(linked, "Assets/Character/Hero")
    (link,) = entity_url(linked, hero.id)
    assert link["url"].startswith(f"{base}/assets/")  # the Kitsu asset the task came from
    shot = find(linked, "Shots/SQ010/SH0010")
    assert entity_url(linked, shot.id)[0]["url"].startswith(f"{base}/shots/")
    category = find(linked, "Shots/SQ010/SH0010/Animation")
    assert "/shots/tasks/" in entity_url(linked, category.id)[0]["url"]
    requests = len(logged_in.requests)
    rpc = Dispatcher(SidecarApi())
    handle = rpc.call("project.open", {"project_root": str(linked.project_root)})["handle"]
    got = rpc.call("tracker.entity_url", {"handle": handle, "record_id": shot.id})
    assert got["urls"] == entity_url(linked, shot.id)
    assert len(logged_in.requests) == requests  # no call to the tracker


def test_open_in_kitsu_follows_a_moved_record_to_its_new_parent(linked, logged_in):
    sync(linked)
    assets = find(linked, "Assets")
    task = linked.create_task(assets.id, "Extra", ["Modeling"])
    category = next(iter(linked.children(task.id)))
    assert entity_url(linked, task.id) == []  # nothing linked above it
    sequence = find(linked, "Shots/SQ010")
    assert entity_url(linked, sequence.id)
    linked.move(task.id, sequence.id)
    linked.refresh()
    assert entity_url(linked, task.id) == entity_url(linked, sequence.id)
    assert entity_url(linked, category.id) == entity_url(linked, sequence.id)


def test_open_in_kitsu_takes_a_task_page_from_its_logical_parent(linked, logged_in):
    sync(linked)
    base = f"{logged_in.url}/productions/{logged_in.project['id']}"
    hero = find(linked, "Assets/Character/Hero")  # linked to a Kitsu asset
    category = next(iter(linked.children(hero.id)))  # linked to a Kitsu task
    work = linked.create_work(category.id, "main", "maya")
    assert f"{base}/assets/tasks/" in entity_url(linked, category.id)[0]["url"]
    # Under a sequence now, the Kitsu task still opens from its asset's list: its parent
    # entity is the record right above it, never the new grandparent.
    linked.move(hero.id, find(linked, "Shots/SQ010").id)
    linked.refresh()
    (link,) = entity_url(linked, category.id)
    assert f"{base}/assets/tasks/" in link["url"] and "/shots/" not in link["url"]
    assert entity_url(linked, work.id) == [link]


def test_flow_and_ftrack_pages():
    assert (
        flow_module.entity_url("https://s.shotgrid.autodesk.com/", "12", "task", "Task:7")
        == "https://s.shotgrid.autodesk.com/detail/Task/7"
    )
    assert flow_module.entity_url("https://s.example.com", "12", "project", "") == (
        "https://s.example.com/page/project_overview?project_id=12"
    )
    ftrack = open_tracker("ftrack", "https://studio.ftrackapp.com", Credentials())
    assert ftrack.entity_url("p1", "version", "v9") == (
        "https://studio.ftrackapp.com/#itemId=projects&entityType=show&entityId=p1"
        "&slideEntityType=assetversion&slideEntityId=v9"
    )
