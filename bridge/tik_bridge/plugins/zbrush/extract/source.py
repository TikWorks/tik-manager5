"""Source Scene: the saved project (``.zpr``), or the tool of a ``.ztl`` work, copied;
ZBrush keeps it open as it is.

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.zbrush import _zbrush
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Source Scene"
    dcc = "zbrush"
    role = "source"
    extensions = (".zpr", ".ztl")
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        dcc = _zbrush.handler(context)
        ext = os.path.splitext(dcc.current_scene() or "")[1].lower() or ".zpr"
        target = _frames.output_file(self, output_dir, context, ext)
        _zbrush.run(self.label, lambda: dcc.save_copy(str(target)))
        return [self.element(target)]
