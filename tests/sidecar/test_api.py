"""The transport-free dispatch layer, against an Engine over MemoryStore or FileStore."""

from __future__ import annotations

import json

import pytest

from tik_manager5.core.errors import IncrementVersionRequired, PermissionDenied
from tik_manager5.core.ids import new_id
from tik_manager5.engine import Principal
from tik_manager5.engine.errors import Omitted, StructureLocked
from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.api import REGISTRY, Dispatcher, Method, SidecarApi
from tik_manager5.sidecar.errors import InvalidParams, MethodNotFound, UnknownHandle, error_for

from ..engine.conftest import FakeSceneHandler


def _req(method, params=None, id=1):
    msg = {"jsonrpc": "2.0", "method": method, "id": id}
    if params is not None:
        msg["params"] = params
    return msg


# engine.* ----------------------------------------------------------------------
def test_hello(rpc):
    hello = rpc.call("engine.hello")
    assert hello["protocol_version"] == 2
    assert hello["principal"] == {"id": "arda", "name": "Arda", "type": "user"}
    methods = hello["capabilities"]["methods"]
    for name in (
        "project.open",
        "records.children",
        "work_versions.list",
        "publishes.of_work",
        "publish_versions.resolve",
        "publish_versions.promote",
        "create.subproject",
        "create.category",
        "annotations.set",
        "events.poll",
    ):
        assert name in methods
    assert "work_versions.new_work_version" not in methods
    assert "work_versions.new_work_version" in hello["capabilities"]["in_process_only"]
    assert "publish_versions.publish" in hello["capabilities"]["in_process_only"]


def test_describe_covers_every_method(rpc):
    described = {m["name"]: m for m in rpc.call("engine.describe")["methods"]}
    assert set(described) == set(REGISTRY)
    params = {p["name"]: p for p in described["annotations.set"]["params"]}
    assert params["field"]["enum"] == [
        "category_order",
        "deleted",
        "label",
        "note",
        "parent",
        "relay",
        "resolved",
        "status",
        "subproject_type",
        "sync_request",
        "tag",
        "task_status",
    ]
    json.dumps(described)  # JSON-serializable


def test_every_method_is_documented():
    from pathlib import Path

    doc = (
        Path(__file__).parents[2] / "docs" / "source" / "developers_guide" / "sidecar_protocol.md"
    ).read_text(encoding="utf-8")
    missing = [name for name in REGISTRY if f"`{name}`" not in doc]
    assert not missing


def test_shutdown_calls_hook(api, rpc):
    called = []
    api.on_shutdown = lambda: called.append(True)
    assert rpc.call("engine.shutdown") == {"shutting_down": True}
    assert called == [True]


# Flow ----------------------------------------------------------------------------
def test_open_project_lists_roots_and_handles(rpc, tmp_path, opened):
    again = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})
    assert again["handle"] != opened["handle"]
    assert again["actor"] == "adam@ws1"
    assert again["principal"]["id"] == "adam"
    assert [p["id"] for p in again["projects"]] == [opened["project"]["id"]]
    handles = {p["handle"] for p in rpc.call("project.list")["projects"]}
    assert handles == {opened["handle"], again["handle"]}
    assert rpc.call("project.close", {"handle": again["handle"]}) == {"closed": True}
    assert rpc.call("project.close", {"handle": again["handle"]}) == {"closed": False}
    with pytest.raises(UnknownHandle):
        rpc.call("records.get", {"handle": again["handle"], "record_id": opened["work"]["id"]})


def test_open_missing_root(rpc, tmp_path):
    response = rpc.handle(_req("project.open", {"project_root": str(tmp_path / "nope")}))
    assert response["error"]["code"] == codes.INVALID_PARAMS
    assert response["error"]["data"]["type"] == "ProjectRootNotFound"


