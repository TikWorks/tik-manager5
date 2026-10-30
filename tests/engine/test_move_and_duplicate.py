"""Move and duplicate subprojects and tasks, and order a task's categories (TM5-171)."""

from __future__ import annotations

import pytest

from tik_manager5.engine import Numbering, actor_for
from tik_manager5.engine.errors import BatchRefused, NameCollision, ParentDeleted, WrongKind

from .conftest import ARDA


@pytest.fixture
def tree(engine, shot):
    """shot plus SEQ02 next to SEQ01."""
    seq2 = engine.create_subproject(shot["project"].id, "SEQ02", "sequence")
    return {**shot, "seq2": seq2}


def test_a_moved_subproject_follows_its_new_parent_but_keeps_its_folders(
    engine, tree, handler, make_engine
):
    sh = tree["shot"]
    engine.move(sh.id, tree["seq2"].id)
    index = engine.index
    assert index.parent_of(sh.id) == tree["seq2"].id
    assert [r.id for r in engine.children(tree["seq2"].id, "subproject")] == [sh.id]
    assert engine.children(tree["seq"].id, "subproject") == []
    assert index.lineage(tree["task"].id)[:3] == [tree["task"].id, sh.id, tree["seq2"].id]
    assert [r.id for r in index.folder_children(tree["seq"].id)] == [sh.id]
    # Paths come from the names and parents it was created with: nothing moves.
    wv = engine.new_work_version(tree["work"].id, handler, "after the move")
    assert wv.body["scene_path"].startswith("SEQ01/SH010/anim/Animation/maya/")
    assert engine.folder_of(sh.id)["folder"] == "SEQ01/SH010"
    # Another machine sees the same tree.
    other = make_engine()
    assert other.index.parent_of(sh.id) == tree["seq2"].id
    assert [r.id for r in other.children(tree["seq2"].id, "subproject")] == [sh.id]


def test_moving_back_home_and_a_new_child_in_the_old_folder(engine, tree):
    sh = tree["shot"]
    engine.move(sh.id, tree["seq2"].id)
    # SEQ01's folder still holds SH010: a new SH010 there would share it.
    with pytest.raises(NameCollision, match="uses that folder"):
        engine.create_subproject(tree["seq"].id, "SH010", "shot")
    engine.move(sh.id, tree["seq"].id)
    assert engine.index.parent_of(sh.id) == tree["seq"].id
    assert engine.index.value(sh.id, "parent") is None


def test_a_move_is_refused_into_itself_beside_a_namesake_or_under_a_deleted_record(engine, tree):
    seq, sh = tree["seq"], tree["shot"]
    with pytest.raises(ValueError, match="into itself"):
        engine.move(seq.id, sh.id)
    with pytest.raises(ValueError, match="already under"):
        engine.move(sh.id, seq.id)
    engine.create_subproject(tree["seq2"].id, "SH010", "shot")
    with pytest.raises(NameCollision):
        engine.move(sh.id, tree["seq2"].id)
    with pytest.raises(WrongKind):
        engine.move(tree["category"].id, tree["seq2"].id)
    with pytest.raises(WrongKind):
        engine.move(sh.id, tree["task"].id)
    gone = engine.create_subproject(tree["project"].id, "OLD", "sequence")
    engine.delete(gone.id)
    with pytest.raises(ParentDeleted):
        engine.move(sh.id, gone.id)


def test_a_task_moves_to_the_project_root(engine, tree):
    task = tree["task"]
    engine.move(task.id, tree["project"].id)
    assert task.id in [r.id for r in engine.children(tree["project"].id, "task")]
    assert engine.children(tree["shot"].id, "task") == []


def test_categories_follow_the_task_order(engine, tree):
    task = engine.create_task(tree["shot"].id, "fx", ["Sim", "Cache", "Render"])
    sim, cache, render = engine.children(task.id, "category")
    engine.order_categories(task.id, [render.id, sim.id])
    assert [c.id for c in engine.children(task.id, "category")] == [render.id, sim.id, cache.id]
    with pytest.raises(ValueError, match="twice"):
        engine.order_categories(task.id, [sim.id, sim.id])
    with pytest.raises(ValueError, match="not a category of this task"):
        engine.order_categories(task.id, [tree["category"].id])
    with pytest.raises(WrongKind):
        engine.order_categories(tree["shot"].id, [])


