"""Overlapping UVs: UV shells that overlap in the same mesh.

Better than TM4: each mesh is checked whole (TM4's batches missed overlaps between faces
in different batches) and Select picks the overlapping faces.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import ValidationResult, Validator


def overlapping_faces(mesh):
    c = cmds()
    if not c.polyEvaluate(mesh, uvcoord=True):
        return []  # no UVs: missing_uv says so
    return c.polyUVOverlap("%s.f[*]" % mesh, overlappingComponents=True) or []


class OverlappingUvs(Validator):
    name = "overlapping_uvs"
    label = "Overlapping UVs"
    dcc = "maya"

    def check(self, context):
        bad = [m for m in _checks.own_meshes() if overlapping_faces(m)]
        if not bad:
            return ValidationResult.ok("No overlapping UVs.")
        return ValidationResult.failed(
            "%s overlapping UVs." % _checks.plural(len(bad), "mesh has", "meshes have"),
            items=bad,
        )

    def select(self, context, result):
        _checks.select([f for mesh in result.items for f in overlapping_faces(mesh)])
