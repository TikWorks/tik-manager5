"""Trigger Session: the published session, the ``.tr`` alone (the same file a work version
is; a self-contained copy keeps its dependencies once in ``_store`` beside it). TM4's
``bundle_match_id`` 31 pairs it with the Source ingest; here the role does. When Tik
Publish published the session's data first, the element's ``inputs`` are those publish
versions, so the rig's publish version lists what it was built from.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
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
        target = _frames.output_file(self, output_dir, context, ".tr")
        dcc = _trigger3.handler(context)
        _trigger3.run(self.label, lambda: dcc.write_session(str(target)))
        inputs = list(getattr(dcc, "inputs", None) or ())
        if inputs:
            return [self.element(target, inputs=inputs)]
        return [self.element(target)]
