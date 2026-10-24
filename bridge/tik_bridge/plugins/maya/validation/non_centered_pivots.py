"""Non-centered pivots: a mesh's pivot sits away from the centre of its bounding box.

Better than TM4: TM4 failed every pivot that was not at the world origin, then "fixed"
it by centring it, so the check failed again after Fix (and on every camera). This
compares the pivot with the object-space bounding box centre (what Center Pivot
uses), with a tolerance, on the artist's mesh transforms only.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import Setting, ValidationResult, Validator


class NonCenteredPivots(Validator):
    name = "non_centered_pivots"
    label = "Non-Centered Pivots"
    dcc = "maya"
    settings = {"tolerance": Setting(0.001, type="float", label="Tolerance")}

    def _off(self, node, tolerance) -> bool:
        c = cmds()
        # Object space, as Maya's Center Pivot measures it: a world-space box differs
        # on a rotated mesh, and Fix would never pass.
        box = c.xform(node, query=True, boundingBox=True, objectSpace=True)
        centre = [(box[i] + box[i + 3]) / 2.0 for i in range(3)]
        pivot = c.xform(node, query=True, objectSpace=True, rotatePivot=True)
        return any(abs(pivot[i] - centre[i]) > tolerance for i in range(3))

    def check(self, context):
        tolerance = float(context.settings.get("tolerance", 0.001))
        transforms = []
        for mesh in _checks.own_meshes():
            parent = _checks.parent_of(mesh)
            if parent not in transforms:
                transforms.append(parent)
        off = [t for t in transforms if self._off(t, tolerance)]
        if not off:
            return ValidationResult.ok("Every mesh pivot is centred.")
        return ValidationResult.failed(
            "%s a pivot away from its centre."
            % _checks.plural(len(off), "mesh has", "meshes have"),
            items=off,
        )

    def fix(self, context, result):
        for node in result.items:
            cmds().xform(node, centerPivots=True)
        return self.check(context)

    def select(self, context, result):
        _checks.select(result.items)
