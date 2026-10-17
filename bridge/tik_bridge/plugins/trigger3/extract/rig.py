"""Rig: the built rig as a Maya binary scene (Trigger's own build when its Tik Publish
action runs, else built now). The Guides extract draws the guides back from the
document, so it works after a build deleted them.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Rig(Extractor):
    name = "rig"
    label = "Rig"
    dcc = "trigger3"
    role = "rig"
    extensions = (".mb",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".mb")
        dcc = _trigger3.handler(context)
        _trigger3.run(self.label, lambda: dcc.build_rig(str(target)))
        return [self.element(target)]
