"""STL meshes, one file per mesh, in one bundle folder (TM4's ``extract/stl.py``).

STL has no frame range, so every category exports the same way.

Fixed from TM4: intermediate (deformer input) shapes are left out, so one mesh is not
exported twice; meshes sharing a short name in different groups get unique file names
instead of overwriting each other (names that differ only by case count as the same, since
publish folders are often case-insensitive); the selection is put back; a scene without
meshes or a missing stlTranslator plugin skips this extractor.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from tik_bridge.plugins.maya import _extract, _maya
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginSkipped


class Stl(Extractor):
    """Write every polygon mesh to its own STL file."""

    name = "stl"
    label = "STL"
    dcc = "maya"
    role = "stl"
    extensions = (".stl",)
    uses_publish_version = False
    settings: Dict[str, Any] = {}

    @staticmethod
    def collect() -> List[str]:
        """The transforms of every mesh in the scene, long names, each once, in order."""
        return list(dict.fromkeys(_maya.transform_of(shape) for shape in _maya.meshes()))

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        transforms = self.collect()
        if not transforms:
            raise PluginSkipped("There are no polygon meshes in the scene to export as STL.")
        _extract.ensure_plugin("stlTranslator", self.label)
        folder = _extract.output_folder(self, output_dir, context)
        cmds = _maya.cmds()
        bundle: Dict[str, Dict[str, Any]] = {}
        lowered: Set[str] = set()  # bundle's stems casefolded, kept beside it
        with _maya.keep_selection():
            for transform in transforms:
                stem = file_stem(transform, bundle, lowered)
                target = folder / (stem + ".stl")
                cmds.select(transform, replace=True)
                try:
                    cmds.file(
                        target.as_posix(),
                        force=True,
                        options="v=0;",
                        type="STLExport",
                        exportSelected=True,
                    )
                except RuntimeError as exc:
                    raise _extract.failure(self.label, exc) from exc
                bundle[stem] = {"extension": ".stl", "path": target.name, "sequential": False}
                lowered.add(stem.casefold())
        return [self.element(folder, bundled=True, bundle_info=bundle)]


def file_stem(node: str, taken, lowered: Optional[Set[str]] = None) -> str:
    """The node's short name (namespaces as ``_``), numbered when ``taken`` has it, ignoring
    case: publish folders on Windows, macOS and most NAS shares are case-insensitive.
    ``lowered`` is ``taken`` casefolded, when the caller keeps it (one mesh after another
    would otherwise casefold the whole bundle each time)."""
    base = node.split("|")[-1].replace(":", "_")
    if lowered is None:
        lowered = {key.casefold() for key in taken}
    stem, counter = base, 0
    while stem.casefold() in lowered:
        counter += 1
        stem = "%s_%d" % (base, counter)
    return stem
