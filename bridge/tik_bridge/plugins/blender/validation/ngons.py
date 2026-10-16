"""Ngons: no mesh has faces with more than four sides (TM4's ``validate/ngons.py``).

Better than TM4: the message names the meshes and counts the faces; linked meshes
(another file's to fix) and meshes outside the view layer are left out; Select picks the
meshes. A warning, as TM4's was ignorable: the publish goes on.
"""

from __future__ import annotations

from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins import ValidationResult, Validator


def ngon_count(obj) -> int:
    mesh = obj.data
    return sum(1 for poly in mesh.polygons if len(poly.vertices) > 4)


class Ngons(Validator):
    name = "ngons"
    label = "Ngons"
    dcc = "blender"

    def check(self, context):
        bad, faces = [], 0
        for obj in _blender._layer_objects():
            if obj.type != "MESH" or getattr(obj.data, "library", None) is not None:
                continue
            count = ngon_count(obj)
            if count:
                bad.append(obj.name)
                faces += count
        if not bad:
            return ValidationResult.ok("No mesh has faces with more than four sides.")
        return ValidationResult.warning(
            "%s with more than four sides in %s: %s"
            % (
                _blender.plural(faces, "face"),
                _blender.plural(len(bad), "mesh", "meshes"),
                ", ".join(bad[:5]),
            ),
            items=bad,
        )

    def select(self, context, result):
        _blender.select(result.items)
