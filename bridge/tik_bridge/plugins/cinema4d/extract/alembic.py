"""Alembic cache of the document, or of the selected objects. Animation, Fx, Layout and
Lighting write their frame range (from the shot's metadata unless set); Model and any
other category write the current frame.

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.cinema4d import _cinema4d
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext

#: Category -> its settings group. Names match TM4's category_definitions.json.
CATEGORY_SETTINGS = {
    name: _cinema4d.range_group() for name in ("Animation", "Fx", "Layout", "Lighting")
}


class Alembic(Extractor):
    name = "alembic"
    label = "Alembic"
    dcc = "cinema4d"
    role = "alembic"
    extensions = (".abc",)
    uses_publish_version = False
    settings: Dict[str, Any] = dict(CATEGORY_SETTINGS, selected_only=_cinema4d.selection_setting())

    def default_settings(self) -> Dict[str, Any]:
        return _frames.fill_frame_defaults(super().default_settings(), _cinema4d.get_ranges)

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        return _cinema4d.export(self, output_dir, context, ".abc", CATEGORY_SETTINGS)
