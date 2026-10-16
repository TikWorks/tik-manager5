"""Bring an Alembic cache in: Reference makes an Alembic generator that reads the file
(the scene inventory repoints it in place); Import merges it under a Null.

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from tik_bridge.plugins.cinema4d import _cinema4d
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Alembic(Ingestor):
    name = "alembic"
    label = "Ingest Alembic"
    dcc = "cinema4d"
    roles = ("alembic",)
    extensions = (".abc",)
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
