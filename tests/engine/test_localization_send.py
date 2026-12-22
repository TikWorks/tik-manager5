"""Local saves and a verified Send to Studio (TM5-133, decision 0014)."""

from __future__ import annotations

import os

import pytest

from tik_manager5.core.errors import IncrementVersionRequired
from tik_manager5.engine import Engine, actor_for
from tik_manager5.engine.publishing import hash_file
from tik_manager5.localization import send as send_mod
from tik_manager5.localization.storage import LocalCacheProblem
from tik_manager5.store.memory import MemoryStore

from .conftest import ADAM, ARDA, FakeSceneHandler
from .test_publishing import _extract


@pytest.fixture
def world(backend, tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    def make(principal=ARDA, host="ARDA-PC", folder=None):
        store = MemoryStore(actor_for(principal, host), backend)
        local = folder if folder is not None else tmp_path / f"cache-{host}"
        return Engine(store, root, principal, studio=None, local_files=local)

    arda = make()
    project = arda.create_project("Show")
    arda.set_setting("localization", "policy", "required")
    task = arda.create_task(project.id, "hero", ["Model"])
    (category,) = arda.children(task.id, "category")
    work = arda.create_work(category.id, "main", "maya")
    return {"make": make, "arda": arda, "work": work, "category": category, "root": root}


def test_a_local_save_claims_centrally_and_writes_no_origin_folder(world):
    arda, work = world["arda"], world["work"]
    version = arda.new_work_version(work.id, FakeSceneHandler(content="v1"))
    assert version.body["storage"] == "local"
    rel = version.body["scene_path"]
    assert rel == "hero/Model/maya/hero_Model_main/hero_Model_main_v001.ma"
    origin = arda.ctx.abs_path(rel)
    assert not origin.parent.exists()  # the work folder is not made at the studio
    local = arda.local_area().path(rel)
    assert local.read_text() == "v1"
    assert (arda.project_root / version.body["thumbnail"]).is_file()  # thumbnails: studio
    assert version.body["scene_sha256"] == hash_file(local)[0]
    claims = arda.store.list_claims(work.id)
    assert [(c.number, c.record_id) for c in claims] == [(1, version.id)]
    found = arda.locate(version.id)
    assert found.where == "local" and found.path == local
    assert arda.open_work_version(version.id).abs_path == local
    assert arda.local_area().read_marker()["project_id"] == arda.ctx.project_id()
    assert arda.local.db().file(arda.ctx.project_id(), version.id).state == "local"
    # A save over it writes the local copy.
    handler = FakeSceneHandler(content="v1b")
    arda.save(version.id, handler)
    assert local.read_text() == "v1b (saved)"
    # Numbers stay central: the next one is v002.
    assert arda.new_work_version(work.id, FakeSceneHandler()).body["number"] == 2


def test_without_sqlite_every_file_goes_to_the_studio(world, monkeypatch):
    """Krita's AppImage for Linux: nothing there could keep track of an unsent file."""
    arda, work = world["arda"], world["work"]
    unsent = arda.new_work_version(work.id, FakeSceneHandler(content="v1"))
    monkeypatch.setattr("tik_manager5.core.sqlite.AVAILABLE", False)
    arda.local.forget_settings()
    found = arda.local.effective()
    assert not found.enabled and "SQLite" in found.reason
    assert arda.local.publish_mode() == ("direct", None)
    version = arda.new_work_version(work.id, FakeSceneHandler(content="v2"))
    assert arda.ctx.abs_path(version.body["scene_path"]).read_text() == "v2"
    assert arda.locate(version.id).where == "origin"
    assert arda.locate(unsent.id).where == "local"  # still found on this machine


def test_a_bad_folder_refuses_before_the_claim_and_the_save(world):
    bad = world["root"] / "inside-the-project"
    arda = world["make"](folder=bad)
    handler = FakeSceneHandler()
    with pytest.raises(LocalCacheProblem, match="Settings > Localization"):
        arda.new_work_version(world["work"].id, handler)
    assert handler.saved == []
    assert arda.store.list_claims(world["work"].id) == []


def test_a_bad_folder_refuses_new_work_from_file_before_the_work_is_made(world, tmp_path):
    source = tmp_path / "incoming.ma"
    source.write_text("from a vendor")
    arda = world["make"](folder=world["root"] / "inside-the-project")
    with pytest.raises(LocalCacheProblem, match="Settings > Localization"):
        arda.create_work_from_file(world["category"].id, "vendor", source)
    names = [w.body["name"] for w in arda.children(world["category"].id, "work")]
    assert names == ["hero_Model_main"]  # no empty work holds the name


def test_new_work_from_file_saves_locally_too(world, tmp_path):
    source = tmp_path / "incoming.ma"
    source.write_text("from a vendor")
    _work, version, _created = world["arda"].create_work_from_file(
        world["category"].id, "vendor", source
    )
    assert version.body["storage"] == "local"
    assert world["arda"].locate(version.id).where == "local"


def test_send_is_verified_atomic_and_idempotent(world):
    arda, work = world["arda"], world["work"]
    version = arda.new_work_version(work.id, FakeSceneHandler(content="v1"))
    (result,) = arda.send([version.id])
    assert result.ok and result.outcome == "sent"
    origin = arda.ctx.abs_path(version.body["scene_path"])
    assert origin.read_text() == "v1"
    assert not [p for p in origin.parent.iterdir() if p.name.startswith(".")]  # no temp left
    value = arda.index.value(version.id, "storage")
    assert value["state"] == "origin" and value["sha256"] == hash_file(origin)[0]
    assert value["size"] == 2 and value["machine"] == "ARDA-PC"
    found = arda.locate(version.id)
    assert found.where == "origin" and found.local_copy and not found.dirty
    # Again: nothing copied, nothing new recorded.
    (again,) = arda.send([version.id])
    assert again.ok and again.outcome == "already" and again.annotation_id is None
    assert len(arda.index.annotations(version.id, "storage")) == 1


def test_a_crash_mid_copy_leaves_a_temp_and_the_resend_completes(world, monkeypatch):
    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler(content="big"))
    real = send_mod._copy_file

    def crash(src, dst, progress=None):
        dst.write_bytes(b"b")  # half a file
        raise OSError("the share went away")

    monkeypatch.setattr(send_mod, "_copy_file", crash)
    (failed,) = arda.send([version.id])
    assert not failed.ok and "share went away" in failed.message
    origin = arda.ctx.abs_path(version.body["scene_path"])
    assert not origin.exists()  # nothing half-there under the real name
    assert arda.index.value(version.id, "storage") is None
    monkeypatch.setattr(send_mod, "_copy_file", real)
    (done,) = arda.send([version.id])
    assert done.ok and origin.read_text() == "big"


