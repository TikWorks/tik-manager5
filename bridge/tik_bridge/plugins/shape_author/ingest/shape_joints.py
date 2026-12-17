"""Take Rig Joints: a rig publish's Shape Joints piece (in its Rig Extras), which Shape
Author poses and sculpts on. Shape Author's New from rig joints… and Take rig joints… run it
through the picker; the hub's ingest panel can, once it reaches Shape Author.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.handlers.trigger3 import RIG_EXTRAS
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext
from tik_manager5.plugins.api import PluginFailure


class ShapeJoints(Ingestor):
    name = "shape_joints"
    label = "Take Rig Joints"
    dcc = "shape_author"
    roles = (RIG_EXTRAS,)
    extensions = (".usdc", ".usda")
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = getattr(context, "dcc", None)
        if dcc is None or getattr(dcc, "name", "") != "shape_author":
            raise PluginFailure("%s needs Shape Author open." % self.label)
        try:
            dcc.take_joints(str(request.path), request.publish_version_id, request.number)
        except (RuntimeError, ValueError, OSError) as exc:
            raise PluginFailure("%s failed: %s" % (self.label, exc), str(exc)) from exc
        return self.stamp(request)