def test_duplicate_copies_structure_and_metadata_never_works(engine, tree):
    sh = tree["shot"]
    engine.set_metadata(sh.id, "fps", 30)
    engine.create_task(sh.id, "comp", ["Comp"])
    lit = engine.create_task(sh.id, "light", ["Light", "Bake"])
    light, bake = engine.children(lit.id, "category")
    engine.order_categories(lit.id, [bake.id, light.id])
    written = engine.duplicate(sh.id, tree["seq2"].id, "SH020")
    copy = written[0]
    assert copy.kind == "subproject" and copy.parent_id == tree["seq2"].id
    assert copy.body["name"] == "SH020" and copy.body["subproject_type"] == "shot"
    assert engine.metadata(copy.id).values["fps"] == 30
    tasks = {engine.label(t.id): t for t in engine.children(copy.id, "task")}
    assert set(tasks) == {"anim", "comp", "light"}
    assert [engine.label(c.id) for c in engine.children(tasks["light"].id, "category")] == [
        "Bake",
        "Light",
    ]
    (animation,) = engine.children(tasks["anim"].id, "category")
    assert engine.children(animation.id, "work") == []
    with pytest.raises(NameCollision):
        engine.duplicate(sh.id, tree["seq2"].id, "SH020")
    task_copy = engine.duplicate(tree["task"].id, sh.id, "anim_v2")[0]
    assert task_copy.kind == "task" and engine.label(task_copy.id) == "anim_v2"


def test_listing_children_scans_the_moved_records_once(engine, tree, index_kind, monkeypatch):
    if index_kind != "cache":
        pytest.skip("the scan is the local cache's")
    seq, seq2, sh = tree["seq"], tree["seq2"], tree["shot"]
    others = [engine.create_subproject(seq.id, f"SH0{n}0", "shot") for n in (2, 3, 4)]
    for record in [sh, *others[:2]]:
        engine.move(record.id, seq2.id)
    cache = engine.index.cache
    real, calls = cache.annotation_targets, []

    def counting(field):
        calls.append(field)
        return real(field)

    monkeypatch.setattr(cache, "annotation_targets", counting)
    moved = sorted([sh.id, others[0].id, others[1].id])
    assert [r.id for r in engine.index.children(seq2.id, "subproject")] == moved
    assert [r.id for r in engine.index.children(seq.id, "subproject")] == [others[2].id]
    assert calls == ["parent", "parent"]


def _unsynced(make_engine, host, monkeypatch):
    """An engine on its own machine that has not caught up with the others' moves."""
    other = make_engine(actor=actor_for(ARDA, host))
    monkeypatch.setattr(other.index, "refresh", lambda *a, **k: None)
    return other


def test_moves_that_loop_across_machines_leave_both_where_they_were_created(
    engine, tree, make_engine, monkeypatch
):
    """S1 under S2 here and S2 under S1 on a machine that had not seen it: both moves
    stand, and they would loop. Every machine puts both back where they were created, so
    nothing drops out of the project, and moving one of them settles it."""
    project, seq, seq2 = tree["project"], tree["seq"], tree["seq2"]
    other = _unsynced(make_engine, "ws2", monkeypatch)
    engine.move(seq.id, seq2.id)
    other.move(seq2.id, seq.id)
    for looking in (engine, make_engine(actor=actor_for(ARDA, "ws3"))):
        looking.index.refresh()
        index = looking.index
        under = sorted(r.id for r in looking.children(project.id, "subproject"))
        assert under == sorted([seq.id, seq2.id])
        assert index.parent_of(seq.id) == index.parent_of(seq2.id) == project.id
        assert index.lineage(tree["work"].id)[-1] == project.id
        assert Numbering.project_of(index, tree["work"].id) == project.id
        # Both moves are reported, so someone settles it.
        conflicted = index.conflicted_fields()
        assert (seq.id, "parent") in conflicted and (seq2.id, "parent") in conflicted
        assert (seq.id, "parent") in index.conflicted_fields([seq.id])
        assert [r.body["value"] for r in index.conflicts(seq.id, "parent")] == [seq2.id]
        listed = {c.target_id: c for c in looking.conflicts() if c.field == "parent"}
        assert set(listed) == {seq.id, seq2.id}
        assert listed[seq.id].looped and listed[seq.id].to_dict()["shown_id"] is None
        assert listed[seq.id].text.startswith("Moved under “SEQ02” by ")
    with pytest.raises(ValueError, match="moved below it on another machine"):
        engine.move(seq.id, seq2.id)
    engine.move(seq2.id, project.id)  # written over: SEQ01's move now stands
    assert engine.index.parent_of(seq.id) == seq2.id
    assert engine.index.lineage(tree["work"].id)[-1] == project.id
    assert not [c for c in engine.index.conflicted_fields() if c[1] == "parent"]
    assert engine.index.conflicts(seq.id, "parent") == []
    assert [c for c in engine.conflicts() if c.field == "parent"] == []


