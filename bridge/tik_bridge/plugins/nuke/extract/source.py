"""Source: the Nuke script itself (TM4's ``extract/source.py``).

Fixed from TM4: TM4 ran ``nuke.scriptSave(<publish path>)``, which renamed the open
script to the published copy, so the artist's next save went into the publish. A publish
runs from a sealed work version (TM5-106), so a script without unsaved changes is copied
byte for byte; one with unsaved changes is written with ``nuke.scriptSaveToTemp``, which
never renames the script. The license decides the extension (``.nk``, ``.nknc``,
``.nkind``).

Python 3.9 syntax: this runs inside Nuke.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.nuke import _nuke
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginFailure


class Source(Extractor):
    """Copy the open script into the publish version."""

    name = "source"
    label = "Source Script"
    dcc = "nuke"
    role = "source"
    extensions = (".nk", ".nknc", ".nkind")
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        nuke = _nuke.nuke()
        dcc = _nuke.handler(context)
        current = dcc.current_scene()
        suffix = os.path.splitext(current or "")[1].lower() or dcc.file_formats[0]
        target = _frames.output_file(self, output_dir, context, suffix)
        if current and os.path.isfile(current) and not nuke.modified():
            shutil.copyfile(current, str(target))
            return [self.element(target)]
        was_modified = nuke.modified()
        try:
            nuke.scriptSaveToTemp(target.as_posix())
        except RuntimeError as exc:
            raise PluginFailure("Source script export failed: %s" % exc, str(exc)) from exc
        finally:
            nuke.root().setModified(was_modified)
        return [self.element(target)]
