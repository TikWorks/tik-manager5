"""Source: the ``.max`` scene itself (TM4's ``extract/source.py``).

A saved scene without unsaved changes is copied byte for byte; otherwise a copy is saved
(``saveMaxFile`` with ``useNewFile=False``, as TM4), so the open scene keeps its name and
its unsaved flag either way.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames, _max
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    """Copy the open scene into the publish version."""

    name = "source"
    label = "Source Scene"
    dcc = "3dsmax"
    role = "source"
    extensions = (".max",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".max")
        _max.run(self.label, lambda: _max.handler(context).save_copy(str(target)))
        return [self.element(target)]
