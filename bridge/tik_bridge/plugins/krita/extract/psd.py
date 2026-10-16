"""PSD: the document, layers kept, for Photoshop (TM4's ``extract/psd.py``).

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.krita import _krita
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Psd(Extractor):
    name = "psd"
    label = "PSD"
    dcc = "krita"
    role = "psd"
    extensions = (".psd",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".psd")
        _krita.run(self.label, lambda: _krita.handler(context).export_image(str(target), {}))
        return [self.element(target)]
