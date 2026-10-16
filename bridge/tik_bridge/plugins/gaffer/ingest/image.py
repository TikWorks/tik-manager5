"""Bring a published image in through an ``ImageReader`` (new in TM5: TM4 read only scenes).
The scene inventory points the reader at a newer publish in place.

Python 3.9 syntax: this runs inside Gaffer.
"""

from __future__ import annotations

from tik_bridge.handlers.gaffer import IMAGE_EXTENSIONS
from tik_bridge.plugins.gaffer import _gaffer
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Image(Ingestor):
    name = "image"
    label = "Ingest Image Reader"
    dcc = "gaffer"
    roles = ("image", "render", "preview")
    extensions = IMAGE_EXTENSIONS
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _gaffer.handler(context)
        _gaffer.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
