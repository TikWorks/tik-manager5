"""Bring an FBX in (TM4's ``ingest/fbx.py``) as new nodes, with their animation, into a
layer named after the file. 3ds Max cannot reference an FBX: Import only.

Fixed from TM4: TM4 merged Animation, Layout, Fx and Lighting FBX files into existing
nodes with the same names, changing the artist's objects without a word.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from tik_bridge.plugins import _max
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Fbx(Ingestor):
    name = "fbx"
    label = "Ingest FBX"
    dcc = "3dsmax"
    roles = ("fbx",)
    extensions = (".fbx",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _max.handler(context).ingest(
            str(request.path),
            request.publish_version_id,
            request.number,
            "import",
            animation=context.category != "Model",  # as TM4
        )
        return self.stamp(request)
