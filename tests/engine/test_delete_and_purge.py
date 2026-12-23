"""Deleting with a reason, restoring with parents, who may delete, what a delete hides,
and purging deleted files from disk (TM5-148)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.grant_helper import grant
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy
from tik_manager5.engine.errors import NameCollision, ParentDeleted
from tik_manager5.engine.purge import delete_permanently, plan, preview, purge

from .conftest import ADAM, FakeSceneHandler
from .test_publishing import _extract


def test_a_delete_keeps_who_when_and_why(engine, shot):
    record = engine.delete(shot["shot"].id, "  wrong shot number ")
    info = engine.deleted(shot["shot"].id)
    assert info == {"by": "arda", "at": record.created_at, "reason": "wrong shot number"}
    assert engine.deleted(shot["task"].id) is None  # hidden, not deleted itself
    engine.restore(shot["shot"].id)
    assert engine.deleted(shot["shot"].id) is None


def test_restore_with_parents_revives_the_chain(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    engine.delete_version(version.id)
    engine.delete_work(shot["work"].id)
    engine.delete(shot["task"].id)
    engine.delete(shot["seq"].id)
    with pytest.raises(ParentDeleted):
        engine.restore_version(version.id)
    engine.restore_version(version.id, with_parents=True)
    for record_id in (shot["seq"].id, shot["task"].id, shot["work"].id, version.id):
        assert not engine.is_deleted(record_id)
    # A child that was not deleted itself brings its parents back too.
    engine.delete(shot["seq"].id)
    engine.restore(shot["task"].id, with_parents=True)
    assert not engine.is_deleted(shot["seq"].id)
    with pytest.raises(ValueError, match="is not deleted"):
        engine.restore(shot["task"].id, with_parents=True)


def test_restore_with_parents_checks_every_name_first(engine, shot):
    engine.delete(shot["seq"].id)
    other = engine.create_subproject(shot["project"].id, "SEQ02", "sequence")
    engine.rename(other.id, "SEQ01")  # takes the deleted one's name
    engine.delete(shot["task"].id)
    with pytest.raises(NameCollision, match="already named 'SEQ01'"):
        engine.restore(shot["task"].id, with_parents=True)
    assert engine.is_deleted(shot["seq"].id) and engine.is_deleted(shot["task"].id)


def test_impact_counts_what_a_delete_hides(engine, shot, handler):
    v1 = engine.new_work_version(shot["work"].id, handler)
    engine.new_work_version(shot["work"].id, handler)
    engine.publish(v1.id, _extract({"main": ("a.abc", b"x")}), "main")
    other = engine.create_work(shot["category"].id, "other", "maya")
    engine.delete_work(other.id)  # already hidden: not counted
    assert engine.delete_impact(shot["seq"].id) == {
        "subproject": 1,
        "task": 1,
        "category": 1,
        "work": 1,
        "work_version": 2,
        "publish_version": 1,
    }


def test_authors_delete_their_own_unpublished_work(make_engine, shot):
    admin = make_engine()
    project = shot["project"]
    admin.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(admin, project.id, ADAM.id, project.id, ["write_work_versions"])
    adam = make_engine(ADAM, policy=GrantPolicy(admin.store))
    handler = FakeSceneHandler()
    mine = adam.create_work(shot["category"].id, "mine", "maya")
    v1 = adam.new_work_version(mine.id, handler)
    v2 = adam.new_work_version(mine.id, handler)
    adam.delete_version(v2.id, "bad save")
    adam.restore_version(v2.id)
    admin.refresh()
    admin.publish(v1.id, _extract({"main": ("a.abc", b"x")}), "main")
    adam.refresh()
    with pytest.raises(PermissionDenied, match="'delete' for delete_any"):
        adam.delete_version(v1.id)  # published from: an admin's call (TM4 level 3)
    with pytest.raises(PermissionDenied, match="delete_any"):
        adam.delete_work(mine.id)  # it has publishes now
    arda_version = admin.new_work_version(shot["work"].id, handler)
    adam.refresh()
    with pytest.raises(PermissionDenied, match="delete_any"):
        adam.delete_version(arda_version.id)  # someone else's
    with pytest.raises(PermissionDenied, match="delete_nonempty"):
        adam.delete(shot["task"].id)  # structure holding work stays with admins
    grant(admin, project.id, ADAM.id, project.id, ["delete"])
    adam.delete_version(v1.id)


def _published(engine, shot, handler):
    v1 = engine.new_work_version(shot["work"].id, handler)
    publish_version = engine.publish(v1.id, _extract({"main": ("a.abc", b"abc")}), "main")
    return v1, publish_version


def test_plan_lists_deleted_files_with_sizes_from_the_records(engine, shot, handler):
    v1, publish_version = _published(engine, shot, handler)
    v2 = engine.new_work_version(shot["work"].id, handler)
    assert plan(engine) == []
    engine.delete_version(v2.id, "bad save")
    (single,) = plan(engine)
    assert single.record_id == v2.id
    assert single.path == "SEQ01/SH010/anim/Animation/anim_Animation_main/v002"
    assert single.reason == "bad save"
    assert [f.path for f in single.files] == [v2.body["scene_path"], v2.body["thumbnail"]]
    engine.delete(shot["task"].id)
    (task,) = plan(engine)  # the version goes with the task above it
    assert task.record_id == shot["task"].id
    assert set(task.versions) == {v1.id, v2.id, publish_version.id}
    element = next(f for f in task.files if f.path.endswith("a.abc"))
    assert (element.size, element.sha256) == (3, publish_version.body["elements"][0]["sha256"])
    assert task.size >= 3
    assert plan(engine, under_id=shot["shot"].id)[0].record_id == shot["task"].id
    later = datetime.now(timezone.utc) + timedelta(days=40)
    assert len(plan(engine, older_than_days=30, now=later)) == 1
    assert plan(engine, older_than_days=30) == []


def test_purge_removes_the_files_and_records_what_went(engine, shot, handler, tmp_path):
    v1, publish_version = _published(engine, shot, handler)
    engine.delete(shot["task"].id)
    (item,) = plan(engine)
    scene = tmp_path / v1.body["scene_path"]
    element = tmp_path / publish_version.body["elements"][0]["path"]
    assert scene.is_file() and element.is_file()
    result = purge(engine, [item.record_id])
    assert result.purged == [shot["task"].id]
    assert not scene.exists() and not element.exists()
    assert not element.parent.exists()  # the emptied package folder goes too
    assert result.freed >= 3 and result.missing == []
    engine.refresh()
    marker = engine.index.value(v1.id, "purged")
    assert marker["by"] == "arda"
    (scene_entry, _thumb) = marker["files"]
    assert scene_entry["path"] == v1.body["scene_path"] and len(scene_entry["sha256"]) == 64
    assert engine.index.value(shot["task"].id, "purged")["versions"] == sorted(item.versions)
    assert engine.deleted(shot["task"].id)["purged"]["by"] == "arda"
    assert plan(engine) == []  # nothing left to purge
    with pytest.raises(ValueError, match="purged from disk by arda"):
        engine.restore(shot["task"].id)
    with pytest.raises(ValueError, match="purged"):
        engine.projects.annotate(engine.principal, v1.id, "purged", {"files": []})


def test_purge_skips_what_was_restored_and_reports_missing_files(engine, shot, handler, tmp_path):
    v1, _ = _published(engine, shot, handler)
    v2 = engine.new_work_version(shot["work"].id, handler)
    engine.delete_version(v2.id)
    engine.delete_version(v1.id)
    engine.restore_version(v1.id)
    (tmp_path / v2.body["thumbnail"]).unlink()
    result = purge(engine, [v1.id, v2.id])
    assert result.purged == [v2.id]
    assert result.missing == [v2.body["thumbnail"]]
    assert (tmp_path / v1.body["scene_path"]).is_file()


def test_a_file_that_cannot_be_removed_still_records_what_went(
    engine, shot, handler, tmp_path, monkeypatch
):
    from tik_manager5.engine import purge as purge_module

    v1 = engine.new_work_version(shot["work"].id, handler)
    engine.delete_version(v1.id)
    scene, thumbnail = v1.body["scene_path"], v1.body["thumbnail"]
    real_remove = purge_module._remove

    def remove(eng, entry, *rest):
        if entry.path == thumbnail:  # open in a DCC, or locked on a file server
            raise PermissionError(f"in use: {entry.path}")
        return real_remove(eng, entry, *rest)

    monkeypatch.setattr(purge_module, "_remove", remove)
    result = purge(engine, [v1.id])
    assert result.purged == [v1.id]
    assert not (tmp_path / scene).exists() and (tmp_path / thumbnail).is_file()
    assert [f["path"] for f in result.failed] == [thumbnail]
    assert result.to_dict()["failed"] == result.failed
    engine.refresh()
    marker = engine.index.value(v1.id, "purged")
    assert [f["path"] for f in marker["files"]] == [scene]
    assert len(marker["files"][0]["sha256"]) == 64
    assert [f["path"] for f in marker["failed"]] == [thumbnail]
    with pytest.raises(ValueError, match="purged"):
        engine.restore_version(v1.id)
    # Purgatory offers what was left over; a second purge removes it and keeps both hashes.
    (item,) = plan(engine)
    assert item.record_id == v1.id and [f.path for f in item.files] == [thumbnail]
    monkeypatch.setattr(purge_module, "_remove", real_remove)
    again = purge(engine, [v1.id])
    assert again.purged == [v1.id] and again.failed == []
    assert not (tmp_path / thumbnail).exists()
    engine.refresh()
    marker = engine.index.value(v1.id, "purged")
    assert [f["path"] for f in marker["files"]] == [scene, thumbnail]
    assert marker["failed"] == []
    assert plan(engine) == []


def test_a_version_of_which_nothing_went_stays_restorable(
    engine, shot, handler, tmp_path, monkeypatch
):
    from tik_manager5.engine import purge as purge_module

    engine.new_work_version(shot["work"].id, handler)
    v2 = engine.new_work_version(shot["work"].id, handler)
    engine.delete(shot["task"].id)

    def remove(eng, entry, *rest):  # every file open in a DCC on Windows
        raise PermissionError(f"in use: {entry.path}")

    monkeypatch.setattr(purge_module, "_remove", remove)
    result = purge(engine, [shot["task"].id])
    assert result.purged == [] and result.removed == []
    assert {f["path"] for f in result.failed} >= {v2.body["scene_path"]}
    assert (tmp_path / v2.body["scene_path"]).is_file()
    engine.refresh()
    assert engine.index.value(v2.id, "purged") is None
    assert engine.index.value(shot["task"].id, "purged") is None
    (item,) = plan(engine)  # still offered, for a retry
    assert item.record_id == shot["task"].id and v2.id in item.versions
    engine.projects.restore_with_parents(engine.principal, shot["task"].id)
    engine.refresh()
    assert not engine.index.is_deleted(shot["task"].id)


def test_purging_one_record_reads_only_its_own_files(engine, shot, handler, monkeypatch):
    from tik_manager5.engine import purge as purge_module

    mine = engine.new_work_version(shot["work"].id, handler)
    other_work = engine.create_work(shot["category"].id, "other", "maya")
    theirs = engine.new_work_version(other_work.id, handler)
    engine.delete_work(shot["work"].id)
    engine.delete_work(other_work.id)
    expected = [i for i in plan(engine) if i.record_id == shot["work"].id]
    seen = []
    real_files = purge_module._version_files

    def version_files(eng, version):
        seen.append(version.id)
        return real_files(eng, version)

    monkeypatch.setattr(purge_module, "_version_files", version_files)
    assert purge_module.plan(engine, only={shot["work"].id}) == expected
    result = purge(engine, [shot["work"].id])
    assert set(seen) == {mine.id}  # the other deleted work's files are never statted
    assert result.purged == [shot["work"].id]
    assert engine.project_root.joinpath(theirs.body["scene_path"]).is_file()
    assert [i.record_id for i in plan(engine)] == [other_work.id]


def test_purge_resolves_the_project_root_once_and_still_refuses_outside_paths(
    engine, shot, handler, monkeypatch
):
    from pathlib import Path

    from tik_manager5.engine import purge as purge_module
    from tik_manager5.engine.purge import PurgeFile

    engine.new_work_version(shot["work"].id, handler)
    engine.new_work_version(shot["work"].id, handler)
    engine.delete(shot["task"].id)
    root = engine.project_root
    resolved_root = []
    real_resolve = Path.resolve

    def resolve(self, *args, **kwargs):
        if self == root:
            resolved_root.append(self)
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    result = purge(engine, [shot["task"].id])
    # Once for the purge, once more where pruning climbs up to the root: not per file.
    assert len(result.removed) >= 4 and len(resolved_root) <= 2
    monkeypatch.setattr(Path, "resolve", real_resolve)
    root_resolved = root.resolve()
    for rel in ("../outside.txt", "", "."):
        with pytest.raises(ValueError, match="refusing to purge"):
            purge_module._remove(engine, PurgeFile(rel, 1, None), root_resolved)


def test_artists_purge_only_their_own_unpublished_work(make_engine, shot, handler):
    """Who may purge follows who may delete: the author clears their own unpublished
    work; everything else stays an owner's (``purge``: delete_nonempty)."""
    admin = make_engine()
    project = shot["project"]
    grant(admin, project.id, ADAM.id, project.id, ["publish", "write_work_versions"])
    adam = make_engine(ADAM, policy=GrantPolicy(admin.store))
    mine = adam.create_work(shot["category"].id, "mine", "maya")
    own_v1 = adam.new_work_version(mine.id, handler)
    own_v2 = adam.new_work_version(mine.id, handler)
    theirs = admin.new_work_version(shot["work"].id, handler)
    admin.delete_version(theirs.id)
    adam.delete_version(own_v1.id)
    adam.refresh()
    (item,) = plan(adam)  # only their own
    assert (item.record_id, item.action) == (own_v1.id, "purge_own")
    assert {i.record_id for i in plan(admin)} == {own_v1.id, theirs.id}
    assert purge(adam, [theirs.id]).purged == []  # not theirs: skipped
    with pytest.raises(PermissionDenied, match="delete_nonempty"):
        preview(adam, [theirs.id])
    assert purge(adam, [own_v1.id]).purged == [own_v1.id]
    # Delete Permanently on a version not deleted yet: deleted and purged at once.
    scene = adam.ctx.abs_path(own_v2.body["scene_path"])
    assert scene.exists()
    result = delete_permanently(adam, [own_v2.id], "40 GB cache saved by mistake")
    assert result.purged == [own_v2.id] and not scene.exists()
    assert adam.deleted(own_v2.id)["reason"] == "40 GB cache saved by mistake"
    # Published from: an owner's call.
    v3 = adam.new_work_version(mine.id, handler)
    adam.publish(v3.id, _extract({"main": ("a.abc", b"x")}), "main")
    with pytest.raises(PermissionDenied, match="delete_nonempty"):
        preview(adam, [v3.id])
    (published,) = preview(admin, [v3.id])
    assert published.action == "purge" and not published.deleted


