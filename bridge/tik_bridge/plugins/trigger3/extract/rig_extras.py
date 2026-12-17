"""Rig Extras: what a rig publish carries besides its session and its rig, as one bundle:
the guides (``.trg``), one Shape Joints file for each mesh the rig declares
(``<mesh>_joints.usdc``, which Shape Author poses on) and the manifest of every file the
session depends on. Each is a piece (``guides``, ``shape_joints_<mesh>``, ``manifest``),
so one of them can be ingested on its own.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.handlers.trigger3 import RIG_EXTRAS
from tik_bridge.plugins import _frames
from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class RigExtras(Extractor):
    name = RIG_EXTRAS
    label = "Rig Extras"
    dcc = "trigger3"
    role = RIG_EXTRAS
    extensions = (".trg", ".usdc", ".usda", ".json")
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        folder = _frames.output_folder(self, output_dir, context)
        # The session it belongs to: the Source element's file, beside it.
        session_name = "%s_v%03d.tr" % (
            context.name or "session",
            int(context.publish_version or 0),
        )
        dcc = _trigger3.handler(context)
        pieces = _trigger3.run(self.label, lambda: dcc.write_extras(str(folder), session_name))
        bundle = {
            name: {"extension": Path(path).suffix.lower(), "path": path, "sequential": False}
            for name, path in pieces.items()
        }
        return [self.element(folder, bundled=True, bundle_info=bundle)]