def test_records_queries(opened):
    c = opened["call"]
    assert c("records.get", record_id=opened["task"]["id"]) == opened["task"]
    roots = c("records.children", parent_id=None)["records"]
    assert [r["id"] for r in roots] == [opened["project"]["id"]]
    kids = c("records.children", parent_id=opened["project"]["id"])["records"]
    assert [r["body"]["name"] for r in kids] == ["SEQ01"]
    assert c("records.children", parent_id=opened["seq"]["id"], kind="task")["records"] == []
    assert c("records.label", record_id=opened["shot"]["id"]) == {"label": "SH010"}

    note = c("annotations.set", target_id=opened["shot"]["id"], field="label", value="Shot 10")
    assert note["kind"] == "annotation" and note["parent_id"] == opened["shot"]["id"]
    c("annotations.set", target_id=opened["shot"]["id"], field="status", value="wip")
    c("annotations.set", target_id=opened["shot"]["id"], field="tag", value=["hero", "fx"])
    assert c("records.label", record_id=opened["shot"]["id"]) == {"label": "Shot 10"}
    states = c("records.state", record_ids=[opened["shot"]["id"], opened["seq"]["id"]])["states"]
    assert states[opened["shot"]["id"]] == {
        "label": "Shot 10",
        "status": "wip",
        "tags": ["fx", "hero"],
        "deleted": False,
    }
    assert states[opened["seq"]["id"]]["label"] == "SEQ01"
    notes = c("annotations.list", target_id=opened["shot"]["id"], field="label")["records"]
    assert [n["body"]["value"] for n in notes] == ["Shot 10"]

    found = c("records.search", query="shot 1")
    assert [r["id"] for r in found["records"]] == [opened["shot"]["id"]]
    assert not found["truncated"]
    assert c("records.search", kind="work")["records"][0]["id"] == opened["work"]["id"]
    under = c("records.search", under_id=opened["shot"]["id"])["records"]
    assert {r["kind"] for r in under} == {"subproject", "task", "category", "work"}
    assert c("records.search", limit=1)["truncated"] is True

    c("annotations.set", target_id=opened["seq"]["id"], field="deleted", value=True)
    assert c("records.children", parent_id=opened["project"]["id"])["records"] == []
    assert (
        len(
            c("records.children", parent_id=opened["project"]["id"], include_deleted=True)[
                "records"
            ]
        )
        == 1
    )
    assert c("records.search", query="SEQ01")["records"] == []


