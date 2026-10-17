"""Source: the ``.c4d`` itself, a clone of the document written to the publish folder;
the open document keeps its name and its unsaved state.

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.cinema4d import _cinema4d
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Source Scene"
    dcc = "cinema4d"
    role = "source"
    extensions = (".c4d",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".c4d")
        _cinema4d.run(self.label, lambda: _cinema4d.handler(context).save_copy(str(target)))
        return [self.element(target)]
