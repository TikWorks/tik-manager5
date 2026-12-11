"""New Work from File, editing works, work versions and publish versions, notes, Set Live."""

from __future__ import annotations

from pathlib import Path

import pytest

from tik_manager5.engine.errors import (
    NameCollision,
    NotesRequired,
    ParentDeleted,
    PublishError,
    SourceFileError,
    WrongKind,
)
from tik_manager5.engine.works import dcc_for_file


@pytest.fixture
def source(tmp_path_factory):
    folder = tmp_path_factory.mktemp("incoming")

    def make(name="scene.ma", content="//Maya ASCII scene"):
        path = folder / name
        path.write_text(content)
        return path

    return make


def test_dcc_for_file_reads_the_extension():
    assert dcc_for_file("a/b.ma") == "maya"
    assert dcc_for_file("B.MB") == "maya"
    assert dcc_for_file("x.hipnc") == "houdini"
    assert dcc_for_file("comp.nk") == "nuke"
    assert dcc_for_file("x.blend") == "blender"
    assert dcc_for_file("ref.jpg") == "standalone"


def test_new_work_from_file_copies_it_in_as_v001_in_the_tm4_layout(engine, shot, source):
    src = source("layout.ma", "the layout scene")
    work, version, created = engine.create_work_from_file(
        shot["category"].id, "layout", src, notes="from the client"
    )
    assert created
    assert work.body == {"name": "anim_Animation_layout", "dcc": "maya"}
    assert version.body["number"] == 1
    assert version.body["notes"] == "from the client"
    assert version.body["file_format"] == ".ma"
    rel = "SEQ01/SH010/anim/Animation/maya/anim_Animation_layout/anim_Animation_layout_v001.ma"
    assert version.body["scene_path"] == rel
    assert (engine.project_root / rel).read_text() == "the layout scene"
    assert src.read_text() == "the layout scene"  # the source is copied, never moved
    assert engine.latest_work_version(work.id).id == version.id


def test_the_same_name_again_adds_a_work_version(engine, shot, source):
    first, v1, _ = engine.create_work_from_file(shot["category"].id, "layout", source("a.ma"))
    again, v2, created = engine.create_work_from_file(
        shot["category"].id, "Layout", source("b.ma", "second")
    )
    assert not created and again.id == first.id
    assert (v1.body["number"], v2.body["number"]) == (1, 2)
    assert v2.body["scene_path"].endswith("anim_Animation_layout_v002.ma")


def test_unknown_files_make_standalone_works_and_the_dcc_can_be_chosen(engine, shot, source):
    work, version, _ = engine.create_work_from_file(shot["category"].id, "ref", source("ref.jpg"))
    assert work.body["dcc"] == "standalone"
    assert version.body["scene_path"].startswith("SEQ01/SH010/anim/Animation/standalone/")
    chosen, _, _ = engine.create_work_from_file(
        shot["category"].id, "fx", source("sim.bgeo"), dcc="houdini"
    )
    assert chosen.body["dcc"] == "houdini"


@pytest.mark.parametrize("bad", ["missing.ma", "empty_folder", "noext"])
def test_new_work_from_file_refuses_what_is_not_a_file(engine, shot, source, tmp_path, bad):
    if bad == "empty_folder":
        path = tmp_path / "a_folder"
        path.mkdir()
    elif bad == "noext":
        path = source("README")
    else:
        path = tmp_path / bad
    with pytest.raises(SourceFileError):
        engine.create_work_from_file(shot["category"].id, "x", path)
    assert engine.children(shot["category"].id, "work") == [shot["work"]]  # nothing written


def test_new_work_from_file_checks_the_name_and_a_deleted_category(engine, shot, source):
    with pytest.raises(ValueError):
        engine.create_work_from_file(shot["category"].id, "a/b", source())
    engine.delete(shot["task"].id)
    with pytest.raises(ParentDeleted):
        engine.create_work_from_file(shot["category"].id, "x", source())


def test_required_notes_refuse_new_work_from_file_before_the_work_is_made(
    engine, shot, source, monkeypatch
):
    engine.set_setting("publish", "notes_required", "always")
    engine.set_setting("publish", "notes_min_length", 5)
    hooks = []
    monkeypatch.setattr(engine, "_pre_hooks", lambda *a, **k: hooks.append(a))
    category = shot["category"].id
    before = [w.id for w in engine.children(category, "work")]
    with pytest.raises(NotesRequired):
        engine.create_work_from_file(category, "layout", source("layout.ma"), notes="tiny")
    assert [w.id for w in engine.children(category, "work")] == before
    assert hooks == []  # the pre hooks did not run for a copy that never happened
    work, version, created = engine.create_work_from_file(
        category, "layout", source("layout.ma"), notes="from the client"
    )
    assert created and version.body["number"] == 1


def test_a_deleted_work_still_owns_its_folder(engine, shot, source):
    work, _, _ = engine.create_work_from_file(shot["category"].id, "layout", source())
    engine.delete_work(work.id)
    with pytest.raises(NameCollision) as err:
        engine.create_work_from_file(shot["category"].id, "layout", source())
    assert "restore it" in str(err.value)