def test_work_versions_and_publish_versions(api, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    assert c("work_versions.list", work_id=work_id) == {"records": []}
    assert c("work_versions.latest", work_id=work_id) is None
    assert c("publishes.of_work", work_id=work_id) is None

    # Scene-writing calls happen in-process (the DCC); the hub only reads.
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(work_id, FakeSceneHandler())
    v2 = engine.new_work_version(work_id, FakeSceneHandler())
    listed = c("work_versions.list", work_id=work_id)["records"]
    assert [v["body"]["number"] for v in listed] == [1, 2]
    assert c("work_versions.latest", work_id=work_id)["id"] == v2.id
    opened_v1 = c("work_versions.open", work_version_id=v1.id)
    assert opened_v1["number"] == 1 and opened_v1["work_version_id"] == v1.id
    assert opened_v1["abs_path"] == str(tmp_path / v1.body["scene_path"])
    assert c("work_versions.abandoned_claims", work_id=work_id) == {"claims": []}
    assert c("work_versions.abandoned_claims", stale_after_seconds=0) == {"claims": []}

    def extract(directory):
        (directory / "cache.abc").write_bytes(b"abc")
        return [("cache", directory / "cache.abc")]

    pub = engine.publish(v1.id, extract, "cache")
    publish_id = pub.parent_id
    publish = c("publishes.of_work", work_id=work_id)
    assert publish["id"] == publish_id and publish["kind"] == "publish"
    assert publish["body"]["name"] == opened["work"]["body"]["name"]
    assert c("publish_versions.list", publish_id=publish_id)["records"][0]["id"] == pub.id
    assert c("publish_versions.resolve", publish_id=publish_id)["id"] == pub.id
    assert c("publish_versions.resolve", publish_id=publish_id, pinned_number=1)["id"] == pub.id
    assert c("publish_versions.resolve", publish_id=publish_id, via="promoted") is None
    assert c("publish_versions.verify", publish_version_id=pub.id) == {"ok": True, "problems": []}

    consumer = engine.new_work_version(work_id, FakeSceneHandler(stamps=[pub.id]))
    consumers = c("publish_versions.consumers_of", publish_version_id=pub.id)["records"]
    assert [r["id"] for r in consumers] == [consumer.id]
    inputs = c("publish_versions.inputs_of", record_id=consumer.id)["records"]
    assert [r["id"] for r in inputs] == [pub.id]
    assert c("publish_versions.out_of_date", record_id=consumer.id) == {"items": []}
    pub2 = engine.publish(v2.id, extract, "cache")
    stale = c("publish_versions.out_of_date", record_id=consumer.id)["items"]
    assert stale == [{"input": pub.to_dict(), "current": pub2.to_dict()}]

    # Promote is independent of live: v001 promoted while v002 is live.
    assert c("publish_versions.promote", publish_version_id=pub.id)["id"] == pub.id
    promoted = c("publish_versions.resolve", publish_id=publish_id, via="promoted")
    assert promoted["id"] == pub.id
    assert c("publish_versions.resolve", publish_id=publish_id)["id"] == pub2.id

    from tik_manager5.engine.protect import unprotect

    unprotect(tmp_path / pub.body["elements"][0]["path"])  # read-only (TM5-125)
    (tmp_path / pub.body["elements"][0]["path"]).write_bytes(b"tampered")
    verified = c("publish_versions.verify", publish_version_id=pub.id)
    assert verified["ok"] is False and verified["problems"]


def test_create_task_with_categories_and_create_category(opened, rpc):
    c = opened["call"]
    task = c("create.task", parent_id=opened["shot"]["id"], name="model", categories=["Model"])
    layout = c("create.category", task_id=task["id"], name="Rig")
    kids = c("records.children", parent_id=task["id"], kind="category")["records"]
    assert [k["body"]["name"] for k in kids] == ["Model", "Rig"]
    assert layout["kind"] == "category" and layout["parent_id"] == task["id"]
    work = c("create.work", category_id=layout["id"], name="", dcc="maya")
    assert work["body"]["name"] == "model_Rig"
    bad = rpc.handle(
        _req(
            "create.task",
            {
                "handle": opened["handle"],
                "parent_id": opened["shot"]["id"],
                "name": "x",
                "categories": [1],
            },
        )
    )
    assert bad["error"]["code"] == codes.INVALID_PARAMS


# Events --------------------------------------------------------------------------
def test_events_poll(opened):
    c = opened["call"]
    first = c("events.poll", after=None)
    assert len(first["events"]) == 6 and first["more"] is False
    assert {e["type"] for e in first["events"]} == {"record.created"}
    assert first["cursor"] == {"arda@ws1": 6}
    assert c("events.poll", after=first["cursor"]) == {
        "events": [],
        "cursor": first["cursor"],
        "more": False,
    }
    assert c("events.cursor") == {"cursor": first["cursor"]}

    rec = c("annotations.set", target_id=opened["work"]["id"], field="note", value="hi")
    new = c("events.poll", after=first["cursor"])
    assert [e["record_id"] for e in new["events"]] == [rec["id"]]
    assert new["events"][0]["payload"] == {"kind": "annotation", "parent_id": opened["work"]["id"]}

    page = c("events.poll", after={}, limit=2)
    assert page["more"] is True and page["cursor"] == {"arda@ws1": 2}


def test_events_poll_sees_other_writers(rpc, api, tmp_path, opened):
    other = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})
    tip = opened["call"]("events.cursor")["cursor"]
    rec = rpc.call(
        "create.task",
        {"handle": other["handle"], "parent_id": opened["shot"]["id"], "name": "lay"},
    )
    polled = opened["call"]("events.poll", after=tip, wait_ms=2000)
    assert [(e["actor"], e["record_id"]) for e in polled["events"]] == [("adam@ws1", rec["id"])]
    kids = opened["call"]("records.children", parent_id=opened["shot"]["id"])["records"]
    assert rec["id"] in {k["id"] for k in kids}


