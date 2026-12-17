"""Save and publish dry runs (TM5-158): what Save New Work, Increment Version and a publish
would write, never claiming a number; and mandatory notes."""

from __future__ import annotations

import pytest

from tik_manager5.engine.errors import NotesRequired
from tik_manager5.engine.locations import plan_new_work, plan_publish, plan_work_version

from .test_publishing import _extract


def test_save_new_work_plan_names_the_folder_file_and_number(engine, shot):
    plan = plan_new_work(engine.ctx, shot["category"].id, "blocking", "maya", ".ma")
    assert plan["ok"] and plan["problem"] == ""
    assert plan["work_name"] == "anim_Animation_blocking"
    assert plan["folder"] == "SEQ01/SH010/anim/Animation/maya/anim_Animation_blocking"
    assert plan["file_name"] == "anim_Animation_blocking_v001.ma"
    assert plan["number"] == 1 and plan["existing_work_id"] is None
    assert plan["abs_path"] == str(engine.project_root / plan["path"])


def test_an_existing_work_gets_its_next_number_and_nothing_is_claimed(engine, shot, handler):
    work = shot["work"]
    engine.new_work_version(work.id, handler, "first")
    before = engine.store.highest_claimed(work.id)
    plan = plan_new_work(engine.ctx, shot["category"].id, "main", "maya", ".mb")
    assert plan["existing_work_id"] == work.id and plan["number"] == 2
    assert plan["file_name"] == "anim_Animation_main_v002.mb"
    assert engine.store.highest_claimed(work.id) == before
    nxt = plan_work_version(engine.ctx, work.id, ".ma")
    assert nxt["ok"] and nxt["number"] == 2 and nxt["file_name"].endswith("_v002.ma")


@pytest.mark.parametrize(
    ("name", "problem"),
    [("a/b", "cannot contain /"), (" lead", "start or end with a space"), ("x.", "end with a dot")],
)
def test_a_bad_name_says_why(engine, shot, name, problem):
    plan = plan_new_work(engine.ctx, shot["category"].id, name, "maya", ".ma")
    assert not plan["ok"] and problem in plan["problem"]
    assert plan["problem"][0].isupper()


def test_a_deleted_work_of_that_name_or_a_deleted_parent_is_refused(engine, shot):
    engine.delete_work(shot["work"].id)
    plan = plan_new_work(engine.ctx, shot["category"].id, "main", "maya", ".ma")
    assert not plan["ok"] and "deleted work" in plan["problem"]
    engine.delete(shot["task"].id)
    plan = plan_new_work(engine.ctx, shot["category"].id, "other", "maya", ".ma")
    assert not plan["ok"] and "restore it first" in plan["problem"]


def test_a_folder_work_version_has_no_extension(engine, shot):
    plan = plan_new_work(engine.ctx, shot["category"].id, "plate", "standalone", None)
    assert plan["file_name"] == "anim_Animation_plate_v001"


def test_publish_plan_names_the_next_publish_version_folder(engine, shot, handler):
    wv = engine.new_work_version(shot["work"].id, handler, "first")
    plan = plan_publish(engine.ctx, wv.id)
    assert plan["ok"] and plan["number"] == 1
    assert plan["folder"] == "SEQ01/SH010/anim/Animation/maya/publish/anim_Animation_main/v001"


def test_notes_are_optional_until_the_project_requires_them(engine, shot, handler, tmp_path):
    work = shot["work"]
    engine.new_work_version(work.id, handler, "")  # off: fine
    engine.set_setting("publish", "notes_required", "always")
    engine.set_setting("publish", "notes_min_length", 5)
    claimed = engine.store.highest_claimed(work.id)
    with pytest.raises(NotesRequired, match="at least 5 characters"):
        engine.new_work_version(work.id, handler, "tiny")
    assert engine.store.highest_claimed(work.id) == claimed  # no number burnt
    wv = engine.new_work_version(work.id, handler, "fixed the arm")
    element = tmp_path / "x.abc"
    element.write_text("abc")
    with pytest.raises(NotesRequired):
        engine.publish(wv.id, [("alembic", element)], "alembic", notes="")
    engine.set_setting("publish", "notes_required", "publish")
    engine.new_work_version(work.id, handler, "")  # saves are free again
    with pytest.raises(NotesRequired, match="notes of at least 5"):
        engine.publish(wv.id, [("alembic", element)], "alembic", notes="ok")


# -- folder_of / locate (TM5-159) ------------------------------------------------------


def test_every_structure_record_has_its_folder(engine, shot):
    where = {k: engine.folder_of(shot[k].id) for k in ("seq", "shot", "task", "category")}
    assert where["seq"]["folder"] == "SEQ01"
    assert where["shot"]["folder"] == "SEQ01/SH010"
    assert where["task"]["folder"] == "SEQ01/SH010/anim"
    assert where["category"]["folder"] == "SEQ01/SH010/anim/Animation"
    assert where["category"]["abs_folder"] == str(
        engine.project_root / "SEQ01/SH010/anim/Animation"
    )
    assert all(w["file"] is None and w["abs_file"] is None for w in where.values())
    project = engine.folder_of(shot["project"].id)
    assert project["folder"] == "" and project["abs_folder"] == str(engine.project_root)


def test_a_renamed_record_keeps_its_real_folder(engine, shot):
    engine.rename(shot["seq"].id, "Sequence One")
    assert engine.folder_of(shot["task"].id)["folder"] == "SEQ01/SH010/anim"
    assert engine.folder_of(shot["seq"].id)["label"] == "Sequence One"


def test_works_versions_and_publishes_have_their_folders_and_files(engine, shot, handler):
    work = shot["work"]
    base = "SEQ01/SH010/anim/Animation/maya"
    assert engine.folder_of(work.id)["folder"] == f"{base}/anim_Animation_main"
    wv = engine.new_work_version(work.id, handler, "first")
    found = engine.folder_of(wv.id)
    assert found["folder"] == f"{base}/anim_Animation_main"
    assert found["file"] == wv.body["scene_path"]
    assert found["abs_file"] == str(engine.project_root / wv.body["scene_path"])
    published = engine.publish(wv.id, _extract({"alembic": ("x.abc", b"abc")}), "alembic")
    found = engine.folder_of(published.id)
    assert found["kind"] == "publish_version"
    assert found["folder"] == f"{base}/publish/anim_Animation_main/v001"
    publish = engine.get(published.parent_id)
    assert engine.folder_of(publish.id)["folder"] == f"{base}/publish/anim_Animation_main"


def test_the_link_and_id_name_the_record_across_renames(engine, shot):
    found = engine.folder_of(shot["task"].id)
    assert found["id"] == shot["task"].id
    assert found["link"] == f"tik://{shot['project'].id}/{shot['task'].id}"
    assert found["local"] is None


def test_a_text_shape_author_work_takes_a_binary_version(engine, shot):
    # Shape Author's working files went .usdc; a work of .usda versions from before
    # takes the next one, as a Maya .ma work takes a .mb.
    from .conftest import FakeSceneHandler

    work = engine.create_work(shot["category"].id, "shapes", "shape_author")
    engine.new_work_version(work.id, FakeSceneHandler(name="shape_author", formats=[".usda"]))
    plan = plan_new_work(
        engine.ctx, shot["category"].id, "shapes", "shape_author", ".usdc", check_format=True
    )
    assert plan["ok"] and plan["problem"] == "", plan["problem"]
    assert plan["existing_work_id"] == work.id and plan["file_name"].endswith("_v002.usdc")
