"""The Local Files page's engine: Make Available Locally, Free Local Space, Verify,
Relink, the Unsent Work report (TM5-136, decision 0014)."""

from __future__ import annotations

import os

import pytest

from tik_manager5.engine import Engine, actor_for
from tik_manager5.engine.protect import unprotect
from tik_manager5.store.memory import MemoryStore

from .conftest import ADAM, ARDA, FakeSceneHandler
from .test_publishing import _extract


@pytest.fixture
def world(backend, tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    def make(principal=ARDA, host="ARDA-PC", folder=None):
        store = MemoryStore(actor_for(principal, host), backend)
        local = folder or tmp_path / f"c-{host}"
        return Engine(store, root, principal, studio=None, local_files=local)

    arda = make()
    project = arda.create_project("Show")
    task = arda.create_task(project.id, "hero", ["Model"])
    (category,) = arda.children(task.id, "category")
    work = arda.create_work(category.id, "main", "maya")
    v1 = arda.new_work_version(work.id, FakeSceneHandler(content="at the studio"))
    published = arda.publish(v1.id, _extract({"model": ("model.abc", b"abc")}), "model")
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    arda.set_setting("localization", "policy", "required")
    adam = make(ADAM, "ADAM-PC")
    adam.refresh()
    return {
        "make": make,
        "arda": arda,
        "adam": adam,
        "task": task,
        "work": work,
        "v1": v1,
        "v2": v2,
        "published": published,
        "root": root,
        "tmp": tmp_path,
    }


def test_make_available_copies_a_task_verified(world):
    adam, published = world["adam"], world["published"]
    results = adam.make_available([world["task"].id])
    v2 = world["v2"]
    assert {(r.record_id, r.outcome) for r in results} == {
        (v2.id, "pulled"),
        (published.id, "pulled"),
    }
    local = adam.local_area().path(v2.body["scene_path"])
    assert local.read_text() == "two"
    found = adam.locate(v2.id)
    assert found.where == "origin" and found.local_copy and found.path == local
    assert adam.open_work_version(v2.id).abs_path == local
    element = adam.local_area().path(published.body["elements"][0]["path"])
    assert element.read_bytes() == b"abc"
    again = adam.make_available([v2.id])
    assert [r.outcome for r in again] == ["already"]


def test_expand_catches_the_index_up_once_for_a_task(world, monkeypatch):
    """Every work below a task resolves its live publish version from one refresh, not
    one share read per work; a publish another machine made before is still seen."""
    from tik_manager5.localization.files import expand

    arda, adam = world["arda"], world["adam"]
    (category,) = arda.children(world["task"].id, "category")
    expected = {world["v2"].id}
    for name in ("b", "c", "d"):
        other = arda.create_work(category.id, name, "maya")
        version = arda.new_work_version(other.id, FakeSceneHandler(content=name))
        pv = arda.publish(version.id, _extract({"model": (f"{name}.abc", b"x")}), "model")
        expected |= {version.id, pv.id}
    newer = arda.publish(world["v2"].id, _extract({"model": ("m2.abc", b"y")}), "model")
    expected.add(newer.id)
    refreshes = []
    real = adam.index.refresh

    def counting(*args, **kwargs):
        refreshes.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(adam.index, "refresh", counting)
    assert {r.id for r in expand(adam, [world["task"].id])} == expected
    assert len(refreshes) == 1
    refreshes.clear()
    assert adam.resolve(newer.parent_id).id == newer.id
    assert len(refreshes) == 1  # other callers still refresh on every resolve


def test_make_available_with_dependencies_brings_what_it_uses(world):
    """TM5-175: a work version that used the publish brings the publish's files too."""
    arda, adam, published = world["arda"], world["adam"], world["published"]
    arda.record_ingest(world["v2"].id, published.id, route="dcc.import")
    adam.refresh()
    plain = adam.make_available([world["v2"].id])
    assert {r.record_id for r in plain} == {world["v2"].id}
    results = adam.make_available([world["v2"].id], with_dependencies=True)
    assert {(r.record_id, r.outcome) for r in results} == {
        (world["v2"].id, "already"),
        (published.id, "pulled"),
    }
    element = adam.local_area().path(published.body["elements"][0]["path"])
    assert element.read_bytes() == b"abc"


def test_a_copy_the_studio_replaced_is_no_longer_read(world):
    adam, arda, v2 = world["adam"], world["arda"], world["v2"]
    adam.make_available([v2.id])
    assert adam.ctx.file_path(v2) == adam.local_area().path(v2.body["scene_path"])
    origin = arda.ctx.abs_path(v2.body["scene_path"])
    origin.write_text("replaced at the studio")
    os.utime(origin, ns=(5, 5))
    assert adam.ctx.file_path(v2) == origin


def test_a_tampered_studio_file_is_not_copied(world):
    adam, v1 = world["adam"], world["v1"]
    (world["root"] / v1.body["scene_path"]).write_text("swapped")
    (result,) = adam.make_available([v1.id])
    assert not result.ok and "does not match its record" in result.message
    local = adam.local_area().path(v1.body["scene_path"])
    assert not local.parent.exists()  # the refused copy leaves no folder or temp behind


def test_make_available_reads_the_studio_file_once(world, monkeypatch):
    """The record carries the sha256: the copy is checked against it, so the studio's
    file is read to copy it and never hashed; an unchanged 'already' never reads it."""
    from tik_manager5.engine import publishing

    adam, published = world["adam"], world["published"]
    rel = published.body["elements"][0]["path"]
    origin = adam.ctx.abs_path(rel)
    local = adam.local_area().path(rel)
    hashed = []
    real = publishing.hash_file

    def counting(path):
        hashed.append(os.path.abspath(path))
        return real(path)

    monkeypatch.setattr(publishing, "hash_file", counting)
    (result,) = adam.make_available([published.id])
    assert result.outcome == "pulled" and local.read_bytes() == b"abc"
    assert str(origin) not in hashed
    hashed.clear()
    (result,) = adam.make_available([published.id])
    assert result.outcome == "already"
    assert str(origin) not in hashed
    # Replaced at the studio since: hashed again and refused, the copy here kept. The
    # published file is read-only (publish.write_protect): only root writes it as it is.
    unprotect(origin)
    origin.write_bytes(b"swapped")
    os.utime(origin, ns=(5, 5))
    (result,) = adam.make_available([published.id])
    assert not result.ok and "does not match its record" in result.message
    assert local.read_bytes() == b"abc"
    assert sorted(p.name for p in local.parent.iterdir()) == [local.name]


def test_a_matching_copy_with_no_pull_row_is_read_once(world, monkeypatch):
    """A local copy that matches its record but was never pulled here (sent from this
    machine, relinked): the studio's file is hashed once and the local copy once, not twice."""
    from tik_manager5.localization import files

    adam, published = world["adam"], world["published"]
    rel = published.body["elements"][0]["path"]
    origin = adam.ctx.abs_path(rel)
    local = adam.local_area().path(rel)
    local.parent.mkdir(parents=True)
    local.write_bytes(b"abc")
    hashed = []
    real = files._hash
    monkeypatch.setattr(files, "_hash", lambda p: hashed.append(str(p)) or real(p))
    (result,) = adam.make_available([published.id])
    assert result.outcome == "already"
    assert sorted(hashed) == sorted([str(origin), str(local)])
    hashed.clear()
    (result,) = adam.make_available([published.id])  # now pulled: the studio is not read
    assert result.outcome == "already" and hashed == [str(local)]
    # A copy here that differs is still replaced by the studio's.
    local.write_bytes(b"old")
    hashed.clear()
    (result,) = adam.make_available([published.id])
    assert result.outcome == "pulled" and local.read_bytes() == b"abc"
    assert hashed.count(str(local)) == 1


@pytest.mark.parametrize("recorded", [True, False])
def test_a_copy_that_cannot_be_put_in_place_leaves_no_temp(world, monkeypatch, recorded):
    """The rename into place fails (the old copy open on Windows, a full disk): refused,
    and the verified hidden temp, a full-size copy, is removed, whether the copy was
    checked against the record's sha256 or hashed at the studio first."""
    from tik_manager5.localization import files

    adam, v2 = world["adam"], world["v2"]
    if not recorded:
        monkeypatch.setattr(files, "_expected", lambda engine, record, role: (None, None))
    real = os.replace

    def locked(src, dst):
        if str(src).endswith(".tiksend"):
            raise PermissionError(13, "in use", str(dst))
        return real(src, dst)

    monkeypatch.setattr(files.os, "replace", locked)
    (result,) = adam.make_available([v2.id])
    assert result.outcome == "refused" and not result.ok
    local = adam.local_area().path(v2.body["scene_path"])
    leftovers = [p.name for p in local.parent.iterdir()] if local.parent.exists() else []
    assert not any(name.endswith(".tiksend") for name in leftovers)


def test_a_folder_that_cannot_be_put_in_place_keeps_the_copy_here(tmp_path, monkeypatch):
    from tik_manager5.localization import files

    local = tmp_path / "cache"
    local.mkdir()
    (local / "a.bin").write_bytes(b"old")
    temp = tmp_path / ".cache.x.tiksend"
    temp.mkdir()
    (temp / "a.bin").write_bytes(b"new")
    real = os.rename

    def locked(src, dst):
        if str(src) == str(temp):
            raise PermissionError(13, "in use", str(dst))
        return real(src, dst)

    monkeypatch.setattr(files.os, "rename", locked)
    with pytest.raises(PermissionError):
        files._place(temp, local)
    assert (local / "a.bin").read_bytes() == b"old"
    assert sorted(p.name for p in tmp_path.iterdir()) == [".cache.x.tiksend", "cache"]
    monkeypatch.setattr(files.os, "rename", real)
    files._place(temp, local)
    assert (local / "a.bin").read_bytes() == b"new"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cache"]


def test_pull_on_open(world):
    adam, v1 = world["adam"], world["v1"]
    opened = adam.open_work_version(v1.id)
    assert opened.abs_path == adam.local_area().path(v1.body["scene_path"])


def test_a_save_over_a_studio_version_goes_to_the_studio(world):
    arda, v2 = world["arda"], world["v2"]
    arda.make_available([v2.id])
    arda.save(v2.id, FakeSceneHandler(content="edited"))
    assert (world["root"] / v2.body["scene_path"]).read_text() == "edited (saved)"
    assert arda.ctx.file_path(v2) == world["root"] / v2.body["scene_path"]


def test_free_local_space_lists_first_and_removes_only_verified_copies(world):
    adam, v1 = world["adam"], world["v1"]
    adam.make_available([v1.id])
    mine = adam.new_work_version(world["work"].id, FakeSceneHandler(content="unsent"))
    plan = {i.record_id: i for i in adam.free_local_space()}
    assert plan[v1.id].action == "remove" and "verified" in plan[v1.id].reason
    assert plan[mine.id].action == "keep" and "send it first" in plan[mine.id].reason
    # Open in a DCC on this machine: kept.
    adam.open_presence(world["work"].id, v1.id)
    assert {i.record_id: i.action for i in adam.free_local_space()}[v1.id] == "keep"
    adam.close_presence()
    removed = adam.free_local_space(dry_run=False)
    assert [i.record_id for i in removed] == [v1.id]
    assert not adam.local_area().path(v1.body["scene_path"]).exists()
    assert adam.locate(mine.id).where == "local"
    # A deleted, never-sent version goes only when ticked, and the loss is recorded.
    adam.delete_version(mine.id, "wrong shot")
    plan = {i.record_id: i for i in adam.free_local_space()}
    assert plan[mine.id].action == "keep" and "tick it" in plan[mine.id].reason
    removed = adam.free_local_space(dry_run=False, include_deleted_unsent=True)
    assert [i.action for i in removed] == ["remove_lost"]
    adam.refresh()
    assert adam.index.value(mine.id, "storage")["state"] == "lost"


def test_a_note_a_crashed_dcc_left_behind_does_not_keep_a_copy(world, monkeypatch):
    """Only a note whose process is gone and which is old is ignored: with either in doubt
    the file is kept (ZBrush never refreshes its note, a container hides its process id)."""
    from tik_manager5.sidecar import discovery
    from tik_manager5.store import presence as notes

    adam, v1, work = world["adam"], world["v1"], world["work"].id
    adam.make_available([v1.id])
    running = {"dcc": True}
    monkeypatch.setattr(discovery, "pid_alive", lambda pid: running["dcc"])
    real_now = notes.utc_now

    def action(at):
        monkeypatch.setattr(notes, "utc_now", lambda: at)
        adam.open_presence(work, v1.id)
        return {i.record_id: i.action for i in adam.free_local_space()}[v1.id]

    old = "2026-01-05T09:00:00.000Z"
    assert action(old) == "keep"  # old, but the DCC still runs
    running["dcc"] = False
    assert action(real_now()) == "keep"  # its process is not seen, but it wrote just now
    assert action("no time") == "keep"
    assert action(old) == "remove"


def test_free_local_space_under_a_limit_keeps_the_recently_used(world):
    adam = world["adam"]
    adam.make_available([world["task"].id])
    plan = adam.free_local_space(limit_gb=1)
    assert all(i.action == "keep" for i in plan)
    assert {i.reason for i in plan} == {"recently used; within the cache limit"}


def test_free_local_space_on_ticked_paths_checks_only_those(world, monkeypatch):
    """Removing a few ticked copies hashes and presence-checks only those (presence once
    per work); a copy gone from disk is still forgotten, and a limit still plans them all."""
    from tik_manager5.localization import files

    adam, v1, v2 = world["adam"], world["v1"], world["v2"]
    adam.make_available([v1.id, v2.id, world["published"].id])
    area, db = adam.local_area(), adam.local.db()
    published = world["published"]
    element = area.path(published.body["elements"][0]["path"])
    element.unlink()
    hashed, presence = [], []
    real_hash, real_presence = files._hash, adam.store.read_presence
    monkeypatch.setattr(files, "_hash", lambda p: hashed.append(str(p)) or real_hash(p))
    monkeypatch.setattr(
        adam.store, "read_presence", lambda w: presence.append(w) or real_presence(w)
    )
    plan = adam.free_local_space()
    assert len(presence) == 1
    assert {i.record_id: i.action for i in plan} == {v1.id: "remove", v2.id: "remove"}
    assert db.file(area.project_id, published.id) is None

    hashed.clear()
    presence.clear()
    chosen = str(area.path(v1.body["scene_path"]))
    removed = adam.free_local_space([chosen], dry_run=False)
    assert [i.record_id for i in removed] == [v1.id]
    assert len(hashed) == 2 and chosen in hashed
    assert len(presence) == 1
    assert area.path(v2.body["scene_path"]).exists()

    hashed.clear()
    removed = adam.free_local_space(
        [str(area.path(v2.body["scene_path"]))], dry_run=False, limit_gb=0
    )
    assert [i.record_id for i in removed] == [v2.id]
    assert len(hashed) == 2


def test_verify_and_relink(world, tmp_path):
    adam, v1 = world["adam"], world["v1"]
    adam.make_available([v1.id])
    assert adam.verify_local() == []
    local = adam.local_area().path(v1.body["scene_path"])
    local.write_text("rot")
    os.utime(local, ns=(7, 7))
    (problem,) = adam.verify_local()
    assert "does not match" in problem["problem"]
    # Move the Local Cache Folder; relink finds the copies again.
    moved = tmp_path / "moved-cache"
    os.rename(world["tmp"] / "c-ADAM-PC", moved)
    adam.local.folder_override = moved
    assert adam.relink_local() >= 1
    assert adam.local.db().file(adam.ctx.project_id(), v1.id) is not None


def test_a_version_with_no_file_is_never_copied_or_relinked(world):
    """A TM4-imported work version without a scene path: Make Available Locally refuses
    it instead of copying the project over the area, Send refuses it, and Relink skips it."""
    from tik_manager5.core.records import Record

    adam = world["adam"]
    body = dict(world["v2"].body, number=9)
    body.pop("scene_path")
    body.pop("scene_sha256", None)
    bare = adam.ctx.write(Record.new("work_version", world["work"].id, "arda", body))
    adam.make_available([world["v1"].id])
    area = adam.local_area()
    unsent = area.path("Assets/unsent_scene.ma")
    unsent.parent.mkdir(parents=True, exist_ok=True)
    unsent.write_text("never sent")
    (result,) = adam.make_available([bare.id])
    assert (result.ok, result.outcome) == (False, "refused")
    assert "no file" in result.message
    assert unsent.read_text() == "never sent"
    assert not (area.root / ".purgatory").exists()
    (sent,) = adam.send([bare.id])
    assert (sent.ok, sent.outcome) == (False, "refused") and "no file" in sent.message
    adam.relink_local()
    assert adam.local.db().file(adam.ctx.project_id(), bare.id) is None


def test_unsent_work_report(world):
    adam = world["adam"]
    version = adam.new_work_version(world["work"].id, FakeSceneHandler())
    world["arda"].refresh()
    world["arda"].request_send(version.id)
    (group,) = world["arda"].unsent_report()
    assert group["owner"] == "adam" and group["host"] == "ADAM-PC"
    assert [(v["record_id"], v["requests"]) for v in group["versions"]] == [(version.id, 1)]


def test_a_version_purged_at_the_studio_reads_as_purged(world):
    from tik_manager5.engine.purge import purge

    arda, v2 = world["arda"], world["v2"]
    arda.delete_version(v2.id, "not needed")
    purge(arda, [v2.id])
    state = arda.storage_state([v2.id])[v2.id]
    assert state["where"] == "missing" and state["state"] == "purged"
    assert "purged" in arda.locate(v2.id).reason


def test_continue_from_reads_a_version_saved_on_this_machine(world):
    arda, work = world["arda"], world["work"]
    v3 = arda.new_work_version(work.id, FakeSceneHandler(content="three"))
    assert v3.body["storage"] == "local"
    v4 = arda.continue_from(v3.id, "again")
    assert v4.body["derived_from"] == v3.id
    assert arda.ctx.file_path(v4).read_text() == "three"
