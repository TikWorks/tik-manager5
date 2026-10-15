"""Texture Sets: the project has a texture set to export.

New in TM5 (TM4 had no Substance Painter validators). Without one, the Texture Bundle
extract has nothing to write and the publish would carry only the project.
"""

from __future__ import annotations

from tik_bridge.plugins.substance import _substance
from tik_manager5.plugins import ValidationResult, Validator


class TextureSets(Validator):
    name = "texture_sets"
    label = "Texture Sets"
    dcc = "substance"

    def check(self, context):
        dcc = _substance.handler(context)
        if not dcc.is_open():
            return ValidationResult.failed("No project is open.")
        count = len(dcc.stacks())
        if not count:
            return ValidationResult.failed("The project has no texture set to export.")
        return ValidationResult.ok("%s to export." % _substance.plural(count, "texture set"))
