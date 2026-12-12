"""Open as Built: a published session opened with every Tik Manager reference pinned to
the version its publish read, so a field that follows LIVE reads what the rig was built
from (the bundle manifest's ``inputs``, which Tik Publish records).

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class AsBuilt(Ingestor):
    name = "as_built"
    label = "Open as Built"
    dcc = "trigger3"
    roles = ("source",)
    extensions = (".tr",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _trigger3.handler(context)
        _trigger3.run(self.label, lambda: dcc.open_as_built(str(request.path)))
        return self.stamp(request)
