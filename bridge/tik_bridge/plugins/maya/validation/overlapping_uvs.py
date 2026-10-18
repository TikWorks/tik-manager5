"""Overlapping UVs: UV shells that overlap in the same mesh.

Better than TM4: each mesh is checked whole (TM4's batches missed overlaps between faces
in different batches), faces that only touch no longer count (shells laid edge to edge or
corner to corner, faces squashed to a line: ``polyUVOverlap`` flagged them all), and
Select picks the overlapping faces. The mesh's current UV set is checked.
"""

from __future__ import annotations

import re

from tik_bridge.plugins.maya import _checks, _uv_overlap
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import ValidationResult, Validator

_FACES = re.compile(r"\.f\[(\d+)(?::(\d+))?\]$")


def _face_ids(components):
    for component in components:
        found = _FACES.search(component)
        if found:
            first = int(found.group(1))
            yield from range(first, int(found.group(2) or first) + 1)


def _uv_triangles(mesh, faces):
    """``(face, uv triangle)`` for each of ``faces`` with UVs in the current UV set."""
    from maya.api import OpenMaya

    selection = OpenMaya.MSelectionList()
    selection.add(mesh)
    path = selection.getDagPath(0)
    fn = OpenMaya.MFnMesh(path)
    us, vs = fn.getUVs()
    polygon = OpenMaya.MItMeshPolygon(path)
    for face in sorted(set(faces)):
        polygon.setIndex(face)
        if not polygon.hasUVs():
            continue  # missing_uv's business
        corners = list(polygon.getVertices())
        _, triangle_vertices = polygon.getTriangles()
        for i in range(0, len(triangle_vertices), 3):
            uvs = [polygon.getUVIndex(corners.index(v)) for v in triangle_vertices[i : i + 3]]
            yield face, tuple((us[uv], vs[uv]) for uv in uvs)


def overlapping_faces(mesh, first=False):
    """The faces of ``mesh`` whose UVs overlap another face's; with ``first``, stop at one pair."""
    c = cmds()
    if not c.polyEvaluate(mesh, uvcoord=True):
        return []  # no UVs: missing_uv says so
    candidates = list(
        _face_ids(c.polyUVOverlap("%s.f[*]" % mesh, overlappingComponents=True) or [])
    )
    if not candidates:
        return []
    faces = _uv_overlap.overlapping(_uv_triangles(mesh, candidates), first)
    return ["%s.f[%d]" % (mesh, face) for face in sorted(faces)]


class OverlappingUvs(Validator):
    name = "overlapping_uvs"
    label = "Overlapping UVs"
    dcc = "maya"

    def check(self, context):
        bad = [m for m in _checks.own_meshes() if overlapping_faces(m, first=True)]
        if not bad:
            return ValidationResult.ok("No overlapping UVs.")
        return ValidationResult.failed(
            "%s overlapping UVs." % _checks.plural(len(bad), "mesh has", "meshes have"),
            items=bad,
        )

    def select(self, context, result):
        _checks.select([f for mesh in result.items for f in overlapping_faces(mesh)])
