"""Maya ASCII: the current subtool exported as a ``.ma`` by ZBrush itself (Tool:Export).

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.zbrush import _zbrush
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Maya(Extractor):
    name = "maya"
    label = "Maya ASCII"
    dcc = "zbrush"
    role = "maya"
    extensions = (".ma",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".ma")
        _zbrush.run(self.label, lambda: _zbrush.handler(context).export_mesh(str(target)))
        return [self.element(target)]
