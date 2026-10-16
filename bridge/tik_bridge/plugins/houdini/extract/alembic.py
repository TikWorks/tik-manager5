"""Alembic cache of chosen objects (TM4's ``extract/alembic.py``).

Per category, as TM4: Animation and Fx write their frame range with sub steps, Layout and
Lighting their frame range on whole frames, Model and any other category the current
frame.

Fixed from TM4: Layout and Lighting read their own frame range (TM4 read Animation's);
the objects are a setting instead of everything under ``/obj``; Apprentice skips this
extractor with a reason; the export network is always cleaned up; a ROP error fails with
Houdini's message.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginSkipped

#: Category -> its settings group. Names match TM4's category_definitions.json.
CATEGORY_SETTINGS = {
    "Animation": _houdini.range_group(True),
    "Fx": _houdini.range_group(True),
    "Layout": _houdini.range_group(False),
    "Lighting": _houdini.range_group(False),
}

#: ROP Alembic Output parameters every export sets (TM4's).
ROP_PARMS = {
    "shape_nodes": True,
    "use_instancing": True,
    "shutter1": 0,
    "shutter2": 1,
    "motionBlur": False,
    "save_attributes": True,
    "samples": 2,
    "facesets": "nonempty",
}


class Alembic(Extractor):
    """Write the chosen objects to an Alembic (.abc) cache."""

    name = "alembic"
    label = "Alembic"
    dcc = "houdini"
    role = "alembic"
    extensions = (".abc",)
    uses_publish_version = False
    settings: Dict[str, Any] = dict(CATEGORY_SETTINGS, objects=_houdini.objects_setting())

    def default_settings(self) -> Dict[str, Any]:
        return _houdini.fill_frame_defaults(super().default_settings())

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        if _houdini.is_apprentice():
            raise PluginSkipped("Houdini Apprentice cannot write Alembic files.")
        objects = _houdini.export_objects(_houdini.category_settings(self, context))
        frames = _houdini.frames_for(self, context, CATEGORY_SETTINGS)
        target = _frames.output_file(self, output_dir, context, ".abc")
        with _houdini.export_network(self.role) as geo:
            merged = _houdini.merge(geo, objects)
            rop = geo.createNode("rop_alembic")
            rop.setInput(0, merged)
            rop.parm("filename").set(target.as_posix())
            for name, value in ROP_PARMS.items():
                rop.parm(name).set(value)
            _houdini.set_frames(rop, frames)
            _houdini.render(rop, self.label)
        return [self.element(target)]
