"""Bring a USD file in (TM4's ``ingest/usd.py``), with its preview materials, into a new
collection named after the file. Both modes import, as TM4.

Better than TM4: the scene's frame range stays (Blender's importer changes it by
default), and an animated USD read through a Cache File updates in place from the scene
inventory.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from tik_bridge.handlers.blender import USD_EXTENSIONS
from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Usd(Ingestor):
    name = "usd"
    label = "Ingest USD"
    dcc = "blender"
    roles = ("usd",)
    extensions = USD_EXTENSIONS
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _blender.handler(context).ingest(
            str(request.path), request.publish_version_id, request.number, "import"
        )
        return self.stamp(request)