def test_works_are_renamed_deleted_and_restored(engine, shot, source):
    category = shot["category"].id
    work = shot["work"]
    engine.rename_work(work.id, "anim_main")
    assert engine.label(work.id) == "anim_main"
    assert engine.get(work.id).body["name"] == "anim_Animation_main"  # folders never move
    other, _, _ = engine.create_work_from_file(category, "other", source())
    with pytest.raises(NameCollision):
        engine.rename_work(other.id, "ANIM_MAIN")
    # Another DCC's work may share the label: it lives in another folder.
    blend, _, _ = engine.create_work_from_file(category, "main", source("x.blend"))
    engine.rename_work(blend.id, "anim_main")
    with pytest.raises(ValueError):
        engine.rename_work(work.id, "bad/name")
    with pytest.raises(WrongKind):
        engine.rename_work(category, "x")

    engine.delete_work(work.id)
    assert work.id not in [w.id for w in engine.children(category, "work")]
    engine.rename_work(other.id, "anim_main")  # the label is free while it is deleted
    with pytest.raises(NameCollision):
        engine.restore_work(work.id)
    engine.rename_work(other.id, "other")
    engine.restore_work(work.id)
    assert work.id in [w.id for w in engine.children(category, "work")]


def test_work_versions_are_deleted_and_restored_and_files_stay(engine, shot, handler):
    work = shot["work"]
    v1 = engine.new_work_version(work.id, handler)
    v2 = engine.new_work_version(work.id, handler)
    engine.delete_version(v2.id)
    assert engine.latest_work_version(work.id).id == v1.id
    assert Path(engine.project_root / v2.body["scene_path"]).is_file()
    engine.delete_work(work.id)
    with pytest.raises(ParentDeleted):
        engine.restore_version(v2.id)
    engine.restore_work(work.id)
    engine.restore_version(v2.id)
    assert engine.latest_work_version(work.id).id == v2.id
    with pytest.raises(WrongKind):
        engine.delete_version(work.id)


def test_notes_are_a_log_and_the_last_edit_shows(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler, "first try")
    assert engine.current_notes(version) == "first try"
    engine.add_note(version.id, "blocking approved")
    engine.add_note(version.id, "blocking approved, lips next")
    assert engine.current_notes(version) == "blocking approved, lips next"
    log = engine.notes_of(version.id)
    assert [n["text"] for n in log] == [
        "first try",
        "blocking approved",
        "blocking approved, lips next",
    ]
    assert [n["current"] for n in log] == [False, False, True]
    assert log[0]["original"] and not log[1]["original"]
    assert engine.get(version.id).body["notes"] == "first try"  # the record never changes
    with pytest.raises(WrongKind):
        engine.add_note(shot["work"].id, "x")


def test_another_users_edit_made_over_mine_shows(engine, make_engine, shot, handler):
    """The hub's edits are annotations; one made with the earlier one in view replaces it,
    whoever wrote either (causal order; the creator tie-break is for concurrent edits)."""
    from .conftest import ADAM

    version = engine.new_work_version(shot["work"].id, handler, "first try")
    engine.add_note(version.id, "arda's note")
    adam = make_engine(ADAM)
    adam.index.refresh()
    adam.add_note(version.id, "adam's note, over arda's")
    engine.index.refresh()
    assert engine.current_notes(version) == "adam's note, over arda's"
    assert [n["current"] for n in engine.notes_of(version.id)] == [False, False, True]

    work = shot["work"]
    engine.delete_work(work.id)
    engine.restore_work(work.id)
    adam.index.refresh()
    adam.delete_work(work.id)  # Adam deletes after Arda's restore: it stays deleted
    engine.index.refresh()
    assert engine.is_deleted(work.id)
    assert adam.is_deleted(work.id)


def _publish(engine, work_version_id, notes=""):
    def extract(directory: Path):
        (directory / "geo.abc").write_bytes(b"abc")
        return [("cache", directory / "geo.abc")]

    return engine.publish(work_version_id, extract, "cache", notes=notes)


def test_set_live_moves_live_back_and_the_next_publish_moves_it_on(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    p1 = _publish(engine, version.id)
    p2 = _publish(engine, version.id)
    publish_id = p1.parent_id
    assert engine.resolve(publish_id).id == p2.id
    engine.set_live_publish_version(p1.id)
    assert engine.resolve(publish_id).id == p1.id
    engine.promote_publish_version(p2.id)
    assert engine.resolve(publish_id, via="promoted").id == p2.id
    p3 = _publish(engine, version.id)
    assert engine.resolve(publish_id).id == p3.id


def test_deleted_publish_versions_cannot_go_live_and_fall_back(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    p1 = _publish(engine, version.id)
    p2 = _publish(engine, version.id)
    engine.promote_publish_version(p2.id)
    engine.delete_version(p2.id)
    publish_id = p1.parent_id
    assert engine.resolve(publish_id).id == p1.id  # live falls back to the newest left
    assert engine.resolve(publish_id, via="promoted") is None
    with pytest.raises(PublishError):
        engine.set_live_publish_version(p2.id)
    with pytest.raises(PublishError):
        engine.promote_publish_version(p2.id)
    engine.restore_version(p2.id)
    assert engine.resolve(publish_id, via="promoted").id == p2.id
    engine.add_note(p2.id, "approved by sup")
    assert engine.current_notes(p2) == "approved by sup"
