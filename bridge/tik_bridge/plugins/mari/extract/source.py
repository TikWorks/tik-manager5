"""Source: a backup of the project (``.mri``), TM4's "Mri Backup".

The backup goes into the publish folder, named after the publish; the open project keeps
backing up into its work folder. Mari names the file itself (``Project-<name>.mri``) and
writes its data beside it, so the element is the file Mari wrote.

Python 3.9 syntax: this runs inside Mari.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.mari import _mari
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Source(Extractor):
    name = "source"
    label = "Mri Backup"
    dcc = "mari"
    role = "source"
    extensions = (".mri",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        target = _frames.output_file(self, output_dir, context, ".mri")
        written = _mari.run(self.label, lambda: _mari.handler(context).save_copy(str(target)))
        return [self.element(written)]
