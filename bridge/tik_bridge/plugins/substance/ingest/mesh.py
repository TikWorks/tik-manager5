"""Bring a published mesh in (TM4's ``ingest/create.py``, "Create Substance Project").

TM4 could only start a new project from a mesh. Here a mesh starts a project when none
is open (UV tiles, OpenGL normals, per-vertex tangents, as TM4 set them) and, when one is
open, replaces its mesh with ``reload_mesh``, keeping the painting. The stamp lets the
scene inventory update the mesh to a newer publish version the same way.

Python 3.9 syntax: this runs inside Substance Painter.
"""

from __future__ import annotations

from tik_bridge.handlers.substance import MESH_EXTENSIONS
from tik_bridge.plugins.substance import _substance
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Mesh(Ingestor):
    name = "mesh"
    label = "Ingest Mesh"
    dcc = "substance"
    roles = ("fbx", "alembic", "usd", "obj", "gltf")
    extensions = MESH_EXTENSIONS
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _substance.handler(context)
        _substance.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
