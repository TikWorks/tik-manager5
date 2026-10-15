"""UVs crossing UDIM boundaries: faces whose UVs span two UDIM tiles.

Better than TM4: a face that touches a tile edge (u exactly 0 or 1) no longer counts as
crossing (TM4 put u = 0 in tile -1, so every face on the left edge of 1001 failed), and
faces are found by full path, not by UUID lookups.
"""

from __future__ import annotations

import math

from tik_bridge.plugins.maya import _checks
from tik_manager5.plugins import ValidationResult, Validator

#: How far inside a tile a UV on its edge is taken to be.
EDGE = 1e-5


def crossing_faces(mesh):
    from maya.api import OpenMaya

    selection = OpenMaya.MSelectionList()
    selection.add(mesh)
    faces = OpenMaya.MItMeshPolygon(selection.getDagPath(0))
    found = []
    while not faces.isDone():
        try:
            us, vs = faces.getUVs()
        except RuntimeError:  # a face without UVs: missing_uv's business
            us, vs = [], []
        if us and (
            math.floor(min(us) + EDGE) != math.floor(max(us) - EDGE)
            or math.floor(min(vs) + EDGE) != math.floor(max(vs) - EDGE)
        ):
            found.append(faces.index())
        faces.next()
    return found


class UdimCrossingUvs(Validator):
    name = "udim_crossing_uvs"
    label = "UVs Crossing UDIM Boundaries"
    dcc = "maya"
    ignorable = False

    def check(self, context):
        bad = [m for m in _checks.own_meshes() if crossing_faces(m)]
        if not bad:
            return ValidationResult.ok("No UVs cross a UDIM boundary.")
        return ValidationResult.failed(
            "%s faces crossing a UDIM boundary."
            % _checks.plural(len(bad), "mesh has", "meshes have"),
            items=bad,
        )

    def select(self, context, result):
        _checks.select(
            ["%s.f[%d]" % (mesh, face) for mesh in result.items for face in crossing_faces(mesh)]
        )
