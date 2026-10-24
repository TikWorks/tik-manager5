"""Missing Files: every file the scene reads (bitmaps, XRef scenes and objects, Alembic
caches) is on disk.

New in TM5 (TM4 had no 3ds Max validators). Select picks the objects that read a
missing XRef or cache.
"""

from __future__ import annotations

import os

from tik_bridge.plugins import _max
from tik_manager5.plugins import ValidationResult, Validator


def missing():
    """``(path, node name or "")`` for every file the scene reads that is not there."""
    from tik_bridge.handlers.max import _resolve, _source_of

    rt = _max.rt()
    # Many nodes share one file (every object of an XRef'd .max, every shape of an
    # Alembic import, a bitmap reused across materials): stat each path once per call. A
    # relative path is resolved against the project folder, as 3ds Max reads it.
    gone = {}

    def is_gone(path):
        if path not in gone:
            gone[path] = not os.path.exists(path)
        return gone[path]

    for texture in rt.getClassInstances(rt.BitmapTexture):
        path = _resolve(texture.filename)
        if path and is_gone(path):
            yield path, ""
    for index in range(1, int(rt.xrefs.getXRefFileCount()) + 1):
        path = _resolve(rt.xrefs.getXRefFile(index).filename)
        if path and is_gone(path):
            yield path, ""
    for node in list(rt.objects):
        path = _resolve(_source_of(node.baseObject))
        if path and is_gone(path):
            yield path, node.name


class MissingFiles(Validator):
    name = "missing_files"
    label = "Missing Files"
    dcc = "3dsmax"

    def check(self, context):
        found = list(missing())
        if not found:
            return ValidationResult.ok("Every file the scene reads is on disk.")
        paths = []
        for path, _node in found:
            if path not in paths:
                paths.append(path)
        nodes = [node for _path, node in found if node]
        return ValidationResult.failed(
            "%s missing: %s"
            % (
                _max.plural(len(paths), "file is", "files are"),
                ", ".join(os.path.basename(p) for p in paths[:3]),
            ),
            items=nodes,
        )

    def select(self, context, result):
        _max.select(result.items)
