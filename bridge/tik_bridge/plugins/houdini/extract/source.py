"""Source: the Houdini scene itself (TM4's ``extract/source.py``).

Better than TM4: a publish runs from a sealed work version (TM5-106), so when the scene
has no unsaved changes the work version's own file is copied, byte for byte; only a scene
with unsaved changes is written through ``hou.hipFile.saveAsBackup()`` (as TM4 always
did), which never renames the open scene. The license decides the extension, as it does
for saves (``.hip``, ``.hiplc``, ``.hipnc``).

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginFailure


class Source(Extractor):
    """Copy the open scene into the publish version."""

    name = "source"
    label = "Source Scene"
    dcc = "houdini"
    role = "source"
    extensions = (".hip", ".hiplc", ".hipnc")
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        hip = _houdini.hou().hipFile
        current = _houdini.handler(context).current_scene()
        if current and os.path.isfile(current) and not hip.hasUnsavedChanges():
            source, move = current, False
        else:
            try:
                source, move = hip.saveAsBackup(), True
            except Exception as exc:  # hou.OperationFailed
                raise PluginFailure("Source scene export failed: %s" % exc, str(exc)) from exc
        suffix = os.path.splitext(str(source))[1].lower() or ".hip"
        target = _frames.output_file(self, output_dir, context, suffix)
        if move:
            shutil.move(str(source), str(target))
        else:
            shutil.copyfile(str(source), str(target))
        return [self.element(target)]
