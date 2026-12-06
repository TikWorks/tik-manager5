"""Storage facts in records and the one ``locate()`` resolver (TM5-131, decision 0014)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine, GrantPolicy, actor_for
from tik_manager5.engine.auth import ACTIONS
from tik_manager5.localization import (
    STORAGE,
    LocalArea,
    area_name,
    badge,
    check_cache_folder,
    find_area_root,
)
from tik_manager5.localization.actions import write_storage
from tik_manager5.localization.storage import FileUnreachable, check_storage_value

from .conftest import ADAM, ARDA, FakeSceneHandler


def _setup(engine):
    project = engine.create_project("Demo")
    task = engine.create_task(project.id, "hero", ["Model"])
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    return work


def save_local(engine, work, content="scene"):
    """A work version saved into this machine's area, as a localized save writes it."""
    origin = engine.new_work_version(work.id, FakeSceneHandler(content="x"))
    rel = origin.body["scene_path"].replace("_v", "_lv")
    area = engine.local_area()
    area.ensure(engine.project_root, engine.ctx.host)
    path = area.path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    body = dict(origin.body, number=origin.body["number"] + 100, scene_path=rel, storage="local")
    return engine.ctx.write(Record.new("work_version", work.id, engine.principal.id, body))


@pytest.fixture(params=["memory", "file"])
def two_machines(request, backend, tmp_path):
    """Arda on ARDA-PC and Adam on ADAM-PC, one project folder, a Local Cache Folder each."""
    root = tmp_path / "project"
    root.mkdir()

    def make(principal, host):
        folder = tmp_path / f"cache-{host}"
        if request.param == "file":
            return Engine.open(root, principal, host=host, studio=None, local_files=folder)
        from tik_manager5.store.memory import MemoryStore

        store = MemoryStore(actor_for(principal, host), backend)
        return Engine(store, root, principal, studio=None, local_files=folder)

    arda = make(ARDA, "ARDA-PC")
    work = _setup(arda)
    adam = make(ADAM, "ADAM-PC")
    adam.refresh()
    arda.make = make
    return arda, adam, work


def test_storage_fields_are_declared():
    from tik_manager5.core.annotations import ANNOTATION_FIELDS, RESERVED_ANNOTATION_FIELDS

    assert {"storage", "sync_request"} <= ANNOTATION_FIELDS
    assert "storage" in RESERVED_ANNOTATION_FIELDS
    assert "sync_request" not in RESERVED_ANNOTATION_FIELDS
    for action in ("send_version", "mark_lost", "request_send", "purge_files"):
        assert action in ACTIONS


def test_storage_values_are_checked():
    assert check_storage_value({"state": "origin", "sha256": "a" * 64, "size": 3}) == {
        "state": "origin",
        "sha256": "a" * 64,
        "size": 3,
    }
    for bad in ({"state": "moved"}, {"state": "origin", "sha256": "xyz"}, "origin"):
        with pytest.raises(ValueError):
            check_storage_value(bad)


