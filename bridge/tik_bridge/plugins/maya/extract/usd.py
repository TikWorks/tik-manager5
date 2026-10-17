"""USD of the scene through Maya USD (TM4's ``extract/usd.py``).

Per category, as TM4: Model, LookDev and Assembly write one static, renderable-only
stage; Animation, Layout, Fx and Lighting write their frame range with sub steps; other
categories use Maya USD's defaults.

Fixed from TM4: every animated category reads its own settings group (TM4 read
Animation's for all four); skeleton and skin export are turned off with ``"none"``
(TM4 passed ``None``); static stages are written at the current frame instead of frame 1;
a missing mayaUsdPlugin skips this extractor; the current frame and the timeline are put
back.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins.maya import _extract, _maya
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting

#: Categories exported as one static frame.
STATIC_CATEGORIES = ("Model", "LookDev", "Assembly")


def _animated() -> Dict[str, Any]:
    return {
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the timeline's start.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the timeline's end.",
            from_metadata="end_frame",
        ),
        "sub_steps": Setting(
            1, type="int", label="Sub Steps", help="Samples per frame.", minimum=1
        ),
        "euler_filter": Setting(False, type="bool", label="Euler Filter"),
        "static_single_sample": Setting(False, type="bool", label="Static Single Sample"),
    }


#: Category -> its settings group. Names match TM4's category_definitions.json.
CATEGORY_SETTINGS = {
    "Animation": _animated(),
    "Layout": _animated(),
    "Fx": _animated(),
    "Lighting": _animated(),
}

#: Flags every category-specific export shares (TM4's).
COMMON = {
    "exportBlendShapes": False,
    "exportSkels": "none",
    "exportSkin": "none",
    "exportMaterialCollections": False,
    "ignoreWarnings": True,
    "selection": False,
}


class Usd(Extractor):
    """Write the scene to a USD stage with Maya USD's exporter."""

    name = "usd"
    label = "USD"
    dcc = "maya"
    role = "usd"
    extensions = (".usd",)
    uses_publish_version = False
    settings = CATEGORY_SETTINGS

    def default_settings(self) -> Dict[str, Any]:
        return _extract.fill_frame_defaults(super().default_settings())

    def export_flags(self, context: PluginContext) -> Dict[str, Any]:
        """The ``mayaUSDExport`` keyword arguments (without ``file``) for the category."""
        category = context.category
        if category in STATIC_CATEGORIES:
            return dict(COMMON, renderableOnly=True)
        if category in CATEGORY_SETTINGS:
            values = _extract.category_settings(self, context, category)
            start, end = _extract.frame_range(values)
            return dict(
                COMMON,
                eulerFilter=bool(values.get("euler_filter", False)),
                frameRange=(start, end),
                frameStride=1.0 / _extract.sub_steps(values),
                renderableOnly=False,
                staticSingleSample=bool(values.get("static_single_sample", False)),
            )
        return {}

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        _extract.ensure_plugin("mayaUsdPlugin", self.label)
        target = _extract.output_file(self, output_dir, context, ".usd")
        flags = self.export_flags(context)
        cmds = _maya.cmds()
        with _extract.keep_time():
            try:
                cmds.mayaUSDExport(file=target.as_posix(), **flags)
            except RuntimeError as exc:
                raise _extract.failure(self.label, exc) from exc
        return [self.element(target)]