def test_origin_holding_a_different_file_is_never_replaced(world):
    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler(content="mine"))
    origin = arda.ctx.abs_path(version.body["scene_path"])
    origin.parent.mkdir(parents=True)
    origin.write_text("someone else's")
    (result,) = arda.send([version.id])
    assert not result.ok and "different file" in result.message
    assert origin.read_text() == "someone else's"


def test_a_save_after_the_send_replaces_origin_only_if_unchanged(world):
    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler(content="one"))
    arda.send([version.id])
    local = arda.locate(version.id).local_path
    arda.save(version.id, FakeSceneHandler(content="two"))
    os.utime(local, ns=(1, 1))  # a different modification time, whatever the clock
    assert arda.locate(version.id).dirty
    assert arda.storage_state([version.id])[version.id]["where"] == "origin"
    (result,) = arda.send([version.id])
    assert result.ok and result.outcome == "replaced"
    origin = arda.ctx.abs_path(version.body["scene_path"])
    assert origin.read_text() == "two (saved)"
    assert not arda.locate(version.id).dirty
    # Origin changed behind this machine's back: refused.
    origin.write_text("edited at the studio")
    local.write_text("three")
    (refused,) = arda.send([version.id])
    assert not refused.ok and origin.read_text() == "edited at the studio"


