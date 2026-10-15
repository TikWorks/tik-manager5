"""USD of chosen objects, with materials, skins and morphs (TM4's ``extract/usd.py``).

Per category, as Maya's: Animation, Fx, Layout and Lighting write their frame range with
sub steps; Model writes the current frame without shapes, lights, cameras or skins (as
TM4); other categories the current frame. The options 3ds Max renamed between versions
are set only when the running version has them.

Fixed from TM4: the objects are a setting instead of the whole scene; the selection is
put back; a failed export fails clearly.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames, _max
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext

CATEGORY_SETTINGS = {
    "Animation": _max.range_group(True),
    "Fx": _max.range_group(True),
    "Layout": _max.range_group(True),
    "Lighting": _max.range_group(True),
}


class Usd(Extractor):
    """Write the chosen objects to a USD file."""

    name = "usd"
    label = "USD"
    dcc = "3dsmax"
    role = "usd"
    extensions = (".usd",)
    uses_publish_version = False
    settings: Dict[str, Any] = dict(
        CATEGORY_SETTINGS, objects=_max.objects_setting(), up_axis=_max.up_axis_setting()
    )

    def default_settings(self) -> Dict[str, Any]:
        return _max.fill_frame_defaults(super().default_settings())

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        values = _max.category_settings(self, context)
        nodes = _max.export_nodes(values)
        frames = _max.frames_for(self, context, CATEGORY_SETTINGS)
        extra: Dict[str, Any] = {}
        if context.category == "Model":
            extra = {"Shapes": False, "Lights": False, "Cameras": False, "Skin": False}
        target = _frames.output_file(self, output_dir, context, ".usd")
        dcc = _max.handler(context)
        up_axis = str(values.get("up_axis") or "y")
        _max.run(self.label, lambda: dcc.export_usd(str(target), nodes, frames, up_axis, **extra))
        return [self.element(target)]
