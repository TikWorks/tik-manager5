"""The Info view's data and Continue from this version (TM5-160)."""

from __future__ import annotations

import json

import pytest

from tik_manager5.engine.errors import NotesRequired, SourceFileError

from .test_publishing import _extract


def test_info_has_every_field_who_wrote_it_and_its_history(engine, shot, handler):
    work = shot["work"]
    wv = engine.new_work_version(work.id, handler, "first pass")
    engine.add_note(wv.id, "fixed the knee")
    info = engine.record_info(wv.id)
    envelope = info["envelope"]
    assert envelope["id"] == wv.id and envelope["kind"] == "work_version"
    assert envelope["parent_id"] == work.id and envelope["revision"] == wv.revision
    assert {"created_by", "created_at", "host", "schema_version"} <= set(envelope)
    assert info["body"] == wv.body and info["meta"] == wv.meta
    written = info["written"]
    assert written["clock"] == wv.created_at and written["host"] == wv.host
    assert written["actor"] == f"{wv.created_by}@{wv.host}" and written["seq"] >= 1
    notes = [h for h in info["history"] if h["field"] == "note"]
    assert [n["value"] for n in notes] == ["fixed the knee"]
    assert notes[0]["actor"] == written["actor"] and notes[0]["seq"] > written["seq"]
    assert "note" not in info["current"]
    roles = [(r["role"], r["kind"]) for r in info["references"]]
    assert ("under", "work") in roles and ("under", "project") in roles
    assert info["where"]["file"] == wv.body["scene_path"]
    json.dumps(info)  # Copy as JSON


def test_info_history_shows_deletes_and_renames_in_writer_order(engine, shot):
    task = shot["task"]
    engine.rename(task.id, "animation")
    engine.rename(task.id, "anim2")
    engine.delete(task.id, "wrong shot")
    info = engine.record_info(task.id)
    labels = [h for h in info["history"] if h["field"] == "label"]
    assert [h["value"] for h in labels] == ["animation", "anim2"]
    assert [h["current"] for h in labels] == [False, True]
    assert labels[0]["seq"] < labels[1]["seq"]
    assert info["current"]["label"] == "anim2" and info["current"]["deleted"] is True
    assert info["label"] == "anim2"


def test_a_publish_version_names_its_source(engine, shot, handler):
    wv = engine.new_work_version(shot["work"].id, handler, "first")
    published = engine.publish(wv.id, _extract({"cache": ("x.abc", b"abc")}), "cache")
    info = engine.record_info(published.id)
    source = next(r for r in info["references"] if r["role"] == "published from")
    assert source == {
        "role": "published from",
        "id": wv.id,
        "kind": "work_version",
        "label": "v001",
    }


def test_continue_from_an_old_version_copies_it_as_the_next(engine, shot, handler):
    work = shot["work"]
    v1 = engine.new_work_version(work.id, handler, "one")
    engine.new_work_version(work.id, handler, "two")
    old = engine.project_root / v1.body["scene_path"]
    v3 = engine.continue_from(v1.id, "back to the first idea")
    assert v3.body["number"] == 3 and v3.body["derived_from"] == v1.id
    assert (engine.project_root / v3.body["scene_path"]).read_bytes() == old.read_bytes()
    assert v3.body["notes"] == "back to the first idea"
    info = engine.record_info(v3.id)
    assert any(r["role"] == "continued from" and r["label"] == "v001" for r in info["references"])


def test_continue_from_refuses_missing_files_and_short_notes(engine, shot, handler):
    work = shot["work"]
    v1 = engine.new_work_version(work.id, handler, "one")
    engine.set_setting("publish", "notes_required", "always")
    with pytest.raises(NotesRequired):
        engine.continue_from(v1.id, "")
    (engine.project_root / v1.body["scene_path"]).unlink()
    with pytest.raises(SourceFileError, match="missing"):
        engine.continue_from(v1.id, "again")
