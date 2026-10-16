"""Bring geometry or a camera cache in with a ReadGeo node (Alembic, FBX, OBJ, USD).

New in TM5 for Nuke: TM4's Nuke ingestors read only scripts and image sequences.

Python 3.9 syntax: this runs inside Nuke.
"""

from __future__ import annotations

from tik_bridge.handlers.nuke import GEO_EXTENSIONS
from tik_bridge.plugins.nuke import _nuke
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Geometry(Ingestor):
    name = "geometry"
    label = "Ingest Geometry"
    dcc = "nuke"
    roles = ()
    extensions = tuple(GEO_EXTENSIONS)
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _nuke.handler(context)
        node = dcc.read_geo(str(request.path))
        dcc.write_input_stamp(node, request.publish_version_id, request.number)
        return self.stamp(request)
