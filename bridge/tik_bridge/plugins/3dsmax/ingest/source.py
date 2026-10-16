"""Bring a published ``.max`` in (TM4's ``ingest/source.py``): Reference XRefs its
objects, Import merges them (duplicate names renamed instead of asking).

Better than TM4: what comes in lands in a layer named after the file; the scene
inventory updates XRef objects in place (their transforms and modifiers stay).

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from tik_bridge.plugins import _max
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Scene"
    dcc = "3dsmax"
    roles = ("source",)
    extensions = (".max",)
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _max.handler(context).ingest(
            str(request.path), request.publish_version_id, request.number, request.mode
        )
        return self.stamp(request)
