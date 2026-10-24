"""Missing Files: every SceneReader and ImageReader finds its file.

New in TM5 (TM4 had no Gaffer validators). A reader whose file is gone reads nothing, so
the published script would be missing a part. Select picks the broken readers.

A file name is read under the script's context, so ``${...}`` variables resolve as the
reader sees them; a ``####`` sequence passes when any of its frames is on disk.
"""

from __future__ import annotations

import glob
import os

from tik_bridge.plugins.gaffer import _gaffer
from tik_manager5.plugins import ValidationResult, Validator


def file_name(dcc, node) -> str:
    """The reader's file as the script resolves it."""
    context = dcc.script().context()
    with context:
        value = str(node["fileName"].getValue())
    if "${" in value:
        try:
            import IECore

            # Variables only: substitute() would also turn #### into the current frame.
            subs = IECore.StringAlgo.Substitutions
            value = str(context.substitute(value, subs.AllSubstitutions & ~subs.FrameSubstitutions))
        except Exception:  # noqa: BLE001 - an unresolved variable leaves the name as it is
            pass
    return value


def _exists(path: str) -> bool:
    if os.path.exists(path):
        return True
    if "#" not in path:
        return False
    return bool(glob.glob("[0-9]".join(glob.escape(part) for part in path.split("#"))))


def broken(dcc):
    return [n for n in dcc.readers() if not _exists(file_name(dcc, n))]


class MissingFiles(Validator):
    name = "missing_files"
    label = "Missing Files"
    dcc = "gaffer"

    def check(self, context):
        dcc = _gaffer.handler(context)
        found = broken(dcc)
        if not found:
            return ValidationResult.ok("Every reader finds its file.")
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _gaffer.plural(len(found), "file is", "files are"),
                ", ".join(os.path.basename(file_name(dcc, n)) or n.getName() for n in found[:3]),
            ),
            items=[n.getName() for n in found],
        )

    def select(self, context, result):
        dcc = _gaffer.handler(context)
        dcc.select_nodes([n for n in dcc.readers() if n.getName() in result.items])
