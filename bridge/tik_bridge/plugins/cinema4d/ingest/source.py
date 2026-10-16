"""Bring a published ``.c4d`` in: Reference makes an XRef (the scene inventory points it
at a newer publish in place); Import merges it under a Null named after it.

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from tik_bridge.plugins.cinema4d import _cinema4d
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Scene"
    dcc = "cinema4d"
    roles = ("source",)
    extensions = (".c4d",)
    modes = ("reference", "import")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _cinema4d.handler(context)
        _cinema4d.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
