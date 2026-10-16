"""Tik Manager's Maya validators on real scenes (mayapy only; see conftest.py)."""

from __future__ import annotations

import pytest

from .conftest import run


def check(registry, context, name, **fields):
    plugin, ctx = run(registry, "validator", name, context(**fields))
    return plugin.run(ctx)


def test_a_clean_cube_passes_every_check(cmds, registry, context):
    cube = cmds.polyCube(name="body")[0]
    cmds.polyAutoProjection(cube + ".f[*]")
    cmds.xform(cube, centerPivots=True)
    for info in registry.plugins("validator", "maya"):
        if info.scope != "builtin":
            continue
        result = check(registry, context, info.name)
        assert result.passed, (info.name, result.message)


def test_empty_groups(cmds, registry, context):
    cmds.group(empty=True, name="empty")
    cmds.joint(name="leaf_joint")
    result = check(registry, context, "empty_groups")
    assert not result.passed and [i.split("|")[-1] for i in result.items] == ["empty"]
    assert result.fix().passed and cmds.objExists("leaf_joint")


def test_forbidden_nodes(cmds, registry, context):
    cmds.createNode("unknown", name="mystery")
    result = check(registry, context, "forbidden_nodes")
    assert not result.passed and "unknown" in result.message
    assert result.fix().passed


def test_fps(cmds, registry, context):
    cmds.currentUnit(time="film")
    result = check(registry, context, "fps", metadata={"fps": 25})
    assert not result.passed
    assert result.fix().passed and cmds.currentUnit(query=True, time=True) == "pal"


def test_locked_normals_keep_hard_edges(cmds, registry, context):
    cube = cmds.polyCube(name="body")[0]
    cmds.polySoftEdge(cube, angle=0)
    cmds.polyNormalPerVertex(cube + ".vtx[*]", freezeNormal=True)
    result = check(registry, context, "locked_normals")
    assert not result.passed
    assert result.fix().passed
    hard = cmds.polyInfo(cube + ".e[*]", edgeToVertex=True)
    assert hard  # the mesh is intact
    assert all("Hard" in e for e in hard)


def test_mesh_transforms(cmds, registry, context):
    cube = cmds.polyCube(name="body")[0]
    cmds.move(1, 2, 3, cube)
    result = check(registry, context, "mesh_transforms")
    assert not result.passed and result.items[0].endswith("body")
    assert result.fix().passed


def test_missing_uv(cmds, registry, context):
    cube = cmds.polyCube(name="body", createUVs=0)[0]
    result = check(registry, context, "missing_uv")
    assert not result.passed
    result.select()
    assert cmds.ls(selection=True) == [cube]


def test_ngons_selects_the_faces(cmds, registry, context):
    cube = cmds.polyCube(name="body")[0]
    cmds.polyDelEdge(cube + ".e[0]")
    result = check(registry, context, "ngons")
    assert not result.passed and result.message.startswith("1 n-gon")
    result.select()
    assert all(".f[" in s for s in cmds.ls(selection=True))


def test_non_centered_pivots(cmds, registry, context):
    cube = cmds.polyCube(name="body")[0]
    cmds.move(5, 0, 0, cube)
    cmds.makeIdentity(cube, apply=True)  # frozen at 5: pivot stays at the origin
    result = check(registry, context, "non_centered_pivots")
    assert not result.passed
    assert result.fix().passed


def test_overlapping_uvs(cmds, registry, context):
    cmds.polyCube(name="body")
    cmds.polyForceUV("body.f[*]", unitize=True)
    result = check(registry, context, "overlapping_uvs")
    assert not result.passed


def test_shape_names(cmds, registry, context):
    cube = cmds.polyCube(name="body")[0]
    cmds.rename(cmds.listRelatives(cube, shapes=True)[0], "wrong")
    result = check(registry, context, "shape_names")
    assert not result.passed
    assert result.fix().passed and cmds.listRelatives(cube, shapes=True) == ["bodyShape"]


def test_turtle(cmds, registry, context):
    try:
        cmds.loadPlugin("Turtle", quiet=True)
    except RuntimeError:
        pytest.skip("no Turtle plugin in this Maya")
    cmds.createNode("ilrOptionsNode", name="TurtleRenderOptions")
    result = check(registry, context, "turtle")
    assert not result.passed
    assert result.fix().passed


def test_udim_crossing_uvs_and_tile_edges(cmds, registry, context):
    cube = cmds.polyPlane(name="card", subdivisionsX=1, subdivisionsY=1)[0]
    # The plane's UVs fill tile 1001 exactly (0..1): touching edges is not crossing.
    assert check(registry, context, "udim_crossing_uvs").passed
    cmds.polyEditUV(cube + ".map[*]", uValue=0.5)
    result = check(registry, context, "udim_crossing_uvs")
    assert not result.passed


def test_unique_names(cmds, registry, context):
    a = cmds.group(empty=True, name="a")
    b = cmds.group(empty=True, name="b")
    cmds.parent(cmds.polyCube(name="geo")[0], a)
    cmds.parent(cmds.polyCube(name="geo")[0], b)
    cmds.rename("|b|geo1", "geo")
    result = check(registry, context, "unique_names")
    assert not result.passed and "geo" in result.message
    assert result.fix().passed
