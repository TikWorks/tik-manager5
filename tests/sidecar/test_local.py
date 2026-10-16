"""``local.*`` sidecar methods (decision 0014)."""

from __future__ import annotations

import pytest

from tik_manager5.core.records import Record
from tik_manager5.sidecar.errors import InvalidParams


def _local_version(api, opened, host="ws2"):
    """A work version saved on another machine and never sent."""
    engine = api.project(opened["handle"]).engine
    body = {
        "number": 7,
        "author": "anil",
        "scene_path": "SEQ01/SH010/anim/Animation/maya/main/main_v007.ma",
        "storage": "local",
    }
    record = Record.new("work_version", opened["work"]["id"], "anil", body, host=host)
    engine.store.put_record(record)
    engine.store.append_event("record.created", record.id, {"kind": record.kind})
    engine.refresh()
    return record


def test_locate_and_storage_state(api, opened):
    record = _local_version(api, opened)
    found = opened["call"]("local.locate", record_id=record.id)
    assert found["where"] == "elsewhere" and found["host"] == "ws2" and found["path"] is None
    assert found["badge"] == "On ws2 (not sent)"
    states = opened["call"]("local.storage_state", record_ids=[record.id])["states"]
    assert states[record.id]["unsent"] is True
    details = opened["call"]("work_versions.details", work_id=opened["work"]["id"])
    assert details["work_versions"][0]["storage"]["where"] == "elsewhere"


def test_ask_to_send_and_mark_lost(api, opened):
    record = _local_version(api, opened)
    opened["call"]("local.request_send", record_id=record.id, note="for comp")
    asked = opened["call"]("local.requests", mine=False)["requests"]
    assert [(r["record_id"], r["note"]) for r in asked] == [(record.id, "for comp")]
    assert opened["call"]("local.requests")["requests"] == []  # not arda's version
    opened["call"]("local.mark_host_lost", host="ws2", reason="disk died")
    assert opened["call"]("local.locate", record_id=record.id)["where"] == "lost"
    with pytest.raises(InvalidParams, match="needs no send"):
        opened["call"]("local.request_send", record_id=record.id)
