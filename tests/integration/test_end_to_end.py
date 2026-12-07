"""The engine over a real FileStore and real files, end to end."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tik_manager5.core.errors import IncrementVersionRequired
from tik_manager5.engine import CacheIndex, Engine, ProjectIndex
from tik_manager5.engine.protect import unprotect
from tik_manager5.engine.publishing import MANIFEST_NAME, live_pointer, promoted_pointer
from tik_manager5.engine.work_versions import latest_pointer
from tik_manager5.store.fs import FileStore
from tik_manager5.store.fs.names import encode_component
from tik_manager5.store.port import ClaimState

from .scenario import ANIL, FakeSceneHandler, answers, build, close, open_engine


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    cache = tmp_path / "cache" / "arda.sqlite"
    ids = build(root, cache)
    return root, cache, ids


def test_layout_on_disk(project):
    root, _, ids = project
    assert (root / ".tik" / "records").is_dir()
    assert (root / ".tik" / "events" / encode_component("arda@ws1")).is_dir()
    assert (root / ".tik" / "events" / encode_component("anil@ws1")).is_dir()
    eng = open_engine(root)
    assert isinstance(eng.store, FileStore)
    assert eng.store.actor == "arda@ws1"
    for record in eng.store.iter_records():
        assert record.host == "ws1"
    v = eng.get(ids["model_latest"])
    # TM4's layout: <subprojects>/<task>/<category>/<dcc>/<work>/<work>_v<NNN>.<ext>
    work_dir = "assets/chair/model/Model/maya/model_Model_main"
    assert v.body["scene_path"] == f"{work_dir}/model_Model_main_v005.ma"
    assert (root / v.body["scene_path"]).is_file()
    assert v.body["thumbnail"] == (
        "assets/chair/model/Model/maya/thumbnails/model_Model_main_v005_thumbnail.jpg"
    )
    assert (root / v.body["thumbnail"]).is_file()
    publish_dir = root / "assets/chair/model/Model/maya/publish/model_Model_main"
    # LIVE and PROMOTED: TM4's stable paths, on by default.
    assert sorted(p.name for p in publish_dir.iterdir()) == ["LIVE", "PROMOTED", "v001", "v002"]


def test_work_versions_claims_and_pointers(project):
    root, cache, ids = project
    eng = open_engine(root, cache=cache)
    assert isinstance(eng.index, CacheIndex)
    work = ids["model_work"]
    numbers = [v.body["number"] for v in eng.index.work_versions(work, include_deleted=True)]
    assert numbers == [1, 2, 3, 4, 5]
    claims = eng.store.list_claims(work)
    assert [(c.number, c.state) for c in claims] == [(n, ClaimState.RECORDED) for n in numbers]
    assert {(c.user, c.host) for c in claims} == {("arda", "ws1")}
    assert eng.store.read_pointer(latest_pointer(work)).value == ids["model_latest"]
    anim_claims = eng.store.list_claims(ids["anim_work"])
    assert [c.state for c in anim_claims] == [
        ClaimState.RECORDED,
        ClaimState.CLAIMING,
        ClaimState.RECORDED,
    ]
    assert [(c.number) for c in eng.abandoned_claims(ids["anim_work"])] == [2]
    close(eng)


def test_save_rules(project):
    root, cache, ids = project
    arda = open_engine(root, cache=cache)
    anil = open_engine(root, ANIL)
    anim_v3 = ids["anim_v3"]
    handler = FakeSceneHandler(content="tweak")
    assert arda.save(anim_v3, handler).id == anim_v3
    scene = root / arda.get(anim_v3).body["scene_path"]
    assert scene.read_text() == "tweak (saved)\n"
    with pytest.raises(IncrementVersionRequired):
        anil.save(anim_v3, handler)  # not the author
    with pytest.raises(IncrementVersionRequired):
        arda.save(ids["model_latest"], handler)  # published: frozen
    v4 = anil.new_work_version(
        ids["anim_work"], handler, derived_from=arda.open_work_version(anim_v3)
    )
    assert v4.body["number"] == 4 and v4.body["derived_from"] == anim_v3
    assert arda.latest_work_version(ids["anim_work"]).id == v4.id
    close(arda)


def test_publish_manifest_hashes_and_resolution(project):
    root, cache, ids = project
    eng = open_engine(root, cache=cache)
    geo1 = eng.get(ids["geo1"])
    package = root / "assets/chair/model/Model/maya/publish/model_Model_main/v001"
    manifest = json.loads((package / MANIFEST_NAME).read_text())
    assert manifest["publish_version_id"] == geo1.id
    assert manifest["publish_id"] == ids["publish"]
    assert manifest["publish_name"] == "model_Model_main"
    assert manifest["elements"] == geo1.body["elements"]
    for element in geo1.body["elements"]:
        data = (root / element["path"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == element["sha256"]
        assert len(data) == element["size"]
    assert eng.verify_publish_version(geo1.id) == []
    assert eng.store.read_pointer(live_pointer(ids["publish"])).value == ids["geo2"]
    assert eng.store.read_pointer(promoted_pointer(ids["publish"])).value == ids["geo1"]
    assert eng.resolve(ids["publish"]).id == ids["geo2"]
    assert eng.resolve(ids["publish"], via="promoted").id == ids["geo1"]
    assert eng.resolve(ids["publish"], 1).id == ids["geo1"]
    stale = eng.out_of_date(ids["consumer"])
    assert [(o.input.id, o.current.id) for o in stale] == [(ids["geo1"], ids["geo2"])]
    assert [r.id for r in eng.consumers_of(ids["geo1"])] == [ids["consumer"]]

    unprotect(package / "chair.abc")  # read-only (TM5-125)
    (package / "chair.abc").write_bytes(b"tampered")
    assert eng.verify_publish_version(geo1.id) == [
        "geo: " + geo1.body["elements"][0]["path"] + " does not match its hash"
    ]
    close(eng)


def test_annotations_resolve(project):
    root, cache, ids = project
    eng = open_engine(root, cache=cache)
    assert eng.label(ids["shot"]) == "Shot 10"
    assert eng.status(ids["shot"]) == "approved"  # anil saw arda's "wip": latest change wins
    assert eng.index.conflicts(ids["shot"], "status") == []
    assert len(eng.index.latest_per_actor(ids["shot"], "status")) == 2
    assert eng.label(ids["chair"]) == "Chair (anil)"
    assert eng.is_deleted(ids["model_v1"])
    assert ids["model_v1"] not in [v.id for v in eng.index.work_versions(ids["model_work"])]
    close(eng)


def test_cache_deleted_and_rebuilt_gives_identical_answers(project):
    root, cache, ids = project
    first = open_engine(root, cache=cache)
    expected = answers(first, ids)
    close(first)
    for suffix in ("", "-wal", "-shm"):
        Path(str(cache) + suffix).unlink(missing_ok=True)
    assert not cache.exists()
    rebuilt = open_engine(root, cache=cache)
    assert cache.exists()
    assert answers(rebuilt, ids) == expected
    close(rebuilt)
    # The in-memory index over the same folder agrees too.
    memory = open_engine(root)
    assert isinstance(memory.index, ProjectIndex)
    assert answers(memory, ids) == expected


def test_cache_catches_up_with_another_writer(project):
    root, cache, ids = project
    arda = open_engine(root, cache=cache)
    before = answers(arda, ids)
    anil = Engine.open(root, ANIL, host="ws2")
    anil.annotate(ids["assets"], "label", "Assets")
    v = anil.new_work_version(ids["model_work"], FakeSceneHandler())
    after = answers(arda, ids)
    assert after != before
    assert after["latest"] == v.id
    assert arda.label(ids["assets"]) == "Assets"
    close(arda)
