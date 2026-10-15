"""Bring an STL in (TM4's ``ingest/stl.py``) into a layer named after the file. A bundle
of STL files comes in whole, one mesh per file.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from tik_bridge.plugins import _max
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext
from tik_manager5.plugins.api import PluginFailure


class Stl(Ingestor):
    name = "stl"
    label = "Ingest STL"
    dcc = "3dsmax"
    roles = ("stl",)
    extensions = (".stl",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _max.handler(context)
        path = request.path
        files = sorted(path.glob("*.stl")) if path.is_dir() else [path]
        if not files:
            raise PluginFailure("%s holds no STL files." % path.name)
        for found in files:
            dcc.ingest(str(found), request.publish_version_id, request.number, "import")
        return self.stamp(request)
