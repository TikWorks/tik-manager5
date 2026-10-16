"""Missing Files: every file layer finds its file.

New in TM5 (TM4 had no Krita validators). A file layer whose file is gone shows nothing,
so the published document would be missing a part. Select picks the broken layer.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.krita import _krita
from tik_manager5.plugins import ValidationResult, Validator


def broken(dcc):
    return [n for n in dcc.nodes() if n.type() == "filelayer" and not os.path.exists(n.path())]


class MissingFiles(Validator):
    name = "missing_files"
    label = "Missing Files"
    dcc = "krita"

    def check(self, context):
        found = broken(_krita.handler(context))
        if not found:
            return ValidationResult.ok("Every file layer finds its file.")
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _krita.plural(len(found), "file is", "files are"),
                ", ".join(os.path.basename(n.path()) for n in found[:3]),
            ),
            items=[n.name() for n in found],
        )

    def select(self, context, result):
        dcc = _krita.handler(context)
        dcc.select_nodes([n for n in dcc.nodes() if n.name() in result.items])
