"""FPS: the script's frame rate matches the ``fps`` metadata of the project, subproject
or task. TM4 had no Nuke validators; this is one of the first.
"""

from __future__ import annotations

from tik_bridge.plugins.nuke import _nuke
from tik_manager5.plugins import ValidationResult, Validator


class Fps(Validator):
    name = "fps"
    fast = True  # runs after every save too (TM5-108)
    label = "FPS"
    dcc = "nuke"

    def check(self, context):
        wanted = context.metadata.get("fps")
        if wanted in (None, ""):
            return ValidationResult.ok("No fps metadata to check against.")
        wanted = float(wanted)
        found = float(_nuke.handler(context).get_fps())
        if abs(found - wanted) < 0.001:
            return ValidationResult.ok("The script runs at %g fps." % found)
        return ValidationResult.failed(
            "The script runs at %g fps; the metadata says %g." % (found, wanted)
        )

    def fix(self, context, result):
        _nuke.handler(context).set_fps(float(context.metadata["fps"]))
        return self.check(context)
