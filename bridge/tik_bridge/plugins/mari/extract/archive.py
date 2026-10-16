"""Archive: the whole project as one ``.mra`` (TM4's "Archive Mari Project"), for
handing a project to another studio or keeping it. Mari archives only closed projects,
so the project is saved, closed, archived and opened again.

Python 3.9 syntax: this runs inside Mari.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.mari import _mari
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Archive(Extractor):
    name = "archive"
    label = "Archive Mari Project"
    dcc = "mari"
    role = "archive"
    extensions = (".mra",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".mra")
        _mari.run(self.label, lambda: _mari.handler(context).archive(str(target)))
        return [self.element(target)]
