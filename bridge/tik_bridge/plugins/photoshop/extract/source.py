"""Source: the document itself, as a ``.psd`` or, for a large document, a ``.psb``
(TM4's ``extract/source.py``).

Saved as a copy, so the open document keeps its name and the artist's next save stays in
the work.

Python 3.9 syntax.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.handlers.photoshop import DOCUMENT_EXTENSIONS
from tik_bridge.plugins import _frames
from tik_bridge.plugins.photoshop import _photoshop
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    """Save a copy of the open document into the publish version."""

    name = "source"
    label = "Source Document"
    dcc = "photoshop"
    role = "source"
    extensions = DOCUMENT_EXTENSIONS
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        dcc = _photoshop.handler(context)
        current = dcc.current_scene() or ""
        ext = ".psb" if current.lower().endswith(".psb") else ".psd"
        target = _frames.output_file(self, output_dir, context, ext)
        _photoshop.run(self.label, lambda: dcc.save_document(str(target), copy=True))
        return [self.element(target)]
