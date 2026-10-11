"""works.*, work_versions.delete/restore, publish_versions.set_live/delete/restore and notes.*,
as the hub calls them."""

from __future__ import annotations

import json
from pathlib import Path

from tik_manager5.engine import Engine
from tik_manager5.sidecar.api import Dispatcher

from ..engine.conftest import FakeSceneHandler
from .conftest import ARDA


def _error(rpc: Dispatcher, method: str, params: dict) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    return json.loads(rpc.handle_bytes(body.encode()))["error"]


def _engine(api, opened) -> Engine:
    """The sidecar's own engine: what a DCC panel on this machine does in-process."""
    return api.project(opened["handle"]).engine


def _extract(directory: Path):
    (directory / "geo.abc").write_bytes(b"abc")
    return [("cache", directory / "geo.abc")]


def test_create_from_file_makes_a_work_and_v001(opened, tmp_path_factory):
    c = opened["call"]
    src = tmp_path_factory.mktemp("in") / "board.ma"
    src.write_text("scene")
    result = c(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="board",
        file_path=str(src),
        notes="from the client",
    )
    assert result["created"] is True
    work, version = result["work"], result["work_version"]
    assert work["body"] == {"name": "anim_Animation_board", "dcc": "maya"}
    assert version["parent_id"] == work["id"] and version["body"]["number"] == 1
    details = c("work_versions.details", work_id=work["id"])["work_versions"]
    assert details[0]["scene_exists"] and details[0]["notes"] == "from the client"
    assert details[0]["notes_edited"] is False
    tree = {n["id"]: n for n in c("project.tree")["nodes"]}
    assert tree[work["id"]]["type"] == "maya"
    # Again: the next work version of the same work.
    again = c(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="board",
        file_path=str(src),
    )
    assert again["created"] is False and again["work_version"]["body"]["number"] == 2


def test_create_from_file_errors_are_typed(rpc, opened, tmp_path):
    params = {
        "handle": opened["handle"],
        "category_id": opened["category"]["id"],
        "name": "x",
        "file_path": str(tmp_path / "nope.ma"),
    }
    error = _error(rpc, "works.create_from_file", params)
    assert (error["code"], error["data"]["type"]) == (-32007, "SourceFileError")
    assert "no file" in error["message"]


def test_works_rename_delete_restore(rpc, opened):
    c = opened["call"]
    work = opened["work"]["id"]
    c("works.rename", work_id=work, label="anim_main")
    node = {n["id"]: n for n in c("project.tree")["nodes"]}[work]
    assert (node["name"], node["label"]) == ("anim_Animation_main", "anim_main")
    c("works.delete", work_id=work)
    assert work not in {n["id"] for n in c("project.tree")["nodes"]}
    everything = {n["id"]: n for n in c("project.tree", include_deleted=True)["nodes"]}
    assert everything[work]["deleted"] is True
    c("works.restore", work_id=work)
    assert work in {n["id"] for n in c("project.tree")["nodes"]}
    error = _error(
        rpc,
        "works.rename",
        {"handle": opened["handle"], "work_id": opened["category"]["id"], "label": "x"},
    )
    assert error["data"]["type"] == "WrongKind"


def test_versions_notes_live_and_promoted_through_the_sidecar(api, rpc, opened):
    c = opened["call"]
    work = opened["work"]["id"]
    engine = _engine(api, opened)
    v1 = engine.new_work_version(work, FakeSceneHandler(), "first")
    v2 = engine.new_work_version(work, FakeSceneHandler(), "second")
    p1 = engine.publish(v1.id, _extract, "cache")
    p2 = engine.publish(v2.id, _extract, "cache")

    note = c("notes.add", record_id=v1.id, text="approved")
    assert note["body"] == {"field": "note", "value": "approved", "supersedes": []}
    details = {
        d["record"]["id"]: d for d in c("work_versions.details", work_id=work)["work_versions"]
    }
    assert details[v1.id]["notes"] == "approved" and details[v1.id]["notes_edited"] is True
    log = c("notes.list", record_id=v1.id)["notes"]
    assert [(n["text"], n["current"]) for n in log] == [("first", False), ("approved", True)]

    c("work_versions.delete", work_version_id=v2.id)
    ids = [d["record"]["id"] for d in c("work_versions.details", work_id=work)["work_versions"]]
    assert ids == [v1.id]
    hidden = c("work_versions.details", work_id=work, include_deleted=True)["work_versions"]
    assert [d["deleted"] for d in hidden] == [False, True]
    c("work_versions.restore", work_version_id=v2.id)

    assert c("publish_versions.details", work_id=work)["live_id"] == p2.id
    live = c("publish_versions.set_live", publish_version_id=p1.id)
    assert live["id"] == p1.id
    c("publish_versions.promote", publish_version_id=p2.id)
    shown = c("publish_versions.details", work_id=work)
    assert (shown["live_id"], shown["promoted_id"]) == (p1.id, p2.id)
    flags = {d["record"]["id"]: (d["is_live"], d["is_promoted"]) for d in shown["publish_versions"]}
    assert flags == {p1.id: (True, False), p2.id: (False, True)}

    c("publish_versions.delete", publish_version_id=p2.id)
    shown = c("publish_versions.details", work_id=work)
    assert shown["promoted_id"] is None and [
        d["record"]["id"] for d in shown["publish_versions"]
    ] == [p1.id]
    error = _error(
        rpc, "publish_versions.set_live", {"handle": opened["handle"], "publish_version_id": p2.id}
    )
    assert error["data"]["type"] == "PublishError"
    c("publish_versions.restore", publish_version_id=p2.id)
    # Kinds are checked: a work version id is not a publish version.
    error = _error(
        rpc, "publish_versions.delete", {"handle": opened["handle"], "publish_version_id": v1.id}
    )
    assert error["data"]["type"] == "WrongKind"


def test_other_clients_see_the_edits_as_events(api, rpc, opened, tmp_path_factory):
    c = opened["call"]
    cursor = c("events.cursor")["cursor"]
    src = tmp_path_factory.mktemp("in") / "ref.png"
    src.write_bytes(b"png")
    made = c(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="ref",
        file_path=str(src),
    )
    c("works.delete", work_id=made["work"]["id"])
    events = c("events.poll", after=cursor)["events"]
    kinds = [e["payload"]["kind"] for e in events]
    assert kinds == ["work", "work_version", "annotation"]
    assert made["work"]["body"]["dcc"] == "standalone"
    assert ARDA.id in made["work"]["created_by"]
