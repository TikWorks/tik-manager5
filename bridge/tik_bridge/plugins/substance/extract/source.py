"""Source: the ``.spp`` itself (TM4's ``extract/source.py``).

A copy of the project is saved (``save_as_copy``), so the open project keeps its name and
the artist never ends up working in the publish folder.

Python 3.9 syntax: this runs inside Substance Painter.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.substance import _substance
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Source Project"
    dcc = "substance"
    role = "source"
    extensions = (".spp",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".spp")
        _substance.run(self.label, lambda: _substance.handler(context).save_copy(str(target)))
        return [self.element(target)]
