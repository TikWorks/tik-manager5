"""Missing Assets: every texture, cache and XRef the document uses is on disk.

Cinema 4D lists them itself (``GetAllAssetsNew``); a missing one would render black or
empty in the published scene. Select picks the objects and materials that use them.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.cinema4d import _cinema4d
from tik_manager5.plugins import ValidationResult, Validator


def missing(dcc):
    return [a for a in dcc.assets() if not a.get("exists", True)]


class MissingAssets(Validator):
    name = "missing_assets"
    label = "Missing Assets"
    dcc = "cinema4d"

    def check(self, context):
        found = missing(_cinema4d.handler(context))
        if not found:
            return ValidationResult.ok("Every asset is on disk.")
        names = [os.path.basename(str(a.get("filename") or "")) for a in found]
        return ValidationResult.failed(
            "%s missing: %s"
            % (_cinema4d.plural(len(found), "asset is", "assets are"), ", ".join(names[:3])),
            items=[str(a.get("filename") or "") for a in found],
        )

    def select(self, context, result):
        dcc = _cinema4d.handler(context)
        owners = [a.get("owner") for a in missing(dcc) if a.get("filename") in result.items]
        dcc.select_nodes([o for o in owners if o is not None])
