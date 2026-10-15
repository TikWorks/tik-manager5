"""A publish comes only from a sealed work version (TM5-106): the scene hash is recorded
at save and checked at publish."""

from __future__ import annotations

import dataclasses

import pytest

from tik_manager5.engine.errors import SceneChanged
from tik_manager5.engine.publishing import hash_file, recorded_scene_sha256

from .conftest import FakeSceneHandler


def _scene(engine, wv):
    return engine.project_root / wv.body["scene_path"]


def _extract(directory):
    path = directory / "hero.abc"
    path.write_text("abc")
    return [("cache", path)]


def test_a_work_version_records_its_scene_hash(engine, shot):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert wv.body["scene_sha256"] == hash_file(_scene(engine, wv))[0]
    assert not engine.scene_changed(wv.id)


def test_the_publish_records_the_exact_scene(engine, shot):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    pv = engine.publish(wv.id, _extract, "cache")
    assert pv.body["work_version_sha256"] == wv.body["scene_sha256"]


def test_a_scene_changed_after_its_save_cannot_be_published(engine, shot):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    _scene(engine, wv).write_text("saved over outside Tik Manager")
    assert engine.scene_changed(wv.id)
    with pytest.raises(SceneChanged, match="v001 changed after it was saved"):
        engine.publish(wv.id, _extract, "cache")


def test_a_save_over_records_the_new_hash(engine, shot):
    handler = FakeSceneHandler()
    wv = engine.new_work_version(shot["work"].id, handler)
    handler.content = "more work"
    engine.save(wv.id, handler)
    new_sha = hash_file(_scene(engine, wv))[0]
    assert new_sha != wv.body["scene_sha256"]  # the record is write-once...
    assert engine.index.value(wv.id, "scene_sha256") == new_sha  # ...the annotation follows
    assert not engine.scene_changed(wv.id)
    assert engine.publish(wv.id, _extract, "cache").body["work_version_sha256"] == new_sha


def test_the_scene_hash_is_written_only_by_a_save(engine, shot):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    with pytest.raises(ValueError, match="written by its own commands"):
        engine.annotate(wv.id, "scene_sha256", "0" * 64)


def test_work_versions_from_before_hashes_are_never_changed(engine, shot):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    old = dataclasses.replace(wv, body={k: v for k, v in wv.body.items() if k != "scene_sha256"})
    assert recorded_scene_sha256(engine.ctx, old) is None  # nothing to compare: publishable
