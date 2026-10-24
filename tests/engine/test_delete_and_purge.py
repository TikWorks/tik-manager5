"""Deleting with a reason, restoring with parents, who may delete, what a delete hides,
and purging deleted files from disk (TM5-148)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.grant_helper import grant
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy
from tik_manager5.engine.errors import NameCollision, ParentDeleted
from tik_manager5.engine.purge import plan, purge

from .conftest import ANIL, FakeSceneHandler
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
    admin.create_principal(project.id, ANIL.id, "user", "anil@studio.test")
    grant(admin, project.id, ANIL.id, project.id, ["write_work_versions"])
    anil = make_engine(ANIL, policy=GrantPolicy(admin.store))
    handler = FakeSceneHandler()
    mine = anil.create_work(shot["category"].id, "mine", "maya")
    v1 = anil.new_work_version(mine.id, handler)
    v2 = anil.new_work_version(mine.id, handler)
    anil.delete_version(v2.id, "bad save")
    anil.restore_version(v2.id)
    admin.refresh()
    admin.publish(v1.id, _extract({"main": ("a.abc", b"x")}), "main")
    anil.refresh()
    with pytest.raises(PermissionDenied, match="'delete' for delete_any"):
        anil.delete_version(v1.id)  # published from: an admin's call (TM4 level 3)
    with pytest.raises(PermissionDenied, match="delete_any"):
        anil.delete_work(mine.id)  # it has publishes now
    arda_version = admin.new_work_version(shot["work"].id, handler)
    anil.refresh()
    with pytest.raises(PermissionDenied, match="delete_any"):
        anil.delete_version(arda_version.id)  # someone else's
    with pytest.raises(PermissionDenied, match="delete_nonempty"):
        anil.delete(shot["task"].id)  # structure holding work stays with admins
    grant(admin, project.id, ANIL.id, project.id, ["delete"])
    anil.delete_version(v1.id)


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


def test_purge_needs_configure(make_engine, shot):
    admin = make_engine()
    project = shot["project"]
    grant(admin, project.id, ANIL.id, project.id, ["publish", "write_work_versions"])
    anil = make_engine(ANIL, policy=GrantPolicy(admin.store))
    with pytest.raises(PermissionDenied, match="delete_nonempty"):
        plan(anil)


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
