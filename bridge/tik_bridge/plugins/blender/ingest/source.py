"""Bring a published ``.blend`` in (TM4's ``ingest/source.py``): Reference links its
collections (the Library carries the stamp), Import appends its objects into a new
collection named after the file.

Better than TM4: an appended file lands in its own collection instead of loose in the
scene, and the scene inventory can update a linked file in place (the library is
repathed and reloaded, the artist's overrides stay).

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Scene"
    dcc = "blender"
    roles = ("source",)
    extensions = (".blend",)
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _blender.handler(context).ingest(
            str(request.path), request.publish_version_id, request.number, request.mode
        )
        return self.stamp(request)
