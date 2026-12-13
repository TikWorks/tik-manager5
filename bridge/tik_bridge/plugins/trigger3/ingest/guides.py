"""Import Guides: the modules of a published ``.trg`` added to the session's guides,
stamped so the scene inventory lists them: a ``guides`` element, or the ``guides`` piece
of a rig publish's Rig Extras.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.handlers.trigger3 import RIG_EXTRAS
from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Guides(Ingestor):
    name = "guides"
    label = "Import Guides"
    dcc = "trigger3"
    roles = ("guides", RIG_EXTRAS)
    extensions = (".trg",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _trigger3.handler(context)
        _trigger3.run(
            self.label,
            lambda: dcc.ingest(str(request.path), request.publish_version_id, request.number),
        )
        return self.stamp(request)
