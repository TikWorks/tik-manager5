"""The ``tracker.*`` sidecar methods the hub uses, and ``project.tree``'s link badges."""

from __future__ import annotations

import pytest

from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.trackers.secret_store import FileStore

from .conftest import ARDA
from .fake_kitsu import LOGIN, PASSWORD


@pytest.fixture
def rpc():
    return Dispatcher(SidecarApi(ARDA, host="ws1"))


@pytest.fixture
def handle(rpc, root):
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    rpc.call("create.project", {"handle": handle, "name": "Sintel"})
    return handle


def _error(rpc, method, params):
    response = rpc.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    return response["error"]


def test_hub_journey(rpc, handle, fake, tracker_config):
    status = rpc.call("tracker.status", {"handle": handle})
    assert status == {
        "trackers": [
            {"name": "kitsu", "label": "Kitsu"},
            {"name": "ftrack", "label": "ftrack"},
            {"name": "flow", "label": "Flow"},
        ],
        "links": [],
    }
    found = rpc.call("tracker.credentials", {"url": fake.url})
    assert found["found"] is False and found["config_path"] == str(tracker_config)

    error = _error(rpc, "tracker.login", {"url": fake.url, "login": LOGIN, "password": "x"})
    assert error["code"] == codes.TRACKER_AUTH
    assert error["data"]["type"] == "TrackerAuthError"
    logged = rpc.call("tracker.login", {"url": fake.url, "login": LOGIN, "password": PASSWORD})
    assert logged["user"]["name"] == "Arda Kutlu"
    assert logged["credentials"] == {
        "found": True,
        "login": LOGIN,
        "kind": "session",  # the session it opened, never the password (TM5-146)
        "source": f"a session kept in trackers.json, readable by you only ({tracker_config})",
        "store": "file",
        "config_path": str(tracker_config),
        "secret_store": FileStore.warning,
    }
    assert PASSWORD not in tracker_config.read_text()
    projects = rpc.call("tracker.projects", {"url": fake.url})["projects"]
    sintel = next(p for p in projects if p["name"] == "Sintel Shorts")

    error = _error(
        rpc,
        "tracker.link",
        {"handle": handle, "url": fake.url, "project_id": sintel["id"], "publish_status": "Nope"},
    )
    assert error["code"] == codes.TRACKER_ERROR and "no status 'Nope'" in error["message"]
    linked = rpc.call(
        "tracker.link",
        {"handle": handle, "url": fake.url, "project_id": sintel["id"], "publish_status": "wfa"},
    )
    assert linked["link"] == {
        "tracker": "kitsu",
        "url": fake.url,
        "project_id": sintel["id"],
        "project_name": "Sintel Shorts",
        "push_on_publish": True,
        "publish_status": "Waiting For Approval",
        "drives_structure": False,
    }
    assert rpc.call("tracker.statuses", {"handle": handle})["statuses"][0] == "Todo"

    preview = rpc.call("tracker.sync", {"handle": handle})
    assert preview["dry_run"] is True and preview["counts"]["create"] == 27
    assert preview["changes"][0] == {
        "op": "create",
        "kind": "subproject",
        "entity": "root",
        "tracker_id": "assets",
        "name": "Assets",
        "path": "Assets",
        "detail": "New asset subproject to hold Kitsu's assets",
        "record_id": None,
        "metadata": {},
    }
    assert [f["code"] for f in preview["findings"]] == ["canceled"]
    nodes = rpc.call("project.tree", {"handle": handle})["nodes"]
    assert [n["kind"] for n in nodes] == ["project"]
    assert nodes[0]["trackers"] == [
        {
            "tracker": "kitsu",
            "label": "Kitsu",
            "entity": "project",
            "id": sintel["id"],
            "name": "Sintel Shorts",
            "drives_structure": False,
        }
    ]

    applied = rpc.call("tracker.sync", {"handle": handle, "dry_run": False})
    assert (applied["dry_run"], applied["applied"], applied["failed"]) == (False, 32, [])
    nodes = rpc.call("project.tree", {"handle": handle})["nodes"]
    hero = next(n for n in nodes if n["label"] == "Hero")
    assert hero["trackers"] == [
        {
            "tracker": "kitsu",
            "label": "Kitsu",
            "entity": "asset",
            "id": fake.find("Hero")["id"],
            "name": "Hero",
        }
    ]
    status = rpc.call("tracker.status", {"handle": handle})
    (link,) = status["links"]
    assert link["linked"] == {"subproject": 5, "task": 8, "category": 12}
    assert link["credentials"]["login"] == LOGIN
    assert PASSWORD not in str(link)
    assert rpc.call("tracker.push", {"handle": handle}) == {"outcomes": []}

    rpc.call("tracker.unlink", {"handle": handle})
    error = _error(rpc, "tracker.sync", {"handle": handle})
    assert error["code"] == codes.TRACKER_ERROR and error["data"]["type"] == "TrackerNotLinked"


