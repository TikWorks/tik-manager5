"""Bring a published image into Mari's Image Manager (new in TM5: TM4 had no image
ingest for Mari), ready to paint or project with.

Python 3.9 syntax: this runs inside Mari.
"""

from __future__ import annotations

from tik_bridge.handlers.mari import IMAGE_EXTENSIONS
from tik_bridge.plugins.mari import _mari
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Image(Ingestor):
    name = "image"
    label = "Ingest Image"
    dcc = "mari"
    roles = ("image", "psd")
    extensions = IMAGE_EXTENSIONS
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _mari.handler(context)
        _mari.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