def test_events_poll_wait_times_out(opened):
    tip = opened["call"]("events.cursor")["cursor"]
    assert opened["call"]("events.poll", after=tip, wait_ms=50)["events"] == []


# Errors --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "params, fragment",
    [
        ({}, "needs param 'handle'"),
        ({"handle": "x", "record_id": "not-an-id"}, "UUIDv7"),
        ({"handle": "x", "record_id": new_id(), "extra": 1}, "unknown params"),
        ({"handle": 5, "record_id": new_id()}, "type string"),
    ],
)
def test_invalid_params(rpc, params, fragment):
    response = rpc.handle(_req("records.get", params))
    assert response["error"]["code"] == codes.INVALID_PARAMS
    assert fragment in response["error"]["message"]
    assert response["error"]["data"]["type"] == "InvalidParams"


def test_positional_params_rejected(rpc):
    response = rpc.handle(_req("engine.ping", ["a"]))
    assert response["error"]["code"] == codes.INVALID_PARAMS


def test_bad_enum_and_values(opened, rpc):
    base = {"handle": opened["handle"], "target_id": opened["work"]["id"]}
    bad_field = rpc.handle(_req("annotations.set", {**base, "field": "color", "value": "x"}))
    assert bad_field["error"]["code"] == codes.INVALID_PARAMS
    bad_value = rpc.handle(_req("annotations.set", {**base, "field": "deleted", "value": "yes"}))
    assert bad_value["error"]["code"] == codes.INVALID_PARAMS
    assert bad_value["error"]["data"]["type"] == "ValueError"
    bad_limit = rpc.handle(_req("events.poll", {"handle": opened["handle"], "limit": 0}))
    assert bad_limit["error"]["code"] == codes.INVALID_PARAMS
    bad_cursor = rpc.handle(_req("events.poll", {"handle": opened["handle"], "after": {"a": -1}}))
    assert bad_cursor["error"]["code"] == codes.INVALID_PARAMS


def test_protocol_errors(rpc):
    assert rpc.handle(_req("nope.nothing"))["error"]["code"] == codes.METHOD_NOT_FOUND
    assert json.loads(rpc.handle_bytes(b"{nope"))["error"]["code"] == codes.PARSE_ERROR
    assert rpc.handle({"method": "engine.ping", "id": 1})["error"]["code"] == codes.INVALID_REQUEST
    assert rpc.handle([])["error"]["code"] == codes.INVALID_REQUEST
    assert rpc.handle(3)["error"]["code"] == codes.INVALID_REQUEST
    bad_id = {"jsonrpc": "2.0", "method": "engine.ping", "id": {"x": 1}}
    assert rpc.handle(bad_id)["error"]["code"] == codes.INVALID_REQUEST


def test_batch_and_notifications(rpc):
    out = rpc.handle(
        [
            _req("engine.ping", id="a"),
            {"jsonrpc": "2.0", "method": "engine.ping"},
            _req("missing.method", id=7),
        ]
    )
    assert [r["id"] for r in out] == ["a", 7]
    assert out[0]["result"] == {"pong": True}
    assert rpc.handle({"jsonrpc": "2.0", "method": "engine.ping"}) is None
    assert rpc.handle_bytes(b'{"jsonrpc": "2.0", "method": "nothing"}') is None


