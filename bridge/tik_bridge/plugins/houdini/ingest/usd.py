"""Bring a USD file into ``/stage`` (TM4's ``ingest/usd.py``).

Reference makes a LOP Reference node; Import makes a Sublayer node, as TM4. The path is
written as ``$JOB/...`` when the file is in the project.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Usd(Ingestor):
    name = "usd"
    label = "Ingest USD"
    dcc = "houdini"
    roles = ("usd",)
    extensions = (".usd", ".usda", ".usdc", ".usdz", ".usdnc", ".usdlc")
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _houdini.handler(context)
        mode = "reference" if request.mode == "reference" else "sublayer"
        node = dcc.load_usd(str(request.path), mode)
        dcc.write_input_stamp(node, request.publish_version_id, request.number)
        return self.stamp(request)