def test_a_replace_that_fails_leaves_origin_and_no_temp(world, monkeypatch):
    from tik_manager5.core.errors import StoreBusy
    from tik_manager5.store.fs import atomic

    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler(content="one"))
    arda.send([version.id])
    local = arda.locate(version.id).local_path
    arda.save(version.id, FakeSceneHandler(content="two"))
    os.utime(local, ns=(1, 1))

    def busy(src, dst):
        raise StoreBusy("the studio file is open")

    monkeypatch.setattr(atomic, "replace", busy)
    (failed,) = arda.send([version.id])
    assert not failed.ok
    origin = arda.ctx.abs_path(version.body["scene_path"])
    assert origin.read_text() == "one"
    assert not [p for p in origin.parent.iterdir() if p.name.endswith(send_mod.TEMP_SUFFIX)]


def test_a_folder_that_cannot_be_put_in_place_is_rolled_back(tmp_path, monkeypatch):
    target = tmp_path / "scene"
    target.mkdir()
    (target / "a.txt").write_text("studio")
    temp = tmp_path / f".scene.x{send_mod.TEMP_SUFFIX}"
    temp.mkdir()
    (temp / "a.txt").write_text("mine")
    real = os.rename

    def refuse(src, dst):
        if str(src) == str(temp):
            raise PermissionError("someone at the studio holds a file")
        real(src, dst)

    monkeypatch.setattr(os, "rename", refuse)
    with pytest.raises(PermissionError):
        send_mod._place_over(temp, target)
    assert (target / "a.txt").read_text() == "studio"
    assert [p.name for p in tmp_path.iterdir()] == ["scene"]


def test_a_frozen_version_is_not_replaced(world):
    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler(content="one"))
    arda.send([version.id])
    arda.set_setting("localization", "publish_staging", "direct")
    arda.local.forget_settings()
    arda.publish(version.id, _extract({"model": ("model.abc", b"abc")}), "model", notes="v1")
    local = arda.locate(version.id).local_path
    local.write_text("changed after publishing")
    with pytest.raises(IncrementVersionRequired):
        send_mod.send_version(arda, version.id)


def test_without_hard_links_the_send_still_lands(world, monkeypatch):
    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler(content="fat"))

    def no_links(src, dst):
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(os, "link", no_links)
    (result,) = arda.send([version.id])
    assert result.ok and arda.ctx.abs_path(version.body["scene_path"]).read_text() == "fat"


def test_only_the_machine_that_holds_it_sends_it(world):
    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler())
    adam = world["make"](ADAM, "ADAM-PC")
    adam.refresh()
    (result,) = adam.send([version.id])
    assert not result.ok and "not on this machine" in result.message
    assert [r.id for r in arda.unsent_versions("ARDA-PC")] == [version.id]
    results = arda.send_all()
    assert [r.record_id for r in results] == [version.id] and results[0].ok
    assert arda.unsent_versions() == []


def test_lost_versions_are_never_sent(world):
    arda = world["arda"]
    version = arda.new_work_version(world["work"].id, FakeSceneHandler())
    arda.locate(version.id).local_path.unlink()
    arda.mark_lost(version.id, "deleted by mistake")
    (result,) = arda.send([version.id])
    assert not result.ok and "lost" in result.message


def test_the_source_is_sent_with_a_publish(world):
    arda = world["arda"]
    arda.set_setting("localization", "publish_staging", "direct")
    version = arda.new_work_version(world["work"].id, FakeSceneHandler(content="src"))
    arda.publish(version.id, _extract({"model": ("model.abc", b"abc")}), "model", notes="first")
    assert arda.index.value(version.id, "storage")["state"] == "origin"
    assert "Sent the source v001 to the studio too." in arda.publish_messages
    # With the policy off for it, the source stays here.
    arda.set_setting("localization", "send_source_on_publish", False)
    arda.local.forget_settings()
    other = arda.new_work_version(world["work"].id, FakeSceneHandler(content="src2"))
    arda.publish(other.id, _extract({"model": ("model.abc", b"abc")}), "model", notes="second")
    assert arda.index.value(other.id, "storage") is None
