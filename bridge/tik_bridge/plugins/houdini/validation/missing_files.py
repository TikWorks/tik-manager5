"""Missing Files: every file the scene reads (caches, textures, references) is on disk.

New in TM5 (TM4 had no Houdini validators). Outputs, locked assets and Tik Manager's
own export nodes are left out; a frame sequence is checked at the current frame.
Select picks the nodes that read missing files.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins import ValidationResult, Validator


class MissingFiles(Validator):
    name = "missing_files"
    label = "Missing Files"
    dcc = "houdini"

    def check(self, context):
        nodes, missing = [], []
        for parm, _raw, path in _houdini.read_references():
            if os.path.exists(path):
                continue
            missing.append(path)
            if parm.node().path() not in nodes:
                nodes.append(parm.node().path())
        if not missing:
            return ValidationResult.ok("Every file the scene reads is on disk.")
        return ValidationResult.failed(
            "%s missing, read by %s: %s"
            % (
                _houdini.plural(len(missing), "file is", "files are"),
                _houdini.plural(len(nodes), "node"),
                ", ".join(os.path.basename(p) for p in missing[:3]),
            ),
            items=nodes,
        )

    def select(self, context, result):
        _houdini.select(result.items)
