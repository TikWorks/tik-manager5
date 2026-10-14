"""Missing UVs: meshes without a single UV.

Better than TM4: intermediate shapes and referenced meshes are not reported, and the
check runs through ``cmds`` (no OpenMaya 1 iterator).
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import ValidationResult, Validator


class MissingUv(Validator):
    name = "missing_uv"
    label = "Missing UVs"
    dcc = "maya"

    def check(self, context):
        c = cmds()
        bare = [m for m in _checks.own_meshes() if not c.polyEvaluate(m, uvcoord=True)]
        if not bare:
            return ValidationResult.ok("Every mesh has UVs.")
        return ValidationResult.failed(
            "%s no UVs." % _checks.plural(len(bare), "mesh has", "meshes have"), items=bare
        )

    def select(self, context, result):
        _checks.select([_checks.parent_of(m) for m in result.items])
