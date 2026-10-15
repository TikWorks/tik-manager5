"""STL of each chosen mesh, in one bundle folder (TM4's ``extract/stl.py``).

Fixed from TM4: the meshes are a setting (TM4 wrote every mesh); two meshes named alike
get unique file names; the selection is put back; a scene without meshes skips this
extractor with a reason instead of failing the publish.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames, _max, _preview
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginSkipped


class Stl(Extractor):
    """Write each chosen mesh to its own STL file."""

    name = "stl"
    label = "STL"
    dcc = "3dsmax"
    role = "stl"
    extensions = (".stl",)
    uses_publish_version = False
    settings: Dict[str, Any] = {"objects": _max.objects_setting()}

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        rt = _max.rt()
        geometry = set(n.handle for n in rt.geometry)
        try:
            nodes = _max.export_nodes(_max.category_settings(self, context))
        except PluginSkipped:
            nodes = []
        meshes = [n for n in nodes if n.handle in geometry]
        if not meshes:
            raise PluginSkipped("There is no mesh to write as STL.")
        folder = _frames.output_folder(self, output_dir, context)
        dcc = _max.handler(context)
        bundle: Dict[str, Dict[str, Any]] = {}
        for mesh in meshes:
            stem = _preview.unique(str(mesh.name).replace(" ", "_"), bundle)
            target = folder / (stem + ".stl")
            _max.run(self.label, lambda t=target, m=mesh: dcc.export_stl(str(t), m))
            bundle[stem] = {"extension": ".stl", "path": target.name, "sequential": False}
        return [self.element(folder, bundled=True, bundle_info=bundle)]
