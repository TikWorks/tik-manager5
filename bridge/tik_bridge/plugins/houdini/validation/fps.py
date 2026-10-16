"""FPS: the scene's frame rate matches the ``fps`` metadata of the project, subproject
or task. TM4 had no Houdini validators; this is the first of them.

Fix sets the rate and puts the playbar's frame ranges back (Houdini rescales them).
"""

from __future__ import annotations

from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins import ValidationResult, Validator


class Fps(Validator):
    name = "fps"
    fast = True  # runs after every save too (TM5-108)
    label = "FPS"
    dcc = "houdini"

    def check(self, context):
        wanted = context.metadata.get("fps")
        if wanted in (None, ""):
            return ValidationResult.ok("No fps metadata to check against.")
        wanted = float(wanted)
        found = float(_houdini.handler(context).get_fps())
        if abs(found - wanted) < 0.001:
            return ValidationResult.ok("The scene runs at %g fps." % found)
        return ValidationResult.failed(
            "The scene runs at %g fps; the metadata says %g." % (found, wanted)
        )

    def fix(self, context, result):
        _houdini.handler(context).set_fps(float(context.metadata["fps"]))
        return self.check(context)
