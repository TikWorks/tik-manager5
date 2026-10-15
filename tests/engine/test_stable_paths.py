"""LIVE and PROMOTED folders on disk, rewritten from the pointers (TM5-114)."""

from __future__ import annotations

import json
import os

import pytest

from tik_manager5.engine import stable_paths as sp

from .conftest import FakeSceneHandler


def _publish(engine, shot, number_text, *, validations=None):
    work_version = engine.new_work_version(shot["work"].id, FakeSceneHandler())

    def extract(directory):
        (directory / f"hero_{number_text}.abc").write_text(f"alembic {number_text}")
        (directory / "hero.usd").write_text(f"#usda 1.0 {number_text}")
        return [("cache", directory / f"hero_{number_text}.abc"), ("usd", directory / "hero.usd")]

    return engine.publish(work_version.id, extract, "cache", validations=validations)


def _stable(engine, publish_id, branch="live"):
    return sp.read_stable(engine.publishing.stable_dir(publish_id), branch)


def test_no_stable_folders_unless_the_project_asks(engine, shot):
    pv = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(pv.parent_id)
    assert folder.is_dir() and not (folder / "LIVE").exists()


def test_live_follows_every_move(engine, shot):
    engine.set_setting("publish", "stable_paths", "live")
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    live = folder / "LIVE"
    info = _stable(engine, v1.parent_id)
    assert info["number"] == 1 and info["publish_version_id"] == v1.id
    # The version token goes: downstream scenes reference one name for good.
    assert info["elements"]["cache"]["path"] == "hero.abc"
    assert (live / "hero.abc").read_text() == "alembic v001"
    if info["elements"]["cache"]["via"] == "hardlink":
        assert os.path.samefile(live / "hero.abc", folder / "v001" / "hero_v001.abc")
    # USD: a stub that sublayers the versioned file, nothing copied.
    assert info["elements"]["usd"]["via"] == "usd_sublayer"
    assert "subLayers = [@../v001/hero.usd@]" in (live / "hero.usd").read_text()
    assert not (folder / "PROMOTED").exists()

    v2 = _publish(engine, shot, "v002")
    assert _stable(engine, v1.parent_id)["number"] == 2
    assert (live / "hero.abc").read_text() == "alembic v002"
    engine.set_live_publish_version(v1.id)
    assert _stable(engine, v1.parent_id)["number"] == 1
    assert (live / "hero.abc").read_text() == "alembic v001"
    # Only our own temporary folders came and went.
    assert sorted(p.name for p in folder.iterdir()) == ["LIVE", "v001", "v002"]
    assert v2.body["number"] == 2


def test_promoted_too_and_turning_it_off(engine, shot):
    engine.set_setting("publish", "stable_paths", "live_promoted")
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    assert not (folder / "PROMOTED").exists()  # nothing promoted yet
    engine.promote_publish_version(v1.id)
    assert _stable(engine, v1.parent_id, "promoted")["number"] == 1
    _publish(engine, shot, "v002")
    assert _stable(engine, v1.parent_id, "promoted")["number"] == 1
    assert _stable(engine, v1.parent_id, "live")["number"] == 2

    engine.set_setting("publish", "stable_paths", "none")
    assert engine.publishing.refresh_stable_paths(v1.parent_id) == []
    assert not (folder / "LIVE").exists() and not (folder / "PROMOTED").exists()


def test_a_folder_that_is_not_ours_is_left_alone(engine, shot):
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    (folder / "LIVE").mkdir()
    (folder / "LIVE" / "notes.txt").write_text("mine")
    engine.publishing.refresh_stable_paths(v1.parent_id)
    assert (folder / "LIVE" / "notes.txt").read_text() == "mine"


def test_without_links_the_files_are_copied(engine, shot, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("not on this share")

    monkeypatch.setattr(os, "link", refuse)
    monkeypatch.setattr(os, "symlink", refuse)
    engine.set_setting("publish", "stable_paths", "live")
    v1 = _publish(engine, shot, "v001")
    assert _stable(engine, v1.parent_id)["elements"]["cache"]["via"] == "copy"


def test_a_refresh_that_fails_never_fails_the_publish(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")

    def held_open(*_args, **_kwargs):
        raise PermissionError("hero.abc is open in Maya")

    monkeypatch.setattr(sp, "write_stable_folder", held_open)
    v1 = _publish(engine, shot, "v001")
    assert v1.body["number"] == 1
    problems = engine.publishing.refresh_stable_paths(v1.parent_id)
    assert problems == ["LIVE: hero.abc is open in Maya"]


def test_clean_auto_live_holds_live_on_an_ignored_check(engine, shot):
    engine.set_setting("categories", "Animation", {"type": "shot"})  # no required checks
    engine.set_setting("publish", "auto_live", "clean")
    v1 = _publish(engine, shot, "v001")
    ignored = [
        {
            "plugin": "turtle",
            "state": "failed",
            "ignored": True,
            "reason": "stripped on the farm",
        }
    ]
    v2 = _publish(engine, shot, "v002", validations=ignored)
    assert engine.resolve(v1.parent_id).id == v1.id
    v3 = _publish(engine, shot, "v003", validations=[])
    assert engine.resolve(v1.parent_id).id == v3.id
    assert v2.body["validations"][0]["reason"] == "stripped on the farm"


@pytest.mark.parametrize(
    ("name", "stable"),
    [
        ("hero_v003.abc", "hero.abc"),
        ("hero.v012.abc", "hero.abc"),
        ("hero_v003_cam.abc", "hero_cam.abc"),
        ("hero.abc", "hero.abc"),
        ("v003", "v003"),
        ("preview_v004", "preview"),
    ],
)
def test_stable_name(name, stable):
    assert sp.stable_name(name) == stable


def test_branches_for_is_strict():
    assert sp.branches_for("live") == ("live",)
    assert sp.branches_for("live_promoted") == ("live", "promoted")
    assert sp.branches_for("none") == () and sp.branches_for("False") == ()
    assert json.loads(json.dumps(sp.MODES)) == ["none", "live", "live_promoted"]
