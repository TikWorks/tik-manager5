"""Source: the ``.katana`` itself (TM4's ``extract/source.py``): the node graph written
to the publish folder, the open project keeps its name.

Python 3.9 syntax: this runs inside Katana.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.katana import _katana
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Source Scene"
    dcc = "katana"
    role = "source"
    extensions = (".katana",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".katana")
        _katana.run(self.label, lambda: _katana.handler(context).save_copy(str(target)))
        return [self.element(target)]
