"""Mesh transforms: every mesh's transform is frozen (zero translate and rotate, unit
scale).

Better than TM4: compares with a tolerance (TM4 compared floats exactly, so 1e-9 failed),
skips referenced meshes, and Fix checks again instead of reporting a pass blindly.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import Setting, ValidationResult, Validator


class MeshTransforms(Validator):
    name = "mesh_transforms"
    label = "Mesh Transforms"
    dcc = "maya"
    ignorable = False
    settings = {"tolerance": Setting(0.0001, type="float", label="Tolerance")}

    def _frozen(self, node, tolerance) -> bool:
        c = cmds()
        for attr, wanted in (("translate", 0.0), ("rotate", 0.0), ("scale", 1.0)):
            values = c.getAttr("%s.%s" % (node, attr))[0]
            if any(abs(v - wanted) > tolerance for v in values):
                return False
        return True

    def check(self, context):
        tolerance = float(context.settings.get("tolerance", 0.0001))
        transforms = []
        for mesh in _checks.own_meshes():
            parent = _checks.parent_of(mesh)
            if parent not in transforms:
                transforms.append(parent)
        loose = [t for t in transforms if not self._frozen(t, tolerance)]
        if not loose:
            return ValidationResult.ok("Every mesh transform is frozen.")
        return ValidationResult.failed(
            "%s not frozen."
            % _checks.plural(len(loose), "mesh transform is", "mesh transforms are"),
            items=loose,
        )

    def fix(self, context, result):
        for node in result.items:
            cmds().makeIdentity(node, apply=True, translate=True, rotate=True, scale=True)
        return self.check(context)

    def select(self, context, result):
        _checks.select(result.items)
