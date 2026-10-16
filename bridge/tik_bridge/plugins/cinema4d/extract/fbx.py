"""FBX of the document, or of the selected objects (Cinema 4D's FBX exporter, with the
document's animation).

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins.cinema4d import _cinema4d
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Fbx(Extractor):
    name = "fbx"
    label = "FBX"
    dcc = "cinema4d"
    role = "fbx"
    extensions = (".fbx",)
    uses_publish_version = False
    settings: Dict[str, Any] = {"selected_only": _cinema4d.selection_setting()}

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        return _cinema4d.export(self, output_dir, context, ".fbx")
