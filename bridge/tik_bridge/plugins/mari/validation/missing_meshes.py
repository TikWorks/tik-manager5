"""Missing Meshes: every object's current geometry version finds its file.

New in TM5 (TM4 had no Mari validators). A mesh that moved or was deleted cannot be
reloaded or versioned up later, and the published backup would point at nothing.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.mari import _mari
from tik_manager5.plugins import ValidationResult, Validator


class MissingMeshes(Validator):
    name = "missing_meshes"
    label = "Missing Meshes"
    dcc = "mari"

    def check(self, context):
        dcc = _mari.handler(context)
        if dcc.project() is None:
            return ValidationResult.failed("No project is open.")
        missing = [p for p in dcc.read_input_paths() if not os.path.exists(p)]
        if not missing:
            return ValidationResult.ok("Every mesh finds its file.")
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _mari.plural(len(missing), "mesh is", "meshes are"),
                ", ".join(os.path.basename(p) for p in missing[:3]),
            ),
            items=missing,
        )
