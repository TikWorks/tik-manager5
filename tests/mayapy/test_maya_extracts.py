"""Tik Manager's Maya extractors on real scenes (mayapy only; see conftest.py).

Each test builds a small scene (a cube and a sphere keyed from frame 1 to 10), runs one
built-in extractor into ``tmp_path`` the way a publish does, then reads the file back.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tik_manager5.plugins.runner import extract_with

from .conftest import run


@pytest.fixture
def scene(cmds, tmp_path):
    """A saved .ma scene: ``cube`` and a ``ball`` keyed from y=0 (frame 1) to y=5 (frame 10)."""
    cmds.polyCube(name="cube")
    cmds.polySphere(name="ball")
    cmds.setKeyframe("ball", attribute="translateY", time=1, value=0.0)
    cmds.setKeyframe("ball", attribute="translateY", time=10, value=5.0)
    cmds.playbackOptions(animationStartTime=1, minTime=1, maxTime=10, animationEndTime=10)
    cmds.currentTime(4)
    work = tmp_path / "work"
    work.mkdir()
    cmds.file(rename=(work / "hero_v001.ma").as_posix())
    cmds.file(save=True, type="mayaAscii")
    return cmds


def extract(registry, context, name, out, **fields):
    plugin, ctx = run(registry, "extractor", name, context(**fields))
    out.mkdir(parents=True, exist_ok=True)
    return extract_with(plugin, out, ctx)


def need(cmds, plugin):
    try:
        cmds.loadPlugin(plugin, quiet=True)
    except RuntimeError:
        pytest.skip(f"Maya plugin {plugin} is not available")


def fresh(cmds):
    cmds.file(new=True, force=True)


# -- source --------------------------------------------------------------------------


def test_source_writes_a_copy_and_keeps_the_artist_scene(scene, registry, context, tmp_path):
    cmds = scene
    original = cmds.file(query=True, sceneName=True)
    cmds.polyCone(name="unsaved_change")
    assert cmds.file(query=True, modified=True)

    out = tmp_path / "publish"
    outcome = extract(registry, context, "source", out, category="Model")
    assert outcome.state == "ok", outcome.message
    target = out / "hero.mb"
    assert outcome.elements[0].path == target
    assert target.is_file() and target.stat().st_size > 0

    assert cmds.file(query=True, sceneName=True) == original
    assert cmds.file(query=True, modified=True)
    assert cmds.file(query=True, type=True)[0] == "mayaAscii"

    fresh(cmds)
    cmds.file(target.as_posix(), open=True, force=True)
    for node in ("cube", "ball", "unsaved_change"):
        assert cmds.objExists(node), node


# -- alembic -------------------------------------------------------------------------


def test_alembic_animation_writes_the_range(scene, registry, context, tmp_path):
    cmds = scene
    need(cmds, "AbcExport")
    need(cmds, "AbcImport")
    out = tmp_path / "publish"
    outcome = extract(registry, context, "alembic", out, category="Animation")
    assert outcome.state == "ok", outcome.message
    target = out / "hero.abc"
    assert outcome.elements[0].path == target and target.is_file()
    assert cmds.currentTime(query=True) == 4

    fresh(cmds)
    cmds.AbcImport(target.as_posix(), mode="import")
    assert cmds.objExists("ball") and cmds.objExists("cube")
    cmds.currentTime(10)
    assert cmds.getAttr("ball.translateY") == pytest.approx(5.0, abs=1e-4)
    cmds.currentTime(1)
    assert cmds.getAttr("ball.translateY") == pytest.approx(0.0, abs=1e-4)


def test_alembic_model_is_one_static_frame(scene, registry, context, tmp_path):
    cmds = scene
    need(cmds, "AbcExport")
    need(cmds, "AbcImport")
    expected = cmds.getAttr("ball.translateY")  # at the current frame, 4
    assert 0.0 < expected < 5.0
    out = tmp_path / "publish"
    outcome = extract(registry, context, "alembic", out, category="Model")
    assert outcome.state == "ok", outcome.message

    fresh(cmds)
    cmds.AbcImport((out / "hero.abc").as_posix(), mode="import")
    # Written at the current frame, not animated.
    for frame in (1, 10):
        cmds.currentTime(frame)
        assert cmds.getAttr("ball.translateY") == pytest.approx(expected, abs=1e-3)


# -- fbx -----------------------------------------------------------------------------


@pytest.mark.parametrize("category", ["Model", "Animation", "Rig", "Fx", "Temp"])
def test_fbx_writes_a_readable_file(scene, registry, context, tmp_path, category):
    cmds = scene
    need(cmds, "fbxmaya")
    out = tmp_path / "publish"
    outcome = extract(registry, context, "fbx", out, category=category)
    assert outcome.state == "ok", outcome.message
    target = out / "hero.fbx"
    assert target.is_file() and target.stat().st_size > 0
    assert cmds.currentTime(query=True) == 4

    fresh(cmds)
    cmds.file(target.as_posix(), i=True, type="FBX", force=True)
    assert cmds.ls(type="mesh"), "no meshes came back from the FBX"


# -- usd -----------------------------------------------------------------------------


def _stage(path: Path):
    usd = pytest.importorskip("pxr.Usd")
    stage = usd.Stage.Open(path.as_posix())
    assert stage is not None
    return stage


def _ball(stage):
    for prim in stage.Traverse():
        if prim.GetName() == "ball":
            return prim
    raise AssertionError("no ball prim in the stage")


def test_usd_animation_has_time_samples(scene, registry, context, tmp_path):
    cmds = scene
    need(cmds, "mayaUsdPlugin")
    out = tmp_path / "publish"
    outcome = extract(registry, context, "usd", out, category="Animation")
    assert outcome.state == "ok", outcome.message
    target = out / "hero.usd"
    assert target.is_file()
    assert cmds.currentTime(query=True) == 4

    translate = _ball(_stage(target)).GetAttribute("xformOp:translate")
    samples = translate.GetTimeSamples()
    assert samples and min(samples) == 1 and max(samples) == 10
    assert translate.Get(10)[1] == pytest.approx(5.0, abs=1e-4)


def test_usd_model_is_static(scene, registry, context, tmp_path):
    cmds = scene
    need(cmds, "mayaUsdPlugin")
    out = tmp_path / "publish"
    outcome = extract(registry, context, "usd", out, category="Model")
    assert outcome.state == "ok", outcome.message
    stage = _stage(out / "hero.usd")
    translate = _ball(stage).GetAttribute("xformOp:translate")
    assert not translate.GetTimeSamples()


# -- stl -----------------------------------------------------------------------------


def test_stl_writes_one_file_per_mesh(scene, registry, context, tmp_path):
    cmds = scene
    need(cmds, "stlTranslator")
    cmds.select("cube", replace=True)
    out = tmp_path / "publish"
    outcome = extract(registry, context, "stl", out, category="Model")
    assert outcome.state == "ok", outcome.message
    (element,) = outcome.elements
    assert element.path == out / "hero_stl"
    assert sorted(p.name for p in element.path.iterdir()) == ["ball.stl", "cube.stl"]
    for path in element.path.iterdir():
        assert path.stat().st_size > 0
    assert set(element.meta["bundle_info"]) == {"ball", "cube"}
    assert cmds.ls(selection=True) == ["cube"]


def test_stl_empty_scene_skips(cmds, registry, context, tmp_path):
    outcome = extract(registry, context, "stl", tmp_path / "publish", category="Model")
    assert outcome.state == "skipped"


# -- preview -------------------------------------------------------------------------


def test_preview_skips_in_batch_mode(scene, registry, context, tmp_path):
    cmds = scene
    assert cmds.about(batch=True)
    cmds.camera(name="shotCam")
    outcome = extract(registry, context, "preview", tmp_path / "publish", category="Animation")
    assert outcome.state == "skipped"
    assert "batch" in outcome.message
