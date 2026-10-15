"""Bring a published USD in through a ``UsdIn`` node (TM4's ``ingest/usd.py``). The scene
inventory points it at a newer publish in place.

Python 3.9 syntax: this runs inside Katana.
"""

from __future__ import annotations

from tik_bridge.handlers.katana import USD_EXTENSIONS
from tik_bridge.plugins.katana import _katana
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Usd(Ingestor):
    name = "usd"
    label = "Ingest Usd"
    dcc = "katana"
    roles = ("usd",)
    extensions = USD_EXTENSIONS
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
