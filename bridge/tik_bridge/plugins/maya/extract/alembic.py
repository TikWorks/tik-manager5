"""Alembic cache of the scene (TM4's ``extract/alembic.py``).

Per category, as TM4: Animation and Fx write their frame range with sub steps, Layout and
Lighting their frame range on whole frames, Model and any other category one static frame.

Fixed from TM4: a missing AbcExport plugin skips this extractor instead of breaking the
publish dialog; Model exports the current frame instead of frame 0; the frame range follows
the timeline when the extract runs; a backwards range or zero sub steps fail with a clear
message; the file path is quoted so folders with spaces work; the current frame and the
timeline are put back.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from tik_bridge.plugins.maya import _extract, _maya
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting

#: Flags every export uses (TM4's).
BASE_FLAGS = "-uvWrite -worldSpace -writeUVSets -renderableOnly -writeVisibility -dataFormat ogawa"


def _range(with_sub_steps: bool) -> Dict[str, Any]:
    group: Dict[str, Any] = {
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
    }
    if with_sub_steps:
        group["sub_steps"] = Setting(
            1, type="int", label="Sub Steps", help="Samples per frame.", minimum=1
        )
    return group


#: Category -> its settings group. Names match TM4's category_definitions.json.
CATEGORY_SETTINGS = {
    "Animation": _range(True),
    "Fx": _range(True),
    "Layout": _range(False),
    "Lighting": _range(False),
}


class Alembic(Extractor):
    """Write the scene's renderable geometry to an Alembic (.abc) cache."""

    name = "alembic"
    label = "Alembic"
    dcc = "maya"
    role = "alembic"
    extensions = (".abc",)
    uses_publish_version = False
    settings = CATEGORY_SETTINGS

    def default_settings(self) -> Dict[str, Any]:
        return _extract.fill_frame_defaults(super().default_settings())

    def frames(self, context: PluginContext) -> Optional[Dict[str, float]]:
        """``{"start", "end", "step"}`` for an animated category, None for a static frame."""
        if context.category not in CATEGORY_SETTINGS:
            return None
        values = _extract.category_settings(self, context, context.category)
        start, end = _extract.frame_range(values)
        steps = _extract.sub_steps(values) if "sub_steps" in values else 1
        return {"start": start, "end": end, "step": 1.0 / steps}

    def job(self, path: Path, context: PluginContext) -> str:
        """The ``AbcExport -j`` job string."""
        frames = self.frames(context)
        if frames is None:
            frame = float(_maya.cmds().currentTime(query=True))
            flags = "-frameRange %g %g %s" % (frame, frame, BASE_FLAGS)
        else:
            flags = "-frameRange %g %g -step %g %s" % (
                frames["start"],
                frames["end"],
                frames["step"],
                BASE_FLAGS,
            )
        return "%s -file %s" % (flags, _extract.mel_path(path))

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        _extract.ensure_plugin("AbcExport", self.label)
        target = _extract.output_file(self, output_dir, context, ".abc")
        job = self.job(target, context)
        cmds = _maya.cmds()
        # AbcExport marks the scene modified; a saved work version stays saved.
        with _extract.keep_modified(), _extract.keep_time():
            try:
                cmds.AbcExport(j=job)
            except RuntimeError as exc:
                raise _extract.failure(self.label, exc) from exc
        return [self.element(target)]
