"""Bring a published Nuke script in (TM4's ``ingest/source.py``): Reference makes a
Precomp node reading it (Nuke's reference), Import pastes its nodes, as TM4.

Fixed from TM4: pasted nodes that already load an upstream publish keep their own stamp;
the rest carry this publish's, so the script's inputs stay right.

Python 3.9 syntax: this runs inside Nuke.
"""

from __future__ import annotations

from tik_bridge.handlers.nuke import NUKE_FORMATS
from tik_bridge.plugins.nuke import _nuke
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext
from tik_manager5.plugins.api import PluginFailure


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Script"
    dcc = "nuke"
    roles = ("source",)
    extensions = tuple(NUKE_FORMATS)
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _nuke.handler(context)
        nodes = dcc.ingest(
            str(request.path), request.publish_version_id, request.number, request.mode
        )
        if not nodes and request.mode == "import":
            raise PluginFailure("Pasting %s added no nodes." % request.path.name)
        return self.stamp(request)
