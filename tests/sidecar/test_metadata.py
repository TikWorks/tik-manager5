"""metadata.get / metadata.set / metadata.unset over the dispatcher."""

from __future__ import annotations

import json

import pytest

from tik_manager5.engine.errors import InvalidMetadata, WrongKind
from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.errors import InvalidParams, error_for


def test_set_get_and_unset_through_the_journey(opened):
    c = opened["call"]
    project, shot, task = opened["project"]["id"], opened["shot"]["id"], opened["task"]["id"]

    ann = c("metadata.set", record_id=project, key="fps", value=25)
    assert ann["kind"] == "annotation" and ann["body"]["field"] == "metadata.fps"
    c("metadata.set", record_id=project, key="resolution", text="1920x1080")
    c("metadata.set", record_id=project, key="start_frame", value=1001)
    c("metadata.set", record_id=project, key="end_frame", value=1100)
    c("metadata.set", record_id=shot, key="end_frame", text="1050")

    on_task = c("metadata.get", record_id=task)
    assert on_task["owner_id"] == task
    assert on_task["values"] == {
        "resolution": [1920, 1080],
        "fps": 25,
        "start_frame": 1001,
        "end_frame": 1050,
    }
    items = {i["key"]: i for i in on_task["items"]}
    assert items["fps"]["source"] == {"id": project, "kind": "project", "label": "Demo"}
    assert items["resolution"]["text"] == "1920x1080"
    assert items["end_frame"]["source"]["label"] == "SH010"
    assert not items["end_frame"]["overridden"]
    assert {d["key"] for d in on_task["definitions"]} >= {"fps", "resolution", "mode"}
    json.dumps(on_task)  # plain JSON all the way down

    on_shot = {i["key"]: i for i in c("metadata.get", record_id=shot)["items"]}
    assert on_shot["end_frame"]["overridden"]
    assert (on_shot["end_frame"]["inherited"], on_shot["end_frame"]["inherited_text"]) == (
        1100,
        "1100",
    )
    assert on_shot["end_frame"]["inherited_from"]["label"] == "Demo"

    c("metadata.unset", record_id=shot, key="end_frame")
    assert c("metadata.get", record_id=task)["values"]["end_frame"] == 1100

    # A key's history on a record: the set, then the unset (a null value) superseding it.
    history = c("annotations.list", target_id=shot, field="metadata.end_frame")["records"]
    assert sorted(r["body"]["value"] for r in history if r["body"]["value"] is not None) == [1050]
    unset = next(r for r in history if r["body"]["value"] is None)
    assert unset["body"]["supersedes"] == [r["id"] for r in history if r is not unset]
    with pytest.raises(InvalidParams):
        c("annotations.list", target_id=shot, field="fps")


def test_refusals_are_typed_errors(opened, rpc):
    c = opened["call"]
    category = opened["category"]["id"]
    project = opened["project"]["id"]
    with pytest.raises(InvalidParams):
        c("metadata.set", record_id=project, key="fps")
    with pytest.raises(InvalidParams):
        c("metadata.set", record_id=project, key="fps", value=1, text="1")
    with pytest.raises(WrongKind) as wrong:
        c("metadata.set", record_id=category, key="fps", value=24)
    assert error_for(wrong.value)["code"] == codes.INVALID_VALUE
    with pytest.raises(InvalidMetadata) as bad:
        c("metadata.set", record_id=project, key="start_frame", text="soon")
    assert error_for(bad.value)["code"] == codes.INVALID_VALUE
    assert error_for(bad.value)["data"]["type"] == "InvalidMetadata"
    with pytest.raises(InvalidMetadata):
        c("metadata.unset", record_id=project, key="fps")
    # The JSON-RPC surface reports the same.
    params = {"handle": opened["handle"], "record_id": project, "key": "fps", "text": "x"}
    raw = rpc.handle({"jsonrpc": "2.0", "id": 1, "method": "metadata.set", "params": params})
    assert raw["error"]["data"]["type"] == "InvalidMetadata"
