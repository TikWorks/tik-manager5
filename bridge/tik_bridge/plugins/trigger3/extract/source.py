"""Trigger Session: the session bundle (a folder with the ``.tr`` as saved and a manifest of
the files it depends on; a self-contained copy keeps them once in ``_store`` beside it).
TM4's ``bundle_match_id`` 31 pairs it with the Source ingest; here the role does. When
Tik Publish published the session's data first, the element's ``inputs`` are those
publish versions, so the rig's publish version lists what it was built from.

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
        inputs = list(getattr(dcc, "inputs", None) or ())
        if inputs:
            return [self.element(target, inputs=inputs)]
        return [self.element(target)]
