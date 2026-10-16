"""FPS: the scene's frame rate matches the ``fps`` metadata of the project, subproject
or task.

Better than TM4: with no ``fps`` metadata the check passes and says so (TM4 marked it
ignored and could not fix), and Fix says when Maya has no time unit for the rate.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins import ValidationResult, Validator


class Fps(Validator):
    name = "fps"
    fast = True  # runs after every save too (TM5-108)
    label = "FPS"
    dcc = "maya"

    def check(self, context):
        wanted = context.metadata.get("fps")
        if wanted in (None, ""):
            return ValidationResult.ok("No fps metadata to check against.")
        wanted = float(wanted)
        found = _maya.get_scene_fps()
        if abs(found - wanted) < 0.001:
            return ValidationResult.ok("The scene runs at %g fps." % found)
        return ValidationResult.failed(
            "The scene runs at %g fps; the metadata says %g." % (found, wanted)
        )

    def fix(self, context, result):
        _maya.set_scene_fps(float(context.metadata["fps"]))
        return self.check(context)
