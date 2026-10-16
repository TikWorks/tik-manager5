"""Alembic cache of chosen objects (TM4's ``extract/alembic.py``).

Per category, as TM4: Animation and Fx write their frame range with sub steps, Layout and
Lighting their frame range on whole frames, Model and any other category the current
frame with UVs and normals.

Fixed from TM4: Layout and Lighting read their own frame range (TM4 read Animation's);
the objects are a setting instead of the whole file; the selection is put back.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext

#: Category -> its settings group. Names match TM4's category_definitions.json.
CATEGORY_SETTINGS = {
    "Animation": _blender.range_group(True),
    "Fx": _blender.range_group(True),
    "Layout": _blender.range_group(False),
    "Lighting": _blender.range_group(False),
}


class Alembic(Extractor):
    """Write the chosen objects to an Alembic (.abc) cache."""

    name = "alembic"
    label = "Alembic"
    dcc = "blender"
    role = "alembic"
    extensions = (".abc",)
    uses_publish_version = False
    settings: Dict[str, Any] = dict(CATEGORY_SETTINGS, objects=_blender.objects_setting())

    def default_settings(self) -> Dict[str, Any]:
        return _blender.fill_frame_defaults(super().default_settings())

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        objects = _blender.export_objects(_blender.category_settings(self, context))
        frames = _blender.frames_for(self, context, CATEGORY_SETTINGS)
        target = _frames.output_file(self, output_dir, context, ".abc")
        dcc = _blender.handler(context)
        _blender.run(self.label, lambda: dcc.export_alembic(target.as_posix(), objects, frames))
        return [self.element(target)]
