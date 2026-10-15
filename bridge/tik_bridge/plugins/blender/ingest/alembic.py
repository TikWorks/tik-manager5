"""Bring an Alembic cache in (TM4's ``ingest/alembic.py``), into a new collection named
after the file. The scene's frame range stays as it is. Both modes import: Blender reads
the cache from disk through a Cache File, which is what a reference is.

Better than TM4: the objects are gathered in their own collection, and the scene inventory
updates the cache in place (its Cache File is repathed; modifiers and materials the
artist added stay).

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Alembic(Ingestor):
    name = "alembic"
    label = "Ingest Alembic"
    dcc = "blender"
    roles = ("alembic",)
    extensions = (".abc",)
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _blender.handler(context).ingest(
            str(request.path), request.publish_version_id, request.number, "import"
        )
        return self.stamp(request)
