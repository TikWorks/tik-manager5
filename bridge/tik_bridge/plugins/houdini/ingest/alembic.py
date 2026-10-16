"""Bring an Alembic cache in (TM4's ``ingest/alembic.py``).

An Alembic SOP in a new geometry object reads the file from disk, so Import and
Reference make the same node: it is repathed in place when the scene inventory updates
it. The path is written as ``$JOB/...`` when the file is in the project.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Alembic(Ingestor):
    name = "alembic"
    label = "Ingest Alembic"
    dcc = "houdini"
    roles = ("alembic",)
    extensions = (".abc",)
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _houdini.handler(context)
        node = dcc.import_alembic(str(request.path))
        dcc.write_input_stamp(node, request.publish_version_id, request.number)
        return self.stamp(request)
