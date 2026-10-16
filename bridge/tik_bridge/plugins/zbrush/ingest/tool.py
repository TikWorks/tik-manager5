"""Bring a published tool (``.ztl``) in with Load Tool, stamped by its name.

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

from tik_bridge.plugins.zbrush import _zbrush
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Tool(Ingestor):
    name = "tool"
    label = "Ingest Tool"
    dcc = "zbrush"
    roles = ("tool", "source")
    extensions = (".ztl",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _zbrush.handler(context)
        _zbrush.run(
            self.label,
            lambda: dcc.ingest(str(request.path), request.publish_version_id, request.number),
        )
        return self.stamp(request)
