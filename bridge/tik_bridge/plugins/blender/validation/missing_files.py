"""Missing Files: every file the scene reads (images, linked libraries, Alembic and USD
caches, sounds, movie clips, fonts, volumes) is on disk or packed.

New in TM5. Paths relative to the ``.blend`` (``//``) resolve from it; a sequence or UDIM
image is checked by its first file; another file's linked datablocks are left out (that
file's to fix). Select picks the objects that use a missing image or cache.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins import ValidationResult, Validator

#: ``bpy.data`` collections whose datablocks read a file through ``filepath``.
FILE_BLOCKS = ("images", "libraries", "cache_files", "sounds", "movieclips", "fonts", "volumes")


def _first_file(path: str) -> str:
    """A UDIM's ``<UDIM>`` and a sequence's ``#`` frames, as the first tile and frame."""
    return path.replace("<UDIM>", "1001").replace("<UVTILE>", "u1_v1")


def missing():
    """``(kind, datablock, path)`` for every file the scene reads that is not there."""
    from tik_bridge.handlers.blender import _abspath

    data = _blender.bpy().data
    for kind in FILE_BLOCKS:
        for block in getattr(data, kind, ()):
            raw = str(getattr(block, "filepath", "") or "")
            if not raw or raw.startswith("<") or getattr(block, "library", None) is not None:
                continue  # generated, built in, or another file's
            if getattr(block, "packed_file", None) is not None:
                continue
            if kind == "images" and getattr(block, "source", "FILE") not in (
                "FILE",
                "SEQUENCE",
                "TILED",
                "MOVIE",
            ):
                continue
            path = _abspath(_first_file(raw))
            if kind == "images" and getattr(block, "source", "") == "SEQUENCE":
                folder = os.path.dirname(path)
                if os.path.isdir(folder) and os.listdir(folder):
                    continue
            if not os.path.exists(path):
                yield kind, block, path


def _users(blocks) -> list:
    """Objects whose materials use one of the missing images, or that read a missing
    cache."""
    from tik_bridge.handlers.blender import cache_files

    blocks = set(blocks)
    # A material shared by many objects has its node tree walked once.
    by_material = {}

    def material_uses(material) -> bool:
        if material not in by_material:
            tree = getattr(material, "node_tree", None)
            by_material[material] = any(
                getattr(n, "image", None) in blocks for n in getattr(tree, "nodes", ())
            )
        return by_material[material]

    names = []
    for obj in _blender._layer_objects():
        if any(c in blocks for c in cache_files([obj])) or any(
            material_uses(getattr(slot, "material", None))
            for slot in getattr(obj, "material_slots", ())
        ):
            names.append(obj.name)
    return names


class MissingFiles(Validator):
    name = "missing_files"
    label = "Missing Files"
    dcc = "blender"

    def check(self, context):
        found = list(missing())
        if not found:
            return ValidationResult.ok("Every file the scene reads is on disk.")
        users = _users([block for _kind, block, _path in found])
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _blender.plural(len(found), "file is", "files are"),
                ", ".join(os.path.basename(path) for _k, _b, path in found[:3]),
            ),
            items=users or [block.name for _kind, block, _path in found],
        )

    def select(self, context, result):
        _blender.select(result.items)
