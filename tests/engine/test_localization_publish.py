"""Publishes from local work: staged by default, Cache Publish Files as an option
(TM5-134, decision 0014)."""

from __future__ import annotations

import pytest

from tik_manager5.engine import Engine, actor_for
from tik_manager5.engine.errors import PublishError
from tik_manager5.engine.protect import unprotect, writable_files
from tik_manager5.engine.publishing import live_pointer
from tik_manager5.engine.settings import UserSettings
from tik_manager5.localization import send as send_mod
from tik_manager5.localization.send import SendRefused
from tik_manager5.store.memory import MemoryStore
from tik_manager5.store.port import ClaimState

from .conftest import ANIL, ARDA, FakeSceneHandler
from .test_publishing import _extract


@pytest.fixture
def world(backend, tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    def make(principal=ARDA, host="ARDA-PC"):
        store = MemoryStore(actor_for(principal, host), backend)
        return Engine(store, root, principal, studio=None, local_files=tmp_path / f"c-{host}")

    arda = make()
    project = arda.create_project("Show")
    arda.set_setting("localization", "policy", "required")
    task = arda.create_task(project.id, "hero", ["Model"])
    (category,) = arda.children(task.id, "category")
    work = arda.create_work(category.id, "main", "maya")
    version = arda.new_work_version(work.id, FakeSceneHandler(content="scene"))
    return {"make": make, "arda": arda, "work": work, "version": version, "root": root}


def _cache_publishes(engine):
    engine.set_setting("localization", "cache_publishes", True)
    UserSettings.load().set("local_cache", "cache_publishes", True)
    engine.local.forget_settings()


def test_a_staged_publish_is_recorded_only_once_its_package_is_at_the_studio(world):
    arda, version = world["arda"], world["version"]
    seen = {}
    extract = _extract({"model": ("model.abc", b"abc"), "proxy": ("proxy/a.abc", b"p")})

    def extract_and_look(directory):
        seen["directory"] = directory
        seen["records_while_extracting"] = len(arda.index.records("publish_version"))
        return extract(directory)

    real_copy = send_mod._copy_file

    def copy(src, dst, progress=None):
        seen.setdefault("presence", arda.store.read_presence(publish_id))
        seen.setdefault("records_while_copying", len(arda.index.records("publish_version")))
        return real_copy(src, dst, progress)

    from tik_manager5.engine.publishing import publish_id_for

    publish_id = publish_id_for(world["work"].id)
    send_mod._copy_file = copy
    try:
        record = arda.publish(version.id, extract_and_look, "model", notes="first")
    finally:
        send_mod._copy_file = real_copy
    area = arda.local_area()
    assert seen["directory"].is_relative_to(area.staging)
    assert seen["records_while_extracting"] == 0 and seen["records_while_copying"] == 0
    assert [p.user for p in seen["presence"]] == ["arda"]
    assert arda.store.read_presence(publish_id) == []  # cleared after the copy
    rel_dir = "hero/Model/maya/publish/hero_Model_main/v001"
    paths = {e["role"]: e["path"] for e in record.body["elements"]}
    assert paths == {"model": f"{rel_dir}/model.abc", "proxy": f"{rel_dir}/proxy/a.abc"}
    assert "storage" not in record.body  # it is at the studio
    package = world["root"] / rel_dir
    assert (package / "model.abc").read_bytes() == b"abc"
    assert (package / "manifest.json").is_file()
    assert not [p for p in package.parent.iterdir() if p.name.startswith(".")]
    assert not seen["directory"].exists()  # staging cleaned
    assert arda.store.read_pointer(live_pointer(record.parent_id)).value == record.id
    assert arda.locate(record.id).where == "origin"
    assert arda.verify_publish_version(record.id) == []
    # The source work version went with it.
    assert arda.index.value(version.id, "storage")["state"] == "origin"


def test_a_failed_upload_leaves_an_abandoned_number_and_no_record(world, monkeypatch):
    arda, version = world["arda"], world["version"]

    def broken(src, dst, progress=None):
        dst.write_bytes(b"half")
        raise OSError("the VPN dropped")

    monkeypatch.setattr(send_mod, "_copy_file", broken)
    with pytest.raises(OSError, match="VPN"):
        arda.publish(version.id, _extract({"model": ("model.abc", b"abc")}), "model")
    assert arda.index.records("publish_version") == []
    rel_dir = world["root"] / "hero/Model/maya/publish/hero_Model_main"
    assert not (rel_dir / "v001").exists()
    assert not [p for p in rel_dir.iterdir() if p.name.startswith(".")]  # temp removed
    from tik_manager5.engine.publishing import publish_id_for

    (claim,) = arda.store.list_claims(publish_id_for(world["work"].id))
    assert claim.state == ClaimState.ABANDONED
    monkeypatch.undo()
    again = arda.publish(version.id, _extract({"model": ("model.abc", b"abc")}), "model")
    assert again.body["number"] == 2  # never reused


def test_a_package_that_does_not_arrive_intact_is_refused(world, monkeypatch):
    arda, version = world["arda"], world["version"]
    real = send_mod._copy_file

    def corrupt(src, dst, progress=None):
        real(src, dst, progress)
        if dst.name == "model.abc":
            dst.write_bytes(b"xyz")

    monkeypatch.setattr(send_mod, "_copy_file", corrupt)
    with pytest.raises(SendRefused, match="did not arrive intact"):
        arda.publish(version.id, _extract({"model": ("model.abc", b"abc")}), "model")
    assert arda.index.records("publish_version") == []


def test_direct_staging_and_submissions_write_at_the_studio(world):
    arda, version = world["arda"], world["version"]
    arda.set_setting("localization", "publish_staging", "direct")
    arda.local.forget_settings()
    ticket = arda.prepare_publish(version.id)
    assert ticket.mode == "direct" and ticket.directory == world["root"] / ticket.rel_dir
    off = arda.publishing.prepare_publish(version.id, arda.principal, local=False)
    assert off.mode == "direct"


def test_a_bad_folder_refuses_a_publish_before_the_claim(world, tmp_path):
    arda = world["arda"]
    arda.local.folder_override = world["root"] / "inside"
    with pytest.raises(Exception, match="Settings > Localization"):
        arda.prepare_publish(world["version"].id)
    from tik_manager5.engine.publishing import publish_id_for

    assert arda.store.list_claims(publish_id_for(world["work"].id)) == []


def test_a_cached_publish_waits_on_this_machine(world):
    arda, version = world["arda"], world["version"]
    _cache_publishes(arda)
    first = arda.publish(version.id, _extract({"model": ("model.abc", b"one")}), "model")
    assert first.body["storage"] == "local"
    calls = []
    arda.publish_hooks.append(lambda engine, record: calls.append(record.id) or "posted")
    second = arda.publish(version.id, _extract({"model": ("model.abc", b"two")}), "model")
    assert second.body["storage"] == "local"
    assert calls == []  # the tracker post waits
    assert any("wait until it is sent" in m for m in arda.publish_messages)
    rel = second.body["elements"][0]["path"]
    assert rel == "hero/Model/maya/publish/hero_Model_main/v002/model.abc"
    assert not (world["root"] / rel).exists()
    assert arda.local_area().path(rel).read_bytes() == b"two"
    assert arda.store.read_pointer(live_pointer(second.parent_id)) is None
    with pytest.raises(PublishError, match="send it to the studio first"):
        arda.set_live_publish_version(second.id)
    with pytest.raises(PublishError, match="send it to the studio first"):
        arda.promote_publish_version(second.id)
    # This machine resolves it; another machine does not see it as live.
    assert arda.resolve(second.parent_id).id == second.id
    anil = world["make"](ANIL, "ANIL-PC")
    assert anil.resolve(second.parent_id) is None
    assert anil.locate(second.id).where == "elsewhere"
    assert arda.locate(second.id).where == "local"

    # Send: the whole package, verified; then live moves forward and the hooks run.
    (result,) = arda.send([second.id])
    assert result.ok and result.outcome == "sent", result.message
    assert (world["root"] / rel).read_bytes() == b"two"
    assert arda.store.read_pointer(live_pointer(second.parent_id)).value == second.id
    assert calls == [second.id]
    assert arda.index.value(second.id, "storage")["elements"] == {
        "model": second.body["elements"][0]["sha256"]
    }
    # Sending the older one later never moves live back.
    (older,) = arda.send([first.id])
    assert older.ok
    assert arda.store.read_pointer(live_pointer(second.parent_id)).value == second.id
    anil.refresh()
    assert anil.resolve(second.parent_id).id == second.id
    assert anil.locate(second.id).where == "origin"
    assert arda.verify_publish_version(second.id) == []
    (again,) = arda.send([second.id])
    assert again.ok and again.outcome == "already"


def test_an_unsent_publish_version_verifies_against_this_machines_copy(world, tmp_path):
    arda, version = world["arda"], world["version"]
    _cache_publishes(arda)
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG fake")
    record = arda.publish(
        version.id, _extract({"model": ("model.abc", b"one")}), "model", thumbnail=image
    )
    assert record.body["storage"] == "local" and record.body["thumbnail_sha256"]
    # The manifest and thumbnail are only here, as the elements are, until sent.
    assert arda.verify_publish_version(record.id) == []
    closure = arda.dependency_closure(record.id, verify=True)
    assert [f["ok"] for f in closure["root"]["files"]] == [True]
    rel_dir = record.body["elements"][0]["path"].rsplit("/", 1)[0]
    manifest = arda.local_area().path(f"{rel_dir}/manifest.json")
    unprotect(manifest)
    manifest.write_bytes(b"not json")
    assert arda.verify_publish_version(record.id) == ["manifest.json is missing or unreadable"]


def test_an_unsent_publish_version_is_never_expected_live(world):
    arda, version = world["arda"], world["version"]
    first = arda.publish(version.id, _extract({"model": ("model.abc", b"one")}), "model")
    _cache_publishes(arda)
    second = arda.publish(version.id, _extract({"model": ("model.abc", b"two")}), "model")
    assert second.body["storage"] == "local"
    assert arda.publishing.expected_pointers(first.parent_id)["live"] == first.id
    assert arda.repair_pointers(dry_run=True) == []
    assert arda.repair_pointers() == []  # no move to a version only this machine has
    (result,) = arda.send([second.id])
    assert result.ok, result.message
    assert arda.publishing.expected_pointers(first.parent_id)["live"] == second.id
    assert arda.store.read_pointer(live_pointer(first.parent_id)).value == second.id


def test_a_version_sent_after_a_set_live_moves_live_on(world):
    arda, version = world["arda"], world["version"]
    v1, _v2 = (
        arda.publish(version.id, _extract({"model": ("model.abc", b"%d" % n)}), "model")
        for n in (1, 2)
    )
    _cache_publishes(arda)
    v3 = arda.publish(version.id, _extract({"model": ("model.abc", b"3")}), "model")
    assert v3.body["storage"] == "local"
    publish = v1.parent_id
    arda.set_live_publish_version(v1.id)
    assert arda.index.current(publish, "live_set").body["value"]["latest_number"] == 2
    (result,) = arda.send([v3.id])
    assert result.ok, result.message
    assert arda.store.read_pointer(live_pointer(publish)).value == v3.id
    assert arda.publishing.expected_pointers(publish)["live"] == v3.id
    assert arda.repair_pointers(dry_run=True) == []
    # Sent before a Set Live, it is covered by the floor: the rollback stays.
    arda.set_live_publish_version(v1.id)
    assert arda.index.current(publish, "live_set").body["value"]["latest_number"] == 3
    assert arda.publishing.expected_pointers(publish)["live"] == v1.id
    assert arda.repair_pointers(dry_run=True) == []


def test_an_unsent_publish_version_takes_no_new_thumbnail_until_sent(world, tmp_path):
    arda, version = world["arda"], world["version"]
    _cache_publishes(arda)
    record = arda.publish(version.id, _extract({"model": ("model.abc", b"one")}), "model")
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG fake")
    package = arda.publishing.package_dir(record)
    with pytest.raises(ValueError, match="send it to the studio first"):
        arda.replace_thumbnail(record.id, image, "file")
    assert not package.exists()
    assert arda.index.value(record.id, "thumbnail") is None
    (result,) = arda.send([record.id])
    assert result.ok and result.outcome == "sent", result.message
    annotation = arda.replace_thumbnail(record.id, image, "file")
    assert (world["root"] / annotation.body["value"]["path"]).parent == package


def test_a_cached_package_is_never_sent_over_a_different_one(world):
    arda, version = world["arda"], world["version"]
    _cache_publishes(arda)
    record = arda.publish(version.id, _extract({"model": ("model.abc", b"one")}), "model")
    folder = world["root"] / record.body["elements"][0]["path"]
    folder.parent.mkdir(parents=True)
    folder.write_bytes(b"not it")
    (result,) = arda.send([record.id])
    assert not result.ok and "different" in result.message
    assert folder.read_bytes() == b"not it"


def test_a_sent_package_is_read_only_at_the_studio(world):
    arda, version = world["arda"], world["version"]
    _cache_publishes(arda)
    record = arda.publish(version.id, _extract({"model": ("model.abc", b"one")}), "model")
    (result,) = arda.send([record.id])
    assert result.ok, result.message
    package = arda.publishing.package_dir(record)
    assert package.is_dir() and writable_files(package) == []
