"""structure.rename / delete / restore and subproject.set_type, as the hub calls them."""

from __future__ import annotations

import json

from tik_manager5.sidecar.api import Dispatcher


def _error(rpc: Dispatcher, method: str, params: dict) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    return json.loads(rpc.handle_bytes(body.encode()))["error"]


def _tree(c, include_deleted=False):
    return {n["id"]: n for n in c("project.tree", include_deleted=include_deleted)["nodes"]}


def test_rename_and_set_type_show_in_the_tree(opened):
    c = opened["call"]
    shot = opened["shot"]["id"]
    annotation = c("structure.rename", record_id=shot, label="SH0010")
    assert annotation["kind"] == "annotation" and annotation["parent_id"] == shot
    assert annotation["body"] == {"field": "label", "value": "SH0010", "supersedes": []}
    c("subproject.set_type", subproject_id=shot, subproject_type="asset")
    node = _tree(c)[shot]
    assert (node["name"], node["label"], node["type"]) == ("SH010", "SH0010", "asset")
    # The record never changes: the type it was made with stays in the body.
    assert c("records.get", record_id=shot)["body"]["subproject_type"] == "shot"


def test_delete_hides_the_subtree_and_restore_brings_it_back(opened):
    c = opened["call"]
    seq, shot, task = opened["seq"]["id"], opened["shot"]["id"], opened["task"]["id"]
    c("structure.delete", record_id=seq)
    tree = _tree(c)
    assert seq not in tree and shot not in tree and task not in tree
    everything = _tree(c, include_deleted=True)
    assert everything[seq]["deleted"] is True
    assert everything[shot]["deleted"] is False  # hidden only because SEQ01 is
    assert c("search.works", query="anim")["hits"] == []
    c("structure.restore", record_id=seq)
    assert task in _tree(c)
    assert c("search.works", query="anim")["hits"]


def test_errors_carry_types_a_client_can_show(rpc, opened):
    c = opened["call"]
    h = opened["handle"]
    other = c(
        "create.subproject", parent_id=opened["seq"]["id"], name="SH020", subproject_type="shot"
    )
    err = _error(rpc, "structure.rename", {"handle": h, "record_id": other["id"], "label": "sh010"})
    assert err["code"] == -32006 and err["data"]["type"] == "NameCollision"
    assert err["message"] == "there is already a subproject named 'SH010' here"
    assert err["data"]["existing_id"] == opened["shot"]["id"]

    err = _error(rpc, "structure.rename", {"handle": h, "record_id": other["id"], "label": "a/b"})
    assert err["code"] == -32007 and err["data"]["type"] == "InvalidName"

    err = _error(
        rpc,
        "create.subproject",
        {"handle": h, "parent_id": opened["seq"]["id"], "name": " ", "subproject_type": "shot"},
    )
    assert err["data"]["type"] == "InvalidName"

    c("structure.delete", record_id=opened["seq"]["id"])
    c("structure.delete", record_id=opened["shot"]["id"])
    err = _error(rpc, "structure.restore", {"handle": h, "record_id": opened["shot"]["id"]})
    assert err["code"] == -32007 and err["data"]["type"] == "ParentDeleted"

    err = _error(rpc, "structure.delete", {"handle": h, "record_id": opened["work"]["id"]})
    assert err["data"]["type"] == "WrongKind"
    err = _error(
        rpc,
        "subproject.set_type",
        {"handle": h, "subproject_id": opened["task"]["id"], "subproject_type": "asset"},
    )
    assert err["data"]["type"] == "WrongKind"
    err = _error(
        rpc,
        "subproject.set_type",
        {"handle": h, "subproject_id": opened["seq"]["id"], "subproject_type": ""},
    )
    assert err["code"] == -32602


def test_categories_are_edited_the_same_way(opened):
    c = opened["call"]
    task, animation = opened["task"]["id"], opened["category"]["id"]
    layout = c("create.category", task_id=task, name="Layout")
    c("structure.rename", record_id=animation, label="Anim")
    c("structure.delete", record_id=layout["id"])
    labels = [n["label"] for n in _tree(c).values() if n["parent_id"] == task]
    assert labels == ["Anim"]
    c("structure.restore", record_id=layout["id"])
    labels = [n["label"] for n in _tree(c).values() if n["parent_id"] == task]
    assert labels == ["Anim", "Layout"]


def test_other_clients_see_edits_through_events(api, rpc, opened, tmp_path):
    c = opened["call"]
    other = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})
    h2 = other["handle"]
    cursor = rpc.call("events.cursor", {"handle": h2})["cursor"]
    c("structure.rename", record_id=opened["shot"]["id"], label="Hero")
    c("subproject.set_type", subproject_id=opened["shot"]["id"], subproject_type="character")
    c("structure.delete", record_id=opened["task"]["id"])
    polled = rpc.call("events.poll", {"handle": h2, "after": cursor})
    targets = [e["payload"]["parent_id"] for e in polled["events"]]
    assert targets == [opened["shot"]["id"], opened["shot"]["id"], opened["task"]["id"]]
    nodes = {n["id"]: n for n in rpc.call("project.tree", {"handle": h2})["nodes"]}
    assert nodes[opened["shot"]["id"]]["label"] == "Hero"
    assert nodes[opened["shot"]["id"]]["type"] == "character"
    assert opened["task"]["id"] not in nodes


def test_annotations_set_obeys_the_same_rules(rpc, opened):
    h = opened["handle"]
    other = opened["call"](
        "create.subproject", parent_id=opened["seq"]["id"], name="SH020", subproject_type="shot"
    )
    err = _error(
        rpc,
        "annotations.set",
        {"handle": h, "target_id": other["id"], "field": "label", "value": "SH010"},
    )
    assert err["data"]["type"] == "NameCollision"


def _adam(rpc, tmp_path):
    opened = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})
    handle = opened["handle"]

    def c(method, **params):
        return rpc.call(method, {"handle": handle, **params})

    return handle, c


def test_latest_change_wins_across_clients(rpc, opened, tmp_path):
    arda = opened["call"]
    _h, adam = _adam(rpc, tmp_path)
    shot, task = opened["shot"]["id"], opened["task"]["id"]
    deleted = arda("structure.delete", record_id=task)
    restored = adam("structure.restore", record_id=task)
    assert restored["body"]["supersedes"] == [deleted["id"]]
    arda("structure.rename", record_id=shot, label="Hero")
    adam("structure.rename", record_id=shot, label="Villain")
    for c in (arda, adam):
        nodes = _tree(c)
        assert task in nodes  # adam's restore beat arda's earlier delete
        assert nodes[shot]["label"] == "Villain"  # adam's later rename beat arda's


def test_concurrent_renames_through_the_sidecar(api, rpc, opened, tmp_path, monkeypatch):
    arda = opened["call"]
    h2, adam = _adam(rpc, tmp_path)
    shot = opened["shot"]["id"]
    for handle in (opened["handle"], h2):
        monkeypatch.setattr(api.project(handle).engine.index, "refresh", lambda: None)
    a = arda("structure.rename", record_id=shot, label="Hero")
    b = adam("structure.rename", record_id=shot, label="Villain")
    assert a["body"]["supersedes"] == [] and b["body"]["supersedes"] == []
    monkeypatch.undo()
    winner, loser = sorted([a, b], key=lambda r: r["id"], reverse=True)
    for handle, c in ((opened["handle"], arda), (h2, adam)):
        index = api.project(handle).engine.index
        index.refresh()
        assert _tree(c)[shot]["label"] == winner["body"]["value"]
        assert [r.id for r in index.conflicts(shot, "label")] == [winner["id"], loser["id"]]