def test_delete_permanently_shows_sizes_then_removes_and_cannot_be_restored(engine, shot, handler):
    v1 = engine.new_work_version(shot["work"].id, handler)
    (item,) = preview(engine, [v1.id])
    assert not item.deleted and item.size > 0 and item.files
    assert engine.deleted(v1.id) is None  # a preview changes nothing
    result = delete_permanently(engine, [v1.id], "too big")
    assert result.freed == item.size and result.purged == [v1.id]
    for f in item.files:
        assert not engine.ctx.abs_path(f.path).exists()
    with pytest.raises(ValueError, match="purged from disk"):
        engine.restore_version(v1.id)
    # A work and its version named together: purged once, as the work.
    v2 = engine.new_work_version(shot["work"].id, handler)
    (work_item,) = preview(engine, [v2.id, shot["work"].id])
    assert work_item.record_id == shot["work"].id and v2.id in work_item.versions
    delete_permanently(engine, [v2.id, shot["work"].id])
    assert engine.is_deleted(shot["work"].id)
    assert not engine.ctx.abs_path(v2.body["scene_path"]).exists()


def _publish_from(engine, work, handler, inputs=None, name="out.ma"):
    version = engine.new_work_version(work.id, handler)
    return engine.publish(version.id, _extract({"main": (name, b"data")}), "main", inputs=inputs)


