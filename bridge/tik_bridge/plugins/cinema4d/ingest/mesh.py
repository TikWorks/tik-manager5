"""Bring an FBX, USD or OBJ in, merged under a Null named after it.

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from tik_bridge.plugins.cinema4d import _cinema4d
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Mesh(Ingestor):
    name = "mesh"
    label = "Ingest FBX, USD or OBJ"
    dcc = "cinema4d"
    roles = ("fbx", "usd", "obj", "model")
    extensions = (".fbx", ".usd", ".usda", ".usdc", ".usdz", ".obj")
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _cinema4d.handler(context)
        _cinema4d.run(
            self.label,
            lambda: dcc.ingest(str(request.path), request.publish_version_id, request.number),
        )
        return self.stamp(request)
