"""conflicts.list / conflicts.resolve and the conflict fields on the hub views."""

from __future__ import annotations

import json

import pytest

from tik_manager5.engine.errors import NotConflicted
from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.errors import InvalidParams, error_for


@pytest.fixture
def two(api, rpc, tmp_path, opened, monkeypatch):
    """Arda's handle (``opened``) and Anil's on the same project, and a way to make both
    write without seeing each other's change (a sync lag)."""
    anil_handle = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "anil"})[
        "handle"
    ]

    def anil(method, **params):
        return rpc.call(method, {"handle": anil_handle, **params})

    engines = [api.project(opened["handle"]).engine, api.project(anil_handle).engine]

    def concurrently(write_arda, write_anil):
        for eng in engines:
            eng.refresh()
        with monkeypatch.context() as m:
            for eng in engines:
                m.setattr(eng.ctx.index, "refresh", lambda: None)
            a = write_arda(opened["call"])
            b = write_anil(anil)
        return a, b

    return {"arda": opened["call"], "anil": anil, "concurrently": concurrently}


def test_list_and_resolve_a_rename_conflict(opened, two):
    arda, anil = two["arda"], two["anil"]
    shot, project = opened["shot"]["id"], opened["project"]["id"]
    a, b = two["concurrently"](
        lambda c: c("structure.rename", record_id=shot, label="Hero"),
        lambda c: c("structure.rename", record_id=shot, label="Villain"),
    )
    winner, loser = sorted([a, b], key=lambda r: r["id"], reverse=True)

    (conflict,) = arda("conflicts.list")["conflicts"]
    assert conflict["target_id"] == shot and conflict["field"] == "label"
    assert conflict["kind"] == "subproject" and conflict["key"] is None
    assert conflict["path"] == ["Demo", "SEQ01", winner["body"]["value"]]
    assert conflict["shown_id"] == winner["id"]
    assert [(v["annotation_id"], v["shown"]) for v in conflict["values"]] == [
        (winner["id"], True),
        (loser["id"], False),
    ]
    assert {v["by"]: v["value"] for v in conflict["values"]} == {
        "arda": "Hero",
        "anil": "Villain",
    }
    assert conflict["text"].startswith(
        "Renamed to “Villain” by anil and to “Hero” by arda at the same time; showing"
    )
    json.dumps(conflict)
    assert arda("conflicts.list", record_id=shot)["conflicts"] == [conflict]
    assert arda("conflicts.list", record_id=project, subtree=True)["conflicts"] == [conflict]
    assert arda("conflicts.list", record_id=project)["conflicts"] == []

    # The hub's tree badges it; nothing else is conflicted.
    nodes = {n["id"]: n for n in arda("project.tree")["nodes"]}
    assert nodes[shot]["conflicts"] == ["label"]
    assert all(n["conflicts"] == [] for i, n in nodes.items() if i != shot)

    # Anil keeps arda's value: one annotation superseding both, no conflict left.
    chosen = next(v for v in conflict["values"] if v["by"] == "arda")
    settled = anil(
        "conflicts.resolve", target_id=shot, field="label", annotation_id=chosen["annotation_id"]
    )
    assert settled["body"]["value"] == "Hero"
    assert settled["body"]["supersedes"] == sorted([a["id"], b["id"]])
    assert arda("conflicts.list")["conflicts"] == []
    assert arda("records.label", record_id=shot)["label"] == "Hero"
    assert {n["id"]: n for n in arda("project.tree")["nodes"]}[shot]["conflicts"] == []

    # Resolving again is a typed refusal.
    with pytest.raises(NotConflicted) as again:
        arda(
            "conflicts.resolve",
            target_id=shot,
            field="label",
            annotation_id=chosen["annotation_id"],
        )
    assert error_for(again.value)["code"] == codes.INVALID_VALUE
    with pytest.raises(InvalidParams):
        arda("conflicts.resolve", target_id=shot, field="fps", annotation_id=a["id"])


def test_metadata_and_version_conflicts(opened, two, tmp_path):
    arda, anil = two["arda"], two["anil"]
    shot = opened["shot"]["id"]
    two["concurrently"](
        lambda c: c("metadata.set", record_id=shot, key="fps", value=25),
        lambda c: c("metadata.set", record_id=shot, key="fps", value=24),
    )
    (conflict,) = anil("conflicts.list", record_id=shot)["conflicts"]
    assert (conflict["field"], conflict["key"]) == ("metadata.fps", "fps")
    assert conflict["text"].startswith("fps set to 24 by anil and to 25 by arda at the same time")
    items = {i["key"]: i for i in arda("metadata.get", record_id=shot)["items"]}
    assert items["fps"]["conflicted"]
    keep = next(v for v in conflict["values"] if v["value"] == 24)
    arda(
        "conflicts.resolve",
        target_id=shot,
        field="metadata.fps",
        annotation_id=keep["annotation_id"],
    )
    assert arda("metadata.get", record_id=shot)["values"]["fps"] == 24
    assert anil("conflicts.list")["conflicts"] == []

    # A work version's notes edited at the same time: flagged in work_versions.details.
    source = tmp_path / "in.ma"
    source.write_text("scene")
    made = arda(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="layout",
        file_path=str(source),
    )
    work_id, wv = made["work"]["id"], made["work_version"]["id"]
    two["concurrently"](
        lambda c: c("notes.add", record_id=wv, text="blocking done"),
        lambda c: c("notes.add", record_id=wv, text="needs a camera"),
    )
    (detail,) = arda("work_versions.details", work_id=work_id)["work_versions"]
    assert detail["conflicts"] == ["note"]
    (conflict,) = arda("conflicts.list", record_id=work_id, subtree=True)["conflicts"]
    assert conflict["kind"] == "work_version" and conflict["field"] == "note"
    assert conflict["label"] == "v001"
    assert conflict["path"][-2:] == ["anim_Animation_layout", "v001"]
