"""USD: the current subtool exported as a USD file by ZBrush itself (Tool:Export).

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.zbrush import _zbrush
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Usd(Extractor):
    name = "usd"
    label = "USD"
    dcc = "zbrush"
    role = "usd"
    extensions = (".usd",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".usd")
        _zbrush.run(self.label, lambda: _zbrush.handler(context).export_mesh(str(target)))
        return [self.element(target)]
