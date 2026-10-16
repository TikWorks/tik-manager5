"""FPS: the scene's frame rate matches the ``fps`` metadata of the project, subproject or
task. New in TM5 (TM4 had no 3ds Max validators); Fix sets it, keeping the range in
frames (3ds Max runs whole frame rates).
"""

from __future__ import annotations

from tik_bridge.plugins import _max
from tik_manager5.plugins import ValidationResult, Validator


class Fps(Validator):
    name = "fps"
    fast = True  # runs after every save too (TM5-108)
    label = "FPS"
    dcc = "3dsmax"

    def check(self, context):
        wanted = context.metadata.get("fps")
        if wanted in (None, ""):
            return ValidationResult.ok("No fps metadata to check against.")
        wanted = float(wanted)
        found = float(_max.handler(context).get_fps())
        if abs(found - wanted) < 0.001:
            return ValidationResult.ok("The scene runs at %g fps." % found)
        return ValidationResult.failed(
            "The scene runs at %g fps; the metadata says %g." % (found, wanted)
        )

    def fix(self, context, result):
        _max.handler(context).set_fps(float(context.metadata["fps"]))
        return self.check(context)