def test_server_down_is_retryable(rpc, closed_port):
    url = f"http://127.0.0.1:{closed_port}"
    error = _error(rpc, "tracker.login", {"url": url, "login": LOGIN, "password": PASSWORD})
    assert error["code"] == codes.TRACKER_UNAVAILABLE
    assert error["data"] == {"type": "TrackerUnavailable", "retryable": True}


def test_auto_sync_and_findings(rpc, handle, fake):
    assert rpc.call("tracker.auto_sync", {"handle": handle})["state"] == "not_linked"
    rpc.call("tracker.login", {"url": fake.url, "login": LOGIN, "password": PASSWORD})
    sintel = next(
        p
        for p in rpc.call("tracker.projects", {"url": fake.url})["projects"]
        if p["name"] == "Sintel Shorts"
    )
    rpc.call("tracker.link", {"handle": handle, "url": fake.url, "project_id": sintel["id"]})

    first = rpc.call("tracker.auto_sync", {"handle": handle})
    assert first["state"] == "synced" and first["counts"]["create"] == 27
    assert first["last"]["number"] == 1 and first["last"]["host"] == "ws1"
    assert rpc.call("tracker.auto_sync", {"handle": handle})["state"] == "up_to_date"

    fake.cancel(fake.find("Sword")["id"])
    found = rpc.call("tracker.auto_sync", {"handle": handle})
    (finding,) = [f for f in found["findings"] if f["action"]]
    assert finding["code"] == "canceled"
    done = rpc.call(
        "tracker.resolve_finding",
        {
            "handle": handle,
            "record_id": finding["record_id"],
            "action": "hide",
            "reason": "canceled",
        },
    )
    assert done == {"done": "hide"}
    labels = [n["label"] for n in rpc.call("project.tree", {"handle": handle})["nodes"]]
    assert "Sword" not in labels
    rpc.call(
        "tracker.resolve_finding",
        {"handle": handle, "record_id": finding["record_id"], "action": "restore"},
    )
    labels = [n["label"] for n in rpc.call("project.tree", {"handle": handle})["nodes"]]
    assert "Sword" in labels

    fake.fail_with(503)
    offline = rpc.call("tracker.auto_sync", {"handle": handle})
    assert offline["state"] == "offline" and offline["offline_since"]
    statuses = rpc.call("tracker.statuses", {"handle": handle})
    assert statuses["offline"] is True and statuses["statuses"] == offline["statuses"]


def test_sync_asks_the_tracker_for_people_outside_the_project_lock(
    rpc, handle, fake, tracker_config, monkeypatch
):
    from tik_manager5.trackers.kitsu import KitsuTracker

    rpc.call("tracker.login", {"url": fake.url, "login": LOGIN, "password": PASSWORD})
    projects = rpc.call("tracker.projects", {"url": fake.url})["projects"]
    sintel = next(p for p in projects if p["name"] == "Sintel Shorts")
    rpc.call("tracker.link", {"handle": handle, "url": fake.url, "project_id": sintel["id"]})
    project = rpc.api.project(handle)
    record = project.engine.index.records("project")[0]
    bot = next(p for p in fake.data["persons"] if p.get("is_bot"))
    project.engine.create_principal(record.id, "mira", "user", bot["email"])
    held = []
    person_id = KitsuTracker.person_id

    def watched(self, email):
        held.append(project.lock._is_owned())
        return person_id(self, email)

    monkeypatch.setattr(KitsuTracker, "person_id", watched)
    assert rpc.call("tracker.sync", {"handle": handle})["dry_run"] is True
    assert held == []  # a preview never asks
    applied = rpc.call("tracker.sync", {"handle": handle, "dry_run": False})
    assert applied["people"] == 1
    assert held == [False]


def test_sync_maps_a_person_added_on_another_machine(rpc, handle, fake, root, tracker_config):
    from tik_manager5.core.annotations import tracker_field
    from tik_manager5.engine import Engine

    rpc.call("tracker.login", {"url": fake.url, "login": LOGIN, "password": PASSWORD})
    projects = rpc.call("tracker.projects", {"url": fake.url})["projects"]
    sintel = next(p for p in projects if p["name"] == "Sintel Shorts")
    rpc.call("tracker.link", {"handle": handle, "url": fake.url, "project_id": sintel["id"]})
    project = rpc.api.project(handle)
    record = project.engine.index.records("project")[0]
    bot = next(p for p in fake.data["persons"] if p.get("is_bot"))
    mira = Engine.open(root, ARDA, host="ws2").create_principal(
        record.id, "mira", "user", bot["email"]
    )
    applied = rpc.call("tracker.sync", {"handle": handle, "dry_run": False})
    assert applied["people"] == 1
    project.engine.refresh()
    assert project.engine.index.value(mira.id, tracker_field("kitsu"))["person_id"] == bot["id"]
