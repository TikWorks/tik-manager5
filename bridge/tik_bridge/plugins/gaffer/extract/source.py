"""Source: the ``.gfr`` itself (TM4's ``extract/source.py``): the script written
to the publish folder, the open script keeps its name.

Python 3.9 syntax: this runs inside Gaffer.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.gaffer import _gaffer
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Source Scene"
    dcc = "gaffer"
    role = "source"
    extensions = (".gfr",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".gfr")
        _gaffer.run(self.label, lambda: _gaffer.handler(context).save_copy(str(target)))
        return [self.element(target)]
