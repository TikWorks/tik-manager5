"""STL, one file per object, in one bundle folder (TM4's ``extract/stl.py``).

STL has no frame range, so every category exports the same way.

Fixed from TM4: objects sharing a name in different networks get unique file names
instead of overwriting each other; the objects are a setting (TM4 took every ``geo``
node, its own export node's leftovers included); the export network is always cleaned
up, also when one file fails.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext


class Stl(Extractor):
    """Write every chosen object to its own STL file."""

    name = "stl"
    label = "STL"
    dcc = "houdini"
    role = "stl"
    extensions = (".stl",)
    uses_publish_version = False
    settings: Dict[str, Any] = {"objects": _houdini.objects_setting()}

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        objects = _houdini.export_objects(_houdini.category_settings(self, context))
        folder = _frames.output_folder(self, output_dir, context)
        bundle: Dict[str, Dict[str, Any]] = {}
        with _houdini.export_network(self.role) as geo:
            for found in objects:
                stem = file_stem(found.name(), bundle)
                target = folder / (stem + ".stl")
                merged = _houdini.merge(geo, [found], pack=False, name=stem + "_merge")
                rop = geo.createNode("rop_geometry", node_name=stem + "_rop")
                rop.setInput(0, merged)
                rop.parm("sopoutput").set(target.as_posix())
                rop.parm("trange").set("off")
                _houdini.render(rop, self.label)
                bundle[stem] = {"extension": ".stl", "path": target.name, "sequential": False}
        return [self.element(folder, bundled=True, bundle_info=bundle)]


def file_stem(name: str, taken) -> str:
    """``name``, numbered when ``taken`` has it."""
    stem, counter = name, 0
    while stem in taken:
        counter += 1
        stem = "%s_%d" % (name, counter)
    return stem
