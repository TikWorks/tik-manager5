"""Source: the ``.kra`` itself (TM4's ``extract/source.py``).

Fixed from TM4, which saved the open document over the publish path and so left the
artist working in the publish folder: a copy of the document is saved, and the open one
keeps its name.

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.krita import _krita
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Source Document"
    dcc = "krita"
    role = "source"
    extensions = (".kra",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".kra")
        _krita.run(self.label, lambda: _krita.handler(context).save_copy(str(target)))
        return [self.element(target)]