def _asset_work(engine, shot, task_name, category):
    found = [
        s for s in engine.children(shot["project"].id, "subproject") if s.body["name"] == "Hero"
    ]
    hero = found[0] if found else engine.create_subproject(shot["project"].id, "Hero", "character")
    task = engine.create_task(hero.id, task_name, [category])
    (cat,) = engine.children(task.id, "category")
    return engine.create_work(cat.id, "main", "maya")


def test_a_publish_version_still_used_downstream_is_not_purged_unless_allowed(
    engine, shot, handler
):
    """TM5-175: a publish version another work still uses (in its inputs, or an ingest
    recorded on its work version) is never purged without a person seeing who uses it."""
    from tik_manager5.engine.purge import StillUsed

    model = _asset_work(engine, shot, "model", "Model")
    model_v1 = _publish_from(engine, model, handler, name="model.ma")
    rig = _asset_work(engine, shot, "rig", "Rig")
    rig_v1 = _publish_from(engine, rig, handler, inputs=[model_v1.id], name="rig.ma")
    anim = engine.new_work_version(shot["work"].id, handler)
    engine.record_ingest(anim.id, rig_v1.id, route="dcc.reference", mode="reference")

    (model_item,) = preview(engine, [model_v1.id])
    assert [(u["kind"], u["id"], u["current"]) for u in model_item.used_by] == [
        ("publish_version", rig_v1.id, True)
    ]
    (rig_item,) = preview(engine, [rig_v1.id])
    assert [u["id"] for u in rig_item.used_by] == [anim.id]  # a recorded ingest

    with pytest.raises(StillUsed, match="1 version still use"):
        delete_permanently(engine, [model_v1.id])
    assert engine.deleted(model_v1.id) is None  # refused before anything was written

    engine.delete_version(model_v1.id)
    (planned,) = plan(engine)
    assert planned.used_by
    result = purge(engine, [model_v1.id])
    assert result.purged == [] and result.blocked[0]["record_id"] == model_v1.id
    element = model_v1.body["elements"][0]["path"]
    assert engine.ctx.abs_path(element).exists()

    # Purging what uses it too: nobody is left outside, so it goes.
    (both,) = [i for i in preview(engine, [rig.id]) if i.record_id == rig.id]
    assert [u["id"] for u in both.used_by] == [anim.id]
    engine.delete_version(anim.id)  # a deleted user does not count
    assert preview(engine, [rig_v1.id])[0].used_by == []

    assert purge(engine, [model_v1.id], allow_used=True).purged == [model_v1.id]
    assert not engine.ctx.abs_path(element).exists()


