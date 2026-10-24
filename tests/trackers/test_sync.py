"""Sync: a Kitsu project into subprojects, tasks and categories, TM4's way, never deleting."""

from __future__ import annotations

import pytest

from tik_manager5.engine import Engine
from tik_manager5.trackers import TrackerNotLinked, require_link, unlink_project
from tik_manager5.trackers.links import project_link, record_link, record_links

from .conftest import ARDA, make_sync, sync

#: The task types no default category matches: sync defines them for the project.
DEFINED = {
    "Concept": "asset",
    "Storyboard": "shot",
    "Modeling": "asset",
    "Shading": "asset",
    "Rigging": "asset",
}
TREE = [
    "Assets",
    "Assets/Character",
    "Assets/Character/Hero",
    "Assets/Character/Hero/Modeling",
    "Assets/Character/Hero/Shading",
    "Assets/Character/Hero/Rigging",
    "Assets/Character/Scales",
    "Assets/Character/Scales/Modeling",
    "Assets/Environment",
    "Assets/Environment/Cave",
    "Assets/Environment/Cave/Concept",
    "Assets/Prop",
    "Assets/Prop/Sword",
    "Assets/Prop/Sword/Modeling",
    "Shots",
    "Shots/SQ010",
    "Shots/SQ010/SQ010",
    "Shots/SQ010/SQ010/Storyboard",
    "Shots/SQ010/SH0010",
    "Shots/SQ010/SH0010/Layout",
    "Shots/SQ010/SH0010/Animation",
    "Shots/SQ010/SH0020",
    "Shots/SQ010/SH0020/Animation",
    "Shots/SQ020",
    "Shots/SQ020/SH0030",
    "Shots/SQ020/SH0030/Animation",
    "Shots/SQ020/SH0030/Lighting",
]


def paths(engine: Engine) -> list[str]:
    """Every live subproject, task and category as label paths, tree order."""
    engine.refresh()
    out = []

    def walk(parent_id: str, prefix: str) -> None:
        kids = engine.children(parent_id)
        for kid in [k for k in kids if k.kind in ("subproject", "task", "category")]:
            path = f"{prefix}{engine.label(kid.id)}"
            out.append(path)
            walk(kid.id, path + "/")

    walk(engine.index.records("project")[0].id, "")
    return out


def find(engine: Engine, path: str):
    engine.refresh()
    parent = engine.index.records("project")[0]
    for name in path.split("/"):
        parent = next(k for k in engine.children(parent.id) if engine.label(k.id) == name)
    return parent


def count_records(engine: Engine) -> int:
    return sum(1 for _ in engine.store.iter_records())


def test_link_is_an_annotation_without_credentials(linked, root, logged_in):
    link = require_link(linked)
    assert (link.url, link.project_id, link.project_name) == (
        logged_in.url,
        logged_in.project["id"],
        "Sintel Shorts",
    )
    assert link.push_on_publish and link.publish_status == ""
    # The project's records hold the link but never the login.
    for path in (root / ".tik").rglob("*.json"):
        assert "sintel-2026" not in path.read_text(encoding="utf-8")
    unlink_project(linked)
    assert project_link(linked.index, "kitsu") is None
    with pytest.raises(TrackerNotLinked, match="not linked to Kitsu"):
        require_link(linked)


def test_dry_run_writes_nothing(linked):
    before = count_records(linked)
    plan = make_sync(linked).plan()
    assert count_records(linked) == before
    assert plan.counts() == {"create": len(TREE), "link": 0, "update": 0, "define": len(DEFINED)}
    assert [c.path for c in plan.changes if c.op != "define"] == TREE
    defines = {c.name: c.metadata["type"] for c in plan.changes if c.op == "define"}
    assert defines == DEFINED
    hero = next(c for c in plan.changes if c.path == "Assets/Character/Hero")
    assert hero.detail == "New task from Kitsu asset 'Hero'"
    sh10 = next(c for c in plan.changes if c.path == "Shots/SQ010/SH0010")
    assert sh10.detail.endswith("(end_frame 1048, fps 24, start_frame 1001)")
    (canceled,) = plan.findings
    assert canceled.code == "canceled" and canceled.path == "Assets/Prop/Old Tree"
    assert paths(linked) == []