def test_engine_errors_are_mapped(opened, rpc):
    missing = rpc.handle(_req("records.get", {"handle": opened["handle"], "record_id": new_id()}))
    assert missing["error"]["code"] == codes.RECORD_NOT_FOUND
    assert missing["error"]["data"]["type"] == "RecordNotFound"
    wrong = rpc.handle(
        _req("work_versions.list", {"handle": opened["handle"], "work_id": opened["task"]["id"]})
    )
    assert wrong["error"]["code"] == codes.INVALID_VALUE
    assert wrong["error"]["data"]["type"] == "WrongKind"
    clash = rpc.handle(
        _req(
            "create.subproject",
            {
                "handle": opened["handle"],
                "parent_id": opened["project"]["id"],
                "name": "seq01",
                "subproject_type": "sequence",
            },
        )
    )
    assert clash["error"]["code"] == codes.NAME_COLLISION
    assert clash["error"]["data"]["type"] == "NameCollision"
    assert clash["error"]["data"]["existing"] == "SEQ01"
    unknown = rpc.handle(_req("records.get", {"handle": "p-missing", "record_id": new_id()}))
    assert unknown["error"]["code"] == codes.UNKNOWN_HANDLE


def test_permission_denied_through_grants(rpc, tmp_path, opened):
    guest = rpc.call(
        "project.open",
        {
            "project_root": str(tmp_path),
            "principal": {"id": "vendor", "name": "Vendor", "type": "external"},
            "policy": "grants",
        },
    )
    response = rpc.handle(
        _req("records.get", {"handle": guest["handle"], "record_id": opened["shot"]["id"]})
    )
    assert response["error"]["code"] == codes.PERMISSION_DENIED
    assert response["error"]["data"]["type"] == "PermissionDenied"
    assert "vendor" in response["error"]["message"].lower()
    found = rpc.call("records.search", {"handle": guest["handle"]})
    assert found["records"] == []


def test_invalid_principal(rpc, tmp_path):
    for principal in ({"id": "x", "type": "robot"}, {"id": "x", "role": "admin"}, 5):
        response = rpc.handle(
            _req("project.open", {"project_root": str(tmp_path), "principal": principal})
        )
        assert response["error"]["code"] == codes.INVALID_PARAMS


def test_permission_and_increment_version_are_distinguishable():
    denied = error_for(PermissionDenied("no"))
    frozen = error_for(IncrementVersionRequired("frozen by a publish"))
    assert denied["code"] == codes.PERMISSION_DENIED
    assert frozen["code"] == codes.INCREMENT_VERSION_REQUIRED
    assert denied["code"] != frozen["code"]
    assert frozen["data"] == {"type": "IncrementVersionRequired", "reason": "frozen by a publish"}


def test_omitted_and_structure_locked_carry_their_record_and_tracker():
    omitted = error_for(Omitted("revive it first", "rec123"))
    locked = error_for(StructureLocked("managed by Kitsu", "kitsu"))
    assert omitted["code"] == locked["code"] == codes.PERMISSION_DENIED
    assert omitted["data"] == {"type": "Omitted", "record_id": "rec123"}
    assert locked["data"] == {"type": "StructureLocked", "tracker": "kitsu"}


def test_internal_errors_do_not_leak(api, caplog):
    def boom(api, params):
        raise RuntimeError("secret path /home/x/.tik")

    rpc = Dispatcher(api, {"t.boom": Method("t.boom", boom, (), "null", "")})
    response = rpc.handle(_req("t.boom"))
    error = response["error"]
    assert error["code"] == codes.INTERNAL_ERROR
    assert "secret" not in json.dumps(error)
    assert "Traceback" not in json.dumps(error)
    assert error["data"]["type"] == "InternalError"
    assert error["data"]["incident"] in caplog.text
    assert "secret path" in caplog.text


