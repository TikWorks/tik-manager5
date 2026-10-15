"""Bring a published ``.katana`` in (TM4's ``ingest/source.py``): its nodes are imported
into a group named after it, stamped so the scene inventory lists it.

Python 3.9 syntax: this runs inside Katana.
"""

from __future__ import annotations

from tik_bridge.plugins.katana import _katana
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Scene"
    dcc = "katana"
    roles = ("source",)
    extensions = (".katana",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _katana.handler(context)
        _katana.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