def test_sync_creates_tm4s_layout_with_links_and_metadata(linked, logged_in, root):
    result = sync(linked)
    assert result.failed == []
    assert len(result.applied) == len(TREE) + len(DEFINED)
    assert paths(linked) == TREE
    assets = find(linked, "Assets")
    assert linked.subproject_type(assets.id) == "asset"
    assert linked.subproject_type(find(linked, "Shots/SQ010").id) == "sequence"
    hero = find(linked, "Assets/Character/Hero")
    link = record_link(linked.index, hero, "kitsu")
    assert (link.entity, link.id, link.name) == ("asset", logged_in.find("Hero")["id"], "Hero")
    modeling = find(linked, "Assets/Character/Hero/Modeling")
    task = logged_in.task("Hero", "Modeling")
    assert record_link(linked.index, modeling, "kitsu").id == task["id"]
    # TM4's metadata pairing, typed by TM4's definitions; the sequence's fps is inherited.
    sh10 = linked.metadata(find(linked, "Shots/SQ010/SH0010").id).values
    assert (sh10["start_frame"], sh10["end_frame"], sh10["fps"]) == (1001, 1048, 24.0)
    sh20 = linked.metadata(find(linked, "Shots/SQ010/SH0020").id)
    assert sh20.item("fps").source.label == "SQ010"
    # Works are named after the records, as for anything made by hand.
    work = linked.create_work(modeling.id, "main", "maya")
    assert work.body["name"] == "Hero_Modeling_main"


def test_resync_is_idempotent(linked):
    sync(linked)
    before = count_records(linked)
    plan = make_sync(linked).plan()
    assert plan.changes == []
    assert [f.code for f in plan.findings] == ["canceled"]
    sync(linked)
    assert count_records(linked) == before
    assert paths(linked) == TREE


def test_a_rename_on_kitsu_becomes_a_label(linked, logged_in, root):
    sync(linked)
    hero = find(linked, "Assets/Character/Hero")
    work = linked.create_work(find(linked, "Assets/Character/Hero/Modeling").id, "", "maya")
    logged_in.rename(logged_in.find("Hero")["id"], "Sintel")
    logged_in.rename(logged_in.find("SQ020")["id"], "SQ020_cave")
    plan = make_sync(linked).plan()
    assert [(c.op, c.path) for c in plan.changes] == [
        ("update", "Assets/Character/Hero"),
        ("update", "Shots/SQ020"),
    ]
    assert "Renamed on Kitsu: 'Hero' -> 'Sintel'" in plan.changes[0].detail
    make_sync(linked).apply(plan)
    linked.refresh()
    assert linked.label(hero.id) == "Sintel"
    # A label only: the record keeps its name, so folders and work names do not move.
    assert linked.get(hero.id).body["name"] == "Hero"
    assert linked.get(work.id).body["name"] == "Hero_Modeling"
    assert "Assets/Character/Sintel/Modeling" in paths(linked)
    assert make_sync(linked).plan().changes == []


def test_a_rename_in_tm5_is_kept(linked):
    sync(linked)
    hero = find(linked, "Assets/Character/Hero")
    linked.rename(hero.id, "Sintel (hero)")
    assert make_sync(linked).plan().changes == []
    sync(linked)
    assert linked.label(hero.id) == "Sintel (hero)"


def test_gone_from_kitsu_is_reported_not_deleted(linked, logged_in):
    sync(linked)
    logged_in.delete(logged_in.find("SH0020")["id"])
    logged_in.delete(logged_in.task("Hero", "Shading")["id"])
    plan = make_sync(linked).plan()
    assert plan.changes == []
    missing = {f.path: f.message for f in plan.findings if f.code == "missing"}
    # The shot is reported once, not again for its category.
    assert sorted(missing) == ["Assets/Character/Hero/Shading", "Shots/SQ010/SH0020"]
    assert missing["Shots/SQ010/SH0020"] == (
        "Gone from Kitsu: its Kitsu shot was deleted there. It stays in TM5 with its work."
    )
    sync(linked)
    assert paths(linked) == TREE


