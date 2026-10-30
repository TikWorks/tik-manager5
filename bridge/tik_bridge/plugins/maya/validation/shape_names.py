"""Shape names: each shape is named after its transform (``body`` -> ``bodyShape``,
``bodyShape1``... for more shapes).

Better than TM4: the name must match its own transform (TM4 passed any name ending in
"Shape"), intermediate deformer shapes (``...ShapeOrig``) are left alone, and Fix
gives a transform's shapes unique names (TM4 renamed them all to the same name).
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds, unique_name
from tik_manager5.plugins import ValidationResult, Validator


def _expected(shape: str) -> str:
    return _checks.short(_checks.parent_path(shape)) + "Shape"


def _well_named(shape: str) -> bool:
    # The expected name plus optional digits; a string test, not a regex compiled per
    # transform (this runs after every save). isdecimal matches what \d matches.
    name, expected = _checks.short(shape), _expected(shape)
    return name.startswith(expected) and (
        len(name) == len(expected) or name[len(expected) :].isdecimal()
    )


class ShapeNames(Validator):
    name = "shape_names"
    fast = True  # runs after every save too (TM5-108)
    label = "Shape Names"
    dcc = "maya"
    ignorable = False

    def _shapes(self):
        # noIntermediate in the ls call, not a getAttr per shape (runs after every save).
        return _checks.own(cmds().ls(shapes=True, long=True, noIntermediate=True) or [])

    def check(self, context):
        bad = [s for s in self._shapes() if not _well_named(s)]
        if not bad:
            return ValidationResult.ok("Every shape is named after its transform.")
        return ValidationResult.failed(
            "%s not named after its transform."
            % _checks.plural(len(bad), "shape is", "shapes are"),
            items=bad,
        )

    def fix(self, context, result):
        c = cmds()
        for shape in result.items:
            if c.objExists(shape) and not _well_named(shape):
                c.rename(shape, unique_name(_expected(shape)))
        return self.check(context)

    def select(self, context, result):
        _checks.select([_checks.parent_path(s) for s in result.items])
