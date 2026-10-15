"""Bring a published image in (TM4's ``ingest/image.py`` opened it as its own
document, untracked).

Reference adds a file layer that Krita reloads from disk and the scene inventory updates
in place; Import copies its pixels into a paint layer. Opening a publish to work on it is
the hub's Open, not an ingest.

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

from tik_bridge.handlers.krita import IMAGE_EXTENSIONS
from tik_bridge.plugins.krita import _krita
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Image(Ingestor):
    name = "image"
    label = "Ingest Image"
    dcc = "krita"
    roles = ("image",)
    extensions = IMAGE_EXTENSIONS
    modes = ("reference", "import")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _krita.handler(context)
        _krita.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
