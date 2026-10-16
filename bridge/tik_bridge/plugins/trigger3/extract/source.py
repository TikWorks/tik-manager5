"""Trigger Session: the session as a self-contained bundle (a folder with the ``.tr``, its
paths rewritten, and its dependencies kept once in ``_store`` beside it). TM4's
``bundle_match_id`` 31 pairs it with the Source ingest; here the role does.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Trigger Session"
    dcc = "trigger3"
    role = "source"
    extensions = (".tr",)
    uses_publish_version = True

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        number = "v%03d" % int(context.publish_version or 0)
        target = Path(output_dir) / ("SOURCE_%s_%s" % (context.name or "session", number))
        dcc = _trigger3.handler(context)
        _trigger3.run(self.label, lambda: dcc.write_bundle(str(target)))
        return [self.element(target)]