def test_preview_says_which_publish_version_is_live(engine, shot, handler):
    first = _publish_from(engine, shot["work"], handler)
    second = _publish_from(engine, shot["work"], handler)
    (item,) = preview(engine, [second.id])
    assert item.live == [{"number": "v002", "others": 1}]
    assert preview(engine, [first.id])[0].live == []
    (both_first,) = [i for i in preview(engine, [first.id, second.id]) if i.record_id == second.id]
    assert both_first.live == [{"number": "v002", "others": 0}]
    delete_permanently(engine, [second.id])
    assert engine.publishing._resolve_current(first.parent_id).id == first.id


def test_a_thumbnail_written_twice_is_purged_once(engine, shot, handler, tmp_path):
    from tik_manager5.engine.thumbnails import THUMBNAIL

    version = engine.new_work_version(shot["work"].id, handler)
    image = tmp_path / "grab.png"
    image.write_bytes(b"png")
    kept = engine.replace_thumbnail(version.id, image, "file")
    # Keeping one side of a thumbnail conflict writes the same value again.
    engine.projects.annotate(
        engine.principal, version.id, THUMBNAIL, kept.body["value"], reserved=True
    )
    engine.delete_version(version.id)
    (item,) = plan(engine)
    paths = [f.path for f in item.files]
    assert paths.count(kept.body["value"]["path"]) == 1 and len(paths) == len(set(paths))
    result = purge(engine, [version.id])
    assert result.missing == []
    engine.refresh()
    marker = engine.index.value(version.id, "purged")
    assert [f["path"] for f in marker["files"]].count(kept.body["value"]["path"]) == 1
    assert not marker.get("missing")


