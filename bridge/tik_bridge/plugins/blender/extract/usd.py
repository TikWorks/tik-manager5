"""USD of chosen objects, with materials, UVs and hair (TM4's ``extract/usd.py``).

Animation, Fx, Layout and Lighting write their frame range, Model and any other category
one frame. The export options that changed between Blender versions (texture export,
orientation) are picked by the handler for the running Blender.

Fixed from TM4: the scene's range is put back also when the export fails; the objects are
a setting; the selection is put back.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext

CATEGORY_SETTINGS = {
    "Animation": _blender.range_group(False),
    "Fx": _blender.range_group(False),
    "Layout": _blender.range_group(False),
    "Lighting": _blender.range_group(False),
}


class Usd(Extractor):
    """Write the chosen objects to a USD file."""

    name = "usd"
    label = "USD"
    dcc = "blender"
    role = "usd"
    extensions = (".usd",)
    uses_publish_version = False
    settings: Dict[str, Any] = dict(CATEGORY_SETTINGS, objects=_blender.objects_setting())

    def default_settings(self) -> Dict[str, Any]:
        return _blender.fill_frame_defaults(super().default_settings())

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        objects = _blender.export_objects(_blender.category_settings(self, context))
        frames = _blender.frames_for(self, context, CATEGORY_SETTINGS)
        target = _frames.output_file(self, output_dir, context, ".usd")
        dcc = _blender.handler(context)
        _blender.run(self.label, lambda: dcc.export_usd(target.as_posix(), objects, frames))
        return [self.element(target)]
