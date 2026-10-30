"""Bring a published ``.psd`` or ``.psb`` in as a smart object (TM4's
``ingest/source.py`` opened it instead, untracked).

Reference places it linked: the scene inventory relinks it to a new version in place,
keeping its transform, masks and effects. Import embeds it. Opening a publish to work on
it is the hub's Open, not an ingest.

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge.handlers.photoshop import DOCUMENT_EXTENSIONS
from tik_bridge.plugins.photoshop import _photoshop
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Document"
    dcc = "photoshop"
    roles = ("source",)
    extensions = DOCUMENT_EXTENSIONS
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
