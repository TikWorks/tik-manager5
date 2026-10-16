"""Plugins that ship with the engine.

``SceneCopy`` publishes the saved scene file itself, TM4's ``source`` extract. A publish
runs it when no extractor is loaded for the DCC, so studio and project validators still
gate a publish before any extractor is set up.

Python 3.9 syntax: the bridge imports this inside DCCs.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginFailure

__all__ = ["SceneCopy"]


class SceneCopy(Extractor):
    name = "scene"
    label = "Scene"
    role = "scene"
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> list[ExtractedElement]:
        scene = context.dcc.get_scene_file() if context.dcc is not None else None
        if not scene or not Path(scene).is_file():
            raise PluginFailure("The scene is not saved, so there is nothing to publish.")
        target = Path(output_dir) / Path(scene).name
        shutil.copy2(scene, target)
        return [self.element(target)]
