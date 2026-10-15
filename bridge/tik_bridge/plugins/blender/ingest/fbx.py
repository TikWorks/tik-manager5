"""Bring an FBX in (TM4's ``ingest/fbx.py``), with its custom normals and animation, into
a new collection named after the file. Blender cannot reference an FBX: Import only.

Fixed from TM4: TM4 passed ``bake_anim``, which Blender's FBX importer does not take, so
importing Animation, Fx, Layout and Lighting FBX files failed.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Fbx(Ingestor):
    name = "fbx"
    label = "Ingest FBX"
    dcc = "blender"
    roles = ("fbx",)
    extensions = (".fbx",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _blender.handler(context).ingest(
            str(request.path), request.publish_version_id, request.number, "import"
        )
        return self.stamp(request)
