"""Write Paths: every enabled Write node writes somewhere: its file is set and, when the
script is in a project, inside that project (a render outside it is not shared with
the team). New in TM5. Select picks the offending Write nodes.

Writes with no file fail; writes outside the project warn.
"""

from __future__ import annotations

import os

from tik_bridge.plugins.nuke import _nuke
from tik_manager5.plugins import ValidationResult, Validator


def _project() -> str:
    from tik_bridge.session import find_project_root

    return find_project_root(_nuke.handler().current_scene()) or ""


def _inside(path: str, root: str) -> bool:
    path = os.path.normcase(os.path.abspath(path))
    root = os.path.normcase(os.path.abspath(root))
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


class WritePaths(Validator):
    name = "write_paths"
    label = "Write Paths"
    dcc = "nuke"

    def check(self, context):
        writes = _nuke.enabled_writes()
        empty = [w.fullName() for w in writes if not str(w["file"].value() or "").strip()]
        if empty:
            return ValidationResult.failed(
                "%s %s no file to write."
                % (", ".join(empty), "has" if len(empty) == 1 else "have"),
                items=empty,
            )
        root = _project()
        outside = [
            w.fullName()
            for w in writes
            if root and not _inside(str(w["file"].evaluate() or w["file"].value()), root)
        ]
        if outside:
            return ValidationResult.warning(
                "%s outside the project."
                % _nuke.plural(len(outside), "Write writes", "Writes write"),
                items=outside,
            )
        return ValidationResult.ok(
            "%s write inside the project." % _nuke.plural(len(writes), "Write")
            if writes
            else "No Write nodes."
        )

    def select(self, context, result):
        _nuke.select(result.items)
