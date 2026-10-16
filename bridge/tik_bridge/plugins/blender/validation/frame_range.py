"""Frame Range: the scene's frame range matches the ``start_frame`` and ``end_frame``
metadata of the project, subproject or task. New in TM5; Fix sets the range.
"""

from __future__ import annotations

from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins import ValidationResult, Validator


def _wanted(metadata):
    start, end = metadata.get("start_frame"), metadata.get("end_frame")
    if start in (None, "") or end in (None, ""):
        return None
    return float(start), float(end)


class FrameRange(Validator):
    name = "frame_range"
    fast = True  # runs after every save too (TM5-108)
    label = "Frame Range"
    dcc = "blender"

    def check(self, context):
        wanted = _wanted(context.metadata or {})
        if wanted is None:
            return ValidationResult.ok("No frame range metadata to check against.")
        ranges = _blender.handler(context).get_ranges()
        found = (ranges.start, ranges.end)
        if found == wanted:
            return ValidationResult.ok("The scene runs %g-%g." % found)
        return ValidationResult.failed(
            "The scene runs %g-%g; the metadata says %g-%g." % (found + wanted)
        )

    def fix(self, context, result):
        start, end = _wanted(context.metadata)
        _blender.handler(context).set_ranges([start, start, end, end])
        return self.check(context)