def test_cancelled_on_kitsu_is_kept_and_reported(linked, logged_in):
    sync(linked)
    logged_in.cancel(logged_in.find("Sword")["id"])
    plan = make_sync(linked).plan()
    assert plan.changes == []
    codes = {(f.code, f.path) for f in plan.findings}
    assert ("canceled", "Assets/Prop/Sword") in codes
    sync(linked)
    assert "Assets/Prop/Sword" in paths(linked)


def test_new_entities_on_kitsu_are_added(linked, logged_in):
    sync(linked)
    logged_in.add_shot("SH0040", "SQ020", frame_in=1001, frame_out=1010)
    logged_in.add_task("SH0040", "Animation")
    logged_in.add_task("Scales", "Rigging")
    plan = make_sync(linked).plan()
    assert [(c.op, c.path) for c in plan.changes] == [
        ("create", "Assets/Character/Scales/Rigging"),
        ("create", "Shots/SQ020/SH0040"),
        ("create", "Shots/SQ020/SH0040/Animation"),
    ]
    make_sync(linked).apply(plan)
    assert linked.metadata(find(linked, "Shots/SQ020/SH0040").id).values["end_frame"] == 1010


def test_metadata_changed_on_kitsu_is_updated_local_overrides_kept(linked, logged_in):
    sync(linked)
    sh10 = find(linked, "Shots/SQ010/SH0010")
    sh20 = find(linked, "Shots/SQ010/SH0020")
    linked.set_metadata(sh20.id, "end_frame", 1080)  # a local override, Kitsu unchanged
    logged_in.set_data(logged_in.find("SH0010")["id"], frame_out="1060")
    plan = make_sync(linked).plan()
    assert [(c.path, c.detail) for c in plan.changes] == [
        ("Shots/SQ010/SH0010", "end_frame 1048 -> 1060")
    ]
    make_sync(linked).apply(plan)
    assert linked.metadata(sh10.id).values["end_frame"] == 1060
    assert linked.metadata(sh20.id).values["end_frame"] == 1080


def test_existing_records_are_adopted_by_label(linked, logged_in):
    project = linked.index.records("project")[0]
    assets = linked.create_subproject(project.id, "assets", "asset")  # by hand, other case
    character = linked.create_subproject(assets.id, "Character", "asset")
    hero = linked.create_task(character.id, "Hero", ["Modeling", "Lookdev"])
    plan = make_sync(linked).plan()
    links = [(c.op, c.path) for c in plan.changes if c.op == "link"]
    assert links == [
        ("link", "Assets"),
        ("link", "Assets/Character"),
        ("link", "Assets/Character/Hero"),
        ("link", "Assets/Character/Hero/Modeling"),
    ]
    make_sync(linked).apply(plan)
    assert record_link(linked.index, linked.get(hero.id), "kitsu").name == "Hero"
    # The hand-made category Kitsu does not know stays, unlinked.
    assert "assets/Character/Hero/Lookdev" in paths(linked)
    assert make_sync(linked).plan().changes == []


def test_deleted_in_tm5_is_reported_not_restored(linked):
    sync(linked)
    sword = find(linked, "Assets/Prop/Sword")
    linked.delete(sword.id)
    plan = make_sync(linked).plan()
    assert plan.changes == []
    (finding,) = [f for f in plan.findings if f.code == "deleted_here"]
    assert finding.path == "Assets/Prop/Sword"
    assert "restore it to sync it again" in finding.message
    sync(linked)
    assert linked.is_deleted(sword.id)


def test_a_deleted_sequence_is_reported_once_not_for_each_shot(linked):
    sync(linked)
    sequence = find(linked, "Shots/SQ010")
    linked.delete(sequence.id)
    plan = make_sync(linked).plan()
    assert plan.changes == []
    (finding,) = [f for f in plan.findings if f.code == "deleted_here"]
    assert finding.path == "Shots/SQ010"


