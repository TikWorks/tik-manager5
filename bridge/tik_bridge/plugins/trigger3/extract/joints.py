"""Joints: the Joints files Trigger's Shape Joints action writes at a publish, one for
each mesh the rig declares (``<mesh>_joints.usda``), as the ``joints`` element. Shape
Author picks it to pose and sculpt on the rig's own joints. Several meshes are
``joints_<mesh>`` each (an element's role is unique in a publish version). A rig that
declares no joints publishes none.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import List

from tik_bridge.plugins.trigger3 import _trigger3
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext

#: What a Joints file ends with: ``head_joints.usda``.
SUFFIX = "_joints.usda"


class Joints(Extractor):
    name = "joints"
    label = "Shape Joints"
    dcc = "trigger3"
    role = "joints"
    extensions = (".usda",)
    uses_publish_version = False

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        dcc = _trigger3.handler(context)
        found = _trigger3.run(self.label, dcc.joints_files)
        out = []
        for path in found:
            target = Path(output_dir) / Path(path).name
            shutil.copy2(str(path), str(target))
            mesh = target.name[: -len(SUFFIX)] if target.name.endswith(SUFFIX) else target.stem
            role = self.role if len(found) == 1 else "%s_%s" % (self.role, mesh)
            out.append(ExtractedElement(role, target))
        return out
