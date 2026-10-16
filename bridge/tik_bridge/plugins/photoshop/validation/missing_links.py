"""Missing Links: every linked smart object finds its file.

New in TM5 (TM4 had no Photoshop validators). A publish whose linked smart objects point
at files that are gone would publish a document that opens with holes in it. Select
picks the broken layers.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.photoshop import _photoshop
from tik_manager5.plugins import ValidationResult, Validator


def broken(dcc):
    """The linked layers whose file is missing."""
    return [
        layer
        for layer in dcc.layers()
        if layer.link and (layer.missing or not os.path.exists(layer.link))
    ]


class MissingLinks(Validator):
    name = "missing_links"
    label = "Missing Links"
    dcc = "photoshop"

    def check(self, context):
        dcc = _photoshop.handler(context)
        found = _photoshop.run(self.label, lambda: broken(dcc))
        if not found:
            return ValidationResult.ok("Every linked smart object finds its file.")
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _photoshop.plural(len(found), "linked file is", "linked files are"),
                ", ".join(os.path.basename(layer.link) for layer in found[:3]),
            ),
            items=[str(layer.id) for layer in found],
        )

    def select(self, context, result):
        from tik_bridge.handlers.photoshop import Layer

        _photoshop.handler(context).select_nodes([Layer(int(i)) for i in result.items])
