"""Source: the Affinity document of the work version, copied as it was saved (``.af``,
``.afphoto``, ``.afdesign`` or ``.afpub``).

Python 3.9 syntax: this runs in Tik Manager's Affinity host.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginFailure


def _handler(context: PluginContext):
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "affinity":
        return found
    from tik_bridge.handlers.affinity import AffinityHandler

    return AffinityHandler()


class Source(Extractor):
    name = "source"
    label = "Source Document"
    dcc = "affinity"
    role = "source"
    extensions = (".af", ".afphoto", ".afdesign", ".afpub")
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        dcc = _handler(context)
        scene = dcc.current_scene()
        if scene is None:
            raise PluginFailure("Source Document failed: no Affinity work version is checked out.")
        target = _frames.output_file(self, output_dir, context, os.path.splitext(scene)[1])
        dcc.save_copy(str(target))
        return [self.element(target)]
