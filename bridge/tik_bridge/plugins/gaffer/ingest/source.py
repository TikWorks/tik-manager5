"""Bring a published ``.gfr`` in (TM4's ``ingest/source.py``): its nodes are imported into a
Box named after it, stamped so the scene inventory lists it.

Python 3.9 syntax: this runs inside Gaffer.
"""

from __future__ import annotations

from tik_bridge.plugins.gaffer import _gaffer
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Scene"
    dcc = "gaffer"
    roles = ("source",)
    extensions = (".gfr",)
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