def test_keeping_a_looped_move_sends_the_other_move_back(engine, tree, make_engine, monkeypatch):
    project, seq, seq2 = tree["project"], tree["seq"], tree["seq2"]
    other = _unsynced(make_engine, "ws2", monkeypatch)
    engine.move(seq.id, seq2.id)
    other.move(seq2.id, seq.id)
    engine.index.refresh()
    (head,) = engine.index.conflicts(seq2.id, "parent")
    engine.resolve_conflict(seq2.id, "parent", head.id)
    index = engine.index
    assert index.parent_of(seq2.id) == seq.id and index.parent_of(seq.id) == project.id
    assert index.lineage(tree["work"].id)[-1] == project.id
    assert not [c for c in index.conflicted_fields() if c[1] == "parent"]
    assert [c for c in engine.conflicts() if c.field == "parent"] == []


def test_a_loop_through_a_created_parent_settles_too(engine, tree, make_engine, monkeypatch):
    """SH010 was created under SEQ01: SEQ01 under SEQ02 here and SEQ02 under SH010 there
    loop through it."""
    project, seq, seq2, sh = tree["project"], tree["seq"], tree["seq2"], tree["shot"]
    other = _unsynced(make_engine, "ws2", monkeypatch)
    engine.move(seq.id, seq2.id)
    other.move(seq2.id, sh.id)
    engine.index.refresh()
    index = engine.index
    assert index.parent_of(seq.id) == index.parent_of(seq2.id) == project.id
    assert index.parent_of(sh.id) == seq.id
    assert index.lineage(tree["work"].id)[-1] == project.id
    under = sorted(r.id for r in engine.children(project.id, "subproject"))
    assert under == sorted([seq.id, seq2.id])


def test_a_record_sent_back_that_would_loop_again_is_settled_in_a_second_round(
    engine, tree, make_engine, monkeypatch
):
    """SH010 under SEQ02 here; SEQ02 under SH010 on a machine that had not seen it; SEQ01
    under SH010 on a third that had seen only the first move. SH010 goes back under SEQ01,
    which then loops with SEQ01's own move, so SEQ01 goes back too."""
    project, seq, seq2, sh = tree["project"], tree["seq"], tree["seq2"], tree["shot"]
    second = _unsynced(make_engine, "ws2", monkeypatch)
    engine.move(sh.id, seq2.id)
    third = _unsynced(make_engine, "ws3", monkeypatch)
    second.move(seq2.id, sh.id)
    third.move(seq.id, sh.id)
    for looking in (engine, make_engine(actor=actor_for(ARDA, "ws4"))):
        looking.index.refresh()
        index = looking.index
        assert index.parent_of(seq.id) == index.parent_of(seq2.id) == project.id
        assert index.parent_of(sh.id) == seq.id
        assert index.lineage(tree["work"].id)[-1] == project.id
        assert {i for i, f in index.conflicted_fields() if f == "parent"} == {
            seq.id,
            seq2.id,
            sh.id,
        }
    # SEQ01's move cannot stand while SH010, created under it, is below it.
    (head,) = engine.index.conflicts(seq.id, "parent")
    with pytest.raises(ValueError, match="without looping"):
        engine.resolve_conflict(seq.id, "parent", head.id)
    (head,) = engine.index.conflicts(seq2.id, "parent")
    engine.resolve_conflict(seq2.id, "parent", head.id)
    index = engine.index
    assert index.parent_of(seq2.id) == sh.id and index.parent_of(sh.id) == seq.id
    assert index.parent_of(seq.id) == project.id
    assert not [c for c in index.conflicted_fields() if c[1] == "parent"]


def test_duplicate_refuses_a_subproject_and_task_sharing_a_label_before_writing(engine, tree):
    # A task renamed to its sibling subproject's label is allowed (folders keep their
    # creation names), but the copy is made from labels: refuse it before any write.
    project = tree["project"].id
    hero = engine.create_subproject(project, "Hero", "asset")
    engine.create_subproject(hero.id, "props", "asset")
    rig = engine.create_task(hero.id, "rig", ["Rig"])
    engine.rename(rig.id, "props")
    labels = [engine.label(r.id) for r in engine.children(project, "subproject")]
    count = len(engine.index.records())
    with pytest.raises(BatchRefused, match="'props'"):
        engine.duplicate(hero.id, project, "Hero2")
    assert [engine.label(r.id) for r in engine.children(project, "subproject")] == labels
    assert len(engine.index.records()) == count
