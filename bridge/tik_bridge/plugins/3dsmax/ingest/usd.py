"""Bring a USD file in (TM4's ``ingest/usd.py``) with its materials, at the current time,
into a layer named after the file. Import only, as TM4.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from tik_bridge.handlers.max import USD_EXTENSIONS
from tik_bridge.plugins import _max
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Usd(Ingestor):
    name = "usd"
    label = "Ingest USD"
    dcc = "3dsmax"
    roles = ("usd",)
    extensions = USD_EXTENSIONS
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _max.handler(context).ingest(
            str(request.path), request.publish_version_id, request.number, "import"
        )
        return self.stamp(request)