def test_a_name_taken_by_a_deleted_record_is_reported(linked):
    project = linked.index.records("project")[0]
    shots = linked.create_subproject(project.id, "Shots", "shot")
    old = linked.create_subproject(shots.id, "SQ020", "sequence")
    linked.delete(old.id)
    plan = make_sync(linked).plan()
    taken = [f for f in plan.findings if f.code == "taken"]
    assert [f.path for f in taken] == ["Shots/SQ020"]
    assert "deleted subproject 'SQ020'" in taken[0].message
    result = make_sync(linked).apply(plan)
    assert result.failed == []
    assert "Shots/SQ020/SH0030" not in paths(linked)


def test_a_record_linked_to_something_else_is_not_reused(linked, logged_in):
    sync(linked)
    hero = find(linked, "Assets/Character/Hero")
    logged_in.delete(logged_in.find("Hero")["id"])
    new = logged_in.find("Scales")
    logged_in.rename(new["id"], "Hero2")
    logged_in.data["assets"].append(
        {**logged_in.find("Hero2"), "id": "11111111-2222-4333-8444-555555555555", "name": "Hero"}
    )
    plan = make_sync(linked).plan()
    elsewhere = [f for f in plan.findings if f.code == "linked_elsewhere"]
    assert [f.record_id for f in elsewhere] == [hero.id]


def test_two_colliding_names_adopt_the_hand_made_record_once(linked, logged_in):
    project = linked.index.records("project")[0]
    assets = linked.create_subproject(project.id, "Assets", "asset")
    character = linked.create_subproject(assets.id, "Character", "asset")
    hero = linked.create_task(character.id, "Hero", ["Modeling"])
    first = logged_in.find("Hero")
    second = {**first, "id": "11111111-2222-4333-8444-555555555555", "name": "hero"}
    logged_in.data["assets"].append(second)
    plan = make_sync(linked).plan()
    (adopted,) = [c.tracker_id for c in plan.changes if c.record_id == hero.id]
    (duplicate,) = [f for f in plan.findings if f.code == "duplicate"]
    assert {adopted, duplicate.tracker_id} == {first["id"], second["id"]}
    make_sync(linked).apply(plan)
    assert record_link(linked.index, linked.get(hero.id), "kitsu").id == adopted
    # The adopted entity keeps its link; only the other one is reported from now on.
    again = make_sync(linked).plan()
    elsewhere = [f.tracker_id for f in again.findings if f.code == "linked_elsewhere"]
    assert elsewhere == [duplicate.tracker_id]


def test_a_move_on_kitsu_matched_in_tm5_is_in_sync(linked, logged_in):
    sync(linked)
    shot = logged_in.find("SH0010")
    with logged_in.lock:
        shot["parent_id"] = logged_in.find("SQ020", "sequences")["id"]
    logged_in.changed()
    moved = [f.path for f in make_sync(linked).plan().findings if f.code == "moved"]
    assert moved == ["Shots/SQ010/SH0010"]
    linked.move(find(linked, "Shots/SQ010/SH0010").id, find(linked, "Shots/SQ020").id)
    assert [f for f in make_sync(linked).plan().findings if f.code == "moved"] == []


def test_a_move_only_in_tm5_is_reported(linked, logged_in):
    sync(linked)
    sh20 = find(linked, "Shots/SQ010/SH0020")
    linked.move(sh20.id, find(linked, "Shots/SQ020").id)
    plan = make_sync(linked).plan()
    assert [f.path for f in plan.findings if f.code == "moved"] == ["Shots/SQ020/SH0020"]
    # A rename on Kitsu is checked against the siblings it has now, under SQ020.
    logged_in.rename(logged_in.find("SH0020")["id"], "SH0030")
    plan = make_sync(linked).plan()
    taken = [f for f in plan.findings if f.code == "taken"]
    assert [f.record_id for f in taken] == [sh20.id]
    make_sync(linked).apply(plan)
    assert linked.label(sh20.id) == "SH0020"


