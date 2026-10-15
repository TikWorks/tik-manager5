"""SVG: every visible vector layer, merged into one SVG the canvas's size (TM4's
``extract/svg.py``). Skipped, not failed, when the document has no vector layer.

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.krita import _krita
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginSkipped


class Svg(Extractor):
    name = "svg"
    label = "SVG"
    dcc = "krita"
    role = "svg"
    extensions = (".svg",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".svg")
        try:
            _krita.handler(context).export_svg(str(target))
        except ValueError as exc:
            raise PluginSkipped("No visible vector layer: %s." % exc) from exc
        return [self.element(target)]
