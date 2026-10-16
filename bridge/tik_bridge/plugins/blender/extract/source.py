"""Source: the ``.blend`` itself (TM4's ``extract/source.py``).

Saved as a copy (``save_as_mainfile(copy=True)``, as TM4), so the open file keeps its name
and the artist's next save stays in the work. Fixed from TM4: paths relative to the file
(``//textures/...``) are remapped to the publish folder, so the published copy still finds
them.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    """Save a copy of the open file into the publish version."""

    name = "source"
    label = "Source Scene"
    dcc = "blender"
    role = "source"
    extensions = (".blend",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".blend")
        _blender.run(self.label, lambda: _blender.handler(context).save_copy(target.as_posix()))
        return [self.element(target)]
