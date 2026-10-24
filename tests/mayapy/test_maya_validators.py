"""Tik Manager's Maya validators on real scenes (mayapy only; see conftest.py)."""

from __future__ import annotations

import sys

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


def test_forbidden_nodes_skip_types_without_their_plugin(cmds, registry, context):
    plugin, _ctx = run(registry, "validator", "forbidden_nodes", context())
    ctx = context().with_settings({"node_types": ["unknown", "tikNoSuchNodeType"]})
    assert plugin.run(ctx).passed
    cmds.createNode("unknown", name="mystery")
    result = plugin.run(ctx)
    assert not result.passed and "unknown" in result.message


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


def test_non_centered_pivots_on_a_rotated_mesh(cmds, registry, context):
    tri = cmds.polyCreateFacet(point=[(0, 0, 0), (2, 0, 0), (0, 2, 0)], name="tri")[0]
    cmds.xform(tri, centerPivots=True)
    cmds.rotate(0, 0, 45, tri)  # not frozen: the world box centre is elsewhere
    assert check(registry, context, "non_centered_pivots").passed
    cmds.xform(tri, rotatePivot=(0, 0, 0), scalePivot=(0, 0, 0), objectSpace=True)
    result = check(registry, context, "non_centered_pivots")
    assert not result.passed
    assert result.fix().passed


def test_overlapping_uvs(cmds, registry, context):
    cmds.polyCube(name="body")
    cmds.polyForceUV("body.f[*]", unitize=True)
    result = check(registry, context, "overlapping_uvs")
    assert not result.passed
    result.select()
    assert cmds.ls(selection=True) and all(".f[" in s for s in cmds.ls(selection=True))


def planes(cmds, *offsets):
    """A mesh of 4x4 planes whose UVs (each 0..1) are moved by ``offsets``."""
    pieces = []
    for i, (u, v) in enumerate(offsets):
        plane = cmds.polyPlane(name=f"piece{i}", subdivisionsX=4, subdivisionsY=4)[0]
        cmds.polyEditUV(plane + ".map[*]", uValue=u, vValue=v)
        pieces.append(plane)
    if len(pieces) == 1:
        return pieces[0]
    return cmds.polyUnite(*pieces, name="body", constructionHistory=False)[0]


@pytest.mark.parametrize(
    "offsets",
    [
        [(0, 0), (1, 0)],  # shells laid edge to edge
        [(0, 0), (1, 1)],  # shells meeting at a corner
        [(0, 0), (1, 0), (0, 1), (3, 2)],  # UDIM tiles
    ],
    ids=["touching-edge", "touching-corner", "udim-tiles"],
)
def test_touching_shells_are_not_overlapping(cmds, registry, context, offsets):
    planes(cmds, *offsets)
    result = check(registry, context, "overlapping_uvs")
    assert result.passed, result.message


def test_clean_uvs_pass_overlapping_uvs(cmds, registry, context):
    edge = cmds.polyPlane(name="cut", subdivisionsX=2, subdivisionsY=1)[0]
    cmds.polyMapCut(edge + ".e[*]")  # every face its own shell, borders still shared
    sphere = cmds.polySphere(name="ball", subdivisionsX=40, subdivisionsY=30)[0]
    cmds.polyAutoProjection(sphere + ".f[*]", layoutMethod=1, percentageSpace=0.0)
    for primitive in ("polyCube", "polySphere", "polyCylinder", "polyTorus", "polyPipe"):
        getattr(cmds, primitive)(name=primitive)
    hidden = cmds.polyCube(name="hidden")[0]
    cmds.setAttr(hidden + ".visibility", 0)
    cmds.instance(hidden, name="hidden_instance")
    # A second UV set may overlap on purpose (a lightmap): the current set is checked.
    cmds.polyUVSet(hidden, copy=True, uvSet="map1", newUVSet="lightmap")
    cmds.polyUVSet(hidden, currentUVSet=True, uvSet="lightmap")
    cmds.polyForceUV(hidden + ".f[*]", unitize=True)
    cmds.polyUVSet(hidden, currentUVSet=True, uvSet="map1")
    result = check(registry, context, "overlapping_uvs")
    assert result.passed, (result.message, result.items)


def test_half_overlapping_shells_fail(cmds, registry, context):
    planes(cmds, (0, 0), (0.5, 0))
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


def test_bulk_face_checks_match_a_face_by_face_walk(cmds, registry, context):
    import math

    from maya.api import OpenMaya

    ngons = registry.get("validator", "ngons", "maya").plugin()
    udim = registry.get("validator", "udim_crossing_uvs", "maya").plugin()
    ngon_faces = sys.modules[type(ngons).__module__].ngon_faces
    crossing_faces = sys.modules[type(udim).__module__].crossing_faces
    plane = cmds.polyPlane(name="card", subdivisionsX=6, subdivisionsY=6)[0]
    cmds.polyDelEdge(plane + ".e[8]")
    cmds.polyDelEdge(plane + ".e[20]")
    cmds.polyEditUV(plane + ".map[0:10]", uValue=0.6)
    cmds.polyMapDel(plane + ".f[30:33]")
    shape = cmds.listRelatives(plane, shapes=True, fullPath=True)[0]
    selection = OpenMaya.MSelectionList()
    selection.add(shape)
    faces = OpenMaya.MItMeshPolygon(selection.getDagPath(0))
    expected_ngons, expected_crossing = [], []
    while not faces.isDone():
        if faces.polygonVertexCount() > 4:
            expected_ngons.append(faces.index())
        try:
            us, vs = faces.getUVs()
        except RuntimeError:
            us, vs = [], []
        if us and (
            math.floor(min(us) + 1e-5) != math.floor(max(us) - 1e-5)
            or math.floor(min(vs) + 1e-5) != math.floor(max(vs) - 1e-5)
        ):
            expected_crossing.append(faces.index())
        faces.next()
    assert expected_ngons and expected_crossing
    assert ngon_faces(shape) == expected_ngons
    assert crossing_faces(shape) == expected_crossing


def test_unique_names(cmds, registry, context):
    a = cmds.group(empty=True, name="a")
    b = cmds.group(empty=True, name="b")
    cmds.parent(cmds.polyCube(name="geo")[0], a)
    cmds.parent(cmds.polyCube(name="geo")[0], b)
    cmds.rename("|b|geo1", "geo")
    result = check(registry, context, "unique_names")
    assert not result.passed and "geo" in result.message
    assert result.fix().passed