def test_a_work_deleted_permanently_frees_its_name(engine, shot, handler):
    from tik_manager5.engine.deletion import erased
    from tik_manager5.engine.locations import plan_new_work

    category_id = shot["category"].id
    old = engine.create_work(category_id, "foo", "maya")
    v1 = engine.new_work_version(old.id, handler)
    engine.delete_work(old.id, "wrong asset")
    refused = plan_new_work(engine.ctx, category_id, "foo", "maya", ".ma")
    assert not refused["ok"] and "delete it permanently to free the name" in refused["problem"]
    with pytest.raises(NameCollision, match="delete it permanently"):
        engine.create_work(category_id, "foo", "maya")

    result = delete_permanently(engine, [old.id])
    assert result.purged == [old.id] and erased(engine.index, old.id)
    plan_now = plan_new_work(engine.ctx, category_id, "foo", "maya", ".ma")
    assert plan_now["ok"] and plan_now["existing_work_id"] is None and plan_now["number"] == 1
    new = engine.create_work(category_id, "foo", "maya")
    v1_new = engine.new_work_version(new.id, handler)
    assert v1_new.body["number"] == 1 and v1_new.body["scene_path"] == v1.body["scene_path"]
    assert engine.index.work_version_by_scene_path(v1.body["scene_path"]).id == v1_new.id
    with pytest.raises(ValueError, match="purged from disk"):
        engine.restore_work(old.id)


