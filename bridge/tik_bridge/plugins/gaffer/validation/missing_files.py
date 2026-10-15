"""Missing Files: every SceneReader and ImageReader finds its file.

New in TM5 (TM4 had no Gaffer validators). A reader whose file is gone reads nothing, so
the published script would be missing a part. Select picks the broken readers.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.gaffer import _gaffer
from tik_manager5.plugins import ValidationResult, Validator


def broken(dcc):
    return [n for n in dcc.readers() if not os.path.exists(str(n["fileName"].getValue()))]


class MissingFiles(Validator):
    name = "missing_files"
    label = "Missing Files"
    dcc = "gaffer"

    def check(self, context):
        found = broken(_gaffer.handler(context))
        if not found:
            return ValidationResult.ok("Every reader finds its file.")
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _gaffer.plural(len(found), "file is", "files are"),
                ", ".join(
                    os.path.basename(str(n["fileName"].getValue())) or n.getName()
                    for n in found[:3]
                ),
            ),
            items=[n.getName() for n in found],
        )

    def select(self, context, result):
        dcc = _gaffer.handler(context)
        dcc.select_nodes([n for n in dcc.readers() if n.getName() in result.items])
