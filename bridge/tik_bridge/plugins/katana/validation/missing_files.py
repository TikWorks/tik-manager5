"""Missing Files: every Alembic_In and UsdIn node finds its file.

New in TM5 (TM4 had no Katana validators). A reader whose file is gone renders nothing,
so the published project would be missing a part. Select picks the broken nodes.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.katana import _katana
from tik_manager5.plugins import ValidationResult, Validator


def broken(dcc):
    return [n for n in dcc.file_nodes() if not os.path.exists(dcc.node_path(n))]


class MissingFiles(Validator):
    name = "missing_files"
    label = "Missing Files"
    dcc = "katana"

    def check(self, context):
        dcc = _katana.handler(context)
        found = broken(dcc)
        if not found:
            return ValidationResult.ok("Every reader finds its file.")
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _katana.plural(len(found), "file is", "files are"),
                ", ".join(os.path.basename(dcc.node_path(n)) or n.getName() for n in found[:3]),
            ),
            items=[n.getName() for n in found],
        )

    def select(self, context, result):
        dcc = _katana.handler(context)
        dcc.select_nodes([n for n in dcc.file_nodes() if n.getName() in result.items])
