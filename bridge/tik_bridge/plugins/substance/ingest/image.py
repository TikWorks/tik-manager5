"""Bring a published image in as a project resource (new in TM5: TM4 had no image
ingest for Substance Painter). It lands on the project's shelf as a texture, ready to
drop into a fill layer.

Python 3.9 syntax: this runs inside Substance Painter.
"""

from __future__ import annotations

from tik_bridge.handlers.substance import IMAGE_EXTENSIONS
from tik_bridge.plugins.substance import _substance
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Image(Ingestor):
    name = "image"
    label = "Ingest Image"
    dcc = "substance"
    roles = ("image", "psd")
    extensions = IMAGE_EXTENSIONS
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _substance.handler(context)
        _substance.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
