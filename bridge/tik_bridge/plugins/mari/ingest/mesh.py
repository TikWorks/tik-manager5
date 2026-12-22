"""Bring a published mesh in (TM4's ``ingest/create.py``, "Create Mari Project").

TM4 could only start a new project from a mesh, closing the open one. Here a mesh starts
a project when none is open (TM4's Base Color, Specular, Roughness and Bump channels,
the metadata's frame range) and is added to the open project otherwise. The scene
inventory updates it to a newer publish as a new geometry version of the same object,
so the painting stays.

Python 3.9 syntax: this runs inside Mari.
"""

from __future__ import annotations

from tik_bridge.handlers.mari import MESH_EXTENSIONS
from tik_bridge.plugins.mari import _mari
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Mesh(Ingestor):
    name = "mesh"
    label = "Ingest Mesh"
    dcc = "mari"
    roles = ("alembic", "fbx", "usd", "obj")
    extensions = MESH_EXTENSIONS
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _mari.handler(context)
        # The receiving task's frame range; with no project open there is no such task yet,
        # so (as TM4) the range of the work that published the mesh.
        frames = {
            key: context.metadata.get(key, context.source_metadata.get(key))
            for key in ("start_frame", "end_frame")
        }
        _mari.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path),
                request.publish_version_id,
                request.number,
                request.mode,
                frames=frames,
            ),
        )
        return self.stamp(request)
