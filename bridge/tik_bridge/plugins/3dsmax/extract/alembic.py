"""Alembic cache of chosen objects (TM4's ``extract/alembic.py``).

Per category, as Maya's: Animation and Fx write their frame range with sub steps (Fx can
keep particles as particles), Layout and Lighting their frame range on whole frames,
Model and any other category the current frame. Lighting leaves hidden objects out, as
TM4.

Fixed from TM4: the objects are a setting instead of the whole scene; the up axis is one
setting for every category; the selection is put back; a failed export fails clearly.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames, _max
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting


def _fx() -> Dict[str, Any]:
    group = _max.range_group(True)
    group["particle_as_mesh"] = Setting(False, type="bool", label="Particles as Mesh")
    return group


#: Category -> its settings group. Names match TM4's category_definitions.json.
CATEGORY_SETTINGS = {
    "Animation": _max.range_group(True),
    "Fx": _fx(),
    "Layout": _max.range_group(False),
    "Lighting": _max.range_group(False),
}


class Alembic(Extractor):
    """Write the chosen objects to an Alembic (.abc) cache."""

    name = "alembic"
    label = "Alembic"
    dcc = "3dsmax"
    role = "alembic"
    extensions = (".abc",)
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
        if context.category == "Fx":
            group = _max.category_settings(self, context, "Fx")
            extra["ParticleAsMesh"] = bool(group.get("particle_as_mesh", False))
        elif context.category == "Lighting":
            extra["Hidden"] = False
        target = _frames.output_file(self, output_dir, context, ".abc")
        dcc = _max.handler(context)
        up_axis = str(values.get("up_axis") or "y")
        _max.run(
            self.label, lambda: dcc.export_alembic(str(target), nodes, frames, up_axis, **extra)
        )
        return [self.element(target, up_axis=up_axis)]
