"""Bring a published ``.psd`` in (TM4's ``ingest/psd.py`` opened it as its own
document, untracked).

Reference adds a file layer that Krita reloads from disk and the scene inventory updates
in place; Import copies its pixels into a paint layer. Opening a publish to work on it is
the hub's Open, not an ingest.

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

from tik_bridge.plugins.krita import _krita
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Psd(Ingestor):
    name = "psd"
    label = "Ingest PSD"
    dcc = "krita"
    roles = ("psd", "source")
    extensions = (".psd",)
    modes = ("reference", "import")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _krita.handler(context)
        _krita.run(
            self.label,
            lambda: dcc.ingest(
                str(request.path), request.publish_version_id, request.number, request.mode
            ),
        )
        return self.stamp(request)
