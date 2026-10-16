"""Bring a published scene in through a ``SceneReader`` (TM4's ``ingest/reader.py``): Alembic,
USD, SCC or VDB. The scene inventory points the reader at a newer publish in place.

Python 3.9 syntax: this runs inside Gaffer.
"""

from __future__ import annotations

from tik_bridge.handlers.gaffer import SCENE_EXTENSIONS
from tik_bridge.plugins.gaffer import _gaffer
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Scene(Ingestor):
    name = "scene"
    label = "Ingest Scene Reader"
    dcc = "gaffer"
    roles = ("alembic", "usd", "vdb", "source")
    extensions = SCENE_EXTENSIONS
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _gaffer.handler(context)
        _gaffer.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
