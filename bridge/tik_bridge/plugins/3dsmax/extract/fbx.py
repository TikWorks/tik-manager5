"""FBX of chosen objects (TM4's ``extract/fbx.py``).

Per category, as Maya's FBX extractor: Model drops animation, skins, morphs, cameras and
lights; Rig keeps skins and morphs; Animation, Layout and Lighting keep animation over
their frame range (Layout and Lighting with cameras and lights), baked when Bake
Animation is on; Fx bakes, without cameras and lights; other categories use the
defaults.

Fixed from TM4: Layout read a bake setting its group did not declare (``None``); Fx's
"sub steps" went to the bake step; the objects are a setting; the selection is put back.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames, _max
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting


def _animation_group() -> Dict[str, Any]:
    group = _max.range_group(False)
    group.update(
        bake_step=Setting(1, type="int", label="Bake Step", help="Bake every Nth frame."),
        bake_animation=Setting(False, type="bool", label="Bake Animation"),
        bake_resample_all=Setting(False, type="bool", label="Bake Resample All"),
    )
    return group


def _fx_group() -> Dict[str, Any]:
    group = _max.range_group(False)
    group["bake_step"] = Setting(1, type="int", label="Bake Step", help="Bake every Nth frame.")
    return group


CATEGORY_SETTINGS = {
    "Animation": _animation_group(),
    "Layout": _animation_group(),
    "Fx": _fx_group(),
    "Lighting": _max.range_group(False),
}

_NO_EXTRAS = {"Cameras": False, "Lights": False}


class Fbx(Extractor):
    """Write the chosen objects to an FBX file."""

    name = "fbx"
    label = "FBX"
    dcc = "3dsmax"
    role = "fbx"
    extensions = (".fbx",)
    uses_publish_version = False
    settings: Dict[str, Any] = dict(CATEGORY_SETTINGS, objects=_max.objects_setting())

    def default_settings(self) -> Dict[str, Any]:
        return _max.fill_frame_defaults(super().default_settings())

    def options(self, context: PluginContext):
        """``(frames, FBXExporterSetParam values)`` for ``context.category``."""
        category = context.category
        if category == "Model":
            return None, dict(_NO_EXTRAS, Skin=False, Shape=False)
        if category == "Rig":
            return None, dict(_NO_EXTRAS, Skin=True, Shape=True)
        if category not in CATEGORY_SETTINGS:
            return None, {}
        values = _max.category_settings(self, context, category)
        start, end = _frames.frame_range(values)
        frames = (start, end, _frames.sub_steps(values, "bake_step"))
        if category == "Fx":
            return frames, dict(_NO_EXTRAS, BakeAnimation=True, BakeResampleAnimation=True)
        params: Dict[str, Any] = {
            "BakeAnimation": bool(values.get("bake_animation", False)),
            "BakeResampleAnimation": bool(values.get("bake_resample_all", False)),
        }
        if category in ("Layout", "Lighting"):
            params.update(Cameras=True, Lights=True)
        return frames, params

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        nodes = _max.export_nodes(_max.category_settings(self, context))
        frames, params = self.options(context)
        target = _frames.output_file(self, output_dir, context, ".fbx")
        dcc = _max.handler(context)
        _max.run(self.label, lambda: dcc.export_fbx(str(target), nodes, frames, **params))
        return [self.element(target)]
