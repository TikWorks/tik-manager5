"""Guides: the session's guides as a ``.trg`` library file.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Guides(Extractor):
    name = "guides"
    label = "Guides"
    dcc = "trigger3"
    role = "guides"
    extensions = (".trg",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".trg")
        dcc = _trigger3.handler(context)
        _trigger3.run(self.label, lambda: dcc.export_guides(str(target)))
        return [self.element(target)]
