"""Bring a published Houdini scene in (TM4's ``ingest/source.py``).

Houdini has no file references, so a scene is merged; this ingestor offers Import only
(TM4 offered Reference too and merged anyway). Fixed from TM4: the top nodes the merge
adds carry the input stamp, and a name clash keeps both nodes instead of overwriting.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from tik_bridge.handlers.houdini import HIP_FORMATS
from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext
from tik_manager5.plugins.api import PluginFailure


class Source(Ingestor):
    name = "source"
    label = "Merge Source Scene"
    dcc = "houdini"
    roles = ("source",)
    extensions = tuple(HIP_FORMATS)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _houdini.handler(context)
        try:
            nodes = dcc.merge_scene(str(request.path))
        except Exception as exc:  # hou.OperationFailed / LoadWarning
            raise PluginFailure("Could not merge %s: %s" % (request.path.name, exc)) from exc
        if not nodes:
            raise PluginFailure("Merging %s added no nodes." % request.path.name)
        for node in nodes:
            dcc.write_input_stamp(node, request.publish_version_id, request.number)
        return self.stamp(request)