def test_an_empty_or_already_purged_work_can_be_deleted_permanently(engine, shot, handler):
    from tik_manager5.engine.deletion import erased

    category_id = shot["category"].id
    empty = engine.create_work(category_id, "empty", "maya")
    engine.delete_work(empty.id)
    assert plan(engine) == []  # nothing on disk: the owner's purge list leaves it out
    # Its versions purged one by one first, then the work deleted (and restored once).
    restored = engine.create_work(category_id, "restored", "maya")
    version = engine.new_work_version(restored.id, handler)
    delete_permanently(engine, [version.id])
    engine.delete_work(restored.id)
    engine.restore_work(restored.id)
    engine.delete_work(restored.id)
    result = delete_permanently(engine, [empty.id, restored.id])
    assert sorted(result.purged) == sorted([empty.id, restored.id]) and result.freed == 0
    assert erased(engine.index, empty.id) and erased(engine.index, restored.id)
    engine.create_work(category_id, "empty", "maya")
    engine.create_work(category_id, "restored", "maya")


def test_purged_structure_frees_its_name(engine, shot, handler):
    engine.new_work_version(shot["work"].id, handler)
    engine.delete(shot["shot"].id)
    delete_permanently(engine, [shot["shot"].id])
    again = engine.create_subproject(shot["seq"].id, "SH010", "shot")
    assert engine.label(again.id) == "SH010"


def test_a_partly_failed_purge_keeps_the_name(engine, shot, handler):
    from tik_manager5.engine.deletion import erased

    engine.new_work_version(shot["work"].id, handler)
    engine.delete_work(shot["work"].id)
    engine.projects.annotate(
        engine.principal,
        shot["work"].id,
        "purged",
        {"at": "x", "by": "arda", "files": [], "failed": [{"path": "a", "error": "locked"}]},
        reserved=True,
        action="purge",
    )
    assert not erased(engine.index, shot["work"].id)
    with pytest.raises(NameCollision):
        engine.create_work(shot["category"].id, "main", "maya")


@pytest.mark.parametrize("published", [False, True])
def test_purge_takes_reviews_with_it(engine, make_engine, shot, handler, tmp_path, published):
    from tik_manager5.engine import Principal
    from tik_manager5.engine.reviews import reviews_folder

    john = make_engine(Principal("john", "John Smith", "user"))
    version = engine.new_work_version(shot["work"].id, handler)
    kept = engine.new_work_version(shot["work"].id, handler)
    if published:
        version = engine.publish(version.id, _extract({"main": ("a.abc", b"abc")}), "main")
    picture = tmp_path / "burnt.png"
    picture.write_bytes(b"a png")
    pictures = {}
    for record in (version, kept):
        review = engine.send_to_review(record.id)
        john.refresh()
        notes = [john.add_review_note(review.id, "x", image=picture) for _ in range(2)]
        john.delete_review_note(notes[1].id)  # its picture goes too
        pictures[record.id] = [n.body["image"]["path"] for n in notes]
    engine.refresh()
    folder = reviews_folder(engine, version.id)
    assert len(list(folder.iterdir())) == 2

    result = delete_permanently(engine, [version.id])
    assert set(pictures[version.id]) <= {f.path for f in result.removed}
    assert not folder.exists() and not folder.parent.exists()
    assert all((tmp_path / p).is_file() for p in pictures[kept.id])
    marker = engine.index.value(version.id, "purged")
    hashes = {f["path"]: f["sha256"] for f in marker["files"]}
    assert all(hashes[p] for p in pictures[version.id])

    # The records stay, as every record of a purged version does, but nothing lists them.
    for rebuild in (engine.index.refresh, engine.index.rebuild):
        rebuild()
        assert [n["version_id"] for n in engine.open_review_notes(shot["work"].id)] == [kept.id]
        john.refresh()
        assert [row["version_id"] for row in john.review_queue()] == [kept.id]
    delete_permanently(engine, [shot["work"].id], allow_used=True)
    john.index.rebuild()
    assert john.review_queue() == []
    assert not any((tmp_path / p).exists() for p in pictures[kept.id])
