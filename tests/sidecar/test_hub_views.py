"""The read methods the hub's browser uses: tree, details, presence, search, path lookup."""

from __future__ import annotations

import pytest

from tik.sidecar.api import Dispatcher
from tik.sidecar.errors import InvalidParams

from ..engine.conftest import FakeSceneHandler


def test_project_tree(opened):
    c = opened["call"]
    product = c("create.product", task_id=opened["task"]["id"], name="cam", product_type="camera")
    nodes = c("project.tree")["nodes"]
    by_id = {n["id"]: n for n in nodes}
    assert [n["kind"] for n in nodes] == ["project", "folder", "folder", "task", "work", "product"]
    assert by_id[opened["shot"]["id"]] == {
        "id": opened["shot"]["id"],
        "kind": "folder",
        "parent_id": opened["seq"]["id"],
        "name": "SH010",
        "label": "SH010",
        "type": "shot",
        "status": None,
        "deleted": False,
    }
    assert by_id[opened["task"]["id"]]["type"] == "animation"
    assert by_id[opened["work"]["id"]]["type"] == "maya"
    assert by_id[product["id"]]["type"] == "camera"

    c("annotations.set", target_id=opened["shot"]["id"], field="label", value="Shot 10")
    c("annotations.set", target_id=product["id"], field="deleted", value=True)
    nodes = c("project.tree")["nodes"]
    assert {n["id"]: n["label"] for n in nodes}[opened["shot"]["id"]] == "Shot 10"
    assert product["id"] not in {n["id"] for n in nodes}
    everything = c("project.tree", include_deleted=True)["nodes"]
    assert {n["id"]: n["deleted"] for n in everything}[product["id"]] is True


