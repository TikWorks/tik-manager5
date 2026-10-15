"""Bring a published image in as a smart object (new in TM5: TM4's Photoshop ingested
only ``.psd`` files).

Reference places it linked, so the scene inventory updates it in place; Import embeds
it. Works for any image publish: Photoshop's own Image extract, a Maya playblast frame,
a Nuke render.

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge.handlers.photoshop import IMAGE_EXTENSIONS
from tik_bridge.plugins.photoshop import _photoshop
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Image(Ingestor):
    name = "image"
    label = "Ingest Image"
    dcc = "photoshop"
    roles = ("image",)
    extensions = IMAGE_EXTENSIONS
    modes = ("reference", "import")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _photoshop.handler(context)
        _photoshop.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
