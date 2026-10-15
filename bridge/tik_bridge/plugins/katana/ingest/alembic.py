"""Bring a published Alembic in through the Importomatic (TM4's ``ingest/importomatic.py``),
one group per asset. The scene inventory points its ``Alembic_In`` at a newer publish in
place.

Python 3.9 syntax: this runs inside Katana.
"""

from __future__ import annotations

from tik_bridge.handlers.katana import ABC_EXTENSIONS
from tik_bridge.plugins.katana import _katana
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Alembic(Ingestor):
    name = "alembic"
    label = "Ingest To Importomatic"
    dcc = "katana"
    roles = ("alembic",)
    extensions = ABC_EXTENSIONS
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