def test_versions_details(api, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.version_up(work_id, FakeSceneHandler(), notes="blocking")
    v2 = engine.version_up(work_id, FakeSceneHandler(thumbnail_ok=False))
    details = c("versions.details", work_id=work_id)["versions"]
    assert [d["record"]["body"]["number"] for d in details] == [1, 2]
    first, second = details
    assert first["record"]["id"] == v1.id
    assert first["abs_path"] == str(tmp_path / v1.body["scene_path"])
    assert first["scene_exists"] is True
    assert first["thumbnail_path"] == str(tmp_path / v1.body["thumbnail"])
    assert first["published"] is False and first["deleted"] is False
    assert second["thumbnail_path"] is None

    (tmp_path / v2.body["scene_path"]).unlink()
    assert c("versions.details", work_id=work_id)["versions"][1]["scene_exists"] is False

    c("annotations.set", target_id=v2.id, field="deleted", value=True)
    assert len(c("versions.details", work_id=work_id)["versions"]) == 1
    assert len(c("versions.details", work_id=work_id, include_deleted=True)["versions"]) == 2


def test_versions_details_refuses_paths_outside_the_root(api, opened, tmp_path):
    from tik.sidecar.api import _project_file

    engine = api.project(opened["handle"]).engine
    assert _project_file(engine, "../outside.ma") is None
    assert _project_file(engine, "") is None
    assert _project_file(engine, None) is None
    inside = _project_file(engine, "a/b.ma")
    assert inside == {"abs_path": str(tmp_path / "a" / "b.ma"), "exists": False}


def test_versions_details_wrong_kind(opened):
    from tik.engine.errors import WrongKind

    with pytest.raises(WrongKind):
        opened["call"]("versions.details", work_id=opened["task"]["id"])


def test_publishes_details(api, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.version_up(work_id, FakeSceneHandler())

    def extract(directory):
        (directory / "cache.abc").write_bytes(b"abc")
        (directory / "preview.mov").write_bytes(b"mov")
        return [("cache", directory / "cache.abc"), ("preview", directory / "preview.mov")]

    pub1 = engine.publish(v1.id, "animCache", "alembic", extract, "cache")
    pub2 = engine.publish(v1.id, "animCache", "alembic", extract, "cache", inputs=[pub1.id])
    result = c("publishes.details", product_id=pub1.parent_id)
    assert result["live_id"] == pub2.id
    first, second = result["publishes"]
    assert first["record"]["id"] == pub1.id and first["is_live"] is False
    assert second["is_live"] is True
    roles = {e["role"]: e for e in first["elements"]}
    assert roles["cache"]["entry"] is True and roles["preview"]["entry"] is False
    assert roles["cache"]["exists"] is True
    assert roles["cache"]["abs_path"] == str(tmp_path / roles["cache"]["path"])
    assert roles["cache"]["size"] == 3
    assert second["inputs"] == [
        {"id": pub1.id, "number": 1, "product_id": pub1.parent_id, "product_label": "animCache"}
    ]
    assert first["thumbnail_path"] is None


def test_publishes_details_wrong_kind(opened):
    from tik.engine.errors import WrongKind

    with pytest.raises(WrongKind):
        opened["call"]("publishes.details", product_id=opened["work"]["id"])


def test_presence_who_has_open(api, rpc, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    assert c("presence.who_has_open", work_ids=[work_id]) == {"works": {work_id: []}}

    # Anil opens the work from his own engine (same backend, another actor).
    anil = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "anil"})
    anil_engine = api.project(anil["handle"]).engine
    v1 = anil_engine.version_up(work_id, FakeSceneHandler())
    anil_engine.open_presence(work_id, v1.id, dcc="maya")
    # The hub's own actor (the artist's DCC on this machine) is shown too, by default.
    mine = api.project(opened["handle"]).engine
    mine.open_presence(work_id, dcc="houdini")

    seen = c("presence.who_has_open", work_ids=[work_id])["works"][work_id]
    assert {s["user"] for s in seen} == {"anil", "arda"}
    anil_note = next(s for s in seen if s["user"] == "anil")
    assert anil_note["state"] == "assumed"  # first sight: not watched a full window yet
    assert anil_note["dcc"] == "maya"
    assert anil_note["actor"] == "anil@ws1"
    assert anil_note["beat"] == 1
    assert anil_note["version_id"] == v1.id and anil_note["version_number"] == 1
    arda_note = next(s for s in seen if s["user"] == "arda")
    assert arda_note["version_id"] is None and arda_note["version_number"] is None
    assert anil_note["since"]

    anil_engine.heartbeat(work_id)
    again = c("presence.who_has_open", work_ids=[work_id])["works"][work_id]
    assert next(s for s in again if s["user"] == "anil")["state"] == "live"

    others = c("presence.who_has_open", work_ids=[work_id], include_self=False)["works"]
    assert [s["user"] for s in others[work_id]] == ["anil"]

    anil_engine.close_presence(work_id)
    after = c("presence.who_has_open", work_ids=[work_id], include_self=False)["works"]
    assert after[work_id] == []


def test_presence_rejects_bad_ids(opened):
    with pytest.raises(InvalidParams):
        opened["call"]("presence.who_has_open", work_ids=["nope"])


def test_search_works(api, opened):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.version_up(opened["work"]["id"], FakeSceneHandler())
    other_task = c("create.task", parent_id=opened["seq"]["id"], name="layout", step="layout")
    other = c("create.work", task_id=other_task["id"], name="blockout", dcc="blender")

    by_work = c("search.works", query="MAIN")["hits"]
    assert [h["work"]["id"] for h in by_work] == [opened["work"]["id"]]
    hit = by_work[0]
    assert hit["matched"] == "work"
    assert hit["task_id"] == opened["task"]["id"]
    assert [p["label"] for p in hit["path"]] == ["Demo", "SEQ01", "SH010", "anim"]
    assert hit["latest"]["id"] == v1.id

    assert [h["matched"] for h in c("search.works", query="anim")["hits"]] == ["task"]
    by_folder = c("search.works", query="seq01")["hits"]
    assert {h["work"]["id"] for h in by_folder} == {opened["work"]["id"], other["id"]}
    assert all(h["matched"] == "folder" for h in by_folder)
    assert c("search.works", query="seq01", limit=1)["truncated"] is True
    assert c("search.works", query="blockout")["hits"][0]["latest"] is None

    c("annotations.set", target_id=opened["shot"]["id"], field="deleted", value=True)
    assert c("search.works", query="main")["hits"] == []
    with pytest.raises(InvalidParams):
        c("search.works", query="  ")


def test_context_for_path(api, opened, tmp_path):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.version_up(opened["work"]["id"], FakeSceneHandler())
    found = c("versions.context_for_path", path=str(tmp_path / v1.body["scene_path"]))
    assert found["version_id"] == v1.id and found["number"] == 1
    assert found["work_id"] == opened["work"]["id"]
    assert c("versions.context_for_path", path=str(tmp_path / "nothing.ma")) is None
    assert c("versions.context_for_path", path=str(tmp_path.parent / "outside.ma")) is None


def test_hub_methods_over_file_store(tmp_path):
    """The same calls against the default FileStore, as the real hub uses them."""
    from tik.engine import Principal
    from tik.sidecar.api import SidecarApi

    rpc = Dispatcher(SidecarApi(Principal("arda", "Arda", "user"), host="ws1"))
    handle = rpc.call("project.open", {"project_root": str(tmp_path)})["handle"]
    project = rpc.call("create.project", {"handle": handle, "name": "Demo"})
    task = rpc.call(
        "create.task",
        {"handle": handle, "parent_id": project["id"], "name": "model", "step": "model"},
    )
    rpc.call(
        "create.work", {"handle": handle, "task_id": task["id"], "name": "hero", "dcc": "maya"}
    )
    kinds = [n["kind"] for n in rpc.call("project.tree", {"handle": handle})["nodes"]]
    assert kinds == ["project", "task", "work"]
    hits = rpc.call("search.works", {"handle": handle, "query": "hero"})["hits"]
    assert len(hits) == 1