def test_link_another_engine_sees_and_a_second_sync_from_there_changes_nothing(linked, root):
    sync(linked)
    other = Engine.open(root, ARDA, host="ws2")
    assert len(record_links(other.index, "kitsu")) == len(TREE)
    assert make_sync(other).plan().changes == []


def test_plan_order_keeps_tm4s_tree_whatever_order_the_tracker_lists(linked):
    """Children come in (name, id) order under each parent, orphans after them."""
    from tik_manager5.trackers.port import TrackerEntity, TrackerSnapshot, TrackerTask

    syncer = make_sync(linked)
    project = syncer.tracker.project(syncer.link.project_id)
    entities = [
        TrackerEntity("t2", "asset_type", "Prop"),
        TrackerEntity("a3", "asset", "sword", "t2"),
        TrackerEntity("e2", "episode", "EP02"),
        TrackerEntity("s9", "shot", "SH0030", "q1"),
        TrackerEntity("a1", "asset", "Hero", "t1"),
        TrackerEntity("q3", "sequence", "SQ030"),
        TrackerEntity("s2", "shot", "SH0010", "q2"),
        TrackerEntity("t3", "asset_type", "Empty"),
        TrackerEntity("a4", "asset", "Stray", "t-gone"),
        TrackerEntity("q1", "sequence", "SQ010", "e1"),
        TrackerEntity("s1", "shot", "sh0020", "q1"),
        TrackerEntity("e1", "episode", "EP01"),
        TrackerEntity("s4", "shot", "SH0040", "q-gone"),
        TrackerEntity("q2", "sequence", "SQ020", "e2"),
        TrackerEntity("a2", "asset", "Bat", "t1"),
        TrackerEntity("s3", "shot", "SH0010", "q1"),
        TrackerEntity("q4", "sequence", "SQ005", "e-gone"),
        TrackerEntity("t1", "asset_type", "Character"),
        TrackerEntity("s5", "shot", "SH0050", "q3"),
    ]
    tasks = [
        TrackerTask("k1", "a1", "Modeling"),
        TrackerTask("k2", "q1", "Layout"),
        TrackerTask("k3", "s1", "Animation"),
    ]
    plan = syncer.plan(TrackerSnapshot(project, tuple(entities), tuple(tasks)))
    assert [(c.op, c.tracker_id, c.path) for c in plan.changes if c.op != "define"] == [
        ("create", "assets", "Assets"),
        ("create", "t1", "Assets/Character"),
        ("create", "a2", "Assets/Character/Bat"),
        ("create", "a1", "Assets/Character/Hero"),
        ("create", "k1", "Assets/Character/Hero/Modeling"),
        ("create", "t2", "Assets/Prop"),
        ("create", "a3", "Assets/Prop/sword"),
        ("create", "a4", "Assets/Stray"),
        ("create", "shots", "Shots"),
        ("create", "e1", "Shots/EP01"),
        ("create", "q1", "Shots/EP01/SQ010"),
        ("create", "q1", "Shots/EP01/SQ010/SQ010"),
        ("create", "k2", "Shots/EP01/SQ010/SQ010/Layout"),
        ("create", "s3", "Shots/EP01/SQ010/SH0010"),
        ("create", "s1", "Shots/EP01/SQ010/sh0020"),
        ("create", "k3", "Shots/EP01/SQ010/sh0020/Animation"),
        ("create", "s9", "Shots/EP01/SQ010/SH0030"),
        ("create", "e2", "Shots/EP02"),
        ("create", "q2", "Shots/EP02/SQ020"),
        ("create", "s2", "Shots/EP02/SQ020/SH0010"),
        ("create", "q4", "Shots/SQ005"),
        ("create", "q3", "Shots/SQ030"),
        ("create", "s5", "Shots/SQ030/SH0050"),
        ("create", "s4", "Shots/SH0040"),
    ]
    assert plan.findings == []
