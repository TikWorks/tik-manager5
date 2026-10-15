"""N-gons: faces with more than four sides.

Better than TM4: counted through the mesh API, so the check no longer changes the
selection and select mode one mesh at a time, and Select picks the n-gon faces
themselves instead of the whole meshes.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_manager5.plugins import ValidationResult, Validator


def ngon_faces(mesh):
    from maya.api import OpenMaya

    selection = OpenMaya.MSelectionList()
    selection.add(mesh)
    faces = OpenMaya.MItMeshPolygon(selection.getDagPath(0))
    found = []
    while not faces.isDone():
        if faces.polygonVertexCount() > 4:
            found.append(faces.index())
        faces.next()
    return found


class Ngons(Validator):
    name = "ngons"
    label = "N-gons"
    dcc = "maya"

    def check(self, context):
        bad = []
        total = 0
        for mesh in _checks.own_meshes():
            count = len(ngon_faces(mesh))
            if count:
                bad.append(mesh)
                total += count
        if not bad:
            return ValidationResult.ok("No n-gons.")
        return ValidationResult.failed(
            "%s on %s."
            % (_checks.plural(total, "n-gon"), _checks.plural(len(bad), "mesh", "meshes")),
            items=bad,
        )

    def select(self, context, result):
        _checks.select(
            ["%s.f[%d]" % (mesh, face) for mesh in result.items for face in ngon_faces(mesh)]
        )
