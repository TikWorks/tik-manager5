"""USD of chosen objects (TM4's ``extract/usd.py``).

Per category, as TM4: Animation and Fx write their frame range with sub steps, Layout and
Lighting their frame range; Model, LookDev, Assembly and any other category the current
frame.

Fixed from TM4: Layout and Lighting read their own frame range (TM4 read Animation's);
every category runs the ROP the same way (TM4 pressed Execute for some and rendered
others); the file extension follows the license (``.usdnc`` for Apprentice and
Education, ``.usdlc`` for Indie); the objects are a setting; the export network is
always cleaned up.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext

CATEGORY_SETTINGS = {
    "Animation": _houdini.range_group(True),
    "Fx": _houdini.range_group(True),
    "Layout": _houdini.range_group(False),
    "Lighting": _houdini.range_group(False),
}


class Usd(Extractor):
    """Write the chosen objects to a USD stage with the ROP USD Output SOP."""

    name = "usd"
    label = "USD"
    dcc = "houdini"
    role = "usd"
    extensions = (".usd", ".usdlc", ".usdnc")
    uses_publish_version = False
    settings: Dict[str, Any] = dict(CATEGORY_SETTINGS, objects=_houdini.objects_setting())

    def default_settings(self) -> Dict[str, Any]:
        return _houdini.fill_frame_defaults(super().default_settings())

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        objects = _houdini.export_objects(_houdini.category_settings(self, context))
        frames = _houdini.frames_for(self, context, CATEGORY_SETTINGS)
        suffix = _houdini.license_suffix(".usd")
        target = _frames.output_file(self, output_dir, context, suffix)
        with _houdini.export_network(self.role) as geo:
            merged = _houdini.merge(geo, objects)
            rop = geo.createNode("usdexport")
            rop.setInput(0, merged)
            rop.parm("lopoutput").set(target.as_posix())
            _houdini.set_frames(rop, frames)
            _houdini.render(rop, self.label)
        return [self.element(target)]
