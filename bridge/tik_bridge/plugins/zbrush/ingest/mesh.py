"""Bring a published mesh (OBJ, FBX, GoZ) in as a tool of its own, stamped by its name.

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

from tik_bridge.plugins.zbrush import _zbrush
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Mesh(Ingestor):
    name = "mesh"
    label = "Ingest Mesh"
    dcc = "zbrush"
    roles = ("model", "obj", "fbx")
    extensions = (".obj", ".fbx", ".goz", ".stl")
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _zbrush.handler(context)
        _zbrush.run(
            self.label,
            lambda: dcc.ingest(str(request.path), request.publish_version_id, request.number),
        )
        return self.stamp(request)
