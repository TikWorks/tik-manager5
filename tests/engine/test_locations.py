"""Save and publish dry runs (TM5-158): what Save New Work, Increment Version and a publish
would write, never claiming a number; and mandatory notes."""

from __future__ import annotations

import pytest

from tik_manager5.engine.errors import NotesRequired
from tik_manager5.engine.locations import plan_new_work, plan_publish, plan_work_version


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