def test_storage_is_reserved_and_only_on_versions(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    with pytest.raises(ValueError, match="written by its own commands"):
        engine.annotate(version.id, STORAGE, {"state": "lost"})
    with pytest.raises(Exception, match="only a version"):
        engine.annotate(shot["work"].id, "sync_request", {"note": "please"})


def test_with_localization_off_nothing_changes(engine, shot, handler, tmp_path):
    version = engine.new_work_version(shot["work"].id, handler)
    assert "storage" not in version.body
    found = engine.locate(version.id)
    assert found.where == "origin" and found.reachable
    assert found.path == tmp_path / version.body["scene_path"]
    assert engine.open_work_version(version.id).abs_path == found.path
    state = engine.storage_state([version.id])[version.id]
    assert state["where"] == "origin" and state["badge"] == "At studio"
    assert engine.localization().enabled is False
    assert engine.localization().publish_staging == "direct"


def test_locate_table(two_machines):
    """origin, local, elsewhere, not_here_yet, lost, purged and missing, on both stores."""
    arda, adam, work = two_machines
    at_origin = arda.new_work_version(work.id, FakeSceneHandler())
    local = save_local(arda, work)
    adam.refresh()

    # At the studio, for everyone.
    for engine in (arda, adam):
        found = engine.locate(at_origin.id)
        assert (found.where, found.at_origin, found.reachable) == ("origin", True, True)

    # Saved on ARDA-PC: local there, elsewhere for Adam (never "missing", TM4's red warning).
    mine = arda.locate(local.id)
    assert mine.where == "local" and mine.local_copy and mine.path.read_text() == "scene"
    assert "not sent" in mine.reason
    theirs = adam.locate(local.id)
    assert (theirs.where, theirs.host, theirs.owner, theirs.path) == (
        "elsewhere",
        "ARDA-PC",
        "arda",
        None,
    )
    assert theirs.reason == f"v{local.body['number']:03d} was saved on ARDA-PC by arda; " + (
        "not sent to the studio yet."
    )
    assert adam.storage_state([local.id])[local.id]["badge"] == "On ARDA-PC (not sent)"
    with pytest.raises(FileUnreachable, match="ARDA-PC"):
        adam.open_work_version(local.id)

    # Sent (the storage annotation) but the file has not reached this machine yet.
    write_storage(
        arda, local.id, {"state": "origin", "sha256": "b" * 64, "size": 5}, "send_version"
    )
    adam.refresh()
    assert adam.locate(local.id).where == "not_here_yet"
    # ... and once it is at origin, it is at the studio.
    origin_path = arda.ctx.abs_path(local.body["scene_path"])
    origin_path.parent.mkdir(parents=True, exist_ok=True)
    origin_path.write_text("scene")
    assert adam.locate(local.id).where == "origin"

    # Lost: declared by its owner; a teammate sees who and why.
    lost = save_local(arda, work)
    for path in (arda.locate(lost.id).local_path,):
        path.unlink()
    arda.mark_lost(lost.id, "disk died")
    adam.refresh()
    found = adam.locate(lost.id)
    assert found.where == "lost" and "disk died" in found.reason
    assert adam.storage_state([lost.id])[lost.id]["where"] == "lost"

    # Purged at the studio.
    purged = arda.new_work_version(work.id, FakeSceneHandler())
    arda.ctx.abs_path(purged.body["scene_path"]).unlink()
    write_storage(arda, purged.id, {"state": "purged", "reason": "cleanup"}, "purge_files")
    assert arda.locate(purged.id).where == "missing"
    assert "purged" in arda.locate(purged.id).reason

    # Missing: an origin version whose file is gone.
    gone = arda.new_work_version(work.id, FakeSceneHandler())
    arda.ctx.abs_path(gone.body["scene_path"]).unlink()
    found = arda.locate(gone.id)
    assert found.where == "missing" and found.path is None and "missing" in found.reason
    # A local version whose copy vanished from its own machine is missing there too.
    vanished = save_local(arda, work)
    arda.locate(vanished.id).local_path.unlink()
    assert arda.locate(vanished.id).where == "missing"


def test_facts_beat_claims(two_machines):
    arda, adam, work = two_machines
    version = arda.new_work_version(work.id, FakeSceneHandler())
    with pytest.raises(ValueError, match="not lost"):
        arda.mark_lost(version.id)
    write_storage(arda, version.id, {"state": "lost", "reason": "oops"}, "mark_lost")
    assert arda.locate(version.id).where == "origin"


def test_storage_state_reads_records_only(engine, shot, handler, monkeypatch):
    version = engine.new_work_version(shot["work"].id, handler)
    monkeypatch.setattr(Path, "exists", lambda self: pytest.fail("no file system call"))
    monkeypatch.setattr(Path, "is_file", lambda self: pytest.fail("no file system call"))
    assert engine.storage_state([version.id])[version.id]["where"] == "origin"


def test_ask_to_send_and_mark_lost_per_host(two_machines):
    arda, adam, work = two_machines
    local = save_local(arda, work)
    other = save_local(arda, work)
    adam.refresh()
    adam.request_send(local.id, "need it for lighting")
    arda.refresh()
    asked = arda.sync_requests(owner="arda")
    assert [(r["record_id"], r["by"], r["note"]) for r in asked] == [
        (local.id, "adam", "need it for lighting")
    ]
    assert arda.storage_state([local.id])[local.id]["requests"] == 1
    at_origin = arda.new_work_version(work.id, FakeSceneHandler())
    with pytest.raises(ValueError, match="needs no send"):
        adam.request_send(at_origin.id)

    # ARDA-PC died: Adam cannot mark Arda's versions without configure under grants...
    with pytest.raises(PermissionDenied):
        adam_engine = Engine(
            adam.store, adam.project_root, ADAM, GrantPolicy(adam.store), studio=None
        )
        adam_engine.mark_host_lost("ARDA-PC", "disk died")
    # ... Arda (on a new machine) can: every unsent version from ARDA-PC at once.
    new_pc = arda.make(ARDA, "ARDA-NEW")
    written = new_pc.mark_host_lost("ARDA-PC", "disk died")
    assert {a.parent_id for a in written} == {local.id, other.id}
    assert new_pc.locate(local.id).where == "lost"
    assert new_pc.sync_requests() == []  # a lost version asks nothing any more


def test_area_is_keyed_by_project_id(tmp_path):
    a = LocalArea(tmp_path, "01900000-0000-7000-8000-00000000abcd", "Show")
    b = LocalArea(tmp_path, "01900000-0000-7000-8000-00000000ef01", "Show")
    assert a.root != b.root
    assert area_name("Show", "01900000-0000-7000-8000-00000000abcd") == "Show-00000000abcd"
    a.ensure(tmp_path / "origin", "PC")
    marker = a.read_marker()
    assert marker["project_id"] == a.project_id and marker["origin_roots"] == {
        "PC": str(tmp_path / "origin")
    }
    scene = a.path("hero/Model/maya/main/main_v001.ma")
    scene.parent.mkdir(parents=True)
    scene.write_text("x")
    root, data = find_area_root(scene)
    assert root == a.root and data["project_id"] == a.project_id


def test_context_for_path_maps_a_local_scene_back(two_machines):
    arda, _adam, work = two_machines
    local = save_local(arda, work)
    path = arda.locate(local.id).path
    found = arda.context_for_path(path)
    assert found is not None and found.work_version_id == local.id
    assert found.abs_path == path


def test_cache_folder_checks(tmp_path):
    good = tmp_path / "cache"
    assert check_cache_folder(good, min_free=0) == []
    project = tmp_path / "proj"
    (project / ".tik" / "run").mkdir(parents=True)  # a sidecar runtime folder, no store
    assert check_cache_folder(project / "local", min_free=0) == []
    (project / ".tik" / "records").mkdir()
    problems = check_cache_folder(project / "local", min_free=0)
    assert any("Tik Manager project" in p for p in problems)
    assert any(
        "project folder" in p
        for p in check_cache_folder(project / "x", project_roots=[project], min_free=0)
    )
    assert any("Dropbox" in p for p in check_cache_folder(tmp_path / "Dropbox" / "c", min_free=0))
    assert any("free" in p for p in check_cache_folder(good, min_free=1 << 60))


def test_badges():
    assert badge("elsewhere", "BOB-PC") == (
        "On BOB-PC (not sent)",
        "Saved on BOB-PC; not sent to the studio yet.",
    )
    assert badge("origin", dirty=True)[0] == "Changed since sent"


def test_the_picker_offers_a_version_held_only_in_the_local_area(two_machines):
    from tik_manager5.engine.pick import pick_candidates

    arda, adam, work = two_machines
    local = save_local(arda, work)
    assert not (arda.project_root / local.body["scene_path"]).exists()
    number = local.body["number"]
    mine = {x["number"]: x["path"] for x in pick_candidates(arda, work.id)}
    assert mine[number] == arda.ctx.file_path(local).as_posix()
    adam.refresh()
    assert number not in {x["number"] for x in pick_candidates(adam, work.id)}
