"""Tool: the current tool and its subtools as a ``.ztl``.

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.zbrush import _zbrush
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Tool(Extractor):
    name = "tool"
    label = "Tool"
    dcc = "zbrush"
    role = "tool"
    extensions = (".ztl",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".ztl")
        _zbrush.run(self.label, lambda: _zbrush.handler(context).save_tool(str(target)))
        return [self.element(target)]