def test_dispatcher_call_raises(rpc):
    with pytest.raises(MethodNotFound):
        rpc.call("nope")
    with pytest.raises(InvalidParams):
        rpc.call("records.get", {})


# FileStore -----------------------------------------------------------------------
def test_file_store_default(tmp_path):
    api = SidecarApi(Principal("arda"), host="ws1")
    rpc = Dispatcher(api)
    opened = rpc.call("project.open", {"project_root": str(tmp_path)})
    assert opened["metadata_root"] == str(tmp_path / ".tik")
    h = opened["handle"]
    project = rpc.call("create.project", {"handle": h, "name": "Demo"})
    subproject = rpc.call(
        "create.subproject",
        {"handle": h, "parent_id": project["id"], "name": "Assets", "subproject_type": "asset"},
    )
    assert (tmp_path / ".tik" / "records").is_dir()
    # A second handle (another process would do the same) reads what the first wrote.
    other = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})
    kids = rpc.call("records.children", {"handle": other["handle"], "parent_id": project["id"]})
    assert [k["id"] for k in kids["records"]] == [subproject["id"]]
    polled = rpc.call("events.poll", {"handle": other["handle"]})
    assert [e["actor"] for e in polled["events"]] == ["arda@ws1", "arda@ws1"]


def test_events_poll_reads_the_logs_outside_the_project_lock(api, opened, monkeypatch):
    """An idle long poll holds the project lock only to absorb what it found."""
    from .test_hub_views import _lock_free

    project = api.project(opened["handle"])
    store = project.engine.store
    tip = opened["call"]("events.cursor")["cursor"]
    lock_free, real = [], store.read_events

    def read(after=None):
        lock_free.append(_lock_free(project.lock))
        return real(after)

    monkeypatch.setattr(store, "read_events", read)
    assert opened["call"]("events.poll", after=tip)["events"] == []
    assert lock_free == [True]


def test_events_cursor_reads_past_the_index_only(rpc, api, tmp_path, opened, monkeypatch):
    """events.cursor catches the index up instead of re-reading every log from the start,
    and still ends at another writer's newest event."""
    other = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})
    rpc.call(
        "create.task", {"handle": other["handle"], "parent_id": opened["shot"]["id"], "name": "x"}
    )
    store = api.project(opened["handle"]).engine.store
    expected: dict[str, int] = {}
    for event in store.read_events():
        expected[event.actor] = max(expected.get(event.actor, 0), event.seq)
    asked, real = [], store.read_events
    monkeypatch.setattr(store, "read_events", lambda after=None: asked.append(after) or real(after))
    assert opened["call"]("events.cursor") == {"cursor": expected}
    assert "adam@ws1" in expected and asked and all(asked)


def test_events_cursor_from_a_local_cache(tmp_path):
    """With the index in a Local Cache, events.cursor is its marks after a refresh."""
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi

    from .conftest import ARDA

    root = tmp_path / "show"
    root.mkdir()
    mine = Dispatcher(SidecarApi(ARDA, host="ws1", cache_dir=tmp_path / "caches"))
    handle = mine.call("project.open", {"project_root": str(root)})["handle"]
    project = mine.call("create.project", {"handle": handle, "name": "Show"})
    theirs = Dispatcher(SidecarApi(Principal("adam"), host="ws2"))
    other = theirs.call("project.open", {"project_root": str(root)})["handle"]
    theirs.call(
        "create.subproject",
        {"handle": other, "parent_id": project["id"], "name": "SEQ", "subproject_type": "sequence"},
    )
    store = mine.api.project(handle).engine.store
    expected: dict[str, int] = {}
    for event in store.read_events():
        expected[event.actor] = max(expected.get(event.actor, 0), event.seq)
    assert set(expected) == {"arda@ws1", "adam@ws2"}
    assert mine.call("events.cursor", {"handle": handle}) == {"cursor": expected}
    mine.call("project.close", {"handle": handle})
    theirs.call("project.close", {"handle": other})
