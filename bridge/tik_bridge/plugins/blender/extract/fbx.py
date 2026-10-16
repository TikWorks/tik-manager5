"""FBX of chosen objects (TM4's ``extract/fbx.py``).

Animation and Fx bake their frame range (Bake Animation can be turned off), Layout and
Lighting bake their frame range too, Model and any other category write no animation.

Fixed from TM4: TM4 passed frame range arguments the FBX exporter does not have, so every
FBX baked the scene's range; the range is now what the category says. Layout and
Lighting read their own range; the objects are a setting; the selection is put back.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting


def _baked() -> Dict[str, Any]:
    group = _blender.range_group(False)
    group["bake_animation"] = Setting(True, type="bool", label="Bake Animation")
    return group


CATEGORY_SETTINGS = {
    "Animation": _baked(),
    "Fx": _baked(),
    "Layout": _blender.range_group(False),
    "Lighting": _blender.range_group(False),
}


class Fbx(Extractor):
    """Write the chosen objects to an FBX file."""

    name = "fbx"
    label = "FBX"
    dcc = "blender"
    role = "fbx"
    extensions = (".fbx",)
    uses_publish_version = False
    settings: Dict[str, Any] = dict(CATEGORY_SETTINGS, objects=_blender.objects_setting())

    def default_settings(self) -> Dict[str, Any]:
        return _blender.fill_frame_defaults(super().default_settings())

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        objects = _blender.export_objects(_blender.category_settings(self, context))
        frames = _blender.frames_for(self, context, CATEGORY_SETTINGS)
        if frames is not None:
            values = _blender.category_settings(self, context, context.category)
            if not values.get("bake_animation", True):
                frames = None
        target = _frames.output_file(self, output_dir, context, ".fbx")
        dcc = _blender.handler(context)
        _blender.run(self.label, lambda: dcc.export_fbx(target.as_posix(), objects, frames))
        return [self.element(target)]
