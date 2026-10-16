"""Open Trigger Session: the session inside a published bundle folder, opened in Trigger
(TM4's Source ingest).

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Source(Ingestor):
    name = "source"
    label = "Open Trigger Session"
    dcc = "trigger3"
    roles = ("source",)
    extensions = (".tr",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _trigger3.handler(context)
        _trigger3.run(
            self.label,
            lambda: dcc.ingest(str(request.path), request.publish_version_id, request.number),
        )
        return self.stamp(request)
