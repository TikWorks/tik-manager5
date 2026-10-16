"""Import Guides: the modules of a published ``.trg`` added to the session's guides,
stamped so the scene inventory lists them.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Guides(Ingestor):
    name = "guides"
    label = "Import Guides"
    dcc = "trigger3"
    roles = ("guides",)
    extensions = (".trg",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _trigger3.handler(context)
        _trigger3.run(
            self.label,
            lambda: dcc.ingest(str(request.path), request.publish_version_id, request.number),
        )
        return self.stamp(request)
