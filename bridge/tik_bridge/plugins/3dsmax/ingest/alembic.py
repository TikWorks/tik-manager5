"""Bring an Alembic cache in (TM4's ``ingest/alembic.py``), into a layer named after the
file. The scene's time range stays (TM4 fit it to the cache for every category but
Model). Both modes import: 3ds Max reads the cache from disk, so the scene inventory
updates it in place.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from tik_bridge.plugins import _max
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Alembic(Ingestor):
    name = "alembic"
    label = "Ingest Alembic"
    dcc = "3dsmax"
    roles = ("alembic",)
    extensions = (".abc",)
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _max.handler(context).ingest(
            str(request.path),
            request.publish_version_id,
            request.number,
            "import",
            up_axis=_max.up_axis_of(request, context),
        )
        return self.stamp(request)
