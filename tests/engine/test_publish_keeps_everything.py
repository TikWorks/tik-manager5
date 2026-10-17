"""A publish version keeps what each element is, its folders' hash trees, its pieces,
previews and thumbnail (TM5-167)."""

from __future__ import annotations

import json

from tik_manager5.engine.protect import unprotect
from tik_manager5.engine.publishing import MANIFEST_NAME
from tik_manager5.plugins import ExtractedElement

from .conftest import FakeSceneHandler


def _publish(engine, shot, extract, entry="textures", **kwargs):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    return wv, engine.publish(wv.id, extract, entry, **kwargs)


def _textures(directory):
    folder = directory / "textures"
    (folder / "hero").mkdir(parents=True)
    (folder / "hero" / "albedo.png").write_text("a")
    (folder / "hero" / "albedo.exr").write_text("b")  # same stem, other file
    for frame in (1, 2):
        (folder / f"flicker.{frame:04d}.png").write_text(str(frame))
    return [
        ExtractedElement("textures", folder, {"extractor": "texture_set"}),
        ("playblast", _playblast(directory)),
    ]


def _playblast(directory):
    path = directory / "hero_playblast.mov"
    path.write_text("mov")
    return path


def test_elements_say_what_they_are(engine, shot):
    _wv, pv = _publish(engine, shot, _textures)
    textures, playblast = pv.body["elements"]
    assert textures["extractor"] == "texture_set" and textures["bundled"]
    assert textures["files"] == 4 and textures["extension"] == ""
    assert playblast["extension"] == ".mov" and playblast["preview"] is True
    assert pv.body["previews"] == ["playblast"]


def test_a_folder_without_named_pieces_gets_pieces_by_relative_path(engine, shot):
    _wv, pv = _publish(engine, shot, _textures)
    pieces = pv.body["elements"][0]["pieces"]
    assert sorted(pieces) == ["flicker.####.png", "hero/albedo.exr", "hero/albedo.png"]
    flicker = pieces["flicker.####.png"]
    assert flicker["sequential"] and flicker["files"] == 2 and flicker["extension"] == ".png"
    assert flicker["sequence"]["first"] == 1 and flicker["sequence"]["last"] == 2
    albedo = pieces["hero/albedo.exr"]
    assert albedo["files"] == 1 and len(albedo["sha256"]) == 64 and albedo["size"] == 1
    assert pv.body["elements"][0]["pieces_from"] == "engine"


def test_the_manifest_keeps_each_folders_hash_tree(engine, shot):
    _wv, pv = _publish(engine, shot, _textures)
    package = engine.publishing.package_dir(pv)
    manifest = json.loads((package / MANIFEST_NAME).read_text())
    tree = manifest["files"]["textures"]
    assert sorted(tree) == [
        "flicker.0001.png",
        "flicker.0002.png",
        "hero/albedo.exr",
        "hero/albedo.png",
    ]
    unprotect(package / "textures" / "hero" / "albedo.png")  # read-only (TM5-125)
    (package / "textures" / "hero" / "albedo.png").write_text("changed")
    unprotect(
        package / "textures" / "flicker.0002.png"
    )  # read-only (TM5-125); Windows will not delete it otherwise
    (package / "textures" / "flicker.0002.png").unlink()
    problems = engine.verify_publish_version(pv.id)
    assert "textures: flicker.0002.png is missing" in problems
    assert "textures: hero/albedo.png does not match its hash" in problems


def test_the_thumbnail_is_kept_in_the_package(engine, shot, tmp_path):
    wv, pv = _publish(engine, shot, _textures)
    assert pv.body["thumbnail"].endswith("/thumbnail.jpg")
    assert engine.ctx.abs_path(pv.body["thumbnail"]).read_bytes() == (
        engine.ctx.abs_path(wv.body["thumbnail"]).read_bytes()
    )
    assert len(pv.body["thumbnail_sha256"]) == 64
    assert engine.verify_publish_version(pv.id) == []
    unprotect(engine.ctx.abs_path(pv.body["thumbnail"]))  # read-only (TM5-125)
    engine.ctx.abs_path(pv.body["thumbnail"]).write_bytes(b"other")
    assert engine.verify_publish_version(pv.id) == [
        f"thumbnail: {pv.body['thumbnail']} is missing or changed"
    ]

    own = tmp_path / "shot.png"
    own.write_bytes(b"png")
    _wv, again = _publish(engine, shot, _textures, thumbnail=own)
    assert again.body["thumbnail"].endswith("/thumbnail.png")
