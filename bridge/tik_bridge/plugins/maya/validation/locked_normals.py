"""Locked normals: meshes whose vertex normals are locked (usually from an FBX or OBJ
import), which breaks smoothing and deformation downstream.

Better than TM4: Fix unlocks and keeps the mesh's hard and soft edges as they were (TM4
softened every edge, losing the modeller's hard edges); set ``soften_edges`` for TM4's
behaviour.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_manager5.plugins import Setting, ValidationResult, Validator


def _mesh_fn(mesh):
    from maya.api import OpenMaya

    selection = OpenMaya.MSelectionList()
    selection.add(mesh)
    return OpenMaya.MFnMesh(selection.getDagPath(0))


def _is_locked(fn) -> bool:
    return any(fn.isNormalLocked(i) for i in range(fn.numNormals))


class LockedNormals(Validator):
    name = "locked_normals"
    label = "Locked Normals"
    dcc = "maya"
    ignorable = False
    settings = {
        "soften_edges": Setting(False, type="bool", label="Soften every edge after unlocking")
    }

    def check(self, context):
        locked = [m for m in _checks.own_meshes() if _is_locked(_mesh_fn(m))]
        if not locked:
            return ValidationResult.ok("No mesh has locked normals.")
        return ValidationResult.failed(
            "%s locked normals." % _checks.plural(len(locked), "mesh has", "meshes have"),
            items=locked,
        )

    def fix(self, context, result):
        from maya.api import OpenMaya

        soften = bool(context.settings.get("soften_edges"))
        for mesh in result.items:
            fn = _mesh_fn(mesh)
            edges = range(fn.numEdges)
            smooth = [True] * fn.numEdges if soften else [fn.isEdgeSmooth(e) for e in edges]
            fn.unlockVertexNormals(OpenMaya.MIntArray(range(fn.numVertices)))
            fn.setEdgeSmoothings(OpenMaya.MIntArray(edges), OpenMaya.MIntArray(smooth))
            fn.cleanupEdgeSmoothing()
            fn.updateSurface()
        return self.check(context)

    def select(self, context, result):
        _checks.select(result.items)
